"""Run Host commands over the existing management SSH master."""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass

from control.shared.config import Target
from control.shared.sockets import SSHRoute, TransportError, ssh_base_options

HOST_DATA_DIR_NAME = "codespace"
WORKSPACES_DATA_DIR_NAME = "workspaces"
SERVICES_DATA_DIR_NAME = "services"


def run_host(
    route: SSHRoute,
    remote_command: str,
    *,
    timeout: float,
    action: str,
) -> subprocess.CompletedProcess[str]:
    """Execute one non-interactive shell command on a Host over SSH."""
    if route.control_path is None or not route.control_path.is_socket():
        raise TransportError(f"management connection to {route.host!r} is offline")
    # A lost mux socket must never cause ssh to authenticate a new session.
    command = [
        "ssh",
        "-F",
        "/dev/null",
        "-o",
        "ProxyCommand=false",
        *ssh_base_options(route.control_path),
        route.host,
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
            raise TransportError(f"management connection to {route.host!r} is unavailable") from exc
        raise RuntimeError(f"failed to {action} on host {route.host!r}: {stderr or exc}") from exc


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
    command = f'printf %s "$HOME/{HOST_DATA_DIR_NAME}"'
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


def list_data_dirs(route: SSHRoute, root: str) -> list[str]:
    """List direct children of a managed data root, including on a fresh Host."""
    if not root.startswith("/"):
        raise RuntimeError(f"refusing to list non-absolute workspace root: {root!r}")
    quoted = shlex.quote(root)
    result = run_host(
        route,
        f"if test -e {quoted}; then find {quoted} -mindepth 1 -maxdepth 1 -type d -print0; fi",
        timeout=30.0,
        action=f"list directories below {root!r}",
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
