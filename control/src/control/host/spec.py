"""Validated container specifications, without a Podman dependency."""

from __future__ import annotations

import re
from ipaddress import ip_address
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    model_validator,
)

_SECRET_NAME_RE = re.compile(r"^[a-zA-Z0-9._-]+$")
_VOLUME_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")
RESOURCE_DATA_PLACEHOLDER = "${RESOURCE_DATA}"


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _absolute_path(value: str) -> str:
    path = PurePosixPath(value)
    if not path.is_absolute():
        raise ValueError("must be an absolute path")
    if ".." in path.parts:
        raise ValueError("must not contain '..'")
    if "$" in value:
        raise ValueError("Compose variable interpolation is not supported")
    return str(path)


def _volume_source(value: str) -> str:
    if "$" not in value:
        return _absolute_path(value)
    if value == RESOURCE_DATA_PLACEHOLDER:
        return value
    prefix = f"{RESOURCE_DATA_PLACEHOLDER}/"
    if not value.startswith(prefix):
        raise ValueError(f"only {RESOURCE_DATA_PLACEHOLDER} may be used in volume sources")
    relative = value.removeprefix(prefix)
    path = PurePosixPath(relative)
    if not relative or path.is_absolute() or ".." in path.parts or str(path) != relative:
        raise ValueError(f"path below {RESOURCE_DATA_PLACEHOLDER} must be normalized")
    return value


def _secret_name(value: str) -> str:
    if not _SECRET_NAME_RE.fullmatch(value):
        raise ValueError("must be a valid Compose secret name")
    return value


def _volume_name(value: str) -> str:
    if not _VOLUME_NAME_RE.fullmatch(value):
        raise ValueError("must be a valid named volume")
    return value


def _host_ip(value: str) -> str:
    return str(ip_address(value))


type NonBlankString = Annotated[str, AfterValidator(_not_blank)]
type AbsolutePath = Annotated[str, AfterValidator(_absolute_path)]
type SecretName = Annotated[str, AfterValidator(_secret_name)]
type SecretId = Annotated[str, Field(pattern=r"^\d+$")]
type ImagePlatform = Literal["linux/amd64", "linux/arm64"]
type PullPolicy = Literal["always", "missing", "never"]
type RestartPolicy = Literal["no", "always", "on-failure", "unless-stopped"]


class UlimitSpec(BaseModel):
    """Soft and hard limits for one named resource."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    soft: StrictInt
    hard: StrictInt


class VolumeSpec(BaseModel):
    """One normalized Compose mount: a Host bind or a named Podman volume."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["bind", "volume"]
    source: NonBlankString
    target: AbsolutePath
    read_only: StrictBool = False

    @model_validator(mode="before")
    @classmethod
    def _expand_short_syntax(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        parts = value.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"volume {value!r} must be 'source:target' or 'source:target:ro|rw'")
        if len(parts) == 3 and parts[2] not in ("ro", "rw"):
            raise ValueError(f"volume {value!r} mode must be 'ro' or 'rw', got {parts[2]!r}")
        source = parts[0]
        # A leading '/' or the ${RESOURCE_DATA} placeholder marks a Host bind;
        # anything else is a named Podman volume.
        is_bind = source.startswith("/") or "$" in source
        return {
            "type": "bind" if is_bind else "volume",
            "source": source,
            "target": parts[1],
            "read_only": len(parts) == 3 and parts[2] == "ro",
        }

    @model_validator(mode="after")
    def _validate_source(self) -> Self:
        if self.type == "bind":
            _volume_source(self.source)
        else:
            _volume_name(self.source)
        return self

    def bind_source(self) -> str:
        return _absolute_path(self.source)

    @property
    def uses_resource_data(self) -> bool:
        return self.type == "bind" and (
            self.source == RESOURCE_DATA_PLACEHOLDER
            or self.source.startswith(f"{RESOURCE_DATA_PLACEHOLDER}/")
        )

    def resolve_data_path(self, data_path: str) -> Self:
        source = self.source
        if self.uses_resource_data:
            root = _absolute_path(data_path)
            relative = self.source.removeprefix(RESOURCE_DATA_PLACEHOLDER).removeprefix("/")
            source = root if not relative else f"{root}/{relative}"
        return self.model_copy(update={"source": source})


