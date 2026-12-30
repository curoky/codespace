"""Native Unix socket paths shared by the tunnel process and Web."""

from dataclasses import dataclass
from pathlib import Path

from control.shared.config import RUNTIME_DIR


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
