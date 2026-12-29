"""Regressions at the public HTTP, tunnel UDS and OpenSSH ownership boundaries."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from control.shared import inventory
from control.shared.config import WEB_PORT, Config, ResourceConflict
from control.shared.protocol import ContainerInfo, Forward, HostView
from control.tunnel import app, routes
from control.tunnel.worker import HostWorker
from control.web import lifecycle

CID = "a" * 64
CONFIG = {
    "hosts": {"cpu1": {}},
    "project_defaults": {"container": {"image": "fixture"}},
    "services": {
        "demo": {
            "hosts": ["cpu1"],
            "container": {"image": "service"},
            "tunnel_remote_ports": [8080],
        }
    },
}


class Transport:
    def __init__(self) -> None:
        self.sessions = {role: SimpleNamespace(is_running=lambda: True) for role in ("mgmt", "fwd")}
        self.calls = []
        self.closed = False

    def connected(self, host: str, role: str) -> bool:
        return role in self.sessions

    def session(self, host: str, role: str) -> object:
        return self.sessions.get(role)

    def client(self, host: str) -> object:
        return object()

    def retain_endpoints(self, host: str, targets: set) -> None:
        self.calls.append(set(targets))

    def forward(
        self, host: str, cid: str, address: str, port: int, *, local_port: int | None
    ) -> int:
        self.calls.append((cid, address, port, local_port))
        return local_port or 40008

    def close(self) -> None:
        self.closed = True


def test_private_api_wait_demand_and_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = Config.model_validate(CONFIG)
    owner = Transport()
    monkeypatch.setattr(app, "TunnelTransport", lambda *args, **kwargs: owner)
    monkeypatch.setattr(routes, "SSH_ROUTES_DIR", tmp_path / "routes")
    item = ContainerInfo("service", "demo", "cpu1", CID, "service", "running", "10.88.0.5")
    containers = [item]
    monkeypatch.setattr(inventory, "list_containers", lambda client, host: list(containers))

    async def events(self: HostWorker, directory: Path) -> None:
        # The management connection remains usable if events never arrive.
        await asyncio.Future()

    monkeypatch.setattr(HostWorker, "events", events)
    with TestClient(app.create_app(cfg, tmp_path)) as api:
        base = "/hosts/cpu1/forwards"
        params = {"container_id": CID, "target_port": 8080, "wait": 2}
        assert api.get(base, params=params).json()["local_port"] == 40008
        assert (
            api.get(base, params={"container_id": CID, "target_port": 9010}).json()["status"]
            == "pending"
        )
        assert (
            api.put(f"/hosts/cpu1/instances/{CID}/forwards/9010", params={"wait": 2}).json()[
                "status"
            ]
            == "ready"
        )
        assert (CID, "10.88.0.5", 9010, None) in owner.calls
        assert (
            api.get(base, params={"container_id": CID, "released": True}).json()["status"]
            == "pending"
        )
        assert api.get("/hosts/unknown/forwards").status_code == 404
        assert api.get(base, params={"container_id": "short", "target_port": 22}).status_code == 422
        containers.clear()
        assert (
            api.get(base, params={"container_id": CID, "released": True, "wait": 7}).json()[
                "status"
            ]
            == "released"
        )
        assert (
            api.put(f"/hosts/cpu1/instances/{CID}/forwards/9010", params={"wait": 2}).status_code
            == 404
        )
    assert owner.closed


def test_management_loss_preserves_only_data_snapshot() -> None:
    owner = Transport()
    worker = HostWorker("cpu1", Config.model_validate(CONFIG), owner)
    worker.observed_master = owner.session("cpu1", "mgmt")
    worker.bound_master = owner.session("cpu1", "fwd")
    worker.view = HostView(
        host="cpu1",
        verified=True,
        forwards=[Forward(container_id=CID, target_port=8040, local_port=50010)],
    )
    owner.sessions.pop("mgmt")
    assert worker.snapshot().forwards and not worker.snapshot().verified
    assert worker.result(CID, 8040, False, 0).status == "error"
    owner.sessions["fwd"] = SimpleNamespace(is_running=lambda: True)
    assert not worker.snapshot().forwards


def test_stopped_instance_survives_unconfirmed_release() -> None:
    actions = []

    class Instance:
        id = CID

        def stop(self, *, ignore: bool) -> None:
            actions.append("stop")

        def remove(self) -> None:
            actions.append("remove")

    def wait(host: str, cid: str) -> None:
        assert cid == CID
        raise ResourceConflict("release pending")

    target = Config.model_validate(CONFIG).require_target("service", "demo", "cpu1")
    with pytest.raises(ResourceConflict):
        lifecycle._retire(SimpleNamespace(wait_released=wait), target, Instance())
    assert actions == ["stop"]


def test_dashboard_port_is_reserved() -> None:
    cfg = Config.model_validate(CONFIG).model_dump()
    cfg["services"]["demo"]["tunnel_local_ports"] = {8080: {"cpu1": WEB_PORT}}
    with pytest.raises(ValidationError, match="duplicate local port"):
        Config.model_validate(cfg)
