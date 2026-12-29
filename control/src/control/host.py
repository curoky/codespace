"""One OpenSSH connection per Host for commands, Podman and TCP forwards."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from threading import Event

from loguru import logger
from podman import PodmanClient

from control.shared.config import RUNTIME_DIR
from control.shared.ports import Endpoint

_KERBEROS_CACHE = Path("/var/lib/codespace/krb5-source/krb5_ccache")


class TransportError(RuntimeError):
    """A Host connection or forwarding operation failed."""


class HostConnection:
    def __init__(
        self, name: str, endpoints: tuple[Endpoint, ...], directory: Path = RUNTIME_DIR
    ) -> None:
        self.name = name
        self.endpoints = endpoints
        self.error: Exception | None = None
        self.control_path = directory / f"{name}.ssh"
        self.podman_socket = directory / f"{name}.podman"
        self._process: subprocess.Popen[bytes] | None = None
        self._client: PodmanClient | None = None

    @property
    def connected(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None and self._client is not None

    @property
    def client(self) -> PodmanClient:
        client = self._client
        if client is not None and self.connected:
            return client
        error = self.error
        if error is None:
            raise TransportError(f"Host {self.name!r} is offline")
        if isinstance(error, TransportError):
            raise TransportError(str(error)) from error
        raise RuntimeError(f"Host {self.name!r} connection worker failed: {error}") from error

    def run(self, stop: Event) -> None:
        try:
            while not stop.is_set():
                try:
                    self.connect(stop)
                    while self.connected and not stop.wait(1):
                        pass
                except TransportError as exc:
                    self.error = exc
                except subprocess.TimeoutExpired:
                    self.error = TransportError(f"SSH forwards to {self.name!r} timed out")
                finally:
                    self.close()
                stop.wait(5)
        except Exception as exc:
            self.error = exc
            logger.error("Host {} connection worker stopped: {}", self.name, exc)
            raise

    def connect(self, stop: Event) -> None:
        if stop.is_set():
            return
        env = os.environ.copy()
        if _KERBEROS_CACHE.is_file():
            working = self.control_path.with_suffix(".ccache")
            shutil.copyfile(_KERBEROS_CACHE, working)
            working.chmod(0o600)
            env["KRB5CCNAME"] = f"FILE:{working}"
        command = [
            "ssh",
            "-MN",
            "-S",
            str(self.control_path),
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oUpdateHostKeys=no",
            "-oControlPersist=no",
            "-oForkAfterAuthentication=no",
            "-oClearAllForwardings=yes",
            "-oConnectTimeout=10",
            "-oServerAliveInterval=5",
            "-oServerAliveCountMax=3",
            "-oExitOnForwardFailure=yes",
            "-oStreamLocalBindUnlink=yes",
            self.name,
        ]
        self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, env=env)  # noqa: S603
        deadline = time.monotonic() + 30
        while not self.control_path.is_socket():
            if stop.is_set():
                return
            if self._process.poll() is not None or time.monotonic() >= deadline:
                raise TransportError(f"SSH connection to {self.name!r} failed; see container logs")
            time.sleep(0.05)
        # Ignore forwards inherited from the Mac SSH config and request our own channels.
        bindings = [
            f"{self.podman_socket}:/run/podman/podman.sock",
            *(entry.ssh_forward for entry in self.endpoints),
        ]
        command = ["ssh", "-F", "/dev/null", "-S", str(self.control_path), "-O", "forward"]
        for binding in bindings:
            command.extend(["-L", binding])
        command.append(self.name)
        result = subprocess.run(  # noqa: S603
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30
        )
        if result.returncode:
            raise TransportError(
                f"Cannot bind the fixed forwards for {self.name}: {result.stderr.strip()}"
            )
        self._client = PodmanClient(base_url=f"unix://{self.podman_socket}", timeout=60)
        self.error = None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()  # type: ignore[no-untyped-call]
            self._client = None
        if self._process is not None:
            self._process.terminate()
            with suppress(subprocess.TimeoutExpired):
                self._process.wait(timeout=2)
            if self._process.poll() is None:
                self._process.kill()
                self._process.wait()
            self._process = None
        self.control_path.unlink(missing_ok=True)
        self.podman_socket.unlink(missing_ok=True)
