"""Host and Workspace OpenSSH sessions with container-owned listeners."""

from __future__ import annotations

import errno
import hashlib
import shutil
import socket
import tempfile
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from random import SystemRandom
from threading import Lock

from podman import PodmanClient

from control.host import ssh
from control.host.spec import PublishedPort

_PODMAN_SOCKET = "/run/podman/podman.sock"
_DEFAULT_RUNTIME_PARENT = Path("/tmp")  # noqa: S108 - short parent; mkdtemp creates mode 0700
_CLIENT_TIMEOUT = 60.0
_PORTS = range(40000, 41000)

type _Endpoint = tuple[str, str, int]
type _Workspace = tuple[str, str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class _AgentForward:
    path: Path
    container_id: str


@dataclass(slots=True)
class _Master:
    session: ssh.SSHSession
    podman_path: Path
    client: PodmanClient
    agents: dict[str, _AgentForward] = field(default_factory=dict)

    def close(self) -> None:
        with ExitStack() as cleanup:
            cleanup.callback(self.podman_path.unlink, missing_ok=True)
            for agent in self.agents.values():
                cleanup.callback(agent.path.unlink, missing_ok=True)
            cleanup.callback(self.session.close)
            self.client.close()  # type: ignore[no-untyped-call]

    def remove_agent(self, remote: str) -> None:
        agent = self.agents[remote]
        if self.session.is_running():
            ssh.control_forward(self.session.route, "cancel", f"{agent.path}:{remote}")
        agent.path.unlink(missing_ok=True)
        del self.agents[remote]


@dataclass(frozen=True, slots=True)
class _TCPForward:
    session: ssh.SSHSession
    workspace: _Workspace | None
    container_id: str
    port: int
    binding: str


@dataclass(slots=True)
class _Host:
    lock: Lock = field(default_factory=Lock)
    attempted: bool = False
    master: _Master | None = None
    workspaces: dict[_Workspace, ssh.SSHSession] = field(default_factory=dict)
    tcp: dict[_Endpoint, _TCPForward] = field(default_factory=dict)

    def close_sessions(self) -> None:
        with ExitStack() as cleanup:
            if self.master is not None:
                cleanup.callback(self.master.close)
                self.master = None
            for session in self.workspaces.values():
                cleanup.callback(session.close)
            self.workspaces.clear()


class PodmanTransport:
    """Share Host connections without sharing listener ownership between containers."""

    def __init__(
        self,
        hosts: Collection[str],
        *,
        runtime_parent: Path | None = None,
        client_timeout: float = _CLIENT_TIMEOUT,
        fixed_ports: Collection[int] = (),
    ) -> None:
        self._client_timeout = client_timeout
        # OpenSSH adds a suffix to ControlPath; macOS Unix socket paths are short.
        self._runtime_dir = Path(
            tempfile.mkdtemp(prefix="codespace-", dir=runtime_parent or _DEFAULT_RUNTIME_PARENT)
        )
        self._runtime_dir.chmod(0o700)
        self._hosts = {host: _Host() for host in hosts}
        self._authentication_lock = Lock()
        self._port_lock = Lock()
        self._dynamic_ports = tuple(port for port in _PORTS if port not in fixed_ports)
        self._reserved_ports: set[int] = set()
        self._closed = False

    @property
    def runtime_dir(self) -> Path:
        return self._runtime_dir

    def client(self, host: str) -> PodmanClient:
        with self._locked_host(host) as state:
            return self._master(host, state).client

    def ssh_route(self, host: str) -> ssh.SSHRoute:
        with self._locked_host(host) as state:
            return self._master(host, state).session.route

    def unavailable_hosts(self) -> set[str]:
        """Find broken connections without waiting on SSH or opening new sessions."""
        unavailable = set()
        for host, state in self._hosts.items():
            if not state.lock.acquire(blocking=False):
                continue
            try:
                if self._closed:
                    return set()
                if state.attempted and (
                    state.master is None
                    or not state.master.session.is_running()
                    or any(not forward.session.is_running() for forward in state.tcp.values())
                ):
                    unavailable.add(host)
            finally:
                state.lock.release()
        return unavailable

    def forward_socket(self, host: str, remote_socket: str, *, connection_id: str) -> Path:
        if not remote_socket.startswith("/"):
            raise ssh.TransportError(f"remote Unix socket must be absolute: {remote_socket!r}")
        with self._locked_host(host) as state:
            master = self._master(host, state)
            if existing := master.agents.get(remote_socket):
                if existing.container_id == connection_id:
                    return existing.path
                master.remove_agent(remote_socket)
            path = self._socket_path("agent", host, remote_socket)
            path.unlink(missing_ok=True)
            ssh.control_forward(master.session.route, "forward", f"{path}:{remote_socket}")
            master.agents[remote_socket] = _AgentForward(path, connection_id)
            return path

    def forward_published_port(
        self,
        host: str,
        publication: PublishedPort,
        *,
        connection_id: str,
        local_port: int | None = None,
    ) -> int:
        if publication.protocol != "tcp":
            raise ssh.TransportError("OpenSSH port forwarding only supports TCP")
        # Wildcard listeners must be reached via a concrete loopback address.
        address = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(  # noqa: S104
            publication.host_ip, publication.host_ip
        )
        return self.forward_tcp(
            host,
            host,
            port=publication.published,
            remote_host=address,
            connection_id=connection_id,
            local_port=local_port,
        )

    def forward_tcp(
        self,
        host: str,
        destination: str,
        *,
        port: int,
        connection_id: str,
        local_port: int | None = None,
        remote_host: str = "127.0.0.1",
        workspace_options: Callable[[ssh.SSHRoute], list[str]] | None = None,
    ) -> int:
        endpoint = (destination, remote_host, port)
        with self._locked_host(host) as state:
            master = self._master(host, state).session
            workspace = (
                (destination, connection_id, tuple(workspace_options(master.route)))
                if workspace_options is not None
                else None
            )
            reserved = None
            if existing := state.tcp.get(endpoint):
                if (
                    existing.container_id == connection_id
                    and existing.workspace == workspace
                    and (local_port is None or local_port == existing.port)
                ):
                    if existing.session.is_running():
                        return existing.port
                    reserved = existing.port
                else:
                    self._remove_tcp(state, endpoint)

            session = (
                master if workspace is None else self._workspace_session(host, state, workspace)
            )
            address = f"[{remote_host}]" if ":" in remote_host else remote_host
            try:
                local, binding = self._bind_tcp(session, f"{address}:{port}", reserved, local_port)
            except BaseException:
                if workspace is not None:
                    self._retire_workspace(state, workspace)
                raise
            state.tcp[endpoint] = _TCPForward(session, workspace, connection_id, local, binding)
            return local

    def _bind_tcp(
        self, session: ssh.SSHSession, remote: str, reserved: int | None, local_port: int | None
    ) -> tuple[int, str]:
        requested = reserved if reserved is not None else local_port
        if requested is None:
            candidates = list(self._dynamic_ports)
            SystemRandom().shuffle(candidates)
        else:
            candidates = [requested]
        for port in candidates:
            if reserved is None and not self._reserve_port(port):
                continue
            binding = f"127.0.0.1:{port}:{remote}"
            try:
                ssh.control_forward(session.route, "forward", binding)
            except BaseException as exc:
                if reserved is None:
                    self._release_port(port)
                # Mux errors omit bind details; verify collisions before retrying.
                if not isinstance(exc, ssh.TransportError) or self._port_available(port):
                    raise
                if requested is not None:
                    raise ssh.TransportError(
                        f"Local SSH tunnel port {port} is already in use"
                    ) from exc
            else:
                return port, binding
        if requested is not None:
            raise ssh.TransportError(f"Local SSH tunnel port {requested} is already in use")
        raise ssh.TransportError(
            f"No available local SSH tunnel port in {_PORTS.start}-{_PORTS.stop - 1}"
        )

    def close_forwards(self, host: str, connection_id: str) -> None:
        self._prune(host, lambda owner: owner == connection_id)

    def retain_forwards(self, host: str, connection_ids: Collection[str]) -> None:
        active = set(connection_ids)
        self._prune(host, lambda owner: owner not in active)

    def _prune(self, host: str, remove: Callable[[str], bool]) -> None:
        with self._locked_host(host) as state:
            for endpoint, forward in list(state.tcp.items()):
                if remove(forward.container_id):
                    self._remove_tcp(state, endpoint)
            if master := state.master:
                for remote, agent in list(master.agents.items()):
                    if remove(agent.container_id):
                        master.remove_agent(remote)

    def _remove_tcp(self, state: _Host, endpoint: _Endpoint) -> None:
        forward = state.tcp[endpoint]
        if forward.session.is_running():
            ssh.control_forward(forward.session.route, "cancel", forward.binding)
        del state.tcp[endpoint]
        self._release_port(forward.port)
        if forward.workspace is not None:
            self._retire_workspace(state, forward.workspace)

    @staticmethod
    def _retire_workspace(state: _Host, workspace: _Workspace) -> None:
        if any(forward.workspace == workspace for forward in state.tcp.values()):
            return
        if session := state.workspaces.pop(workspace, None):
            session.close()

    def _reserve_port(self, port: int) -> bool:
        with self._port_lock:
            if port in self._reserved_ports or not self._port_available(port):
                return False
            self._reserved_ports.add(port)
            return True

    def _release_port(self, port: int) -> None:
        with self._port_lock:
            self._reserved_ports.remove(port)

    @staticmethod
    def _port_available(port: int) -> bool:
        # OpenSSH cannot inherit this socket or accept -L port 0.
        try:
            with socket.socket() as listener:
                # Match OpenSSH: a previous connection in TIME_WAIT is not a listener.
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind(("127.0.0.1", port))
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
            cleanup.callback(shutil.rmtree, self._runtime_dir, ignore_errors=True)
            for state in self._hosts.values():
                cleanup.callback(self._close_host, state)

    @staticmethod
    def _close_host(state: _Host) -> None:
        with state.lock:
            state.tcp.clear()
            state.close_sessions()

    @contextmanager
    def _locked_host(self, host: str) -> Iterator[_Host]:
        if host not in self._hosts:
            raise ssh.TransportError(f"unknown host: {host}")
        state = self._hosts[host]
        with state.lock:
            if self._closed:
                raise ssh.TransportError("Podman transport is closed")
            yield state

    def _socket_path(self, prefix: str, *parts: str) -> Path:
        digest = hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]
        return self._runtime_dir / f"{prefix}-{digest}.sock"

    def _start_session(
        self,
        path: Path,
        destination: str,
        options: Sequence[str],
        *,
        socket_forward: str | None = None,
    ) -> ssh.SSHSession:
        # Hosts may share a GSSAPI ProxyJump credential cache. Never hold this lock for mux I/O.
        with self._authentication_lock:
            return ssh.start_session(
                path, destination, options=options, socket_forward=socket_forward
            )

    def _master(self, host: str, state: _Host) -> _Master:
        if state.master is not None and state.master.session.is_running():
            return state.master
        state.close_sessions()  # Keep TCP reservations; they belong to containers, not processes.
        state.attempted = True
        path = self._socket_path("podman", host)
        path.unlink(missing_ok=True)
        session = self._start_session(
            self._socket_path("control", host),
            host,
            ["-o", "StreamLocalBindUnlink=yes"],
            socket_forward=f"{path}:{_PODMAN_SOCKET}",
        )
        try:
            client = PodmanClient(base_url=f"unix://{path}", timeout=self._client_timeout)
        except BaseException:
            session.close()
            path.unlink(missing_ok=True)
            raise
        state.master = _Master(session, path, client)
        return state.master

    def _workspace_session(self, host: str, state: _Host, key: _Workspace) -> ssh.SSHSession:
        if session := state.workspaces.get(key):
            if session.is_running():
                return session
            session.close()
        destination, container, options = key
        path = self._socket_path("workspace", host, destination, container, *options)
        session = self._start_session(path, destination, options)
        state.workspaces[key] = session
        return session
