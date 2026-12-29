"""Own the two Host connections, port allocations and live forwards."""

from __future__ import annotations

import errno
import socket
from collections.abc import Callable, Collection, Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from random import SystemRandom
from threading import Lock

from podman import PodmanClient

from control.shared.config import DYNAMIC_PORTS, LISTEN_ADDRESS, RUNTIME_DIR
from control.shared.sockets import SSHRole, TransportError, master_socket, podman_socket
from control.tunnel.ssh import SSHSession, control_forward, start_session

_PODMAN_SOCKET = "/run/podman/podman.sock"
_CLIENT_TIMEOUT = 60.0
type _Endpoint = tuple[str, int]


@dataclass(slots=True)
class _Master:
    session: SSHSession
    podman_path: Path
    client: PodmanClient

    def close(self) -> None:
        with ExitStack() as cleanup:
            cleanup.callback(self.podman_path.unlink, missing_ok=True)
            cleanup.callback(self.session.close)
            self.client.close()  # type: ignore[no-untyped-call]


@dataclass(frozen=True, slots=True)
class _TCPForward:
    session: SSHSession
    container_id: str
    port: int
    binding: str


@dataclass(slots=True)
class _HostState:
    transport_lock: Lock = field(default_factory=Lock)
    master: _Master | None = None
    data: SSHSession | None = None
    tcp: dict[_Endpoint, _TCPForward] = field(default_factory=dict)


