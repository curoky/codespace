"""Tests for Workspace SSH routes and authenticated Host forwarding."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from control.host.transport import SSHRoute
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


def test_connection_reads_assembled_ssh_config() -> None:
    route = SSHRoute(host="home", control_path=Path("/tmp/host-ssh"))

    assert ssh.connection_options(_workspace(), route)[:2] == [
        "-F",
        str(Path.home() / ".ssh/config"),
    ]


def test_write_route_persists_workspace_connection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = tmp_path / "workspaces"
    monkeypatch.setattr(ssh, "SSH_ROUTES_DIR", routes)
    workspace = _workspace()

    ssh.write_route(workspace)

    route = routes / workspace.ssh_alias
    assert route.read_text() == (
        "Host space-codespace-debug-home\n"
        f"  Port {workspace.ssh_host_port}\n"
        "  ProxyCommand ssh -o BatchMode=yes -W %h:%p home\n"
    )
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

    ssh.write_route(_workspace())

    assert "stale route" not in target.read_text()
    assert untouched.read_text() == "other route\n"
