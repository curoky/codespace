"""Dry-run-first Host maintenance commands: secrets, toolpack, workspaces, and deploy keys."""

from __future__ import annotations

import shlex
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing
from pathlib import PurePosixPath
from typing import Literal, cast

from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import NotFound, PodmanError

from control import host_commands
from control.host import HostConnection
from control.shared import inventory
from control.shared.config import (
    WORKSPACE_KEY_SECRET,
    Config,
    GitProvider,
    ProviderSource,
    Target,
    container_secret_names,
)
from control.web import containers, deploy_keys
from control.web.credentials import load_workspace_key

_DIGEST_MARKER = ".codespace-toolpack-digest"
_CLIENT_TIMEOUT = 30 * 60.0

type Usage = Literal["yes", "no", "unmanaged"]


type Rows = list[dict[str, str]]


def sync_secrets(config: Config, connection: HostConnection, *, apply: bool) -> Rows:
    host = connection.name
    values = {name: value.encode() for name, value in config.secrets.items()}
    if any(
        WORKSPACE_KEY_SECRET
        in container_secret_names(config.resolved_container(Target("workspace", project_id, host)))
        for project_id, project in config.projects.items()
        if host in project.hosts
    ):
        values[WORKSPACE_KEY_SECRET] = load_workspace_key().encode()
    if not values:
        return []
    client = connection.client
    rows = []
    for name in sorted(values):
        exists = client.secrets.exists(name)
        rows.append({"secret": name, "action": "replace" if exists else "create"})
        if apply:
            # Libpod replaces an existing secret in one request. Do not expose response bodies.
            try:
                response = client.api.post(
                    "/secrets/create", params={"name": name, "replace": True}, data=values[name]
                )
                response.raise_for_status()
            except Exception:
                raise RuntimeError(f"failed to sync secret {name!r}") from None
    return rows


def sync_toolpack(config: Config, connection: HostConnection, *, apply: bool, force: bool) -> Rows:
    image = config.project_defaults.toolpack_image
    if image is None:
        raise ValueError("project_defaults.toolpack_image must be configured")
    volume = config.project_defaults.toolpack_volume
    # Pull and fill can take considerably longer than an inventory request.
    with closing(
        PodmanClient(base_url=connection.client.api.base_url.geturl(), timeout=_CLIENT_TIMEOUT)
    ) as client:
        if apply:
            _pull_toolpack(client, image)
        action = _plan_toolpack(client, image, volume, force=force)
        if apply and action != "skip":
            _fill_toolpack(
                client,
                image,
                volume,
                create=action == "create",
                digest=_image_digest(client, image),
            )
        return [{"volume": volume, "action": action}]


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
        return exit_code, containers.container_logs(helper).strip()
    finally:
        helper.remove(force=True)


def _plan_toolpack(client: PodmanClient, image: str, volume: str, *, force: bool) -> str:
    if not client.volumes.exists(volume):
        return "create"
    if force:
        return "fill"
    digest = _image_digest(client, image)
    marker = f"/dst/{_DIGEST_MARKER}"
    code, detail = _run_toolpack_helper(
        client,
        image,
        volume,
        f"test -e {marker} || exit 1\ngrep -Fx -- {shlex.quote(digest)} {marker} >/dev/null",
        read_only=True,
    )
    if code not in (0, 1):
        raise RuntimeError(f"Toolpack marker check failed ({code}): {detail}")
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


def prune_workspaces(config: Config, connection: HostConnection, *, apply: bool) -> Rows:
    host = connection.name
    root = host_commands.resolve_data_paths(connection).workspaces
    paths = host_commands.list_data_dirs(connection, root)
    if not paths:
        return []
    client = connection.client
    managed = {
        PurePosixPath(root, name)
        for name, project in config.projects.items()
        if host in project.hosts
    }
    references: set[PurePosixPath] = set()
    for item in client.containers.list(all=True):
        try:
            item.reload()
        except NotFound:
            continue
        if item.name.startswith("space-"):
            references.add(PurePosixPath(root, item.name.removeprefix("space-")))
        for mount in item.attrs["Mounts"] or ():
            if mount["Type"] == "bind":
                references.add(PurePosixPath(mount["Source"]))
    rows = []
    for path in paths:
        directory = PurePosixPath(path)
        usage: Usage = "unmanaged"
        if directory in managed:
            used = any(
                ref.is_relative_to(directory) or directory.is_relative_to(ref) for ref in references
            )
            usage = "yes" if used else "no"
        rows.append({"path": path, "in_use": usage})
        if apply and usage == "no":
            containers.remove_data_directory(
                client, config.workspace_helper_image(host), root, path
            )
    return rows


def prune_deploy_keys(
    config: Config, connection: HostConnection, tokens: dict[GitProvider, str], *, apply: bool
) -> Rows:
    host = connection.name
    repositories: dict[tuple[GitProvider, str], set[str]] = defaultdict(set)
    for name, project in config.projects.items():
        if host in project.hosts:
            for source in project.source:
                if isinstance(source, ProviderSource):
                    repositories[source.type, source.repository].add(
                        Target("workspace", name, host).id
                    )
    if not repositories:
        return []
    active = {
        i.target.id for i in inventory.list_containers(connection.client, host, kind="workspace")
    }
    rows = []
    for (provider, repo), managed in sorted(repositories.items()):
        unused = []
        for key in deploy_keys.list_keys(provider, tokens[provider], repo):
            usage = "yes" if key.title in active else "no" if key.title in managed else "unmanaged"
            rows.append({"repository": f"{provider}:{repo}", "key": key.title, "in_use": usage})
            if usage == "no":
                unused.append(key.id)
        if apply and unused:
            deploy_keys.delete_keys(provider, tokens[provider], repo, unused)
    return rows
