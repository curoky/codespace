"""Workspace bootstrap and repository inspection around the container lifecycle."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import ip_address
from typing import cast

from podman import PodmanClient
from podman.domain.containers import Container
from pydantic import SecretStr

from codespace.resources import ResourceConflict
from codespace.runtime import container, host
from codespace.runtime.container import ContainerSpec, PortSpec
from codespace.runtime.transport import PodmanTransport
from codespace.workspaces import (
    CONTROL_MOUNT,
    WORKSPACE_SSH_PORT,
    ProviderSource,
    RepoGitState,
    Workspace,
    WorkspaceSpec,
    agent,
    list_workspaces,
    provider,
    ssh,
)

_AGENT_START_TIMEOUT = 60.0
_AGENT_READY_TIMEOUT = 15 * 60.0


@dataclass(frozen=True, slots=True)
class T3Pairing:
    address: str
    port: int
    credential: SecretStr


@dataclass(frozen=True, slots=True)
class PaseoConnection:
    address: str
    port: int
    password: SecretStr


def _app_endpoint(
    actual: Workspace, transport: PodmanTransport, target: int, application: str
) -> tuple[str, int]:
    environment = host.read_environment(
        transport.ssh_route(actual.host), ["MY_HOST_IP", "MY_HOST_IPV6"], required=False
    )
    ipv4 = environment.get("MY_HOST_IP", "").strip()
    value = ipv4 or environment.get("MY_HOST_IPV6", "").strip()
    if not value:
        raise ResourceConflict(f"host {actual.host!r} exports neither MY_HOST_IP nor MY_HOST_IPV6")
    address = ip_address(value)
    if address.version != (4 if ipv4 else 6) or address.is_loopback or address.is_unspecified:
        raise ResourceConflict(
            "MY_HOST_IP must be a reachable IPv4 address; MY_HOST_IPV6 an IPv6 address"
        )
    bindings = [
        port
        for port in actual.published_ports
        if port.target == target
        and port.protocol == "tcp"
        and port.host_ip in {str(address), "0.0.0.0" if ipv4 else "::"}  # noqa: S104 - match Podman metadata
    ]
    if len(bindings) != 1:
        raise ResourceConflict(
            f"{application} requires one publication of port {target} reachable at {address}"
        )
    return str(address), bindings[0].published


def pair_t3code(actual: Workspace, transport: PodmanTransport, running: Container) -> T3Pairing:
    address, port = _app_endpoint(actual, transport, 8040, "T3")
    return T3Pairing(address, port, agent.connect(actual, transport, running).t3_pairing())


def paseo_connection(
    actual: Workspace, transport: PodmanTransport, running: Container
) -> PaseoConnection:
    address, port = _app_endpoint(actual, transport, 8030, "Paseo")
    return PaseoConnection(
        address, port, agent.connect(actual, transport, running).paseo_password()
    )


def check_inventory(client: PodmanClient, spec: WorkspaceSpec) -> None:
    for existing in list_workspaces(client, spec.host):
        if existing.project == spec.project and existing.workspace == spec.workspace:
            raise ResourceConflict(f"workspace {spec.id!r} already exists")
        if existing.container_name == spec.container_name:
            raise ResourceConflict(
                f"container name collision on host {spec.host!r}: "
                f"{spec.id!r} and {existing.id!r} both use {spec.container_name!r}"
            )
        if existing.ssh_host_port == spec.ssh_host_port:
            raise ResourceConflict(
                f"SSH forwarding port collision on host {spec.host!r}: "
                f"{spec.id!r} and {existing.id!r} both map to {spec.ssh_host_port}; "
                "choose a different workspace name"
            )


def check_rebuild(actual: Workspace, spec: WorkspaceSpec) -> None:
    actual_source = [source.model_dump(exclude={"args"}) for source in actual.source]
    desired_source = [source.model_dump(exclude={"args"}) for source in spec.source]
    if actual_source != desired_source:
        raise ResourceConflict(
            f"workspace {actual.id!r} source changed; delete and recreate it instead"
        )
    if actual.encrypted != spec.encrypted:
        raise ResourceConflict(
            f"workspace {actual.id!r} encryption changed; delete and recreate it instead"
        )


def bootstrap(
    spec: WorkspaceSpec,
    created: Container,
    transport: PodmanTransport,
    data_path: str,
    credentials: list[tuple[ProviderSource, str]],
    stage: Callable[[str], None],
) -> None:
    provider_sources = [source for source in spec.source if isinstance(source, ProviderSource)]
    if len(credentials) != len(provider_sources):
        raise RuntimeError(f"provider credentials are required to bootstrap {spec.id!r}")
    stage("waiting for workspace agent")
    control_source = next(
        volume.source
        for volume in spec.container.resolve_data_path(data_path).volumes
        if volume.target == CONTROL_MOUNT
    )
    agent_client = agent.WorkspaceAgentClient(
        transport.forward_socket(spec.host, f"{control_source}/agent.sock")
    )
    if credentials:
        status = agent_client.wait_for("awaiting-provider", timeout=_AGENT_START_TIMEOUT)
        stage("registering deploy keys")
        for source, token in credentials:
            provider.register(source.type, token, source.repository, spec.id, status.public_key)
        stage("authorizing repository checkouts")
        agent_client.authorize_provider()
    stage("checking out sources" if spec.source else "preparing open path")
    agent_client.wait_for("ready", timeout=_AGENT_READY_TIMEOUT)
    stage("writing ssh config")
    ssh.write_route(
        spec.to_workspace(
            cast("str", created.id),
            container.container_image_id(created),
            status="running",
        )
    )


def inspect_deletion(
    actual: Workspace, transport: PodmanTransport, running: Container
) -> RepoGitState:
    """Read repository state without starting or changing the Workspace."""
    if not actual.source:
        return RepoGitState(unpushed=False, uncommitted=False, detail=[])
    if actual.status != "running":
        raise ResourceConflict(
            f"container {actual.id!r} is {actual.status}; "
            "repository state cannot be inspected while it is not running"
        )
    return agent.connect(actual, transport, running).git_state()


def container_spec(
    spec: WorkspaceSpec,
    data_path: str,
    forwarded_environment: dict[str, str],
) -> ContainerSpec:
    environment = {
        **forwarded_environment,
        **spec.container.environment,
        "CODESPACE_SOURCES": json.dumps(
            [
                {
                    "type": source.type,
                    "clone_url": source.clone_url,
                    "checkout_path": source.resolved_checkout_path(),
                    "args": source.args,
                }
                for source in spec.source
            ]
        ),
        "CODESPACE_OPEN_PATH": spec.open_path,
        "CODESPACE_ENCRYPTED": str(spec.encrypted).lower(),
        "T3CODE_ENVIRONMENT_LABEL": spec.ssh_alias,
    }

    return ContainerSpec.model_validate(
        {
            **spec.container.resolve_data_path(data_path).model_dump(),
            "environment": environment,
            "ports": [
                *spec.container.ports,
                PortSpec(
                    target=WORKSPACE_SSH_PORT,
                    published=spec.ssh_host_port,
                    host_ip="127.0.0.1",
                ),
            ],
        }
    )
