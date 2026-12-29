"""Reconcile one Host's SSH forwards and publish its Workspace aliases."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import suppress
from threading import Event, Lock
from typing import Literal

from pydantic import BaseModel, Field

from control.host import HostConnection
from control.shared import inventory
from control.shared.config import (
    DYNAMIC_PORTS,
    Config,
    ResourceConflict,
    ResourceNotFound,
    describe_error,
)
from control.shared.inventory import ContainerInfo, PublishedPort
from control.shared.ssh_files import enrolled
from control.tunnel import routes
from control.tunnel.ports import Endpoint, bind


class Forward(BaseModel):
    container_id: str
    target_port: int
    local_port: int | None = None
    error: str | None = None
    publication: PublishedPort | None = None
    ssh_route: bool = False


class HostView(BaseModel):
    host: str
    status: Literal["loading", "online", "offline"] = "loading"
    error: str | None = None
    containers: list[ContainerInfo] = Field(default_factory=list)
    forwards: list[Forward] = Field(default_factory=list)


class HostTunnels:
    def __init__(self, config: Config, connection: HostConnection) -> None:
        self.config = config
        self.connection = connection
        self.view = HostView(host=connection.name)
        self._pool = sorted(set(DYNAMIC_PORTS) - config.all_fixed_ports())
        self._lock = Lock()
        self._ports: dict[Endpoint, int] = {}
        self._bound: set[Endpoint] = set()
        self._requested: set[tuple[str, int]] = set()

    def run(self, stop: Event) -> None:
        while not stop.is_set():
            # The Dashboard exposes the failure captured by _refresh until this Host recovers.
            with suppress(Exception):
                self.refresh()
            stop.wait(5)

    def refresh(self) -> HostView:
        with self._lock:
            return self._refresh()

    def ensure_port(self, cid: str, port: int) -> int:
        with self._lock:
            if port != 22:
                self._requested.add((cid, port))
            view = self._refresh()
            if not any(i.container_id == cid and i.status == "running" for i in view.containers):
                raise ResourceNotFound(f"instance {cid} is gone")
            detail = f"no ready forward to {cid}:{port}"
            for item in view.forwards:
                if (item.container_id, item.target_port) == (cid, port):
                    if item.local_port is not None and (port != 22 or item.ssh_route):
                        return item.local_port
                    detail = item.error or detail
            raise ResourceConflict(detail)

    def release(self, cid: str) -> None:
        # Stop precedes release. The scan cancels old listeners before the caller removes the ID.
        view = self.refresh()
        if any(i.container_id == cid and i.status == "running" for i in view.containers):
            raise ResourceConflict(f"instance {cid} is still running")

    def forget_container(self, cid: str) -> None:
        """Publish a successful removal after any scan already in progress."""
        with self._lock:
            self.view = self.view.model_copy(
                update={
                    "containers": [i for i in self.view.containers if i.container_id != cid],
                    "forwards": [f for f in self.view.forwards if f.container_id != cid],
                }
            )

    def _endpoints(self, info: ContainerInfo, ssh_route: bool) -> Iterator[Endpoint]:
        target, cid = info.target, info.container_id
        ports = set(self.config.tunnel_remote_ports(target))
        ports.update(p for owner, p in self._requested if owner == cid)
        if ssh_route:
            ports.add(22)
        for pub in info.published_ports:
            if pub.protocol == "tcp":
                address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(pub.host_ip, pub.host_ip)  # noqa: S104
                yield Endpoint(
                    cid,
                    pub.target,
                    address,
                    pub.published,
                    self.config.tunnel_local_port(target, pub.target),
                    pub,
                )
                ports.discard(pub.target)
        for port in sorted(ports):
            yield Endpoint(
                cid, port, info.ip, port, self.config.tunnel_local_port(target, port), None
            )

    def _refresh(self) -> HostView:
        host = self.connection.name
        try:
            if not self.connection.connected:
                routes.retain_routes(host, {})
                # The listeners died with the master. Keep their ports until we can bind again.
                self._bound.clear()
                self.connection.connect()
            containers = inventory.list_containers(self.connection.client, host)
            self.view = self._reconcile(containers)
        except Exception as exc:
            self.view = HostView(host=host, status="offline", error=describe_error(exc))
            raise
        return self.view

    def _reconcile(self, containers: list[ContainerInfo]) -> HostView:
        host = self.connection.name
        running = {info.container_id for info in containers if info.status == "running"}
        self._requested = {entry for entry in self._requested if entry[0] in running}
        wanted: dict[Endpoint, ContainerInfo] = {}
        pins: dict[str, str] = {}
        for info in containers:
            placements = self.config.projects if info.kind == "workspace" else self.config.services
            placed = placements.get(info.name)
            if info.container_id not in running or placed is None or host not in placed.hosts:
                continue
            trusted = info.kind == "workspace" and enrolled(info.target, info.container_id)
            if trusted:
                pins[info.target.ssh_alias] = info.container_id
            for endpoint in self._endpoints(info, trusted):
                wanted[endpoint] = info

        # Reclaim stale aliases before their local ports can be assigned to another instance.
        routes.retain_routes(host, pins)
        for endpoint in self._ports.keys() - wanted.keys():
            if endpoint in self._bound:
                self.connection.forward("cancel", endpoint.binding(self._ports[endpoint]))
                self._bound.remove(endpoint)
            del self._ports[endpoint]

        forwards = []
        active_routes = {}
        for endpoint, info in wanted.items():
            item = Forward(
                container_id=info.container_id,
                target_port=endpoint.target_port,
                publication=endpoint.publication,
            )
            try:
                if endpoint not in self._bound:
                    self._ports[endpoint] = bind(
                        self.connection, endpoint, self._pool, self._ports.get(endpoint)
                    )
                    self._bound.add(endpoint)
                item.local_port = self._ports[endpoint]
                alias = info.target.ssh_alias
                if endpoint.target_port == 22 and pins.get(alias) == info.container_id:
                    routes.write_route(info.target, info.container_id, item.local_port)
                    active_routes[alias] = info.container_id
                    item.ssh_route = True
            except Exception as exc:
                item.local_port = None
                item.error = describe_error(exc)
            forwards.append(item)
        routes.retain_routes(host, active_routes)
        return HostView(host=host, status="online", containers=containers, forwards=forwards)
