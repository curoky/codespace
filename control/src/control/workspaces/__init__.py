"""Workspace specifications, runtime contracts, and label-based inventory."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from functools import partial
from ipaddress import ip_address
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Literal, cast

from podman import PodmanClient
from podman.domain.containers import Container
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter

from control.host.container import container_image_id, container_status, published_ports
from control.host.spec import ContainerSpec, ImagePlatform, NonBlankString, PublishedPort
from control.resources import LABEL_IMAGE, LABEL_KIND, HostId, Resource, ResourceId

if TYPE_CHECKING:
    from control.host.transport import PodmanTransport

type GitProvider = Literal["github", "gitlab"]
type PlatformSelection = Literal["native", "linux/amd64", "linux/arm64"]

WORKSPACE_MOUNT = "/workspace"
WORKSPACE_AGENT_PORT = 8089
WORKSPACE_PUBLIC_KEYS_PORT = 8090
WORKSPACE_MANAGEMENT_PORTS = (WORKSPACE_AGENT_PORT, WORKSPACE_PUBLIC_KEYS_PORT)
WORKSPACE_KEY_SECRET = "codespace_workspace_key"  # noqa: S105 - secret identifier

LABEL_PROJECT = "codespace.project"
LABEL_WORKSPACE = "codespace.workspace"
LABEL_SOURCE = "codespace.source"
LABEL_PLATFORM = "codespace.platform"
LABEL_OPEN_PATH = "codespace.open-path"
LABEL_ENCRYPTED = "codespace.encrypted"
REPOSITORY_RE = re.compile(r"^[\w.-]+(?:/[\w.-]+)+$")
GIT_URL_RE = re.compile(
    r"^(?:ssh://)?[\w.-]+@[a-z0-9][a-z0-9.-]*(?::\d+)?[:/][\w./~-]+?(?:\.git)?/?$"
)
WORKSPACE_SSH_PORT = 22
SSH_HOST_PORT_START = 20_000
SSH_HOST_PORT_COUNT = 10_000


def workspace_path(value: str) -> str:
    path = PurePosixPath(value)
    workspace = PurePosixPath(WORKSPACE_MOUNT)
    if ".." in path.parts:
        raise ValueError("must not contain '..'")
    if not path.is_absolute() or (path != workspace and workspace not in path.parents):
        raise ValueError(f"must be {WORKSPACE_MOUNT} or a path below it")
    return str(path)


type RepositoryPath = Annotated[str, Field(pattern=REPOSITORY_RE.pattern)]
type GitUrl = Annotated[str, Field(pattern=GIT_URL_RE.pattern)]
type WorkspacePath = Annotated[str, AfterValidator(workspace_path)]


def workspace_ssh_host_port(container_name: str) -> int:
    digest_prefix = hashlib.sha256(container_name.encode()).hexdigest()[:4]
    return SSH_HOST_PORT_START + int(digest_prefix, 16) % SSH_HOST_PORT_COUNT


def git_host(provider: GitProvider) -> str:
    return {"github": "github.com", "gitlab": "gitlab.com"}[provider]


class ProviderSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: GitProvider
    repository: RepositoryPath
    args: list[NonBlankString] = Field(default_factory=list)
    checkout_path: WorkspacePath | None = None

    @property
    def clone_url(self) -> str:
        return f"git@{git_host(self.type)}:{self.repository}.git"

    @property
    def checkout_name(self) -> str:
        return self.repository.rsplit("/", 1)[-1].removesuffix(".git")

    def resolved_checkout_path(self) -> str:
        return self.checkout_path or workspace_path(f"{WORKSPACE_MOUNT}/{self.checkout_name}")


class GitSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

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
        return self.checkout_path or workspace_path(f"{WORKSPACE_MOUNT}/{self.checkout_name}")


type Source = Annotated[ProviderSource | GitSource, Field(discriminator="type")]
_SOURCES: TypeAdapter[list[Source]] = TypeAdapter(list[Source])


class WorkspaceMetadata(BaseModel):
    """Workspace identity and metadata shared by desired and deployed state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    project: ResourceId
    workspace: ResourceId
    host: HostId
    source: list[Source]
    open_path: WorkspacePath
    encrypted: bool

    @property
    def resource(self) -> Resource:
        return Resource(self.host, self.workspace, self.project)

    @property
    def id(self) -> str:
        return self.resource.id

    @property
    def container_name(self) -> str:
        return self.resource.container_name

    @property
    def ssh_host_port(self) -> int:
        return workspace_ssh_host_port(self.container_name)

    @property
    def ssh_alias(self) -> str:
        return f"{self.container_name}-{self.host}"


