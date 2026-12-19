"""Dry-run-first Host maintenance commands: secrets, toolpack, workspaces, and deploy keys."""

from __future__ import annotations

import shlex
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import PurePosixPath
from typing import Literal, cast

from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import APIError, PodmanError
from rich.console import Console
from rich.table import Column, Table

from control import deploy_keys, podman
from control.config import (
    RESOURCE_ID_RE,
    WORKSPACE_KEY_SECRET,
    Config,
    GitProvider,
    ProviderSource,
    Target,
    container_secret_names,
)
from control.credentials import load_tokens, load_workspace_key

_DIGEST_MARKER = ".codespace-toolpack-digest"
_CLIENT_TIMEOUT = 30 * 60.0

type Usage = Literal["yes", "no", "unmanaged"]


def sync_secrets(config: Config, *, apply: bool, console: Console | None = None) -> None:
    """Inspect and optionally create or replace configured Podman secrets on all Hosts."""
    out = console or Console()
    values = {name: value.encode() for name, value in config.secrets.items()}
    if any(
        secret == WORKSPACE_KEY_SECRET
        for project_id, project in config.projects.items()
        for host in project.hosts
        for secret in container_secret_names(
            config.resolved_container(Target("workspace", project_id, host))
        )
    ):
        values[WORKSPACE_KEY_SECRET] = load_workspace_key().encode()
    if not values:
        out.print("No secrets to sync.")
        return

    hosts = sorted(config.hosts)
    names = sorted(values)
    with (
        closing(podman.HostTransport(hosts, client_timeout=_CLIENT_TIMEOUT)) as transport,
        ThreadPoolExecutor() as executor,
    ):

        def scan(host: str) -> list[tuple[str, str, str]]:
            client = transport.client(host)
            return [
                (host, name, "replace" if client.secrets.exists(name) else "create")
                for name in names
            ]

        plans = list(executor.map(scan, hosts))
        rows = [row for plan in plans for row in plan]
        table = Table("Host", Column("Secret", overflow="fold"), Column("Action", no_wrap=True))
        for row in rows:
            table.add_row(*row)
        out.print(table)

        if apply:

            def apply_host(plan: list[tuple[str, str, str]]) -> None:
                for host, name, action in plan:
                    client = transport.client(host)
                    if action == "replace":
                        client.secrets.remove(name)
                    client.secrets.create(name, values[name])

            list(executor.map(apply_host, plans))

    if apply:
        out.print(f"Applied {len(rows)} secret(s).")
    else:
        out.print(f"Dry run: {len(rows)} secret(s); pass --apply to execute.")


def sync_toolpack(
    config: Config, *, apply: bool, force: bool = False, console: Console | None = None
) -> None:
    """Inspect and optionally fill the codespace-toolpack named volume on all Hosts."""
    out = console or Console()
    image = config.project_defaults.toolpack_image
    volume = config.project_defaults.toolpack_volume
    if image is None:
        raise ValueError("project_defaults.toolpack_image must be configured")
    hosts = sorted(config.hosts)

    with (
        closing(podman.HostTransport(hosts, client_timeout=_CLIENT_TIMEOUT)) as transport,
        ThreadPoolExecutor() as executor,
    ):
        actions = list(
            executor.map(
                lambda h: _plan_toolpack(transport.client(h), image, volume, force=force), hosts
            )
        )
        states = list(zip(hosts, actions, strict=True))
        _print_toolpack_plan(out, "Plan using local images:", states)

        if apply:

            def refresh_and_fill(host: str) -> tuple[str, str]:
                client = transport.client(host)
                _pull_toolpack(client, image)
                action = _plan_toolpack(client, image, volume, force=force)
                if action != "skip":
                    digest = _image_digest(client, image)
                    _fill_toolpack(
                        client, image, volume, create=(action == "create"), digest=digest
                    )
                return host, action

            states = list(executor.map(refresh_and_fill, hosts))
            _print_toolpack_plan(out, "Applied after pulling images:", states)

    pending = sum(action != "skip" for _host, action in states)
    if apply:
        out.print(f"Filled {pending} Toolpack volume(s).")
    else:
        out.print(f"Dry run: {pending} volume(s); pass --apply to execute.")


