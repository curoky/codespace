"""Container operations and inventory over the forwarded Podman API."""

from __future__ import annotations

import json
import posixpath
from collections.abc import Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any, cast

from podman import PodmanClient
from podman.api.output_utils import demux_output
from podman.domain.containers import Container
from podman.errors import ImageNotFound, NotFound, PodmanError

from control.config.options import (
    ContainerOptions,
    PullPolicy,
    container_secret_names,
)
from control.config.ports import PublishedPort
from control.config.schema import (
    LABEL_IMAGE,
    LABEL_KIND,
    LABEL_NAME,
    RESOURCE_ID_RE,
    ResourceKind,
    Target,
)
from control.errors import ResourceNotFound

_PULL_TIMEOUT = 15 * 60.0
_LOG_TAIL = 2000


def find_container(client: PodmanClient, target: Target) -> Container | None:
    try:
        found = client.containers.get(target.container_name)
    except NotFound:
        return None
    if any(found.labels.get(key) != value for key, value in target.labels.items()):
        raise RuntimeError(
            f"container {target.container_name!r} exists without the required Codespace labels"
        )
    return found


def require_container(client: PodmanClient, target: Target) -> Container:
    found = find_container(client, target)
    if found is None:
        raise ResourceNotFound(
            f"{target.kind} container {target.container_name!r} not found on host {target.host!r}"
        )
    return found


def require_dependencies(client: PodmanClient, options: Mapping[str, Any]) -> None:
    for name in options.get("networks", {}):
        if not client.networks.exists(name):
            raise RuntimeError(f"Podman network {name!r} must be created on the Host")
    for secret in container_secret_names(options):
        if not client.secrets.exists(secret):
            raise RuntimeError(
                f"Podman secret {secret!r} is not registered on the host; "
                "run task control:maintenance -- sync-secrets --apply first"
            )


def pull_image(
    client: PodmanClient,
    image: str,
    policy: PullPolicy = "always",
    *,
    platform: str | None = None,
    timeout: float = _PULL_TIMEOUT,
) -> None:
    with closing(
        PodmanClient(
            base_url=client.api.base_url.geturl(),
            version=client.api.version,
            timeout=timeout,
        )
    ) as pull_client:
        events = cast(
            "Iterator[dict[str, str]]",
            pull_client.images.pull(
                image, stream=True, decode=True, policy=policy, platform=platform
            ),
        )
        for event in events:
            if error := event.get("error"):
                raise PodmanError(f"failed to pull {image}: {error}")


def create_container(
    client: PodmanClient,
    target: Target,
    image: str,
    options: ContainerOptions,
) -> Container:
    run_options: ContainerOptions = {
        **options,
        "name": target.container_name,
        "labels": {**target.labels, LABEL_IMAGE: image},
    }
    created = client.containers.create(image, **run_options)
    created.start()
    if target.kind == "service":
        created.reload()
        if created.status != "running":
            state = created.attrs["State"]
            raise RuntimeError(
                f"container {created.name} failed to start: "
                f"{created.status} (exit {state['ExitCode']})"
            )
    return created


def exec_container(
    client: PodmanClient,
    container_id: str,
    command: list[str],
    *,
    timeout: float = 60.0,
) -> tuple[int, str, str]:
    """Run a Workspace command as x against the selected container ID."""
    # podman-py's Container.exec_run addresses the container by name.
    with closing(
        PodmanClient(
            base_url=client.api.base_url.geturl(),
            version=client.api.version,
            timeout=timeout,
        )
    ) as exec_client:
        api = exec_client.api
        session = api.post(
            f"/containers/{container_id}/exec",
            data=json.dumps(
                {"AttachStdout": True, "AttachStderr": True, "Cmd": command, "User": "x"}
            ),
        )
        session.raise_for_status()
        exec_id = session.json()["Id"]
        output = api.post(f"/exec/{exec_id}/start", data='{"Detach": false, "Tty": false}')
        output.raise_for_status()
        status = api.get(f"/exec/{exec_id}/json")
        status.raise_for_status()
        stdout, stderr = demux_output(output.content)
        return (
            status.json()["ExitCode"],
            (stdout or b"").decode("utf-8", "replace"),
            (stderr or b"").decode("utf-8", "replace"),
        )


def container_logs(container: Container) -> str:
    result = container.logs(
        stdout=True,
        stderr=True,
        stream=False,
        timestamps=True,
        tail=_LOG_TAIL,
    )
    raw = b"".join(cast("Iterator[bytes]", result))
    return raw.decode("utf-8", "replace")


def remove_data_directory(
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
        pull_image(client, image, "missing", timeout=60.0)
        helper = client.containers.create(image, **options)
    try:
        helper.start()
        exit_code = helper.wait()
        if exit_code != 0:
            detail = container_logs(helper).strip()
            raise RuntimeError(f"failed to remove {target_path!r} ({exit_code}): {detail}")
    finally:
        helper.remove(force=True)


@dataclass(frozen=True, slots=True)
class ContainerInfo:
    """Normalized runtime state for one managed Workspace or Service container."""

    target: Target
    container_id: str
    image: str
    status: str
    published_ports: list[PublishedPort] = field(default_factory=list)


def list_containers(
    client: PodmanClient,
    host: str,
    *,
    kind: ResourceKind | None = None,
    names: set[str] | None = None,
) -> list[ContainerInfo]:
    label_filter = f"{LABEL_KIND}={kind}" if kind is not None else LABEL_KIND
    found = client.containers.list(all=True, filters={"label": label_filter})
    items = []
    for item in found:
        if names is not None and item.name not in names:
            continue
        labels = item.labels
        item_kind = labels.get(LABEL_KIND)
        item_name = labels.get(LABEL_NAME)
        if (
            item_kind not in {"workspace", "service"}
            or not isinstance(item_name, str)
            or not RESOURCE_ID_RE.fullmatch(item_name)
        ):
            raise ValueError(f"invalid Codespace labels on {item.name!r}")
        target = Target(cast("ResourceKind", item_kind), item_name, host)
        if item.name != target.container_name:
            raise ValueError(f"{item.name!r} has Codespace labels for {target.container_name!r}")
        items.append(
            ContainerInfo(
                target,
                cast("str", item.id),
                labels[LABEL_IMAGE],
                item.attrs["State"],
                _listed_ports(item),
            )
        )
    return sorted(items, key=lambda info: (info.target.kind, info.target.name))


def _listed_ports(container: Container) -> list[PublishedPort]:
    return [
        PublishedPort(
            binding["container_port"] + offset,
            binding["host_port"] + offset,
            binding.get("host_ip") or "",
            binding["protocol"],
        )
        for binding in container.attrs.get("Ports") or []
        if binding.get("host_port")
        for offset in range(binding.get("range", 1))
    ]


def inspected_ports(container: Container) -> list[PublishedPort]:
    ports = []
    for destination, bindings in (container.attrs["NetworkSettings"]["Ports"] or {}).items():
        target, protocol = destination.split("/")
        for binding in bindings or []:
            ports.append(
                PublishedPort(int(target), int(binding["HostPort"]), binding["HostIp"], protocol)
            )
    return ports
