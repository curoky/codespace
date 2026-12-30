"""Tests for Ed25519 key validation and local SSH route persistence."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from control import ssh_files
from control.config.schema import Config, Target

_VALID_BLOB = base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + b"\x42" * 32
).decode()
_VALID_KEY = f"ssh-ed25519 {_VALID_BLOB} root@workspace\n"


def test_ed25519_validation() -> None:
    assert ssh_files.ed25519_public_key(_VALID_KEY) == f"ssh-ed25519 {_VALID_BLOB}"
    assert ssh_files.ed25519_public_key("ssh-rsa AAAA") is None
    assert ssh_files.ed25519_public_key(f"ssh-ed25519 {_VALID_BLOB}\nextra") is None
    wrong_prefix = base64.b64encode(b"\x00" * 51).decode()
    assert ssh_files.ed25519_public_key(f"ssh-ed25519 {wrong_prefix}") is None


@pytest.mark.parametrize(
    ("access", "address", "t3_local", "jump_line"),
    [
        ("direct", "192.0.2.10", {}, "  ProxyJump none\n"),
        ("jump", "2001:db8::10", {"local": 50011}, "  ProxyJump jump.example.test\n"),
    ],
)
def test_ssh_routes_use_published_port_and_enrolled_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    access: str,
    address: str,
    t3_local: dict[str, int],
    jump_line: str,
) -> None:
    monkeypatch.setattr(ssh_files, "proxy_jump", lambda _host: "jump.example.test")
    config = Config.model_validate(
        {
            "hosts": {"server": {}},
            "project_defaults": {"container": {"image": "test"}},
            "projects": {
                "demo": {
                    "hosts": {
                        "server": {
                            "ports": [
                                {
                                    "target": 22,
                                    "published": 41010,
                                    "host_ip": address,
                                    "access": access,
                                },
                                {
                                    "target": 8040,
                                    "published": 50010,
                                    "host_ip": address,
                                    "access": access,
                                    **t3_local,
                                },
                            ]
                        }
                    }
                }
            },
        }
    )
    ssh_files.publish_routes(config, tmp_path)
    assert (tmp_path / "workspace-demo.server.conf").read_text() == (
        f"Host codespace-workspace-demo.server\n  HostName {address}\n"
        "  HostKeyAlias codespace-workspace-demo.server\n  Port 41010\n"
        "  StrictHostKeyChecking yes\n"
        "  UserKnownHostsFile ~/.ssh/codespace/known_hosts.d/%k\n"
        f"{jump_line}"
    )
    t3 = config.placements[Target("workspace", "demo", "server")].endpoints[8040]
    if access == "jump":
        assert (t3.address, t3.port) == ("127.0.0.1", 50011)
        assert t3.ssh_forward == "0.0.0.0:50011:[2001:db8::10]:50010"

        def invalid_jump(_host: str) -> str:
            raise ValueError("jump itself has a proxy")

        monkeypatch.setattr(ssh_files, "proxy_jump", invalid_jump)
        assert ssh_files.publish_routes(config, tmp_path) == {"server"}
        assert not (tmp_path / "workspace-demo.server.conf").exists()
    else:
        assert (t3.address, t3.port) == (address, 50010)


def test_configured_alias_and_instance_pin_have_independent_lifetimes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = tmp_path / "routes"
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", routes / "known_hosts.d")
    target = Target("workspace", "demo", "cpu1")
    cid = "a" * 64
    assert not ssh_files.enrolled(target, cid)
    cfg = Config.model_validate(
        {
            "hosts": {"cpu1": {}, "cpu2": {}},
            "project_defaults": {"container": {"image": "test"}},
            "projects": {
                "demo": {
                    "hosts": {
                        "cpu1": {
                            "ports": [
                                {"target": 22, "published": 40001, "local": 40001},
                                {"target": 8040, "published": 40002, "local": 40002},
                            ]
                        },
                        "cpu2": {
                            "ports": [
                                {"target": 22, "published": 40003, "local": 40003},
                                {"target": 8040, "published": 40004, "local": 40004},
                            ]
                        },
                    }
                }
            },
        }
    )
    ssh_files.publish_routes(cfg, routes)
    cpu1 = routes / "workspace-demo.cpu1.conf"
    cpu2 = routes / "workspace-demo.cpu2.conf"
    assert set(routes.iterdir()) == {cpu1, cpu2}
    assert cpu1.read_text() == (
        "Host codespace-workspace-demo.cpu1\n  HostName 127.0.0.1\n"
        "  HostKeyAlias codespace-workspace-demo.cpu1\n  Port 40001\n  ProxyJump none\n"
    )
    assert cpu2.read_text() == (
        "Host codespace-workspace-demo.cpu2\n  HostName 127.0.0.1\n"
        "  HostKeyAlias codespace-workspace-demo.cpu2\n  Port 40003\n  ProxyJump none\n"
    )
    assert cpu1.stat().st_mode & 0o777 == 0o600
    assert not ssh_files.enrolled(target, cid)
    pin = ssh_files.host_key_path(target)
    pin.parent.mkdir()
    pin.write_text(f"{target.ssh_alias} ssh-ed25519 {_VALID_BLOB}\n")
    assert not ssh_files.enrolled(target, cid)
    ssh_files.write_host_key(target, cid, _VALID_KEY)
    assert ssh_files.enrolled(target, cid)
    assert not ssh_files.enrolled(target, "b" * 64)
    custom = routes / "local.conf"
    custom.write_text("Host unrelated\n")
    directory = routes / "workspace-directory.cpu1.conf"
    directory.mkdir()
    symlink = routes / "workspace-link.cpu1.conf"
    symlink.symlink_to(custom)
    ssh_files.publish_routes(
        Config.model_validate({"hosts": {}, "project_defaults": {"container": {"image": "test"}}}),
        routes,
    )
    assert set(routes.glob("*.conf")) == {custom, directory, symlink}
    assert directory.is_dir()
    assert symlink.is_symlink()
    assert ssh_files.enrolled(target, cid)
