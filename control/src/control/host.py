"""Web access to a Host through the tunnel process's native sockets."""

import subprocess
from pathlib import Path

from podman import PodmanClient

from control.shared.config import RUNTIME_DIR
from control.shared.ssh_sockets import HostSockets


class TransportError(RuntimeError):
    """A Host connection or forwarding operation failed."""


class HostConnection:
    def __init__(self, name: str, directory: Path = RUNTIME_DIR) -> None:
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
        if not path.is_socket():
            return False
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
