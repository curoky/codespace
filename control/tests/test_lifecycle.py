"""Tests for Workspace and Service lifecycle orchestration via the container CLI."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from control.shared import inventory, ssh_files
from control.shared.config import Config, ResourceConflict, Target
from control.shared.sockets import SSHRoute
from control.web import containers, deploy_keys, host_commands, lifecycle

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
        self.closed_forwards: list[tuple[str, str]] = []
        self.forwarded: list[tuple[str, str, int, bool, int]] = []
        self._client = SimpleNamespace(name="fake-client")

    def client(self, _host: str) -> object:
        return self._client

    def route(self, host: str) -> SSHRoute:
        return SSHRoute(host)

    def data_paths(self, _host: str) -> host_commands.HostDataPaths:
        return host_commands.HostDataPaths("/home/ops/codespace")

    def wait_released(self, host: str, container_id: str) -> None:
        self.closed_forwards.append((host, container_id))

    def port(self, host: str, cid: str, port: int, *, demand: bool, wait: int = 20) -> int:
        self.forwarded.append((host, cid, port, demand, wait))
        return 50010


@pytest.mark.parametrize("failed_command", [None, "checkout", "prepare"])
def test_deploy_and_remove_workspace_uses_cohesive_container_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_command: str | None
) -> None:
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path / "known_hosts.d")

    config = _config()
    transport = _FakeTransport()
    created_calls: list[tuple[Target, str, dict[str, object], str | None]] = []
    exec_calls: list[list[str]] = []
    registered: list[tuple[str, str, str, str, str]] = []
    revoked: list[tuple[str, str, str, str]] = []
    purged: list[tuple[str, str]] = []
    fake_container = SimpleNamespace(id="1" * 64, stop=lambda **_kw: None, remove=lambda: None)

    monkeypatch.setattr(containers, "find_container", lambda _c, _t: None)
    monkeypatch.setattr(containers, "require_container", lambda _c, _t: fake_container)
    monkeypatch.setattr(
        host_commands, "read_host_environment", lambda _r, _n: {"CORP_IP": "10.0.0.1"}
    )
    monkeypatch.setattr(containers, "require_dependencies", lambda _c, _s: None)
    monkeypatch.setattr(containers, "pull_image", lambda _c, _i, _pol, **_kw: None)
    monkeypatch.setattr(host_commands, "prepare_directories", lambda _r, _d: None)
    monkeypatch.setattr(
        containers,
        "create_container",
        lambda _c, target, image, options, *, hostname=None: (
            created_calls.append((target, image, options, hostname)) or fake_container
        ),
    )
    monkeypatch.setattr(
        containers,
        "remove_data_directory",
        lambda _c, _img, root, target_path, **_kw: purged.append((root, target_path)),
    )

    def fake_exec(_c: object, _name: str, cmd: list[str], **_kw: object) -> tuple[int, str, str]:
        assert _name == "1" * 64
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

    monkeypatch.setattr(containers, "exec_container", fake_exec)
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
    assert (tmp_path / "known_hosts.d/space-demo-cpu1").is_file()

    monkeypatch.setattr(containers, "find_container", lambda _c, _t: fake_container)
    monkeypatch.setattr(host_commands, "list_data_dirs", lambda _r, root: [f"{root}/demo"])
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
    assert transport.closed_forwards == [("cpu1", "1" * 64)]
    assert not (tmp_path / "known_hosts.d/space-demo-cpu1").exists()


def test_retry_delete_after_provider_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    config, transport = _config(), _FakeTransport()
    remaining = [
        SimpleNamespace(id="a" * 64, stop=lambda **kw: None, remove=lambda: remaining.clear())
    ]
    revoked: list[str] = []

    def revoke(provider: str, token: str, repo: str, title: str) -> int:
        revoked.append(title)
        if len(revoked) == 1:
            raise RuntimeError("provider unavailable")
        return 1

    monkeypatch.setattr(
        containers, "find_container", lambda *_: remaining[0] if remaining else None
    )
    monkeypatch.setattr(lifecycle.enrollment, "forget_host_key", lambda *_: None)
    monkeypatch.setattr(deploy_keys, "revoke_key", revoke)
    monkeypatch.setattr(host_commands, "list_data_dirs", lambda *_: [])
    with pytest.raises(RuntimeError, match="failed to revoke"):
        lifecycle.remove_workspace(
            config, transport, {"github": "fixture"}, "demo", "cpu1", purge=True
        )
    assert not remaining
    assert lifecycle.remove_workspace(
        config, transport, {"github": "fixture"}, "demo", "cpu1", purge=True
    ) == (False, False)
    assert revoked == ["workspace:demo@cpu1", "workspace:demo@cpu1"]


def test_pair_t3_requires_same_ready_instance_and_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    transport = _FakeTransport()
    running = SimpleNamespace(
        id="1" * 64,
        attrs={
            "State": {"Status": "running"},
            "NetworkSettings": {
                "Networks": {"podman": {"IPAddress": "10.88.0.9"}},
                "Ports": {"8040/tcp": [{"HostIp": "0.0.0.0", "HostPort": "38040"}]},  # noqa: S104
            },
        },
    )
    monkeypatch.setattr(containers, "require_container", lambda _c, _t: running)
    monkeypatch.setattr(
        containers,
        "exec_container",
        lambda _c, _name, cmd, **_kw: (0, json.dumps({"credential": "pair-xyz"}), ""),
    )

    pairing = lifecycle.pair_t3(config, transport, "demo", "cpu1")  # type: ignore[arg-type]
    assert pairing.port == 50010
    assert pairing.credential.get_secret_value() == "pair-xyz"
    assert transport.forwarded == [
        ("cpu1", "1" * 64, 8040, False, 20),
        ("cpu1", "1" * 64, 8040, False, 0),
    ]

    stopped = SimpleNamespace(id="1" * 64, attrs={"State": {"Status": "exited"}})
    monkeypatch.setattr(containers, "require_container", lambda _c, _t: stopped)
    with pytest.raises(ResourceConflict, match="not running"):
        lifecycle.pair_t3(config, transport, "demo", "cpu1")  # type: ignore[arg-type]


def test_pairing_discards_credential_when_alias_moves(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    transport = _FakeTransport()
    old, new = (
        SimpleNamespace(id=char * 64, attrs={"State": {"Status": "running"}}) for char in ("a", "b")
    )
    instances = iter((old, new))
    monkeypatch.setattr(containers, "require_container", lambda client, target: next(instances))
    monkeypatch.setattr(inventory, "published_ports", lambda container: [])

    def issue(
        client: object, cid: str, command: list[str], *, timeout: float
    ) -> tuple[int, str, str]:
        assert cid == old.id
        return 0, '{"credential":"temporary"}', ""

    monkeypatch.setattr(containers, "exec_container", issue)
    with pytest.raises(ResourceConflict, match="changed during pairing"):
        lifecycle.pair_t3(config, transport, "demo", "cpu1")  # type: ignore[arg-type]


def test_enroll_matches_preexisting_pinned_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path)
    cfg = _config()
    target = cfg.require_target("workspace", "demo", "cpu1")
    path = tmp_path / target.ssh_alias
    previous = f"{target.ssh_alias} ssh-ed25519 {_HOST_BLOB}\n"
    path.write_text(previous)
    cid = "c" * 64
    instance = SimpleNamespace(id=cid, attrs={"State": {"Status": "running"}})
    monkeypatch.setattr(containers, "require_container", lambda c, t: instance)

    public_key = _DEPLOY_BLOB

    def execute(
        client: object, container_id: str, command: list[str], **kwargs: object
    ) -> tuple[int, str, str]:
        assert cid == container_id and command[1] == "ready"
        return (
            0,
            json.dumps(
                {
                    "ssh_host_key": f"ssh-ed25519 {public_key}",
                    "deploy_key": f"ssh-ed25519 {_DEPLOY_BLOB}",
                }
            ),
            "",
        )

    monkeypatch.setattr(containers, "exec_container", execute)
    with pytest.raises(ResourceConflict, match="differs"):
        lifecycle.enroll_workspace(cfg, _FakeTransport(), "demo", "cpu1")  # type: ignore[arg-type]
    assert path.read_text() == previous
    public_key = _HOST_BLOB
    assert lifecycle.enroll_workspace(cfg, _FakeTransport(), "demo", "cpu1") == cid  # type: ignore[arg-type]
    assert ssh_files.enrolled(target, cid)
