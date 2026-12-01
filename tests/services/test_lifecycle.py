"""Tests for Service reconcile and removal."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets are opened.

from types import SimpleNamespace

import pytest

from codespace import control as lifecycle
from codespace.config import Config
from codespace.control import ControlPlane
from codespace.resources import Resource
from codespace.runtime.host import HostDataPaths
from codespace.runtime.transport import PodmanTransport, SSHRoute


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

    def close_tcp(self, host: str, connection_id: str) -> None:
        self.closed_tcp.append((host, connection_id))


@pytest.fixture
def manager(config: Config) -> ControlPlane:
    return ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]


def test_apply_replaces_container_and_resolves_data_placeholder(
    manager: ControlPlane,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = manager.config.model_dump()
    data["services"]["vllm"]["tunnel_ports"] = [8080]
    data["services"]["vllm"]["container"]["ports"] = [{"target": 8008, "host_ip": "127.0.0.1"}]
    data["services"]["vllm"]["container"]["volumes"] = [
        "${RESOURCE_DATA}/models:/model-data",
        "${RESOURCE_DATA}/requests:/data/asr",
    ]
    manager.config = Config.model_validate(data)
    events: list[object] = []
    running = SimpleNamespace(id="old-container")
    captured: dict[str, object] = {}
    manager.queue(Resource("office", "vllm"))
    monkeypatch.setattr(lifecycle.container, "pull_image", lambda *_args: events.append("pull"))
    monkeypatch.setattr(
        lifecycle.host,
        "remote_data_paths",
        lambda _route: HostDataPaths("/home/x/codespace"),
    )
    monkeypatch.setattr(
        lifecycle.host,
        "prepare_directories",
        lambda _route, paths: events.append(paths),
    )
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        lifecycle.container,
        "remove_container",
        lambda _running: events.append("remove"),
    )
    monkeypatch.setattr(
        lifecycle.container,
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

    manager.deploy(Resource("office", "vllm"))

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
    assert runtime_spec.volumes[0].mount() == {  # type: ignore[union-attr]
        "type": "bind",
        "source": "/home/x/codespace/services/vllm/models",
        "target": "/model-data",
        "read_only": False,
    }
    assert runtime_spec.restart == "unless-stopped"  # type: ignore[union-attr]
    assert runtime_spec.ports[0].target == 8008  # type: ignore[union-attr]
    assert captured["random_tcp_ports"] == [8080]
    assert manager.transport.closed_tcp == [("office", "old-container")]
    assert manager.transport.tcp_forwards[0][2]["connection_id"] == "new-container"
    assert manager.operations.list() == []


def test_apply_failure_is_retained(manager: ControlPlane, monkeypatch: pytest.MonkeyPatch) -> None:
    manager.queue(Resource("home", "support"))
    monkeypatch.setattr(
        lifecycle.container,
        "find_container",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Podman unavailable")),
    )

    manager.deploy(Resource("home", "support"))

    failed = manager.operations.list()[0]
    assert failed.kind == "service"
    assert failed.status == "failed"
    assert failed.error == "RuntimeError: Podman unavailable"


def test_apply_checks_secrets_before_any_mutation(
    manager: ControlPlane, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = manager.config.model_dump()
    data["services"]["support"]["container"]["secrets"] = [{"source": "missing"}]
    manager.config = Config.model_validate(data)
    manager.transport.client_value = SimpleNamespace(  # type: ignore[attr-defined]
        secrets=SimpleNamespace(exists=lambda _name: False)
    )
    events: list[str] = []
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: object())
    for name in ("pull_image", "remove_container", "create_container"):
        monkeypatch.setattr(
            lifecycle.container, name, lambda *_args, **_kwargs: events.append("mutation")
        )
    monkeypatch.setattr(
        lifecycle.host, "prepare_directories", lambda *_args: events.append("mutation")
    )
    monkeypatch.setattr(
        lifecycle.host, "remote_data_paths", lambda _route: HostDataPaths("/home/x/codespace")
    )
    resource = Resource("home", "support")
    manager.queue(resource)

    manager.deploy(resource)

    assert events == []
    assert "secret 'missing'" in (manager.operations.list()[0].error or "")


def test_remove_can_purge_service_data(
    manager: ControlPlane,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []
    monkeypatch.setattr(
        lifecycle.container,
        "find_container",
        lambda *_args, **_kwargs: SimpleNamespace(id="removed"),
    )
    monkeypatch.setattr(
        lifecycle.container,
        "remove_container",
        lambda _running: events.append("container"),
    )
    monkeypatch.setattr(
        lifecycle.host,
        "remote_data_paths",
        lambda _route: HostDataPaths("/home/x/codespace"),
    )
    monkeypatch.setattr(
        lifecycle.container,
        "remove_data_directory",
        lambda *_args: events.append("data"),
    )

    assert manager.remove(Resource("home", "support"), purge=True) is True
    assert events == ["container", "data"]
    assert manager.transport.closed_tcp == [("home", "removed")]


@pytest.mark.parametrize("published", ["implicit", None, 8110])
def test_tunnel_uses_deployed_publication(
    manager: ControlPlane, monkeypatch: pytest.MonkeyPatch, published: str | int | None
) -> None:
    data = manager.config.model_dump()
    if published != "implicit":
        data["services"]["support"]["container"]["ports"] = [
            {"target": 8080, "published": published, "host_ip": "127.0.0.1"}
        ]
    manager.config = Config.model_validate(data)
    fixed_port = published if isinstance(published, int) else None
    host_port = fixed_port or 42345
    running = SimpleNamespace(
        id="deployed-container",
        labels=manager.config.service_spec("support", "home").labels(),
        attrs={
            "State": {"Status": "running"},
            "NetworkSettings": {
                "Ports": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(host_port)}]}
            },
        },
    )
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)

    assert manager.open_tunnel(Resource("home", "support"), 8080) == 49123
    assert manager.transport.tcp_forwards == [  # type: ignore[attr-defined]
        (
            "home",
            "home",
            {
                "port": host_port,
                "remote_host": "127.0.0.1",
                "options": [],
                "connection_id": "deployed-container",
            },
        )
    ]


def test_tunnel_uses_actual_binding_without_desired_state_restrictions(
    manager: ControlPlane, monkeypatch: pytest.MonkeyPatch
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
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    assert manager.open_tunnel(Resource("home", "support"), 8040) == 49123
    assert manager.transport.tcp_forwards[0][2]["remote_host"] == "127.0.0.1"


@pytest.mark.parametrize(
    ("status", "error"), [("exited", "is not running"), ("running", "does not publish TCP")]
)
def test_tunnel_rejects_unavailable_service_publication(
    manager: ControlPlane, monkeypatch: pytest.MonkeyPatch, status: str, error: str
) -> None:
    running = SimpleNamespace(
        id="deployed-container",
        labels=manager.config.service_spec("support", "home").labels(),
        attrs={"State": {"Status": status}, "NetworkSettings": {"Ports": {}}},
    )
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)

    with pytest.raises((lifecycle.ResourceConflict, lifecycle.ResourceNotFound), match=error):
        manager.open_tunnel(Resource("home", "support"), 8008)
    assert manager.transport.tcp_forwards == []  # type: ignore[attr-defined]
