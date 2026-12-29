"""Read-only discovery and inspection of managed Podman containers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from podman import PodmanClient
from podman.domain.containers import Container

from control.shared.config import (
    LABEL_IMAGE,
    LABEL_KIND,
    LABEL_NAME,
    RESOURCE_ID_RE,
    ResourceKind,
    Target,
)
from control.shared.ports import PublishedPort


@dataclass(frozen=True, slots=True)
class ContainerInfo:
    """Normalized runtime state for one managed Workspace or Service container."""

    kind: ResourceKind
    name: str
    host: str
    container_id: str
    image: str
    status: str
    published_ports: list[PublishedPort] = field(default_factory=list)

    @property
    def target(self) -> Target:
        return Target(self.kind, self.name, self.host)


def list_containers(
    client: PodmanClient,
    host: str,
    *,
    kind: ResourceKind | None = None,
) -> list[ContainerInfo]:
    label_filter = f"{LABEL_KIND}={kind}" if kind is not None else LABEL_KIND
    found = client.containers.list(all=True, filters={"label": label_filter})
    items = []
    for item in found:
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
                target.kind,
                target.name,
                host,
                cast("str", item.id),
                labels[LABEL_IMAGE],
                item.attrs["State"],
                _listed_ports(item),
            )
        )
    return sorted(items, key=lambda info: (info.kind, info.name))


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
