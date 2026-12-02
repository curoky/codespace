"""Web lifecycle, redirects, deletion boundaries, and error responses."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from anyio import sleep
from fastapi.testclient import TestClient
from pydantic import SecretStr

from codespace.config import Config
from codespace.control import ControlPlane, HostPending, InventorySnapshot
from codespace.operations import OperationStore
from codespace.resources import Resource, ResourceConflict, ResourceNotFound
from codespace.web import app as app_module
from codespace.web.app import create_app
from codespace.workspaces import RepoGitState
from codespace.workspaces.lifecycle import PaseoConnection, T3Pairing


class FakeControl:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.operations = OperationStore()
        self.closed = False
        self.inventoried = False
        self.refreshing = False
        self.deleted: list[tuple[Resource, bool]] = []
        self.inspected: list[Resource] = []
        self.tunnels_opened: list[tuple[Resource, int]] = []
        self.paired: list[Resource] = []
        self.state = RepoGitState(unpushed=False, uncommitted=False, detail=[])

    def close(self) -> None:
        self.closed = True

    def inventory(self) -> InventorySnapshot:
        return InventorySnapshot(
            {host: HostPending(host) for host in self.config.hosts}, self.refreshing
        )

    def token_status(self) -> dict[str, bool]:
        return {}

    def request_inventory(self) -> bool:
        if self.refreshing:
            return False
        self.refreshing = True
        return True

    def request_connection_inventory(self) -> bool:
        return False

    def refresh_inventory(self) -> None:
        self.inventoried = True
        self.refreshing = False

    def stop_inventory(self) -> None:
        pass

    def inspect_deletion(self, resource: Resource) -> RepoGitState:
        self.inspected.append(resource)
        return self.state

    def remove(self, resource: Resource, *, purge: bool) -> bool:
        self.deleted.append((resource, purge))
        return True

    def open_tunnel(self, resource: Resource, port: int) -> int:
        if resource.name == "stopped":
            raise ResourceConflict("Tunnel requires a running Workspace")
        self.tunnels_opened.append((resource, port))
        return 49123 if resource.project is not None else port

    def pair_t3code(self, resource: Resource) -> T3Pairing:
        self.paired.append(resource)
        return T3Pairing("127.0.0.1", 49160, SecretStr("pairing-code"))

    def paseo_connection(self, resource: Resource) -> PaseoConnection:
        self.paired.append(resource)
        return PaseoConnection("127.0.0.1", 49160, SecretStr("paseo-password"))


@pytest.fixture
def app_client(config: Config) -> Iterator[tuple[TestClient, FakeControl]]:
    control = FakeControl(config)
    with TestClient(create_app(config, control=control)) as client:  # type: ignore[arg-type]
        yield client, control


def test_operation_completion_requests_inventory_even_on_failure(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = ControlPlane(config)
    events: list[str] = []

    def refresh() -> bool:
        events.append("refresh")
        return False

    def deploy(_resource: Resource) -> None:
        events.append("deploy")
        raise RuntimeError("deployment failed")

    monkeypatch.setattr(control, "request_inventory", refresh)
    monkeypatch.setattr(control, "deploy", deploy)
    with (
        TestClient(create_app(config, control=control)) as client,
        pytest.raises(RuntimeError, match="deployment failed"),
    ):
        client.post(
            "/api/projects/codespace/workspaces",
            json={"host": "home", "workspace": "debug"},
        )

    assert events == ["refresh", "deploy", "refresh"]


def test_app_lifespan_closes_control(config: Config) -> None:
    control = FakeControl(config)

    with TestClient(create_app(config, control=control)):  # type: ignore[arg-type]
        assert control.closed is False

    assert control.closed is True


def test_background_connection_monitor_refreshes_without_http_requests(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial_scan = Event()
    disconnected = Event()
    recovered = Event()

    async def fast_poll(_delay: float) -> None:
        await sleep(0.01)

    class ReconnectingControl(FakeControl):
        def request_connection_inventory(self) -> bool:
            assert not self.closed
            if not disconnected.is_set() or self.refreshing:
                return False
            disconnected.clear()
            return self.request_inventory()

        def refresh_inventory(self) -> None:
            super().refresh_inventory()
            if initial_scan.is_set():
                recovered.set()
            else:
                initial_scan.set()

    monkeypatch.setattr(app_module, "sleep", fast_poll)
    control = ReconnectingControl(config)
    with TestClient(create_app(config, control=control)):  # type: ignore[arg-type]
        assert initial_scan.wait(2)
        disconnected.set()
        assert recovered.wait(2)
    assert control.closed


def test_app_serves_during_inventory_and_waits_before_close(config: Config) -> None:
    inventory_started = Event()
    inventory_released = Event()
    inventory_finished = Event()
    serving = Event()
    stop = Event()
    exiting = Event()

    class SlowControl(FakeControl):
        def refresh_inventory(self) -> None:
            inventory_started.set()
            assert inventory_released.wait(5)
            assert self.closed is False
            inventory_finished.set()
            super().refresh_inventory()

        def close(self) -> None:
            assert inventory_finished.is_set()
            super().close()

    control = SlowControl(config)

    def serve() -> None:
        with TestClient(create_app(config, control=control)) as client:  # type: ignore[arg-type]
            assert client.get("/").status_code == 200
            dashboard = client.get("/api/dashboard")
            assert dashboard.status_code == 200
            assert dashboard.json()["refreshing"] is True
            assert dashboard.json()["projects"]
            assert client.post("/api/dashboard/refresh").status_code == 202
            serving.set()
            assert stop.wait(5)
            exiting.set()

    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(serve)
        try:
            assert inventory_started.wait(2)
            assert serving.wait(2), "Host inventory must not block local HTTP startup"
            stop.set()
            assert exiting.wait(2)
            assert control.closed is False
            assert running.done() is False
        finally:
            stop.set()
            inventory_released.set()
        running.result(timeout=5)

    assert control.closed is True
    assert control.inventoried is True


def test_tunnel_route_redirects_and_reports_failure(
    app_client: tuple[TestClient, FakeControl],
) -> None:
    client, control = app_client
    path = "/api/projects/codespace/hosts/home/workspaces"

    opened = client.get(f"{path}/debug/tunnels/8005", follow_redirects=False)
    assert opened.status_code == 303
    assert opened.headers["location"] == "http://127.0.0.1:49123/"
    assert control.tunnels_opened == [(Resource("home", "debug", "codespace"), 8005)]

    stopped = client.get(f"{path}/stopped/tunnels/8005")
    assert stopped.status_code == 409
    assert stopped.json() == {"error": "Tunnel requires a running Workspace"}


@pytest.mark.parametrize("application", ["t3code", "paseo"])
def test_app_connection_requires_local_same_origin_post_and_is_not_cached(
    app_client: tuple[TestClient, FakeControl],
    application: str,
) -> None:
    client, control = app_client
    endpoint = "t3code/pair" if application == "t3code" else "paseo/connection"
    path = f"/api/projects/codespace/hosts/home/workspaces/debug/{endpoint}"
    local_url = f"http://127.0.0.1:8003{path}"
    for url, origin in [
        (local_url, ""),
        (local_url, "https://unrelated.example"),
        (f"http://unrelated.example{path}", "http://unrelated.example"),
    ]:
        assert client.post(url, headers={"Origin": origin}).status_code == 403
    assert control.paired == []
    assert client.get(local_url).status_code == 405

    response = client.post(local_url, headers={"Origin": "http://127.0.0.1:8003"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.json() == {
        "address": "127.0.0.1",
        "port": 49160,
        **(
            {"credential": "pairing-code"}
            if application == "t3code"
            else {"password": "paseo-password"}
        ),
    }
    assert control.paired == [Resource("home", "debug", "codespace")]


def test_deletion_check_is_read_only_and_delete_only_executes(
    app_client: tuple[TestClient, FakeControl],
) -> None:
    client, control = app_client
    path = "/api/projects/codespace/hosts/home/workspaces/debug"
    control.state = RepoGitState(unpushed=True, uncommitted=False, detail=["commit"])

    checked = client.get(f"{path}/deletion-check")
    assert checked.json() == control.state.model_dump()
    assert control.deleted == []
    assert control.inspected == [Resource("home", "debug", "codespace")]
    assert client.delete(f"{path}?force=true").status_code == 422
    assert control.deleted == []

    deleted = client.delete(path, params={"purge": "true"})
    assert deleted.json() == {"deleted": True, "data_removed": True}
    assert control.deleted == [(Resource("home", "debug", "codespace"), True)]
    assert len(control.inspected) == 1


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ResourceNotFound("not found"), 404),
        (ResourceConflict("busy"), 409),
        (KeyError("codespace.image"), 500),
    ],
)
def test_only_explicit_resource_errors_map_to_client_status(
    app_client: tuple[TestClient, FakeControl],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: int,
) -> None:
    original, control = app_client

    def fail(*_args: object) -> None:
        raise error

    monkeypatch.setattr(control, "inspect_deletion", fail)
    client = TestClient(original.app, raise_server_exceptions=False)
    response = client.get("/api/projects/codespace/hosts/home/workspaces/debug/deletion-check")
    assert response.status_code == status
    assert str(error) in response.json()["error"]
