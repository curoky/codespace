"""Single-file configuration schema and placement resolution."""

from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath
from typing import Annotated

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    model_validator,
)

from control.host.spec import (
    ContainerPorts,
    ContainerSpec,
    ContainerVolumes,
    ImagePlatform,
    NonBlankString,
    PullPolicy,
    RestartPolicy,
    SecretSpec,
    UlimitSpec,
    VolumeSpec,
)
from control.resources import HostId, Resource, ResourceId, ResourceNotFound
from control.services import ServiceSpec
from control.workspaces import (
    WORKSPACE_KEY_SECRET,
    WORKSPACE_MOUNT,
    Source,
    WorkspacePath,
    WorkspaceSpec,
    workspace_path,
)

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml.gpg"

type TcpPort = Annotated[StrictInt, Field(ge=1, le=65535)]
type RemoteTunnelPorts = list[TcpPort]
type PublishedTunnelKey = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,4}@[^@]+$")]
type LocalTunnelPort = Annotated[StrictInt, Field(ge=1024, le=65535)]


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ContainerLayer(FrozenModel):
    """Nullable overrides with key-merged environment and source/target-merged volumes.

    Null inherits. Other fields replace, including empty collections; empty volumes
    clear inherited mounts, while an empty environment preserves inherited keys.
    """

    image: NonBlankString | None = None
    platform: ImagePlatform | None = None
    pull_policy: PullPolicy | None = None
    network_mode: NonBlankString | None = None
    networks: list[NonBlankString] | None = None
    restart: RestartPolicy | None = None
    privileged: bool | None = None
    cap_add: list[NonBlankString] | None = None
    security_opt: list[NonBlankString] | None = None
    ipc: NonBlankString | None = None
    pids_limit: StrictInt | None = None
    ulimits: dict[NonBlankString, UlimitSpec] | None = None
    volumes: ContainerVolumes | None = None
    environment: dict[NonBlankString, str] | None = None
    secrets: list[SecretSpec] | None = None
    devices: list[NonBlankString] | None = None
    ports: ContainerPorts | None = None
    shm_size: NonBlankString | None = None


def _resolve_container(*layers: ContainerLayer | None) -> ContainerSpec:
    merged: dict[str, object] = {}
    environment: dict[str, str] = {}
    volumes: list[VolumeSpec] = []
    for layer in layers:
        if layer is None:
            continue
        merged.update(layer.model_dump(exclude_none=True, exclude={"environment", "volumes"}))
        environment.update(layer.environment or {})
        if layer.volumes is None:
            continue
        if not layer.volumes:
            volumes.clear()
        for volume in layer.volumes:
            for index, current in enumerate(volumes):
                if current.source == volume.source or current.target == volume.target:
                    volumes[index] = volume
                    break
            else:
                volumes.append(volume)
    return ContainerSpec.model_validate({**merged, "environment": environment, "volumes": volumes})


class HostConfig(FrozenModel):
    """Placement settings for one SSH Host."""

    forward_environment: list[NonBlankString] = Field(default_factory=list)
    container: ContainerLayer | None = None


class ProjectDefaults(FrozenModel):
    toolpack_image: NonBlankString | None = None
    encrypted: bool = False
    tunnel_remote_ports: RemoteTunnelPorts = Field(default_factory=list)
    container: ContainerLayer = Field(default_factory=ContainerLayer)


class ProjectConfig(FrozenModel):
    description: NonBlankString | None = None
    source: list[Source]
    hosts: list[HostId]
    open_path: WorkspacePath | None = None
    encrypted: bool | None = None
    tunnel_remote_ports: RemoteTunnelPorts | None = None
    tunnel_local_ports: dict[PublishedTunnelKey, LocalTunnelPort] = Field(default_factory=dict)
    container: ContainerLayer | None = None

    @model_validator(mode="after")
    def _validate_sources(self) -> ProjectConfig:
        clone_urls: set[str] = set()
        checkout_paths: list[PurePosixPath] = []
        for source in self.source:
            if source.clone_url in clone_urls:
                raise ValueError(f"duplicate source {source.clone_url!r}")
            clone_urls.add(source.clone_url)
            checkout_path = PurePosixPath(source.resolved_checkout_path())
            if any(
                checkout_path == existing
                or checkout_path.is_relative_to(existing)
                or existing.is_relative_to(checkout_path)
                for existing in checkout_paths
            ):
                raise ValueError(f"overlapping checkout path {str(checkout_path)!r}")
            checkout_paths.append(checkout_path)
        return self

    def resolved_open_path(self) -> str:
        if self.open_path is not None:
            return self.open_path
        if self.source:
            return self.source[0].resolved_checkout_path()
        return workspace_path(WORKSPACE_MOUNT)


class ServiceConfig(FrozenModel):
    hosts: list[HostId]
    tunnel_remote_ports: RemoteTunnelPorts = Field(default_factory=list)
    container: ContainerLayer = Field(default_factory=ContainerLayer)


