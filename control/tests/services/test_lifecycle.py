"""Tests for Service reconcile and removal."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets are opened.

from types import SimpleNamespace

import pytest

from control.config import Config
from control.host import container, host
from control.host.host import HostDataPaths
from control.host.ssh import SSHRoute
from control.host.transport import PodmanTransport
from control.resources import Resource, ResourceConflict, ResourceNotFound
from control.runtime import Runtime


class FakeTransport:
    forward_published_port = PodmanTransport.forward_published_port
    client_value = SimpleNamespace(secrets=SimpleNamespace(exists=lambda _name: True))

    def __init__(self) -> None:
        self.tcp_forwards: list[tuple[str, str, dict[str, object]]] = []
        self.closed_tcp: list[tuple[str, str]] = []

    def client(self, _host: str) -> object:
        return self.client_value

    def ssh_route(self, host: str) -> SSHRoute:
        return SSHRoute(host=host)

    def forward_tcp(self, host: str, destination: str, **kwargs: object) -> int:
        self.tcp_forwards.append((host, destination, kwargs))
        return 49123

    def close_forwards(self, host: str, connection_id: str) -> None:
        self.closed_tcp.append((host, connection_id))


@pytest.fixture
def manager(config: Config) -> Runtime:
    return Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]


def apply_service(runtime: Runtime, resource: Resource) -> None:
    spec = runtime.config.service_spec(resource.name, resource.host)
    with runtime.operations.run(resource) as stage:
        runtime.services.apply(spec, stage)


def test_apply_replaces_container_and_resolves_data_placeholder(
    manager: Runtime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = manager.config.model_dump()
    data["services"]["vllm"]["tunnel_remote_ports"] = [8080]
    data["services"]["vllm"]["container"]["ports"] = [{"target": 8008, "host_ip": "127.0.0.1"}]
    data["services"]["vllm"]["container"]["volumes"] = [
        "${RESOURCE_DATA}/models:/model-data",
        "${RESOURCE_DATA}/requests:/data/asr",
    ]
    manager.config = Config.model_validate(data)
    events: list[object] = []
    running = SimpleNamespace(id="old-container")
    captured: dict[str, object] = {}
    manager.operations.reserve(Resource("office", "vllm"))
    monkeypatch.setattr(container, "pull_image", lambda *_args: events.append("pull"))
    monkeypatch.setattr(
        host,
        "remote_data_paths",
        lambda _route: HostDataPaths("/home/x/codespace"),
    )
    monkeypatch.setattr(
        host,
        "prepare_directories",
        lambda _route, paths: events.append(paths),
    )
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        container,
        "remove_container",
        lambda _running: events.append("remove"),
    )
    monkeypatch.setattr(
        container,
        "create_container",
        lambda *_args, **kwargs: (
            captured.update(kwargs),
            SimpleNamespace(
                id="new-container",
                attrs={
                    "NetworkSettings": {
                        "Ports": {"8008/tcp": [{"HostIp": "127.0.0.1", "HostPort": "42345"}]}
                    }
                },
            ),
        )[-1],
    )

    apply_service(manager, Resource("office", "vllm"))

    assert events == [
        "pull",
        [
            "/home/x/codespace/services/vllm",
            "/home/x/codespace/services/vllm/models",
            "/home/x/codespace/services/vllm/requests",
        ],
        "remove",
    ]
    assert captured["name"] == "codespace-service-vllm"
    runtime_spec = captured["spec"]
    assert runtime_spec.volumes[0].model_dump() == {  # type: ignore[union-attr]
        "type": "bind",
        "source": "/home/x/codespace/services/vllm/models",
        "target": "/model-data",
        "read_only": False,
    }
    assert runtime_spec.restart == "unless-stopped"  # type: ignore[union-attr]
    assert runtime_spec.ports[0].target == 8008  # type: ignore[union-attr]
    assert captured["random_tcp_ports"] == [8080]
    assert manager.hosts.transport.closed_tcp == [("office", "old-container")]
    assert manager.hosts.transport.tcp_forwards == []
    assert manager.operations.list() == []


def test_apply_failure_is_retained(manager: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    manager.operations.reserve(Resource("home", "support"))
    monkeypatch.setattr(
        container,
        "find_container",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Podman unavailable")),
    )

    apply_service(manager, Resource("home", "support"))

    failed = manager.operations.list()[0]
    assert failed.kind == "service"
    assert failed.status == "failed"
    assert failed.error == "RuntimeError: Podman unavailable"


@pytest.mark.parametrize("dependency", ["network", "secret"])
def test_apply_checks_dependencies_before_replacing_container(
    manager: Runtime, monkeypatch: pytest.MonkeyPatch, dependency: str
) -> None:
    data = manager.config.model_dump()
    if dependency == "network":
        data["services"]["support"]["container"]["networks"] = ["missing"]
    else:
        data["services"]["support"]["container"]["secrets"] = [{"source": "missing"}]
    manager.config = Config.model_validate(data)
    manager.hosts.transport.client_value = SimpleNamespace(  # type: ignore[attr-defined]
        secrets=SimpleNamespace(exists=lambda _name: False),
        networks=SimpleNamespace(exists=lambda _name: False),
    )
    events: list[str] = []
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: object())
    for name in ("pull_image", "remove_container", "create_container"):
        monkeypatch.setattr(container, name, lambda *_args, **_kwargs: events.append("mutation"))
    monkeypatch.setattr(host, "prepare_directories", lambda *_args: events.append("mutation"))
    monkeypatch.setattr(
        host, "remote_data_paths", lambda _route: HostDataPaths("/home/x/codespace")
    )
    resource = Resource("home", "support")
    manager.operations.reserve(resource)

    apply_service(manager, resource)

    assert events == []
    assert f"{dependency} 'missing'" in (manager.operations.list()[0].error or "")


def test_remove_can_purge_service_data(
    manager: Runtime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    monkeypatch.setattr(
        container,
        "find_container",
        lambda *_args, **_kwargs: SimpleNamespace(id="removed"),
    )
    monkeypatch.setattr(
        container,
        "remove_container",
        lambda _running: events.append("container"),
    )
    monkeypatch.setattr(
        host,
        "remote_data_paths",
        lambda _route: HostDataPaths("/home/x/codespace"),
    )
    monkeypatch.setattr(
        container,
        "remove_data_directory",
        lambda *_args: events.append("data"),
    )

    assert (
        manager.services.remove(manager.config.service_spec("support", "home"), purge=True) is True
    )
    assert events == ["container", "data"]
    assert manager.hosts.transport.closed_tcp == [("home", "removed")]


def test_tunnel_uses_actual_binding_without_desired_state_restrictions(
    manager: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = manager.config.model_dump()
    data["services"]["support"]["container"]["ports"] = [{"target": 8040, "host_ip": "127.0.0.1"}]
    manager.config = Config.model_validate(data)
    running = SimpleNamespace(
        id="deployed-container",
        labels=manager.config.service_spec("support", "home").labels(),
        attrs={
            "State": {"Status": "running"},
            "NetworkSettings": {
                "Ports": {"8040/tcp": [{"HostIp": "0.0.0.0", "HostPort": "42345"}]}
            },
        },
    )
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    assert manager.access.open_tunnel(Resource("home", "support"), 8040) == 49123
    assert manager.hosts.transport.tcp_forwards[0][2]["remote_host"] == "127.0.0.1"


@pytest.mark.parametrize(
    ("status", "error"), [("exited", "is not running"), ("running", "does not publish TCP")]
)
def test_tunnel_rejects_unavailable_service_publication(
    manager: Runtime, monkeypatch: pytest.MonkeyPatch, status: str, error: str
) -> None:
    running = SimpleNamespace(
        id="deployed-container",
        labels=manager.config.service_spec("support", "home").labels(),
        attrs={"State": {"Status": status}, "NetworkSettings": {"Ports": {}}},
    )
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)

    with pytest.raises((ResourceConflict, ResourceNotFound), match=error):
        manager.access.open_tunnel(Resource("home", "support"), 8008)
    assert manager.hosts.transport.tcp_forwards == []  # type: ignore[attr-defined]
