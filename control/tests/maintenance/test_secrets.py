"""Tests for dry-run-first secret synchronization."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from threading import Barrier

import pytest
from rich.console import Console

from control import credentials
from control.config import Config
from control.maintenance import secrets
from control.workspaces import WORKSPACE_KEY_SECRET

from .conftest import TransportInstaller

WORKSPACE_KEY_VALUE = "fixture-workspace-value"


@pytest.fixture(autouse=True)
def workspace_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "secrets.json"
    path.write_text(
        json.dumps({WORKSPACE_KEY_SECRET: WORKSPACE_KEY_VALUE, "unrelated_token": "private-data"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(credentials, "SECRETS_PATH", path)
    return path


class FakeSecrets:
    def __init__(self, values: dict[str, bytes] | None = None) -> None:
        self.values = values or {}
        self.inspected: list[str] = []
        self.writes: list[tuple[str, str]] = []

    def exists(self, name: str) -> bool:
        self.inspected.append(name)
        return name in self.values

    def remove(self, name: str) -> None:
        self.writes.append(("remove", name))
        self.values.pop(name)

    def create(self, name: str, value: bytes) -> None:
        self.writes.append(("create", name))
        if name in self.values:
            raise RuntimeError("secret already exists")
        self.values[name] = value


class FakeClient:
    def __init__(self, secrets_store: FakeSecrets) -> None:
        self.secrets = secrets_store
        self.closed = False

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("apply", [False, True])
def test_sync_plans_all_hosts_before_applying_changes(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
    apply: bool,
) -> None:
    configured = Config.model_validate(
        {**config.model_dump(), "secrets": {"api_token": "value", "new": "created"}}
    )
    names = ["api_token", WORKSPACE_KEY_SECRET, "new"]
    stores = {
        "home": FakeSecrets({"api_token": b"old"}),
        "office": FakeSecrets(),
    }
    clients: list[FakeClient] = []
    stream = StringIO()
    create = FakeSecrets.create

    def create_after_plan(store: FakeSecrets, name: str, value: bytes) -> None:
        assert all(item.inspected == names for item in stores.values())
        assert "home" in stream.getvalue() and "office" in stream.getvalue()
        assert "Applied" not in stream.getvalue()
        create(store, name, value)

    def create_client(host: str) -> FakeClient:
        client = FakeClient(stores[host])
        clients.append(client)
        return client

    monkeypatch.setattr(secrets, "load_config", lambda _path: configured)
    monkeypatch.setattr(FakeSecrets, "create", create_after_plan)
    options = install_transport(secrets, create_client)

    secrets.sync(apply=apply, console=Console(file=stream, width=120))

    assert all(client.closed for client in clients)
    assert options == {"hosts": ["home", "office"], "client_timeout": secrets._CLIENT_TIMEOUT}
    synced = {
        "api_token": b"value",
        WORKSPACE_KEY_SECRET: WORKSPACE_KEY_VALUE.encode(),
        "new": b"created",
    }
    assert stores["home"].values == (synced if apply else {"api_token": b"old"})
    assert stores["office"].values == (synced if apply else {})
    assert ("Applied" if apply else "Dry run") in stream.getvalue()
    assert WORKSPACE_KEY_VALUE not in stream.getvalue()
    assert "unrelated_token" not in stream.getvalue()
    assert all(store.inspected == names for store in stores.values())
    creates = [("create", name) for name in names]
    assert stores["home"].writes == ([("remove", "api_token"), *creates] if apply else [])
    assert stores["office"].writes == (creates if apply else [])


@pytest.mark.parametrize(
    "key", [None, False, "   ", "private\x00data", "private\rdata", "private\n"]
)
def test_sync_rejects_missing_or_invalid_json_key_before_contacting_hosts(
    config: Config,
    workspace_secrets: Path,
    monkeypatch: pytest.MonkeyPatch,
    key: object,
) -> None:
    data = {} if key is None else {WORKSPACE_KEY_SECRET: key}
    workspace_secrets.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(secrets, "load_config", lambda _path: config)
    monkeypatch.setenv("CODESPACE_WORKSPACE_KEY", "not-a-sync-source")

    def unexpected_transport(*_args: object, **_kwargs: object) -> None:
        pytest.fail("invalid local secrets must be rejected before connecting to hosts")

    monkeypatch.setattr(secrets, "PodmanTransport", unexpected_transport)
    with pytest.raises(RuntimeError, match=rf"secrets\.json.*{WORKSPACE_KEY_SECRET}") as error:
        secrets.sync(apply=True)
    assert "private" not in str(error.value)


def test_sync_without_workspace_mount_does_not_read_or_publish_workspace_key(
    config: Config,
    workspace_secrets: Path,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
) -> None:
    data = config.model_dump()
    data["project_defaults"]["container"]["secrets"] = []
    data["secrets"] = {"api_token": "value"}
    configured = Config.model_validate(data)
    clients = {host: FakeClient(FakeSecrets()) for host in configured.hosts}
    workspace_secrets.unlink()
    monkeypatch.setattr(secrets, "load_config", lambda _path: configured)
    install_transport(secrets, clients.__getitem__)

    secrets.sync(apply=True, console=Console(file=StringIO()))

    assert all(client.secrets.values == {"api_token": b"value"} for client in clients.values())


@pytest.mark.parametrize("failure", ["connect", "inventory"])
def test_sync_host_failure_closes_clients_without_writing(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
    failure: str,
) -> None:
    configured = Config.model_validate({**config.model_dump(), "secrets": {"api_token": "value"}})
    stores = {"home": FakeSecrets({"api_token": b"old"}), "office": FakeSecrets()}
    clients: list[FakeClient] = []
    stream = StringIO()

    def fail_inventory(_name: str) -> bool:
        raise RuntimeError("scan unavailable")

    def create_client(host: str) -> FakeClient:
        if host == "office" and failure == "connect":
            raise RuntimeError("scan unavailable")
        client = FakeClient(stores[host])
        clients.append(client)
        return client

    monkeypatch.setattr(secrets, "load_config", lambda _path: configured)
    install_transport(secrets, create_client)
    if failure == "inventory":
        monkeypatch.setattr(stores["office"], "exists", fail_inventory)

    with pytest.raises(RuntimeError, match="scan unavailable"):
        secrets.sync(apply=True, console=Console(file=stream, width=120))

    assert stream.getvalue() == ""
    assert stores["home"].values == {"api_token": b"old"}
    assert all(not store.writes for store in stores.values())
    assert all(client.closed for client in clients)


def test_sync_scans_and_applies_hosts_concurrently(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
) -> None:
    clients = {host: FakeClient(FakeSecrets()) for host in config.hosts}
    scanned = Barrier(len(clients))
    applied = Barrier(len(clients))

    def exists(self: FakeSecrets, name: str) -> bool:
        self.inspected.append(name)
        scanned.wait(timeout=5)
        return False

    def create(self: FakeSecrets, name: str, value: bytes) -> None:
        assert all(
            client.secrets.inspected == [WORKSPACE_KEY_SECRET] for client in clients.values()
        )
        applied.wait(timeout=5)
        self.values[name] = value

    monkeypatch.setattr(secrets, "load_config", lambda _path: config)
    monkeypatch.setattr(FakeSecrets, "exists", exists)
    monkeypatch.setattr(FakeSecrets, "create", create)
    install_transport(secrets, clients.__getitem__)

    secrets.sync(apply=True, console=Console(file=StringIO()))

    assert all(
        client.secrets.values == {WORKSPACE_KEY_SECRET: WORKSPACE_KEY_VALUE.encode()}
        for client in clients.values()
    )
    assert all(client.closed for client in clients.values())
