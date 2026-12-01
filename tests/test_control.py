"""Tests for ControlPlane aggregation and Host failure isolation."""

import pytest

from codespace import control as control_module
from codespace.config import Config
from codespace.control import ControlPlane, HostFailure, HostInventory
from codespace.runtime.container import PublishedPort
from codespace.runtime.transport import PodmanTransport, SSHRoute, TransportError
from codespace.services import Service
from codespace.web.dashboard import build


class FakeTransport:
    forward_published_port = PodmanTransport.forward_published_port

    def __init__(self) -> None:
        self.retained: dict[str, list[str]] = {}
        self.forwarded: list[tuple[str, str, dict[str, object]]] = []

    def retain_tcp(self, host: str, connection_ids: list[str]) -> None:
        self.retained[host] = connection_ids

    def forward_tcp(self, host: str, destination: str, **kwargs: object) -> int:
        self.forwarded.append((host, destination, kwargs))
        return 49000 + len(self.forwarded)

    def client(self, _host: str) -> object:
        return object()

    def ssh_route(self, host: str) -> SSHRoute:
        return SSHRoute(host=host)

    def close(self) -> None:
        return None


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


def test_inventory_forwards_all_publications_and_unpublished_workspace_tunnel_ports(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = (
        config.workspace_spec("codespace", "home", "debug")
        .to_workspace("workspace-id", "sha256:current", status="running")
        .model_copy(
            update={
                "published_ports": [
                    PublishedPort(target=22, published=42022, host_ip="127.0.0.1"),
                    PublishedPort(target=8040, published=42040, host_ip="127.0.0.1"),
                    PublishedPort(
                        target=5353, published=42535, host_ip="127.0.0.1", protocol="udp"
                    ),
                ]
            }
        )
    )
    service = Service(
        service="support",
        host="home",
        image="support:actual",
        container_id="service-id",
        status="running",
        published_ports=[
            PublishedPort(target=8008, published=43008, host_ip="127.0.0.1"),
            PublishedPort(target=8008, published=43008, host_ip="::1"),
        ],
    )
    stopped = Service(
        service="vllm",
        host="home",
        image="vllm:actual",
        container_id="stopped-id",
        status="exited",
        published_ports=[
            PublishedPort(target=8080, published=44080, host_ip="127.0.0.1"),
        ],
    )
    data = config.model_dump()
    data["project_defaults"]["tunnel_ports"] = [8005, 8040, 8005]
    data["services"]["support"]["container"]["ports"] = [
        {"target": 8080, "host_ip": "127.0.0.1", "published": 8110}
    ]
    transport = FakeTransport()
    control = ControlPlane(Config.model_validate(data), transport=transport)  # type: ignore[arg-type]
    monkeypatch.setattr(
        control_module.workspaces,
        "list_workspaces",
        lambda _client, host: [workspace] if host == "home" else [],
    )
    monkeypatch.setattr(
        control_module.services,
        "list_services",
        lambda _client, host: [service, stopped] if host == "home" else [],
    )
    monkeypatch.setattr(control_module.ssh, "write_route", lambda _workspace: None)

    dashboard = build(control)

    tunnels = dashboard["workspaces"][0]["tunnels"]
    assert [(t["target"], t["published"]) for t in tunnels] == [
        (22, 42022),
        (8040, 42040),
        (8005, None),
    ]
    assert [t["local_port"] for t in tunnels] == [49001, 49002, 49003]
    support = next(item for item in dashboard["services"] if item["id"] == "support")
    assert [(t["host_ip"], t["published"]) for t in support["hosts"][0]["tunnels"]] == [
        ("127.0.0.1", 43008),
        ("::1", 43008),
    ]
    assert transport.retained["home"] == ["workspace-id", "service-id"]
    assert len(transport.forwarded) == 5
    assert transport.forwarded[2][1] == workspace.ssh_alias
    assert transport.forwarded[2][2]["port"] == 8005
    assert all(item[1] == "home" for item in [*transport.forwarded[:2], *transport.forwarded[3:]])


def test_tunnel_failure_is_reported_per_port_without_hiding_inventory(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = Service(
        service="support",
        host="home",
        image="support:actual",
        container_id="service-id",
        status="running",
        published_ports=[
            PublishedPort(target=8008, published=43008, host_ip="127.0.0.1"),
            PublishedPort(target=8080, published=43080, host_ip="127.0.0.1"),
        ],
    )
    transport = FakeTransport()
    control = ControlPlane(config, transport=transport)  # type: ignore[arg-type]
    forward = transport.forward_tcp

    def fail_one(host: str, destination: str, **kwargs: object) -> int:
        if kwargs["port"] == 43008:
            raise TransportError("SSH forwarding failed")
        return forward(host, destination, **kwargs)

    monkeypatch.setattr(transport, "forward_tcp", fail_one)
    monkeypatch.setattr(control_module.workspaces, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(
        control_module.services,
        "list_services",
        lambda _client, host: [service] if host == "home" else [],
    )

    dashboard = build(control)

    assert dashboard["hosts"][0]["status"] == "online"
    tunnels = dashboard["services"][0]["hosts"][0]["tunnels"]
    assert tunnels[0]["local_port"] is None
    assert tunnels[0]["error"] == "TransportError: SSH forwarding failed"
    assert tunnels[1]["local_port"] == 49001
    assert tunnels[1]["error"] is None


def test_failed_inventory_does_not_prune_existing_tunnels(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = FakeTransport()
    control = ControlPlane(config, transport=transport)  # type: ignore[arg-type]
    monkeypatch.setattr(control_module.workspaces, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(
        control_module.services,
        "list_services",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("inspect failed")),
    )

    assert all(isinstance(item, HostFailure) for item in control.inventory().values())
    assert transport.retained == {}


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
    data["projects"]["codespace"]["source"] = []
    data["services"]["support"]["container"]["image"] = "support:desired"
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
    written = []
    monkeypatch.setattr(control_module.ssh, "write_route", written.append)

    dashboard = build(control)
    assert written == [workspace]

    workspaces = {
        (item["project"], item["workspace"], item["host"]): item for item in dashboard["workspaces"]
    }
    projects = {item["id"]: item for item in dashboard["projects"]}
    services = {item["id"]: item for item in dashboard["services"]}
    assert workspaces[("codespace", "debug", "home")]["trae_url"] == (
        "trae://vscode-remote/ssh-remote+space-codespace-debug-home/workspace/codespace"
    )
    assert workspaces[("codespace", "debug", "home")]["source"]
    assert projects["codespace"]["source"] == []
    support_host = services["support"]["hosts"][0]
    assert support_host["desired_image"] == "support:desired"
    assert support_host["tunnels"] == []
    assert support_host["container"] == service
    assert services["vllm"]["hosts"][0]["container"] is None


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

    assert reads == [running.image]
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
