"""Single-layer Host OpenSSH transport, Podman client operations, and Host FS helpers."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import posixpath
import shlex
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable, Collection, Generator, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from ipaddress import ip_address
from pathlib import Path
from random import SystemRandom
from threading import Lock
from typing import Any, Literal, cast

from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import NotFound, PodmanError

from control.config import (
    LABEL_IMAGE,
    LABEL_KIND,
    LABEL_NAME,
    ContainerOptions,
    PullPolicy,
    ResourceKind,
    ResourceNotFound,
    Target,
    container_network_names,
    container_secret_names,
)

_PODMAN_SOCKET = "/run/podman/podman.sock"
_DEFAULT_RUNTIME_PARENT = Path("/tmp")  # noqa: S108 - short parent for macOS Unix socket limit
_START_TIMEOUT = 30.0
_CONNECT_TIMEOUT = 10
_START_INTERVAL = 0.05
_SERVER_ALIVE_INTERVAL = 5
_SERVER_ALIVE_COUNT_MAX = 3
_CLIENT_TIMEOUT = 60.0
_PULL_TIMEOUT = 15 * 60.0
_READY_TIMEOUT = 30.0
_READY_INTERVAL = 0.25
_LOG_TAIL = 2000
_PORTS = range(40000, 41000)

HOST_DATA_DIR_NAME = "codespace"
WORKSPACES_DATA_DIR_NAME = "workspaces"
SERVICES_DATA_DIR_NAME = "services"

type _Endpoint = tuple[str, int]


class TransportError(RuntimeError):
    """Raised when a configured Host cannot expose Podman or an SSH route."""


@dataclass(frozen=True, slots=True)
class SSHRoute:
    """Connection handle for commands and port forwards through one Host."""

    host: str
    control_path: Path | None = None


@dataclass(slots=True)
class SSHSession:
    destination: str
    control_path: Path
    process: subprocess.Popen[bytes]
    _closed: bool = field(default=False, init=False)

    @property
    def route(self) -> SSHRoute:
        return SSHRoute(self.destination, self.control_path)

    def is_running(self) -> bool:
        return not self._closed and self.process.poll() is None and self.control_path.exists()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            _stop_process(self.process)
        finally:
            self.control_path.unlink(missing_ok=True)
            self.control_path.with_suffix(".stderr").unlink(missing_ok=True)


def ssh_base_options(control_path: Path | None) -> list[str]:
    options = ["-o", "BatchMode=yes"]
    if control_path is not None:
        options += ["-o", f"ControlPath={control_path}"]
    return options


def run_host(
    route: SSHRoute,
    remote_command: str,
    *,
    timeout: float,
    action: str,
) -> subprocess.CompletedProcess[str]:
    """Execute one non-interactive shell command on a Host over SSH."""
    command = ["ssh", *ssh_base_options(route.control_path), route.host, remote_command]
    try:
        return subprocess.run(  # noqa: S603
            command,
            check=True,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        stderr = (
            exc.stderr.strip()
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr
            else ""
        )
        raise RuntimeError(f"failed to {action} on host {route.host!r}: {stderr or exc}") from exc


def start_session(
    control_path: Path,
    destination: str,
    *,
    socket_forward: str | None = None,
    wait_path: Path | None = None,
) -> SSHSession:
    control_path.unlink(missing_ok=True)
    command = [
        "ssh",
        "-N",
        *ssh_base_options(control_path),
        "-o",
        "ControlMaster=yes",
        "-o",
        "ControlPersist=no",
        "-o",
        "ForkAfterAuthentication=no",
        "-o",
        f"ConnectTimeout={_CONNECT_TIMEOUT}",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        f"ServerAliveInterval={_SERVER_ALIVE_INTERVAL}",
        "-o",
        f"ServerAliveCountMax={_SERVER_ALIVE_COUNT_MAX}",
        "-o",
        "Compression=no",
        "-o",
        "IPQoS=none",
        "-o",
        "GatewayPorts=no",
        "-o",
        "StreamLocalBindUnlink=yes",
        *(["-L", socket_forward] if socket_forward is not None else []),
        destination,
    ]
    stderr_path = control_path.with_suffix(".stderr")
    try:
        with stderr_path.open("wb") as stderr:
            stderr_path.chmod(0o600)
            process = subprocess.Popen(  # noqa: S603
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr,
            )
    except OSError as exc:
        stderr_path.unlink(missing_ok=True)
        raise TransportError(f"could not start SSH master for {destination!r}: {exc}") from exc
    session = SSHSession(destination, control_path, process)
    try:
        _await_control_socket(session, wait_path=wait_path)
    except BaseException:
        session.close()
        raise
    return session


def _await_control_socket(session: SSHSession, *, wait_path: Path | None = None) -> None:
    deadline = time.monotonic() + _START_TIMEOUT
    while time.monotonic() < deadline:
        if session.process.poll() is not None:
            message = _tunnel_stderr(session.control_path)
            raise TransportError(
                f"SSH master for {session.destination!r} exited: {message or 'ssh exited'}"
            )
        if session.control_path.exists() and (wait_path is None or wait_path.exists()):
            return
        time.sleep(_START_INTERVAL)
    message = _tunnel_stderr(session.control_path)
    detail = f": {message}" if message else ""
    raise TransportError(
        f"SSH master for {session.destination!r} did not create control socket "
        f"within {_START_TIMEOUT:g} seconds{detail}"
    )


def _tunnel_stderr(control_path: Path) -> str:
    with control_path.with_suffix(".stderr").open("rb") as stderr:
        stderr.seek(0, 2)
        stderr.seek(max(0, stderr.tell() - 65536))
        return stderr.read().decode("utf-8", "replace").strip()


def control_forward(
    route: SSHRoute,
    action: Literal["forward", "cancel"],
    forward: str,
) -> None:
    command = [
        "ssh",
        "-O",
        action,
        "-F",
        "/dev/null",
        *ssh_base_options(route.control_path),
        "-L",
        forward,
        route.host,
    ]
    try:
        result = subprocess.run(  # noqa: S603
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=_START_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise TransportError(f"SSH -O {action} for {route.host!r} failed: {exc}") from exc
    stderr = (result.stderr or b"").decode("utf-8", "replace").strip()
    failed = result.returncode != 0
    if action == "cancel":
        lines = stderr.splitlines()
        if "mux_client_forward: forwarding request failed: port not forwarded" in lines:
            return
        failed = failed or "muxclient: master cancel forward request failed" in lines
    if failed:
        raise TransportError(f"SSH -O {action} for {route.host!r} failed: {stderr or 'ssh exited'}")


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=2)
    if process.poll() is None:
        process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=2)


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
    op_lock: Lock = field(default_factory=Lock)
    attempted: bool = False
    master: _Master | None = None
    tcp: dict[_Endpoint, _TCPForward] = field(default_factory=dict)
    data_paths: HostDataPaths | None = None

    def close_master(self) -> None:
        if self.master is not None:
            master = self.master
            self.master = None
            master.close()


class HostTransport:
    """One OpenSSH ControlMaster per Host sharing Podman API and direct container TCP tunnels."""

    def __init__(
        self,
        hosts: Collection[str],
        *,
        runtime_parent: Path | None = None,
        client_timeout: float = _CLIENT_TIMEOUT,
        fixed_ports: Collection[int] = (),
    ) -> None:
        self._client_timeout = client_timeout
        self._runtime_dir = Path(
            tempfile.mkdtemp(prefix="codespace-", dir=runtime_parent or _DEFAULT_RUNTIME_PARENT)
        )
        self._runtime_dir.chmod(0o700)
        self._hosts = {host: _HostState() for host in hosts}
        self._auth_lock = Lock()
        self._port_lock = Lock()
        self._dynamic_ports = tuple(port for port in _PORTS if port not in fixed_ports)
        self._reserved_ports: set[int] = set()
        self._closed = False

    @property
    def hosts(self) -> tuple[str, ...]:
        return tuple(self._hosts)

    def lock(self, host: str) -> Lock:
        return self._hosts[host].op_lock

    def client(self, host: str) -> PodmanClient:
        with self._locked_host(host) as state:
            return self._master(host, state).client

    def route(self, host: str) -> SSHRoute:
        with self._locked_host(host) as state:
            return self._master(host, state).session.route

    def data_paths(self, host: str) -> HostDataPaths:
        with self._locked_host(host) as state:
            if state.data_paths is None:
                state.data_paths = resolve_data_paths(self._master(host, state).session.route)
            return state.data_paths

    def unavailable_hosts(self) -> set[str]:
        """Detect dropped Host sessions without blocking on SSH I/O."""
        unavailable: set[str] = set()
        for host, state in self._hosts.items():
            if not state.transport_lock.acquire(blocking=False):
                continue
            try:
                if self._closed:
                    return set()
                if state.attempted and (
                    state.master is None or not state.master.session.is_running()
                ):
                    unavailable.add(host)
            finally:
                state.transport_lock.release()
        return unavailable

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
            master = self._master(host, state).session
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
            return local

    def forward_published(
        self,
        host: str,
        container_id: str,
        publication: PublishedPort,
        *,
        local_port: int | None = None,
    ) -> int:
        remote_ip, remote_port = published_endpoint(publication)
        return self.forward(host, container_id, remote_ip, remote_port, local_port=local_port)

    def close_forwards(self, host: str, container_id: str) -> None:
        self._prune(host, lambda _ep, fwd: fwd.container_id == container_id)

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
            binding = f"127.0.0.1:{port}:{remote}"
            try:
                control_forward(session.route, "forward", binding)
            except BaseException as exc:
                if not already_reserved:
                    self._release_port(port)
                if not isinstance(exc, TransportError) or self._port_available(port):
                    raise
                if local_port is not None:
                    raise TransportError(f"Local SSH tunnel port {port} is already in use") from exc
                if already_reserved:
                    self._release_port(port)
            else:
                return port, binding
        if local_port is not None:
            raise TransportError(f"Local SSH tunnel port {local_port} is already in use")
        raise TransportError(
            f"No available local SSH tunnel port in {_PORTS.start}-{_PORTS.stop - 1}"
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
    def _close_host(state: _HostState) -> None:
        with state.transport_lock:
            state.tcp.clear()
            state.close_master()

    @contextmanager
    def _locked_host(self, host: str) -> Generator[_HostState]:
        if host not in self._hosts:
            raise TransportError(f"unknown host: {host}")
        state = self._hosts[host]
        with state.transport_lock:
            if self._closed:
                raise TransportError("Host transport is closed")
            yield state

    def _socket_path(self, prefix: str, host: str) -> Path:
        digest = hashlib.sha256(host.encode()).hexdigest()[:16]
        return self._runtime_dir / f"{prefix}-{digest}.sock"

    def _master(self, host: str, state: _HostState) -> _Master:
        if state.master is not None and state.master.session.is_running():
            return state.master
        state.close_master()
        state.attempted = True
        podman_path = self._socket_path("podman", host)
        podman_path.unlink(missing_ok=True)
        # Serialize new SSH sessions to avoid GSSAPI ProxyJump cache races.
        with self._auth_lock:
            session = start_session(
                self._socket_path("control", host),
                host,
                socket_forward=f"{podman_path}:{_PODMAN_SOCKET}",
                wait_path=podman_path,
            )
        try:
            client = PodmanClient(base_url=f"unix://{podman_path}", timeout=self._client_timeout)
        except BaseException:
            session.close()
            podman_path.unlink(missing_ok=True)
            raise
        state.master = _Master(session, podman_path, client)
        return state.master


@dataclass(frozen=True, slots=True)
class HostDataPaths:
    root: str

    @property
    def workspaces(self) -> str:
        return f"{self.root}/{WORKSPACES_DATA_DIR_NAME}"

    @property
    def services(self) -> str:
        return f"{self.root}/{SERVICES_DATA_DIR_NAME}"

    def workspace(self, project: str) -> str:
        return f"{self.workspaces}/{project}"

    def service(self, service: str) -> str:
        return f"{self.services}/{service}"

    def for_target(self, target: Target) -> str:
        if target.kind == "workspace":
            return self.workspace(target.name)
        return self.service(target.name)


def resolve_data_paths(route: SSHRoute) -> HostDataPaths:
    command = (
        f'mkdir -p -- "$HOME/{HOST_DATA_DIR_NAME}/{WORKSPACES_DATA_DIR_NAME}" '
        f'"$HOME/{HOST_DATA_DIR_NAME}/{SERVICES_DATA_DIR_NAME}" '
        f'&& printf %s "$HOME/{HOST_DATA_DIR_NAME}"'
    )
    result = run_host(route, command, timeout=15.0, action="resolve codespace data root")
    root = result.stdout.strip()
    if not root.startswith("/"):
        raise RuntimeError(f"host {route.host!r} returned non-absolute data root: {root!r}")
    return HostDataPaths(root=root)


def prepare_directories(route: SSHRoute, targets: list[str]) -> None:
    if not targets:
        return
    for path in targets:
        if not path.startswith("/"):
            raise RuntimeError(f"refusing to prepare non-absolute path: {path!r}")
    run_host(
        route,
        "mkdir -p -- " + " ".join(shlex.quote(path) for path in targets),
        timeout=15.0,
        action=f"prepare directories {targets!r}",
    )


def list_workspace_dirs(route: SSHRoute, root: str) -> list[str]:
    """List ``<project>`` directories directly below the managed workspace root."""
    if not root.startswith("/"):
        raise RuntimeError(f"refusing to list non-absolute workspace root: {root!r}")
    result = run_host(
        route,
        f"find {shlex.quote(root)} -mindepth 1 -maxdepth 1 -type d -print0",
        timeout=30.0,
        action=f"list workspaces below {root!r}",
    )
    prefix = root.rstrip("/") + "/"
    paths = [path for path in result.stdout.split("\0") if path]
    if any(not path.startswith(prefix) for path in paths):
        raise RuntimeError(f"host {route.host!r} returned a directory outside {root!r}")
    return sorted(paths)


def read_host_environment(route: SSHRoute, names: list[str]) -> dict[str, str]:
    if not names:
        return {}
    result = run_host(route, "env -0", timeout=15.0, action="read exported environment")
    requested = set(names)
    environment: dict[str, str] = {}
    for entry in result.stdout.split("\0"):
        name, separator, value = entry.partition("=")
        if not separator or name not in requested:
            continue
        if name in environment:
            raise RuntimeError(
                f"host {route.host!r} exported environment variable {name!r} more than once"
            )
        environment[name] = value
    missing = sorted(requested - environment.keys())
    if missing:
        raise RuntimeError(
            f"host {route.host!r} does not export configured environment variables: {missing}"
        )
    return {name: environment[name] for name in names}


@dataclass(frozen=True, slots=True)
class PublishedPort:
    target: int
    published: int
    host_ip: str
    protocol: str


def published_endpoint(publication: PublishedPort) -> tuple[str, int]:
    if publication.protocol != "tcp":
        raise TransportError("OpenSSH port forwarding only supports TCP")
    remote_ip = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(  # noqa: S104
        publication.host_ip, publication.host_ip
    )
    return remote_ip, publication.published


@dataclass(frozen=True, slots=True)
class ContainerInfo:
    """Normalized runtime state for one managed Workspace or Service container."""

    kind: ResourceKind
    name: str
    host: str
    container_id: str
    image: str
    status: str
    ip: str | None
    published_ports: list[PublishedPort] = field(default_factory=list)

    @property
    def target(self) -> Target:
        return Target(self.kind, self.name, self.host)


def list_containers(
    client: PodmanClient,
    host: str,
    *,
    kind: ResourceKind | None = None,
) -> list[ContainerInfo]:
    label_filter = f"{LABEL_KIND}={kind}" if kind is not None else LABEL_KIND
    found = client.containers.list(all=True, filters={"label": label_filter})
    candidates: list[tuple[Target, Container, str]] = []
    for item in found:
        labels = item.labels
        item_kind = labels.get(LABEL_KIND)
        item_name = labels.get(LABEL_NAME)
        if item_kind not in {"workspace", "service"} or not item_name:
            continue
        target = Target(cast("ResourceKind", item_kind), item_name, host)
        if item.name != target.container_name:
            continue
        candidates.append((target, item, container_status(item)))

    running_ids = [cast("str", item.id) for _t, item, status in candidates if status == "running"]
    inspected_map: dict[str, Container | None] = {}
    if len(running_ids) == 1:
        cid = running_ids[0]
        try:
            inspected_map[cid] = client.containers.get(cid)
        except NotFound:
            inspected_map[cid] = None
    elif len(running_ids) > 1:

        def _inspect(cid: str) -> tuple[str, Container | None]:
            try:
                return cid, client.containers.get(cid)
            except NotFound:
                return cid, None

        with ThreadPoolExecutor(max_workers=min(8, len(running_ids))) as pool:
            inspected_map = dict(pool.map(_inspect, running_ids))

    items: list[ContainerInfo] = []
    for target, item, status in candidates:
        cid = cast("str", item.id)
        ip: str | None = None
        ports = published_ports(item)
        if status == "running":
            inspected = inspected_map.get(cid)
            if inspected is None:
                continue
            ip = container_ip(inspected)
            ports = published_ports(inspected)
        items.append(
            ContainerInfo(
                kind=target.kind,
                name=target.name,
                host=host,
                container_id=cid,
                image=item.labels.get(LABEL_IMAGE, ""),
                status=status,
                ip=ip,
                published_ports=ports,
            )
        )
    return sorted(items, key=lambda info: (info.kind, info.name))


def find_container(client: PodmanClient, target: Target) -> Container | None:
    try:
        found = client.containers.get(target.container_name)
    except NotFound:
        return None
    if any(found.labels.get(key) != value for key, value in target.labels.items()):
        raise RuntimeError(
            f"container {target.container_name!r} exists without the required Codespace labels"
        )
    return found


def require_container(client: PodmanClient, target: Target) -> Container:
    found = find_container(client, target)
    if found is None:
        raise ResourceNotFound(
            f"{target.kind} container {target.container_name!r} not found on host {target.host!r}"
        )
    return found


def container_status(container: Container) -> str:
    state = container.attrs["State"]
    return cast("str", state if isinstance(state, str) else state["Status"])


def container_ip(container: Container, *, ipv4_only: bool = False) -> str | None:
    networks = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
    fields = ("IPAddress",) if ipv4_only else ("IPAddress", "GlobalIPv6Address")
    for name in sorted(networks, key=lambda key: (key != "podman", key)):
        for field_name in fields:
            try:
                address = ip_address(networks[name].get(field_name, ""))
            except ValueError:
                continue
            if not address.is_loopback and not address.is_unspecified:
                return str(address)
    return None


def published_ports(container: Container) -> list[PublishedPort]:
    """Read actual Host port bindings from Libpod list or inspect attributes."""
    ports: list[PublishedPort] = []
    if "NetworkSettings" in container.attrs:
        for destination, bindings in (
            container.attrs["NetworkSettings"].get("Ports") or {}
        ).items():
            target, protocol = destination.split("/")
            for binding in bindings or []:
                ports.append(
                    PublishedPort(
                        target=int(target),
                        published=int(binding["HostPort"]),
                        host_ip=str(binding["HostIp"]),
                        protocol=protocol,
                    )
                )
    else:
        for binding in container.attrs.get("Ports") or []:
            if not binding.get("host_port"):
                continue
            for offset in range(int(binding.get("range", 1))):
                ports.append(
                    PublishedPort(
                        target=int(binding["container_port"]) + offset,
                        published=int(binding["host_port"]) + offset,
                        host_ip=str(binding["host_ip"]),
                        protocol=str(binding["protocol"]),
                    )
                )
    return sorted(ports, key=lambda p: (p.target, p.protocol, p.host_ip, p.published))


def require_dependencies(client: PodmanClient, options: Mapping[str, Any]) -> None:
    for name in container_network_names(options):
        if not client.networks.exists(name):
            raise RuntimeError(f"Podman network {name!r} must be created on the Host")
    for secret in container_secret_names(options):
        if not client.secrets.exists(secret):
            raise RuntimeError(
                f"Podman secret {secret!r} is not registered on the host; "
                "run `codespace secrets sync --apply` first"
            )


def pull_image(
    client: PodmanClient,
    image: str,
    policy: PullPolicy = "always",
    *,
    platform: str | None = None,
) -> None:
    pull_client = PodmanClient(
        base_url=client.api.base_url.geturl(),
        version=client.api.version,
        timeout=_PULL_TIMEOUT,
    )
    try:
        events = cast(
            "Iterator[dict[str, str]]",
            pull_client.images.pull(
                image, stream=True, decode=True, policy=policy, platform=platform
            ),
        )
        for event in events:
            if error := event.get("error"):
                raise PodmanError(f"failed to pull {image}: {error}")
    finally:
        pull_client.close()  # type: ignore[no-untyped-call]


def create_container(
    client: PodmanClient,
    target: Target,
    image: str,
    options: ContainerOptions,
    *,
    hostname: str | None = None,
) -> Container:
    run_options: ContainerOptions = {
        **options,
        "name": target.container_name,
        "labels": {**target.labels, LABEL_IMAGE: image},
    }
    if hostname is not None and "hostname" not in run_options:
        run_options["hostname"] = hostname
    created = client.containers.run(image, detach=True, **run_options)
    if not isinstance(created, Container):
        raise TypeError(f"expected Container, got {type(created)}")
    _wait_running(created)
    return created


def _wait_running(container: Container) -> None:
    deadline = time.monotonic() + _READY_TIMEOUT
    while True:
        container.reload()
        if container.status == "running":
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(_READY_INTERVAL)
    state = container.attrs["State"]
    details = [f"status={container.status}"]
    if isinstance(state, dict):
        if (exit_code := state.get("ExitCode")) is not None:
            details.append(f"exit_code={exit_code}")
        if state.get("OOMKilled"):
            details.append("oom_killed=true")
        if error := state.get("Error"):
            details.append(f"error={error}")
    logs = container_logs(container).strip()
    suffix = f": {logs}" if logs else ""
    raise RuntimeError(
        f"container {container.name} did not reach running state ({', '.join(details)}){suffix}"
    )


def remove_container(container: Container) -> None:
    container.stop(ignore=True)
    container.remove(force=True)


def exec_container(
    client: PodmanClient,
    container_name: str,
    command: list[str],
    *,
    user: str = "x",
    timeout: float = 60.0,
) -> tuple[int, str, str]:
    """Execute one command inside a running container and return ``(exit_code, stdout, stderr)``."""
    exec_client = PodmanClient(
        base_url=client.api.base_url.geturl(),
        version=client.api.version,
        timeout=timeout,
    )
    try:
        running = exec_client.containers.get(container_name)
        exit_code, output = running.exec_run(command, user=user, demux=True)
    finally:
        exec_client.close()  # type: ignore[no-untyped-call]
    stdout_raw, stderr_raw = cast("tuple[bytes | None, bytes | None]", output)
    stdout = (stdout_raw or b"").decode("utf-8", "replace")
    stderr = (stderr_raw or b"").decode("utf-8", "replace")
    return int(exit_code if exit_code is not None else 1), stdout, stderr


def container_logs(container: Container) -> str:
    result = container.logs(
        stdout=True,
        stderr=True,
        stream=False,
        timestamps=True,
        tail=_LOG_TAIL,
    )
    raw = b"".join(cast("Iterator[bytes]", result))
    return raw.decode("utf-8", "replace")


def remove_data_directory(
    client: PodmanClient,
    image: str,
    data_root: str,
    target_path: str,
) -> None:
    normalized_root = posixpath.normpath(data_root)
    normalized_target = posixpath.normpath(target_path)
    if (
        not normalized_root.startswith("/")
        or not normalized_target.startswith("/")
        or posixpath.commonpath((normalized_root, normalized_target)) != normalized_root
        or normalized_target == normalized_root
    ):
        raise RuntimeError(f"refusing to remove {target_path!r} outside root {data_root!r}")
    helper = client.containers.run(
        image,
        name=None,
        entrypoint=["/bin/rm"],
        command=["-rf", "--", normalized_target],
        detach=True,
        user="0",
        security_opt=["disable"],
        mounts=[{"type": "bind", "source": normalized_root, "target": normalized_root}],
    )
    if not isinstance(helper, Container):
        raise RuntimeError("expected a detached directory-removal container")
    try:
        exit_code = helper.wait()
        if exit_code != 0:
            detail = container_logs(helper).strip()
            raise RuntimeError(f"failed to remove {target_path!r} ({exit_code}): {detail}")
    finally:
        helper.remove(force=True)
