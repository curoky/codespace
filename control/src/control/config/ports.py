"""Workspace and Service access paths and their Podman publications."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv6Address, ip_address
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt
from pydantic.dataclasses import dataclass as validated_dataclass

from control.config.options import ContainerConfig

type Port = Annotated[StrictInt, Field(ge=1, le=65535)]
type MacPort = Annotated[StrictInt, Field(ge=1024, le=65535)]

_VALIDATION = ConfigDict(extra="forbid", hide_input_in_errors=True)


class DataTunnel(StrEnum):
    HOST = "host"
    JUMP = "jump"


@validated_dataclass(frozen=True, slots=True, config=_VALIDATION)
class PublishedPort:
    target: Port
    published: Port
    host_ip: str = ""
    protocol: Literal["tcp", "udp", "sctp"] = "tcp"

    def __post_init__(self) -> None:
        if self.host_ip:
            address = ip_address(self.host_ip)
            if isinstance(address, IPv6Address) and address.scope_id is not None:
                raise ValueError("Host bind addresses cannot include an IPv6 zone")
            object.__setattr__(self, "host_ip", str(address))


@validated_dataclass(frozen=True, slots=True, config=_VALIDATION)
class PortMapping(PublishedPort):
    host_ip: Annotated[str, Field(min_length=1)] = "127.0.0.1"
    local: MacPort | None = None
    access: Literal["direct", "jump"] | None = None

    def __post_init__(self) -> None:
        PublishedPort.__post_init__(self)
        if (self.local is not None or self.access is not None) and self.protocol != "tcp":
            raise ValueError("only TCP ports can have a Mac endpoint")
        if self.access is not None:
            address = ip_address(self.host_ip)
            if (
                address.is_loopback
                or address.is_unspecified
                or address.is_link_local
                or address.is_multicast
            ):
                raise ValueError("direct and jump access require a reachable Host bind address")
        if self.access == "direct" and self.local is not None:
            raise ValueError("direct access uses the published port without a local forward")

    @property
    def endpoint(self) -> Endpoint | None:
        if self.local is not None:
            tunnel = DataTunnel.JUMP if self.access == "jump" else DataTunnel.HOST
            return Endpoint(self, "127.0.0.1", self.local, tunnel=tunnel)
        if self.access is not None:
            return Endpoint(self, self.host_ip, self.published, proxy_jump=self.access == "jump")
        return None

    def overlaps(self, other: PortMapping) -> bool:
        one, two = ip_address(self.host_ip), ip_address(other.host_ip)
        return one == two or (
            one.version == two.version and (one.is_unspecified or two.is_unspecified)
        )


@dataclass(frozen=True, slots=True)
class Endpoint:
    publication: PortMapping
    address: str
    port: int
    tunnel: DataTunnel | None = None
    proxy_jump: bool = False

    @property
    def ssh_forward(self) -> str:
        if self.tunnel is None:
            raise ValueError("endpoint does not use a data tunnel")
        pub = self.publication
        address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(  # noqa: S104
            pub.host_ip, pub.host_ip
        )
        if ":" in address:
            address = f"[{address}]"
        return f"0.0.0.0:{self.port}:{address}:{pub.published}"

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
    container: ContainerConfig | None = None

    def __post_init__(self) -> None:
        endpoints = [port.target for port in self.ports if port.endpoint is not None]
        if len(endpoints) != len(set(endpoints)):
            raise ValueError("multiple Mac endpoints for the same container TCP port")

    @property
    def endpoints(self) -> dict[int, Endpoint]:
        return {
            port.target: endpoint for port in self.ports if (endpoint := port.endpoint) is not None
        }

    def podman_bindings(self) -> dict[str, list[tuple[str, int]]]:
        bindings = defaultdict(list)
        for port in self.ports:
            bindings[f"{port.target}/{port.protocol}"].append((port.host_ip, port.published))
        return dict(bindings)
