"""Observe one Host and reconcile its live forwards and Workspace routes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from pathlib import Path

import httpx2

from control.shared import inventory
from control.shared.config import Config, describe_error
from control.shared.protocol import ContainerInfo, EndpointResult, Forward, HostView, PublishedPort
from control.shared.sockets import SSHRole, TransportError, podman_socket
from control.shared.ssh_files import enrolled
from control.tunnel import routes
from control.tunnel.ssh import SSHSession
from control.tunnel.transport import TunnelTransport


def published_endpoint(publication: PublishedPort) -> tuple[str, int]:
    if publication.protocol != "tcp":
        raise TransportError("OpenSSH port forwarding only supports TCP")
    remote_ip = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(  # noqa: S104
        publication.host_ip, publication.host_ip
    )
    return remote_ip, publication.published


class HostWorker:
    def __init__(self, host: str, config: Config, transport: TunnelTransport) -> None:
        self.host = host
        self.config = config
        self.transport = transport
        self.view = HostView(host=host)
        self.connection_errors: dict[str, str] = {}
        self.wake = asyncio.Event()
        self.changed = asyncio.Event()
        self.demands: set[tuple[str, int]] = set()
        self.scanned_at = 0.0
        self.observed_master: SSHSession | None = None
        self.bound_master: SSHSession | None = None
        self.stopping = False

    def notify(self) -> None:
        previous = self.changed
        self.changed = asyncio.Event()
        previous.set()

    def snapshot(self) -> HostView:
        management = self.transport.connected(self.host, "mgmt")
        forwarding = self.transport.connected(self.host, "fwd")
        return self.view.model_copy(
            update={
                "management": management,
                "error": self.view.error
                or "; ".join(f"{role}: {detail}" for role, detail in self.connection_errors.items())
                or None,
                "forwarding": forwarding,
                "verified": management
                and self.view.verified
                and self.observed_master is self.transport.session(self.host, "mgmt"),
                "forwards": self.view.forwards
                if forwarding and self.bound_master is self.transport.session(self.host, "fwd")
                else [],
            }
        )

    async def connection(self, role: SSHRole, handshakes: asyncio.Lock) -> None:
        delay = 1
        while True:
            if self.transport.connected(self.host, role):
                await asyncio.sleep(1)
                continue
            self.view = self.view.model_copy(
                update={"verified": False} if role == "mgmt" else {"forwards": []}
            )
            self.notify()
            try:
                # Wait outside the executor so other Hosts can keep scanning and forwarding.
                async with handshakes:
                    await asyncio.to_thread(self.transport.connect, self.host, role)
            except Exception as exc:
                self.connection_errors[role] = describe_error(exc)
                self.notify()
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
            else:
                delay = 1
                self.connection_errors.pop(role, None)
                self.wake.set()

    async def events(self, directory: Path) -> None:
        api = podman_socket(directory, self.host)
        async with httpx2.AsyncClient(
            transport=httpx2.AsyncHTTPTransport(uds=str(api)),
            base_url="http://localhost",
            timeout=None,
        ) as client:
            while True:
                master = self.transport.session(self.host, "mgmt")
                if master is None or not master.is_running():
                    await asyncio.sleep(1)
                    continue
                filters = {
                    "type": ["container", "network"],
                    "event": ["start", "stop", "died", "remove", "connect", "disconnect"],
                }
                request = client.build_request(
                    "GET",
                    "/v4.0.0/libpod/events",
                    params={
                        "since": str(int(time.time()) - 1),
                        "stream": "true",
                        "filters": json.dumps(filters),
                    },
                )
                try:
                    async with asyncio.timeout(8):
                        response = await client.send(request, stream=True)
                    try:
                        response.raise_for_status()
                        self.wake.set()
                        async for line in response.aiter_lines():
                            if line:
                                self.wake.set()
                    finally:
                        await response.aclose()
                except TimeoutError, httpx2.HTTPError:
                    # Polling continues independently while the event stream recovers.
                    pass
                self.wake.set()
                await asyncio.sleep(2)

    def reconcile(
        self, demands: set[tuple[str, int]], master: SSHSession | None = None
    ) -> HostView:
        transport, host = self.transport, self.host
        containers = inventory.list_containers(transport.client(host), host)
        plan: list[tuple[ContainerInfo, int, str, int, PublishedPort | None]] = []
        active_routes: dict[str, str] = {}
        pins: dict[str, str] = {}
        forwards: list[Forward] = []
        for info in containers:
            if info.status != "running":
                continue
            target = info.target
            placed = (
                self.config.projects if info.kind == "workspace" else self.config.services
            ).get(info.name)
            if placed is None or host not in placed.hosts:
                continue
            ports = set(self.config.tunnel_remote_ports(target))
            ports.update(p for cid, p in demands if cid == info.container_id)
            if target.kind == "workspace" and enrolled(target, info.container_id):
                ports.add(22)
                pins[target.ssh_alias] = info.container_id
            for binding in info.published_ports:
                if binding.protocol == "tcp":
                    address, port = published_endpoint(binding)
                    plan.append((info, binding.target, address, port, binding))
                    ports.discard(binding.target)
            for port in sorted(ports):
                if info.ip:
                    plan.append((info, port, info.ip, port, None))
                else:
                    forwards.append(
                        Forward(
                            container_id=info.container_id,
                            target_port=port,
                            error="container has no IP address",
                        )
                    )

        if master is not None and (
            master is not transport.session(host, "mgmt") or not master.is_running()
        ):
            raise TransportError("management connection changed during inventory")
        # Discard old alias files before making the old ports available for reuse.
        routes.retain_routes(host, pins)
        transport.retain_endpoints(
            host, {(i.container_id, addr, remote) for i, _, addr, remote, _ in plan}
        )
        for info, port, address, remote, publication in plan:
            item = Forward(
                container_id=info.container_id, target_port=port, publication=publication
            )
            try:
                item.local_port = transport.forward(
                    host,
                    info.container_id,
                    address,
                    remote,
                    local_port=self.config.tunnel_local_port(info.target, port),
                )
                if port == 22 and pins.get(info.target.ssh_alias) == info.container_id:
                    routes.write_route(info.target, info.container_id, item.local_port)
                    active_routes[info.target.ssh_alias] = info.container_id
                    item.ssh_route = True
            except Exception as exc:
                item.error = describe_error(exc)
                item.local_port = None
            forwards.append(item)
        routes.retain_routes(host, active_routes)
        return HostView(host=host, verified=True, containers=containers, forwards=forwards)

    async def scans(self) -> None:
        while True:
            self.wake.clear()
            started = time.monotonic()
            master = self.transport.session(self.host, "mgmt")
            data_master = self.transport.session(self.host, "fwd")
            if master and master.is_running():
                try:
                    result = await asyncio.to_thread(self.reconcile, set(self.demands), master)
                    if master is self.transport.session(self.host, "mgmt") and master.is_running():
                        self.view = result
                        self.observed_master = master
                        self.bound_master = data_master
                        if data_master is not self.transport.session(self.host, "fwd"):
                            self.wake.set()
                        running = {
                            i.container_id for i in result.containers if i.status == "running"
                        }
                        self.demands = {d for d in self.demands if d[0] in running}
                        self.scanned_at = started
                except Exception as exc:
                    self.view = self.view.model_copy(
                        update={"verified": False, "error": describe_error(exc)}
                    )
            self.notify()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), timeout=5)

    def result(self, cid: str, port: int | None, released: bool, after: float) -> EndpointResult:
        view = self.snapshot()
        result = EndpointResult(status="pending", container_id=cid)
        if self.stopping or not view.management:
            return result.model_copy(
                update={"status": "error", "error": "management connection offline"}
            )
        if not view.verified:
            return result
        running = next(
            (i for i in view.containers if i.container_id == cid and i.status == "running"), None
        )
        if released:
            if self.scanned_at >= after and running is None:
                result.status = "released"
            return result
        if running is None:
            if self.scanned_at >= after:
                result.status = "gone"
            return result
        if not view.forwarding:
            return result.model_copy(update={"status": "error", "error": "data connection offline"})
        for item in view.forwards:
            if item.container_id == cid and item.target_port == port:
                if (
                    running.kind == "workspace"
                    and port == 22
                    and item.error is None
                    and not item.ssh_route
                ):
                    continue
                return result.model_copy(
                    update={
                        "status": "error" if item.error else "ready",
                        "error": item.error,
                        "local_port": item.local_port,
                    }
                )
        return result

    async def wait(
        self, cid: str, port: int | None, released: bool, timeout: float
    ) -> EndpointResult:
        start = time.monotonic()
        if released and timeout:
            self.wake.set()
        while True:
            result = self.result(cid, port, released, start)
            remaining = start + timeout - time.monotonic()
            if result.status != "pending" or remaining <= 0:
                return result
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=remaining)
            except TimeoutError:
                return self.result(cid, port, released, start)
