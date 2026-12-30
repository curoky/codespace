"""Deployment configuration schema and placement identities."""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Self

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    model_validator,
)

from control.config.options import (
    ContainerConfig,
    ContainerOptions,
    MountOptions,
)
from control.config.ports import Placement, PortMapping
from control.errors import ResourceNotFound

RUNTIME_DIR = Path("/tmp/codespace")  # noqa: S108 - private directory on the container tmpfs
CONFIG_PATH = RUNTIME_DIR / "config.yaml"
WEB_PORT = 8003
T3_PORT = 8040

RESOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
HOST_ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
REPOSITORY_RE = re.compile(r"^[\w.-]+(?:/[\w.-]+)+$")
GIT_URL_RE = re.compile(
    r"^(?:ssh://)?[\w.-]+@[a-z0-9][a-z0-9.-]*(?::\d+)?[:/][\w./~-]+?(?:\.git)?/?$"
)

WORKSPACE_MOUNT = "/workspace"
WORKSPACE_KEY_SECRET = "codespace_workspace_key"  # noqa: S105 - secret identifier
WORKSPACE_SSH_PORT = 22
LABEL_KIND = "codespace.kind"
LABEL_NAME = "codespace.name"
LABEL_IMAGE = "codespace.image"

type ResourceKind = Literal["workspace", "service"]
type GitProvider = Literal["github", "gitlab"]
type ResourceId = Annotated[str, Field(pattern=RESOURCE_ID_RE.pattern)]
type HostId = Annotated[str, Field(pattern=HOST_ID_RE.pattern)]


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


def _workspace_path(value: str) -> str:
    path = PurePosixPath(value)
    root = PurePosixPath(WORKSPACE_MOUNT)
    if ".." in path.parts:
        raise ValueError("must not contain '..'")
    if not path.is_absolute() or (path != root and root not in path.parents):
        raise ValueError(f"must be {WORKSPACE_MOUNT} or a path below it")
    return str(path)


type NonBlankString = Annotated[str, AfterValidator(_not_blank)]
type WorkspacePath = Annotated[str, AfterValidator(_workspace_path)]
type RepositoryPath = Annotated[str, Field(pattern=REPOSITORY_RE.pattern)]
type GitUrl = Annotated[str, Field(pattern=GIT_URL_RE.pattern)]


@dataclass(frozen=True, slots=True)
class Target:
    """One Host-scoped Workspace or Service instance."""

    kind: ResourceKind
    name: str
    host: str

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.name}@{self.host}"

    @property
    def container_name(self) -> str:
        if self.kind == "workspace":
            return f"space-{self.name}"
        return f"codespace-service-{self.name}"

    @property
    def ssh_alias(self) -> str:
        return f"{self.container_name}-{self.host}"

    @property
    def labels(self) -> dict[str, str]:
        return {LABEL_KIND: self.kind, LABEL_NAME: self.name}


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ProviderSource(FrozenModel):
    type: GitProvider
    repository: RepositoryPath
    args: list[NonBlankString] = Field(default_factory=list)
    checkout_path: WorkspacePath | None = None

    @property
    def clone_url(self) -> str:
        host = {"github": "github.com", "gitlab": "gitlab.com"}[self.type]
        return f"git@{host}:{self.repository}.git"

    @property
    def checkout_name(self) -> str:
        return self.repository.rsplit("/", 1)[-1].removesuffix(".git")

    def resolved_checkout_path(self) -> str:
        return self.checkout_path or _workspace_path(f"{WORKSPACE_MOUNT}/{self.checkout_name}")


class GitSource(FrozenModel):
    type: Literal["git"]
    url: GitUrl
    args: list[NonBlankString] = Field(default_factory=list)
    checkout_path: WorkspacePath | None = None

    @property
    def clone_url(self) -> str:
        return self.url

    @property
    def checkout_name(self) -> str:
        return re.split(r"[/:]", self.url.rstrip("/").removesuffix(".git"))[-1]

    def resolved_checkout_path(self) -> str:
        return self.checkout_path or _workspace_path(f"{WORKSPACE_MOUNT}/{self.checkout_name}")


