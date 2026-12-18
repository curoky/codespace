"""Tests for Workspace lifecycle orchestration."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest
from pydantic import SecretStr

from control import credentials
from control import workspaces as inventory
from control.config import Config
from control.host import container
from control.host import host as host_runtime
from control.host.host import HostDataPaths
from control.host.spec import PublishedPort
from control.host.ssh import SSHRoute
from control.host.transport import PodmanTransport
from control.resources import Resource, ResourceConflict, ResourceNotFound
from control.runtime import Runtime
from control.workspaces import (
    GitProvider,
    ProviderSource,
    RepoGitState,
    WorkspaceSpec,
    agent,
    bootstrap,
    lifecycle,
    provider,
    ssh,
)
from control.workspaces.agent import WorkspaceAgentClient

_PATHS = HostDataPaths("/home/x/codespace")


def deployed_container(
    spec: WorkspaceSpec, *, container_id: str = "container-id", status: str = "running"
) -> SimpleNamespace:
    return SimpleNamespace(
        id=container_id,
        name=spec.container_name,
        labels=spec.labels(),
        attrs={
            "State": {"Status": status},
            "Image": "sha256:current",
            "Mounts": [{"Source": "/deployed/control", "Destination": "/run/codespace-control"}],
        },
    )


class FakeTransport:
    forward_published_port = PodmanTransport.forward_published_port

    def __init__(self) -> None:
        self.client_value = SimpleNamespace(secrets=SimpleNamespace(exists=lambda _name: True))
        self.socket_forwards: list[tuple[str, str, str]] = []
        self.tcp_forwards: list[tuple[str, str, dict[str, object]]] = []
        self.closed_tcp: list[tuple[str, str]] = []

    def client(self, _host: str) -> object:
        return self.client_value

    def ssh_route(self, host: str) -> SSHRoute:
        return SSHRoute(host=host)

    def forward_socket(self, host: str, remote: str, *, connection_id: str) -> Path:
        self.socket_forwards.append((host, remote, connection_id))
        return Path(f"/tmp/{host}-agent.sock")

    def forward_tcp(
        self,
        host: str,
        destination: str,
        *,
        workspace_options: Callable[[SSHRoute], list[str]] | None = None,
        **kwargs: object,
    ) -> int:
        kwargs["options"] = workspace_options(self.ssh_route(host)) if workspace_options else []
        self.tcp_forwards.append((host, destination, kwargs))
        local_port = kwargs.get("local_port")
        return local_port if isinstance(local_port, int) else 49123

    def close_forwards(self, host: str, destination: str) -> None:
        self.closed_tcp.append((host, destination))


class FakeAgent:
    def __init__(self, resolve_socket: Callable[[], Path]) -> None:
        resolve_socket()

    def wait_for(
        self,
        state: Literal["awaiting-provider", "ready"],
        *,
        timeout: float,
    ) -> agent.AgentStatus:
        del timeout
        if state == "awaiting-provider":
            return agent.ProviderStatus(state="awaiting-provider", public_key="PUBLIC", error=None)
        return agent.BootstrapStatus(state="ready", public_key=None, error=None)

    def git_state(self) -> RepoGitState:
        return RepoGitState(unpushed=False, uncommitted=True, detail=[" M file"])

    def authorize_provider(self) -> None:
        pass

    def t3_pairing(self) -> SecretStr:
        return SecretStr("one-time-token")


@pytest.fixture
def manager(config: Config, monkeypatch: pytest.MonkeyPatch) -> Runtime:
    monkeypatch.setattr(agent, "WorkspaceAgentClient", FakeAgent)
    monkeypatch.setattr(host_runtime, "remote_data_paths", lambda _route: _PATHS)
    monkeypatch.setattr(container, "exec_stdout", lambda *_args, **_kwargs: b"PUBLIC")
    monkeypatch.setattr(ssh, "write_host_key", lambda _workspace, _key: None)
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: None)
    monkeypatch.setattr(ssh, "remove_route", lambda _workspace: None)
    monkeypatch.setattr(credentials, "load_tokens", lambda: {"github": "token", "gitlab": "token"})
    control = Runtime(config, transport=FakeTransport())  # type: ignore[arg-type]
    return control


def deploy(
    runtime: Runtime, resource: Resource, *, mode: Literal["create", "rebuild"] = "create"
) -> None:
    assert resource.project is not None
    spec = runtime.config.workspace_spec(resource.project, resource.host, resource.name)
    with runtime.operations.run(resource) as stage:
        runtime.workspaces.deploy(spec, stage, mode=mode)


def test_t3_pairing_uses_actual_publication_through_host_ssh(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = config.model_dump()
    data["projects"]["scratch"]["tunnel_local_ports"] = {"49160@home": 50030}
    manager = Runtime(Config.model_validate(data), transport=manager.hosts.transport)
    running = deployed_container(config.workspace_spec("scratch", "home", "debug"))
    running.attrs["NetworkSettings"] = {
        "Ports": {"8040/tcp": [{"HostIp": "192.0.2.42", "HostPort": "49160"}]}
    }
    monkeypatch.setattr(container, "find_container", lambda *_a, **_kw: running)
    monkeypatch.setattr(
        inventory, "list_workspaces", lambda *_: [inventory.read_workspace(running, "home")]
    )
    monkeypatch.setattr(
        host_runtime,
        "read_environment",
        lambda *_a, **_kw: pytest.fail("app connections must not read Host IP environment"),
    )
    resource = Resource("home", "debug", "scratch")
    manager.operations.reserve(resource)
    with manager.operations.run(resource, reraise=True) as stage:
        pairing = manager.access.pair_t3(resource, stage)

    assert (pairing.address, pairing.port) == ("127.0.0.1", 50030)
    assert manager.hosts.transport.tcp_forwards == [
        (
            "home",
            "home",
            {
                "port": 49160,
                "local_port": 50030,
                "remote_host": "192.0.2.42",
                "options": [],
                "connection_id": "container-id",
            },
        )
    ]
    assert pairing.credential.get_secret_value() == "one-time-token"
    assert pairing.credential.get_secret_value() not in repr(pairing)
    assert manager.hosts.transport.socket_forwards == [
        ("home", "/deployed/control/agent.sock", "container-id")
    ]
    assert manager.operations.list() == []


@pytest.mark.parametrize(
    ("bindings", "status"),
    [
        ([], "running"),
        (
            [{"HostIp": "192.0.2.42", "HostPort": "49160"}] * 2,
            "running",
        ),
        ([], "exited"),
    ],
)
def test_t3_pairing_rejects_unavailable_publication_before_requesting_credential(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    bindings: list[dict[str, str]],
    status: str,
) -> None:
    running = deployed_container(config.workspace_spec("scratch", "home", "debug"), status=status)
    running.attrs["NetworkSettings"] = {"Ports": {"8040/tcp": bindings}}
    monkeypatch.setattr(container, "find_container", lambda *_a, **_kw: running)
    resource = Resource("home", "debug", "scratch")
    manager.operations.reserve(resource)
    with pytest.raises(ResourceConflict), manager.operations.run(resource, reraise=True) as stage:
        manager.access.pair_t3(resource, stage)
    assert manager.hosts.transport.socket_forwards == []
    assert manager.operations.list()[0].status == "failed"


def test_container_name_collision_fails_before_creation(
    manager: Runtime, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = config.workspace_spec("scratch", "home", "a-b")
    existing = spec.to_workspace("existing", "sha256:current", status="running").model_copy(
        update={"project": "scratch-a", "workspace": "b"}
    )
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [existing])
    manager.operations.reserve(Resource("home", "a-b", "scratch"))
    deploy(manager, Resource("home", "a-b", "scratch"))
    failed = manager.operations.list()[0]
    assert failed.status == "failed"
    assert "container name collision" in (failed.error or "")


@pytest.mark.parametrize(
    ("project", "invalid_status"),
    [("codespace", False), ("scratch", False), ("personal", False), ("codespace", True)],
)
def test_create_handles_source_bootstrap_and_agent_protocol_failure(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    project: str,
    invalid_status: bool,
) -> None:
    if project == "scratch":
        data = manager.config.model_dump()
        data["project_defaults"]["container"]["secrets"] = []
        manager.config = Config.model_validate(data)
    host = next(iter(config.projects[project].hosts))
    spec = manager.config.workspace_spec(project, host, "debug")
    manager.operations.reserve(Resource(host, "debug", project))
    events: list[str] = []
    directories: list[str] = []
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {"HTTP_PROXY": "proxy"})
    monkeypatch.setattr(
        host_runtime,
        "prepare_directories",
        lambda _route, paths: (directories.extend(paths), events.append("paths")),
    )
    monkeypatch.setattr(
        FakeAgent,
        "authorize_provider",
        lambda *_args: events.append("ready"),
    )
    monkeypatch.setattr(container, "pull_image", lambda *_args: events.append("pull"))
    monkeypatch.setattr(
        container,
        "create_container",
        lambda *_args, **_kwargs: (
            events.append("create"),
            deployed_container(spec),
        )[-1],
    )
    monkeypatch.setattr(provider, "register", lambda *_args: events.append("register"))
    monkeypatch.setattr(
        container,
        "exec_stdout",
        lambda actual, _command, *, user: (
            events.append(f"read-key:{actual.id}:{user}"),
            b"PUBLIC",
        )[1],
    )
    monkeypatch.setattr(ssh, "write_host_key", lambda _workspace, key: events.append(key.decode()))
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: events.append("route"))
    if invalid_status:
        client = WorkspaceAgentClient(lambda: Path("/tmp/agent.sock"))
        monkeypatch.setattr(client, "_request", lambda *_args: {})
        monkeypatch.setattr(agent, "WorkspaceAgentClient", lambda _path: client)

    deploy(manager, Resource(host, "debug", project))

    root = _PATHS.workspace(project, "debug")
    assert directories == [
        root,
        f"{root}/workspace",
        f"{root}/control",
        f"{root}/cache/.vscode-server/cli",
    ]
    if invalid_status:
        assert events == ["pull", "paths", "create"]
        failed = manager.operations.list()[0]
        assert failed.status == "failed"
        assert "invalid status" in failed.error
        return
    assert events == [
        "pull",
        "paths",
        "create",
        *(
            ["register", "ready"]
            if any(isinstance(source, ProviderSource) for source in spec.source)
            else []
        ),
        "read-key:container-id:0",
        "PUBLIC",
        "route",
    ]
    assert manager.operations.list() == []


def test_deploy_uses_configured_mounts_alongside_host_volumes(
    manager: Runtime, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = config.model_dump()
    volumes = data["project_defaults"]["container"]["volumes"]
    volumes.append(
        {
            "type": "bind",
            "source": "${RESOURCE_DATA}/cache/build",
            "target": "/build-cache",
        }
    )
    data["hosts"]["home"]["container"] = {"volumes": ["/host/file:/opt/file:ro"]}
    manager.config = Config.model_validate(data)
    actual = deployed_container(manager.config.workspace_spec("scratch", "home", "debug"))
    directories: list[str] = []
    captured: dict[str, object] = {}
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(container, "pull_image", lambda *_args: None)
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {})
    monkeypatch.setattr(
        host_runtime, "prepare_directories", lambda _route, paths: directories.extend(paths)
    )
    monkeypatch.setattr(
        container,
        "create_container",
        lambda *_args, **kwargs: (
            captured.update(kwargs),
            actual,
        )[-1],
    )

    manager.operations.reserve(Resource("home", "debug", "scratch"))
    deploy(manager, Resource("home", "debug", "scratch"))

    root = _PATHS.workspace("scratch", "debug")
    assert manager.operations.list() == []
    assert f"{root}/control" in directories
    assert f"{root}/cache/build" in directories
    assert "/host/file" not in directories
    resolved = {  # type: ignore[union-attr]
        volume.target: volume for volume in captured["spec"].volumes
    }
    assert resolved["/build-cache"].source == f"{root}/cache/build"
    assert resolved["/opt/file"].source == "/host/file"
    assert manager.hosts.transport.socket_forwards == [  # type: ignore[attr-defined]
        ("home", "/deployed/control/agent.sock", "container-id")
    ]


def test_rebuild_pulls_latest_image_before_replacing_container(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = config.workspace_spec("codespace", "home", "debug")
    running = deployed_container(spec, container_id="old-container")
    events: list[object] = []
    created = SimpleNamespace(id="new-container", attrs={"Image": "sha256:latest"})

    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        host_runtime,
        "read_environment",
        lambda *_args: (events.append("environment"), {"HTTP_PROXY": "proxy"})[-1],
    )
    monkeypatch.setattr(
        container,
        "pull_image",
        lambda _client, image, platform, policy: events.append(("pull", image, platform, policy)),
    )
    monkeypatch.setattr(
        host_runtime,
        "prepare_directories",
        lambda _route, _paths: events.append("paths"),
    )
    monkeypatch.setattr(
        container,
        "remove_container",
        lambda actual: events.append(("remove", actual.id)),
    )
    monkeypatch.setattr(ssh, "remove_route", lambda _workspace: events.append("remove-route"))
    monkeypatch.setattr(
        container,
        "create_container",
        lambda _client, *, spec, **_kwargs: (
            events.append(("create", spec.image, {"HTTP_PROXY": spec.environment["HTTP_PROXY"]})),
            created,
        )[-1],
    )
    monkeypatch.setattr(
        lifecycle,
        "authorize_checkout",
        lambda actual_spec, actual, _transport, credentials, _stage: events.append(
            ("bootstrap", actual_spec.image, actual.id, credentials)
        ),
    )

    manager.operations.reserve(Resource("home", "debug", "codespace"))
    deploy(manager, Resource("home", "debug", "codespace"), mode="rebuild")

    assert events == [
        "environment",
        ("pull", spec.image, spec.platform, "always"),
        "paths",
        ("remove", "old-container"),
        "remove-route",
        ("create", spec.image, {"HTTP_PROXY": "proxy"}),
        ("bootstrap", spec.image, "new-container", [(spec.source[0], "token")]),
    ]
    assert manager.hosts.transport.closed_tcp == [  # type: ignore[attr-defined]
        ("home", "old-container")
    ]
    assert manager.operations.list() == []


def test_provider_bootstrap_requires_credentials(config: Config) -> None:
    spec = config.workspace_spec("codespace", "home", "debug")

    with pytest.raises(RuntimeError, match="provider credentials are required"):
        bootstrap.authorize_checkout(
            spec,
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            [],
            lambda _stage: None,
        )


def test_provider_bootstrap_registers_key_for_every_repository(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["source"].append(
        {"type": "gitlab", "repository": "group/service-api"}
    )
    spec = Config.model_validate(data).workspace_spec("codespace", "home", "debug")
    registrations: list[tuple[object, ...]] = []
    stages: list[str] = []
    monkeypatch.setattr(provider, "register", lambda *args: registrations.append(args))

    bootstrap.authorize_checkout(
        spec,
        deployed_container(spec),  # type: ignore[arg-type]
        manager.hosts.transport,  # type: ignore[arg-type]
        [
            (spec.source[0], "github-token"),  # type: ignore[list-item]
            (spec.source[1], "gitlab-token"),  # type: ignore[list-item]
        ],
        stages.append,
    )

    assert registrations == [
        (
            "github",
            "github-token",
            "curoky/codespace",
            "space:codespace/debug@home",
            "PUBLIC",
        ),
        (
            "gitlab",
            "gitlab-token",
            "group/service-api",
            "space:codespace/debug@home",
            "PUBLIC",
        ),
    ]
    assert "registering deploy keys" in stages


@pytest.mark.parametrize("rebuild", [False, True])
@pytest.mark.parametrize("invalid", ["network", "secret", "secret-target", "runtime-spec"])
def test_preflight_failure_keeps_workspace_and_files_untouched(
    manager: Runtime,
    monkeypatch: pytest.MonkeyPatch,
    rebuild: bool,
    invalid: str,
) -> None:
    data = manager.config.model_dump()
    if invalid == "secret-target":
        data["projects"]["scratch"]["encrypted"] = True
        manager.config = Config.model_validate(data)
    spec = manager.config.workspace_spec("scratch", "home", "debug")
    running = deployed_container(spec, container_id="old-container")
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {})
    if invalid in {"network", "secret"}:
        data["projects"]["scratch"]["container"] = (
            {"networks": ["missing"]}
            if invalid == "network"
            else {
                "secrets": [
                    {"source": inventory.WORKSPACE_KEY_SECRET},
                    {"source": "missing"},
                ]
            }
        )
        manager.hosts.transport.client_value = SimpleNamespace(  # type: ignore[attr-defined]
            secrets=SimpleNamespace(exists=lambda name: name != "missing"),
            networks=SimpleNamespace(exists=lambda _name: False),
        )
        error = f"{invalid} 'missing'"
    elif invalid == "secret-target":
        data["projects"]["scratch"]["container"] = {
            "secrets": [{"source": inventory.WORKSPACE_KEY_SECRET, "target": "/run/wrong-target"}]
        }
        error = "encrypted Workspace requires Podman secret 'codespace_workspace_key'"
    else:
        data["projects"]["scratch"]["container"] = {
            "ports": [
                {"target": inventory.WORKSPACE_SSH_PORT, "published": 2222, "host_ip": "127.0.0.1"}
            ]
        }
        error = "is published more than once"
    manager.config = Config.model_validate(data)
    for name in ("pull_image", "remove_container", "create_container"):
        monkeypatch.setattr(
            container, name, lambda *_args, **_kwargs: pytest.fail("unexpected mutation")
        )
    monkeypatch.setattr(
        host_runtime, "prepare_directories", lambda *_args: pytest.fail("unexpected data write")
    )
    monkeypatch.setattr(ssh, "remove_route", lambda *_args: pytest.fail("unexpected route removal"))
    resource = Resource("home", "debug", "scratch")
    if rebuild:
        manager.operations.reserve(resource)
        deploy(manager, resource, mode="rebuild")
    else:
        manager.operations.reserve(resource)
        deploy(manager, resource)
    assert manager.hosts.transport.closed_tcp == []  # type: ignore[attr-defined]
    failed = manager.operations.list()[0]
    assert failed.status == "failed"
    assert error in (failed.error or "")


def test_rebuild_pull_failure_keeps_existing_container(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = config.workspace_spec("scratch", "home", "debug")
    running = deployed_container(spec, container_id="old-container")
    removals: list[object] = []
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {})
    monkeypatch.setattr(
        container,
        "pull_image",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("registry unavailable")),
    )
    monkeypatch.setattr(
        container,
        "remove_container",
        lambda actual: removals.append(actual),
    )

    manager.operations.reserve(Resource("home", "debug", "scratch"))
    deploy(manager, Resource("home", "debug", "scratch"), mode="rebuild")

    assert removals == []
    assert manager.hosts.transport.closed_tcp == []  # type: ignore[attr-defined]
    failed = manager.operations.list()[0]
    assert failed.status == "failed"
    assert "registry unavailable" in (failed.error or "")


@pytest.mark.parametrize(
    "changed",
    [
        {"source": []},
        {"encrypted": True},
    ],
)
def test_rebuild_rejects_workspace_data_contract_changes(
    config: Config,
    changed: dict[str, object],
) -> None:
    spec = config.workspace_spec("codespace", "home", "debug")
    actual = spec.to_workspace("container-id", "sha256:current", status="running")

    with pytest.raises(ResourceConflict, match="delete and recreate"):
        lifecycle.check_rebuild(actual, spec.model_copy(update=changed))


def test_deletion_check_returns_git_state_without_mutation(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = deployed_container(config.workspace_spec("codespace", "home", "debug"))
    mutations: list[str] = []
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(container, "remove_container", lambda *_args: mutations.append("remove"))
    monkeypatch.setattr(
        manager.workspaces,
        "provider_credentials",
        lambda _sources: pytest.fail("token must not be read"),
    )

    state = manager.workspaces.inspect_deletion(Resource("home", "debug", "codespace"))

    assert state.uncommitted is True
    assert mutations == []
    assert manager.hosts.transport.closed_tcp == []  # type: ignore[attr-defined]
    assert manager.hosts.transport.socket_forwards == [  # type: ignore[attr-defined]
        ("home", "/deployed/control/agent.sock", "container-id")
    ]


@pytest.mark.parametrize("project", ["codespace", "scratch"])
def test_delete_inspection_never_defaults_an_invalid_agent_response_to_clean(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    project: str,
) -> None:
    running = deployed_container(config.workspace_spec(project, "home", "debug"))
    requests: list[str] = []
    mutations: list[str] = []
    client = WorkspaceAgentClient(lambda: Path("/tmp/agent.sock"))
    monkeypatch.setattr(client, "_request", lambda _method, path: (requests.append(path), {})[-1])
    monkeypatch.setattr(agent, "WorkspaceAgentClient", lambda _path: client)
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(container, "remove_container", lambda *_args: mutations.append("remove"))
    monkeypatch.setattr(provider, "revoke", lambda *_args: mutations.append("revoke"))

    if project == "scratch":
        assert manager.workspaces.inspect_deletion(
            Resource("home", "debug", project)
        ).model_dump() == {
            "unpushed": False,
            "uncommitted": False,
            "detail": [],
        }
        assert requests == []
    else:
        with pytest.raises(agent.AgentError, match="invalid Git state"):
            manager.workspaces.inspect_deletion(Resource("home", "debug", project))
        assert requests == ["/git-state"]
    assert mutations == []


@pytest.mark.parametrize("revoke_fails", [False, True])
def test_purge_attempts_key_revocation_before_data_and_container(
    manager: Runtime,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    revoke_fails: bool,
) -> None:
    events: list[str] = []
    running = deployed_container(config.workspace_spec("codespace", "home", "debug"))

    def stop(*, ignore: bool) -> None:
        assert ignore
        events.append("stop")

    running.stop = stop
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)

    def revoke(*_args: object) -> None:
        events.append("revoke")
        if revoke_fails:
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(provider, "revoke", revoke)
    monkeypatch.setattr(
        container,
        "remove_data_directory",
        lambda *_args, **_kwargs: events.append("data"),
    )
    monkeypatch.setattr(
        container,
        "remove_container",
        lambda *_args: events.append("container"),
    )
    monkeypatch.setattr(ssh, "remove_route", lambda _workspace: events.append("route"))
    manager.workspaces.remove(Resource("home", "debug", "codespace"), purge=True)

    assert events == ["revoke", "stop", "data", "container", "route"]
    assert manager.hosts.transport.closed_tcp == [  # type: ignore[attr-defined]
        ("home", "container-id")
    ]


@pytest.mark.parametrize("revoke_fails", [False, True])
def test_delete_resolves_credentials_then_revokes_all_provider_keys(
    manager: Runtime, config: Config, monkeypatch: pytest.MonkeyPatch, revoke_fails: bool
) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["source"].append(
        {"type": "gitlab", "repository": "group/service-api"}
    )
    spec = Config.model_validate(data).workspace_spec("codespace", "home", "debug")
    running = deployed_container(spec)
    events: list[object] = []

    class RecordingTokens(dict[GitProvider, str]):
        def __getitem__(self, provider_name: GitProvider) -> str:
            events.append(f"resolve:{provider_name}")
            return super().__getitem__(provider_name)

    def revoke(provider_name: str, token: str, repository: str, title: str) -> None:
        events.append((provider_name, token, repository, title))
        if revoke_fails and provider_name == "github":
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        manager.workspaces, "_tokens", RecordingTokens(github="token", gitlab="token")
    )
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(provider, "revoke", revoke)
    monkeypatch.setattr(
        container, "remove_container", lambda _container: events.append("container")
    )

    manager.workspaces.remove(Resource("home", "debug", "codespace"), purge=False)

    assert events == [
        "resolve:github",
        "resolve:gitlab",
        ("github", "token", "curoky/codespace", "space:codespace/debug@home"),
        ("gitlab", "token", "group/service-api", "space:codespace/debug@home"),
        "container",
    ]


def test_stopped_workspace_requires_explicit_delete_without_inspection(
    manager: Runtime, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    mutations: list[str] = []
    running = deployed_container(
        config.workspace_spec("personal", "home", "debug"), status="exited"
    )
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(container, "remove_container", lambda *_args: mutations.append("container"))
    with pytest.raises(ResourceConflict, match="cannot be inspected"):
        manager.workspaces.inspect_deletion(Resource("home", "debug", "personal"))
    assert mutations == []

    manager.workspaces.remove(Resource("home", "debug", "personal"), purge=False)
    assert mutations == ["container"]


@pytest.mark.parametrize("encrypted", [False, True])
def test_workspace_container_resolves_inputs_without_mutating_spec(
    config: Config, encrypted: bool
) -> None:
    host, workspace = "cpu1", "default"
    data = config.model_dump()
    data["hosts"][host] = data["hosts"]["home"]
    data["projects"]["codespace"]["hosts"] = [host]
    data["projects"]["codespace"]["encrypted"] = encrypted
    target = "/workspace.enc" if encrypted else "/workspace"
    data["projects"]["codespace"]["container"] = {
        "volumes": [f"${{RESOURCE_DATA}}/workspace:{target}"],
        "environment": {"CODESPACE_SSH_ALIAS": "configured-alias"},
    }
    spec = Config.model_validate(data).workspace_spec("codespace", host, workspace)
    original = spec.model_dump()
    root = _PATHS.workspace("codespace", workspace)

    runtime = bootstrap.container_spec(
        spec, root, {"HTTP_PROXY": "proxy", "CODESPACE_SSH_ALIAS": "forwarded-alias"}
    )

    assert runtime.environment["HTTP_PROXY"] == "proxy"
    assert runtime.environment["CODESPACE_OPEN_PATH"] == "/workspace/codespace"
    assert runtime.environment["CODESPACE_ENCRYPTED"] == str(encrypted).lower()
    assert runtime.environment["CODESPACE_SSH_ALIAS"] == f"space-codespace-{workspace}-{host}"
    assert "T3CODE_ENVIRONMENT_LABEL" not in runtime.environment
    mounts = {volume.target: volume.source for volume in runtime.volumes}
    assert mounts[target] == f"{root}/workspace"
    assert mounts["/run/codespace-control"] == f"{root}/control"
    assert runtime.ports[-1].host_ip == "127.0.0.1"
    assert spec.model_dump() == original


def test_delete_uses_deployed_source_after_config_changes(
    manager: Runtime, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = deployed_container(config.workspace_spec("codespace", "home", "debug"))
    data = config.model_dump()
    data["projects"]["codespace"]["source"] = []
    manager.config = Config.model_validate(data)
    revoked: list[tuple[str, ...]] = []
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(provider, "revoke", lambda *args: revoked.append(args))
    monkeypatch.setattr(container, "remove_container", lambda _container: None)

    assert manager.workspaces.inspect_deletion(Resource("home", "debug", "codespace")).uncommitted
    manager.workspaces.remove(Resource("home", "debug", "codespace"), purge=False)

    assert revoked == [("github", "token", "curoky/codespace", "space:codespace/debug@home")]


@pytest.fixture
def tunnel_container(
    manager: Runtime, config: Config, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    running = deployed_container(
        config.workspace_spec("codespace", "home", "debug"), container_id="deployed-container"
    )
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: running)
    running.attrs["NetworkSettings"] = {
        "Ports": {
            "8005/tcp": [{"HostIp": "127.0.0.1", "HostPort": "42005"}],
            "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "42080"}],
            "5353/udp": [{"HostIp": "127.0.0.1", "HostPort": "42535"}],
        }
    }
    return running


@pytest.mark.parametrize("ambiguous", [False, True])
def test_tunnel_uses_only_an_unambiguous_deployed_host_publication(
    manager: Runtime,
    tunnel_container: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    ambiguous: bool,
) -> None:
    data = manager.config.model_dump()
    data["projects"]["codespace"]["tunnel_local_ports"] = {"42005@home": 50010}
    manager = Runtime(Config.model_validate(data), transport=manager.hosts.transport)
    deployed = [inventory.read_workspace(tunnel_container, "home")]
    if ambiguous:
        other = manager.config.workspace_spec("codespace", "home", "other").to_workspace(
            "other-id", "sha256:current", status="running"
        )
        other.published_ports.append(PublishedPort(target=8080, published=42005, host_ip="::1"))
        deployed.append(other)
    monkeypatch.setattr(inventory, "list_workspaces", lambda *_: deployed)
    resource = Resource("home", "debug", "codespace")

    if ambiguous:
        with pytest.raises(ResourceConflict, match="42005@home matches multiple TCP publications"):
            manager.access.open_tunnel(resource, 8005)
        assert manager.hosts.transport.tcp_forwards == []  # type: ignore[attr-defined]
        return

    assert manager.access.open_tunnel(resource, 8005) == 50010
    assert manager.hosts.transport.tcp_forwards == [  # type: ignore[attr-defined]
        (
            "home",
            "home",
            {
                "port": 42005,
                "local_port": 50010,
                "remote_host": "127.0.0.1",
                "options": [],
                "connection_id": "deployed-container",
            },
        )
    ]
    assert manager.hosts.transport.closed_tcp == []  # type: ignore[attr-defined]


def test_tunnel_rejects_nonrunning_workspace(
    manager: Runtime, tunnel_container: SimpleNamespace
) -> None:
    tunnel_container.attrs["State"]["Status"] = "exited"

    with pytest.raises(ResourceConflict, match="is not running"):
        manager.access.open_tunnel(Resource("home", "debug", "codespace"), 8005)
    assert manager.hosts.transport.tcp_forwards == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("port", [22, 5353])
def test_tunnel_rejects_unpublished_or_udp_port(
    manager: Runtime, tunnel_container: SimpleNamespace, port: int
) -> None:
    with pytest.raises(ResourceNotFound, match="does not publish TCP"):
        manager.access.open_tunnel(Resource("home", "debug", "codespace"), port)
    assert manager.hosts.transport.tcp_forwards == []  # type: ignore[attr-defined]


def test_tunnel_rejects_missing_workspace(
    manager: Runtime, tunnel_container: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(container, "find_container", lambda *_args, **_kwargs: None)
    with pytest.raises(ResourceNotFound, match="not found"):
        manager.access.open_tunnel(Resource("home", "debug", "codespace"), 8005)
    assert manager.hosts.transport.tcp_forwards == []  # type: ignore[attr-defined]


def test_unpublished_port_still_uses_tunnel_remote_ports_and_deployed_workspace_ssh(
    manager: Runtime, tunnel_container: SimpleNamespace
) -> None:
    data = manager.config.model_dump()
    data["project_defaults"]["tunnel_remote_ports"] = [8007, 8080]
    manager = Runtime(Config.model_validate(data), transport=manager.hosts.transport)
    actual = inventory.read_workspace(tunnel_container, "home")

    assert manager.access.open_tunnel(Resource("home", "debug", "codespace"), 8007) == 49123
    assert manager.hosts.transport.tcp_forwards == [
        (
            "home",
            actual.ssh_alias,
            {
                "port": 8007,
                "options": ssh.connection_options(actual, SSHRoute(host="home")),
                "connection_id": "deployed-container",
            },
        )
    ]
    with pytest.raises(ResourceNotFound, match="does not publish TCP"):
        manager.access.open_tunnel(Resource("home", "debug", "codespace"), 8006)

    manager.access.open_tunnel(Resource("home", "debug", "codespace"), 8080)
    assert manager.hosts.transport.tcp_forwards[-1][1] == "home"
    assert manager.hosts.transport.tcp_forwards[-1][2]["port"] == 42080
