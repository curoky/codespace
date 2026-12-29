"""Observable forward and SSH alias ownership across scans and reconnects."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from control.shared import inventory
from control.shared.config import Config, ResourceNotFound
from control.shared.inventory import ContainerInfo, PublishedPort
from control.tunnel import manager, ports
from control.tunnel.manager import HostTunnels

if TYPE_CHECKING:
    from .conftest import FakeHost


def test_reconcile_reconnect_and_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_host: FakeHost
) -> None:
    config = Config.model_validate(
        {
            "hosts": {"cpu1": {}},
            "project_defaults": {"container": {"image": "fixture"}},
            "projects": {
                "demo": {
                    "hosts": ["cpu1"],
                    "source": [],
                    "tunnel_local_ports": {8040: {"cpu1": 40001}},
                }
            },
        }
    )
    old = ContainerInfo(
        "workspace",
        "demo",
        "cpu1",
        "a" * 64,
        "image",
        "running",
        "10.88.0.4",
        [PublishedPort(8040, 31000, "127.0.0.1", "tcp")],
    )
    instances = [old]
    monkeypatch.setattr(inventory, "list_containers", lambda *_: instances.copy())
    monkeypatch.setattr(manager, "enrolled", lambda _, cid: cid == old.container_id)
    monkeypatch.setattr(ports.SystemRandom, "sample", lambda self, pool, count: list(pool))
    tunnels = HostTunnels(config, fake_host)
    cid = old.container_id
    ssh = tunnels.ensure_port(cid, 22)
    assert ssh != 40001 and 40000 <= ssh < 41000
    assert tunnels.ensure_port(cid, 8040) == 40001
    extra = tunnels.ensure_port(cid, 8080)
    assert tunnels.ensure_port(cid, 8080) == extra
    alias = tmp_path / "workspaces/space-demo-cpu1"
    assert f"Port {ssh}\n" in alias.read_text()
    before = fake_host.listeners.copy()
    assert len(before) == 3
    assert before[40001] == "0.0.0.0:40001:127.0.0.1:31000"
    fake_host.close()

    def offline(*_args: object) -> None:
        raise OSError("fixture offline")

    with monkeypatch.context() as disconnected:
        disconnected.setattr(fake_host, "connect", offline)
        with pytest.raises(OSError):
            tunnels.refresh()
    with monkeypatch.context() as no_inventory:
        no_inventory.setattr(inventory, "list_containers", offline)
        with pytest.raises(OSError):
            tunnels.refresh()
    assert not alias.exists() and not fake_host.listeners
    monkeypatch.setattr(
        ports.SystemRandom, "sample", lambda self, pool, count: list(reversed(pool))
    )
    tunnels.refresh()
    assert fake_host.listeners == before

    # A replacement can reuse its name, IP and published port. Only the pin for this ID counts.
    instances[:] = [replace(old, container_id="b" * 64)]
    tunnels.release(cid)
    assert not alias.exists()
    assert fake_host.listeners == {40001: before[40001]}
    tunnels.forget_container(cid)
    assert tunnels.view.containers == instances
    with pytest.raises(ResourceNotFound):
        tunnels.ensure_port(cid, 8080)


def test_occupied_fixed_port_and_dynamic_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    from control.host import TransportError

    endpoint = ports.Endpoint("instance", 8080, "10.0.0.2", 8080, 40001, None)
    connection = SimpleNamespace(forward=lambda *_: None)
    monkeypatch.setattr(ports, "available", lambda port: port == 40003)
    with pytest.raises(TransportError, match="40001 is already in use"):
        ports.bind(connection, endpoint, [40002, 40003], None)
    dynamic = replace(endpoint, fixed_port=None)
    assert ports.bind(connection, dynamic, [40002, 40003], 40002) == 40003
    with pytest.raises(TransportError, match="No available local SSH tunnel port"):
        ports.bind(connection, dynamic, [40002], None)
