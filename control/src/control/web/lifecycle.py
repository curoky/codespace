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

from control.shared import inventory, ssh_files
from control.shared.config import (
    Config,
    ContainerOptions,
    GitProvider,
    ProviderSource,
    ResourceConflict,
    ResourceNotFound,
    Target,
    resolve_container_run,
)
from control.web import containers, deploy_keys, enrollment, host_commands
from control.web.host_access import HostAccess

type Progress = Callable[[str], None]

_WORKSPACE_CLI = "/opt/codespace/bin/workspace"
_T3_PORT = 8040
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
    transport: HostAccess,
    target: Target,
    container: ContainerOptions,
    data_path: str,
    stage: Progress,
) -> tuple[str, ContainerOptions]:
    client = transport.client(target.host)
    route = transport.route(target.host)
    image, pull_policy, run_options, data_dirs = resolve_container_run(container, data_path)
    stage("checking networks and secrets")
    containers.require_dependencies(client, run_options)
    stage(f"pulling image {image}")
    platform = run_options.get("platform")
    containers.pull_image(
        client,
        image,
        pull_policy,
        platform=platform if isinstance(platform, str) else None,
    )
    stage("preparing data root")
    dirs = list(dict.fromkeys([data_path, *data_dirs]))
    host_commands.prepare_directories(route, dirs)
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
    transport: HostAccess,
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
    client = transport.client(host)
    route = transport.route(host)

    stage("checking container")
    existing = containers.find_container(client, target)
    if mode == "create" and existing is not None:
        raise ResourceConflict(f"workspace {target.id!r} already exists")
    if mode == "rebuild" and existing is None:
        raise ResourceConflict(f"workspace {target.id!r} does not exist; create it instead")

    forwarded: dict[str, str] = {}
    if names := config.hosts[host].forward_environment:
        stage("reading host environment")
        forwarded = host_commands.read_host_environment(route, names)

    container = config.resolved_container(target)
    existing_env = container.get("environment")
    if forwarded:
        merged_env = {**forwarded, **(existing_env if isinstance(existing_env, dict) else {})}
        container["environment"] = merged_env
    if mode == "rebuild":
        container["pull_policy"] = "always"
    data_path = transport.data_paths(host).workspace(project)
    image, run_options = _prepare(transport, target, container, data_path, stage)

    stage("replacing container" if mode == "rebuild" else "creating container")
    if existing is not None:
        _retire(transport, target, existing)
    created = containers.create_container(
        client, target, image, run_options, hostname=target.ssh_alias
    )
    cid = cast("str", created.id)
    stage("waiting for workspace")
    keys = _workspace_ready(client, target, cid)
    stage("registering SSH host key")
    enrollment.write_host_key(target, cid, keys["ssh_host_key"])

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

    stage("waiting for SSH route")
    transport.port(host, cid, 22, demand=False)


def enroll_workspace(config: Config, transport: HostAccess, project: str, host: str) -> str:
    """Attach an existing trusted pin to the running immutable instance."""
    target = config.require_target("workspace", project, host)
    previous = ssh_files.registered_key(target)
    if previous is None:
        raise ResourceConflict("Workspace has no enrolled host key")
    client = transport.client(host)
    current = containers.require_container(client, target)
    if inventory.container_status(current) != "running":
        raise ResourceConflict("Workspace must be running for enrollment")
    cid = cast("str", current.id)
    key = _workspace_ready(client, target, cid)["ssh_host_key"]
    if ssh_files.ed25519_public_key(key) != previous[0]:
        raise ResourceConflict("Workspace key differs from the enrolled key")
    enrollment.write_host_key(target, cid, key)
    return cid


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


def _retire(transport: HostAccess, target: Target, instance: Container) -> None:
    cid = cast("str", instance.id)
    instance.stop(ignore=True)
    transport.wait_released(target.host, cid)
    instance.remove()
    if target.kind == "workspace":
        enrollment.forget_host_key(target, cid)


def _purge_data(config: Config, transport: HostAccess, target: Target) -> bool:
    data = transport.data_paths(target.host)
    root = data.workspaces if target.kind == "workspace" else data.services
    path = data.for_target(target)
    if path not in host_commands.list_data_dirs(transport.route(target.host), root):
        return False
    containers.remove_data_directory(
        transport.client(target.host), config.container_image(target), root, path
    )
    return True


def remove_workspace(
    config: Config,
    transport: HostAccess,
    tokens: Mapping[GitProvider, str],
    project: str,
    host: str,
    *,
    purge: bool,
    stage: Progress = _noop,
) -> tuple[bool, bool]:
    """Remove a Workspace container, revoke deploy keys, clean SSH route, and optionally purge."""
    target = config.require_target("workspace", project, host)
    client = transport.client(host)
    existing = containers.find_container(client, target)

    if existing is not None:
        stage("removing container")
        _retire(transport, target, existing)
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
        data_removed = _purge_data(config, transport, target)
    return existing is not None, data_removed


def pair_t3(
    config: Config,
    transport: HostAccess,
    project: str,
    host: str,
    *,
    stage: Progress = _noop,
) -> T3Pairing:
    """Issue a short-lived T3 pairing code and ensure the local forward to port 8040."""
    target = config.require_target("workspace", project, host)
    stage("pairing T3 Code")
    client = transport.client(host)
    running = containers.require_container(client, target)
    if (status := inventory.container_status(running)) != "running":
        raise ResourceConflict(f"workspace {target.id!r} is not running ({status})")
    cid = cast("str", running.id)
    declared = _T3_PORT in config.tunnel_remote_ports(target) or any(
        p.protocol == "tcp" and p.target == _T3_PORT for p in inventory.published_ports(running)
    )
    try:
        port = transport.port(host, cid, _T3_PORT, demand=not declared)
        code, stdout, _ = containers.exec_container(
            client, cid, [_WORKSPACE_CLI, "pair-t3"], timeout=_PAIR_TIMEOUT
        )
        current = containers.require_container(client, target)
        if (
            current.id != cid
            or inventory.container_status(current) != "running"
            or port != transport.port(host, cid, _T3_PORT, demand=False, wait=0)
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
    return T3Pairing("127.0.0.1", port, SecretStr(credential))


def apply_service(
    config: Config,
    transport: HostAccess,
    service: str,
    host: str,
    *,
    stage: Progress = _noop,
) -> None:
    """Replace or create a Host-singleton Service container."""
    target = config.require_target("service", service, host)
    client = transport.client(host)
    stage("checking container")
    existing = containers.find_container(client, target)
    data_path = transport.data_paths(host).service(service)
    image, run_options = _prepare(
        transport, target, config.resolved_container(target), data_path, stage
    )

    stage("replacing container" if existing is not None else "creating container")
    if existing is not None:
        _retire(transport, target, existing)
    containers.create_container(client, target, image, run_options)


def remove_service(
    config: Config,
    transport: HostAccess,
    service: str,
    host: str,
    *,
    purge: bool,
    stage: Progress = _noop,
) -> tuple[bool, bool]:
    """Remove a Service container if present and optionally purge its data directory."""
    target = config.require_target("service", service, host)
    client = transport.client(host)
    existing = containers.find_container(client, target)
    if existing is not None:
        stage("removing container")
        _retire(transport, target, existing)
    data_removed = False
    if purge:
        stage("purging service data")
        data_removed = _purge_data(config, transport, target)
    return existing is not None, data_removed


def read_logs(config: Config, transport: HostAccess, target: Target) -> str:
    config.require_target(target.kind, target.name, target.host)
    running = containers.require_container(transport.client(target.host), target)
    return containers.container_logs(running)
