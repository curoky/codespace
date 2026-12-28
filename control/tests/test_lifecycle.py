"""Tests for Workspace and Service lifecycle orchestration via the container CLI."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import pytest

from control import deploy_keys, lifecycle, podman, ssh_route
from control.config import Config, ResourceConflict, Target

_HOST_BLOB = base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + b"\x11" * 32
).decode()
_DEPLOY_BLOB = base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + b"\x22" * 32
).decode()


def _config() -> Config:
    return Config.model_validate(
        {
            "hosts": {"cpu1": {"forward_environment": ["CORP_IP"]}},
            "project_defaults": {
                "tunnel_remote_ports": [8007, 8008],
                "container": {
                    "image": "ghcr.io/curoky/codespace:workspace-debian13",
                    "ports": [{"target": 8040, "host_ip": "0.0.0.0"}],  # noqa: S104
                    "volumes": ["${RESOURCE_DATA}/workspace:/workspace.enc"],
                },
            },
            "projects": {
                "demo": {
                    "hosts": ["cpu1"],
                    "source": [{"type": "github", "repository": "curoky/demo"}],
                    "tunnel_local_ports": {8040: {"cpu1": 50010}},
                }
            },
            "services": {
                "cache": {
                    "hosts": ["cpu1"],
                    "tunnel_remote_ports": [8008],
                    "container": {"image": "ghcr.io/curoky/codespace:service-cache"},
                }
            },
        }
    )


class _FakeTransport:
    def __init__(self) -> None:
        self._lock = Lock()
        self.closed_forwards: list[tuple[str, str]] = []
        self.forwarded: list[tuple[str, str, str, int, int | None]] = []
        self._client = SimpleNamespace(name="fake-client")

    def client(self, _host: str) -> object:
        return self._client

    def route(self, host: str) -> podman.SSHRoute:
        return podman.SSHRoute(host)

    def lock(self, _host: str) -> Lock:
        return self._lock

    def data_paths(self, _host: str) -> podman.HostDataPaths:
        return podman.HostDataPaths("/home/ops/codespace")

    def close_forwards(self, host: str, container_id: str) -> None:
        self.closed_forwards.append((host, container_id))

    def forward(
        self,
        host: str,
        container_id: str,
        remote_ip: str,
        remote_port: int,
        *,
        local_port: int | None = None,
    ) -> int:
        self.forwarded.append((host, container_id, remote_ip, remote_port, local_port))
        return local_port or 40123

    def forward_published(
        self,
        host: str,
        container_id: str,
        publication: podman.PublishedPort,
        *,
        local_port: int | None = None,
    ) -> int:
        return self.forward(
            host, container_id, "127.0.0.1", publication.published, local_port=local_port
        )


@pytest.mark.parametrize("failed_command", [None, "checkout", "prepare"])
def test_deploy_and_remove_workspace_uses_cohesive_container_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_command: str | None
) -> None:
    monkeypatch.setattr(ssh_route, "SSH_ROUTES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(ssh_route, "SSH_KNOWN_HOSTS_DIR", tmp_path / "known_hosts.d")

    config = _config()
    transport = _FakeTransport()
    created_calls: list[tuple[Target, str, dict[str, object], str | None]] = []
    exec_calls: list[list[str]] = []
    registered: list[tuple[str, str, str, str, str]] = []
    revoked: list[tuple[str, str, str, str]] = []
    purged: list[tuple[str, str]] = []
    fake_container = SimpleNamespace(id="cid-1", stop=lambda **_kw: None)

    monkeypatch.setattr(podman, "find_container", lambda _c, _t: None)
    monkeypatch.setattr(podman, "require_container", lambda _c, _t: fake_container)
    monkeypatch.setattr(podman, "read_host_environment", lambda _r, _n: {"CORP_IP": "10.0.0.1"})
    monkeypatch.setattr(podman, "require_dependencies", lambda _c, _s: None)
    monkeypatch.setattr(podman, "pull_image", lambda _c, _i, _pol, **_kw: None)
    monkeypatch.setattr(podman, "prepare_directories", lambda _r, _d: None)
    monkeypatch.setattr(
        podman,
        "create_container",
        lambda _c, target, image, options, *, hostname=None: (
            created_calls.append((target, image, options, hostname)) or fake_container
        ),
    )
    monkeypatch.setattr(podman, "remove_container", lambda _c: None)
    monkeypatch.setattr(
        podman,
        "remove_data_directory",
        lambda _c, _img, root, target_path, **_kw: purged.append((root, target_path)),
    )

    def fake_exec(_c: object, _name: str, cmd: list[str], **_kw: object) -> tuple[int, str, str]:
        exec_calls.append(cmd)
        if cmd[1] == failed_command:
            return (1, "", "command failed")
        if cmd[1] == "ready":
            return (
                0,
                json.dumps(
                    {
                        "ssh_host_key": f"ssh-ed25519 {_HOST_BLOB}",
                        "deploy_key": f"ssh-ed25519 {_DEPLOY_BLOB}",
                    }
                ),
                "",
            )
        return (0, "", "")

    monkeypatch.setattr(podman, "exec_container", fake_exec)
    monkeypatch.setattr(
        deploy_keys,
        "register_key",
        lambda prov, tok, repo, title, key: registered.append((prov, tok, repo, title, key)),
    )
    monkeypatch.setattr(
        deploy_keys,
        "revoke_key",
        lambda prov, tok, repo, title: revoked.append((prov, tok, repo, title)) or 1,
    )

    if failed_command is not None:
        with pytest.raises(RuntimeError, match="command failed"):
            lifecycle.deploy_workspace(
                config,
                transport,  # type: ignore[arg-type]
                {"github": "gh-tok"},
                "demo",
                "cpu1",
                mode="create",
            )
        assert [cmd[1] for cmd in exec_calls] == (
            ["ready", "checkout"]
            if failed_command == "checkout"
            else ["ready", "checkout", "prepare"]
        )
        return

    lifecycle.deploy_workspace(
        config,
        transport,  # type: ignore[arg-type]
        {"github": "gh-tok"},
        "demo",
        "cpu1",
        mode="create",
    )

    assert len(created_calls) == 1
    _target, _image, options, hostname = created_calls[0]
    assert hostname == "space-demo-cpu1"
    assert options["environment"] == {"CORP_IP": "10.0.0.1"}
    assert exec_calls == [
        [
            "/opt/codespace/bin/workspace",
            "ready",
            "--timeout",
            "60",
        ],
        [
            "/opt/codespace/bin/workspace",
            "checkout",
            "git@github.com:curoky/demo.git",
            "/workspace/demo",
        ],
        ["/opt/codespace/bin/workspace", "prepare", "/workspace/demo"],
    ]
    assert registered == [
        ("github", "gh-tok", "curoky/demo", "workspace:demo@cpu1", f"ssh-ed25519 {_DEPLOY_BLOB}")
    ]
    assert (tmp_path / "workspaces/space-demo-cpu1").is_file()

    lifecycle.remove_workspace(
        config,
        transport,  # type: ignore[arg-type]
        {"github": "gh-tok"},
        "demo",
        "cpu1",
        purge=True,
    )
    assert revoked == [("github", "gh-tok", "curoky/demo", "workspace:demo@cpu1")]
    assert purged == [("/home/ops/codespace/workspaces", "/home/ops/codespace/workspaces/demo")]
    assert transport.closed_forwards == [("cpu1", "cid-1")]
    assert not (tmp_path / "workspaces/space-demo-cpu1").exists()


def test_pair_t3_forwards_published_port_and_supports_cli_no_forward(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    transport = _FakeTransport()
    running = SimpleNamespace(
        id="cid-1",
        attrs={
            "State": {"Status": "running"},
            "NetworkSettings": {
                "Networks": {"podman": {"IPAddress": "10.88.0.9"}},
                "Ports": {"8040/tcp": [{"HostIp": "0.0.0.0", "HostPort": "38040"}]},  # noqa: S104
            },
        },
    )
    monkeypatch.setattr(podman, "require_container", lambda _c, _t: running)
    monkeypatch.setattr(
        podman,
        "exec_container",
        lambda _c, _name, cmd, **_kw: (0, json.dumps({"credential": "pair-xyz"}), ""),
    )

    pairing = lifecycle.pair_t3(config, transport, "demo", "cpu1")  # type: ignore[arg-type]
    assert pairing.port == 50010
    assert pairing.credential.get_secret_value() == "pair-xyz"
    assert transport.forwarded == [("cpu1", "cid-1", "127.0.0.1", 38040, 50010)]

    cli_pairing = lifecycle.pair_t3(
        config,
        transport,  # type: ignore[arg-type]
        "demo",
        "cpu1",
        ensure_forward=False,
    )
    assert cli_pairing.port is None
    assert len(transport.forwarded) == 1

    stopped = SimpleNamespace(id="cid-1", attrs={"State": {"Status": "exited"}})
    monkeypatch.setattr(podman, "require_container", lambda _c, _t: stopped)
    with pytest.raises(ResourceConflict, match="not running"):
        lifecycle.pair_t3(config, transport, "demo", "cpu1")  # type: ignore[arg-type]
