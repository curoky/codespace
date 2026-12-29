"""Select a published local port and bind it on the Host's SSH master."""

from __future__ import annotations

import errno
import socket
from collections.abc import Sequence
from dataclasses import dataclass
from random import SystemRandom

from control.host import HostConnection, TransportError
from control.shared.config import DYNAMIC_PORTS, LISTEN_ADDRESS
from control.shared.inventory import PublishedPort


@dataclass(frozen=True, slots=True)
class Endpoint:
    container_id: str
    target_port: int
    address: str | None
    remote_port: int
    fixed_port: int | None
    publication: PublishedPort | None

    def binding(self, port: int) -> str:
        address = self.address
        if address is None:
            raise TransportError("container has no IP address")
        if ":" in address:
            address = f"[{address}]"
        return f"{LISTEN_ADDRESS}:{port}:{address}:{self.remote_port}"


def available(port: int) -> bool:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((LISTEN_ADDRESS, port))
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                return False
            raise
    return True


def bind(
    connection: HostConnection, endpoint: Endpoint, pool: Sequence[int], previous: int | None
) -> int:
    if endpoint.fixed_port is not None:
        candidates = [endpoint.fixed_port]
    else:
        candidates = SystemRandom().sample(pool, len(pool))
        if previous is not None:
            candidates.remove(previous)
            candidates.insert(0, previous)
    for port in candidates:
        if available(port):
            try:
                connection.forward("forward", endpoint.binding(port))
            except TransportError:
                # Another Host may have won this port between the probe and the SSH bind.
                if available(port):
                    raise
            else:
                return port
    if endpoint.fixed_port is not None:
        raise TransportError(f"Local SSH tunnel port {endpoint.fixed_port} is already in use")
    raise TransportError(
        f"No available local SSH tunnel port in {DYNAMIC_PORTS.start}-{DYNAMIC_PORTS.stop - 1}"
    )
