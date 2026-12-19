"""Tests for Ed25519 key validation and local SSH route persistence."""

from __future__ import annotations

import base64
import http.server
import json
import os
import socketserver
import threading
from pathlib import Path

import pytest

from control import ssh_proxy, ssh_route
from control.config import Target

_VALID_BLOB = base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + b"\x42" * 32
).decode()
_VALID_KEY = f"ssh-ed25519 {_VALID_BLOB} root@workspace\n"


def test_ed25519_validation() -> None:
    assert ssh_route.ed25519_public_key(_VALID_KEY) == f"ssh-ed25519 {_VALID_BLOB}"
    assert ssh_route.ed25519_public_key("ssh-rsa AAAA") is None
    assert ssh_route.ed25519_public_key(f"ssh-ed25519 {_VALID_BLOB}\nextra") is None
    wrong_prefix = base64.b64encode(b"\x00" * 51).decode()
    assert ssh_route.ed25519_public_key(f"ssh-ed25519 {wrong_prefix}") is None


def test_write_and_remove_route_requires_enrolled_host_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes_dir = tmp_path / "workspaces"
    known_dir = tmp_path / "known_hosts.d"
    monkeypatch.setattr(ssh_route, "SSH_ROUTES_DIR", routes_dir)
    monkeypatch.setattr(ssh_route, "SSH_KNOWN_HOSTS_DIR", known_dir)
    target = Target("workspace", "demo", "cpu1")

    # Without an enrolled host key, write_route is a no-op.
    ssh_route.write_route(target)
    assert not (routes_dir / target.ssh_alias).exists()

    ssh_route.write_host_key(target, _VALID_KEY)
    ssh_route.write_route(target)

    known_file = known_dir / target.ssh_alias
    route_file = routes_dir / target.ssh_alias
    assert known_file.read_text(encoding="utf-8") == f"space-demo-cpu1 ssh-ed25519 {_VALID_BLOB}\n"
    assert (known_file.stat().st_mode & 0o777) == 0o600
    route_text = route_file.read_text(encoding="utf-8")
    assert "Host space-demo-cpu1" in route_text
    assert "HostKeyAlias space-demo-cpu1" in route_text
    assert "ssh_proxy.py cpu1 demo" in route_text

    # Unchanged rewrites skip touching the file on disk.
    os.utime(route_file, (1_000_000, 1_000_000))
    ssh_route.write_route(target)
    assert route_file.stat().st_mtime == 1_000_000

    ssh_route.remove_route(target)
    assert not known_file.exists()
    assert not route_file.exists()


def test_ssh_proxy_resolves_ipv4_over_reused_unix_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_proxy, "SSH_MUX_DIR", tmp_path)
    control_path, podman_path = ssh_proxy._mux_paths("cpu1")
    control_path.write_text("", encoding="utf-8")

    payload = {
        "Config": {"Labels": {"codespace.kind": "workspace", "codespace.name": "demo"}},
        "State": {"Status": "running"},
        "NetworkSettings": {
            "Networks": {
                "extra": {"IPAddress": "10.99.0.5"},
                "podman": {"IPAddress": "10.88.0.7"},
            }
        },
    }

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            assert self.path == "/v4.0.0/libpod/containers/space-demo/json"
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    class _UnixServer(socketserver.UnixStreamServer):
        allow_reuse_address = True

    server = _UnixServer(str(podman_path), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        resolved_cm, ip = ssh_proxy.resolve_workspace_ipv4("cpu1", "demo")
        assert resolved_cm == control_path
        assert ip == "10.88.0.7"
    finally:
        server.shutdown()
        server.server_close()
