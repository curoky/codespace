"""One OpenSSH connection per Host for commands, Podman and TCP forwards."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from contextlib import nullcontext, suppress
from pathlib import Path
from threading import Lock
from typing import Literal

from podman import PodmanClient

from control.shared.config import RUNTIME_DIR

_KERBEROS_CACHE = Path("/var/lib/codespace/krb5-source/krb5_ccache")
_handshake = Lock()


class TransportError(RuntimeError):
    """A Host connection or forwarding operation failed."""


class HostConnection:
    def __init__(self, name: str, directory: Path = RUNTIME_DIR) -> None:
        self.name = name
        self.control_path = directory / f"{name}.ssh"
        self.podman_socket = directory / f"{name}.podman"
        self._process: subprocess.Popen[bytes] | None = None
        self._client: PodmanClient | None = None

    @property
    def connected(self) -> bool:
        return (
            self._process is not None and self._process.poll() is None and self._client is not None
        )

    @property
    def client(self) -> PodmanClient:
        client = self._client
        if client is None or not self.connected:
            raise TransportError(f"Host {self.name!r} is offline")
        return client

    def connect(self) -> None:
        self.close()
        cache = _KERBEROS_CACHE.is_file()
        # GSSAPI jumps can share credentials. Serialize only the new authenticated handshake.
        with _handshake if cache else nullcontext():
            env = os.environ.copy()
            if cache:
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
            try:
                self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, env=env)  # noqa: S603
                deadline = time.monotonic() + 30
                while not self.control_path.is_socket():
                    if self._process.poll() is not None or time.monotonic() >= deadline:
                        raise TransportError(
                            f"SSH connection to {self.name!r} failed; see container logs"
                        )
                    time.sleep(0.05)
                # Ignore forwards inherited from the Mac SSH config and request our own channels.
                self.forward("forward", f"{self.podman_socket}:/run/podman/podman.sock")
                self._client = PodmanClient(base_url=f"unix://{self.podman_socket}", timeout=60)
            except BaseException:
                self.close()
                raise

    def forward(self, action: Literal["forward", "cancel"], binding: str) -> None:
        result = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "ssh",
                "-F",
                "/dev/null",
                "-S",
                str(self.control_path),
                "-O",
                action,
                "-L",
                binding,
                self.name,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        detail = result.stderr.strip()
        if action == "cancel" and "port not forwarded" in detail:
            return
        if result.returncode or "master cancel forward request failed" in detail:
            raise TransportError(f"SSH {action} on {self.name!r} failed: {detail}")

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
