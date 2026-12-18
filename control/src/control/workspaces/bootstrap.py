"""Workspace container inputs and Agent bootstrap."""

from __future__ import annotations

import json
from typing import cast

from podman.domain.containers import Container

from control.host import container
from control.host.spec import ContainerSpec, PortSpec
from control.host.transport import PodmanTransport
from control.operations import Progress
from control.workspaces import (
    WORKSPACE_KEY_SECRET,
    WORKSPACE_SSH_PORT,
    ProviderSource,
    WorkspaceSpec,
    agent,
    provider,
    ssh,
)

_AGENT_START_TIMEOUT = 60.0
_AGENT_READY_TIMEOUT = 15 * 60.0
_SSH_HOST_KEY = "/etc/ssh/workspace/ssh_host_ed25519_key"


def authorize_checkout(
    spec: WorkspaceSpec,
    created: Container,
    transport: PodmanTransport,
    credentials: list[tuple[ProviderSource, str]],
    stage: Progress,
) -> None:
    provider_sources = [source for source in spec.source if isinstance(source, ProviderSource)]
    if len(credentials) != len(provider_sources):
        raise RuntimeError(f"provider credentials are required to bootstrap {spec.id!r}")
    stage("waiting for workspace agent")
    workspace = spec.to_workspace(
        cast("str", created.id), container.container_image_id(created), status="running"
    )
    agent_client = agent.connect(workspace, transport, created)
    if credentials:
        status = agent_client.wait_for("awaiting-provider", timeout=_AGENT_START_TIMEOUT)
        stage("registering deploy keys")
        for source, token in credentials:
            provider.register(source.type, token, source.repository, spec.id, status.public_key)
        stage("authorizing repository checkouts")
        agent_client.authorize_provider()
    stage("checking out sources" if spec.source else "preparing open path")
    agent_client.wait_for("ready", timeout=_AGENT_READY_TIMEOUT)
    stage("reading workspace SSH host key")
    public_key = container.exec_stdout(
        created, ["/usr/local/bin/ssh-keygen", "-y", "-P", "", "-f", _SSH_HOST_KEY], user="0"
    )
    stage("writing ssh config")
    ssh.write_host_key(workspace, public_key)
    ssh.write_route(workspace)


def container_spec(
    spec: WorkspaceSpec,
    data_path: str,
    forwarded_environment: dict[str, str],
) -> ContainerSpec:
    secret_path = f"/run/secrets/{WORKSPACE_KEY_SECRET}"
    if spec.encrypted and not any(
        secret.source == WORKSPACE_KEY_SECRET and secret.target in {None, secret_path}
        for secret in spec.container.secrets
    ):
        raise ValueError(
            f"encrypted Workspace requires Podman secret {WORKSPACE_KEY_SECRET!r} at {secret_path}"
        )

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
        "CODESPACE_SSH_ALIAS": spec.ssh_alias,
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
