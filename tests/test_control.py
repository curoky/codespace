"""Tests for ControlPlane aggregation and Host failure isolation."""

import pytest

from codespace import control as control_module
from codespace.config import Config
from codespace.control import ControlPlane, HostFailure, HostInventory
from codespace.runtime.transport import SSHRoute, TransportError
from codespace.services import Service
from codespace.web.dashboard import build


class FakeTransport:
    def client(self, _host: str) -> object:
        return object()

    def ssh_route(self, host: str) -> SSHRoute:
        return SSHRoute(host=host)

    def close(self) -> None:
        return None


def test_empty_configuration_has_an_empty_inventory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        control_module, "load_tokens", lambda: {"github": "test-token", "gitlab": "test-token"}
    )
    config = Config.model_validate(
        {
            "hosts": {},
            "project_defaults": {
                "resource_image": "resource",
                "container": {"image": "workspace"},
            },
        }
    )
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]

    assert control.inventory() == {}
    dashboard = build(control)
    assert dashboard["hosts"] == []
    assert dashboard["workspaces"] == []
    assert dashboard["services"] == []


def test_dashboard_isolates_host_failure(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]
    monkeypatch.setattr(
        control_module.workspaces,
        "list_workspaces",
        lambda _client, host: (
            [] if host == "home" else (_ for _ in ()).throw(TransportError("SSH down"))
        ),
    )
    monkeypatch.setattr(control_module.services, "list_services", lambda *_args: [])

    dashboard = build(control)

    hosts = {host["id"]: host for host in dashboard["hosts"]}
    assert hosts["home"]["status"] == "online"
    assert hosts["office"]["status"] == "offline"
    assert hosts["office"]["error"] == "TransportError: SSH down"
    assert hosts["office"]["workspace_count"] is None
    assert {project["id"] for project in dashboard["projects"]} == set(config.projects)