class TunnelTransport:
    """Own exactly two independent SSH masters and all TCP port allocations."""

    def __init__(
        self,
        hosts: Collection[str],
        *,
        runtime_dir: Path = RUNTIME_DIR,
        fixed_ports: Collection[int] = (),
    ) -> None:
        self._runtime_dir = runtime_dir
        self._hosts = {host: _HostState() for host in hosts}
        self._port_lock = Lock()
        self._dynamic_ports = tuple(port for port in DYNAMIC_PORTS if port not in fixed_ports)
        self._reserved_ports: set[int] = set()
        self._closed = False

    def session(self, host: str, role: SSHRole) -> SSHSession | None:
        state = self._hosts[host]
        if role == "fwd":
            return state.data
        return state.master.session if state.master else None

    def connected(self, host: str, role: SSHRole) -> bool:
        session = self.session(host, role)
        return session is not None and session.is_running()

    def connect(self, host: str, role: SSHRole) -> None:
        with self._locked_host(host) as state:
            if self.connected(host, role):
                return
            if role == "mgmt" and state.master:
                state.master.close()
                state.master = None
            if role == "fwd" and state.data:
                state.data.close()
                state.data = None
            path = master_socket(self._runtime_dir, host, role)
            api = podman_socket(self._runtime_dir, host)
            session = start_session(
                path,
                host,
                socket_forward=f"{api}:{_PODMAN_SOCKET}" if role == "mgmt" else None,
                wait_path=api if role == "mgmt" else None,
            )
            if role == "fwd":
                state.data = session
            else:
                try:
                    client = PodmanClient(base_url=f"unix://{api}", timeout=_CLIENT_TIMEOUT)
                except BaseException:
                    session.close()
                    raise
                state.master = _Master(session, api, client)

    def client(self, host: str) -> PodmanClient:
        master = self._hosts[host].master
        if master is None or not master.session.is_running():
            raise TransportError(f"management connection to {host!r} is offline")
        return master.client

    def forward(
        self,
        host: str,
        container_id: str,
        remote_ip: str,
        remote_port: int,
        *,
        local_port: int | None = None,
    ) -> int:
        """Ensure a local loopback tunnel to ``remote_ip:remote_port`` through Host SSH."""
        endpoint = (remote_ip, remote_port)
        with self._locked_host(host) as state:
            master = state.data
            if master is None or not master.is_running():
                raise TransportError(f"forwarding connection to {host!r} is offline")
            reserved: int | None = None
            if existing := state.tcp.get(endpoint):
                if existing.container_id == container_id and (
                    local_port is None or local_port == existing.port
                ):
                    if existing.session is master and existing.session.is_running():
                        return existing.port
                    reserved = existing.port
                else:
                    self._remove_tcp(state, endpoint)

            address = f"[{remote_ip}]" if ":" in remote_ip else remote_ip
            local, binding = self._bind_tcp(
                master, f"{address}:{remote_port}", reserved, local_port
            )
            state.tcp[endpoint] = _TCPForward(master, container_id, local, binding)
            if reserved is not None and reserved != local:
                self._release_port(reserved)
            return local

    def retain_endpoints(self, host: str, active: Collection[tuple[str, str, int]]) -> None:
        """Drop forwards whose ``(container_id, remote_ip, remote_port)`` is no longer active."""
        allowed = set(active)
        self._prune(host, lambda ep, fwd: (fwd.container_id, ep[0], ep[1]) not in allowed)

    def _prune(self, host: str, should_remove: Callable[[_Endpoint, _TCPForward], bool]) -> None:
        with self._locked_host(host) as state:
            for endpoint, forward in list(state.tcp.items()):
                if should_remove(endpoint, forward):
                    self._remove_tcp(state, endpoint)

    def _remove_tcp(self, state: _HostState, endpoint: _Endpoint) -> None:
        forward = state.tcp[endpoint]
        if forward.session.is_running():
            control_forward(forward.session.route, "cancel", forward.binding)
        del state.tcp[endpoint]
        self._release_port(forward.port)

    def _bind_tcp(
        self,
        session: SSHSession,
        remote: str,
        reserved: int | None,
        local_port: int | None,
    ) -> tuple[int, str]:
        if local_port is not None:
            candidates = [local_port]
        else:
            dynamic = [port for port in self._dynamic_ports if port != reserved]
            SystemRandom().shuffle(dynamic)
            candidates = ([reserved] if reserved is not None else []) + dynamic
        for port in candidates:
            already_reserved = reserved is not None and port == reserved
            if not already_reserved and not self._reserve_port(port):
                continue
            binding = f"{LISTEN_ADDRESS}:{port}:{remote}"
            try:
                control_forward(session.route, "forward", binding)
            except BaseException as exc:
                if not already_reserved:
                    self._release_port(port)
                if not isinstance(exc, TransportError) or self._port_available(port):
                    raise
                if local_port is not None:
                    raise TransportError(f"Local SSH tunnel port {port} is already in use") from exc
            else:
                return port, binding
        if local_port is not None:
            raise TransportError(f"Local SSH tunnel port {local_port} is already in use")
        raise TransportError(
            f"No available local SSH tunnel port in {DYNAMIC_PORTS.start}-{DYNAMIC_PORTS.stop - 1}"
        )

    def _reserve_port(self, port: int) -> bool:
        with self._port_lock:
            if port in self._reserved_ports or not self._port_available(port):
                return False
            self._reserved_ports.add(port)
            return True

    def _release_port(self, port: int) -> None:
        with self._port_lock:
            self._reserved_ports.discard(port)

    @staticmethod
    def _port_available(port: int) -> bool:
        try:
            with socket.socket() as listener:
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind((LISTEN_ADDRESS, port))
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            return False
        return True

    def close(self) -> None:
        with self._port_lock:
            if self._closed:
                return
            self._closed = True
        with ExitStack() as cleanup:
            cleanup.callback(self._reserved_ports.clear)
            for state in self._hosts.values():
                cleanup.callback(self._close_host, state)

    @staticmethod
    def _close_host(state: _HostState) -> None:
        with state.transport_lock:
            state.tcp.clear()
            if state.data:
                state.data.close()
            if state.master:
                state.master.close()

    @contextmanager
    def _locked_host(self, host: str) -> Generator[_HostState]:
        if host not in self._hosts:
            raise TransportError(f"unknown host: {host}")
        state = self._hosts[host]
        with state.transport_lock:
            if self._closed:
                raise TransportError("Host transport is closed")
            yield state
