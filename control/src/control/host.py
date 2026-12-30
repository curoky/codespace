"""Native Host sockets, SSH commands, and the Host operation lock."""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from control.config.schema import RUNTIME_DIR, Target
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
        return self.directory / f"{self.host}.mgmt.sock"

    @property
    def forwarding(self) -> Path:
        return self.directory / f"{self.host}.fwd.sock"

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
    def control_path(self) -> Path:
        return self._sockets.management

    @property
    def client(self) -> PodmanClient:
        if not (self.control_path.is_socket() and self._sockets.podman.is_socket()):
            raise TransportError(f"management connection to {self.name!r} is unavailable")
        return self._client

    @property
    def forwarding(self) -> bool:
        path = self._sockets.forwarding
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


HOST_DATA_DIR_NAME = "codespace"
WORKSPACES_DATA_DIR_NAME = "workspaces"
SERVICES_DATA_DIR_NAME = "services"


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
        str(connection.control_path),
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


def resolve_data_paths(connection: HostConnection) -> HostDataPaths:
    command = f'printf %s "$HOME/{HOST_DATA_DIR_NAME}"'
    result = run_host(connection, command, timeout=15.0, action="resolve codespace data root")
    root = result.stdout.strip()
    if not root.startswith("/"):
        raise RuntimeError(f"host {connection.name!r} returned non-absolute data root: {root!r}")
    return HostDataPaths(root=root)


def prepare_directories(connection: HostConnection, targets: list[str]) -> None:
    if not targets:
        return
    for path in targets:
        if not path.startswith("/"):
            raise RuntimeError(f"refusing to prepare non-absolute path: {path!r}")
    run_host(
        connection,
        "mkdir -p -- " + " ".join(shlex.quote(path) for path in targets),
        timeout=15.0,
        action=f"prepare directories {targets!r}",
    )


def list_data_dirs(connection: HostConnection, root: str) -> list[str]:
    """List direct children of a managed data root, including on a fresh Host."""
    if not root.startswith("/"):
        raise RuntimeError(f"refusing to list non-absolute workspace root: {root!r}")
    quoted = shlex.quote(root)
    result = run_host(
        connection,
        f"if test -e {quoted}; then find {quoted} -mindepth 1 -maxdepth 1 -type d -print0; fi",
        timeout=30.0,
        action=f"list directories below {root!r}",
    )
    prefix = root.rstrip("/") + "/"
    paths = [path for path in result.stdout.split("\0") if path]
    if any(not path.startswith(prefix) for path in paths):
        raise RuntimeError(f"host {connection.name!r} returned a directory outside {root!r}")
    return sorted(paths)


def read_host_environment(connection: HostConnection, names: list[str]) -> dict[str, str]:
    if not names:
        return {}
    result = run_host(connection, "env -0", timeout=15.0, action="read exported environment")
    requested = set(names)
    environment: dict[str, str] = {}
    for entry in result.stdout.split("\0"):
        name, separator, value = entry.partition("=")
        if not separator or name not in requested:
            continue
        if name in environment:
            raise RuntimeError(
                f"host {connection.name!r} exported environment variable {name!r} more than once"
            )
        environment[name] = value
    missing = sorted(requested - environment.keys())
    if missing:
        raise RuntimeError(
            f"host {connection.name!r} does not export configured environment variables: {missing}"
        )
    return {name: environment[name] for name in names}
