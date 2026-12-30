"""Dry-run-first Host maintenance commands for secrets, Toolpack, data, and deploy keys."""

from __future__ import annotations

import argparse
import json
import posixpath
import shlex
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import PurePosixPath
from typing import Literal

from podman import PodmanClient
from podman.errors import ImageNotFound, NotFound

from control import containers, deploy_keys
from control import host as host_commands
from control.config.credentials import load_tokens, load_workspace_key, redact
from control.config.options import ContainerOptions
from control.config.schema import (
    WORKSPACE_KEY_SECRET,
    Config,
    GitProvider,
    ProviderSource,
    Target,
    load_config,
)
from control.errors import ResourceConflict, ResourceNotFound, describe_error
from control.host import HostConnection, acquire_host_lock

_DIGEST_MARKER = ".codespace-toolpack-digest"
_CLIENT_TIMEOUT = 30 * 60.0

type Usage = Literal["yes", "no", "unmanaged"]


type Rows = list[dict[str, str]]


def sync_secrets(config: Config, connection: HostConnection, *, apply: bool) -> Rows:
    host = connection.name
    values = {name: value.encode() for name, value in config.secrets.items()}
    if any(
        config.uses_secret(target, WORKSPACE_KEY_SECRET)
        for target in config.placements
        if target.host == host and target.kind == "workspace"
    ):
        values[WORKSPACE_KEY_SECRET] = load_workspace_key()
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
    base_client = connection.client
    # Pull and fill can take considerably longer than an inventory request.
    if apply:
        containers.pull_image(base_client, image, timeout=_CLIENT_TIMEOUT)
    with closing(
        PodmanClient(base_url=base_client.api.base_url.geturl(), timeout=_CLIENT_TIMEOUT)
    ) as client:
        digest = None
        if not client.volumes.exists(volume):
            action = "create"
        elif force:
            action = "fill"
        else:
            digest = _image_digest(client, image)
            action = "skip" if _toolpack_is_current(client, image, volume, digest) else "fill"
        if apply and action != "skip":
            _fill_toolpack(
                client,
                image,
                volume,
                create=action == "create",
                digest=digest or _image_digest(client, image),
            )
        return [{"volume": volume, "action": action}]


def _image_digest(client: PodmanClient, image: str) -> str:
    digest = client.images.get(image).attrs.get("Digest")
    if not isinstance(digest, str) or not digest:
        raise RuntimeError(f"{image} has no digest")
    return digest


def _run_toolpack_helper(
    client: PodmanClient, image: str, volume: str, script: str, *, read_only: bool
) -> tuple[int, str]:
    helper = client.containers.create(
        image,
        entrypoint=["sh"],
        command=["-c", script],
        user="0",
        security_opt=["disable"],
        volumes={volume: {"bind": "/dst", "mode": "ro" if read_only else "rw"}},
    )
    try:
        helper.start()
        exit_code = int(helper.wait())
        return exit_code, containers.container_logs(helper).strip()
    finally:
        helper.remove(force=True)


def _toolpack_is_current(client: PodmanClient, image: str, volume: str, digest: str) -> bool:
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
    return code == 0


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


def _remove_data_directory(
    client: PodmanClient,
    image: str,
    data_root: str,
    target_path: str,
) -> None:
    normalized_root = posixpath.normpath(data_root)
    normalized_target = posixpath.normpath(target_path)
    if (
        not normalized_root.startswith("/")
        or not normalized_target.startswith("/")
        or posixpath.commonpath((normalized_root, normalized_target)) != normalized_root
        or normalized_target == normalized_root
    ):
        raise RuntimeError(f"refusing to remove {target_path!r} outside root {data_root!r}")
    options: ContainerOptions = {
        "entrypoint": ["/bin/rm"],
        "command": ["-rf", "--", normalized_target],
        "user": "0",
        "security_opt": ["disable"],
        "mounts": [{"type": "bind", "source": normalized_root, "target": normalized_root}],
    }
    try:
        helper = client.containers.create(image, **options)
    except ImageNotFound:
        containers.pull_image(client, image, "missing", timeout=60.0)
        helper = client.containers.create(image, **options)
    try:
        helper.start()
        exit_code = helper.wait()
        if exit_code != 0:
            detail = containers.container_logs(helper).strip()
            raise RuntimeError(f"failed to remove {target_path!r} ({exit_code}): {detail}")
    finally:
        helper.remove(force=True)


