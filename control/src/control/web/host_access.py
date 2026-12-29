"""Consume the tunnel HTTP API and borrow the forwarded Host management sockets."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from threading import Lock

import httpx2
from podman import PodmanClient

from control.shared.config import RUNTIME_DIR, ResourceConflict, ResourceNotFound
from control.shared.protocol import EndpointResult, HostView
from control.shared.sockets import (
    TUNNEL_API_SOCKET,
    SSHRoute,
    TransportError,
    master_socket,
    podman_socket,
)
from control.web.host_commands import HostDataPaths, resolve_data_paths


class HostAccess:
    """Borrow management clients. Only the tunnel daemon can start or stop SSH."""

    def __init__(self, hosts: list[str], runtime_dir: Path = RUNTIME_DIR) -> None:
        self.hosts = hosts
        self.directory = runtime_dir
        self._clients: dict[str, PodmanClient] = {}
        self._lock = Lock()
        self._http = httpx2.Client(
            base_url="http://localhost",
            trust_env=False,
            timeout=35,
            transport=httpx2.HTTPTransport(
                uds=str(runtime_dir / TUNNEL_API_SOCKET), trust_env=False
            ),
        )

    def client(self, host: str) -> PodmanClient:
        path = podman_socket(self.directory, host)
        if not path.is_socket():
            raise TransportError(f"management connection to {host!r} is offline")
        with self._lock:
            if host not in self._clients:
                self._clients[host] = PodmanClient(base_url=f"unix://{path}", timeout=60)
            return self._clients[host]

    def route(self, host: str) -> SSHRoute:
        return SSHRoute(host, master_socket(self.directory, host, "mgmt"))

    def data_paths(self, host: str) -> HostDataPaths:
        return resolve_data_paths(self.route(host))

    def _request(self, method: str, path: str, **params: str | int) -> bytes:
        try:
            response = self._http.request(method, path, params=params)
            if response.status_code == 404:
                raise ResourceNotFound("tunnel Host or container is gone")
            if response.status_code == 409:
                raise ResourceConflict("tunnel ownership changed")
            response.raise_for_status()
        except httpx2.HTTPError as exc:
            raise TransportError("tunnel service unavailable") from exc
        return response.content

    def snapshot(self, host: str) -> HostView:
        try:
            return HostView.model_validate_json(self._request("GET", f"/hosts/{host}/forwards"))
        except TransportError as exc:
            return HostView(host=host, error=str(exc))

    def snapshots(self) -> list[HostView]:
        with ThreadPoolExecutor() as workers:
            return list(workers.map(self.snapshot, self.hosts))

    def wait_released(self, host: str, cid: str) -> None:
        result = EndpointResult.model_validate_json(
            self._request("GET", f"/hosts/{host}/forwards", container_id=cid, released=1, wait=20)
        )
        if result.status != "released":
            raise ResourceConflict(result.error or f"release of {cid} is {result.status}")

    def port(self, host: str, cid: str, port: int, *, demand: bool, wait: int = 20) -> int:
        path = f"/hosts/{host}/forwards"
        if demand:
            reply = self._request(
                "PUT", f"/hosts/{host}/instances/{cid}/forwards/{port}", wait=wait
            )
        else:
            reply = self._request("GET", path, container_id=cid, target_port=port, wait=wait)
        result = EndpointResult.model_validate_json(reply)
        if result.status == "gone":
            raise ResourceNotFound(f"instance {cid} is gone")
        if result.status != "ready" or result.local_port is None or result.container_id != cid:
            raise ResourceConflict(result.error or f"forward to {cid}:{port} is {result.status}")
        return result.local_port

    def close(self) -> None:
        self._http.close()
        for client in self._clients.values():
            with suppress(OSError):
                client.close()  # type: ignore[no-untyped-call]
