"""Tests for Inventory, OperationStore, maintenance tasks, and the Web API."""

from __future__ import annotations

import re
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from podman.errors import NotFound
from pydantic import SecretStr

from control.shared import inventory, ssh_files
from control.shared.config import Config, ResourceConflict, ResourceKind, Target, describe_error
from control.shared.protocol import ContainerInfo, HostView, PublishedPort
from control.shared.sockets import SSHRoute
from control.tunnel import routes
from control.tunnel.worker import HostWorker
from control.web import containers, credentials, deploy_keys, host_commands, lifecycle, maintenance
from control.web.app import create_app
from control.web.runtime import OperationStore, Runtime


def _config() -> Config:
    return Config.model_validate(
        {
            "hosts": {"cpu1": {}},
            "project_defaults": {
                "toolpack_image": "ghcr.io/curoky/codespace:workspace-toolpack",
                "tunnel_remote_ports": [8007, 8008],
                "container": {
                    "image": "ghcr.io/curoky/codespace:workspace-debian13",
                    "ports": [{"target": 8040, "host_ip": "0.0.0.0"}],  # noqa: S104
                    "secrets": [
                        {"source": "codespace_workspace_key", "uid": "5230", "gid": "5230"}
                    ],
                },
            },
            "projects": {
                "demo": {
                    "hosts": ["cpu1"],
                    "source": [{"type": "github", "repository": "curoky/demo"}],
                    "tunnel_local_ports": {8040: {"cpu1": 50010}},
                }
            },
            "services": {
                "vllm": {
                    "hosts": ["cpu1"],
                    "tunnel_remote_ports": [8080, 8008],
                    "container": {"image": "ghcr.io/curoky/codespace:service-vllm"},
                }
            },
            "secrets": {"hf_token": "hf-secret"},
        }
    )


class _FakeTransport:
    def __init__(self, hosts: list[str]) -> None:
        self.hosts = tuple(hosts)
        self.closed = False
        self.retained: list[tuple[str, set[tuple[str, str, int]]]] = []
        self.forwards: list[tuple[str, str, str, int, int | None]] = []

    def client(self, _host: str) -> object:
        return SimpleNamespace()

    def retain_endpoints(self, host: str, active: set[tuple[str, str, int]]) -> None:
        self.retained.append((host, set(active)))

    def forward(
        self,
        host: str,
        container_id: str,
        remote_ip: str,
        remote_port: int,
        *,
        local_port: int | None = None,
    ) -> int:
        self.forwards.append((host, container_id, remote_ip, remote_port, local_port))
        return local_port or (40000 + remote_port)

    def close(self) -> None:
        self.closed = True


def test_operation_store_exclusivity_and_failure_dismiss() -> None:
    store = OperationStore()
    target = Target("workspace", "demo", "cpu1")
    store.reserve(target)
    with pytest.raises(ResourceConflict):
        store.reserve(target)

    with pytest.raises(RuntimeError, match="boom"), store.run(target, reraise=True) as stage:
        stage("working")
        raise RuntimeError("boom")

    ops = store.list()
    assert len(ops) == 1
    assert ops[0].status == "failed"
    assert "boom" in (ops[0].error or "")
    assert store.dismiss_failed(target) is True
    assert store.list() == []