def _print_toolpack_plan(console: Console, title: str, states: list[tuple[str, str]]) -> None:
    console.print(title)
    table = Table("Host", Column("Action", no_wrap=True))
    for host, action in states:
        table.add_row(host, action)
    console.print(table)


def _pull_toolpack(client: PodmanClient, image: str) -> None:
    events = cast(
        "Iterator[dict[str, str]]",
        client.images.pull(image, stream=True, decode=True, policy="always"),
    )
    for event in events:
        if error := event.get("error"):
            raise PodmanError(f"failed to pull {image}: {error}")


def _image_digest(client: PodmanClient, image: str) -> str:
    digest = client.images.get(image).attrs.get("Digest")
    if not isinstance(digest, str) or not digest:
        raise RuntimeError(f"{image} has no digest")
    return digest


def _run_toolpack_helper(
    client: PodmanClient, image: str, volume: str, script: str, *, read_only: bool
) -> tuple[int, str]:
    helper = client.containers.run(
        image,
        name=None,
        entrypoint=["sh"],
        command=["-c", script],
        detach=True,
        user="0",
        security_opt=["disable"],
        volumes={volume: {"bind": "/dst", "mode": "ro" if read_only else "rw"}},
    )
    if not isinstance(helper, Container):
        raise RuntimeError("expected a detached Toolpack container")
    try:
        exit_code = int(helper.wait())
        return exit_code, podman.container_logs(helper).strip()
    finally:
        helper.remove(force=True)


def _plan_toolpack(client: PodmanClient, image: str, volume: str, *, force: bool) -> str:
    if not client.volumes.exists(volume):
        return "create"
    if force:
        return "fill"
    try:
        digest = _image_digest(client, image)
        code, _detail = _run_toolpack_helper(
            client,
            image,
            volume,
            f"grep -Fqx -- {shlex.quote(digest)} /dst/{_DIGEST_MARKER}",
            read_only=True,
        )
    except APIError, RuntimeError:
        return "fill"
    return "skip" if code == 0 else "fill"


def _fill_toolpack(
    client: PodmanClient, image: str, volume: str, *, create: bool, digest: str
) -> None:
    if create:
        client.volumes.create(volume)
    script = (
        "find /dst -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + "
        "&& cp -a /opt/toolpack/. /dst/ "
        f"&& printf '%s\\n' {shlex.quote(digest)} > /dst/{_DIGEST_MARKER}"
    )
    code, detail = _run_toolpack_helper(client, image, volume, script, read_only=False)
    if code != 0:
        raise RuntimeError(f"Toolpack fill failed ({code}): {detail}")


def prune_workspaces(config: Config, *, apply: bool, console: Console | None = None) -> None:
    """Inspect and optionally delete orphan Workspace directories below each Host data root."""
    out = console or Console()
    hosts = sorted(config.hosts)
    images = {host: config.workspace_helper_image(host) for host in hosts}
    with (
        closing(podman.HostTransport(hosts, client_timeout=_CLIENT_TIMEOUT)) as transport,
        ThreadPoolExecutor() as executor,
    ):

        def scan(host: str) -> tuple[str, list[tuple[str, Usage]]]:
            client = transport.client(host)
            paths = transport.data_paths(host)
            scanned = podman.list_workspace_dirs(transport.route(host), paths.workspaces)
            active = {
                paths.workspace(info.name)
                for info in podman.list_containers(client, host, kind="workspace")
            }
            return paths.workspaces, [
                (path, _workspace_usage(paths.workspaces, path, active)) for path in scanned
            ]

        plans = list(executor.map(scan, hosts))
        rows = [
            (host, path, usage)
            for host, (_root, scanned) in zip(hosts, plans, strict=True)
            for path, usage in scanned
        ]
        table = Table("Host", Column("Workspace", overflow="fold"), Column("In use", no_wrap=True))
        for host, path, usage in rows:
            table.add_row(host, path, usage)
        out.print(table)

        if apply:

            def delete_host(host: str, plan: tuple[str, list[tuple[str, Usage]]]) -> None:
                root, scanned = plan
                client = transport.client(host)
                for path, usage in scanned:
                    if usage == "no":
                        podman.remove_data_directory(client, images[host], root, path)

            list(executor.map(delete_host, hosts, plans))

    unused = sum(usage == "no" for _host, _path, usage in rows)
    if apply:
        out.print(f"Deleted {unused} unused Workspace(s).")
    else:
        out.print(f"Dry run: {unused} unused Workspace(s); pass --apply to delete.")


