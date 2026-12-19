"""Tests for Workspace SSH routes and authenticated Host forwarding."""

from __future__ import annotations

import base64
import shlex
import stat
import sys
from pathlib import Path

import pytest

from control.host.ssh import SSHRoute
from control.workspaces import (
    ProviderSource,
    Workspace,
    ssh,
)


def _workspace(name: str = "debug") -> Workspace:
    return Workspace(
        project="codespace",
        workspace=name,
        host="home",
        source=[ProviderSource(type="github", repository="curoky/codespace")],
        image="workspace:latest",
        platform="native",
        open_path="/workspace/codespace",
        encrypted=False,
        container_id=f"container-{name}",
        image_id="sha256:current",
        status="running",
    )


def _public_key(key_byte: bytes) -> bytes:
    blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + key_byte * 32
    return b"ssh-ed25519 " + base64.b64encode(blob)


def test_connection_reads_assembled_ssh_config() -> None:
    route = SSHRoute(host="home", control_path=Path("/tmp/host-ssh"))

    assert ssh.connection_options(_workspace(), route, "10.88.0.12") == [
        "-F",
        str(Path.home() / ".ssh/config"),
        "-o",
        "Port=22",
        "-o",
        "HostKeyAlias=space-codespace-debug-home",
        "-o",
        "ProxyCommand=ssh -o BatchMode=yes -o ControlPath=/tmp/host-ssh -W 10.88.0.12:22 home",
    ]


def test_write_route_persists_workspace_connection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = tmp_path / "workspaces"
    known_hosts = tmp_path / "known_hosts.d"
    monkeypatch.setattr(ssh, "SSH_ROUTES_DIR", routes)
    monkeypatch.setattr(ssh, "SSH_KNOWN_HOSTS_DIR", known_hosts)
    workspace = _workspace()

    ssh.write_route(workspace)
    assert not routes.exists()

    public_key = _public_key(b"1")
    ssh.write_host_key(workspace, public_key + b" root@workspace\n")
    ssh.write_route(workspace)

    route = routes / workspace.ssh_alias
    assert route.read_text() == (
        "Host space-codespace-debug-home\n"
        "  HostKeyAlias space-codespace-debug-home\n"
        "  Port 22\n"
        f"  ProxyCommand {shlex.quote(sys.executable)} "
        "-I -m control.workspaces.ssh home codespace debug\n"
    )
    pin = known_hosts / workspace.ssh_alias
    assert pin.read_bytes() == workspace.ssh_alias.encode() + b" " + public_key + b"\n"
    assert stat.S_IMODE(known_hosts.stat().st_mode) == 0o700
    assert stat.S_IMODE(pin.stat().st_mode) == 0o600
    assert stat.S_IMODE(routes.stat().st_mode) == 0o700
    assert stat.S_IMODE(route.stat().st_mode) == 0o600


def test_write_route_replaces_only_the_target_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = tmp_path / "workspaces"
    routes.mkdir()
    untouched = routes / "space-scratch-shell-home"
    untouched.write_text("other route\n")
    target = routes / _workspace().ssh_alias
    target.write_text("stale route\n")
    monkeypatch.setattr(ssh, "SSH_ROUTES_DIR", routes)
    known_hosts = tmp_path / "known_hosts.d"
    monkeypatch.setattr(ssh, "SSH_KNOWN_HOSTS_DIR", known_hosts)
    workspace = _workspace()
    ssh.write_host_key(workspace, _public_key(b"1"))
    ssh.write_host_key(_workspace("other"), _public_key(b"2"))
    previous_key = (known_hosts / workspace.ssh_alias).read_bytes()
    other_pin = known_hosts / _workspace("other").ssh_alias
    other_key = other_pin.read_bytes()

    ssh.write_route(workspace)

    assert "stale route" not in target.read_text()
    assert untouched.read_text() == "other route\n"
    assert (known_hosts / workspace.ssh_alias).read_bytes() == previous_key

    ssh.remove_route(workspace)
    assert not target.exists()
    assert not (known_hosts / workspace.ssh_alias).exists()
    assert other_pin.read_bytes() == other_key

    with pytest.raises(RuntimeError, match="invalid SSH host public key"):
        ssh.write_host_key(workspace, _public_key(b"3") + b"\nextra entry\n")
    with pytest.raises(RuntimeError, match="invalid SSH host public key"):
        ssh.write_host_key(workspace, b"ssh-ed25519 " + b"A" * 68)
    assert not (known_hosts / workspace.ssh_alias).exists()

    ssh.write_host_key(workspace, _public_key(b"3"))
    assert (known_hosts / workspace.ssh_alias).read_bytes() != previous_key