def test_web_dashboard_tunnels_and_t3_same_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "SSH_ROUTES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(ssh_files, "SSH_KNOWN_HOSTS_DIR", tmp_path / "known_hosts.d")

    config = _config()
    transport = _FakeTransport(["cpu1"])
    containers = [
        ContainerInfo(
            "workspace",
            "demo",
            "cpu1",
            "w-1",
            "img:ws",
            "running",
            "10.88.0.2",
            [PublishedPort(8040, 38040, "0.0.0.0", "tcp")],  # noqa: S104
        ),
        ContainerInfo("service", "vllm", "cpu1", "s-1", "img:svc", "running", "10.88.0.3"),
    ]
    monkeypatch.setattr(inventory, "list_containers", lambda _c, _h, **_kw: containers)
    monkeypatch.setattr(
        lifecycle,
        "pair_t3",
        lambda _cfg, _tr, _proj, _host, **_kw: lifecycle.T3Pairing(
            "127.0.0.1", 50010, SecretStr("code-123")
        ),
    )

    worker = HostWorker("cpu1", config, transport)
    view = worker.reconcile(set())
    view.management = view.forwarding = True
    transport.snapshots = lambda: [view]
    runtime = Runtime(config, transport=transport, tokens={"github": "gh-tok"})  # type: ignore[arg-type]
    app = create_app(runtime=runtime)
    with TestClient(app, base_url="http://127.0.0.1:8003") as client:
        home = client.get("/")
        assert home.status_code == 200
        assert home.headers["cache-control"] == "no-cache"
        assets = re.findall(r'"(/static/app\.(?:js|css))\?v=([0-9a-f]{16})"', home.text)
        assert {path for path, _ in assets} == {"/static/app.css", "/static/app.js"}
        for path, version in assets:
            asset = client.get(f"{path}?v={version}")
            assert asset.status_code == 200
            assert sha256(asset.content).hexdigest()[:16] == version

        res = client.get("/api/dashboard")
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-store"
        data = res.json()
        assert data["projects"][0]["sources"] == ["github:curoky/demo"]
        assert data["hosts"][0]["status"] == "online"
        ws_host = data["projects"][0]["hosts"][0]
        assert ws_host["ssh_command"] == "ssh space-demo-cpu1"
        assert {t["target"]: t["local_port"] for t in ws_host["tunnels"]} == {
            8040: 50010,
            8007: 48007,
            8008: 48008,
        }
        assert ws_host["published_ports"] == [
            {"target": 8040, "published": 38040, "host_ip": "0.0.0.0", "protocol": "tcp"}  # noqa: S104
        ]
        svc_host = data["services"][0]["hosts"][0]
        assert {t["target"]: t["local_port"] for t in svc_host["tunnels"]} == {
            8080: 48080,
            8008: 48008,
        }

        # Cross-origin T3 pairing is rejected.
        bad = client.post("/api/workspaces/demo/cpu1/pair-t3", headers={"origin": "http://evil"})
        assert bad.status_code == 403

        good = client.post(
            "/api/workspaces/demo/cpu1/pair-t3",
            headers={"origin": "http://127.0.0.1:8003"},
        )
        assert good.status_code == 200
        assert good.headers["cache-control"] == "no-store"
        assert good.json() == {"address": "127.0.0.1", "port": 50010, "credential": "code-123"}
    assert transport.closed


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

    transport = _FakeTransport(["cpu1"])
    monkeypatch.setattr(
        transport,
        "client",
        lambda _host: SimpleNamespace(containers=SimpleNamespace(get=get_container)),
    )
    runtime = Runtime(config, transport=transport, tokens={"github": "gh-tok"})  # type: ignore[arg-type]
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


