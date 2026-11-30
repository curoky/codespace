"""Web lifecycle, redirects, deletion boundaries, and error responses."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codespace.config import Config
from codespace.resources import Resource, ResourceConflict, ResourceNotFound
from codespace.web.app import create_app
from codespace.workspaces import RepoGitState


class FakeControl:
    def __init__(self) -> None:
        self.closed = False
        self.deleted: list[tuple[Resource, bool]] = []
        self.inspected: list[Resource] = []
        self.tunnels_opened: list[tuple[Resource, int]] = []
        self.state = RepoGitState(unpushed=False, uncommitted=False, detail=[])

    def close(self) -> None:
        self.closed = True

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
