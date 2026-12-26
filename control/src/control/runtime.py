"""Process-local Runtime, OperationStore, and coalesced Inventory with persistent tunnels."""

from __future__ import annotations

import builtins
import time
from collections.abc import Callable, Collection, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from threading import Lock
from traceback import format_exc
from typing import Literal

from anyio import CapacityLimiter, create_task_group, to_thread
from loguru import logger
from pydantic import BaseModel, ConfigDict

from control import credentials, podman, ssh_route
from control.config import (
    Config,
    GitProvider,
    ResourceConflict,
    ResourceKind,
    Target,
    describe_error,
)

type OperationStatus = Literal["queued", "running", "failed"]
type Progress = Callable[[str], None]

_RECONNECT_BASE_SECONDS = 5.0
_RECONNECT_MAX_SECONDS = 60.0


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: ResourceKind
    name: str
    host: str
    status: OperationStatus
    stage: str
    error: str | None = None


class OperationStore:
    """Track one active or failed lifecycle operation per Host and Target."""

    def __init__(self) -> None:
        self._operations: dict[str, Operation] = {}
        self._lock = Lock()

    def reserve(self, target: Target) -> Operation:
        operation = Operation(
            id=target.id,
            kind=target.kind,
            name=target.name,
            host=target.host,
            status="queued",
            stage="queued",
        )
        with self._lock:
            existing = self._operations.get(target.id)
            if existing is not None and existing.status in {"queued", "running"}:
                raise ResourceConflict(f"operation already running for {target.id!r}")
            self._operations[target.id] = operation
        return operation

    def _record(
        self, target_id: str, status: OperationStatus, stage: str, error: str | None = None
    ) -> None:
        with self._lock:
            self._operations[target_id] = self._operations[target_id].model_copy(
                update={"status": status, "stage": stage, "error": error}
            )

    @contextmanager
    def run(self, target: Target, *, reraise: bool = False) -> Generator[Progress]:
        def stage(message: str) -> None:
            self._record(target.id, "running", message)

        try:
            yield stage
        except Exception as exc:
            # Avoid loguru diagnostic frames that can leak tokens in locals.
            logger.error("failed operation {}:\n{}", target.id, format_exc())
            self._record(target.id, "failed", "failed", describe_error(exc))
            if reraise:
                raise
        else:
            with self._lock:
                self._operations.pop(target.id, None)

    def dismiss_failed(self, target: Target) -> bool:
        with self._lock:
            existing = self._operations.get(target.id)
            if existing is None:
                return False
            if existing.status != "failed":
                raise ResourceConflict(f"operation for {target.id!r} is still {existing.status}")
            del self._operations[target.id]
            return True

    def list(self) -> builtins.list[Operation]:
        with self._lock:
            return [self._operations[key] for key in sorted(self._operations)]


@dataclass(frozen=True, slots=True)
class TunnelInfo:
    target_port: int
    local_port: int | None
    error: str | None
    publication: podman.PublishedPort | None = None


@dataclass(frozen=True, slots=True)
class HostInventory:
    host: str
    containers: list[podman.ContainerInfo]
    tunnels: dict[str, list[TunnelInfo]] = field(default_factory=dict)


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


