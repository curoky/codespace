"""Tests for Inventory, OperationStore, maintenance tasks, and the Web API."""

from __future__ import annotations

import json
import re
from hashlib import sha256
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from podman.errors import NotFound
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from control import cli, credentials, deploy_keys, lifecycle, maintenance, podman, ssh_route
from control.config import Config, ResourceConflict, ResourceKind, Target
from control.runtime import HostInventory, OperationStore, Runtime
from control.web.app import create_app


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
        self._locks = {h: Lock() for h in hosts}
        self.closed = False
        self.retained: list[tuple[str, set[tuple[str, str, int]]]] = []
        self.forwards: list[tuple[str, str, str, int, int | None]] = []
        self.unavailable: set[str] = set()

    def lock(self, host: str) -> Lock:
        return self._locks[host]

    def client(self, _host: str) -> object:
        return SimpleNamespace()

    def route(self, host: str) -> podman.SSHRoute:
        return podman.SSHRoute(host)

    def unavailable_hosts(self) -> set[str]:
        return set(self.unavailable)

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

    def forward_published(
        self,
        host: str,
        container_id: str,
        publication: podman.PublishedPort,
        *,
        local_port: int | None = None,
    ) -> int:
        return self.forward(
            host, container_id, "127.0.0.1", publication.published, local_port=local_port
        )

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
    monkeypatch.setattr(ssh_route, "SSH_ROUTES_DIR", tmp_path / "workspaces")
    monkeypatch.setattr(ssh_route, "SSH_KNOWN_HOSTS_DIR", tmp_path / "known_hosts.d")

    config = _config()
    transport = _FakeTransport(["cpu1"])
    containers = [
        podman.ContainerInfo(
            "workspace",
            "demo",
            "cpu1",
            "w-1",
            "img:ws",
            "running",
            "10.88.0.2",
            [podman.PublishedPort(8040, 38040, "0.0.0.0", "tcp")],  # noqa: S104
        ),
        podman.ContainerInfo("service", "vllm", "cpu1", "s-1", "img:svc", "running", "10.88.0.3"),
    ]
    monkeypatch.setattr(podman, "list_containers", lambda _c, _h, **_kw: containers)
    monkeypatch.setattr(
        lifecycle,
        "pair_t3",
        lambda _cfg, _tr, _proj, _host, **_kw: lifecycle.T3Pairing(
            "127.0.0.1", 50010, SecretStr("code-123")
        ),
    )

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

        # Wait for initial scan by calling dashboard after startup refresh completes.
        runtime.inventory._scan_host("cpu1")
        state = runtime.inventory.snapshot().hosts["cpu1"]
        assert isinstance(state, HostInventory)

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
    client = TestClient(create_app(runtime=runtime))
    url = f"/api/{route}/{name}/cpu1/logs"

    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"logs": contents.decode()}
    container_exists = False
    assert client.get(url).status_code == 404
    assert client.get(f"/api/{route}/{name}/unconfigured/logs").status_code == 404
    assert looked_up == [target.container_name, target.container_name]


def test_inventory_reconnect_uses_exponential_backoff_and_resets_on_explicit_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    transport = _FakeTransport(["cpu1"])
    transport.unavailable = {"cpu1"}
    monkeypatch.setattr(
        podman,
        "list_containers",
        lambda _c, _h, **_kw: (_ for _ in ()).throw(podman.TransportError("offline")),
    )

    runtime = Runtime(config, transport=transport, tokens={"github": "gh-tok"})  # type: ignore[arg-type]
    inv = runtime.inventory
    inv._scan_host("cpu1")
    # Immediately after failure, backoff suppresses automatic reconnect retries.
    assert inv.request_reconnect() is False
    # Explicit request clears backoff and queues the host immediately.
    assert inv.request(["cpu1"]) is True


