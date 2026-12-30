"""Tests for Workspace and Service lifecycle orchestration via the container CLI."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from podman.errors import PodmanError

from control import containers, deploy, deploy_keys, ssh_files
from control import host as host_commands
from control.config.schema import Config, Target
from control.errors import ResourceConflict, TransportError

_HOST_BLOB = base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + b"\x11" * 32
).decode()
_DEPLOY_BLOB = base64.b64encode(
    b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + b"\x22" * 32
).decode()


def _config() -> Config:
    return Config.model_validate(
        {
            "hosts": {"cpu1": {"forward_environment": ["CORP_IP"]}},
            "project_defaults": {
                "container": {
                    "image": "ghcr.io/curoky/codespace:workspace-debian13",
                    "mounts": [
                        {
                            "type": "bind",
                            "source": "${RESOURCE_DATA}/workspace.plain",
                            "target": "/workspace.plain",
                        },
                        {
                            "type": "bind",
                            "source": "${RESOURCE_DATA}/workspace.enc",
                            "target": "/workspace.enc",
                        },
                    ],
                },
            },
            "projects": {
                "demo": {
                    "hosts": {
                        "cpu1": {
                            "ports": [
                                {"target": 22, "published": 41000, "local": 41000},
                                {
                                    "target": 8040,
                                    "published": 38040,
                                    "local": 50010,
                                    "host_ip": "0.0.0.0",  # noqa: S104
                                },
                            ]
                        }
                    },
                    "source": [{"type": "github", "repository": "curoky/demo"}],
                }
            },
            "services": {
                "cache": {
                    "hosts": {
                        "cpu1": {"ports": [{"target": 8008, "published": 41010, "local": 41010}]}
                    },
                    "container": {"image": "ghcr.io/curoky/codespace:service-cache"},
                }
            },
        }
    )


def test_pull_uses_policy_and_reports_errors_from_the_event_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed = []
    client = SimpleNamespace(
        api=SimpleNamespace(base_url=SimpleNamespace(geturl=lambda: "fixture"), version="5.0.0")
    )

    def pull(image: str, **options: object) -> Iterator[dict[str, str]]:
        assert image == "localhost/fixture"
        assert options == {
            "stream": True,
            "decode": True,
            "policy": "never",
            "platform": "linux/arm64",
        }
        return iter([{"status": "looking up image"}, {"error": "image unavailable"}])

    def create_client(**options: object) -> SimpleNamespace:
        assert options == {"base_url": "fixture", "version": "5.0.0", "timeout": 30.0}
        return SimpleNamespace(images=SimpleNamespace(pull=pull), close=lambda: closed.append(True))

    monkeypatch.setattr(containers, "PodmanClient", create_client)
    with pytest.raises(PodmanError, match="image unavailable"):
        containers.pull_image(
            client, "localhost/fixture", "never", platform="linux/arm64", timeout=30.0
        )
    assert closed == [True]


def test_workspace_exec_addresses_the_selected_container_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container_id = "a" * 64
    command = ["/opt/codespace/bin/workspace", "ready"]
    ready = b"ready\n"
    frame = b"\x01\0\0\0" + len(ready).to_bytes(4, "big") + ready
    requests = []

    def response(payload: dict[str, str | int], *, content: bytes = b"") -> SimpleNamespace:
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload, content=content)

    def post(path: str, *, data: str) -> SimpleNamespace:
        requests.append((path, json.loads(data)))
        if path == f"/containers/{container_id}/exec":
            return response({"Id": "exec-1"})
        return response({}, content=frame)

    api = SimpleNamespace(
        base_url=SimpleNamespace(geturl=lambda: "fixture"),
        version="5.0.0",
        post=post,
        get=lambda path: response({"ExitCode": 0}) if path == "/exec/exec-1/json" else None,
    )
    client = SimpleNamespace(api=api, close=lambda: None)
    monkeypatch.setattr(containers, "PodmanClient", lambda **_: client)

    assert containers.exec_container(client, container_id, command) == (0, "ready\n", "")
    assert requests == [
        (
            f"/containers/{container_id}/exec",
            {"AttachStdout": True, "AttachStderr": True, "Cmd": command, "User": "x"},
        ),
        ("/exec/exec-1/start", {"Detach": False, "Tty": False}),
    ]


def test_replacing_a_service_checks_dependencies_before_stopping_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    target = config.require_target("service", "cache", "cpu1")
    existing = SimpleNamespace(stop=lambda **_: pytest.fail("retired service before preflight"))
    client = SimpleNamespace()
    connection = SimpleNamespace(client=client)
    monkeypatch.setattr(containers, "find_container", lambda *_: existing)
    monkeypatch.setattr(
        host_commands, "resolve_data_paths", lambda _: host_commands.HostDataPaths("/data")
    )

    def missing_dependency(*_: object) -> None:
        raise RuntimeError("network unavailable")

    monkeypatch.setattr(containers, "require_dependencies", missing_dependency)
    with pytest.raises(RuntimeError, match="network unavailable"):
        deploy.apply_service(config, connection, target)


@pytest.mark.parametrize("failed_command", [None, "checkout", "prepare"])
def test_deploy_and_remove_workspace_uses_cohesive_container_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_command: str | None
) -> None:
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path / "known_hosts.d")

    config = _config()
    connection = SimpleNamespace(client=object())
    monkeypatch.setattr(
        host_commands,
        "resolve_data_paths",
        lambda _: host_commands.HostDataPaths("/home/ops/codespace"),
    )
    created_calls: list[tuple[Target, str, dict[str, object]]] = []
    exec_calls: list[list[str]] = []
    registered: list[tuple[str, str, str, str, str]] = []
    revoked: list[tuple[str, str, str, str]] = []
    purged: list[tuple[str, str]] = []
    fake_container = SimpleNamespace(id="1" * 64, stop=lambda **_kw: None, remove=lambda: None)

    monkeypatch.setattr(containers, "find_container", lambda _c, _t: None)
    monkeypatch.setattr(containers, "require_container", lambda _c, _t: fake_container)
    monkeypatch.setattr(
        host_commands, "read_host_environment", lambda _r, _n: {"CORP_IP": "10.0.0.1"}
    )
    monkeypatch.setattr(
        containers, "require_dependencies", lambda *_: pytest.fail("preflight on first creation")
    )
    monkeypatch.setattr(containers, "pull_image", lambda _c, _i, _pol, **_kw: None)
    monkeypatch.setattr(host_commands, "prepare_directories", lambda _r, _d: None)
    monkeypatch.setattr(
        containers,
        "create_container",
        lambda _c, target, image, options: (
            created_calls.append((target, image, options)) or fake_container
        ),
    )
    monkeypatch.setattr(
        containers,
        "remove_data_directory",
        lambda _c, _img, root, target_path, **_kw: purged.append((root, target_path)),
    )

    def fake_exec(_c: object, _name: str, cmd: list[str], **_kw: object) -> tuple[int, str, str]:
        assert _name == "1" * 64
        exec_calls.append(cmd)
        if cmd[1] == failed_command:
            return (1, "", "command failed")
        if cmd[1] == "ready":
            return (
                0,
                json.dumps(
                    {
                        "ssh_host_key": f"ssh-ed25519 {_HOST_BLOB}",
                        "deploy_key": f"ssh-ed25519 {_DEPLOY_BLOB}",
                    }
                ),
                "",
            )
        return (0, "", "")

    monkeypatch.setattr(containers, "exec_container", fake_exec)
    monkeypatch.setattr(
        deploy_keys,
        "register_key",
        lambda prov, tok, repo, title, key: registered.append((prov, tok, repo, title, key)),
    )
    monkeypatch.setattr(
        deploy_keys,
        "revoke_key",
        lambda prov, tok, repo, title: revoked.append((prov, tok, repo, title)) or 1,
    )

    if failed_command is not None:
        with pytest.raises(RuntimeError, match="command failed"):
            deploy.deploy_workspace(
                config,
                connection,  # type: ignore[arg-type]
                {"github": "gh-tok"},
                Target("workspace", "demo", "cpu1"),
                mode="create",
            )
        assert [cmd[1] for cmd in exec_calls] == (
            ["ready", "checkout"]
            if failed_command == "checkout"
            else ["ready", "checkout", "prepare"]
        )
        return

    deploy.deploy_workspace(
        config,
        connection,  # type: ignore[arg-type]
        {"github": "gh-tok"},
        Target("workspace", "demo", "cpu1"),
        mode="create",
    )

    assert len(created_calls) == 1
    _target, _image, options = created_calls[0]
    assert options["hostname"] == "codespace-workspace-demo"
    assert options["environment"] == {
        "CORP_IP": "10.0.0.1",
        "CODESPACE_WORKSPACE_ENCRYPT": "true",
        "T3CODE_ENVIRONMENT_LABEL": "codespace-workspace-demo.cpu1",
    }
    assert exec_calls == [
        [
            "/opt/codespace/bin/workspace",
            "ready",
            "--timeout",
            "60",
        ],
        [
            "/opt/codespace/bin/workspace",
            "checkout",
            "git@github.com:curoky/demo.git",
            "/workspace/demo",
        ],
        ["/opt/codespace/bin/workspace", "prepare", "/workspace/demo"],
    ]
    assert registered == [
        ("github", "gh-tok", "curoky/demo", "workspace:demo@cpu1", f"ssh-ed25519 {_DEPLOY_BLOB}")
    ]
    assert (tmp_path / "known_hosts.d/codespace-workspace-demo.cpu1").is_file()

    monkeypatch.setattr(containers, "find_container", lambda _c, _t: fake_container)
    monkeypatch.setattr(host_commands, "list_data_dirs", lambda _r, root: [f"{root}/demo"])
    deploy.remove_target(
        config,
        connection,  # type: ignore[arg-type]
        {"github": "gh-tok"},
        Target("workspace", "demo", "cpu1"),
        purge=True,
    )
    assert revoked == [("github", "gh-tok", "curoky/demo", "workspace:demo@cpu1")]
    assert purged == [("/home/ops/codespace/workspaces", "/home/ops/codespace/workspaces/demo")]
    assert not (tmp_path / "known_hosts.d/codespace-workspace-demo.cpu1").exists()


def test_retry_delete_after_provider_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config, connection = _config(), SimpleNamespace(client=object())
    monkeypatch.setattr(
        host_commands,
        "resolve_data_paths",
        lambda _: host_commands.HostDataPaths("/home/ops/codespace"),
    )
    remaining = [
        SimpleNamespace(id="a" * 64, stop=lambda **kw: None, remove=lambda: remaining.clear())
    ]
    revoked: list[str] = []

    def revoke(provider: str, token: str, repo: str, title: str) -> int:
        revoked.append(title)
        if len(revoked) == 1:
            raise RuntimeError("provider unavailable")
        return 1

    monkeypatch.setattr(
        containers, "find_container", lambda *_: remaining[0] if remaining else None
    )
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path)
    monkeypatch.setattr(deploy_keys, "revoke_key", revoke)
    monkeypatch.setattr(host_commands, "list_data_dirs", lambda *_: [])
    with pytest.raises(RuntimeError, match="failed to revoke"):
        deploy.remove_target(
            config,
            connection,
            {"github": "fixture"},
            Target("workspace", "demo", "cpu1"),
            purge=True,
        )
    assert not remaining
    assert deploy.remove_target(
        config, connection, {"github": "fixture"}, Target("workspace", "demo", "cpu1"), purge=True
    ) == (False, False)
    assert revoked == ["workspace:demo@cpu1", "workspace:demo@cpu1"]


def test_pair_t3_requires_same_ready_instance_and_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    connection = SimpleNamespace(client=object(), forwarding=True)
    running = SimpleNamespace(
        id="1" * 64,
        attrs={
            "State": {"Status": "running"},
            "NetworkSettings": {
                "Networks": {"podman": {"IPAddress": "10.88.0.9"}},
                "Ports": {"8040/tcp": [{"HostIp": "0.0.0.0", "HostPort": "38040"}]},  # noqa: S104
            },
        },
    )
    monkeypatch.setattr(containers, "require_container", lambda _c, _t: running)
    monkeypatch.setattr(
        containers,
        "exec_container",
        lambda _c, _name, cmd, **_kw: (0, json.dumps({"credential": "pair-xyz"}), ""),
    )

    target = Target("workspace", "demo", "cpu1")
    pairing = deploy.pair_t3(config, connection, target)  # type: ignore[arg-type]
    assert pairing.port == 50010
    assert pairing.credential.get_secret_value() == "pair-xyz"
    connection.forwarding = False
    with pytest.raises(TransportError, match="TCP forwarding connection"):
        deploy.pair_t3(config, connection, target)
    connection.forwarding = True
    running.attrs["NetworkSettings"]["Ports"]["8040/tcp"][0]["HostPort"] = "38041"
    monkeypatch.setattr(
        containers,
        "exec_container",
        lambda *_a, **_kw: pytest.fail("issued code for the wrong port"),
    )
    with pytest.raises(ResourceConflict, match="configured T3 endpoint"):
        deploy.pair_t3(config, connection, target)

    stopped = SimpleNamespace(id="1" * 64, attrs={"State": {"Status": "exited"}})
    monkeypatch.setattr(containers, "require_container", lambda _c, _t: stopped)
    with pytest.raises(ResourceConflict, match="not running"):
        deploy.pair_t3(config, connection, target)  # type: ignore[arg-type]


def test_pairing_discards_credential_when_alias_moves(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    connection = SimpleNamespace(client=object(), forwarding=True)
    old, new = (
        SimpleNamespace(
            id=char * 64,
            attrs={
                "State": {"Status": "running"},
                "NetworkSettings": {
                    "Ports": {"8040/tcp": [{"HostIp": "0.0.0.0", "HostPort": "38040"}]}  # noqa: S104
                },
            },
        )
        for char in ("a", "b")
    )
    instances = iter((old, new))
    monkeypatch.setattr(containers, "require_container", lambda client, target: next(instances))

    def issue(
        client: object, cid: str, command: list[str], *, timeout: float
    ) -> tuple[int, str, str]:
        assert cid == old.id
        return 0, '{"credential":"temporary"}', ""

    monkeypatch.setattr(containers, "exec_container", issue)
    with pytest.raises(ResourceConflict, match="changed during pairing"):
        deploy.pair_t3(config, connection, Target("workspace", "demo", "cpu1"))  # type: ignore[arg-type]


def test_invalid_registration_fails_before_stopping_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path)
    target = Target("workspace", "demo", "cpu1")
    ssh_files.host_key_path(target).write_text(f"{target.ssh_alias} ssh-ed25519 {_HOST_BLOB}\n")
    instance = SimpleNamespace(id="a" * 64, stop=lambda **_: pytest.fail("unexpected stop"))
    monkeypatch.setattr(containers, "find_container", lambda *_: instance)
    with pytest.raises(ValueError, match="invalid Workspace SSH registration"):
        deploy.remove_target(_config(), SimpleNamespace(client=object()), {}, target, purge=False)
