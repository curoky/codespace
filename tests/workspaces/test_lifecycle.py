"""Tests for Workspace lifecycle orchestration."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets are opened.

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import pytest
from pydantic import SecretStr

from codespace import control as control_module
from codespace import workspaces as inventory
from codespace.config import Config
from codespace.control import ControlPlane
from codespace.resources import Resource, ResourceConflict, ResourceNotFound
from codespace.runtime import host as host_runtime
from codespace.runtime.host import HostDataPaths
from codespace.runtime.transport import PodmanTransport, SSHRoute
from codespace.workspaces import (
    GitProvider,
    ProviderSource,
    RepoGitState,
    WorkspaceSpec,
    agent,
    lifecycle,
    provider,
    ssh,
)
from codespace.workspaces.agent import WorkspaceAgentClient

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
        self.socket_forwards: list[tuple[str, str]] = []
        self.tcp_forwards: list[tuple[str, str, dict[str, object]]] = []
        self.closed_tcp: list[tuple[str, str]] = []

    def client(self, _host: str) -> object:
        return self.client_value

    def ssh_route(self, host: str) -> SSHRoute:
        return SSHRoute(host=host)

    def forward_socket(self, host: str, remote: str) -> Path:
        self.socket_forwards.append((host, remote))
        return Path(f"/tmp/{host}-agent.sock")

    def forward_tcp(self, host: str, destination: str, **kwargs: object) -> int:
        self.tcp_forwards.append((host, destination, kwargs))
        return 49123

    def close_tcp(self, host: str, destination: str) -> None:
        self.closed_tcp.append((host, destination))


class FakeAgent:
    def __init__(self, _path: Path) -> None:
        return None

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

    def paseo_password(self) -> SecretStr:
        return SecretStr("paseo-password")


@pytest.fixture
def manager(config: Config, monkeypatch: pytest.MonkeyPatch) -> ControlPlane:
    monkeypatch.setattr(agent, "WorkspaceAgentClient", FakeAgent)
    monkeypatch.setattr(host_runtime, "remote_data_paths", lambda _route: _PATHS)
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: None)
    monkeypatch.setattr(ssh, "remove_route", lambda _workspace: None)
    monkeypatch.setattr(
        control_module, "load_tokens", lambda: {"github": "token", "gitlab": "token"}
    )
    control = ControlPlane(config, transport=FakeTransport())  # type: ignore[arg-type]
    return control


@pytest.mark.parametrize("host_ip", ["127.0.0.1", "192.0.2.42", "0.0.0.0", "::", "fd00::42"])
@pytest.mark.parametrize("application", ["t3", "paseo"])
def test_app_connection_uses_actual_publication_through_host_ssh(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    host_ip: str,
    application: str,
) -> None:
    running = deployed_container(config.workspace_spec("scratch", "home", "debug"))
    target = 8040 if application == "t3" else 8030
    running.attrs["NetworkSettings"] = {
        "Ports": {f"{target}/tcp": [{"HostIp": host_ip, "HostPort": "49160"}]}
    }
    monkeypatch.setattr(control_module.container, "find_container", lambda *_a, **_kw: running)
    monkeypatch.setattr(
        host_runtime,
        "read_environment",
        lambda *_a, **_kw: pytest.fail("app connections must not read Host IP environment"),
    )
    resource = Resource("home", "debug", "scratch")
    connection = (
        manager.pair_t3code(resource) if application == "t3" else manager.paseo_connection(resource)
    )

    assert (connection.address, connection.port) == ("127.0.0.1", 49123)
    assert manager.transport.tcp_forwards == [
        (
            "home",
            "home",
            {
                "port": 49160,
                "remote_host": {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host_ip, host_ip),
                "options": [],
                "connection_id": "container-id",
            },
        )
    ]
    credential = (
        connection.credential
        if isinstance(connection, lifecycle.T3Pairing)
        else connection.password
    )
    assert credential.get_secret_value() == (
        "one-time-token" if application == "t3" else "paseo-password"
    )
    assert credential.get_secret_value() not in repr(connection)
    assert manager.transport.socket_forwards == [("home", "/deployed/control/agent.sock")]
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
def test_paseo_connection_rejects_unavailable_publication_before_reading_password(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    bindings: list[dict[str, str]],
    status: str,
) -> None:
    running = deployed_container(config.workspace_spec("scratch", "home", "debug"), status=status)
    running.attrs["NetworkSettings"] = {"Ports": {"8030/tcp": bindings}}
    monkeypatch.setattr(control_module.container, "find_container", lambda *_a, **_kw: running)
    with pytest.raises(ResourceConflict):
        manager.paseo_connection(Resource("home", "debug", "scratch"))
    assert manager.transport.socket_forwards == []
    assert manager.operations.list()[0].status == "failed"


def test_container_name_collision_fails_before_creation(
    manager: ControlPlane, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = config.workspace_spec("scratch", "home", "a-b")
    existing = spec.to_workspace("existing", "sha256:current", status="running").model_copy(
        update={"project": "scratch-a", "workspace": "b"}
    )
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [existing])
    manager.queue(Resource("home", "a-b", "scratch"))
    manager.deploy(Resource("home", "a-b", "scratch"))
    failed = manager.operations.list()[0]
    assert failed.status == "failed"
    assert "container name collision" in (failed.error or "")


@pytest.mark.parametrize("project", ["codespace", "service-api", "scratch", "personal"])
@pytest.mark.parametrize("invalid_status", [False, True])
def test_create_handles_source_bootstrap_and_agent_protocol_failure(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    project: str,
    invalid_status: bool,
) -> None:
    host = next(iter(config.projects[project].hosts))
    spec = config.workspace_spec(project, host, "debug")
    manager.queue(Resource(host, "debug", project))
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
    monkeypatch.setattr(lifecycle.container, "pull_image", lambda *_args: events.append("pull"))
    monkeypatch.setattr(
        lifecycle.container,
        "create_container",
        lambda *_args, **_kwargs: (
            events.append("create"),
            SimpleNamespace(id="container-id", attrs={"Image": "sha256:current"}),
        )[-1],
    )
    monkeypatch.setattr(provider, "register", lambda *_args: events.append("register"))
    monkeypatch.setattr(ssh, "write_route", lambda _workspace: events.append("route"))
    if invalid_status:
        client = WorkspaceAgentClient(Path("/tmp/agent.sock"))
        monkeypatch.setattr(client, "_request", lambda *_args: {})
        monkeypatch.setattr(agent, "WorkspaceAgentClient", lambda _path: client)

    manager.deploy(Resource(host, "debug", project))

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
        "route",
    ]
    assert manager.operations.list() == []


def test_deploy_uses_configured_mounts_alongside_host_volumes(
    manager: ControlPlane, config: Config, monkeypatch: pytest.MonkeyPatch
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
    directories: list[str] = []
    captured: dict[str, object] = {}
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(lifecycle.container, "pull_image", lambda *_args: None)
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {})
    monkeypatch.setattr(
        host_runtime, "prepare_directories", lambda _route, paths: directories.extend(paths)
    )
    monkeypatch.setattr(
        lifecycle.container,
        "create_container",
        lambda *_args, **kwargs: (
            captured.update(kwargs),
            SimpleNamespace(id="container-id", attrs={"Image": "sha256:current"}),
        )[-1],
    )

    manager.queue(Resource("home", "debug", "scratch"))
    manager.deploy(Resource("home", "debug", "scratch"))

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
    assert manager.transport.socket_forwards == [  # type: ignore[attr-defined]
        ("home", f"{root}/control/agent.sock")
    ]


def test_rebuild_pulls_latest_image_before_replacing_container(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = config.workspace_spec("codespace", "home", "debug")
    running = deployed_container(spec, container_id="old-container")
    events: list[object] = []
    created = SimpleNamespace(id="new-container", attrs={"Image": "sha256:latest"})

    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        host_runtime,
        "read_environment",
        lambda *_args: (events.append("environment"), {"HTTP_PROXY": "proxy"})[-1],
    )
    monkeypatch.setattr(
        lifecycle.container,
        "pull_image",
        lambda _client, image, platform, policy: events.append(("pull", image, platform, policy)),
    )
    monkeypatch.setattr(
        host_runtime,
        "prepare_directories",
        lambda _route, _paths: events.append("paths"),
    )
    monkeypatch.setattr(
        lifecycle.container,
        "remove_container",
        lambda actual: events.append(("remove", actual.id)),
    )
    monkeypatch.setattr(ssh, "remove_route", lambda _workspace: events.append("remove-route"))
    monkeypatch.setattr(
        lifecycle.container,
        "create_container",
        lambda _client, *, spec, **_kwargs: (
            events.append(("create", spec.image, {"HTTP_PROXY": spec.environment["HTTP_PROXY"]})),
            created,
        )[-1],
    )
    monkeypatch.setattr(
        lifecycle,
        "bootstrap",
        lambda actual_spec, actual, _transport, _path, credentials, _stage: events.append(
            ("bootstrap", actual_spec.image, actual.id, credentials)
        ),
    )

    manager.queue_rebuild(Resource("home", "debug", "codespace"))
    manager.rebuild(Resource("home", "debug", "codespace"))

    assert events == [
        "environment",
        ("pull", spec.image, spec.platform, "always"),
        "paths",
        ("remove", "old-container"),
        "remove-route",
        ("create", spec.image, {"HTTP_PROXY": "proxy"}),
        ("bootstrap", spec.image, "new-container", [(spec.source[0], "token")]),
    ]
    assert manager.transport.closed_tcp == [  # type: ignore[attr-defined]
        ("home", "old-container")
    ]
    assert manager.operations.list() == []


def test_provider_bootstrap_requires_credentials(config: Config) -> None:
    spec = config.workspace_spec("codespace", "home", "debug")

    with pytest.raises(RuntimeError, match="provider credentials are required"):
        lifecycle.bootstrap(
            spec,
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            _PATHS.workspace("codespace", "debug"),
            [],
            lambda _stage: None,
        )


def test_provider_bootstrap_registers_key_for_every_repository(
    manager: ControlPlane,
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

    lifecycle.bootstrap(
        spec,
        SimpleNamespace(id="container-id", attrs={"Image": "sha256:current"}),  # type: ignore[arg-type]
        manager.transport,  # type: ignore[arg-type]
        _PATHS.workspace("codespace", "debug"),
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
@pytest.mark.parametrize("invalid", ["secret", "runtime-spec"])
def test_preflight_failure_keeps_workspace_and_files_untouched(
    manager: ControlPlane,
    monkeypatch: pytest.MonkeyPatch,
    rebuild: bool,
    invalid: str,
) -> None:
    spec = manager.config.workspace_spec("scratch", "home", "debug")
    running = deployed_container(spec, container_id="old-container")
    monkeypatch.setattr(lifecycle, "list_workspaces", lambda *_args: [])
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {})
    if invalid == "secret":
        data = manager.config.model_dump()
        data["projects"]["scratch"]["container"] = {"secrets": [{"source": "missing"}]}
        manager.config = Config.model_validate(data)
        manager.transport.client_value = SimpleNamespace(  # type: ignore[attr-defined]
            secrets=SimpleNamespace(exists=lambda _name: False)
        )
        error = "secret 'missing'"
    else:
        data = manager.config.model_dump()
        data["projects"]["scratch"]["container"] = {
            "ports": [
                {"target": inventory.WORKSPACE_SSH_PORT, "published": 2222, "host_ip": "127.0.0.1"}
            ]
        }
        manager.config = Config.model_validate(data)
        error = "is published more than once"
    for name in ("pull_image", "remove_container", "create_container"):
        monkeypatch.setattr(
            lifecycle.container, name, lambda *_args, **_kwargs: pytest.fail("unexpected mutation")
        )
    monkeypatch.setattr(
        host_runtime, "prepare_directories", lambda *_args: pytest.fail("unexpected data write")
    )
    monkeypatch.setattr(ssh, "remove_route", lambda *_args: pytest.fail("unexpected route removal"))
    resource = Resource("home", "debug", "scratch")
    if rebuild:
        manager.queue_rebuild(resource)
        manager.rebuild(resource)
    else:
        manager.queue(resource)
        manager.deploy(resource)
    assert manager.transport.closed_tcp == []  # type: ignore[attr-defined]
    failed = manager.operations.list()[0]
    assert failed.status == "failed"
    assert error in (failed.error or "")


def test_rebuild_pull_failure_keeps_existing_container(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = config.workspace_spec("scratch", "home", "debug")
    running = deployed_container(spec, container_id="old-container")
    removals: list[object] = []
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(host_runtime, "read_environment", lambda *_args: {})
    monkeypatch.setattr(
        lifecycle.container,
        "pull_image",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("registry unavailable")),
    )
    monkeypatch.setattr(
        lifecycle.container,
        "remove_container",
        lambda actual: removals.append(actual),
    )

    manager.queue_rebuild(Resource("home", "debug", "scratch"))
    manager.rebuild(Resource("home", "debug", "scratch"))

    assert removals == []
    assert manager.transport.closed_tcp == []  # type: ignore[attr-defined]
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
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = deployed_container(config.workspace_spec("codespace", "home", "debug"))
    mutations: list[str] = []
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        lifecycle.container, "remove_container", lambda *_args: mutations.append("remove")
    )
    manager._token = lambda _provider: (_ for _ in ()).throw(RuntimeError("token must not be read"))

    state = manager.inspect_deletion(Resource("home", "debug", "codespace"))

    assert state.uncommitted is True
    assert mutations == []
    assert manager.transport.closed_tcp == []  # type: ignore[attr-defined]
    assert manager.transport.socket_forwards == [  # type: ignore[attr-defined]
        ("home", "/deployed/control/agent.sock")
    ]


@pytest.mark.parametrize("project", ["codespace", "scratch"])
def test_delete_inspection_never_defaults_an_invalid_agent_response_to_clean(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    project: str,
) -> None:
    running = deployed_container(config.workspace_spec(project, "home", "debug"))
    requests: list[str] = []
    mutations: list[str] = []
    client = WorkspaceAgentClient(Path("/tmp/agent.sock"))
    monkeypatch.setattr(client, "_request", lambda _method, path: (requests.append(path), {})[-1])
    monkeypatch.setattr(agent, "WorkspaceAgentClient", lambda _path: client)
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        lifecycle.container, "remove_container", lambda *_args: mutations.append("remove")
    )
    monkeypatch.setattr(provider, "revoke", lambda *_args: mutations.append("revoke"))

    if project == "scratch":
        assert manager.inspect_deletion(Resource("home", "debug", project)).model_dump() == {
            "unpushed": False,
            "uncommitted": False,
            "detail": [],
        }
        assert requests == []
    else:
        with pytest.raises(agent.AgentError, match="invalid Git state"):
            manager.inspect_deletion(Resource("home", "debug", project))
        assert requests == ["/git-state"]
    assert mutations == []


@pytest.mark.parametrize("revoke_fails", [False, True])
def test_purge_attempts_key_revocation_before_data_and_container(
    manager: ControlPlane,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    revoke_fails: bool,
) -> None:
    events: list[str] = []
    running = deployed_container(config.workspace_spec("codespace", "home", "debug"))
    running.stop = lambda **_kwargs: events.append("stop")
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)

    def revoke(*_args: object) -> None:
        events.append("revoke")
        if revoke_fails:
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(provider, "revoke", revoke)
    monkeypatch.setattr(
        lifecycle.container,
        "remove_data_directory",
        lambda *_args, **_kwargs: events.append("data"),
    )
    monkeypatch.setattr(
        lifecycle.container,
        "remove_container",
        lambda *_args: events.append("container"),
    )
    monkeypatch.setattr(ssh, "remove_route", lambda _workspace: events.append("route"))
    manager.remove(Resource("home", "debug", "codespace"), purge=True)

    assert events == ["revoke", "stop", "data", "container", "route"]
    assert manager.transport.closed_tcp == [  # type: ignore[attr-defined]
        ("home", "container-id")
    ]


@pytest.mark.parametrize("revoke_fails", [False, True])
def test_delete_resolves_credentials_then_revokes_all_provider_keys(
    manager: ControlPlane, config: Config, monkeypatch: pytest.MonkeyPatch, revoke_fails: bool
) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["source"].append(
        {"type": "gitlab", "repository": "group/service-api"}
    )
    spec = Config.model_validate(data).workspace_spec("codespace", "home", "debug")
    running = deployed_container(spec)
    events: list[object] = []
    original_token = manager._token

    def resolve(provider_name: GitProvider) -> str:
        events.append(f"resolve:{provider_name}")
        return original_token(provider_name)

    def revoke(provider_name: str, token: str, repository: str, title: str) -> None:
        events.append((provider_name, token, repository, title))
        if revoke_fails and provider_name == "github":
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(manager, "_token", resolve)
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(provider, "revoke", revoke)
    monkeypatch.setattr(
        lifecycle.container, "remove_container", lambda _container: events.append("container")
    )

    manager.remove(Resource("home", "debug", "codespace"))

    assert events == [
        "resolve:github",
        "resolve:gitlab",
        ("github", "token", "curoky/codespace", "space:codespace/debug@home"),
        ("gitlab", "token", "group/service-api", "space:codespace/debug@home"),
        "container",
    ]


def test_stopped_workspace_requires_explicit_delete_without_inspection(
    manager: ControlPlane, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    mutations: list[str] = []
    running = deployed_container(
        config.workspace_spec("personal", "home", "debug"), status="exited"
    )
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(
        lifecycle.container, "remove_container", lambda *_args: mutations.append("container")
    )
    with pytest.raises(ResourceConflict, match="cannot be inspected"):
        manager.inspect_deletion(Resource("home", "debug", "personal"))
    assert mutations == []

    assert manager.remove(Resource("home", "debug", "personal"), purge=False) is True
    assert mutations == ["container"]


@pytest.mark.parametrize("encrypted", [False, True])
@pytest.mark.parametrize(("host", "workspace"), [("home", "debug"), ("cpu1", "default")])
def test_workspace_container_resolves_inputs_without_mutating_spec(
    config: Config, encrypted: bool, host: str, workspace: str
) -> None:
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

    runtime = lifecycle.container_spec(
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
    manager: ControlPlane, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = deployed_container(config.workspace_spec("codespace", "home", "debug"))
    data = config.model_dump()
    data["projects"]["codespace"]["source"] = []
    manager.config = Config.model_validate(data)
    revoked: list[tuple[str, ...]] = []
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    monkeypatch.setattr(provider, "revoke", lambda *args: revoked.append(args))
    monkeypatch.setattr(lifecycle.container, "remove_container", lambda _container: None)

    assert manager.inspect_deletion(Resource("home", "debug", "codespace")).uncommitted
    manager.remove(Resource("home", "debug", "codespace"), purge=False)

    assert revoked == [("github", "token", "curoky/codespace", "space:codespace/debug@home")]


@pytest.fixture
def tunnel_container(
    manager: ControlPlane, config: Config, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    running = deployed_container(
        config.workspace_spec("codespace", "home", "debug"), container_id="deployed-container"
    )
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: running)
    running.attrs["NetworkSettings"] = {
        "Ports": {
            "8005/tcp": [{"HostIp": "127.0.0.1", "HostPort": "42005"}],
            "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "42080"}],
            "5353/udp": [{"HostIp": "127.0.0.1", "HostPort": "42535"}],
        }
    }
    return running


@pytest.mark.parametrize("port", [8005, 8080])
def test_tunnel_uses_deployed_host_publication(
    manager: ControlPlane,
    tunnel_container: SimpleNamespace,
    port: int,
) -> None:
    assert manager.open_tunnel(Resource("home", "debug", "codespace"), port) == 49123
    assert manager.transport.tcp_forwards == [  # type: ignore[attr-defined]
        (
            "home",
            "home",
            {
                "port": 42005 if port == 8005 else 42080,
                "remote_host": "127.0.0.1",
                "options": [],
                "connection_id": "deployed-container",
            },
        )
    ]
    assert manager.transport.closed_tcp == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("status", ["exited", "paused", "created"])
def test_tunnel_rejects_nonrunning_workspace(
    manager: ControlPlane, tunnel_container: SimpleNamespace, status: str
) -> None:
    tunnel_container.attrs["State"]["Status"] = status

    with pytest.raises(ResourceConflict, match="is not running"):
        manager.open_tunnel(Resource("home", "debug", "codespace"), 8005)
    assert manager.transport.tcp_forwards == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("port", [22, 5353])
def test_tunnel_rejects_unpublished_or_udp_port(
    manager: ControlPlane, tunnel_container: SimpleNamespace, port: int
) -> None:
    with pytest.raises(ResourceNotFound, match="does not publish TCP"):
        manager.open_tunnel(Resource("home", "debug", "codespace"), port)
    assert manager.transport.tcp_forwards == []  # type: ignore[attr-defined]


def test_tunnel_rejects_missing_workspace(
    manager: ControlPlane, tunnel_container: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lifecycle.container, "find_container", lambda *_args, **_kwargs: None)
    with pytest.raises(ResourceNotFound, match="not found"):
        manager.open_tunnel(Resource("home", "debug", "codespace"), 8005)
    assert manager.transport.tcp_forwards == []  # type: ignore[attr-defined]


def test_unpublished_port_still_uses_tunnel_ports_and_deployed_workspace_ssh(
    manager: ControlPlane, tunnel_container: SimpleNamespace
) -> None:
    data = manager.config.model_dump()
    data["project_defaults"]["tunnel_ports"] = [8007, 8080]
    manager.config = Config.model_validate(data)
    actual = inventory.read_workspace(tunnel_container, "home")

    assert manager.open_tunnel(Resource("home", "debug", "codespace"), 8007) == 49123
    assert manager.transport.tcp_forwards == [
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
        manager.open_tunnel(Resource("home", "debug", "codespace"), 8006)

    manager.open_tunnel(Resource("home", "debug", "codespace"), 8080)
    assert manager.transport.tcp_forwards[-1][1] == "home"
    assert manager.transport.tcp_forwards[-1][2]["port"] == 42080