def test_dashboard_keeps_actual_metadata_when_config_changes(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = config.workspace_spec("codespace", "home", "debug").to_workspace(
        "workspace-id", "sha256:current", status="running"
    )
    service = Service(
        service="support",
        host="home",
        image="support:deployed",
        container_id="service-id",
        status="running",
    )
    data = config.model_dump()
    data["projects"]["codespace"]["open_path"] = "/workspace/changed"
    data["project_defaults"]["tunnel_ports"] = [8005]
    data["projects"]["scratch"]["tunnel_ports"] = []
    data["services"]["support"]["container"]["image"] = "support:desired"
    data["services"]["support"]["tunnel_ports"] = [8080, 8008]
    data["services"]["support"]["container"]["ports"] = [
        {"target": 8080, "published": 8110, "host_ip": "127.0.0.1"}
    ]
    control = ControlPlane(Config.model_validate(data), transport=FakeTransport())  # type: ignore[arg-type]
    monkeypatch.setattr(
        control_module.workspaces,
        "list_workspaces",
        lambda _client, host: [workspace] if host == "home" else [],
    )
    monkeypatch.setattr(
        control_module.services,
        "list_services",
        lambda _client, host: [service] if host == "home" else [],
    )
    monkeypatch.setattr(control_module.ssh, "write_route", lambda _workspace: None)

    dashboard = build(control)

    workspaces = {
        (item["project"], item["workspace"], item["host"]): item for item in dashboard["workspaces"]
    }
    projects = {item["id"]: item for item in dashboard["projects"]}
    services = {item["id"]: item for item in dashboard["services"]}
    assert workspaces[("codespace", "debug", "home")]["trae_url"] == (
        "trae://vscode-remote/ssh-remote+space-codespace-debug-home/workspace/codespace"
    )
    assert projects["codespace"]["tunnel_ports"] == [8005]
    assert projects["scratch"]["tunnel_ports"] == []
    support_host = services["support"]["hosts"][0]
    assert support_host["desired_image"] == "support:desired"
    assert support_host["tunnel_ports"] == [8080, 8008]
    assert support_host["container"] == service
    assert services["vllm"]["hosts"][0]["container"] is None


def test_inventory_restores_workspace_ssh_routes(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]
    workspace = config.workspace_spec("codespace", "home", "debug").to_workspace(
        "workspace-id", "sha256:current", status="running"
    )
    written = []
    monkeypatch.setattr(
        control_module.workspaces,
        "list_workspaces",
        lambda _client, host: [workspace] if host == "home" else [],
    )
    monkeypatch.setattr(control_module.services, "list_services", lambda *_args: [])
    monkeypatch.setattr(control_module.ssh, "write_route", written.append)

    control.inventory()

    assert written == [workspace]


@pytest.mark.parametrize("error", [KeyError("codespace.image"), RuntimeError("invalid metadata")])
def test_inventory_errors_are_not_classified_as_offline(
    config: Config, error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]

    def inventory(_client: object, host: str) -> list[object]:
        if host == "office":
            raise error
        return []

    monkeypatch.setattr(control_module.workspaces, "list_workspaces", inventory)
    monkeypatch.setattr(control_module.services, "list_services", lambda *_args: [])

    inventories = control.inventory()
    assert isinstance(inventories["home"], HostInventory)
    failure = inventories["office"]
    assert isinstance(failure, HostFailure)
    assert failure.status == "error"
    assert type(error).__name__ in failure.error
    dashboard = build(control)
    hosts = {host["id"]: host for host in dashboard["hosts"]}
    assert hosts["office"]["status"] == "error"
    assert hosts["office"]["workspace_count"] is None


def test_inventory_reads_only_running_workspace_images(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]
    running = config.workspace_spec("codespace", "home", "debug").to_workspace(
        "running-id", "sha256:current", status="running"
    )
    duplicate = config.workspace_spec("codespace", "home", "other").to_workspace(
        "duplicate-id", "sha256:current", status="running"
    )
    stopped = config.workspace_spec("service-api", "office", "debug").to_workspace(
        "stopped-id", "sha256:stopped", status="exited"
    )
    reads: list[str] = []
    monkeypatch.setattr(
        control_module.workspaces,
        "list_workspaces",
        lambda _client, host: [running, duplicate] if host == "home" else [stopped],
    )
    monkeypatch.setattr(
        control_module.container,
        "local_image_id",
        lambda _client, image: (reads.append(image), "sha256:latest")[-1],
    )
    monkeypatch.setattr(
        control_module.container,
        "pull_image",
        lambda *_args: pytest.fail("image check must not pull images"),
    )
    monkeypatch.setattr(control_module.services, "list_services", lambda *_args: [])
    monkeypatch.setattr(control_module.ssh, "write_route", lambda _workspace: None)

    inventories = control.inventory()

    assert reads == ["ghcr.io/curoky/codespace:workspace-debian13"]
    home = inventories["home"]
    assert isinstance(home, HostInventory)
    check = home.image_checks[0]
    assert check.latest_image_id == "sha256:latest"
    assert check.error is None


def test_inventory_records_local_image_lookup_failure(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]
    running = config.workspace_spec("codespace", "home", "debug").to_workspace(
        "running-id", "sha256:current", status="running"
    )
    monkeypatch.setattr(
        control_module.workspaces,
        "list_workspaces",
        lambda _client, host: [running] if host == "home" else [],
    )
    monkeypatch.setattr(
        control_module.container,
        "local_image_id",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("image not found")),
    )
    monkeypatch.setattr(control_module.services, "list_services", lambda *_args: [])
    monkeypatch.setattr(control_module.ssh, "write_route", lambda _workspace: None)

    inventories = control.inventory()

    home = inventories["home"]
    assert isinstance(home, HostInventory)
    check = home.image_checks[0]
    assert check.latest_image_id is None
    assert check.error == "RuntimeError: image not found"
