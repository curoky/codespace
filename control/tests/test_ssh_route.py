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
        "  HostKeyAlias codespace-workspace-demo.cpu1\n  Port 40001\n"
    )
    assert cpu2.read_text() == (
        "Host codespace-workspace-demo.cpu2\n  HostName 127.0.0.1\n"
        "  HostKeyAlias codespace-workspace-demo.cpu2\n  Port 40003\n"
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