def test_maintenance_secrets_and_prune(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    created_secrets: dict[str, bytes] = {}
    removed_secrets: list[str] = []
    deleted_dirs: list[tuple[str, str]] = []
    deleted_keys: list[tuple[str, str, list[int]]] = []

    class _Secrets:
        def exists(self, name: str) -> bool:
            return name == "hf_token"

        def remove(self, name: str) -> None:
            removed_secrets.append(name)

        def create(self, name: str, data: bytes) -> None:
            created_secrets[name] = data

    fake_client = SimpleNamespace(secrets=_Secrets())

    class _MaintTransport:
        def __init__(self, _hosts: list[str], **_kw: object) -> None:
            pass

        def client(self, _host: str) -> object:
            return fake_client

        def route(self, host: str) -> podman.SSHRoute:
            return podman.SSHRoute(host)

        def data_paths(self, _host: str) -> podman.HostDataPaths:
            return podman.HostDataPaths("/home/ops/codespace")

        def close(self) -> None:
            return

    monkeypatch.setattr(podman, "HostTransport", _MaintTransport)
    monkeypatch.setattr(maintenance, "load_workspace_key", lambda: "ws-secret")
    monkeypatch.setattr(maintenance, "load_tokens", lambda _p: {"github": "gh-tok"})
    monkeypatch.setattr(credentials, "load_workspace_key", lambda: "ws-secret")
    monkeypatch.setattr(
        podman,
        "list_workspace_dirs",
        lambda _r, root: [f"{root}/demo", f"{root}/stale", f"{root}/Not_Managed"],
    )
    monkeypatch.setattr(
        podman,
        "list_containers",
        lambda _c, _h, **_kw: [
            podman.ContainerInfo("workspace", "demo", "cpu1", "w-1", "img", "running", "10.88.0.2")
        ],
    )
    monkeypatch.setattr(
        podman,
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

    console = Console(record=True)
    maintenance.sync_secrets(config, apply=True, console=console)
    assert removed_secrets == ["hf_token"]
    assert created_secrets == {"hf_token": b"hf-secret", "codespace_workspace_key": b"ws-secret"}

    maintenance.prune_workspaces(config, apply=True, console=console)
    assert deleted_dirs == [
        ("/home/ops/codespace/workspaces", "/home/ops/codespace/workspaces/stale")
    ]

    maintenance.prune_deploy_keys(config, apply=True, console=console)
    assert deleted_keys == []

    # When no active Workspace containers exist, only managed titles are pruned.
    monkeypatch.setattr(podman, "list_containers", lambda _c, _h, **_kw: [])
    maintenance.prune_deploy_keys(config, apply=True, console=console)
    assert deleted_keys == [("github", "curoky/demo", [1])]


def test_cli_json_commands_for_agents(monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config()
    transport = _FakeTransport(["cpu1"])
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(cli, "_transport", lambda _cfg: transport)
    monkeypatch.setattr(credentials, "load_tokens", lambda _p: {"github": "gh-tok"})
    monkeypatch.setattr(
        podman,
        "list_containers",
        lambda _c, _h, **_kw: [
            podman.ContainerInfo("workspace", "demo", "cpu1", "w-1", "img", "running", "10.88.0.2")
        ],
    )
    deployed: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        lifecycle,
        "deploy_workspace",
        lambda _cfg, _tr, _tok, proj, host, *, mode, **_kw: deployed.append((proj, host, mode)),
    )

    runner = CliRunner()
    res_status = runner.invoke(cli.app, ["status", "--json"])
    assert res_status.exit_code == 0, res_status.output
    parsed = json.loads(res_status.output)
    assert parsed["hosts"][0]["containers"][0]["ssh_alias"] == "space-demo-cpu1"

    res_create = runner.invoke(cli.app, ["workspace", "create", "demo", "cpu1", "--json"])
    assert res_create.exit_code == 0, res_create.output
    assert json.loads(res_create.output) == {
        "created": True,
        "id": "workspace:demo@cpu1",
        "ssh_alias": "space-demo-cpu1",
    }
    assert deployed == [("demo", "cpu1", "create")]