class WorkspaceSpec(WorkspaceMetadata):
    """Resolved Project placement and one requested Workspace identity."""

    container: ContainerSpec

    @property
    def image(self) -> str:
        return self.container.image

    @property
    def platform(self) -> ImagePlatform | None:
        return self.container.platform

    def labels(self) -> dict[str, str]:
        return {
            **self.resource.labels,
            LABEL_SOURCE: json.dumps(
                [item.model_dump() for item in self.source],
                separators=(",", ":"),
            ),
            LABEL_IMAGE: self.image,
            LABEL_PLATFORM: self.platform or "native",
            LABEL_OPEN_PATH: self.open_path,
            LABEL_ENCRYPTED: str(self.encrypted).lower(),
        }

    def to_workspace(self, container_id: str, image_id: str, *, status: str) -> Workspace:
        return Workspace(
            **self.model_dump(exclude={"container"}),
            image=self.image,
            platform=self.platform or "native",
            container_id=container_id,
            image_id=image_id,
            status=status,
        )


class RepoGitState(BaseModel):
    """Read-only pre-delete state for a Git-backed Workspace."""

    model_config = ConfigDict(extra="forbid", strict=True)

    unpushed: bool
    uncommitted: bool
    detail: list[str]


class Workspace(WorkspaceMetadata):
    """One actual Workspace container read from Podman labels."""

    image: str
    platform: PlatformSelection
    container_id: str
    image_id: str
    status: str
    published_ports: list[PublishedPort] = Field(default_factory=list)


def list_workspaces(client: PodmanClient, host: str) -> list[Workspace]:
    return sorted(
        (
            read_workspace(container, host)
            for container in client.containers.list(
                all=True, filters={"label": f"{LABEL_KIND}=workspace"}
            )
        ),
        key=lambda item: (item.project, item.workspace),
    )


def read_workspace(container: Container, host: str) -> Workspace:
    labels = container.labels
    actual = Workspace(
        project=labels[LABEL_PROJECT],
        workspace=labels[LABEL_WORKSPACE],
        host=host,
        source=_SOURCES.validate_json(labels[LABEL_SOURCE]),
        image=labels[LABEL_IMAGE],
        platform=cast("PlatformSelection", labels[LABEL_PLATFORM]),
        open_path=labels[LABEL_OPEN_PATH],
        encrypted={"true": True, "false": False}[labels[LABEL_ENCRYPTED]],
        container_id=cast("str", container.id),
        image_id=container_image_id(container),
        status=container_status(container),
        published_ports=[
            port
            for port in published_ports(container)
            if port.protocol != "tcp" or port.target not in WORKSPACE_MANAGEMENT_PORTS
        ],
    )
    if container.name != actual.container_name:
        raise RuntimeError(
            f"workspace container {container.name!r} does not match its labels; "
            f"expected name {actual.container_name!r}"
        )
    return actual


def management_endpoint(
    actual: Workspace, transport: PodmanTransport, running: Container, target: int
) -> Callable[[], int]:
    """Resolve a management port through the current Host SSH session on each request."""
    networks = (running.attrs.get("NetworkSettings") or {}).get("Networks") or {}
    for name in sorted(networks, key=lambda name: (name != "podman", name)):
        network = networks[name]
        for field in ("IPAddress", "GlobalIPv6Address"):
            try:
                address = ip_address(network.get(field, ""))
            except ValueError:
                continue
            if address.is_loopback or address.is_unspecified:
                continue
            return partial(
                transport.forward_tcp,
                actual.host,
                actual.host,
                port=target,
                connection_id=actual.container_id,
                remote_host=str(address),
            )
    raise RuntimeError(f"workspace {actual.id!r} has no container IP for management port {target}")
