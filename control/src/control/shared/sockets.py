"""Unix socket addresses and OpenSSH mux options shared by both processes."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

type SSHRole = Literal["mgmt", "fwd"]
TUNNEL_API_SOCKET = "tunnel-api.sock"


def master_socket(directory: Path, host: str, role: SSHRole) -> Path:
    return directory / f"{host}.{role}.sock"


def podman_socket(directory: Path, host: str) -> Path:
    return directory / f"{host}.podman.sock"


class TransportError(RuntimeError):
    """Raised when a configured Host cannot expose Podman or an SSH route."""


@dataclass(frozen=True, slots=True)
class SSHRoute:
    """Connection handle for commands and port forwards through one Host."""

    host: str
    control_path: Path | None = None


def ssh_base_options(control_path: Path | None) -> list[str]:
    options = ["-o", "BatchMode=yes"]
    if control_path is not None:
        options += ["-o", f"ControlPath={control_path}"]
    return options
