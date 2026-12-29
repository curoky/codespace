"""Start, supervise and control individual OpenSSH master subprocesses."""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from control.shared.sockets import SSHRoute, TransportError, ssh_base_options

_START_TIMEOUT = 30.0
_CONNECT_TIMEOUT = 10
_START_INTERVAL = 0.05
_SERVER_ALIVE_INTERVAL = 5
_SERVER_ALIVE_COUNT_MAX = 3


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


def start_session(
    control_path: Path,
    destination: str,
    *,
    socket_forward: str | None = None,
    wait_path: Path | None = None,
) -> SSHSession:
    if control_path.exists():
        # Reap a master surviving a supervisor restart before reusing its path.
        subprocess.run(  # noqa: S603
            ["ssh", "-F", "/dev/null", "-S", str(control_path), "-O", "exit", destination],  # noqa: S607
            capture_output=True,
            timeout=5,
            check=False,
        )
        if control_path.exists():
            with socket.socket(socket.AF_UNIX) as probe:
                if probe.connect_ex(str(control_path)) == 0:
                    raise TransportError(f"previous SSH master is still active for {destination!r}")
            control_path.unlink(missing_ok=True)
    command = [
        "setpriv",
        "--pdeathsig",
        "TERM",
        "ssh",
        "-N",
        *ssh_base_options(control_path),
        "-o",
        "ControlMaster=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "ControlPersist=no",
        "-o",
        "ClearAllForwardings=yes",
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
        destination,
    ]
    stderr_path = control_path.with_suffix(".stderr")
    env = os.environ.copy()
    cache = Path("/var/lib/codespace/krb5-source/krb5_ccache")
    if cache.is_file():
        working = control_path.parent / "krb5_ccache"
        tmp = working.with_suffix(".tmp")
        shutil.copyfile(cache, tmp)
        tmp.chmod(0o600)
        tmp.replace(working)
        env["KRB5CCNAME"] = f"FILE:{working}"
    try:
        with stderr_path.open("wb") as stderr:
            stderr_path.chmod(0o600)
            process = subprocess.Popen(  # noqa: S603
                command,
                env=env,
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
        if socket_forward is not None:
            # The master ignores forwards from user SSH config. Add only the owned API channel.
            control_forward(session.route, "forward", socket_forward)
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