def prune_data(
    config: Config, connection: HostConnection, *, target: Target | None, apply: bool
) -> Rows:
    host = connection.name
    data = host_commands.resolve_data_paths(connection)
    kind = target.kind if target is not None else "workspace"
    root = data.resource_root(kind)
    paths = host_commands.list_data_dirs(connection, root)
    if target is not None:
        selected_path = data.for_target(target)
        paths = [path for path in paths if path == selected_path]
    if not paths:
        return []
    client = connection.client
    directories = {
        placement.container_name: PurePosixPath(data.for_target(placement))
        for placement in config.placements
        if placement.kind == kind and placement.host == host
    }
    managed = set(directories.values())
    references: set[PurePosixPath] = set()
    for item in client.containers.list(all=True):
        try:
            item.reload()
        except NotFound:
            continue
        if path := directories.get(item.name):
            references.add(path)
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
            _remove_data_directory(client, config.workspace_helper_image(host), root, path)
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
        i.target.id for i in containers.list_containers(connection.client, host, kind="workspace")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a maintenance command against Control Hosts")
    parser.add_argument(
        "action", choices=["sync-secrets", "sync-toolpack", "prune-data", "prune-deploy-keys"]
    )
    parser.add_argument("--host", help="operate on one Host (default: all configured Hosts)")
    parser.add_argument("--target", help="prune one workspace:NAME or service:NAME on --host")
    parser.add_argument("--apply", action="store_true", help="apply changes (default: preview)")
    parser.add_argument("--force", action="store_true", help="refill the Toolpack volume")
    args = parser.parse_args(argv)
    if args.force and args.action != "sync-toolpack":
        parser.error("--force requires sync-toolpack")
    if args.target is not None and (args.action != "prune-data" or args.host is None):
        parser.error("--target requires prune-data and --host")

    try:
        config = load_config()
        tokens = (
            load_tokens(config.required_providers()) if args.action == "prune-deploy-keys" else {}
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(describe_error(exc), file=sys.stderr)
        return 1
    if args.host is not None and args.host not in config.hosts:
        parser.error(f"unknown Host {args.host!r}")
    target = None
    if args.target is not None:
        kind, _, name = args.target.partition(":")
        if kind not in ("workspace", "service") or not name:
            parser.error("--target must be workspace:NAME or service:NAME")
        try:
            target = config.require_target(kind, name, args.host)
        except ResourceNotFound as exc:
            parser.error(str(exc))
    hosts = [args.host] if args.host is not None else sorted(config.hosts)
    secrets = (*tokens.values(), *config.secrets.values())

    def on_host(host: str) -> dict[str, object]:
        try:
            with acquire_host_lock(host), closing(HostConnection(host)) as connection:
                match args.action:
                    case "sync-secrets":
                        rows = sync_secrets(config, connection, apply=args.apply)
                    case "sync-toolpack":
                        rows = sync_toolpack(config, connection, apply=args.apply, force=args.force)
                    case "prune-data":
                        rows = prune_data(config, connection, target=target, apply=args.apply)
                    case _:
                        rows = prune_deploy_keys(config, connection, tokens, apply=args.apply)
                return {"host": host, "status": "ok", "items": rows}
        except ResourceConflict as exc:
            return {"host": host, "status": "busy", "error": str(exc)}
        except Exception as exc:
            return {"host": host, "status": "error", "error": redact(describe_error(exc), secrets)}

    with ThreadPoolExecutor() as executor:
        results = list(executor.map(on_host, hosts))
    print(json.dumps({"hosts": results}, indent=2))
    return int(any(row["status"] != "ok" for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
