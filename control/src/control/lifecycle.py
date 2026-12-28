"""Workspace and Service deployment, removal, logs, and T3 pairing orchestration."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, cast

from loguru import logger
from podman import PodmanClient
from pydantic import SecretStr

from control import deploy_keys, podman, ssh_route
from control.config import (
    Config,
    ContainerOptions,
    GitProvider,
    ProviderSource,
    ResourceConflict,
    Target,
    describe_error,
    resolve_container_run,
)

type Progress = Callable[[str], None]

_WORKSPACE_CLI = "/opt/codespace/bin/workspace"
_T3_PORT = 8040
_READY_TIMEOUT = 90.0
_CHECKOUT_TIMEOUT = 900.0
_PAIR_TIMEOUT = 30.0


@dataclass(frozen=True, slots=True)
class T3Pairing:
    address: str
    port: int | None
    credential: SecretStr


def _noop(_message: str) -> None:
    return


def _prepare(
    transport: podman.HostTransport,
    target: Target,
    container: ContainerOptions,
    data_path: str,
    stage: Progress,
) -> tuple[str, ContainerOptions]:
    client = transport.client(target.host)
    route = transport.route(target.host)
    image, pull_policy, run_options, data_dirs = resolve_container_run(container, data_path)
    stage("checking networks and secrets")
    podman.require_dependencies(client, run_options)
    stage(f"pulling image {image}")
    platform = run_options.get("platform")
    podman.pull_image(
        client,
        image,
        pull_policy,
        platform=platform if isinstance(platform, str) else None,
    )
    stage("preparing data root")
    dirs = list(dict.fromkeys([data_path, *data_dirs]))
    podman.prepare_directories(route, dirs)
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
    transport: podman.HostTransport,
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
    existing = podman.find_container(client, target)
    if mode == "create" and existing is not None:
        raise ResourceConflict(f"workspace {target.id!r} already exists")
    if mode == "rebuild" and existing is None:
        raise ResourceConflict(f"workspace {target.id!r} does not exist; create it instead")

    forwarded: dict[str, str] = {}
    if names := config.hosts[host].forward_environment:
        stage("reading host environment")
        forwarded = podman.read_host_environment(route, names)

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
    with transport.lock(host):
        if existing is not None:
            podman.remove_container(existing)
            transport.close_forwards(host, cast("str", existing.id))
            ssh_route.remove_route(target)
            stage("creating container")
        podman.create_container(client, target, image, run_options, hostname=target.ssh_alias)

    stage("waiting for workspace")
    keys = _workspace_ready(client, target)
    stage("writing ssh route")
    ssh_route.write_host_key(target, keys["ssh_host_key"])
    ssh_route.write_route(target)

    if credentials:
        deploy_pub = ssh_route.ed25519_public_key(keys["deploy_key"])
        if deploy_pub is None:
            raise RuntimeError(f"invalid Git deploy public key for {target.id!r}")
        stage("registering deploy keys")
        for provider_source, token in credentials:
            deploy_keys.register_key(
                provider_source.type, token, provider_source.repository, target.id, deploy_pub
            )

    for source in config.projects[project].source:
        stage(f"checking out {source.checkout_name}")
        exit_code, _stdout, stderr = podman.exec_container(
            client,
            target.container_name,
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
    exit_code, _stdout, stderr = podman.exec_container(
        client,
        target.container_name,
        [_WORKSPACE_CLI, "prepare", config.open_path(project)],
    )
    if exit_code != 0:
        detail = stderr.strip() or f"exit code {exit_code}"
        raise RuntimeError(f"workspace {target.id!r} failed to prepare open path: {detail}")


def _workspace_ready(client: PodmanClient, target: Target) -> dict[str, str]:
    exit_code, stdout, stderr = podman.exec_container(
        client,
        target.container_name,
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


def remove_workspace(
    config: Config,
    transport: podman.HostTransport,
    tokens: Mapping[GitProvider, str],
    project: str,
    host: str,
    *,
    purge: bool,
    stage: Progress = _noop,
) -> None:
    """Remove a Workspace container, revoke deploy keys, clean SSH route, and optionally purge."""
    target = config.require_target("workspace", project, host)
    client = transport.client(host)
    running = podman.require_container(client, target)

    stage("revoking deploy keys")
    for source, token in _provider_credentials(config, project, tokens):
        try:
            deploy_keys.revoke_key(source.type, token, source.repository, target.id)
        except Exception as exc:
            logger.warning(
                "failed to revoke deploy key for {} from {}:{}: {}",
                target.id,
                source.type,
                source.repository,
                describe_error(exc),
            )

    stage("removing container")
    with transport.lock(host):
        podman.remove_container(running)
        transport.close_forwards(host, cast("str", running.id))
        ssh_route.remove_route(target)

    if purge:
        stage("purging workspace data")
        data = transport.data_paths(host)
        podman.remove_data_directory(
            client, config.container_image(target), data.workspaces, data.workspace(project)
        )


def pair_t3(
    config: Config,
    transport: podman.HostTransport,
    project: str,
    host: str,
    *,
    ensure_forward: bool = True,
    stage: Progress = _noop,
) -> T3Pairing:
    """Issue a short-lived T3 pairing code and ensure the local forward to port 8040."""
    target = config.require_target("workspace", project, host)
    with transport.lock(host):
        stage("pairing T3 Code")
        client = transport.client(host)
        running = podman.require_container(client, target)
        if (status := podman.container_status(running)) != "running":
            raise ResourceConflict(f"workspace {target.id!r} is not running ({status})")
        local_port: int | None = None
        if ensure_forward:
            fixed = config.tunnel_local_port(target, _T3_PORT)
            published = [
                binding
                for binding in podman.published_ports(running)
                if binding.protocol == "tcp" and binding.target == _T3_PORT
            ]
            if published:
                local_port = transport.forward_published(
                    host, cast("str", running.id), published[0], local_port=fixed
                )
            else:
                address = podman.container_ip(running)
                if address is None:
                    raise RuntimeError(f"workspace {target.id!r} has no container IP")
                local_port = transport.forward(
                    host, cast("str", running.id), address, _T3_PORT, local_port=fixed
                )
        exit_code, stdout, _stderr = podman.exec_container(
            client,
            target.container_name,
            [_WORKSPACE_CLI, "pair-t3"],
            timeout=_PAIR_TIMEOUT,
        )
        if exit_code != 0:
            raise RuntimeError("workspace could not issue a T3 pairing code; check T3 availability")
        try:
            payload = json.loads(stdout)
            credential = payload["credential"] if isinstance(payload, dict) else None
        except json.JSONDecodeError:
            credential = None
        if not isinstance(credential, str) or not credential.strip():
            raise RuntimeError("workspace returned invalid T3 pairing data")
        return T3Pairing("127.0.0.1", local_port, SecretStr(credential))


def apply_service(
    config: Config,
    transport: podman.HostTransport,
    service: str,
    host: str,
    *,
    stage: Progress = _noop,
) -> None:
    """Replace or create a Host-singleton Service container."""
    target = config.require_target("service", service, host)
    client = transport.client(host)
    stage("checking container")
    existing = podman.find_container(client, target)
    data_path = transport.data_paths(host).service(service)
    image, run_options = _prepare(
        transport, target, config.resolved_container(target), data_path, stage
    )

    stage("replacing container" if existing is not None else "creating container")
    with transport.lock(host):
        if existing is not None:
            podman.remove_container(existing)
            transport.close_forwards(host, cast("str", existing.id))
            stage("creating container")
        podman.create_container(client, target, image, run_options)


def remove_service(
    config: Config,
    transport: podman.HostTransport,
    service: str,
    host: str,
    *,
    purge: bool,
    stage: Progress = _noop,
) -> bool:
    """Remove a Service container if present and optionally purge its data directory."""
    target = config.require_target("service", service, host)
    client = transport.client(host)
    existing = podman.find_container(client, target)
    if existing is not None:
        stage("removing container")
        with transport.lock(host):
            podman.remove_container(existing)
            transport.close_forwards(host, cast("str", existing.id))
    if purge:
        stage("purging service data")
        data = transport.data_paths(host)
        podman.remove_data_directory(
            client, config.container_image(target), data.services, data.service(service)
        )
    return existing is not None


def read_logs(config: Config, transport: podman.HostTransport, target: Target) -> str:
    config.require_target(target.kind, target.name, target.host)
    running = podman.require_container(transport.client(target.host), target)
    return podman.container_logs(running)
