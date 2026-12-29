"""Read-only discovery and inspection of managed Podman containers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from ipaddress import ip_address
from typing import cast

from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import NotFound

from control.shared.config import (
    LABEL_IMAGE,
    LABEL_KIND,
    LABEL_NAME,
    RESOURCE_ID_RE,
    ResourceKind,
    Target,
)


@dataclass(frozen=True, slots=True)
class PublishedPort:
    target: int
    published: int
    host_ip: str
    protocol: str


@dataclass(frozen=True, slots=True)
class ContainerInfo:
    """Normalized runtime state for one managed Workspace or Service container."""

    kind: ResourceKind
    name: str
    host: str
    container_id: str
    image: str
    status: str
    ip: str | None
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
    candidates: list[tuple[Target, Container, str]] = []
    for item in found:
        labels = item.labels
        item_kind = labels.get(LABEL_KIND)
        item_name = labels.get(LABEL_NAME)
        if (
            item_kind not in {"workspace", "service"}
            or not isinstance(item_name, str)
            or not RESOURCE_ID_RE.fullmatch(item_name)
        ):
            continue
        target = Target(cast("ResourceKind", item_kind), item_name, host)
        if item.name != target.container_name:
            continue
        candidates.append((target, item, container_status(item)))

    running_ids = [cast("str", item.id) for _t, item, status in candidates if status == "running"]
    inspected_map: dict[str, Container | None] = {}
    if len(running_ids) == 1:
        cid = running_ids[0]
        try:
            inspected_map[cid] = client.containers.get(cid)
        except NotFound:
            inspected_map[cid] = None
    elif len(running_ids) > 1:

        def _inspect(cid: str) -> tuple[str, Container | None]:
            try:
                return cid, client.containers.get(cid)
            except NotFound:
                return cid, None

        with ThreadPoolExecutor(max_workers=min(8, len(running_ids))) as pool:
            inspected_map = dict(pool.map(_inspect, running_ids))

    items: list[ContainerInfo] = []
    for target, item, status in candidates:
        cid = cast("str", item.id)
        ip: str | None = None
        ports = published_ports(item)
        if status == "running":
            inspected = inspected_map.get(cid)
            if inspected is None:
                continue
            status = container_status(inspected)
            if status == "running":
                ip = container_ip(inspected)
            ports = published_ports(inspected)
        items.append(
            ContainerInfo(
                kind=target.kind,
                name=target.name,
                host=host,
                container_id=cid,
                image=item.labels.get(LABEL_IMAGE, ""),
                status=status,
                ip=ip,
                published_ports=ports,
            )
        )
    return sorted(items, key=lambda info: (info.kind, info.name))


def container_status(container: Container) -> str:
    state = container.attrs["State"]
    return cast("str", state if isinstance(state, str) else state["Status"])


def container_ip(container: Container, *, ipv4_only: bool = False) -> str | None:
    networks = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
    fields = ("IPAddress",) if ipv4_only else ("IPAddress", "GlobalIPv6Address")
    for name in sorted(networks, key=lambda key: (key != "podman", key)):
        for field_name in fields:
            try:
                address = ip_address(networks[name].get(field_name, ""))
            except ValueError:
                continue
            if not address.is_loopback and not address.is_unspecified:
                return str(address)
    return None


def published_ports(container: Container) -> list[PublishedPort]:
    """Read actual Host port bindings from Libpod list or inspect attributes."""
    ports: list[PublishedPort] = []
    if "NetworkSettings" in container.attrs:
        for destination, bindings in (
            container.attrs["NetworkSettings"].get("Ports") or {}
        ).items():
            target, protocol = destination.split("/")
            for binding in bindings or []:
                ports.append(
                    PublishedPort(
                        target=int(target),
                        published=int(binding["HostPort"]),
                        host_ip=str(binding["HostIp"]),
                        protocol=protocol,
                    )
                )
    else:
        for binding in container.attrs.get("Ports") or []:
            if not binding.get("host_port"):
                continue
            for offset in range(int(binding.get("range", 1))):
                ports.append(
                    PublishedPort(
                        target=int(binding["container_port"]) + offset,
                        published=int(binding["host_port"]) + offset,
                        host_ip=str(binding["host_ip"]),
                        protocol=str(binding["protocol"]),
                    )
                )
    return sorted(ports, key=lambda p: (p.target, p.protocol, p.host_ip, p.published))
