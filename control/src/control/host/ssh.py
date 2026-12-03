"""System OpenSSH process and multiplexing commands."""

import contextlib
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

_START_TIMEOUT = 30.0
_START_INTERVAL = 0.05
# Let SSH drop a silently broken session so the transport can reconnect.
_SERVER_ALIVE_INTERVAL = 15
_SERVER_ALIVE_COUNT_MAX = 3


class TransportError(RuntimeError):
    """Raised when a configured host cannot expose Podman or an SSH route."""


@dataclass(frozen=True, slots=True)
class SSHRoute:
    """Information needed to execute commands and proxy SSH through one host."""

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
        if not self._closed:
            self._closed = True
            try:
                _stop_process(self.process)
            finally:
                self.control_path.unlink(missing_ok=True)
                self.control_path.with_suffix(".stderr").unlink(missing_ok=True)


def ssh_base_options(control_path: Path | None) -> list[str]:
    """Return the shared SSH ``-o`` options for every control-plane SSH call."""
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
    """Run one command over an SSH route and return the completed process."""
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
    options: Sequence[str],
    socket_forward: str | None = None,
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
        "ExitOnForwardFailure=yes",
        "-o",
        f"ServerAliveInterval={_SERVER_ALIVE_INTERVAL}",
        "-o",
        f"ServerAliveCountMax={_SERVER_ALIVE_COUNT_MAX}",
        "-o",
        "GatewayPorts=no",
        *options,
        *(["-L", socket_forward] if socket_forward is not None else []),
        destination,
    ]
    # An unread PIPE can fill and freeze the master, including all its forwards.
    # Keep diagnostics in the private runtime directory without a reader thread.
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
        _await_control_socket(session)
    except BaseException:
        session.close()
        raise
    return session


def _await_control_socket(session: SSHSession) -> None:
    deadline = time.monotonic() + _START_TIMEOUT
    while time.monotonic() < deadline:
        if session.process.poll() is not None:
            message = _tunnel_stderr(session.control_path)
            raise TransportError(
                f"SSH master for {session.destination!r} exited: {message or 'ssh exited'}"
            )
        if session.control_path.exists():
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
    # Mux clients only need the socket path, not additional forwards from ssh_config.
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
        # OpenSSH exits zero even if the master rejects a cancel. A missing
        # record is safe: a previous cancel may have succeeded without a reply.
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
