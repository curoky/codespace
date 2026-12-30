"""Tests for the HTTP API, operation state, and maintenance CLI."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from podman.errors import NotFound
from pydantic import SecretStr

from control import containers, deploy, deploy_keys, maintenance, ssh_files
from control import host as host_commands
from control.config import credentials
from control.config.ports import DataTunnel, PublishedPort
from control.config.schema import Config, ResourceKind, Target
from control.containers import ContainerInfo
from control.errors import ResourceConflict, describe_error
from control.operations import OperationStore, Runtime
from control.server import create_app


@pytest.fixture(autouse=True)
def host_lock_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host_commands, "RUNTIME_DIR", tmp_path)


def _config() -> Config:
    return Config.model_validate(
        {
            "hosts": {"cpu1": {}},
            "project_defaults": {
                "toolpack_image": "ghcr.io/curoky/codespace:workspace-toolpack",
                "container": {
                    "image": "ghcr.io/curoky/codespace:workspace-debian13",
                    "secrets": [{"source": "codespace_workspace_key", "uid": 5230, "gid": 5230}],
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
                                    "published": 50010,
                                    "local": 50010,
                                    "host_ip": "0.0.0.0",  # noqa: S104
                                },
                                {"target": 8007, "published": 41002, "local": 41002},
                            ]
                        }
                    },
                    "source": [{"type": "github", "repository": "curoky/demo"}],
                }
            },
            "services": {
                "vllm": {
                    "hosts": {
                        "cpu1": {
                            "ports": [
                                {"target": 8080, "published": 41010, "local": 41010},
                                {"target": 8008, "published": 41011, "local": 41011},
                            ]
                        }
                    },
                    "container": {"image": "ghcr.io/curoky/codespace:service-vllm"},
                }
            },
            "secrets": {"hf_token": "hf-secret"},
        }
    )


def test_operation_store_exclusivity_and_failure_dismiss() -> None:
    store = OperationStore()
    target = Target("workspace", "demo", "cpu1")
    store.reserve(target)
    with pytest.raises(ResourceConflict):
        store.reserve(target)

    with pytest.raises(RuntimeError, match="boom"), store.run(target, reraise=True) as stage:
        stage("working")
        raise RuntimeError("boom")

    ops = store.for_host(target.host)
    assert len(ops) == 1
    assert ops[0].status == "failed"
    assert "boom" in (ops[0].error or "")
    assert store.dismiss_failed(target) is True
    assert store.for_host(target.host) == []


def test_web_dashboard_endpoints_and_t3_same_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    ws_target = Target("workspace", "demo", "cpu1")
    items = [
        ContainerInfo(
            ws_target,
            "w-1",
            "img:ws",
            "running",
            [
                PublishedPort(22, 41000, "127.0.0.1"),
                PublishedPort(8040, 38040, "0.0.0.0", "tcp"),  # noqa: S104
                PublishedPort(8007, 41002, "127.0.0.1", "tcp"),
            ],
        ),
        ContainerInfo(Target("service", "vllm", "cpu1"), "s-1", "img:svc", "running"),
    ]
    monkeypatch.setattr(
        ssh_files, "enrolled", lambda target, cid: (target, cid) == (ws_target, "w-1")
    )
    monkeypatch.setattr(containers, "list_containers", lambda _c, _h, **_kw: items)
    monkeypatch.setattr(
        deploy,
        "pair_t3",
        lambda _cfg, _tr, _target, **_kw: deploy.T3Pairing(
            "127.0.0.1", 50010, SecretStr("code-123")
        ),
    )

    runtime = Runtime(config, tokens={"github": "gh-tok"})
    connection = SimpleNamespace(client=object(), data_tunnel_online=lambda _tunnel: True)
    runtime.hosts["cpu1"] = connection
    app = create_app(runtime=runtime)
    client = TestClient(app, base_url="http://127.0.0.1:8003")
    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["cache-control"] == "no-cache"
    for path in ("/static/app.css", "/static/app.js"):
        assert f'"{path}"' in home.text
        asset = client.get(path)
        assert asset.status_code == 200
        assert asset.headers["cache-control"] == "no-cache"

    res = client.get("/api/dashboard")
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    data = res.json()
    assert data["projects"][0]["sources"] == ["github:curoky/demo"]
    assert data["projects"][0]["hosts"] == ["cpu1"]
    assert data["hosts"] == ["cpu1"]
    live = client.get("/api/hosts/cpu1").json()
    assert live["status"] == "online"
    assert live["container_count"] == 2
    ws = live["placements"]["workspace"]["demo"]
    service = live["placements"]["service"]["vllm"]
    assert ws["ssh_command"] == "ssh codespace-workspace-demo.cpu1"
    assert ws["ssh_ready"]
    assert ws["status"] == "running" and ws["operation"] is None
    entries = {item["target"]: item for item in ws["endpoints"]}
    assert entries[8040]["port"] == 50010
    assert not entries[8040]["ready"]  # Existing instance still publishes its old Host port.
    assert entries[8007]["port"] == 41002
    assert entries[8007]["ready"]
    assert {item["target"] for item in service["endpoints"]} == {8080, 8008}

    connection.data_tunnel_online = lambda _tunnel: False
    live = client.get("/api/hosts/cpu1").json()
    assert live["status"] == "online"
    assert live["error"] == "TCP forwarding connection is unavailable"
    ws = live["placements"]["workspace"]["demo"]
    assert not ws["ssh_ready"]
    assert all(not entry["ready"] for entry in ws["endpoints"])

    # Cross-origin T3 pairing is rejected.
    bad = client.post("/api/workspaces/demo/cpu1/pair-t3", headers={"origin": "http://evil"})
    assert bad.status_code == 403
    assert client.post("/api/workspaces/demo/cpu1/pair-t3").status_code == 403

    good = client.post(
        "/api/workspaces/demo/cpu1/pair-t3",
        headers={"origin": "http://127.0.0.1:8003"},
    )
    assert good.status_code == 200
    assert good.headers["cache-control"] == "no-store"
    assert good.json() == {"address": "127.0.0.1", "port": 50010, "credential": "code-123"}


@pytest.mark.parametrize("access", ["direct", "jump"])
def test_workspace_access_uses_only_its_own_tunnel(
    monkeypatch: pytest.MonkeyPatch, access: str
) -> None:
    raw = _config().model_dump()
    ports = raw["projects"]["demo"]["hosts"]["cpu1"]["ports"]
    address = "192.0.2.10" if access == "direct" else "2001:db8::10"
    ports[0].update(local=None, host_ip=address, access=access)
    ports[1].update(local=50011 if access == "jump" else None, host_ip=address, access=access)
    config = Config.model_validate(raw)
    target = Target("workspace", "demo", "cpu1")
    publications = [
        PublishedPort(22, 41000, address),
        PublishedPort(8040, 50010, address),
        PublishedPort(8007, 41002, "127.0.0.1"),
    ]
    inspected = SimpleNamespace(id="instance", attrs={"State": {"Status": "running"}})
    monkeypatch.setattr(ssh_files, "enrolled", lambda *_: True)
    monkeypatch.setattr(
        containers,
        "list_containers",
        lambda *_args, **_kwargs: [
            ContainerInfo(target, inspected.id, "img", "running", publications)
        ],
    )
    monkeypatch.setattr(containers, "require_container", lambda *_: inspected)
    monkeypatch.setattr(containers, "inspected_ports", lambda *_: publications)
    monkeypatch.setattr(
        containers, "exec_container", lambda *_args, **_kwargs: (0, '{"credential":"test"}', "")
    )
    tunnels = {DataTunnel.HOST: False, DataTunnel.JUMP: True}
    runtime = Runtime(config, tokens={"github": "fixture"})
    runtime.hosts["cpu1"] = SimpleNamespace(client=object(), data_tunnel_online=tunnels.__getitem__)
    client = TestClient(create_app(runtime=runtime), base_url="http://127.0.0.1:8003")

    def workspace() -> dict:
        return client.get("/api/hosts/cpu1").json()["placements"]["workspace"]["demo"]

    state = workspace()
    assert state["ssh_ready"]
    assert {entry["target"]: entry["ready"] for entry in state["endpoints"]} == {
        22: True,
        8040: True,
        8007: False,
    }

    def pair() -> Response:
        return client.post(
            "/api/workspaces/demo/cpu1/pair-t3",
            headers={"origin": "http://127.0.0.1:8003"},
        )

    response = pair()
    assert response.status_code == 200
    expected = ("127.0.0.1", 50011) if access == "jump" else (address, 50010)
    assert (response.json()["address"], response.json()["port"]) == expected

    tunnels[DataTunnel.HOST] = True
    tunnels[DataTunnel.JUMP] = False
    state = workspace()
    assert state["ssh_ready"]
    assert {entry["target"]: entry["ready"] for entry in state["endpoints"]} == {
        22: True,
        8040: access == "direct",
        8007: True,
    }
    assert pair().status_code == (503 if access == "jump" else 200)


def test_dashboard_finishes_loading_and_reports_a_successful_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = Runtime(_config(), tokens={})
    runtime.hosts["cpu1"] = SimpleNamespace(
        client=object(), data_tunnel_online=lambda _tunnel: True
    )
    api = TestClient(create_app(runtime=runtime), base_url="http://localhost")
    service = ContainerInfo(Target("service", "vllm", "cpu1"), "a" * 64, "img", "running")
    instances = [service]
    monkeypatch.setattr(containers, "list_containers", lambda *_a, **_kw: instances.copy())

    def stop(*, ignore: bool = False) -> None:
        if instances[0].status == "exited" and not ignore:
            raise RuntimeError("container already stopped")
        instances[:] = [replace(service, status="exited")]

    def fail_remove() -> None:
        raise RuntimeError("remove failed")

    instance = SimpleNamespace(id=service.container_id, stop=stop, remove=fail_remove)
    monkeypatch.setattr(containers, "find_container", lambda *_: instance)
    live = api.get("/api/hosts/cpu1").json()
    assert live["placements"]["service"]["vllm"]["status"] == "running"
    assert live["placements"]["workspace"]["demo"]["status"] is None
    runtime.operations.reserve(service.target)
    live = api.get("/api/hosts/cpu1").json()
    assert live["busy"]
    assert live["placements"]["service"]["vllm"]["operation"]["status"] == "queued"
    with runtime.operations.run(service.target):
        pass

    url = "/api/services/vllm/cpu1"
    assert api.delete(url).status_code == 500
    live = api.get("/api/hosts/cpu1").json()
    row = live["placements"]["service"]["vllm"]
    assert row["status"] == "exited" and row["operation"]["status"] == "failed"
    assert not live["busy"]
    instance.remove = instances.clear
    assert api.delete(url).json() == {"removed": True}
    live = api.get("/api/hosts/cpu1").json()
    assert live["container_count"] == 0
    row = live["placements"]["service"]["vllm"]
    assert row["status"] is None and row["operation"] is None


@pytest.mark.parametrize(
    ("kind", "name", "route"),
    [("workspace", "demo", "workspaces"), ("service", "vllm", "services")],
)
def test_web_container_logs(
    kind: ResourceKind, name: str, route: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config()
    target = config.require_target(kind, name, "cpu1")
    contents = b"2026-12-20T03:00:00Z Container stopped\n"
    container = SimpleNamespace(
        labels=target.labels, status="exited", logs=lambda **_opts: iter([contents])
    )
    looked_up: list[str] = []
    container_exists = True

    def get_container(container_name: str) -> object:
        looked_up.append(container_name)
        if not container_exists:
            raise NotFound("container was removed")
        return container

    runtime = Runtime(config, tokens={"github": "gh-tok"})
    runtime.hosts["cpu1"] = SimpleNamespace(
        client=SimpleNamespace(containers=SimpleNamespace(get=get_container))
    )
    client = TestClient(create_app(runtime=runtime), base_url="http://localhost")
    url = f"/api/{route}/{name}/cpu1/logs"

    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"logs": contents.decode()}
    container_exists = False
    assert client.get(url).status_code == 404
    assert client.get(f"/api/{route}/{name}/unconfigured/logs").status_code == 404
    assert looked_up == [target.container_name, target.container_name]


def test_maintenance_secrets_and_prune(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _config().model_dump()
    raw["hosts"]["cpu2"] = {}
    for name, ssh, t3 in (("stale", 41210, 41211), ("shared", 41220, 41221)):
        raw["projects"][name] = {
            "hosts": {
                "cpu1": {
                    "ports": [
                        {"target": 22, "published": ssh, "local": ssh},
                        {"target": 8040, "published": t3, "local": t3},
                    ]
                }
            }
        }
    config = Config.model_validate(raw)
    created_secrets: dict[str, bytes] = {}
    deleted_dirs: list[tuple[str, str]] = []
    deleted_keys: list[tuple[str, str, list[int]]] = []

    class _Secrets:
        def exists(self, name: str) -> bool:
            return name == "hf_token"

    def replace_secret(path: str, *, params: dict, data: bytes) -> object:
        assert path == "/secrets/create" and params["replace"]
        created_secrets[params["name"]] = data
        return SimpleNamespace(raise_for_status=lambda: None)

    root = "/home/ops/codespace/workspaces"
    mounted = SimpleNamespace(
        name="service",
        reload=lambda: None,
        attrs={"Mounts": [{"Type": "bind", "Source": f"{root}/shared/subdir"}]},
    )
    stopped = SimpleNamespace(
        name="codespace-workspace-demo", reload=lambda: None, attrs={"Mounts": []}
    )
    fake_client = SimpleNamespace(
        secrets=_Secrets(),
        api=SimpleNamespace(post=replace_secret),
        containers=SimpleNamespace(list=lambda *, all: [mounted, stopped]),
    )

    connection = SimpleNamespace(name="cpu1", client=fake_client)
    monkeypatch.setattr(
        host_commands,
        "resolve_data_paths",
        lambda _: host_commands.HostDataPaths("/home/ops/codespace"),
    )
    store = tmp_path / "secrets.json"
    store.write_text(json.dumps({"codespace_workspace_key": "ws-secret"}))
    monkeypatch.setattr(credentials, "SECRETS_PATH", store)
    monkeypatch.setattr(
        host_commands,
        "list_data_dirs",
        lambda _r, root: [f"{root}/{name}" for name in ("demo", "stale", "shared", "backups")],
    )
    monkeypatch.setattr(
        containers,
        "list_containers",
        lambda _c, _h, **_kw: [
            ContainerInfo(Target("workspace", "demo", "cpu1"), "w-1", "img", "running")
        ],
    )
    monkeypatch.setattr(
        maintenance,
        "_remove_data_directory",
        lambda _c, _img, root, path, **_kw: deleted_dirs.append((root, path)),
    )
    monkeypatch.setattr(
        deploy_keys,
        "list_keys",
        lambda _p, _t, _r: [
            deploy_keys.DeployKey(1, "workspace:demo@cpu1"),
            deploy_keys.DeployKey(2, "manual-key"),
        ],
    )
    monkeypatch.setattr(
        deploy_keys,
        "delete_keys",
        lambda prov, _t, repo, ids: deleted_keys.append((prov, repo, ids)),
    )

    rows = maintenance.sync_secrets(config, connection, apply=True)
    assert {"secret": "hf_token", "action": "replace"} in rows
    assert "hf-secret" not in str(rows)
    assert created_secrets == {"hf_token": b"hf-secret", "codespace_workspace_key": b"ws-secret"}
    created_secrets.clear()
    connection.name = "cpu2"
    maintenance.sync_secrets(config, connection, apply=True)
    assert created_secrets == {"hf_token": b"hf-secret"}

    connection.name = "cpu1"
    rows = maintenance.prune_data(config, connection, target=None, apply=True)
    assert {"path": f"{root}/backups", "in_use": "unmanaged"} in rows
    assert {"path": f"{root}/shared", "in_use": "yes"} in rows
    assert deleted_dirs == [
        ("/home/ops/codespace/workspaces", "/home/ops/codespace/workspaces/stale")
    ]

    maintenance.prune_deploy_keys(config, connection, {"github": "gh-tok"}, apply=True)
    assert deleted_keys == []

    # When no active Workspace containers exist, only managed titles are pruned.
    monkeypatch.setattr(containers, "list_containers", lambda _c, _h, **_kw: [])
    maintenance.prune_deploy_keys(config, connection, {"github": "gh-tok"}, apply=True)
    assert deleted_keys == [("github", "curoky/demo", [1])]


def test_prune_data_cli_targets_only_idle_service_data(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config()
    data = host_commands.HostDataPaths("/home/ops/codespace")
    root = data.resource_root("service")
    path = f"{root}/vllm"
    mounted = SimpleNamespace(
        name="other-container",
        reload=lambda: None,
        attrs={"Mounts": [{"Type": "bind", "Source": f"{path}/cache"}]},
    )
    references = [mounted]
    client = SimpleNamespace(containers=SimpleNamespace(list=lambda *, all: references.copy()))
    monkeypatch.setattr(maintenance, "load_config", lambda: config)
    monkeypatch.setattr(
        maintenance,
        "HostConnection",
        lambda name: SimpleNamespace(name=name, client=client, close=lambda: None),
    )
    monkeypatch.setattr(host_commands, "resolve_data_paths", lambda _: data)
    monkeypatch.setattr(
        host_commands,
        "list_data_dirs",
        lambda _connection, parent: [f"{parent}/vllm", f"{parent}/other"],
    )
    deleted = []
    monkeypatch.setattr(
        maintenance,
        "_remove_data_directory",
        lambda _client, _image, root, path: deleted.append((root, path)),
    )

    command = ["prune-data", "--host", "cpu1", "--target", "service:vllm"]
    assert maintenance.main([*command, "--apply"]) == 0
    assert json.loads(capsys.readouterr().out)["hosts"][0]["items"] == [
        {"path": path, "in_use": "yes"}
    ]
    references.clear()
    assert maintenance.main(command) == 0
    assert json.loads(capsys.readouterr().out)["hosts"][0]["items"] == [
        {"path": path, "in_use": "no"}
    ]
    assert deleted == []
    assert maintenance.main([*command, "--apply"]) == 0
    assert deleted == [(root, path)]


def test_maintenance_error_preserves_suppressed_context(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("private response body")

    cfg = _config()
    monkeypatch.setattr(maintenance, "load_workspace_key", lambda: b"fixture")
    client = SimpleNamespace(
        secrets=SimpleNamespace(exists=lambda _: True), api=SimpleNamespace(post=fail)
    )
    connection = SimpleNamespace(name="cpu1", client=client)
    with pytest.raises(RuntimeError, match="failed to sync secret") as error:
        maintenance.sync_secrets(cfg, connection, apply=True)
    assert "private response body" not in describe_error(error.value)


def test_maintenance_cli_and_server_share_host_lock(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = _config()
    runtime = Runtime(cfg, tokens={})
    client = TestClient(create_app(runtime=runtime), base_url="http://localhost")
    seen = []
    monkeypatch.setattr(
        maintenance, "sync_secrets", lambda cfg, connection, *, apply: seen.append(apply) or []
    )
    monkeypatch.setattr(
        maintenance, "HostConnection", lambda name: SimpleNamespace(name=name, close=lambda: None)
    )
    monkeypatch.setattr(maintenance, "load_config", lambda: cfg)
    assert client.get("/api/hosts/cpu1").json()["status"] == "offline"
    url = "/api/services/vllm/cpu1/apply"
    assert client.post(url, headers={"Origin": "http://example.org"}).status_code == 403
    assert client.get("/api/hosts/cpu1", headers={"Host": "untrusted.example"}).status_code == 403

    assert maintenance.main(["sync-secrets"]) == 0
    assert maintenance.main(["sync-secrets", "--host", "cpu1", "--apply"]) == 0
    capsys.readouterr()
    target = Target("service", "vllm", "cpu1")
    runtime.operations.reserve(target)
    with runtime.operations.run(target):
        assert maintenance.main(["sync-secrets", "--apply"]) == 1
        assert json.loads(capsys.readouterr().out)["hosts"][0]["status"] == "busy"
    with host_commands.acquire_host_lock("cpu1"):
        assert client.post(url).status_code == 409
    assert seen == [False, True]


def test_dashboard_ignores_containers_outside_its_placements() -> None:
    runtime = Runtime(_config(), tokens={})
    backup = SimpleNamespace(
        name="before-deadbeef-codespace-service-secret", labels={"codespace.kind": "service"}
    )
    podman = SimpleNamespace(containers=SimpleNamespace(list=lambda **_: [backup]))
    runtime.hosts["cpu1"] = SimpleNamespace(client=podman, data_tunnel_online=lambda _tunnel: True)
    api = TestClient(create_app(runtime=runtime), base_url="http://localhost")

    response = api.get("/api/hosts/cpu1")
    assert response.status_code == 200
    assert response.json()["status"] == "online"
    assert response.json()["container_count"] == 0


def test_inventory_errors_are_reported_as_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = Runtime(_config(), tokens={})
    runtime.hosts["cpu1"] = SimpleNamespace(client=object())

    def broken_inventory(*_args: object, **_kwargs: object) -> list[ContainerInfo]:
        raise ValueError("invalid inventory")

    monkeypatch.setattr(containers, "list_containers", broken_inventory)
    api = TestClient(create_app(runtime=runtime), base_url="http://localhost")
    response = api.get("/api/hosts/cpu1")
    assert response.status_code == 500 and "invalid inventory" in response.json()["error"]


def test_toolpack_probe_errors_abort_before_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _config()
    client = SimpleNamespace(volumes=SimpleNamespace(exists=lambda _: True), close=lambda: None)
    connection = SimpleNamespace(
        client=SimpleNamespace(
            api=SimpleNamespace(base_url=SimpleNamespace(geturl=lambda: "fixture"))
        )
    )
    monkeypatch.setattr(maintenance, "PodmanClient", lambda **_: client)
    monkeypatch.setattr(containers, "pull_image", lambda *_a, **_kw: None)
    monkeypatch.setattr(maintenance, "_image_digest", lambda *_: "fixture-digest")
    monkeypatch.setattr(
        maintenance, "_fill_toolpack", lambda *_a, **_kw: pytest.fail("unexpected fill")
    )
    monkeypatch.setattr(
        maintenance, "_run_toolpack_helper", lambda *_a, **_kw: (2, "marker read failed")
    )
    with pytest.raises(RuntimeError, match="marker read failed"):
        maintenance.sync_toolpack(cfg, connection, apply=True, force=False)
