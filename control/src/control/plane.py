"""Host inventory and the shared Service / Workspace lifecycle."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock
from typing import Literal

from loguru import logger
from podman import PodmanClient
from podman.domain.containers import Container

from control import services, workspaces
from control.config import Config
from control.credentials import load_tokens
from control.host import container, host
from control.host.container import PublishedPort
from control.host.transport import PodmanTransport, TransportError
from control.operations import Operation, OperationStore, describe_error
from control.resources import Resource, ResourceConflict, ResourceNotFound
from control.services import Service, ServiceSpec
from control.workspaces import (
    GitProvider,
    ProviderSource,
    RepoGitState,
    Workspace,
    WorkspaceSpec,
    provider,
    ssh,
)
from control.workspaces import lifecycle as workspace_runtime


@dataclass(frozen=True, slots=True)
class PortTunnel:
    target: int
    publication: PublishedPort | None
    local_port: int | None
    error: str | None


@dataclass(frozen=True, slots=True)
class HostInventory:
    host: str
    workspaces: list[Workspace]
    services: list[Service]
    image_checks: list[WorkspaceImageCheck] = field(default_factory=list)
    tunnels: dict[str, list[PortTunnel]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HostFailure:
    host: str
    status: Literal["offline", "error"]
    error: str


@dataclass(frozen=True, slots=True)
class HostPending:
    host: str


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    hosts: dict[str, HostInventory | HostFailure | HostPending]
    refreshing: bool


@dataclass(frozen=True, slots=True)
class WorkspaceImageCheck:
    host: str
    image: str
    platform: workspaces.PlatformSelection
    latest_image_id: str | None
    checked_at: datetime
    error: str | None

    @property
    def key(self) -> tuple[str, str, workspaces.PlatformSelection]:
        return self.host, self.image, self.platform


class ControlPlane:
    """Own connections, resource operations, and process-local tokens."""

    def __init__(
        self,
        config: Config,
        *,
        transport: PodmanTransport | None = None,
    ) -> None:
        self._tokens = load_tokens()
        self.config = config
        self.transport = transport or PodmanTransport(config.hosts)
        self.operations = OperationStore()
        # Keep inventory/forward reconciliation consistent with container replacement.
        self._connection_locks = {host: Lock() for host in config.hosts}
        self._inventory_lock = Lock()
        self._inventories: dict[str, HostInventory | HostFailure | HostPending] = {
            host: HostPending(host) for host in config.hosts
        }
        self._inventory_refreshing = False
        self._inventory_requested = False
        self._inventory_stopping = False

    def _token(self, provider: GitProvider) -> str:
        return self._tokens[provider]

    def token_status(self) -> dict[GitProvider, bool]:
        return {"github": "github" in self._tokens, "gitlab": "gitlab" in self._tokens}

    def _provider_credentials(
        self, sources: list[workspaces.Source]
    ) -> list[tuple[ProviderSource, str]]:
        return [
            (source, self._token(source.type))
            for source in sources
            if isinstance(source, ProviderSource)
        ]

    @staticmethod
    def _workspace_image_checks(
        client: PodmanClient,
        host_name: str,
        actual: list[Workspace],
    ) -> list[WorkspaceImageCheck]:
        targets: set[tuple[str, workspaces.PlatformSelection]] = {
            (workspace.image, workspace.platform)
            for workspace in actual
            if workspace.status == "running"
        }
        checks: list[WorkspaceImageCheck] = []
        for image, platform in sorted(targets):
            try:
                latest_image_id = container.local_image_id(client, image)
                error = None
            except Exception as exc:
                latest_image_id = None
                error = describe_error(exc)
            checked_at = datetime.now(UTC)
            checks.append(
                WorkspaceImageCheck(
                    host=host_name,
                    image=image,
                    platform=platform,
                    latest_image_id=latest_image_id,
                    checked_at=checked_at,
                    error=error,
                )
            )
        return checks

    def close(self) -> None:
        self.transport.close()

    def inventory(self) -> InventorySnapshot:
        with self._inventory_lock:
            return InventorySnapshot(dict(self._inventories), self._inventory_refreshing)

    def request_inventory(self) -> bool:
        """Reserve one worker, coalescing concurrent requests into one follow-up scan."""
        with self._inventory_lock:
            if self._inventory_stopping:
                return False
            if self._inventory_refreshing:
                self._inventory_requested = True
                return False
            self._inventory_refreshing = True
            return True

    def request_connection_inventory(self) -> bool:
        """Reconcile disconnected tunnels without queuing scans behind a busy worker."""
        if self.inventory().refreshing or not self.transport.has_disconnected_connections():
            return False
        return self.request_inventory()

    def stop_inventory(self) -> None:
        with self._inventory_lock:
            self._inventory_stopping = True
            self._inventory_requested = False

    def refresh_inventory(self) -> None:
        try:
            while True:
                with ThreadPoolExecutor() as executor:
                    pending = [
                        executor.submit(self._host_inventory, host) for host in self.config.hosts
                    ]
                    for completed in as_completed(pending):
                        self._publish_inventory(completed.result())
                with self._inventory_lock:
                    if self._inventory_stopping or not self._inventory_requested:
                        self._inventory_refreshing = False
                        return
                    self._inventory_requested = False
        except BaseException:
            with self._inventory_lock:
                self._inventory_refreshing = False
                self._inventory_requested = False
            raise

    def _publish_inventory(self, result: HostInventory | HostFailure) -> None:
        with self._inventory_lock:
            self._inventories[result.host] = result

    def _host_inventory(self, host_name: str) -> HostInventory | HostFailure:
        with self._connection_locks[host_name]:
            return self._read_host_inventory(host_name)

    def _read_host_inventory(self, host_name: str) -> HostInventory | HostFailure:
        try:
            client = self.transport.client(host_name)
            actual_workspaces = workspaces.list_workspaces(client, host_name)
            for workspace in actual_workspaces:
                ssh.write_route(workspace)
            actual_services = services.list_services(client, host_name)
            # Publish metadata before image checks and SSH forwarding can delay this Host.
            self._publish_inventory(HostInventory(host_name, actual_workspaces, actual_services))
            actual_resources: list[Workspace | Service] = [*actual_workspaces, *actual_services]
            self.transport.retain_tcp(
                host_name,
                [actual.container_id for actual in actual_resources if actual.status == "running"],
            )
            return HostInventory(
                host=host_name,
                workspaces=actual_workspaces,
                services=actual_services,
                image_checks=self._workspace_image_checks(client, host_name, actual_workspaces),
                tunnels={actual.id: self._port_tunnels(actual) for actual in actual_resources},
            )
        except Exception as exc:
            return HostFailure(
                host=host_name,
                status="offline" if isinstance(exc, TransportError) else "error",
                error=describe_error(exc),
            )

    def _port_tunnels(self, actual: Workspace | Service) -> list[PortTunnel]:
        if actual.status != "running":
            return []
        tunnels = []
        for publication in actual.published_ports:
            if publication.protocol != "tcp":
                continue
            try:
                port = self.transport.forward_published_port(
                    actual.host, publication, connection_id=actual.container_id
                )
                tunnels.append(PortTunnel(publication.target, publication, port, None))
            except Exception as exc:
                tunnels.append(
                    PortTunnel(publication.target, publication, None, describe_error(exc))
                )
        if isinstance(actual, Workspace) and actual.project in self.config.projects:
            published_targets = {
                publication.target
                for publication in actual.published_ports
                if publication.protocol == "tcp"
            }
            for target in dict.fromkeys(self.config.project_tunnel_ports(actual.project)):
                if target in published_targets:
                    continue
                try:
                    port = self._forward_workspace_port(actual, target)
                    tunnels.append(PortTunnel(target, None, port, None))
                except Exception as exc:
                    tunnels.append(PortTunnel(target, None, None, describe_error(exc)))
        return tunnels

    def _forward_workspace_port(self, actual: Workspace, port: int) -> int:
        route = self.transport.ssh_route(actual.host)
        return self.transport.forward_tcp(
            actual.host,
            actual.ssh_alias,
            port=port,
            options=ssh.connection_options(actual, route),
            connection_id=actual.container_id,
        )

    def _forward_container(self, resource: Resource, created: Container) -> None:
        for publication in container.published_ports(created):
            if publication.protocol == "tcp":
                self.transport.forward_published_port(
                    resource.host, publication, connection_id=created.id
                )

    def queue(self, resource: Resource) -> Operation:
        spec = self.config.resource_spec(resource)
        if isinstance(spec, WorkspaceSpec):
            self._provider_credentials(spec.source)
        return self._queue(resource)

    def queue_rebuild(self, resource: Resource) -> Operation:
        spec = self.config.resource_spec(resource)
        if not isinstance(spec, WorkspaceSpec):
            raise ResourceNotFound(f"resource {resource.id!r} is not a workspace")
        self._provider_credentials(spec.source)
        return self._queue(resource)

    def _queue(self, resource: Resource) -> Operation:
        return self.operations.create(
            Operation(
                id=resource.id,
                kind=resource.kind,
                host=resource.host,
                resource=resource.name,
                project=resource.project,
                status="queued",
                stage="queued",
            )
        )

    def dismiss_failed(self, resource: Resource) -> bool:
        self.config.resource_spec(resource)
        return self.operations.dismiss_failed(resource.host, resource.id)

    def deploy(self, resource: Resource) -> None:
        spec = self.config.resource_spec(resource)
        with self.operations.run(resource.host, resource.id):
            self._deploy(resource, spec)

    def _deploy(self, resource: Resource, spec: WorkspaceSpec | ServiceSpec) -> None:
        def stage(message: str) -> None:
            self.operations.update(resource.host, resource.id, status="running", stage=message)

        stage("checking inventory")
        credentials = (
            self._provider_credentials(spec.source) if isinstance(spec, WorkspaceSpec) else []
        )
        client = self.transport.client(resource.host)
        route = self.transport.ssh_route(resource.host)
        existing = None
        forwarded: dict[str, str] = {}
        if isinstance(spec, WorkspaceSpec):
            workspace_runtime.check_inventory(client, spec)
            names = self.config.hosts[resource.host].forward_environment
            if names:
                stage("reading host environment")
                forwarded = host.read_environment(route, names)
        else:
            existing = container.find_container(
                client, resource.container_name, labels=resource.labels
            )

        data = host.remote_data_paths(route)
        path = (
            data.workspace(spec.project, spec.workspace)
            if isinstance(spec, WorkspaceSpec)
            else data.service(spec.service)
        )
        runtime_spec = (
            workspace_runtime.container_spec(spec, path, forwarded)
            if isinstance(spec, WorkspaceSpec)
            else spec.container.resolve_data_path(path)
        )
        stage("checking networks and secrets")
        runtime_spec.require_dependencies(client)
        stage(f"pulling image {spec.image}")
        container.pull_image(
            client,
            runtime_spec.image,
            runtime_spec.platform,
            runtime_spec.pull_policy,
        )
        stage("preparing data root")
        directories = list(dict.fromkeys([path, *runtime_spec.data_directories(path)]))
        host.prepare_directories(route, directories)
        if isinstance(spec, WorkspaceSpec):
            stage("creating container")
            with self._connection_locks[resource.host]:
                created = container.create_container(
                    client, name=resource.container_name, spec=runtime_spec, labels=spec.labels()
                )
                self._forward_container(resource, created)
            workspace_runtime.bootstrap(spec, created, self.transport, path, credentials, stage)
        else:
            stage("replacing container")
            with self._connection_locks[resource.host]:
                if existing is not None:
                    container.remove_container(existing)
                    self.transport.close_tcp(resource.host, existing.id)
                stage("creating container")
                created = container.create_container(
                    client,
                    name=resource.container_name,
                    spec=runtime_spec,
                    labels=spec.labels(),
                    random_tcp_ports=spec.tunnel_ports,
                )
                self._forward_container(resource, created)

    def rebuild(self, resource: Resource) -> None:
        spec = self.config.resource_spec(resource)
        if not isinstance(spec, WorkspaceSpec):
            raise ResourceNotFound(f"resource {resource.id!r} is not a workspace")
        with self.operations.run(resource.host, resource.id):
            self._rebuild_workspace(resource, spec)

    def _rebuild_workspace(self, resource: Resource, spec: WorkspaceSpec) -> None:
        def stage(message: str) -> None:
            self.operations.update(resource.host, resource.id, status="running", stage=message)

        stage("checking container")
        client = self.transport.client(resource.host)
        running = container.find_container(client, resource.container_name, labels=resource.labels)
        if running is None:
            raise ResourceNotFound(
                f"workspace container {resource.container_name!r} "
                f"not found on host {resource.host!r}"
            )
        actual = workspaces.read_workspace(running, resource.host)
        workspace_runtime.check_rebuild(actual, spec)
        credentials = self._provider_credentials(spec.source)
        route = self.transport.ssh_route(resource.host)
        names = self.config.hosts[resource.host].forward_environment
        forwarded: dict[str, str] = {}
        if names:
            stage("reading host environment")
            forwarded = host.read_environment(route, names)

        data = host.remote_data_paths(route)
        path = data.workspace(spec.project, spec.workspace)
        runtime_spec = workspace_runtime.container_spec(spec, path, forwarded)
        stage("checking networks and secrets")
        runtime_spec.require_dependencies(client)
        stage(f"pulling image {spec.image}")
        container.pull_image(client, runtime_spec.image, runtime_spec.platform, "always")
        stage("preparing data root")
        host.prepare_directories(
            route, list(dict.fromkeys([path, *runtime_spec.data_directories(path)]))
        )

        stage("replacing container")
        with self._connection_locks[resource.host]:
            container.remove_container(running)
            self.transport.close_tcp(resource.host, actual.container_id)
            ssh.remove_route(actual)
            stage("creating container")
            created = container.create_container(
                client, name=resource.container_name, spec=runtime_spec, labels=spec.labels()
            )
            self._forward_container(resource, created)
        workspace_runtime.bootstrap(spec, created, self.transport, path, credentials, stage)

    def inspect_deletion(self, resource: Resource) -> RepoGitState:
        running = self._container(resource)
        actual = workspaces.read_workspace(running, resource.host)
        return workspace_runtime.inspect_deletion(actual, self.transport, running)

    def remove(self, resource: Resource, *, purge: bool = False) -> bool:
        spec = self.config.resource_spec(resource)
        self._queue(resource)
        with self.operations.run(resource.host, resource.id, reraise=True):
            return self._remove(resource, spec, purge=purge)

    def _remove(
        self, resource: Resource, spec: WorkspaceSpec | ServiceSpec, *, purge: bool
    ) -> bool:
        self.operations.update(resource.host, resource.id, status="running", stage="removing")
        client = self.transport.client(resource.host)
        running = container.find_container(client, resource.container_name, labels=resource.labels)
        if resource.project is None:
            if running is not None:
                with self._connection_locks[resource.host]:
                    container.remove_container(running)
                    self.transport.close_tcp(resource.host, running.id)
            if purge:
                data = host.remote_data_paths(self.transport.ssh_route(resource.host))
                container.remove_data_directory(
                    client, spec.image, data.services, data.service(resource.name)
                )
            return running is not None
        if running is None:
            raise ResourceNotFound(
                f"workspace container {resource.container_name!r} "
                f"not found on host {resource.host!r}"
            )
        actual = workspaces.read_workspace(running, resource.host)
        credentials = self._provider_credentials(actual.source)
        for source, token in credentials:
            try:
                provider.revoke(
                    source.type,
                    token,
                    source.repository,
                    actual.id,
                )
            except Exception as exc:
                logger.warning(
                    "failed to revoke deploy key for {} from {}:{}; "
                    "continuing Workspace removal because deleting the container "
                    "destroys its private key: {}",
                    actual.id,
                    source.type,
                    source.repository,
                    describe_error(exc),
                )
        if purge:
            data = host.remote_data_paths(self.transport.ssh_route(resource.host))
            running.stop(timeout=10, ignore=True)
            container.remove_data_directory(
                client,
                actual.image,
                data.workspaces,
                data.workspace(resource.project, resource.name),
                platform=None if actual.platform == "native" else actual.platform,
            )
        with self._connection_locks[resource.host]:
            container.remove_container(running)
            self.transport.close_tcp(resource.host, actual.container_id)
            ssh.remove_route(actual)
        return True

    def logs(self, resource: Resource) -> str:
        return container.container_logs(self._container(resource))

    def pair_t3code(self, resource: Resource) -> workspace_runtime.T3Pairing:
        if not isinstance(self.config.resource_spec(resource), WorkspaceSpec):
            raise ResourceNotFound("T3 pairing requires a Workspace")
        self._queue(resource)
        with (
            self.operations.run(resource.host, resource.id, reraise=True),
            self._connection_locks[resource.host],
        ):
            self.operations.update(
                resource.host, resource.id, status="running", stage="pairing T3 Code"
            )
            running = self._container(resource)
            actual = workspaces.read_workspace(running, resource.host)
            if actual.status != "running":
                raise ResourceConflict(f"workspace {actual.id!r} is not running")
            return workspace_runtime.pair_t3code(actual, self.transport, running)

    def paseo_connection(self, resource: Resource) -> workspace_runtime.PaseoConnection:
        if not isinstance(self.config.resource_spec(resource), WorkspaceSpec):
            raise ResourceNotFound("Paseo connection requires a Workspace")
        self._queue(resource)
        with (
            self.operations.run(resource.host, resource.id, reraise=True),
            self._connection_locks[resource.host],
        ):
            self.operations.update(
                resource.host, resource.id, status="running", stage="reading Paseo connection"
            )
            running = self._container(resource)
            actual = workspaces.read_workspace(running, resource.host)
            if actual.status != "running":
                raise ResourceConflict(f"workspace {actual.id!r} is not running")
            return workspace_runtime.paseo_connection(actual, self.transport, running)

    def open_tunnel(self, resource: Resource, port: int) -> int:
        self.config.resource_spec(resource)
        with self._connection_locks[resource.host]:
            return self._open_tunnel(resource, port)

    def _open_tunnel(self, resource: Resource, port: int) -> int:
        running = self._container(resource)
        actual = (
            workspaces.read_workspace(running, resource.host)
            if resource.project is not None
            else services.read_service(running, resource.host)
        )
        if actual.status != "running":
            raise ResourceConflict(
                f"{resource.kind} {actual.id!r} is not running ({actual.status})"
            )
        bindings = [
            publication
            for publication in actual.published_ports
            if publication.target == port and publication.protocol == "tcp"
        ]
        if not bindings:
            if isinstance(actual, Workspace) and port in self.config.project_tunnel_ports(
                actual.project
            ):
                return self._forward_workspace_port(actual, port)
            raise ResourceNotFound(
                f"{resource.kind} {actual.id!r} does not publish TCP port {port}"
            )
        if len(bindings) != 1:
            raise ResourceConflict(
                f"TCP port {port} has multiple publications; use a dashboard tunnel address"
            )
        return self.transport.forward_published_port(
            resource.host,
            bindings[0],
            connection_id=actual.container_id,
        )

    def _container(self, resource: Resource) -> Container:
        self.config.resource_spec(resource)
        found = container.find_container(
            self.transport.client(resource.host),
            resource.container_name,
            labels=resource.labels,
        )
        if found is None:
            raise ResourceNotFound(
                f"{resource.kind} container {resource.container_name!r} "
                f"not found on host {resource.host!r}"
            )
        return found
