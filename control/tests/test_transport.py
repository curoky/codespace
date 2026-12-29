"""Tests for single-layer Host SSH transport and container-owned TCP port forwarding."""

from __future__ import annotations

from pathlib import Path

import pytest

from control.shared.sockets import SSHRoute, TransportError
from control.tunnel import transport as tunnel_transport
from control.tunnel.transport import TunnelTransport


class _FakeSession:
    def __init__(self, host: str, control_path: Path) -> None:
        self.destination = host
        self.control_path = control_path
        self.running = True
        self.closed = False

    @property
    def route(self) -> SSHRoute:
        return SSHRoute(self.destination, self.control_path)

    def is_running(self) -> bool:
        return self.running and not self.closed

    def close(self) -> None:
        self.closed = True
        self.running = False


class _FakeClient:
    def __init__(self, **_kwargs: object) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_transport_preserves_ports_across_reconnect_and_prunes_stale_containers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions: list[_FakeSession] = []
    mux_calls: list[tuple[str, str]] = []

    def fake_start(
        control_path: Path,
        host: str,
        *,
        socket_forward: str | None = None,
        wait_path: Path | None = None,
    ) -> _FakeSession:
        assert (socket_forward is None) == (".fwd." in control_path.name)
        assert (wait_path is None) == (socket_forward is None)
        session = _FakeSession(host, control_path)
        sessions.append(session)
        return session

    def fake_control_forward(_route: SSHRoute, action: str, binding: str) -> None:
        mux_calls.append((action, binding))

    monkeypatch.setattr(tunnel_transport, "start_session", fake_start)
    monkeypatch.setattr(tunnel_transport, "control_forward", fake_control_forward)
    monkeypatch.setattr(tunnel_transport, "PodmanClient", _FakeClient)
    monkeypatch.setattr(TunnelTransport, "_port_available", staticmethod(lambda _port: True))

    transport = TunnelTransport(["cpu1"], runtime_dir=tmp_path, fixed_ports={50010})
    try:
        transport.connect("cpu1", "mgmt")
        transport.connect("cpu1", "fwd")
        p1 = transport.forward("cpu1", "cid-1", "10.88.0.5", 8040, local_port=50010)
        p2 = transport.forward("cpu1", "cid-1", "10.88.0.5", 8007)
        assert p1 == 50010
        assert p2 != 50010
        assert 40000 <= p2 < 41000
        assert transport.connected("cpu1", "mgmt")

        # Simulate Host SSH master disconnect and reconnect.
        sessions[0].running = False
        assert transport.connected("cpu1", "fwd")
        assert transport.forward("cpu1", "cid-1", "10.88.0.5", 8040, local_port=50010) == p1
        transport.connect("cpu1", "mgmt")
        sessions[1].running = False
        assert transport.connected("cpu1", "mgmt")
        transport.connect("cpu1", "fwd")

        # Re-forwarding same container preserves the exact local ports on the new master.
        assert transport.forward("cpu1", "cid-1", "10.88.0.5", 8040, local_port=50010) == 50010
        assert transport.forward("cpu1", "cid-1", "10.88.0.5", 8007) == p2
        assert len(sessions) == 4

        # Retaining different endpoints cancels stale forwards (including restarts).
        transport.retain_endpoints("cpu1", {("cid-1", "10.88.0.99", 8040)})
        cancels = [binding for action, binding in mux_calls if action == "cancel"]
        assert "0.0.0.0:50010:10.88.0.5:8040" in cancels
        assert f"0.0.0.0:{p2}:10.88.0.5:8007" in cancels

        # Fixed local port 50010 is now free to bind to the restarted container's new endpoint.
        assert transport.forward("cpu1", "cid-1", "10.88.0.99", 8040, local_port=50010) == 50010
    finally:
        transport.close()


def test_dynamic_port_falls_back_if_previous_port_taken_after_reconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions: list[_FakeSession] = []
    blocked_ports: set[int] = set()

    def fake_start(
        control_path: Path,
        host: str,
        *,
        socket_forward: str | None = None,
        wait_path: Path | None = None,
    ) -> _FakeSession:
        assert (socket_forward is None) == (".fwd." in control_path.name)
        assert (wait_path is None) == (socket_forward is None)
        session = _FakeSession(host, control_path)
        sessions.append(session)
        return session

    def fake_control_forward(_route: SSHRoute, action: str, binding: str) -> None:
        if action == "forward":
            port = int(binding.split(":")[1])
            if port in blocked_ports:
                raise TransportError("port busy")

    monkeypatch.setattr(tunnel_transport, "start_session", fake_start)
    monkeypatch.setattr(tunnel_transport, "control_forward", fake_control_forward)
    monkeypatch.setattr(tunnel_transport, "PodmanClient", _FakeClient)
    monkeypatch.setattr(
        TunnelTransport,
        "_port_available",
        staticmethod(lambda port: port not in blocked_ports),
    )

    transport = TunnelTransport(["cpu1", "cpu2"], runtime_dir=tmp_path)
    try:
        transport.connect("cpu1", "fwd")
        original = transport.forward("cpu1", "cid-1", "10.88.0.5", 8007)
        sessions[0].running = False
        transport.connect("cpu1", "fwd")
        blocked_ports.update(range(40000, 41000))
        with pytest.raises(TransportError, match="No available"):
            transport.forward("cpu1", "cid-1", "10.88.0.5", 8007)
        blocked_ports.remove(original)
        transport.connect("cpu2", "fwd")
        with pytest.raises(TransportError, match="already in use"):
            transport.forward("cpu2", "cid-2", "10.88.0.6", 8007, local_port=original)
        blocked_ports.clear()
        blocked_ports.add(original)
        rebound = transport.forward("cpu1", "cid-1", "10.88.0.5", 8007)
        assert rebound != original
        assert 40000 <= rebound < 41000
        blocked_ports.clear()
        assert (
            transport.forward("cpu2", "cid-2", "10.88.0.6", 8007, local_port=original) == original
        )
    finally:
        transport.close()
