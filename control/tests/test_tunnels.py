"""Tests for SSH socket ownership and publication during tunnel startup."""

import asyncio
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from control import tunnels
from control.host import HostConnection, TransportError
from control.shared.ssh_sockets import HostSockets


@pytest.mark.parametrize("bind_fails", [False, True])
def test_master_publishes_control_socket_after_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bind_fails: bool
) -> None:
    control = HostSockets("fixture", tmp_path).forwarding
    bindings = ("0.0.0.0:41000:127.0.0.1:41000",)
    master_socket = socket.socket(socket.AF_UNIX)
    registered = False

    class Master:
        returncode = None

        async def wait(self) -> int:
            if self.returncode is None:
                assert registered and control.is_socket()
                self.returncode = 1
            return self.returncode

        def terminate(self) -> None:
            self.returncode = -15
            master_socket.close()

    async def launch(*command: str, **_kwargs: object) -> Master:
        master_socket.bind(command[command.index("-S") + 1])
        return Master()

    async def register(host: str, staging: Path, forwards: tuple[str, ...]) -> None:
        nonlocal registered
        assert host == "fixture" and staging.is_socket() and forwards == bindings
        assert not control.exists()
        registered = True
        if bind_fails:
            raise tunnels.TunnelError("local address is in use")

    monkeypatch.setattr(tunnels.asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(tunnels, "_register", register)
    message = "local address is in use" if bind_fails else "SSH exited"
    try:
        with pytest.raises(tunnels.TunnelError, match=message):
            asyncio.run(tunnels._connect("fixture", control, bindings))
    finally:
        master_socket.close()
    assert not control.exists()


def test_web_consumes_and_leaves_native_sockets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sockets = HostSockets("fixture", tmp_path)
    host = HostConnection("fixture", tmp_path)
    with pytest.raises(TransportError, match="management connection"):
        _ = host.client
    with (
        socket.socket(socket.AF_UNIX) as management,
        socket.socket(socket.AF_UNIX) as podman,
        socket.socket(socket.AF_UNIX) as forwarding,
    ):
        management.bind(str(sockets.management))
        podman.bind(str(sockets.podman))
        assert host.client

        def check(command: list[str], **_kwargs: object) -> SimpleNamespace:
            assert command[-5:] == ["-S", str(sockets.forwarding), "-O", "check", "fixture"]
            return SimpleNamespace(returncode=0 if sockets.forwarding.is_socket() else 255)

        monkeypatch.setattr("control.host.subprocess.run", check)
        assert not host.forwarding
        forwarding.bind(str(sockets.forwarding))
        assert host.forwarding
        host.close()
        assert all(
            path.is_socket() for path in (sockets.management, sockets.podman, sockets.forwarding)
        )
