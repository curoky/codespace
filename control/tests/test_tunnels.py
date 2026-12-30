"""Tests for SSH socket ownership and publication during tunnel startup."""

import asyncio
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from control import tunnel
from control.config.ports import DataTunnel
from control.errors import TransportError
from control.host import HostConnection, HostSockets, proxy_jump


@pytest.mark.parametrize("status", [0, 255])
def test_master_starts_with_all_fixed_forwards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    control = HostSockets("fixture", tmp_path).data_tunnel(DataTunnel.HOST)
    bindings = ("0.0.0.0:41000:127.0.0.1:41000", "0.0.0.0:41001:127.0.0.1:41001")

    class Master:
        returncode = None if status == 0 else status

        async def wait(self) -> int:
            assert control.is_socket() == (status == 0)
            self.returncode = status
            return self.returncode

    async def launch(*command: str, **_kwargs: object) -> Master:
        assert "-F" not in command
        assert command[command.index("-S") + 1] == str(control)
        assert "-oExitOnForwardFailure=yes" in command
        assert "-oClearAllForwardings=no" in command
        assert command[-5:] == ("-L", bindings[0], "-L", bindings[1], "fixture")
        if status == 0:
            with socket.socket(socket.AF_UNIX) as master_socket:
                master_socket.bind(str(control))
        return Master()

    monkeypatch.setattr(tunnel.asyncio, "create_subprocess_exec", launch)
    command = tunnel._ssh_command("fixture", control, bindings)
    assert asyncio.run(tunnel._connect(command, control, asyncio.Lock())) == status
    assert list(tmp_path.iterdir()) == []


def test_web_consumes_and_leaves_native_sockets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sockets = HostSockets("fixture", tmp_path)
    data_socket = sockets.data_tunnel(DataTunnel.HOST)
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
            assert command[-5:] == ["-S", str(data_socket), "-O", "check", "fixture"]
            return SimpleNamespace(returncode=0 if data_socket.is_socket() else 255)

        monkeypatch.setattr("control.host.subprocess.run", check)
        assert not host.data_tunnel_online(DataTunnel.HOST)
        forwarding.bind(str(data_socket))
        assert host.data_tunnel_online(DataTunnel.HOST)
        host.close()
        assert all(path.is_socket() for path in (sockets.management, sockets.podman, data_socket))


@pytest.mark.parametrize(
    "jump_options", ["", "proxyjump other.example", "proxycommand ssh -W %h:%p other"]
)
def test_jump_route_requires_a_direct_jump(
    monkeypatch: pytest.MonkeyPatch, jump_options: str
) -> None:
    def configuration(command: list[str], **_kwargs: object) -> SimpleNamespace:
        output = "proxyjump jump.example" if command[-1] == "fixture" else jump_options
        return SimpleNamespace(stdout=output)

    monkeypatch.setattr("control.host.subprocess.run", configuration)
    if jump_options:
        with pytest.raises(ValueError, match="must be directly reachable"):
            proxy_jump("fixture")
    else:
        assert proxy_jump("fixture") == "jump.example"
