from pathlib import Path

import pytest

from control.shared import ssh_files
from control.tunnel import ports, routes


class FakeHost:
    name = "cpu1"

    def __init__(self) -> None:
        self.client = object()
        self.connected = False
        self.listeners: dict[int, str] = {}

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False
        self.listeners.clear()

    def forward(self, action: str, binding: str) -> None:
        assert self.connected
        port = int(binding.split(":", 2)[1])
        if action == "forward":
            assert port not in self.listeners
            self.listeners[port] = binding
        else:
            assert action == "cancel"
            assert self.listeners.pop(port) == binding


@pytest.fixture
def fake_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeHost:
    host = FakeHost()
    monkeypatch.setattr(ports, "available", lambda port: port not in host.listeners)
    monkeypatch.setattr(routes, "SSH_ROUTES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path / "known_hosts.d")
    return host
