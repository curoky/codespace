"""Web lifecycle, redirects, deletion boundaries, and error responses."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from codespace.config import Config
from codespace.resources import Resource, ResourceConflict, ResourceNotFound
from codespace.web.app import create_app
from codespace.workspaces import RepoGitState
from codespace.workspaces.lifecycle import PaseoConnection, T3Pairing


class FakeControl:
    def __init__(self) -> None:
        self.closed = False
        self.inventoried = False
        self.deleted: list[tuple[Resource, bool]] = []
        self.inspected: list[Resource] = []
        self.tunnels_opened: list[tuple[Resource, int]] = []
        self.paired: list[Resource] = []
        self.state = RepoGitState(unpushed=False, uncommitted=False, detail=[])

    def close(self) -> None:
        self.closed = True

    def inventory(self) -> dict[str, object]:
        self.inventoried = True
        return {}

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
def app_client(config: Config) -> tuple[TestClient, FakeControl]:
    control = FakeControl()
    client = TestClient(create_app(config, control=control))  # type: ignore[arg-type]
    return client, control


def test_app_lifespan_closes_control(config: Config) -> None:
    control = FakeControl()

    with TestClient(create_app(config, control=control)):  # type: ignore[arg-type]
        assert control.closed is False

    assert control.closed is True


def test_app_serves_during_inventory_and_waits_before_close(config: Config) -> None:
    inventory_started = Event()
    inventory_released = Event()
    inventory_finished = Event()
    serving = Event()
    stop = Event()
    exiting = Event()

    class SlowControl(FakeControl):
        def inventory(self) -> dict[str, object]:
            inventory_started.set()
            assert inventory_released.wait(5)
            assert self.closed is False
            inventory_finished.set()
            return super().inventory()

        def close(self) -> None:
            assert inventory_finished.is_set()
            super().close()

    control = SlowControl()

    def serve() -> None:
        with TestClient(create_app(config, control=control)) as client:  # type: ignore[arg-type]
            assert client.get("/").status_code == 200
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


@pytest.mark.parametrize("purge", [False, True])
def test_deletion_check_is_read_only_and_delete_only_executes(
    app_client: tuple[TestClient, FakeControl], purge: bool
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

    deleted = client.delete(path, params={"purge": str(purge).lower()})
    assert deleted.json() == {"deleted": True, "data_removed": purge}
    assert control.deleted == [(Resource("home", "debug", "codespace"), purge)]
    assert len(control.inspected) == 1


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (ResourceNotFound("not found"), 404),
        (ResourceConflict("busy"), 409),
        (KeyError("codespace.image"), 500),
        (RuntimeError("runtime failed"), 500),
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
