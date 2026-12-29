"""Deployment configuration schema, pass-through Podman options, and target identities."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    model_validator,
)

CONFIG_PATH = Path("/etc/codespace/config.yaml")
RUNTIME_DIR = Path("/tmp/codespace")  # noqa: S108 - private directory on the container tmpfs
LISTEN_ADDRESS = "0.0.0.0"  # noqa: S104 - the dedicated bridge is published on Mac loopback
WEB_PORT = 8003
DYNAMIC_PORTS = range(40000, 41000)

RESOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
HOST_ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,62}$")
REPOSITORY_RE = re.compile(r"^[\w.-]+(?:/[\w.-]+)+$")
GIT_URL_RE = re.compile(
    r"^(?:ssh://)?[\w.-]+@[a-z0-9][a-z0-9.-]*(?::\d+)?[:/][\w./~-]+?(?:\.git)?/?$"
)

RESOURCE_DATA_PLACEHOLDER = "${RESOURCE_DATA}"
WORKSPACE_MOUNT = "/workspace"
WORKSPACE_KEY_SECRET = "codespace_workspace_key"  # noqa: S105 - secret identifier
WORKSPACE_SSH_PORT = 22
_RESERVED_RUN_KEYS = frozenset({"name", "labels", "detach"})
_PULL_POLICIES = frozenset({"always", "missing", "never"})
_COMPOSE_KEY_ALIASES = {
    "ipc": "ipc_mode",
    "pid": "pid_mode",
    "uts": "uts_mode",
    "cgroup": "cgroupns",
}

LABEL_KIND = "codespace.kind"
LABEL_NAME = "codespace.name"
LABEL_IMAGE = "codespace.image"

type ResourceKind = Literal["workspace", "service"]
type GitProvider = Literal["github", "gitlab"]
type PullPolicy = Literal["always", "missing", "never"]
type ResourceId = Annotated[str, Field(pattern=RESOURCE_ID_RE.pattern)]
type HostId = Annotated[str, Field(pattern=HOST_ID_RE.pattern)]
type TcpPort = Annotated[StrictInt, Field(ge=1, le=65535)]
type LocalPort = Annotated[StrictInt, Field(ge=1024, le=65535)]
type LocalPorts = dict[TcpPort, dict[HostId, LocalPort]]
type ContainerOptions = dict[str, Any]


class ResourceNotFound(Exception):
    """The requested resource or configured placement does not exist."""


class ResourceConflict(Exception):
    """The resource state prevents the requested operation."""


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
    model_config = ConfigDict(extra="forbid", frozen=True)


def _parse_volume_entry(entry: object) -> tuple[str, str, str, bool]:
    """Parse a Compose short-syntax string or long-syntax volume mapping."""
    if isinstance(entry, str):
        parts = entry.split(":")
        if len(parts) not in (2, 3):
            raise ValueError(f"volume {entry!r} must be 'source:target' or 'source:target:ro|rw'")
        if len(parts) == 3 and parts[2] not in ("ro", "rw"):
            raise ValueError(f"volume {entry!r} mode must be 'ro' or 'rw', got {parts[2]!r}")
        source, target = parts[0], parts[1]
        kind = "bind" if (source.startswith("/") or "$" in source) else "volume"
        read_only = len(parts) == 3 and parts[2] == "ro"
    elif isinstance(entry, dict):
        kind = str(entry.get("type", "bind"))
        source = str(entry.get("source", ""))
        target = str(entry.get("target", ""))
        read_only = bool(entry.get("read_only", False))
        if kind not in {"bind", "volume"}:
            raise ValueError(f"unsupported volume type {kind!r}")
    else:
        raise ValueError(f"volume entry must be a string or mapping, got {entry!r}")
    if not source or not target.startswith("/") or ".." in PurePosixPath(target).parts:
        raise ValueError(f"invalid volume entry {entry!r}")
    return kind, source, target, read_only


def _expand_data_placeholder(source: str, data_path: str) -> str:
    if "$" not in source:
        return source
    if source == RESOURCE_DATA_PLACEHOLDER:
        return data_path
    prefix = f"{RESOURCE_DATA_PLACEHOLDER}/"
    if not source.startswith(prefix):
        raise ValueError(
            f"only {RESOURCE_DATA_PLACEHOLDER} may be used in mount sources: {source!r}"
        )
    relative = source.removeprefix(prefix)
    path = PurePosixPath(relative)
    if not relative or path.is_absolute() or ".." in path.parts or str(path) != relative:
        raise ValueError(f"path below {RESOURCE_DATA_PLACEHOLDER} must be normalized: {source!r}")
    return f"{data_path.rstrip('/')}/{relative}"


def _normalize_env(value: object) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(k): "" if v is None else str(v) for k, v in value.items()}
    if isinstance(value, list):
        result: dict[str, str] = {}
        for entry in value:
            key, sep, val = str(entry).partition("=")
            if not sep or not key:
                raise ValueError(f"environment list entry must be 'KEY=value', got {entry!r}")
            result[key] = val
        return result
    raise ValueError(f"container.environment must be a mapping or list, got {value!r}")


def _merge_container(*layers: ContainerOptions | None) -> ContainerOptions:
    """Layer Podman container kwargs: key-merge environment, source/target-merge short volumes."""
    merged: ContainerOptions = {}
    for layer in layers:
        if not layer:
            continue
        for key, value in layer.items():
            if value is None:
                continue
            if key == "environment":
                current_env = merged.get("environment")
                base_env = dict(current_env) if isinstance(current_env, dict) else {}
                base_env.update(_normalize_env(value))
                merged["environment"] = base_env
            elif key == "volumes" and isinstance(value, list):
                current_vols = merged.get("volumes")
                entries = list(current_vols) if isinstance(current_vols, list) else []
                if not value:
                    entries.clear()
                for raw in value:
                    _, src, dst, _ = _parse_volume_entry(raw)
                    for idx, existing in enumerate(entries):
                        _, ex_src, ex_dst, _ = _parse_volume_entry(existing)
                        if ex_src == src or ex_dst == dst:
                            entries[idx] = copy.deepcopy(raw)
                            break
                    else:
                        entries.append(copy.deepcopy(raw))
                merged["volumes"] = entries
            elif key == "volumes" and isinstance(value, dict):
                current_vols = merged.get("volumes")
                base_vols = dict(current_vols) if isinstance(current_vols, dict) else {}
                base_vols.update(copy.deepcopy(value))
                merged["volumes"] = base_vols
            else:
                merged[key] = copy.deepcopy(value)
    return merged


def container_secret_names(container: Mapping[str, Any]) -> list[str]:
    """Extract Podman secret names from native podman-py ``secrets`` declarations."""
    raw = container.get("secrets")
    if not isinstance(raw, list):
        return []
    names: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            names.append(item)
        elif isinstance(item, dict) and isinstance(item.get("source"), str):
            names.append(item["source"])
    return names


def container_network_names(container: Mapping[str, Any]) -> list[str]:
    """Extract named Podman networks from native ``network`` / ``networks`` options."""
    names: list[str] = []
    if isinstance(single := container.get("network"), str) and single.strip():
        names.append(single)
    networks = container.get("networks")
    if isinstance(networks, dict):
        names.extend(str(key) for key in networks)
    elif isinstance(networks, list):
        names.extend(str(item) for item in networks)
    return list(dict.fromkeys(names))


def resolve_container_run(
    container: Mapping[str, Any],
    data_path: str,
) -> tuple[str, PullPolicy, ContainerOptions, list[str]]:
    """Adapt Compose syntax quirks to podman-py kwargs while passing all other options through."""
    options: ContainerOptions = copy.deepcopy(dict(container))
    reserved = _RESERVED_RUN_KEYS.intersection(options)
    if reserved:
        raise ValueError(f"container config cannot set reserved Podman keys: {sorted(reserved)}")

    image = options.pop("image", None)
    if not isinstance(image, str) or not image.strip():
        raise ValueError("container.image is required")

    pull_policy = options.pop("pull_policy", "missing")
    if pull_policy not in _PULL_POLICIES:
        raise ValueError(f"invalid container.pull_policy: {pull_policy!r}")

    for compose_key, podman_key in _COMPOSE_KEY_ALIASES.items():
        if compose_key in options:
            options[podman_key] = options.pop(compose_key)

    if "restart" in options:
        restart = str(options.pop("restart"))
        name, sep, retries = restart.partition(":")
        policy: dict[str, Any] = {"Name": name}
        if sep and retries:
            policy["MaximumRetryCount"] = int(retries)
        options["restart_policy"] = policy

    if isinstance(ulimits := options.get("ulimits"), dict):
        converted_ulimits: list[dict[str, Any]] = []
        for resource, limit in ulimits.items():
            if isinstance(limit, dict):
                converted_ulimits.append(
                    {"Name": str(resource), "Soft": int(limit["soft"]), "Hard": int(limit["hard"])}
                )
            else:
                value = int(limit)
                converted_ulimits.append({"Name": str(resource), "Soft": value, "Hard": value})
        options["ulimits"] = converted_ulimits

    if isinstance(secrets := options.get("secrets"), list):
        converted_secrets: list[Any] = []
        for item in secrets:
            if isinstance(item, dict):
                secret = dict(item)
                for id_key in ("uid", "gid"):
                    if secret.get(id_key) is not None:
                        secret[id_key] = int(secret[id_key])
                converted_secrets.append(secret)
            else:
                converted_secrets.append(item)
        options["secrets"] = converted_secrets

    if isinstance(networks := options.get("networks"), list):
        options["networks"] = {str(name): {} for name in networks}
    elif isinstance(networks, dict):
        options["networks"] = {str(name): (cfg or {}) for name, cfg in networks.items()}

    if isinstance(extra_hosts := options.get("extra_hosts"), list):
        mapped_hosts: dict[str, str] = {}
        for entry in extra_hosts:
            host, sep, address = str(entry).partition(":")
            if not sep:
                host, sep, address = str(entry).partition("=")
            if not sep or not host or not address:
                raise ValueError(f"invalid extra_hosts entry: {entry!r}")
            mapped_hosts[host] = address
        options["extra_hosts"] = mapped_hosts

    if isinstance(ports := options.get("ports"), list):
        options["ports"] = _compose_ports_to_podman(ports)

    root = PurePosixPath(data_path)
    data_dirs: list[str] = []
    mounts: list[dict[str, Any]] = []
    if raw_mounts := options.pop("mounts", None):
        if not isinstance(raw_mounts, list):
            raise ValueError("container.mounts must be a list")
        for mount in raw_mounts:
            if not isinstance(mount, dict):
                raise ValueError("container.mounts items must be mappings")
            item = dict(mount)
            if isinstance(src := item.get("source"), str):
                resolved_src = _expand_data_placeholder(src, data_path)
                item["source"] = resolved_src
                if (
                    item.get("type", "bind") == "bind"
                    and resolved_src.startswith("/")
                    and PurePosixPath(resolved_src).is_relative_to(root)
                ):
                    data_dirs.append(resolved_src)
            mounts.append(item)

    named_volumes: dict[str, dict[str, Any]] = {}
    if raw_volumes := options.pop("volumes", None):
        if isinstance(raw_volumes, list):
            for entry in raw_volumes:
                kind, src, target, read_only = _parse_volume_entry(entry)
                resolved_src = _expand_data_placeholder(src, data_path)
                if kind == "bind":
                    mounts.append(
                        {
                            "type": "bind",
                            "source": resolved_src,
                            "target": target,
                            "read_only": read_only,
                        }
                    )
                    if PurePosixPath(resolved_src).is_relative_to(root):
                        data_dirs.append(resolved_src)
                else:
                    named_volumes[resolved_src] = {
                        "bind": target,
                        "mode": "ro" if read_only else "rw",
                    }
        elif isinstance(raw_volumes, dict):
            for src, spec in raw_volumes.items():
                resolved_src = _expand_data_placeholder(str(src), data_path)
                named_volumes[resolved_src] = spec
                if resolved_src.startswith("/") and PurePosixPath(resolved_src).is_relative_to(
                    root
                ):
                    data_dirs.append(resolved_src)
        else:
            raise ValueError("container.volumes must be a list of strings or a mapping")

    if mounts:
        options["mounts"] = mounts
    if named_volumes:
        options["volumes"] = named_volumes
    return image, pull_policy, options, list(dict.fromkeys(data_dirs))


def _compose_ports_to_podman(entries: list[Any]) -> dict[str, Any]:
    """Translate Compose short/long port declarations into podman-py's ports dict."""
    mapped: dict[str, Any] = {}
    for item in entries:
        if isinstance(item, dict):
            target = int(item["target"])
            protocol = str(item.get("protocol", "tcp"))
            published = int(item["published"]) if item.get("published") is not None else 0
            host_ip = item.get("host_ip")
            binding: Any = (str(host_ip), published) if host_ip else published
            mapped[f"{target}/{protocol}"] = binding
        elif isinstance(item, str | int):
            text = str(item)
            spec, sep, proto = text.rpartition("/")
            protocol = proto if sep else "tcp"
            body = spec if sep else text
            # Support [ip:]host_port:container_port or container_port
            parts = body.rsplit(":", 2)
            if len(parts) == 1:
                mapped[f"{int(parts[0])}/{protocol}"] = 0
            elif len(parts) == 2:
                mapped[f"{int(parts[1])}/{protocol}"] = int(parts[0]) if parts[0] else 0
            else:
                host_ip = parts[0].strip("[]")
                published = int(parts[1]) if parts[1] else 0
                mapped[f"{int(parts[2])}/{protocol}"] = (
                    (host_ip, published) if host_ip else published
                )
        else:
            raise ValueError(f"unsupported port entry: {item!r}")
    return mapped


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
    container: ContainerOptions | None = None


