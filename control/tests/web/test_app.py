"""Web lifecycle, redirects, deletion boundaries, and error responses."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from anyio import sleep
from fastapi.testclient import TestClient
from pydantic import SecretStr

from control.access import DesktopConnection
from control.config import Config
from control.resources import Resource, ResourceConflict, ResourceNotFound
from control.runtime import Runtime
from control.web import app as app_module
from control.web.app import create_app
from control.workspaces import RepoGitState


class FakeTransport:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def unavailable_hosts(self) -> set[str]:
        return set()

    def client(self, _name: str) -> SimpleNamespace:
        return SimpleNamespace(containers=SimpleNamespace(list=lambda **_kwargs: []))

    def retain_forwards(self, _name: str, _ids: list[str]) -> None:
        pass


@pytest.fixture
def runtime(config: Config) -> Runtime:
    return Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]


class RouteProbe:
    def __init__(self, runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime = runtime
        self.deleted: list[tuple[Resource, bool]] = []
        self.inspected: list[Resource] = []
        self.tunnels_opened: list[tuple[Resource, int]] = []
        self.paired: list[Resource] = []
        self.state = RepoGitState(unpushed=False, uncommitted=False, detail=[])
        monkeypatch.setattr(runtime.workspaces, "inspect_deletion", self.inspect_deletion)
        monkeypatch.setattr(runtime.workspaces, "remove", self.remove)
        monkeypatch.setattr(runtime.access, "open_tunnel", self.open_tunnel)
        monkeypatch.setattr(runtime.access, "desktop_connection", self.desktop_connection)

    def inspect_deletion(self, resource: Resource) -> RepoGitState:
        self.inspected.append(resource)
        return self.state

    def remove(self, resource: Resource, *, purge: bool) -> None:
        self.deleted.append((resource, purge))

    def open_tunnel(self, resource: Resource, port: int) -> int:
        if resource.name == "stopped":
            raise ResourceConflict("Tunnel requires a running Workspace")
        self.tunnels_opened.append((resource, port))
        return 49123 if resource.project is not None else port

    def desktop_connection(
        self, resource: Resource, application: str, _stage: object
    ) -> DesktopConnection:
        self.paired.append(resource)
        secret = "pairing-code" if application == "t3code" else "paseo-password"
        return DesktopConnection("127.0.0.1", 49160, SecretStr(secret))


@pytest.fixture
def app_client(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, RouteProbe]]:
    probe = RouteProbe(runtime, monkeypatch)
    with TestClient(create_app(runtime=runtime)) as client:
        yield client, probe


def test_dashboard_revalidates_cached_frontend_files(
    app_client: tuple[TestClient, RouteProbe],
) -> None:
    client, _ = app_client
    page = client.get("/")
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-cache"

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert script.headers["cache-control"] == "no-cache"
    cached = client.get("/static/app.js", headers={"If-None-Match": script.headers["etag"]})
    assert cached.status_code == 304
    assert cached.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("mode", ["create", "rebuild", "apply"])
def test_operation_completion_requests_inventory(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch, fail: bool, mode: str
) -> None:
    events: list[str] = []
    workspace_path = "/api/projects/codespace/hosts/home/workspaces/debug"
    service_path = "/api/services/support/hosts/home"
    resource = (
        Resource("home", "support") if mode == "apply" else Resource("home", "debug", "codespace")
    )

    def refresh() -> bool:
        events.append("refresh")
        return False

    def deploy(_spec: object, _stage: object, *, mode: str) -> None:
        events.append(mode)
        if fail:
            raise RuntimeError("deployment failed")

    monkeypatch.setattr(runtime.inventory, "request", refresh)
    monkeypatch.setattr(runtime.workspaces, "deploy", deploy)
    monkeypatch.setattr(
        runtime.services, "apply", lambda spec, stage: deploy(spec, stage, mode="apply")
    )
    with TestClient(create_app(runtime=runtime)) as client:
        if mode == "apply":
            response = client.post(f"{service_path}/apply")
        elif mode == "rebuild":
            response = client.post(f"{workspace_path}/rebuild")
        else:
            response = client.post(
                "/api/projects/codespace/workspaces", json={"host": "home", "workspace": "debug"}
            )
        assert response.status_code == 202
        assert response.json() == {
            "id": resource.id,
            "kind": resource.kind,
            "host": resource.host,
            "resource": resource.name,
            "project": resource.project,
            "status": "queued",
            "stage": "queued",
            "error": None,
        }
        operations = client.get("/api/dashboard").json()["operations"]
        assert [item["error"] for item in operations] == (
            ["RuntimeError: deployment failed"] if fail else []
        )

        if fail:
            operation_path = (
                f"{service_path}/operation"
                if mode == "apply"
                else "/api/projects/codespace/hosts/home/operations/debug"
            )
            assert client.delete(operation_path).json() == {"dismissed": True}
            assert client.get("/api/dashboard").json()["operations"] == []

    assert events == ["refresh", mode, "refresh"]


@pytest.mark.parametrize(
    "path",
    ["/api/services/missing/hosts/home", "/api/projects/missing/hosts/home/workspaces/debug"],
)
def test_deletion_refreshes_even_if_placement_is_invalid(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    requests: list[str] = []
    monkeypatch.setattr(runtime.inventory, "request", lambda: requests.append("refresh") or False)
    with TestClient(create_app(runtime=runtime)) as client:
        assert client.delete(path).status_code == 404
    assert requests == ["refresh", "refresh"]


def test_background_connection_monitor_refreshes_without_http_requests(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    initial_scan = Event()
    disconnected = Event()
    recovered = Event()

    async def fast_poll(_delay: float) -> None:
        await sleep(0.01)

    refresh = runtime.inventory.refresh

    async def scan() -> None:
        await refresh()
        if initial_scan.is_set():
            disconnected.clear()
            recovered.set()
        else:
            initial_scan.set()

    monkeypatch.setattr(app_module, "sleep", fast_poll)
    monkeypatch.setattr(
        runtime.hosts.transport,
        "unavailable_hosts",
        lambda: {"home"} if disconnected.is_set() else set(),
    )
    monkeypatch.setattr(runtime.inventory, "refresh", scan)
    with TestClient(create_app(runtime=runtime)):
        assert initial_scan.wait(2)
        disconnected.set()
        assert recovered.wait(2)

    assert runtime.hosts.transport.closed


def test_app_serves_during_inventory_and_waits_before_close(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    inventory_started = Event()
    inventory_released = Event()
    inventory_finished = Event()
    serving = Event()
    stop = Event()
    exiting = Event()
    transport = runtime.hosts.transport
    client = transport.client
    close = transport.close

    def connect(name: str) -> SimpleNamespace:
        if name == "home":
            inventory_started.set()
            assert inventory_released.wait(5)
            assert transport.closed is False
            inventory_finished.set()
        return client(name)

    def checked_close() -> None:
        assert inventory_finished.is_set()
        close()

    monkeypatch.setattr(transport, "client", connect)
    monkeypatch.setattr(transport, "close", checked_close)

    def serve() -> None:
        with TestClient(create_app(runtime=runtime)) as client:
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
            assert transport.closed is False
            assert running.done() is False
        finally:
            stop.set()
            inventory_released.set()
        running.result(timeout=5)

    assert transport.closed is True


def test_tunnel_route_redirects_and_reports_failure(
    app_client: tuple[TestClient, RouteProbe],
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
    app_client: tuple[TestClient, RouteProbe],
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
    app_client: tuple[TestClient, RouteProbe],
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
    app_client: tuple[TestClient, RouteProbe],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: int,
) -> None:
    original, control = app_client

    def fail(*_args: object) -> None:
        raise error

    monkeypatch.setattr(control.runtime.workspaces, "inspect_deletion", fail)
    client = TestClient(original.app, raise_server_exceptions=False)
    response = client.get("/api/projects/codespace/hosts/home/workspaces/debug/deletion-check")
    assert response.status_code == status
    assert str(error) in response.json()["error"]
