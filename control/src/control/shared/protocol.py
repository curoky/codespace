"""Messages exchanged over the private tunnel HTTP API."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from control.shared.config import ResourceKind, Target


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


class Forward(BaseModel):
    container_id: str
    target_port: int
    local_port: int | None = None
    error: str | None = None
    publication: PublishedPort | None = None
    ssh_route: bool = False


class HostView(BaseModel):
    host: str
    management: bool = False
    forwarding: bool = False
    verified: bool = False
    error: str | None = None
    containers: list[ContainerInfo] = Field(default_factory=list)
    forwards: list[Forward] = Field(default_factory=list)


class EndpointResult(BaseModel):
    status: Literal["ready", "pending", "error", "gone", "released"]
    container_id: str
    local_port: int | None = None
    error: str | None = None