class Inventory:
    """Coalesced Host scanner that reconciles SSH routes and persistent TCP tunnels."""

    def __init__(self, config: Config, transport: podman.HostTransport) -> None:
        self._config = config
        self._transport = transport
        self._lock = Lock()
        self._states: dict[str, HostState] = {host: HostPending(host) for host in transport.hosts}
        self._backoff: dict[str, float] = {}
        self._retry_after: dict[str, float] = {}
        self._refreshing = False
        self._pending: set[str] = set()
        self._stopping = False

    def snapshot(self) -> InventorySnapshot:
        with self._lock:
            return InventorySnapshot(dict(self._states), self._refreshing)

    def request(self, hosts: Collection[str] | None = None) -> bool:
        with self._lock:
            if self._stopping:
                return False
            targets = self._states.keys() if hosts is None else (set(hosts) & self._states.keys())
            if not targets:
                return False
            for host in targets:
                self._backoff.pop(host, None)
                self._retry_after.pop(host, None)
            self._pending.update(targets)
            if self._refreshing:
                return False
            self._refreshing = True
            return True

    def request_reconnect(self) -> bool:
        with self._lock:
            if self._stopping or self._refreshing:
                return False
        unavailable = self._transport.unavailable_hosts()
        if not unavailable:
            return False
        now = time.monotonic()
        with self._lock:
            if self._stopping or self._refreshing:
                return False
            targets = {h for h in unavailable if now >= self._retry_after.get(h, 0.0)}
            if not targets:
                return False
            self._pending.update(targets)
            self._refreshing = True
            return True

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            self._pending.clear()

    async def refresh(self) -> None:
        limit = CapacityLimiter(32)

        async def scan(host: str) -> None:
            await to_thread.run_sync(self._scan_host, host, limiter=limit)

        try:
            while True:
                with self._lock:
                    targets = self._pending
                    self._pending = set()
                async with create_task_group() as scans:
                    for host in targets:
                        scans.start_soon(scan, host)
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

    def _scan_host(self, host: str) -> None:
        with self._transport.lock(host):
            try:
                state: HostState = self._read_host(host)
            except Exception as exc:
                state = HostFailure(
                    host,
                    "offline" if isinstance(exc, podman.TransportError) else "error",
                    describe_error(exc),
                )
                with self._lock:
                    delay = min(
                        self._backoff.get(host, _RECONNECT_BASE_SECONDS / 2) * 2,
                        _RECONNECT_MAX_SECONDS,
                    )
                    self._backoff[host] = delay
                    self._retry_after[host] = time.monotonic() + delay
            else:
                with self._lock:
                    self._backoff.pop(host, None)
                    self._retry_after.pop(host, None)
            self._publish(state)

    def _read_host(self, host: str) -> HostInventory:
        client = self._transport.client(host)
        containers = podman.list_containers(client, host)
        for info in containers:
            if info.kind == "workspace":
                ssh_route.write_route(info.target)
        state = HostInventory(host, containers)
        self._publish(state)

        plan: list[tuple[podman.ContainerInfo, list[podman.PublishedPort], list[int]]] = []
        active_endpoints: set[tuple[str, str, int]] = set()
        for info in containers:
            if info.status != "running":
                continue
            published_tcp = [p for p in info.published_ports if p.protocol == "tcp"]
            published_targets = {p.target for p in published_tcp}
            extra_ports = [
                port
                for port in self._config.tunnel_remote_ports(info.target)
                if port not in published_targets
            ]
            if not published_tcp and not extra_ports:
                continue
            plan.append((info, published_tcp, extra_ports))
            for binding in published_tcp:
                remote_ip, remote_port = podman.published_endpoint(binding)
                active_endpoints.add((info.container_id, remote_ip, remote_port))
            if info.ip is not None:
                for port in extra_ports:
                    active_endpoints.add((info.container_id, info.ip, port))

        self._transport.retain_endpoints(host, active_endpoints)

        tunnels: dict[str, list[TunnelInfo]] = {}
        for info, published_tcp, extra_ports in plan:
            entries: list[TunnelInfo] = []
            for binding in published_tcp:
                try:
                    local_port = self._transport.forward_published(
                        host,
                        info.container_id,
                        binding,
                        local_port=self._config.tunnel_local_port(info.target, binding.target),
                    )
                except Exception as exc:
                    entries.append(TunnelInfo(binding.target, None, describe_error(exc), binding))
                else:
                    entries.append(TunnelInfo(binding.target, local_port, None, binding))
            for port in extra_ports:
                if info.ip is None:
                    entries.append(TunnelInfo(port, None, "container has no IP address"))
                    continue
                try:
                    local_port = self._transport.forward(
                        host,
                        info.container_id,
                        info.ip,
                        port,
                        local_port=self._config.tunnel_local_port(info.target, port),
                    )
                except Exception as exc:
                    entries.append(TunnelInfo(port, None, describe_error(exc)))
                else:
                    entries.append(TunnelInfo(port, local_port, None))
            tunnels[info.target.id] = entries
        return replace(state, tunnels=tunnels)


class Runtime:
    """Composition root for the local control-plane server."""

    def __init__(
        self,
        config: Config,
        *,
        transport: podman.HostTransport | None = None,
        tokens: dict[GitProvider, str] | None = None,
    ) -> None:
        self.config = config
        self.tokens = (
            tokens if tokens is not None else credentials.load_tokens(config.required_providers())
        )
        self.transport = transport or podman.HostTransport(
            config.hosts, fixed_ports=config.all_fixed_ports()
        )
        self.operations = OperationStore()
        self.inventory = Inventory(config, self.transport)
