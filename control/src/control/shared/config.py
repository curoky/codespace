"""Deployment configuration schema, pass-through Podman options, and target identities."""

from __future__ import annotations

import copy
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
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

from control.shared.ports import (
    PlacementPorts,
    Port,
    PublishedPort,
    plan_placement,
)

CONFIG_PATH = Path("/etc/codespace/config.yaml")
RUNTIME_DIR = Path("/tmp/codespace")  # noqa: S108 - private directory on the container tmpfs
LISTEN_ADDRESS = "0.0.0.0"  # noqa: S104 - the dedicated bridge is published on Mac loopback
WEB_PORT = 8003
T3_PORT = 8040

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
type LocalPort = Annotated[StrictInt, Field(ge=1024, le=65535)]
type Offsets = dict[Port, Annotated[StrictInt, Field(ge=0, le=64511)]]
type LocalPorts = dict[Port, dict[HostId, LocalPort]]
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
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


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
                merged.setdefault("environment", {}).update(_normalize_env(value))
            elif key == "volumes":
                if not isinstance(value, list):
                    raise ValueError("container.volumes must be a Compose list")
                entries = merged.setdefault("volumes", [])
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
            else:
                merged[key] = copy.deepcopy(value)
    return merged


def container_secret_names(container: Mapping[str, Any]) -> list[str]:
    """Extract Podman secret names from native podman-py ``secrets`` declarations."""
    secrets = container.get("secrets", [])
    if not isinstance(secrets, list):
        raise ValueError("container.secrets must be a list")
    names = []
    for item in secrets:
        name = item.get("source") if isinstance(item, dict) else item
        if not isinstance(name, str) or not name.strip():
            raise ValueError("expected a secret name or a mapping with source")
        names.append(name)
    return names


def container_network_names(container: Mapping[str, Any]) -> list[str]:
    networks = container.get("networks", [])
    if not isinstance(networks, list | dict):
        raise ValueError("container.networks must be a list or mapping")
    names = list(networks)
    if "network" in container:
        names.append(container["network"])
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("expected nonempty network names")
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
            host, sep, address = entry.partition("=" if "=" in entry else ":")
            if not sep or not host or not address:
                raise ValueError(f"invalid extra_hosts entry: {entry!r}")
            mapped_hosts[host] = address
        options["extra_hosts"] = mapped_hosts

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

    if mounts:
        options["mounts"] = mounts
    if named_volumes:
        options["volumes"] = named_volumes
    return image, pull_policy, options, list(dict.fromkeys(data_dirs))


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
    endpoints: Offsets = Field(default_factory=lambda: {WORKSPACE_SSH_PORT: 0, T3_PORT: 1})
    container: ContainerOptions = Field(default_factory=dict)


class ProjectConfig(FrozenModel):
    description: NonBlankString | None = None
    source: list[Source] = Field(default_factory=list)
    hosts: dict[HostId, LocalPort]
    open_path: WorkspacePath | None = None
    endpoints: Offsets | None = None
    local_ports: LocalPorts = Field(default_factory=dict)
    container: ContainerOptions | None = None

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
    hosts: dict[HostId, LocalPort]
    endpoints: Offsets = Field(default_factory=dict)
    local_ports: LocalPorts = Field(default_factory=dict)
    container: ContainerOptions = Field(default_factory=dict)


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
        remote_ports: dict[tuple[str, int, str], list[PublishedPort]] = defaultdict(list)
        aliases: set[str] = set()
        for target, plan in self.port_plan.items():
            if target.kind == "workspace":
                if target.ssh_alias in aliases:
                    raise ValueError(f"duplicate SSH alias {target.ssh_alias}")
                aliases.add(target.ssh_alias)
            for entry in plan.endpoints.values():
                if entry.local in mac_ports:
                    raise ValueError(f"duplicate local port {entry.local} at {target.id}")
                mac_ports.add(entry.local)
            resolved = self.resolved_container(target)
            container_secret_names(resolved)
            container_network_names(resolved)
            _, _, opts, _ = resolve_container_run(resolved, "/codespace-check")
            if plan.publications and opts.get("network_mode") in {"host", "none"}:
                raise ValueError(f"{target.id} needs a network that supports published ports")
            for pub in plan.publications:
                if pub.published:
                    key = (target.host, pub.published, pub.protocol)
                    if any(pub.overlaps(other) for other in remote_ports[key]):
                        raise ValueError(
                            f"duplicate Host {pub.protocol.upper()} port {pub.published} "
                            f"on {target.host}"
                        )
                    remote_ports[key].append(pub)
        return self

    @cached_property
    def port_plan(self) -> dict[Target, PlacementPorts]:
        plan = {}
        for kind, resources in (("workspace", self.projects), ("service", self.services)):
            for name, resource in resources.items():
                offsets = (
                    resource.endpoints
                    if resource.endpoints is not None
                    else self.project_defaults.endpoints
                )
                if kind == "workspace" and not {WORKSPACE_SSH_PORT, T3_PORT} <= offsets.keys():
                    raise ValueError(f"Workspace {name} must declare SSH and T3 endpoints")
                for port, overrides in resource.local_ports.items():
                    if port not in offsets or overrides.keys() - resource.hosts.keys():
                        raise ValueError(
                            f"local_ports for {name}:{port}: unknown endpoint or unconfigured host"
                        )
                for host, base in resource.hosts.items():
                    if host not in self.hosts:
                        raise ValueError(f"{kind} {name} references unknown host {host}")
                    target = Target(kind, name, host)
                    local_ports = {
                        port: resource.local_ports.get(port, {}).get(host, base + offset)
                        for port, offset in offsets.items()
                    }
                    if any(local > 65535 for local in local_ports.values()):
                        raise ValueError(f"local port out of range for {target.id}")
                    plan[target] = plan_placement(
                        local_ports, self._container(target).get("ports", [])
                    )
        return plan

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

    def _container(self, target: Target) -> ContainerOptions:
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

    def resolved_container(self, target: Target) -> ContainerOptions:
        container = self._container(target)
        if self.port_plan[target].publications:
            container["ports"] = self.port_plan[target].podman_bindings()
        else:
            container.pop("ports", None)
        return container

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
    except yaml.MarkedYAMLError as exc:
        # The YAML exception includes lines of the private configuration.
        line = f" at line {exc.problem_mark.line + 1}" if exc.problem_mark else ""
        raise ValueError(f"invalid YAML in {path}{line}") from None
    return Config.model_validate(raw)


def describe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"