class Config(FrozenModel):
    """Complete immutable Codespace configuration."""

    hosts: dict[HostId, HostConfig]
    project_defaults: ProjectDefaults
    projects: dict[ResourceId, ProjectConfig] = Field(default_factory=dict)
    services: dict[ResourceId, ServiceConfig] = Field(default_factory=dict)
    secrets: dict[NonBlankString, NonBlankString] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def _validate_contracts(self) -> Config:
        if self.project_defaults.container.image is None:
            raise ValueError("project_defaults.container.image is required")
        fixed_ports: set[int] = set()
        for project_id, project in self.projects.items():
            for endpoint, port in project.tunnel_local_ports.items():
                published, _, host = endpoint.partition("@")
                if int(published) > 65535 or host not in project.hosts:
                    raise ValueError(
                        f"invalid tunnel_local_ports endpoint {endpoint!r} for {project_id!r}"
                    )
                if port in fixed_ports:
                    raise ValueError(f"duplicate local tunnel port {port}")
                fixed_ports.add(port)
            for host in project.hosts:
                if host not in self.hosts:
                    raise ValueError(f"project {project_id!r} references unknown host {host!r}")
                resolved = self.resolved_project_container(project_id, host)
                if self.project_encrypted(project_id) and not any(
                    secret.source == WORKSPACE_KEY_SECRET for secret in resolved.secrets
                ):
                    raise ValueError(
                        f"encrypted project {project_id!r} must mount secret "
                        f"{WORKSPACE_KEY_SECRET!r} in container config"
                    )
            if self.project_encrypted(project_id) and WORKSPACE_KEY_SECRET not in self.secrets:
                raise ValueError(
                    f"encrypted project {project_id!r} requires secret {WORKSPACE_KEY_SECRET!r}"
                )
        for service_id, service in self.services.items():
            for host in service.hosts:
                if host not in self.hosts:
                    raise ValueError(f"service {service_id!r} references unknown host {host!r}")
                self.resolved_service_container(service_id, host)
        return self

    def resolved_project_container(self, project: str, host: str) -> ContainerSpec:
        configured = self.projects[project]
        return _resolve_container(
            self.project_defaults.container,
            self.hosts[host].container,
            configured.container,
        )

    def resolved_service_container(self, service: str, host: str) -> ContainerSpec:
        configured = self.services[service]
        return _resolve_container(
            self.hosts[host].container,
            configured.container,
        )

    def project_tunnel_remote_ports(self, project: str) -> list[int]:
        ports = self.projects[project].tunnel_remote_ports
        return self.project_defaults.tunnel_remote_ports if ports is None else ports

    def project_encrypted(self, project: str) -> bool:
        encrypted = self.projects[project].encrypted
        return self.project_defaults.encrypted if encrypted is None else encrypted

    def workspace_helper_image(self, host: str) -> str:
        return _resolve_container(
            self.project_defaults.container,
            self.hosts[host].container,
        ).image

    def workspace_spec(self, project: str, host: str, workspace: str) -> WorkspaceSpec:
        self.require_placement(Resource(host, workspace, project))
        configured = self.projects[project]
        container = self.resolved_project_container(project, host)
        return WorkspaceSpec(
            project=project,
            workspace=workspace,
            host=host,
            source=configured.source,
            container=container,
            open_path=configured.resolved_open_path(),
            encrypted=self.project_encrypted(project),
        )

    def service_spec(self, service: str, host: str) -> ServiceSpec:
        self.require_placement(Resource(host, service))
        container = self.resolved_service_container(service, host)
        return ServiceSpec(
            service=service,
            host=host,
            container=container,
            tunnel_remote_ports=self.services[service].tunnel_remote_ports,
        )

    def require_placement(self, resource: Resource) -> None:
        if resource.project is None:
            kind, name = "service", resource.name
            configured: ProjectConfig | ServiceConfig | None = self.services.get(name)
        else:
            kind, name = "project", resource.project
            configured = self.projects.get(name)
        if configured is None:
            raise ResourceNotFound(f"unknown {kind}: {name}")
        if resource.host not in configured.hosts:
            raise ResourceNotFound(
                f"host {resource.host!r} is not configured for {kind} {name!r}; "
                f"allowed: {sorted(configured.hosts)}"
            )


def parse_config(content: bytes) -> Config:
    raw = yaml.safe_load(content)
    if not isinstance(raw, dict):
        raise ValueError("config must be a mapping")
    return Config.model_validate(raw)


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Authenticate and load the encrypted YAML configuration without a plaintext file."""
    script = Path.home() / ".local/bin/csecret"
    try:
        decrypted = subprocess.run(  # noqa: S603
            [str(script), "decrypt-config", str(path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=True,
        ).stdout
    except OSError, subprocess.SubprocessError:
        raise RuntimeError(
            f"cannot decrypt Codespace config {path}; check csecret and the macOS Keychain"
        ) from None
    try:
        return parse_config(decrypted)
    except ValueError, yaml.YAMLError:
        raise ValueError(f"invalid Codespace config {path}; check YAML and schema") from None