def test_maintenance_secrets_and_prune(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _config().model_dump()
    raw["hosts"]["cpu2"] = {}
    for name in ("stale", "shared"):
        raw["projects"][name] = {"hosts": ["cpu1"], "source": []}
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
    stopped = SimpleNamespace(name="space-demo", reload=lambda: None, attrs={"Mounts": []})
    fake_client = SimpleNamespace(
        secrets=_Secrets(),
        api=SimpleNamespace(post=replace_secret),
        containers=SimpleNamespace(list=lambda *, all: [mounted, stopped]),
    )

    class _MaintTransport:
        def __init__(self, _hosts: list[str], **_kw: object) -> None:
            pass

        def client(self, _host: str) -> object:
            return fake_client

        def route(self, host: str) -> SSHRoute:
            return SSHRoute(host)

        def data_paths(self, _host: str) -> host_commands.HostDataPaths:
            return host_commands.HostDataPaths("/home/ops/codespace")

        def close(self) -> None:
            return

    transport = _MaintTransport(["cpu1"])
    monkeypatch.setattr(maintenance, "load_workspace_key", lambda: "ws-secret")
    monkeypatch.setattr(credentials, "load_workspace_key", lambda: "ws-secret")
    monkeypatch.setattr(
        host_commands,
        "list_data_dirs",
        lambda _r, root: [f"{root}/{name}" for name in ("demo", "stale", "shared", "backups")],
    )
    monkeypatch.setattr(
        inventory,
        "list_containers",
        lambda _c, _h, **_kw: [
            ContainerInfo("workspace", "demo", "cpu1", "w-1", "img", "running", "10.88.0.2")
        ],
    )
    monkeypatch.setattr(
        containers,
        "remove_data_directory",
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

    rows = maintenance.sync_secrets(config, transport, "cpu1", apply=True)
    assert {"secret": "hf_token", "action": "replace"} in rows
    assert "hf-secret" not in str(rows)
    assert created_secrets == {"hf_token": b"hf-secret", "codespace_workspace_key": b"ws-secret"}
    created_secrets.clear()
    maintenance.sync_secrets(config, transport, "cpu2", apply=True)
    assert created_secrets == {"hf_token": b"hf-secret"}

    rows = maintenance.prune_workspaces(config, transport, "cpu1", apply=True)
    assert {"path": f"{root}/backups", "in_use": "unmanaged"} in rows
    assert {"path": f"{root}/shared", "in_use": "yes"} in rows
    assert deleted_dirs == [
        ("/home/ops/codespace/workspaces", "/home/ops/codespace/workspaces/stale")
    ]

    maintenance.prune_deploy_keys(config, transport, "cpu1", {"github": "gh-tok"}, apply=True)
    assert deleted_keys == []

    # When no active Workspace containers exist, only managed titles are pruned.
    monkeypatch.setattr(inventory, "list_containers", lambda _c, _h, **_kw: [])
    maintenance.prune_deploy_keys(config, transport, "cpu1", {"github": "gh-tok"}, apply=True)
    assert deleted_keys == [("github", "curoky/demo", [1])]


def test_maintenance_error_preserves_suppressed_context(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("private response body")

    cfg = _config()
    monkeypatch.setattr(maintenance, "load_workspace_key", lambda: "fixture")
    client = SimpleNamespace(
        secrets=SimpleNamespace(exists=lambda _: True), api=SimpleNamespace(post=fail)
    )
    transport = SimpleNamespace(client=lambda _: client)
    with pytest.raises(RuntimeError, match="failed to sync secret") as error:
        maintenance.sync_secrets(cfg, transport, "cpu1", apply=True)
    assert "private response body" not in describe_error(error.value)


def test_http_maintenance_and_host_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _config()
    transport = _FakeTransport(["cpu1"])
    transport.snapshots = lambda: [HostView(host="cpu1")]
    runtime = Runtime(cfg, transport=transport, tokens={})
    client = TestClient(create_app(runtime=runtime), base_url="http://localhost")
    seen = []
    monkeypatch.setattr(
        maintenance, "sync_secrets", lambda cfg, tr, host, *, apply: seen.append(apply) or []
    )
    assert client.get("/api/status").json()["hosts"][0]["host"] == "cpu1"
    url = "/api/maintenance/secrets/sync"
    assert client.post(url).status_code == 200
    assert client.post(url, json={"apply": True}).status_code == 200
    assert client.post(url, json={"apply": "true"}).status_code == 422
    assert client.post(url, headers={"Origin": "http://example.org"}).status_code == 403
    assert client.get("/api/status", headers={"Host": "untrusted.example"}).status_code == 403
    with runtime.operations.maintenance("cpu1"):
        assert client.post(url, json={"apply": True}).status_code == 409
    assert seen == [False, True]
