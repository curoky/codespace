"""Fixed Mac entry points and their Podman publications."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from ipaddress import ip_address
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt, TypeAdapter
from pydantic.dataclasses import dataclass as validated_dataclass

type Port = Annotated[StrictInt, Field(ge=1, le=65535)]


@validated_dataclass(
    frozen=True, slots=True, config=ConfigDict(extra="forbid", hide_input_in_errors=True)
)
class PublishedPort:
    target: Port
    published: Annotated[int, Field(ge=0, le=65535)] = 0
    host_ip: str = ""
    protocol: Literal["tcp", "udp", "sctp"] = "tcp"

    def __post_init__(self) -> None:
        if self.host_ip:
            object.__setattr__(self, "host_ip", str(ip_address(self.host_ip)))

    def overlaps(self, other: PublishedPort) -> bool:
        if not self.host_ip or not other.host_ip:
            return True
        one, two = ip_address(self.host_ip), ip_address(other.host_ip)
        return one == two or (
            one.version == two.version and (one.is_unspecified or two.is_unspecified)
        )


@dataclass(frozen=True, slots=True)
class Endpoint:
    local: int
    publication: PublishedPort

    @property
    def ssh_forward(self) -> str:
        pub = self.publication
        address = {"": "127.0.0.1", "0.0.0.0": "127.0.0.1", "::": "::1"}.get(  # noqa: S104
            pub.host_ip, pub.host_ip
        )
        if ":" in address:
            address = f"[{address}]"
        return f"0.0.0.0:{self.local}:{address}:{pub.published}"

    def matches(self, ports: list[PublishedPort]) -> bool:
        expected = self.publication
        return any(
            (p.protocol, p.target, p.published) == ("tcp", expected.target, expected.published)
            and (p.host_ip or "0.0.0.0") == (expected.host_ip or "0.0.0.0")  # noqa: S104
            for p in ports
        )


_PORT_DECLARATION = TypeAdapter(PublishedPort)


def _compose_port(item: object) -> PublishedPort:
    if not isinstance(item, dict):
        if not isinstance(item, str | int):
            raise ValueError("expected a Compose port declaration")
        spec, _, protocol = str(item).partition("/")
        fields = spec.rsplit(":", 2)
        item = {
            "target": int(fields[-1]),
            "published": int(fields[-2] or 0) if len(fields) > 1 else 0,
            "host_ip": fields[0].strip("[]") if len(fields) == 3 else "",
            "protocol": protocol or "tcp",
        }
    return _PORT_DECLARATION.validate_python(item)


@dataclass(slots=True)
class PlacementPorts:
    endpoints: dict[int, Endpoint]
    publications: list[PublishedPort]

    def podman_bindings(self) -> dict[str, list[int | tuple[str, int]]]:
        bindings = defaultdict(list)
        for p in self.publications:
            bindings[f"{p.target}/{p.protocol}"].append(
                (p.host_ip, p.published) if p.host_ip else p.published
            )
        return dict(bindings)


def plan_placement(local_ports: dict[int, int], raw: object) -> PlacementPorts:
    if not isinstance(raw, list):
        raise ValueError("container.ports must be a Compose list")
    entries = {}
    publications = []
    for item in raw:
        pub = _compose_port(item)
        if pub.protocol == "tcp" and pub.target in local_ports:
            if pub.target in entries:
                raise ValueError(f"multiple Host publications for fixed endpoint {pub.target}/tcp")
            local = local_ports[pub.target]
            pub = replace(pub, published=pub.published or local)
            entries[pub.target] = Endpoint(local, pub)
        publications.append(pub)
    for port, local in local_ports.items():
        if port not in entries:
            pub = PublishedPort(port, local, "127.0.0.1")
            entries[port] = Endpoint(local, pub)
            publications.append(pub)
    return PlacementPorts(entries, publications)
