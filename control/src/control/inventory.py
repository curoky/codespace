"""Process-local inventory snapshots and coalesced Host scans."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from threading import Lock
from typing import Literal

from anyio import CapacityLimiter, create_task_group, to_thread
from podman import PodmanClient

from control import services, workspaces
from control.access import Access, PortTunnel
from control.host import container
from control.host.runtime import HostRuntime
from control.host.ssh import TransportError
from control.operations import describe_error
from control.services import Service
from control.workspaces import PlatformSelection, Workspace, ssh


@dataclass(frozen=True, slots=True)
class WorkspaceImageCheck:
    latest_image_id: str | None
    checked_at: datetime
    error: str | None


@dataclass(frozen=True, slots=True)
class HostInventory:
    host: str
    workspaces: list[Workspace]
    services: list[Service]
    image_checks: dict[tuple[str, PlatformSelection], WorkspaceImageCheck] = field(
        default_factory=dict
    )
    tunnels: dict[str, list[PortTunnel]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HostFailure:
    host: str
    status: Literal["offline", "error"]
    error: str


@dataclass(frozen=True, slots=True)
class HostPending:
    host: str


type HostState = HostInventory | HostFailure | HostPending


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    hosts: dict[str, HostState]
    refreshing: bool


def _check_images(
    client: PodmanClient, workspaces: list[Workspace]
) -> dict[tuple[str, PlatformSelection], WorkspaceImageCheck]:
    targets = {(item.image, item.platform) for item in workspaces if item.status == "running"}
    checks = {}
    for image, platform in sorted(targets):
        try:
            latest = container.local_image_id(client, image)
        except Exception as exc:
            check = WorkspaceImageCheck(None, datetime.now(UTC), describe_error(exc))
        else:
            check = WorkspaceImageCheck(latest, datetime.now(UTC), None)
        checks[image, platform] = check
    return checks


class Inventory:
    def __init__(self, hosts: HostRuntime, access: Access) -> None:
        self._hosts = hosts
        self._access = access
        self._lock = Lock()
        self._states: dict[str, HostState] = {name: HostPending(name) for name in hosts.locks}
        self._refreshing = False
        self._pending: set[str] = set()
        self._stopping = False

    def snapshot(self) -> InventorySnapshot:
        with self._lock:
            return InventorySnapshot(dict(self._states), self._refreshing)

    def request(self) -> bool:
        """Reserve a scan worker or coalesce the request into its next round."""
        with self._lock:
            if self._stopping:
                return False
            self._pending.update(self._states)
            if self._refreshing:
                return False
            self._refreshing = True
            return True

    def request_reconnect(self) -> bool:
        with self._lock:
            if self._stopping or self._refreshing:
                return False
        targets = self._hosts.transport.unavailable_hosts()
        if not targets:
            return False
        with self._lock:
            if self._stopping or self._refreshing:
                return False
            self._pending.update(targets)
            self._refreshing = True
            return True

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            self._pending.clear()

    async def refresh(self) -> None:
        # Slow Host I/O must not consume the worker capacity used by HTTP handlers.
        limit = CapacityLimiter(32)

        async def scan(name: str) -> None:
            await to_thread.run_sync(self._scan_host, name, limiter=limit)

        try:
            while True:
                with self._lock:
                    targets = self._pending
                    self._pending = set()
                async with create_task_group() as scans:
                    for name in targets:
                        scans.start_soon(scan, name)
                with self._lock:
                    if not self._pending:
                        self._refreshing = False
                        return
        except BaseException:
            with self._lock:
                self._refreshing = False
                self._pending.clear()
            raise

    def _publish(self, state: HostState) -> None:
        with self._lock:
            self._states[state.host] = state

    def _scan_host(self, name: str) -> None:
        with self._hosts.locks[name]:
            try:
                state: HostState = self._read_host(name)
            except Exception as exc:
                state = HostFailure(
                    name,
                    "offline" if isinstance(exc, TransportError) else "error",
                    describe_error(exc),
                )
            self._publish(state)

    def _read_host(self, name: str) -> HostInventory:
        transport = self._hosts.transport
        client = transport.client(name)
        actual_workspaces = workspaces.list_workspaces(client, name)
        for workspace in actual_workspaces:
            ssh.write_route(workspace)
        state = HostInventory(name, actual_workspaces, services.list_services(client, name))
        # Image checks and forwarding must not delay the initial metadata.
        self._publish(state)
        resources: list[Workspace | Service] = [*state.workspaces, *state.services]
        transport.retain_forwards(
            name, [item.container_id for item in resources if item.status == "running"]
        )
        # Restore Host forwards before starting any Workspace SSH sessions on this Host.
        for published in (True, False):
            state = replace(
                state,
                tunnels={
                    item.id: state.tunnels.get(item.id, [])
                    + self._access.reconcile(item, actual_workspaces, published=published)
                    for item in resources
                },
            )
            self._publish(state)
        return replace(state, image_checks=_check_images(client, state.workspaces))
