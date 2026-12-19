"""Tests for inventory aggregation and Host failure isolation."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import pytest
from anyio import run

from control import services, workspaces
from control.config import Config
from control.host import container
from control.host.spec import PublishedPort
from control.host.ssh import SSHRoute, TransportError
from control.host.transport import PodmanTransport
from control.inventory import HostFailure, HostInventory, HostPending, Inventory
from control.runtime import Runtime
from control.services import Service
from control.web.dashboard import build
from control.workspaces import ssh


class FakeTransport:
    forward_published_port = PodmanTransport.forward_published_port

    def __init__(self) -> None:
        self.retained: dict[str, list[str]] = {}
        self.forwarded: list[tuple[str, str, dict[str, object]]] = []
        self.disconnected = False

    def unavailable_hosts(self) -> set[str]:
        return {"office"} if self.disconnected else set()

    def retain_forwards(self, host: str, connection_ids: list[str]) -> None:
        self.retained[host] = connection_ids

    def forward_tcp(self, host: str, destination: str, **kwargs: object) -> int:
        self.forwarded.append((host, destination, kwargs))
        local_port = kwargs.get("local_port")
        return local_port if isinstance(local_port, int) else 49000 + len(self.forwarded)

    def client(self, _host: str) -> object:
        def inspect(container_id: str) -> SimpleNamespace:
            return SimpleNamespace(
                name=container_id,
                attrs={"NetworkSettings": {"Networks": {"podman": {"IPAddress": "10.88.0.12"}}}},
            )

        return SimpleNamespace(containers=SimpleNamespace(get=inspect))

    def ssh_route(self, host: str) -> SSHRoute:
        return SSHRoute(host=host)

    def close(self) -> None:
        return None


def collect_inventory(
    inventory: Inventory,
) -> dict[str, HostInventory | HostFailure | HostPending]:
    assert inventory.request()
    run(inventory.refresh)
    return inventory.snapshot().hosts


@pytest.mark.parametrize("disconnected", [False, True])
def test_connection_detection_only_requests_one_idle_inventory_scan(
    config: Config, monkeypatch: pytest.MonkeyPatch, disconnected: bool
) -> None:
    transport = FakeTransport()
    transport.disconnected = disconnected
    control = Runtime(config, transport=transport)  # type: ignore[arg-type]
    reads: Counter[str] = Counter()

    def read(_client: object, host: str) -> list[object]:
        reads[host] += 1
        return []

    monkeypatch.setattr(workspaces, "list_workspaces", read)
    monkeypatch.setattr(services, "list_services", lambda *_args: [])
    assert control.inventory.request_reconnect() is disconnected
    if disconnected:
        for _ in range(5):
            assert not control.inventory.request_reconnect()
        run(control.inventory.refresh)
        assert reads == {"office": 1}
    else:
        assert reads == {}
    control.inventory.stop()
    assert not control.inventory.request_reconnect()


@pytest.mark.parametrize("stopping", [False, True])
def test_inventory_publishes_metadata_before_slow_hosts_and_tunnels(
    config: Config, monkeypatch: pytest.MonkeyPatch, stopping: bool
) -> None:
    slow_host_started = Event()
    forwarding_started = Event()
    released = Event()
    reads: Counter[str] = Counter()
    transport = FakeTransport()
    control = Runtime(config, transport=transport)  # type: ignore[arg-type]
    service = Service(
        service="support",
        host="home",
        image="support:actual",
        container_id="service-id",
        status="running",
        published_ports=[PublishedPort(target=8008, published=43008, host_ip="127.0.0.1")],
    )

    def list_workspaces(_client: object, host: str) -> list[object]:
        reads[host] += 1
        if host == "office":
            slow_host_started.set()
            assert released.wait(5)
        return []

    forward = transport.forward_tcp

    def slow_forward(host: str, destination: str, **kwargs: object) -> int:
        forwarding_started.set()
        assert released.wait(5)
        return forward(host, destination, **kwargs)

    monkeypatch.setattr(workspaces, "list_workspaces", list_workspaces)
    monkeypatch.setattr(
        services,
        "list_services",
        lambda _client, host: [service] if host == "home" else [],
    )
    monkeypatch.setattr(transport, "forward_tcp", slow_forward)

    initial = build(control)
    assert {host["status"] for host in initial["hosts"]} == {"loading"}
    assert reads == {}

    assert control.inventory.request()
    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(run, control.inventory.refresh)
        try:
            assert slow_host_started.wait(2)
            assert forwarding_started.wait(2)
            snapshot = control.inventory.snapshot()
            assert snapshot.refreshing
            assert isinstance(snapshot.hosts["office"], HostPending)
            home = snapshot.hosts["home"]
            assert isinstance(home, HostInventory)
            assert home.services == [service]
            assert home.tunnels == {}
            assert build(control)["hosts"][0]["status"] == "online"
            for _ in range(5):
                assert control.inventory.request() is False
            if stopping:
                control.inventory.stop()
                assert control.inventory.request() is False
            assert reads == {"home": 1, "office": 1}
        finally:
            released.set()
        running.result(timeout=5)

    expected_reads = 1 if stopping else 2
    assert reads == {"home": expected_reads, "office": expected_reads}
    assert control.inventory.snapshot().refreshing is False
    assert build(control)["services"][0]["hosts"][0]["tunnels"]


@pytest.mark.parametrize("slow_stage", ["workspace_ssh", "image_check"])
def test_published_t3_port_is_ready_before_slow_inventory_work(
    config: Config, monkeypatch: pytest.MonkeyPatch, slow_stage: str
) -> None:
    data = config.model_dump()
    data["projects"]["scratch"]["tunnel_remote_ports"] = [8007]
    data["projects"]["codespace"]["tunnel_local_ports"] = {"42040@home": 50010}
    transport = FakeTransport()
    control = Runtime(Config.model_validate(data), transport=transport)  # type: ignore[arg-type]
    first = config.workspace_spec("scratch", "home", "a").to_workspace(
        "workspace-a", "sha256:current", status="running"
    )
    t3 = config.workspace_spec("codespace", "home", "b").to_workspace(
        "workspace-b", "sha256:current", status="running"
    )
    t3.published_ports.append(PublishedPort(target=8040, published=42040, host_ip="127.0.0.1"))
    started, released = Event(), Event()
    forward = transport.forward_tcp

    def wait_for_release() -> None:
        started.set()
        assert released.wait(5)

    def forward_tcp(host: str, destination: str, **kwargs: object) -> int:
        if slow_stage == "workspace_ssh" and destination == first.ssh_alias:
            wait_for_release()
        return forward(host, destination, **kwargs)

    def check_image(_client: object, _image: str) -> str:
        if slow_stage == "image_check":
            wait_for_release()
        return "sha256:current"

    monkeypatch.setattr(transport, "forward_tcp", forward_tcp)
    monkeypatch.setattr(container, "local_image_id", check_image)
    monkeypatch.setattr(
        workspaces, "list_workspaces", lambda _, host: [first, t3] if host == "home" else []
    )
    monkeypatch.setattr(services, "list_services", lambda *_: [])
    monkeypatch.setattr(ssh, "write_route", lambda _: None)

    assert control.inventory.request()
    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(run, control.inventory.refresh)
        try:
            assert started.wait(2)
            snapshot = control.inventory.snapshot()
            assert snapshot.refreshing
            home = snapshot.hosts["home"]
            assert isinstance(home, HostInventory)
            (tunnel,) = home.tunnels[t3.id]
            assert tunnel.target == 8040
            assert tunnel.local_port == 50010
        finally:
            released.set()
        running.result(timeout=5)

    home = control.inventory.snapshot().hosts["home"]
    assert isinstance(home, HostInventory)
    assert home.tunnels[first.id][0].target == 8007
    assert home.tunnels[t3.id][0].local_port == 50010
    assert home.image_checks


def test_dashboard_isolates_host_failure(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    control = Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]
    monkeypatch.setattr(
        workspaces,
        "list_workspaces",
        lambda _client, host: (
            [] if host == "home" else (_ for _ in ()).throw(TransportError("SSH down"))
        ),
    )
    monkeypatch.setattr(services, "list_services", lambda *_args: [])

    collect_inventory(control.inventory)
    dashboard = build(control)

    hosts = {host["id"]: host for host in dashboard["hosts"]}
    assert hosts["home"]["status"] == "online"
    assert hosts["office"]["status"] == "offline"
    assert hosts["office"]["error"] == "TransportError: SSH down"
    assert hosts["office"]["workspace_count"] is None
    assert {project["id"] for project in dashboard["projects"]} == set(config.projects)


@pytest.mark.parametrize("mapping_host", ["home", "office"])
def test_inventory_forwards_all_publications_and_unpublished_workspace_ports(
    config: Config, monkeypatch: pytest.MonkeyPatch, mapping_host: str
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
    data["project_defaults"]["tunnel_remote_ports"] = [8005, 8040, 8005]
    data["projects"]["codespace"]["hosts"].append("office")
    data["projects"]["codespace"]["tunnel_local_ports"] = {f"42040@{mapping_host}": 50010}
    data["services"]["support"]["container"]["ports"] = [
        {"target": 8080, "host_ip": "127.0.0.1", "published": 8110}
    ]
    transport = FakeTransport()
    control = Runtime(Config.model_validate(data), transport=transport)  # type: ignore[arg-type]
    monkeypatch.setattr(
        workspaces,
        "list_workspaces",
        lambda _client, host: [workspace] if host == "home" else [],
    )
    monkeypatch.setattr(
        services,
        "list_services",
        lambda _client, host: [service, stopped] if host == "home" else [],
    )
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: None)

    collect_inventory(control.inventory)
    dashboard = build(control)

    tunnels = dashboard["workspaces"][0]["tunnels"]
    assert [(t["target"], t["published"]) for t in tunnels] == [
        (22, 42022),
        (8040, 42040),
        (8005, None),
    ]
    fixed = 50010 if mapping_host == "home" else None
    assert [t["local_port"] for t in tunnels] == [49001, fixed or 49002, 49005]
    support = next(item for item in dashboard["services"] if item["id"] == "support")
    assert [(t["host_ip"], t["published"]) for t in support["hosts"][0]["tunnels"]] == [
        ("127.0.0.1", 43008),
        ("::1", 43008),
    ]
    assert transport.retained["home"] == ["workspace-id", "service-id"]
    assert len(transport.forwarded) == 5
    assert [item[2].get("local_port") for item in transport.forwarded] == [
        None,
        fixed,
        None,
        None,
        None,
    ]
    assert all(item[1] == "home" for item in transport.forwarded[:4])
    assert transport.forwarded[4][1] == workspace.ssh_alias
    assert transport.forwarded[4][2]["port"] == 8005


@pytest.mark.parametrize("second_workspace", [False, True])
def test_inventory_reports_ambiguous_fixed_publications(
    config: Config, monkeypatch: pytest.MonkeyPatch, second_workspace: bool
) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["tunnel_local_ports"] = {"42040@home": 50010}
    transport = FakeTransport()
    control = Runtime(Config.model_validate(data), transport=transport)  # type: ignore[arg-type]
    primary = config.workspace_spec("codespace", "home", "a").to_workspace(
        "workspace-a", "sha256:current", status="running"
    )
    primary.published_ports.append(PublishedPort(target=8040, published=42040, host_ip="127.0.0.1"))
    deployed = [primary]
    secondary = primary
    if second_workspace:
        secondary = config.workspace_spec("codespace", "home", "b").to_workspace(
            "workspace-b", "sha256:current", status="running"
        )
        deployed.append(secondary)
    secondary.published_ports.append(PublishedPort(target=8080, published=42040, host_ip="::1"))
    monkeypatch.setattr(
        workspaces, "list_workspaces", lambda _, host: deployed if host == "home" else []
    )
    monkeypatch.setattr(services, "list_services", lambda *_: [])
    monkeypatch.setattr(ssh, "write_route", lambda _: None)

    collect_inventory(control.inventory)

    assert not transport.forwarded
    tunnels = [
        tunnel for workspace in build(control)["workspaces"] for tunnel in workspace["tunnels"]
    ]
    assert len(tunnels) == 2
    for tunnel in tunnels:
        assert tunnel["local_port"] is None
        assert "42040@home matches multiple TCP publications" in tunnel["error"]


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
    control = Runtime(config, transport=transport)  # type: ignore[arg-type]
    forward = transport.forward_tcp

    def fail_one(host: str, destination: str, **kwargs: object) -> int:
        if kwargs["port"] == 43008:
            raise TransportError("SSH forwarding failed")
        return forward(host, destination, **kwargs)

    monkeypatch.setattr(transport, "forward_tcp", fail_one)
    monkeypatch.setattr(workspaces, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(
        services,
        "list_services",
        lambda _client, host: [service] if host == "home" else [],
    )

    collect_inventory(control.inventory)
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
    control = Runtime(config, transport=transport)  # type: ignore[arg-type]
    monkeypatch.setattr(workspaces, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(
        services,
        "list_services",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("inspect failed")),
    )

    assert all(
        isinstance(item, HostFailure) for item in collect_inventory(control.inventory).values()
    )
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
    control = Runtime(Config.model_validate(data), transport=FakeTransport())  # type: ignore[arg-type]
    monkeypatch.setattr(
        workspaces,
        "list_workspaces",
        lambda _client, host: [workspace] if host == "home" else [],
    )
    monkeypatch.setattr(
        services,
        "list_services",
        lambda _client, host: [service] if host == "home" else [],
    )
    written = []
    monkeypatch.setattr(ssh, "write_route", written.append)

    collect_inventory(control.inventory)
    dashboard = build(control)
    assert written == [workspace]

    deployed_workspaces = {
        (item["project"], item["workspace"], item["host"]): item for item in dashboard["workspaces"]
    }
    projects = {item["id"]: item for item in dashboard["projects"]}
    configured_services = {item["id"]: item for item in dashboard["services"]}
    deployed = deployed_workspaces[("codespace", "debug", "home")]
    assert deployed["vscode_url"] == (
        "vscode://vscode-remote/ssh-remote+space-codespace-debug-home/workspace/codespace"
    )
    assert {"trae_url", "trae_cn_url"}.isdisjoint(deployed)
    assert deployed["source"]
    assert projects["codespace"]["source"] == []
    support_host = configured_services["support"]["hosts"][0]
    assert support_host["desired_image"] == "support:desired"
    assert support_host["tunnels"] == []
    assert support_host["container"] == service
    assert configured_services["vllm"]["hosts"][0]["container"] is None


@pytest.mark.parametrize("error", [KeyError("codespace.image"), RuntimeError("invalid metadata")])
def test_inventory_errors_are_not_classified_as_offline(
    config: Config, error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]

    def inventory(_client: object, host: str) -> list[object]:
        if host == "office":
            raise error
        return []

    monkeypatch.setattr(workspaces, "list_workspaces", inventory)
    monkeypatch.setattr(services, "list_services", lambda *_args: [])

    inventories = collect_inventory(control.inventory)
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
    control = Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]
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
        workspaces,
        "list_workspaces",
        lambda _client, host: [running, duplicate] if host == "home" else [stopped],
    )
    monkeypatch.setattr(
        container,
        "local_image_id",
        lambda _client, image: (reads.append(image), "sha256:latest")[-1],
    )
    monkeypatch.setattr(
        container,
        "pull_image",
        lambda *_args: pytest.fail("image check must not pull images"),
    )
    monkeypatch.setattr(services, "list_services", lambda *_args: [])
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: None)

    inventories = collect_inventory(control.inventory)

    assert reads == [running.image]
    home = inventories["home"]
    assert isinstance(home, HostInventory)
    check = next(iter(home.image_checks.values()))
    assert check.latest_image_id == "sha256:latest"
    assert check.error is None


def test_inventory_records_local_image_lookup_failure(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    control = Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]
    running = config.workspace_spec("codespace", "home", "debug").to_workspace(
        "running-id", "sha256:current", status="running"
    )
    monkeypatch.setattr(
        workspaces,
        "list_workspaces",
        lambda _client, host: [running] if host == "home" else [],
    )
    monkeypatch.setattr(
        container,
        "local_image_id",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("image not found")),
    )
    monkeypatch.setattr(services, "list_services", lambda *_args: [])
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: None)

    inventories = collect_inventory(control.inventory)

    home = inventories["home"]
    assert isinstance(home, HostInventory)
    check = next(iter(home.image_checks.values()))
    assert check.latest_image_id is None
    assert check.error == "RuntimeError: image not found"
