"""Workspace and Service deployment, removal, logs, and T3 pairing orchestration."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, cast

from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import NotFound
from pydantic import SecretStr

from control import host_commands
from control.host import HostConnection, TransportError
from control.shared import inventory, ssh_files
from control.shared.config import (
    T3_PORT,
    Config,
    ContainerOptions,
    GitProvider,
    ProviderSource,
    ResourceConflict,
    ResourceNotFound,
    Target,
    resolve_container_run,
)
from control.web import containers, deploy_keys

type Progress = Callable[[str], None]

_WORKSPACE_CLI = "/opt/codespace/bin/workspace"
_READY_TIMEOUT = 90.0
_CHECKOUT_TIMEOUT = 900.0
_PAIR_TIMEOUT = 30.0


@dataclass(frozen=True, slots=True)
class T3Pairing:
    address: str
    port: int
    credential: SecretStr


def _noop(_message: str) -> None:
    return


def _prepare(
    connection: HostConnection,
    container: ContainerOptions,
    data_path: str,
    stage: Progress,
) -> tuple[str, ContainerOptions]:
    client = connection.client
    image, pull_policy, run_options, data_dirs = resolve_container_run(container, data_path)
    stage("checking networks and secrets")
    containers.require_dependencies(client, run_options)
    stage(f"pulling image {image}")
    containers.pull_image(
        client,
        image,
        pull_policy,
        platform=run_options.get("platform"),
    )
    stage("preparing data root")
    dirs = list(dict.fromkeys([data_path, *data_dirs]))
    host_commands.prepare_directories(connection, dirs)
    return image, run_options


def _provider_credentials(
    config: Config,
    project: str,
    tokens: Mapping[GitProvider, str],
) -> list[tuple[ProviderSource, str]]:
    credentials: list[tuple[ProviderSource, str]] = []
    for source in config.projects[project].source:
        if isinstance(source, ProviderSource):
            if source.type not in tokens:
                raise RuntimeError(f"missing {source.type} token for project {project!r}")
            credentials.append((source, tokens[source.type]))
    return credentials


def deploy_workspace(
    config: Config,
    connection: HostConnection,
    tokens: Mapping[GitProvider, str],
    project: str,
    host: str,
    *,
    mode: Literal["create", "rebuild"],
    stage: Progress = _noop,
) -> None:
    """Create or rebuild one Workspace container and initialize it via the container CLI."""
    target = config.require_target("workspace", project, host)
    credentials = _provider_credentials(config, project, tokens)
    client = connection.client

    stage("checking container")
    existing = containers.find_container(client, target)
    if mode == "create" and existing is not None:
        raise ResourceConflict(f"workspace {target.id!r} already exists")
    if mode == "rebuild" and existing is None:
        raise ResourceConflict(f"workspace {target.id!r} does not exist; create it instead")

    forwarded: dict[str, str] = {}
    if names := config.hosts[host].forward_environment:
        stage("reading host environment")
        forwarded = host_commands.read_host_environment(connection, names)

    container = config.resolved_container(target)
    if forwarded:
        container["environment"] = {**forwarded, **container.get("environment", {})}
    if mode == "rebuild":
        container["pull_policy"] = "always"
    data_path = host_commands.resolve_data_paths(connection).workspace(project)
    image, run_options = _prepare(connection, container, data_path, stage)

    stage("replacing container" if mode == "rebuild" else "creating container")
    if existing is not None:
        _retire(target, existing)
    created = containers.create_container(
        client, target, image, run_options, hostname=target.ssh_alias
    )
    cid = cast("str", created.id)
    stage("waiting for workspace")
    keys = _workspace_ready(client, target, cid)
    stage("registering SSH host key")
    ssh_files.write_host_key(target, cid, keys["ssh_host_key"])

    if credentials:
        deploy_pub = ssh_files.ed25519_public_key(keys["deploy_key"])
        if deploy_pub is None:
            raise RuntimeError(f"invalid Git deploy public key for {target.id!r}")
        stage("registering deploy keys")
        for provider_source, token in credentials:
            deploy_keys.register_key(
                provider_source.type, token, provider_source.repository, target.id, deploy_pub
            )

    for source in config.projects[project].source:
        stage(f"checking out {source.checkout_name}")
        exit_code, _stdout, stderr = containers.exec_container(
            client,
            cid,
            [
                _WORKSPACE_CLI,
                "checkout",
                source.clone_url,
                source.resolved_checkout_path(),
                *source.args,
            ],
            timeout=_CHECKOUT_TIMEOUT,
        )
        if exit_code != 0:
            detail = stderr.strip() or f"exit code {exit_code}"
            raise RuntimeError(f"workspace checkout failed for {source.clone_url!r}: {detail}")

    # Opening a directory before checkout would make a fresh repository target unusable.
    stage("preparing open path")
    exit_code, _stdout, stderr = containers.exec_container(
        client,
        cid,
        [_WORKSPACE_CLI, "prepare", config.open_path(project)],
    )
    if exit_code != 0:
        detail = stderr.strip() or f"exit code {exit_code}"
        raise RuntimeError(f"workspace {target.id!r} failed to prepare open path: {detail}")


def _workspace_ready(client: PodmanClient, target: Target, cid: str) -> dict[str, str]:
    exit_code, stdout, stderr = containers.exec_container(
        client,
        cid,
        [_WORKSPACE_CLI, "ready", "--timeout", "60"],
        timeout=_READY_TIMEOUT,
    )
    if exit_code != 0:
        detail = stderr.strip() or f"exit code {exit_code}"
        raise RuntimeError(f"workspace {target.id!r} failed readiness check: {detail}")
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"workspace {target.id!r} returned invalid readiness JSON") from exc
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("ssh_host_key"), str)
        or not isinstance(payload.get("deploy_key"), str)
    ):
        raise RuntimeError(f"workspace {target.id!r} readiness payload missing public keys")
    return {"ssh_host_key": payload["ssh_host_key"], "deploy_key": payload["deploy_key"]}


def _retire(target: Target, instance: Container) -> None:
    cid = cast("str", instance.id)
    # Check ownership before touching the remote instance. The Host operation lock covers both.
    remove_pin = target.kind == "workspace" and ssh_files.enrolled(target, cid)
    instance.stop(ignore=True)
    instance.remove()
    if remove_pin:
        ssh_files.host_key_path(target).unlink()


def _purge_data(config: Config, connection: HostConnection, target: Target) -> bool:
    data = host_commands.resolve_data_paths(connection)
    root = data.workspaces if target.kind == "workspace" else data.services
    path = data.for_target(target)
    if path not in host_commands.list_data_dirs(connection, root):
        return False
    containers.remove_data_directory(connection.client, config.container_image(target), root, path)
    return True


def remove_workspace(
    config: Config,
    connection: HostConnection,
    tokens: Mapping[GitProvider, str],
    project: str,
    host: str,
    *,
    purge: bool,
    stage: Progress = _noop,
) -> tuple[bool, bool]:
    """Remove a Workspace and its keys. Purge its data only when requested."""
    target = config.require_target("workspace", project, host)
    client = connection.client
    existing = containers.find_container(client, target)

    if existing is not None:
        stage("removing container")
        _retire(target, existing)
    stage("revoking deploy keys")
    for source, token in _provider_credentials(config, project, tokens):
        try:
            deploy_keys.revoke_key(source.type, token, source.repository, target.id)
        except Exception:
            raise RuntimeError(
                f"failed to revoke deploy key from {source.type}:{source.repository}"
            ) from None

    data_removed = False
    if purge:
        stage("purging workspace data")
        data_removed = _purge_data(config, connection, target)
    return existing is not None, data_removed


def pair_t3(
    config: Config,
    connection: HostConnection,
    project: str,
    host: str,
    *,
    stage: Progress = _noop,
) -> T3Pairing:
    """Issue a T3 credential for the running instance at its declared endpoint."""
    target = config.require_target("workspace", project, host)
    stage("pairing T3 Code")
    if not connection.forwarding:
        raise TransportError(f"TCP forwarding connection to {host!r} is unavailable")
    client = connection.client
    running = containers.require_container(client, target)
    if (status := running.attrs["State"]["Status"]) != "running":
        raise ResourceConflict(f"workspace {target.id!r} is not running ({status})")
    cid = cast("str", running.id)
    try:
        entry = config.placements[target].endpoints[T3_PORT]
        if not entry.matches(inventory.inspected_ports(running)):
            raise ResourceConflict(
                f"Workspace {target.id} does not publish its configured T3 endpoint"
            )
        code, stdout, _ = containers.exec_container(
            client, cid, [_WORKSPACE_CLI, "pair-t3"], timeout=_PAIR_TIMEOUT
        )
        current = containers.require_container(client, target)
        if (
            current.id != cid
            or current.attrs["State"]["Status"] != "running"
            or not entry.matches(inventory.inspected_ports(current))
        ):
            raise ResourceConflict("Workspace or T3 port changed during pairing")
    except (NotFound, ResourceNotFound) as exc:
        raise ResourceConflict("Workspace changed during pairing") from exc
    if code != 0:
        raise RuntimeError("workspace could not issue a T3 pairing code; check T3 availability")
    try:
        credential = json.loads(stdout)["credential"]
        if not isinstance(credential, str) or not credential.strip():
            raise ValueError
    except ValueError, TypeError, KeyError:
        raise RuntimeError("workspace returned invalid T3 pairing data") from None
    return T3Pairing("127.0.0.1", entry.local, SecretStr(credential))


def apply_service(
    config: Config,
    connection: HostConnection,
    service: str,
    host: str,
    *,
    stage: Progress = _noop,
) -> None:
    """Replace or create a Host-singleton Service container."""
    target = config.require_target("service", service, host)
    client = connection.client
    stage("checking container")
    existing = containers.find_container(client, target)
    data_path = host_commands.resolve_data_paths(connection).service(service)
    image, run_options = _prepare(connection, config.resolved_container(target), data_path, stage)

    stage("replacing container" if existing is not None else "creating container")
    if existing is not None:
        _retire(target, existing)
    containers.create_container(client, target, image, run_options)


def remove_service(
    config: Config,
    connection: HostConnection,
    service: str,
    host: str,
    *,
    purge: bool,
    stage: Progress = _noop,
) -> tuple[bool, bool]:
    """Remove a Service container if present and optionally purge its data directory."""
    target = config.require_target("service", service, host)
    client = connection.client
    existing = containers.find_container(client, target)
    if existing is not None:
        stage("removing container")
        _retire(target, existing)
    data_removed = False
    if purge:
        stage("purging service data")
        data_removed = _purge_data(config, connection, target)
    return existing is not None, data_removed


def read_logs(connection: HostConnection, target: Target) -> str:
    running = containers.require_container(connection.client, target)
    return containers.container_logs(running)
