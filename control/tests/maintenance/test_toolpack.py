"""Tests for Toolpack volume synchronization over reusable SSH connections."""

from __future__ import annotations

from collections.abc import Iterator
from io import StringIO
from threading import Barrier

import pytest
import typer
from podman.errors import PodmanError
from rich.console import Console

from control.config import Config
from control.maintenance import toolpack

from .conftest import TransportInstaller

_DIGEST = "sha256:0123456789abcdef"


class FakeVolumes:
    def __init__(self, existing: bool) -> None:
        self.existing = existing
        self.created = False
        self.inspections = 0

    def exists(self, _name: str) -> bool:
        self.inspections += 1
        return self.existing

    def create(self, _name: str) -> None:
        self.existing = True
        self.created = True


class FakeImages:
    def __init__(self, events: list[dict[str, str]] | None = None) -> None:
        self.events = events or [{"status": "pulled"}]
        self.pulls = 0

    def get(self, _image: str) -> FakeImage:
        return FakeImage()

    def pull(self, _image: str, **_kwargs: object) -> Iterator[dict[str, str]]:
        self.pulls += 1
        return iter(self.events)


class FakeImage:
    def __init__(self) -> None:
        self.attrs = {"Digest": _DIGEST}


class FakeClient:
    def __init__(
        self,
        *,
        volume_exists: bool,
        pull_events: list[dict[str, str]] | None = None,
    ) -> None:
        self.volumes = FakeVolumes(volume_exists)
        self.images = FakeImages(pull_events)
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_sync_requires_toolpack_image_before_connecting(monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config.model_validate(
        {"hosts": {"home": {}}, "project_defaults": {"container": {"image": "workspace"}}}
    )
    monkeypatch.setattr(toolpack, "load_config", lambda _path: config)

    def unexpected_transport(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Toolpack sync connected without a configured image")

    monkeypatch.setattr(toolpack, "PodmanTransport", unexpected_transport)
    with pytest.raises(typer.BadParameter, match=r"project_defaults\.toolpack_image"):
        toolpack.sync(apply=True)


@pytest.mark.parametrize("failure", ["connect", "inventory", "pull", "refresh", "digest"])
def test_sync_host_error_does_not_fill_any_volume(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
    failure: str,
) -> None:
    clients = {
        "home": FakeClient(volume_exists=False),
        "office": FakeClient(volume_exists=False),
    }
    if failure == "pull":
        clients["office"].images.events = [{"error": "remote copy failed"}]
    filled: list[FakeClient] = []

    def create_client(host: str) -> FakeClient:
        if host == "office" and failure == "connect":
            raise RuntimeError("remote copy failed")
        return clients[host]

    def exists(_name: str) -> bool:
        if failure == "inventory" or (failure == "refresh" and clients["office"].images.pulls):
            raise RuntimeError("remote copy failed")
        return False

    def missing_digest(_image: str) -> FakeImage:
        image = FakeImage()
        image.attrs.clear()
        return image

    monkeypatch.setattr(toolpack, "load_config", lambda _path: config)
    install_transport(toolpack, create_client)
    monkeypatch.setattr(clients["office"].volumes, "exists", exists)
    if failure == "digest":
        monkeypatch.setattr(clients["office"].images, "get", missing_digest)
    monkeypatch.setattr(
        toolpack, "_fill_volume", lambda client, *_args, **_kwargs: filled.append(client)
    )
    stream = StringIO()

    with pytest.raises(
        (RuntimeError, PodmanError),
        match="has no digest" if failure == "digest" else "remote copy failed",
    ):
        toolpack.sync(apply=True, console=Console(file=stream, width=120))

    assert filled == []
    assert all(not client.volumes.created for client in clients.values())
    assert clients["home"].closed
    if failure != "connect":
        assert clients["office"].closed
    if failure in {"connect", "inventory"}:
        assert all(client.images.pulls == 0 for client in clients.values())
        assert stream.getvalue() == ""
    else:
        assert "Plan using local images:" in stream.getvalue()
        assert "Plan after pulling images:" not in stream.getvalue()


@pytest.mark.parametrize(
    ("volume_exists", "marker_matches", "force", "apply", "expected"),
    [
        (False, False, False, True, "create"),
        (True, False, False, True, "fill"),
        (True, True, False, True, "skip"),
        (True, True, True, True, "fill"),
        (False, False, False, False, "create"),
        (True, True, False, False, "skip"),
    ],
)
def test_sync_checks_all_hosts_before_pulling_and_filling(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
    volume_exists: bool,
    marker_matches: bool,
    force: bool,
    apply: bool,
    expected: str,
) -> None:
    clients = {host: FakeClient(volume_exists=volume_exists) for host in sorted(config.hosts)}
    filled: list[FakeClient] = []
    stream = StringIO()

    def pull(images: FakeImages, _image: str, **kwargs: object) -> Iterator[dict[str, str]]:
        assert kwargs == {"stream": True, "decode": True, "policy": "always"}
        assert all(client.volumes.inspections >= 1 for client in clients.values())
        output = stream.getvalue()
        assert "Plan using local images:" in output
        assert "home" in output and "office" in output
        images.pulls += 1
        yield {"status": "pulled"}

    def run_helper(
        client: FakeClient,
        _image: str,
        _script: str,
        *,
        read_only: bool,
    ) -> tuple[int, str]:
        assert not client.closed
        if read_only:
            return (0 if marker_matches else 1), ""
        assert all(item.images.pulls == 1 for item in clients.values())
        assert all(item.volumes.inspections == 2 for item in clients.values())
        assert "Plan after pulling images:" in stream.getvalue()
        filled.append(client)
        return 0, ""

    monkeypatch.setattr(toolpack, "load_config", lambda _path: config)
    options = install_transport(toolpack, clients.__getitem__)
    monkeypatch.setattr(FakeImages, "pull", pull)
    monkeypatch.setattr(toolpack, "_run_helper", run_helper)

    toolpack.sync(apply=apply, force=force, console=Console(file=stream, width=120))

    assert set(filled) == (set(clients.values()) if apply and expected != "skip" else set())
    assert options == {"hosts": ["home", "office"], "client_timeout": toolpack._CLIENT_TIMEOUT}
    assert all(
        client.volumes.created == (apply and not volume_exists) for client in clients.values()
    )
    assert all(client.images.pulls == int(apply) for client in clients.values())
    assert all(client.closed for client in clients.values())


def test_sync_scans_pulls_and_fills_hosts_concurrently(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    install_transport: TransportInstaller,
) -> None:
    clients = {host: FakeClient(volume_exists=False) for host in config.hosts}
    scanned = Barrier(len(clients))
    pulled = Barrier(len(clients))
    filled = Barrier(len(clients))
    output = StringIO()

    def exists(self: FakeVolumes, _name: str) -> bool:
        self.inspections += 1
        scanned.wait(timeout=5)
        return False

    def pull(self: FakeImages, _image: str, **_kwargs: object) -> Iterator[dict[str, str]]:
        assert all(client.volumes.inspections == 1 for client in clients.values())
        assert "Plan using local images:" in output.getvalue()
        self.pulls += 1
        pulled.wait(timeout=5)
        yield {"status": "pulled"}

    def fill(client: FakeClient, _image: str, *, action: str, digest: str) -> None:
        assert all(item.volumes.inspections == 2 for item in clients.values())
        assert "Plan after pulling images:" in output.getvalue()
        assert action == "create" and digest == _DIGEST
        filled.wait(timeout=5)
        assert not client.closed
        client.volumes.create(toolpack.TOOLPACK_VOLUME)

    monkeypatch.setattr(toolpack, "load_config", lambda _path: config)
    monkeypatch.setattr(FakeVolumes, "exists", exists)
    monkeypatch.setattr(FakeImages, "pull", pull)
    monkeypatch.setattr(toolpack, "_fill_volume", fill)
    install_transport(toolpack, clients.__getitem__)

    toolpack.sync(apply=True, console=Console(file=output))

    assert all(client.volumes.created for client in clients.values())
    assert all(client.closed for client in clients.values())