class SecretSpec(BaseModel):
    """Supported subset of Compose service secret long syntax."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: SecretName
    target: AbsolutePath | None = None
    uid: SecretId | None = None
    gid: SecretId | None = None
    mode: StrictInt = Field(default=0o444, ge=0, le=0o777)


class PortSpec(BaseModel):
    """Explicit Host IP; an omitted published port lets Podman allocate it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    target: StrictInt = Field(ge=1, le=65535)
    published: StrictInt | None = Field(default=None, ge=1, le=65535)
    host_ip: Annotated[str, AfterValidator(_host_ip)]
    protocol: Literal["tcp", "udp"] = "tcp"


class PublishedPort(PortSpec):
    """One actual Host binding reported by Podman."""

    published: StrictInt = Field(ge=1, le=65535)


def _unique_volumes(volumes: list[VolumeSpec]) -> list[VolumeSpec]:
    targets = [volume.target for volume in volumes]
    if len(targets) != len(set(targets)):
        raise ValueError("volume targets must be unique")
    # podman-py addresses named volumes by source, unlike its bind-mount list.
    sources = [volume.source for volume in volumes if volume.type == "volume"]
    if len(sources) != len(set(sources)):
        raise ValueError("named volume sources must be unique")
    return volumes


def _unique_ports(ports: list[PortSpec]) -> list[PortSpec]:
    destinations: set[tuple[int, str]] = set()
    for port in ports:
        destination = (port.target, port.protocol)
        if destination in destinations:
            raise ValueError(
                f"port target {port.target}/{port.protocol} is published more than once"
            )
        destinations.add(destination)
    return ports


type ContainerVolumes = Annotated[list[VolumeSpec], AfterValidator(_unique_volumes)]
type ContainerPorts = Annotated[list[PortSpec], AfterValidator(_unique_ports)]


class ContainerSpec(BaseModel):
    """Resolved supported subset of a Compose service."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    image: NonBlankString
    platform: ImagePlatform | None = None
    pull_policy: PullPolicy = "missing"
    network_mode: NonBlankString = "bridge"
    networks: list[NonBlankString] = Field(default_factory=list)
    restart: RestartPolicy = "no"
    privileged: bool = False
    cap_add: list[NonBlankString] = Field(default_factory=list)
    security_opt: list[NonBlankString] = Field(default_factory=list)
    ipc: NonBlankString | None = None
    pids_limit: StrictInt | None = None
    ulimits: dict[NonBlankString, UlimitSpec] = Field(default_factory=dict)
    volumes: ContainerVolumes = Field(default_factory=list)
    environment: dict[NonBlankString, str] = Field(default_factory=dict)
    secrets: list[SecretSpec] = Field(default_factory=list)
    devices: list[NonBlankString] = Field(default_factory=list)
    ports: ContainerPorts = Field(default_factory=list)
    shm_size: NonBlankString | None = None

    @model_validator(mode="after")
    def _check_networks(self) -> Self:
        if self.networks and self.network_mode != "bridge":
            raise ValueError("named networks require bridge network_mode")
        if len(set(self.networks)) != len(self.networks):
            raise ValueError("named networks must be unique")
        return self

    def resolve_data_path(self, data_path: str) -> Self:
        return self.model_copy(
            update={"volumes": [volume.resolve_data_path(data_path) for volume in self.volumes]}
        )

    def data_directories(self, data_path: str) -> list[str]:
        root = PurePosixPath(data_path)
        return [
            volume.source
            for volume in self.volumes
            if PurePosixPath(volume.source).is_relative_to(root)
        ]
