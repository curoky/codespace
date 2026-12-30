"""Fixed Mac entry points and their Podman publications."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt
from pydantic.dataclasses import dataclass as validated_dataclass

type Port = Annotated[StrictInt, Field(ge=1, le=65535)]
type MacPort = Annotated[StrictInt, Field(ge=1024, le=65535)]

_VALIDATION = ConfigDict(extra="forbid", hide_input_in_errors=True)


@validated_dataclass(frozen=True, slots=True, config=_VALIDATION)
class PublishedPort:
    target: Port
    published: Port
    host_ip: str = ""
    protocol: Literal["tcp", "udp", "sctp"] = "tcp"

    def __post_init__(self) -> None:
        if self.host_ip:
            object.__setattr__(self, "host_ip", str(ip_address(self.host_ip)))


@validated_dataclass(frozen=True, slots=True, config=_VALIDATION)
class PortMapping(PublishedPort):
    host_ip: Annotated[str, Field(min_length=1)] = "127.0.0.1"
    local: MacPort | None = None

    def __post_init__(self) -> None:
        PublishedPort.__post_init__(self)
        if self.local is not None and self.protocol != "tcp":
            raise ValueError("only TCP ports can be forwarded to Mac")

    def overlaps(self, other: PortMapping) -> bool:
        one, two = ip_address(self.host_ip), ip_address(other.host_ip)
        return one == two or (
            one.version == two.version and (one.is_unspecified or two.is_unspecified)
        )


@dataclass(frozen=True, slots=True)
class Endpoint:
    local: int
    publication: PortMapping

    @property
    def ssh_forward(self) -> str:
        pub = self.publication
        address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(  # noqa: S104
            pub.host_ip, pub.host_ip
        )
        if ":" in address:
            address = f"[{address}]"
        return f"0.0.0.0:{self.local}:{address}:{pub.published}"

    def matches(self, ports: list[PublishedPort]) -> bool:
        expected = self.publication
        return any(
            (p.protocol, p.target, p.published) == ("tcp", expected.target, expected.published)
            and (p.host_ip or "0.0.0.0") == expected.host_ip  # noqa: S104
            for p in ports
        )


@validated_dataclass(frozen=True, slots=True, config=_VALIDATION)
class Placement:
    ports: tuple[PortMapping, ...] = ()

    def __post_init__(self) -> None:
        forwarded = [port.target for port in self.ports if port.local is not None]
        if len(forwarded) != len(set(forwarded)):
            raise ValueError("multiple Mac forwards for the same container TCP port")

    @property
    def endpoints(self) -> dict[int, Endpoint]:
        return {
            port.target: Endpoint(port.local, port) for port in self.ports if port.local is not None
        }

    def podman_bindings(self) -> dict[str, list[tuple[str, int]]]:
        bindings = defaultdict(list)
        for port in self.ports:
            bindings[f"{port.target}/{port.protocol}"].append((port.host_ip, port.published))
        return dict(bindings)