type Source = Annotated[ProviderSource | GitSource, Field(discriminator="type")]


class HostConfig(FrozenModel):
    forward_environment: list[NonBlankString] = Field(default_factory=list)
    container: ContainerConfig | None = None


class ProjectDefaults(FrozenModel):
    encrypt: StrictBool = True
    toolpack_image: NonBlankString | None = None
    toolpack_volume: NonBlankString = "codespace-toolpack"
    container: ContainerConfig = Field(default_factory=dict)


class ProjectConfig(FrozenModel):
    encrypt: StrictBool | None = None
    description: NonBlankString | None = None
    source: list[Source] = Field(default_factory=list)
    hosts: dict[HostId, Placement]
    open_path: WorkspacePath | None = None
    container: ContainerConfig | None = None

    @model_validator(mode="after")
    def _validate_sources(self) -> Self:
        clone_urls: set[str] = set()
        paths: list[PurePosixPath] = []
        for item in self.source:
            if item.clone_url in clone_urls:
                raise ValueError(f"duplicate source {item.clone_url!r}")
            clone_urls.add(item.clone_url)
            path = PurePosixPath(item.resolved_checkout_path())
            if any(
                path == existing or path.is_relative_to(existing) or existing.is_relative_to(path)
                for existing in paths
            ):
                raise ValueError(f"overlapping checkout path {str(path)!r}")
            paths.append(path)
        return self

    def resolved_open_path(self) -> str:
        if self.open_path is not None:
            return self.open_path
        if self.source:
            return self.source[0].resolved_checkout_path()
        return WORKSPACE_MOUNT


class ServiceConfig(FrozenModel):
    hosts: dict[HostId, Placement]
    container: ContainerConfig = Field(default_factory=dict)


