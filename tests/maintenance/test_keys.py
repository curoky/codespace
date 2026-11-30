"""Tests for unused deploy-key classification."""

from __future__ import annotations

from io import StringIO
from threading import Barrier

import pytest
from rich.console import Console

from codespace.config import Config
from codespace.maintenance import keys
from codespace.maintenance.keys import DeployKey

from .conftest import TransportInstaller


@pytest.mark.parametrize(
    ("title", "active", "expected"),
    [
        (
            "space:codespace/live@home",
            {"space:codespace/live@home"},
            "yes",
        ),
        ("space:codespace/old@home", set(), "no"),
        ("space:codespace/live@office", set(), "no"),
        ("manual-key", set(), "unmanaged"),
        ("space:other/live@home", set(), "unmanaged"),
        ("space:codespace/live@unknown", set(), "unmanaged"),
        ("space:codespace/invalid/name@home", set(), "unmanaged"),
        ("space:codespace/@home", set(), "unmanaged"),
    ],
)
def test_usage(
    title: str,
    active: set[str],
    expected: str,
) -> None:
    routes = [("home", "codespace"), ("office", "codespace")]

    assert keys._usage(title, routes, active) == expected


class FakePodmanClient:
    def __init__(self, host: str) -> None:
        self.host = host
        self.closed = False

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _transport(install_transport: TransportInstaller, monkeypatch: pytest.MonkeyPatch) -> None:
    install_transport(keys, FakePodmanClient)
    monkeypatch.setattr(
        keys,
        "load_tokens",
        lambda: {"github": "test-token", "gitlab": "test-token"},
    )


@pytest.mark.parametrize("apply", [False, True])
def test_prune_deletes_only_planned_unused_keys(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
    apply: bool,
) -> None:
    configured = config
    active = configured.workspace_spec("codespace", "home", "live").to_workspace(
        "container-id", "sha256:current", status="running"
    )
    listed = [
        DeployKey(1, active.id),
        DeployKey(2, "space:codespace/old@home"),
        DeployKey(3, "manual-key"),
    ]
    deleted: list[list[int]] = []
    clients: list[FakePodmanClient] = []
    scanned: list[str] = []
    stream = StringIO()

    def create_client(host: str) -> FakePodmanClient:
        client = FakePodmanClient(host)
        clients.append(client)
        return client

    def inventory(_client: FakePodmanClient, host: str) -> list[object]:
        scanned.append(host)
        return [active]

    def delete_keys(_provider: str, _token: str, _repo: str, ids: list[int]) -> None:
        assert sorted(scanned) == ["home", "office"]
        assert "space:codespace/old@home" in stream.getvalue()
        deleted.append(ids)

    monkeypatch.setattr(keys, "load_config", lambda _path: configured)
    install_transport(keys, create_client)
    monkeypatch.setattr(keys.inventory, "list_workspaces", inventory)
    monkeypatch.setattr(keys, "list_deploy_keys", lambda *_args: listed)
    monkeypatch.setattr(
        keys,
        "delete_deploy_keys",
        delete_keys,
    )

    keys.prune(apply=apply, console=Console(file=stream, width=120))

    assert deleted == ([[2]] if apply else [])
    assert all(client.closed for client in clients)


@pytest.mark.parametrize("apply", [False, True])
def test_prune_fails_before_listing_keys_when_host_scan_fails(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    apply: bool,
) -> None:
    configured = config
    listed = False
    deleted: list[int] = []

    def active_workspace_ids(_client: FakePodmanClient, host: str) -> set[str]:
        if host == "office":
            raise RuntimeError("scan failed")
        return set()

    def list_keys(*_args: object) -> list[DeployKey]:
        nonlocal listed
        listed = True
        return []

    monkeypatch.setattr(keys, "load_config", lambda _path: configured)
    monkeypatch.setattr(keys, "_active_workspace_ids", active_workspace_ids)
    monkeypatch.setattr(keys, "list_deploy_keys", list_keys)
    monkeypatch.setattr(keys, "delete_deploy_keys", lambda *_args: deleted.append(1))
    stream = StringIO()

    with pytest.raises(RuntimeError, match="scan failed"):
        keys.prune(apply=apply, console=Console(file=stream, width=120))

    assert listed is False
    assert deleted == []
    assert stream.getvalue() == ""


def test_prune_does_not_delete_when_repository_scan_fails(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configured = config
    deleted: list[int] = []

    def list_keys(provider: str, _token: str, _repo: str) -> list[DeployKey]:
        if provider == "gitlab":
            raise RuntimeError("repository scan failed")
        return [DeployKey(2, "space:codespace/old@home")]

    monkeypatch.setattr(keys, "load_config", lambda _path: configured)
    monkeypatch.setattr(keys, "_active_workspace_ids", lambda _client, _host: set())
    monkeypatch.setattr(keys, "list_deploy_keys", list_keys)
    monkeypatch.setattr(keys, "delete_deploy_keys", lambda *_args: deleted.append(1))
    stream = StringIO()

    with pytest.raises(RuntimeError, match="repository scan failed"):
        keys.prune(apply=True, console=Console(file=stream, width=120))

    assert deleted == []
    assert stream.getvalue() == ""


@pytest.mark.parametrize("apply", [False, True])
def test_prune_fails_before_transport_or_provider_access_when_credentials_fail(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    apply: bool,
) -> None:
    def fail_credentials() -> dict[str, str]:
        raise RuntimeError("credential load failed")

    def unexpected_access(*_args: object, **_kwargs: object) -> None:
        pytest.fail("credential failure must precede transport and provider access")

    monkeypatch.setattr(keys, "load_config", lambda _path: config)
    monkeypatch.setattr(keys, "load_tokens", fail_credentials)
    for name in (
        "PodmanTransport",
        "_active_workspace_ids",
        "list_deploy_keys",
        "delete_deploy_keys",
    ):
        monkeypatch.setattr(keys, name, unexpected_access)
    stream = StringIO()

    with pytest.raises(RuntimeError, match="credential load failed"):
        keys.prune(apply=apply, console=Console(file=stream, width=120))

    assert stream.getvalue() == ""


def test_prune_scans_hosts_concurrently(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
) -> None:
    clients = {host: FakePodmanClient(host) for host in config.hosts}
    scanned = Barrier(len(clients))

    def inventory(_client: FakePodmanClient, _host: str) -> list[object]:
        scanned.wait(timeout=5)
        return []

    monkeypatch.setattr(keys, "load_config", lambda _path: config)
    monkeypatch.setattr(keys.inventory, "list_workspaces", inventory)
    monkeypatch.setattr(keys, "list_deploy_keys", lambda *_args: [])
    install_transport(keys, clients.__getitem__)

    keys.prune(apply=False, console=Console(file=StringIO()))

    assert all(client.closed for client in clients.values())
