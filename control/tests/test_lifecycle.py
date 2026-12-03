"""HTTP contract shared by Workspace and Service operations."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from control import credentials
from control.config import Config
from control.host import container
from control.resources import Resource
from control.runtime import Runtime
from control.web.app import create_app


@pytest.fixture
def runtime(config: Config) -> Runtime:
    return Runtime(config, transport=SimpleNamespace())  # type: ignore[arg-type]


def _path(resource: Resource) -> str:
    if resource.project is None:
        return f"/api/services/{resource.name}/hosts/{resource.host}"
    return f"/api/projects/{resource.project}/hosts/{resource.host}/workspaces/{resource.name}"


@pytest.mark.parametrize(
    "resource",
    [
        Resource("home", "missing"),
        Resource("office", "support"),
        Resource("home", "debug", "missing"),
        Resource("office", "debug", "scratch"),
    ],
)
def test_unknown_placement_fails_before_transport(runtime: Runtime, resource: Resource) -> None:
    client = TestClient(create_app(runtime=runtime))
    path = _path(resource)
    if resource.project is None:
        queue_path = f"{path}/apply"
        operation_path = f"{path}/operation"
    else:
        queue_path = f"{path}/rebuild"
        operation_path = (
            f"/api/projects/{resource.project}/hosts/{resource.host}/operations/{resource.name}"
        )
    assert client.post(queue_path).status_code == 404
    assert client.get(f"{path}/logs").status_code == 404
    assert client.delete(path).status_code == 404
    assert client.delete(operation_path).status_code == 404
    assert runtime.operations.list() == []


def test_only_provider_workspace_resolves_credentials(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolved: list[str] = []

    class RecordingTokens(dict[str, str]):
        def __getitem__(self, provider: str) -> str:
            resolved.append(provider)
            return super().__getitem__(provider)

    monkeypatch.setattr(
        credentials, "load_tokens", lambda: RecordingTokens(github="token", gitlab="token")
    )
    runtime = Runtime(config, transport=SimpleNamespace())  # type: ignore[arg-type]
    monkeypatch.setattr(runtime.workspaces, "deploy", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(runtime.services, "apply", lambda *_args, **_kwargs: None)
    client = TestClient(create_app(runtime=runtime))
    assert client.post("/api/services/support/hosts/home/apply").status_code == 202
    payload = {"host": "home", "workspace": "debug"}
    for project in ("scratch", "personal"):
        response = client.post(f"/api/projects/{project}/workspaces", json=payload)
        assert response.status_code == 202
    assert resolved == []

    response = client.post("/api/projects/codespace/workspaces", json=payload)
    assert response.status_code == 202
    assert resolved == ["github"]


@pytest.mark.parametrize("project", [None, "scratch"])
def test_missing_container_removal_keeps_domain_semantics(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch, project: str | None
) -> None:
    runtime.hosts.transport = SimpleNamespace(client=lambda _host: object())  # type: ignore[assignment]
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: None)
    resource = Resource("home", "support", project)
    response = TestClient(create_app(runtime=runtime)).delete(_path(resource))
    if project is None:
        assert response.json() == {"removed": False, "data_removed": False}
    else:
        assert response.status_code == 404
        assert "not found" in response.json()["error"]


@pytest.mark.parametrize("project", [None, "scratch"])
@pytest.mark.parametrize("status", ["queued", "running"])
def test_remove_rejects_an_in_flight_write_before_transport(
    runtime: Runtime, project: str | None, status: str
) -> None:
    resource = Resource("home", "support", project)
    runtime.operations.reserve(resource)
    client = TestClient(create_app(runtime=runtime))

    with runtime.operations.run(resource) as stage:
        if status == "running":
            stage("pulling image")
        response = client.delete(_path(resource), params={"purge": "true"})
        assert response.status_code == 409
        assert "already running" in response.json()["error"]
        assert runtime.operations.list()[0].status == status


def test_remove_retains_and_reraises_failure(runtime: Runtime) -> None:
    def fail(_host: str) -> None:
        raise RuntimeError("connection failed")

    runtime.hosts.transport = SimpleNamespace(client=fail)  # type: ignore[assignment]
    resource = Resource("home", "support")
    client = TestClient(create_app(runtime=runtime), raise_server_exceptions=False)

    response = client.delete(_path(resource))
    assert response.status_code == 500
    assert response.json() == {"error": "RuntimeError: connection failed"}

    failed = runtime.operations.list()[0]
    assert failed.id == resource.id
    assert failed.status == "failed"
    assert failed.error == "RuntimeError: connection failed"
