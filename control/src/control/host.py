"""Native Host sockets, SSH commands, and the Host operation lock."""

from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from control.config.ports import DataTunnel
from control.config.schema import RUNTIME_DIR, ResourceKind, Target
from control.errors import ResourceConflict, TransportError

if TYPE_CHECKING:
    from podman import PodmanClient


def acquire_host_lock(host: str) -> TextIO:
    """Hold the Host operation lock until the returned file is closed."""
    lock_file = (RUNTIME_DIR / f"{host}.lock").open("a", encoding="utf-8")
    try:
        flock(lock_file, LOCK_EX | LOCK_NB)
    except OSError as exc:
        lock_file.close()
        if isinstance(exc, BlockingIOError):
            raise ResourceConflict(f"host {host} is busy") from exc
        raise
    return lock_file


@dataclass(frozen=True, slots=True)
class HostSockets:
    host: str
    directory: Path = RUNTIME_DIR

    @property
    def management(self) -> Path:
        return self.directory / f"{self.host}.manage.sock"

    def data_tunnel(self, tunnel: DataTunnel) -> Path:
        return self.directory / f"{self.host}.{tunnel}-forward.sock"

    @property
    def podman(self) -> Path:
        return self.directory / f"{self.host}.podman.sock"


class HostConnection:
    def __init__(self, name: str, directory: Path = RUNTIME_DIR) -> None:
        from podman import PodmanClient

        self.name = name
        self._sockets = HostSockets(name, directory)
        self._client = PodmanClient(base_url=f"unix://{self._sockets.podman}", timeout=60)

    @property
    def management_socket(self) -> Path:
        return self._sockets.management

    @property
    def client(self) -> PodmanClient:
        if not self._sockets.podman.is_socket():
            raise TransportError(f"management connection to {self.name!r} is unavailable")
        return self._client

    def data_tunnel_online(self, tunnel: DataTunnel) -> bool:
        path = self._sockets.data_tunnel(tunnel)
        command = ["ssh", "-F", "/dev/null", "-S", str(path), "-O", "check", self.name]
        try:
            result = subprocess.run(  # noqa: S603
                command, capture_output=True, stdin=subprocess.DEVNULL, timeout=2
            )
        except OSError, subprocess.TimeoutExpired:
            return False
        return result.returncode == 0

    def close(self) -> None:
        self._client.close()  # type: ignore[no-untyped-call]


def _ssh_proxies(host: str) -> dict[str, str]:
    try:
        result = subprocess.run(  # noqa: S603
            ["/usr/bin/ssh", "-G", "--", host],
            check=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"could not resolve OpenSSH configuration for {host!r}") from exc
    return {
        option: value
        for line in result.stdout.splitlines()
        for option, _, value in [line.partition(" ")]
        if option in {"proxyjump", "proxycommand"} and value.lower() != "none"
    }


def proxy_jump(host: str) -> str:
    """Resolve a named ProxyJump whose own SSH route is direct."""
    jump = _ssh_proxies(host).get("proxyjump", "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", jump):
        raise ValueError(f"jump access for {host!r} requires one named OpenSSH ProxyJump")
    if _ssh_proxies(jump):
        raise ValueError(f"ProxyJump {jump!r} for {host!r} must be directly reachable")
    return jump


def run_host(
    connection: HostConnection,
    remote_command: str,
    *,
    timeout: float,
    action: str,
) -> subprocess.CompletedProcess[str]:
    """Execute one non-interactive shell command on a Host over SSH."""
    # A lost mux socket must never cause ssh to authenticate a new session.
    command = [
        "ssh",
        "-F",
        "/dev/null",
        "-o",
        "ProxyCommand=false",
        "-oBatchMode=yes",
        "-S",
        str(connection.management_socket),
        connection.name,
        remote_command,
    ]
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
        if isinstance(exc, subprocess.CalledProcessError) and exc.returncode == 255:
            raise TransportError(
                f"management connection to {connection.name!r} is unavailable"
            ) from exc
        raise RuntimeError(
            f"failed to {action} on host {connection.name!r}: {stderr or exc}"
        ) from exc


@dataclass(frozen=True, slots=True)
class HostDataPaths:
    root: str

    def resource_root(self, kind: ResourceKind) -> str:
        return f"{self.root}/{kind}s"

    def for_target(self, target: Target) -> str:
        return f"{self.resource_root(target.kind)}/{target.name}"


def resolve_data_paths(connection: HostConnection) -> HostDataPaths:
    command = 'printf %s "$HOME/codespace"'
    result = run_host(connection, command, timeout=15.0, action="resolve codespace data root")
    root = result.stdout.strip()
    if not root.startswith("/"):
        raise RuntimeError(f"host {connection.name!r} returned non-absolute data root: {root!r}")
    return HostDataPaths(root=root)


def prepare_directories(connection: HostConnection, targets: list[str]) -> None:
    run_host(
        connection,
        "mkdir -p -- " + " ".join(shlex.quote(path) for path in targets),
        timeout=15.0,
        action=f"prepare directories {targets!r}",
    )


def list_data_dirs(connection: HostConnection, root: str) -> list[str]:
    """List direct children of a managed data root, including on a fresh Host."""
    quoted = shlex.quote(root)
    result = run_host(
        connection,
        f"if test -e {quoted}; then find {quoted} -mindepth 1 -maxdepth 1 -type d -print0; fi",
        timeout=30.0,
        action=f"list directories below {root!r}",
    )
    return sorted(filter(None, result.stdout.split("\0")))


def read_host_environment(connection: HostConnection, names: list[str]) -> dict[str, str]:
    result = run_host(connection, "env -0", timeout=15.0, action="read exported environment")
    requested = set(names)
    environment: dict[str, str] = {}
    for entry in result.stdout.split("\0"):
        name, separator, value = entry.partition("=")
        if not separator or name not in requested:
            continue
        environment[name] = value
    missing = sorted(requested - environment.keys())
    if missing:
        raise RuntimeError(
            f"host {connection.name!r} does not export configured environment variables: {missing}"
        )
    return environment