class Config(FrozenModel):
    """Complete immutable Codespace configuration."""

    hosts: dict[HostId, HostConfig]
    project_defaults: ProjectDefaults
    projects: dict[ResourceId, ProjectConfig] = Field(default_factory=dict)
    services: dict[ResourceId, ServiceConfig] = Field(default_factory=dict)
    secrets: dict[NonBlankString, NonBlankString] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def _validate_contracts(self) -> Self:
        if WORKSPACE_KEY_SECRET in self.secrets:
            raise ValueError(f"store {WORKSPACE_KEY_SECRET!r} in tools/csecret/secrets.json")
        if not isinstance(self.project_defaults.container.get("image"), str):
            raise ValueError("project_defaults.container.image is required")

        mac_ports = {WEB_PORT}
        remote_ports: dict[tuple[str, int, str], list[PortMapping]] = defaultdict(list)
        aliases: set[str] = set()
        for target, placement in self.placements.items():
            if target.host not in self.hosts:
                raise ValueError(f"{target.id} references an unknown host")
            endpoints = placement.endpoints
            if target.kind == "workspace":
                if not {WORKSPACE_SSH_PORT, T3_PORT} <= endpoints.keys():
                    raise ValueError(f"{target.id} must forward SSH and T3 to Mac")
                if target.ssh_alias in aliases:
                    raise ValueError(f"duplicate SSH alias {target.ssh_alias}")
                aliases.add(target.ssh_alias)
            for entry in endpoints.values():
                if entry.local in mac_ports:
                    raise ValueError(f"duplicate local port {entry.local} at {target.id}")
                mac_ports.add(entry.local)
            resolved = self.resolved_container(target)
            if "image" not in resolved:
                raise ValueError(f"missing container.image for {target.id!r}")
            if placement.ports and resolved.get("network_mode") in {"host", "none"}:
                raise ValueError(f"{target.id} needs a network that supports published ports")
            for port in placement.ports:
                key = (target.host, port.published, port.protocol)
                if any(port.overlaps(other) for other in remote_ports[key]):
                    raise ValueError(
                        f"duplicate Host {port.protocol.upper()} port {port.published} "
                        f"on {target.host}"
                    )
                remote_ports[key].append(port)
        return self

    @cached_property
    def placements(self) -> dict[Target, Placement]:
        return {
            Target(kind, name, host): placement
            for kind, resources in (("workspace", self.projects), ("service", self.services))
            for name, resource in resources.items()
            for host, placement in resource.hosts.items()
        }

    def require_target(self, kind: ResourceKind, name: str, host: str) -> Target:
        configured: ProjectConfig | ServiceConfig | None = (
            self.projects.get(name) if kind == "workspace" else self.services.get(name)
        )
        label = "project" if kind == "workspace" else "service"
        if configured is None:
            raise ResourceNotFound(f"unknown {label}: {name}")
        if host not in configured.hosts:
            raise ResourceNotFound(
                f"host {host!r} is not configured for {label} {name!r}; "
                f"allowed: {sorted(configured.hosts)}"
            )
        return Target(kind, name, host)

    def resolved_container(self, target: Target) -> ContainerOptions:
        host_container = self.hosts[target.host].container
        project = self.projects[target.name] if target.kind == "workspace" else None
        if project is not None:
            layers = (self.project_defaults.container, host_container, project.container)
        else:
            layers = (host_container, self.services[target.name].container)

        container: ContainerOptions = {}
        environment: dict[str, str] = {}
        mounts: list[MountOptions] = []
        for layer in layers:
            if layer is None:
                continue
            container.update({key: value for key, value in layer.items() if value is not None})
            environment.update(layer.get("environment", {}))
            mounts.extend(layer.get("mounts", []))

        targets: set[str] = set()
        volumes: set[str] = set()
        for mount in mounts:
            mount_target = "/" + str(PurePosixPath(mount["target"])).lstrip("/")
            if mount_target in targets:
                raise ValueError(f"{target.id} has duplicate mount target {mount_target!r}")
            targets.add(mount_target)
            if mount["type"] == "volume":
                source = mount["source"]
                if source in volumes:
                    raise ValueError(f"{target.id} has duplicate volume source {source!r}")
                volumes.add(source)

        if "mounts" in container:
            container["mounts"] = mounts
        if project is not None:
            encrypt = self.project_defaults.encrypt if project.encrypt is None else project.encrypt
            environment["CODESPACE_WORKSPACE_ENCRYPT"] = "true" if encrypt else "false"
        if environment or "environment" in container:
            container["environment"] = environment
        placement = self.placements[target]
        if placement.ports:
            container["ports"] = placement.podman_bindings()
        return copy.deepcopy(container)

    def container_image(self, target: Target) -> str:
        image = self.resolved_container(target).get("image")
        if not isinstance(image, str) or not image.strip():
            raise ValueError(f"missing container.image for {target.id!r}")
        return image

    def required_providers(self) -> set[GitProvider]:
        return {
            source.type
            for project in self.projects.values()
            for source in project.source
            if isinstance(source, ProviderSource)
        }

    def open_path(self, project: str) -> str:
        return self.projects[project].resolved_open_path()

    def workspace_helper_image(self, host: str) -> str:
        host_container = self.hosts[host].container or {}
        image = host_container.get("image", self.project_defaults.container.get("image"))
        if not isinstance(image, str) or not image.strip():
            raise ValueError(f"missing default workspace image for host {host!r}")
        return image


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Read and validate the decrypted runtime YAML configuration."""
    try:
        raw = yaml.safe_load(path.read_bytes())
    except yaml.MarkedYAMLError as exc:
        # The YAML exception includes lines of the private configuration.
        line = f" at line {exc.problem_mark.line + 1}" if exc.problem_mark else ""
        raise ValueError(f"invalid YAML in {path}{line}") from None
    return Config.model_validate(raw)