def _workspace_usage(root: str, path: str, active: set[str]) -> Usage:
    try:
        relative = PurePosixPath(path).relative_to(PurePosixPath(root))
    except ValueError:
        return "unmanaged"
    if len(relative.parts) != 1 or not RESOURCE_ID_RE.fullmatch(relative.parts[0]):
        return "unmanaged"
    return "yes" if path in active else "no"


def prune_deploy_keys(config: Config, *, apply: bool, console: Console | None = None) -> None:
    """Inspect and optionally delete unused managed deploy keys on GitHub and GitLab."""
    out = console or Console()
    repositories: dict[tuple[GitProvider, str], set[tuple[str, str]]] = defaultdict(set)
    for project_id, project in config.projects.items():
        for source in project.source:
            if isinstance(source, ProviderSource):
                for host in project.hosts:
                    repositories[source.type, source.repository].add((project_id, host))
    if not repositories:
        out.print("No provider repositories configured.")
        return

    tokens = load_tokens({provider for provider, _repo in repositories})
    hosts = sorted(config.hosts)
    with (
        closing(podman.HostTransport(hosts, client_timeout=_CLIENT_TIMEOUT)) as transport,
        ThreadPoolExecutor() as executor,
    ):
        active_lists = list(
            executor.map(
                lambda h: {
                    info.target.id
                    for info in podman.list_containers(transport.client(h), h, kind="workspace")
                },
                hosts,
            )
        )
        active = {item for host_set in active_lists for item in host_set}

    ordered = sorted(repositories)
    with ThreadPoolExecutor() as executor:
        listed = list(
            executor.map(
                lambda item: deploy_keys.list_keys(item[0], tokens[item[0]], item[1]), ordered
            )
        )
    key_map = dict(zip(ordered, listed, strict=True))

    rows: list[tuple[tuple[GitProvider, str], deploy_keys.DeployKey, Usage]] = []
    for repo_key, keys in key_map.items():
        managed_titles = {
            Target("workspace", project_id, host).id for project_id, host in repositories[repo_key]
        }
        for key in sorted(keys, key=lambda item: item.title):
            usage: Usage = (
                "yes"
                if key.title in active
                else "no"
                if key.title in managed_titles
                else "unmanaged"
            )
            rows.append((repo_key, key, usage))

    table = Table(
        Column("Repository", overflow="fold"),
        Column("Deploy key", overflow="fold"),
        Column("In use", no_wrap=True),
    )
    for (provider, repo), key, usage in rows:
        table.add_row(f"{provider}:{repo}", key.title, usage)
    out.print(table)

    unused = [(repo_key, key.id) for repo_key, key, usage in rows if usage == "no"]
    if not apply:
        out.print(f"Dry run: {len(unused)} unused key(s); pass --apply to delete.")
        return

    grouped: dict[tuple[GitProvider, str], list[int]] = defaultdict(list)
    for repo_key, key_id in unused:
        grouped[repo_key].append(key_id)
    with ThreadPoolExecutor() as executor:
        list(
            executor.map(
                lambda item: deploy_keys.delete_keys(
                    item[0], tokens[item[0]], item[1], grouped[item]
                ),
                sorted(grouped),
            )
        )
    out.print(f"Deleted {len(unused)} unused key(s).")