class ProjectDefaults(FrozenModel):
    toolpack_image: NonBlankString | None = None
    toolpack_volume: NonBlankString = "codespace-toolpack"
    tunnel_remote_ports: list[TcpPort] = Field(default_factory=list)
    container: ContainerOptions = Field(default_factory=dict)


class ProjectConfig(FrozenModel):
    description: NonBlankString | None = None
    source: list[Source] = Field(default_factory=list)
    hosts: list[HostId]
    open_path: WorkspacePath | None = None
    tunnel_remote_ports: list[TcpPort] | None = None
    tunnel_local_ports: LocalPorts = Field(default_factory=dict)
    container: ContainerOptions | None = None

    @model_validator(mode="after")
    def _validate_sources(self) -> Self:
        if len(set(self.hosts)) != len(self.hosts):
            raise ValueError("hosts must be unique")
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
    hosts: list[HostId]
    tunnel_remote_ports: list[TcpPort] = Field(default_factory=list)
    tunnel_local_ports: LocalPorts = Field(default_factory=dict)
    container: ContainerOptions = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_hosts(self) -> Self:
        if len(set(self.hosts)) != len(self.hosts):
            raise ValueError("hosts must be unique")
        return self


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

        fixed_ports: set[int] = {WEB_PORT}
        aliases: set[str] = set()
        for project_id, project in self.projects.items():
            self._validate_local_ports(
                project_id, project.hosts, project.tunnel_local_ports, fixed_ports
            )
            for host in project.hosts:
                if host not in self.hosts:
                    raise ValueError(f"project {project_id!r} references unknown host {host!r}")
                alias = Target("workspace", project_id, host).ssh_alias
                if alias in aliases:
                    raise ValueError(f"duplicate SSH alias {alias}")
                aliases.add(alias)
                resolved = self.resolved_container(Target("workspace", project_id, host))
                resolve_container_run(resolved, "/codespace-check")
                if resolved.get("network_mode") in {"host", "none"}:
                    raise ValueError(
                        f"workspace {project_id!r} on {host!r} requires a container IP network"
                    )
        for service_id, service in self.services.items():
            self._validate_local_ports(
                service_id, service.hosts, service.tunnel_local_ports, fixed_ports
            )
            for host in service.hosts:
                if host not in self.hosts:
                    raise ValueError(f"service {service_id!r} references unknown host {host!r}")
                resolved = self.resolved_container(Target("service", service_id, host))
                resolve_container_run(resolved, "/codespace-check")
                if service.tunnel_remote_ports and resolved.get("network_mode") in {"host", "none"}:
                    raise ValueError(
                        f"service {service_id!r} on {host!r} with tunnel_remote_ports "
                        "needs container IP"
                    )
        return self

    @staticmethod
    def _validate_local_ports(
        name: str,
        hosts: list[str],
        local_ports: LocalPorts,
        seen_fixed: set[int],
    ) -> None:
        for port, host_ports in local_ports.items():
            for host, local_port in host_ports.items():
                if host not in hosts:
                    raise ValueError(
                        f"tunnel_local_ports[{port}] references unconfigured host {host!r} "
                        f"for {name!r}"
                    )
                if local_port in seen_fixed:
                    raise ValueError(f"duplicate local port {local_port}")
                seen_fixed.add(local_port)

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
        if target.kind == "workspace":
            return _merge_container(
                self.project_defaults.container,
                self.hosts[target.host].container,
                self.projects[target.name].container,
            )
        return _merge_container(
            self.hosts[target.host].container,
            self.services[target.name].container,
        )

    def container_image(self, target: Target) -> str:
        image = self.resolved_container(target).get("image")
        if not isinstance(image, str) or not image.strip():
            raise ValueError(f"missing container.image for {target.id!r}")
        return image

    def tunnel_remote_ports(self, target: Target) -> list[int]:
        if target.kind == "workspace":
            project = self.projects.get(target.name)
            if project is None:
                return []
            ports = (
                self.project_defaults.tunnel_remote_ports
                if project.tunnel_remote_ports is None
                else project.tunnel_remote_ports
            )
        else:
            service = self.services.get(target.name)
            ports = service.tunnel_remote_ports if service is not None else []
        return list(dict.fromkeys(ports))

    def tunnel_local_port(self, target: Target, port: int) -> int | None:
        if target.kind == "workspace":
            project = self.projects.get(target.name)
            return project.tunnel_local_ports.get(port, {}).get(target.host) if project else None
        service = self.services.get(target.name)
        return service.tunnel_local_ports.get(port, {}).get(target.host) if service else None

    def all_fixed_ports(self) -> set[int]:
        ports: set[int] = set()
        for project in self.projects.values():
            for host_ports in project.tunnel_local_ports.values():
                ports.update(host_ports.values())
        for service in self.services.values():
            for host_ports in service.tunnel_local_ports.values():
                ports.update(host_ports.values())
        return ports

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
        image = _merge_container(
            self.project_defaults.container,
            self.hosts[host].container,
        ).get("image")
        if not isinstance(image, str) or not image.strip():
            raise ValueError(f"missing default workspace image for host {host!r}")
        return image


def load_config(path: Path = CONFIG_PATH) -> Config:
    """Read and validate the YAML configuration from the private image."""
    try:
        raw = yaml.safe_load(path.read_bytes())
        if not isinstance(raw, dict):
            raise ValueError("config must be a mapping")
        return Config.model_validate(raw)
    except ValueError, yaml.YAMLError:
        raise ValueError(f"invalid Codespace config {path}; check YAML and schema") from None


def describe_error(exc: BaseException) -> str:
    """Render an exception and its cause chain without repeating messages."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = str(current).strip()
        rendered = f"{type(current).__name__}: {text}" if text else type(current).__name__
        if rendered not in parts:
            parts.append(rendered)
        current = (
            current.__cause__
            if current.__cause__ is not None or current.__suppress_context__
            else current.__context__
        )
    return " <- ".join(parts)
