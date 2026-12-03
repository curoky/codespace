"""Tests for reusable system-SSH Podman socket forwards over one ControlMaster."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets bind wildcard addresses.

from __future__ import annotations

import errno
import hashlib
import io
import os
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import BinaryIO, cast

import pytest

from codespace.runtime import transport as transport_module
from codespace.runtime.container import PublishedPort
from codespace.runtime.transport import PodmanTransport, SSHRoute, TransportError


class FakeProcess:
    def __init__(self) -> None:
        self.return_code: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.return_code

    def terminate(self) -> None:
        self.terminated = True
        self.return_code = 0

    def kill(self) -> None:
        self.killed = True
        self.return_code = -9

    def wait(self, timeout: float) -> int:
        assert timeout == 2
        return self.return_code or 0


class FakeClient:
    def __init__(self, base_url: str, timeout: float | None = None) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.closed = False

    def close(self) -> None:
        self.closed = True


def _master_factory(
    processes: list[FakeProcess],
    commands: list[list[str]] | None = None,
) -> Callable[..., FakeProcess]:
    """Return a process factory that fakes a live master by creating its control socket."""

    def process_factory(command: list[str], **_kwargs: object) -> FakeProcess:
        if commands is not None:
            commands.append(command)
        # ControlPath option carries the control socket; create it so the master looks live.
        control = next(t for t in command if t.startswith("ControlPath="))
        Path(control.split("=", 1)[1]).touch()
        process = FakeProcess()
        processes.append(process)
        return process

    return process_factory


def _ok_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    # ``ssh -O forward`` creates the local socket; emulate that side effect.
    forward = command[command.index("-L") + 1]
    if forward.startswith("/"):
        Path(forward.split(":", 1)[0]).touch()
    return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")


@pytest.fixture(autouse=True)
def _fake_podman_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport_module, "PodmanClient", FakeClient)


def test_transport_default_socket_paths_fit_macos_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[list[str]] = []
    host = "h" * 63
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory([], commands))
    transport = PodmanTransport({host})

    try:
        transport.client(host)

        command = commands[0]
        control_option = next(value for value in command if value.startswith("ControlPath="))
        control_path = control_option.split("=", 1)[1]
        podman_socket_path = command[command.index("-L") + 1].split(":", 1)[0]
        assert transport.runtime_dir.parent == Path("/tmp")
        # OpenSSH binds through ``<ControlPath>.<16 random chars>``.
        assert len(os.fsencode(f"{control_path}.{'x' * 16}")) < 104
        assert len(os.fsencode(podman_socket_path)) < 104
        assert host not in control_path
        assert host not in podman_socket_path
    finally:
        transport.close()


def test_tunnel_diagnostics_do_not_block_startup_or_running_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    popen = subprocess.Popen
    control_path = tmp_path / "control.sock"
    completed_path = tmp_path / "completed"

    def start(_command: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        return popen(
            [
                sys.executable,
                "-c",
                "import os, pathlib, sys, time; "
                "os.write(2, b'x' * 2097152); "
                "pathlib.Path(sys.argv[1]).touch(); "
                "os.write(2, b'y' * 2097152); "
                "pathlib.Path(sys.argv[2]).touch(); "
                "time.sleep(30)",
                str(control_path),
                str(completed_path),
            ],
            **kwargs,  # type: ignore[arg-type]
        )

    monkeypatch.setattr(transport_module.subprocess, "Popen", start)
    monkeypatch.setattr(transport_module, "_START_TIMEOUT", 5)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    process = None
    try:
        process = transport._start_tunnel(control_path, "home", "unused", [])
        deadline = time.monotonic() + 5
        while not completed_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert completed_path.exists()
        assert process.poll() is None
        stderr_path = control_path.with_suffix(".stderr")
        assert stderr_path.stat().st_size == 4194304
        assert stat.S_IMODE(stderr_path.stat().st_mode) == 0o600
        assert transport._tunnel_stderr(control_path) == "y" * 65536
    finally:
        if process is not None:
            transport._stop(process)
        transport.close()


def test_transport_reuses_live_master_and_rebuilds_dead_master(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    clients: list[FakeClient] = []

    def client_factory(*, base_url: str, timeout: float | None = None) -> FakeClient:
        client = FakeClient(base_url, timeout)
        clients.append(client)
        return client

    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(transport_module, "PodmanClient", client_factory)
    transport = PodmanTransport(
        {"home"},
        runtime_parent=tmp_path,
    )

    first = transport.client("home")
    second = transport.client("home")
    assert len(processes) == 1
    assert first is second

    processes[0].return_code = 255
    third = transport.client("home")
    assert len(processes) == 2
    assert third is not first
    assert clients[0].closed is True

    transport.close()
    assert clients[1].closed is True


def test_transport_serializes_master_startup_across_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_factory_entered = Event()
    release_first_factory = Event()
    second_call_started = Event()
    second_factory_entered = Event()
    processes: list[FakeProcess] = []

    def process_factory(command: list[str], **_kwargs: object) -> FakeProcess:
        host = command[-1]
        if host == "first":
            first_factory_entered.set()
            assert release_first_factory.wait(timeout=2)
        else:
            second_factory_entered.set()
        control = next(token for token in command if token.startswith("ControlPath="))
        Path(control.split("=", 1)[1]).touch()
        process = FakeProcess()
        processes.append(process)
        return process

    monkeypatch.setattr(transport_module.subprocess, "Popen", process_factory)
    transport = PodmanTransport(
        {"first", "second"},
        runtime_parent=tmp_path,
    )

    def connect_second() -> object:
        second_call_started.set()
        return transport.client("second")

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(transport.client, "first")
        first_started = first_factory_entered.wait(timeout=2)
        if not first_started:
            release_first_factory.set()
        assert first_started

        second = executor.submit(connect_second)
        second_started = second_call_started.wait(timeout=2)
        try:
            assert second_started
            assert not second_factory_entered.wait(timeout=0.1)
        finally:
            release_first_factory.set()

        first.result(timeout=2)
        second.result(timeout=2)

    assert second_factory_entered.is_set()
    transport.close()
    assert all(process.terminated for process in processes)


def test_transport_reuses_workspace_agent_forward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    forward_commands: list[list[str]] = []

    def run_factory(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        forward_commands.append(command)
        return _ok_run(command, **kwargs)

    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(transport_module.subprocess, "run", run_factory)
    transport = PodmanTransport(
        {"home"},
        runtime_parent=tmp_path,
    )
    transport.client("home")
    remote_socket = "/home/x/codespace/workspaces/codespace/debug/control/agent.sock"

    first = transport.forward_socket("home", remote_socket)
    second = transport.forward_socket("home", remote_socket)

    assert first == second
    assert first.name.startswith("agent-")
    # Only one ``ssh -O forward`` runs; the second call reuses the live forward.
    assert len(forward_commands) == 1
    command = forward_commands[0]
    assert command[:3] == ["ssh", "-O", "forward"]
    assert command[-2] == f"{first}:{remote_socket}"

    transport.close()
    assert processes[0].terminated is True


def test_tcp_forward_reuses_serializes_and_rebuilds_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []
    processes: list[FakeProcess] = []
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes, commands))
    transport = PodmanTransport(
        {"home"},
        runtime_parent=tmp_path,
    )

    def connect(connection_id: str = "container-1") -> int:
        return transport.forward_tcp(
            "home",
            "workspace",
            port=8005,
            options=["-F", "/tmp/workspace.conf", "-o", "Port=22000"],
            connection_id=connection_id,
        )

    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            ports = list(executor.map(lambda _: connect(), range(4)))
        assert len(set(ports)) == 1
        assert 40000 <= ports[0] <= 40099
        assert len(processes) == 1
        command = commands[0]
        assert command[-3:] == ["-L", f"127.0.0.1:{ports[0]}:127.0.0.1:8005", "workspace"]
        assert command[:2] == ["ssh", "-N"]
        assert "ControlPersist=no" in command
        assert "ExitOnForwardFailure=yes" in command
        assert "GatewayPorts=no" in command
        assert "BatchMode=yes" in command
        assert "/tmp/workspace.conf" in command
        assert "Port=22000" in command

        connect("container-2")
        assert processes[0].terminated
        assert len(processes) == 2

        processes[1].return_code = 255
        connect("container-2")
        assert len(processes) == 3

        transport.close_tcp("home", "container-2")
        assert processes[2].terminated
        transport.close_tcp("home", "container-2")
        connect("container-2")
    finally:
        transport.close()
    assert processes[-1].terminated
    assert not transport.runtime_dir.exists()
    with pytest.raises(TransportError, match="closed"):
        connect()


@pytest.mark.parametrize(
    ("host_ip", "remote"),
    [
        ("0.0.0.0", "127.0.0.1"),
        ("::", "[::1]"),
        ("192.0.2.42", "192.0.2.42"),
        ("fd00::42", "[fd00::42]"),
    ],
)
def test_published_port_forwards_through_host_alias_and_reuses_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host_ip: str, remote: str
) -> None:
    commands: list[list[str]] = []
    processes: list[FakeProcess] = []
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))

    def forward(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        return _ok_run(command, **kwargs)

    monkeypatch.setattr(transport_module.subprocess, "run", forward)
    transport = PodmanTransport({"h100"}, runtime_parent=tmp_path)
    publication = PublishedPort(target=8040, published=43040, host_ip=host_ip)
    try:
        port = transport.forward_published_port("h100", publication, connection_id="container")
        assert (
            transport.forward_published_port("h100", publication, connection_id="container") == port
        )
        assert len(commands) == 1
        assert len(processes) == 1
        assert commands[0][:3] == ["ssh", "-O", "forward"]
        assert commands[0][-3:] == ["-L", f"127.0.0.1:{port}:{remote}:43040", "h100"]
        with pytest.raises(TransportError, match="only supports TCP"):
            transport.forward_published_port(
                "h100",
                publication.model_copy(update={"protocol": "udp"}),
                connection_id="container",
            )
    finally:
        transport.close()


def test_inventory_retention_only_closes_stale_container_listeners_on_its_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    try:
        for host, port, connection_id in [
            ("home", 43001, "running"),
            ("home", 43002, "removed"),
            ("home", 43003, "removed"),
            ("other", 43002, "removed"),
        ]:
            transport.forward_tcp(
                host, f"workspace-{host}", port=port, options=[], connection_id=connection_id
            )
        transport.retain_tcp("home", ["running"])
        assert [p.terminated for p in processes] == [False, True, True, False]
        transport.close_tcp("home", "running")
        assert [p.terminated for p in processes] == [True, True, True, False]
    finally:
        transport.close()


def test_published_listeners_share_master_but_keep_container_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    cancelled: list[str] = []

    def control(route: SSHRoute, action: str, forward: str) -> None:
        if action == "cancel":
            cancelled.append(forward)

    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    monkeypatch.setattr(transport, "_control_forward", control)
    try:
        client = transport.client("home")
        kept = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
        removed = PublishedPort(target=8030, published=43030, host_ip="127.0.0.1")
        kept_port = transport.forward_published_port("home", kept, connection_id="kept")
        removed_port = transport.forward_published_port("home", removed, connection_id="removed")
        transport.forward_published_port("other", removed, connection_id="removed")
        assert len(processes) == 2
        transport.retain_tcp("home", ["kept"])
        assert cancelled == [f"127.0.0.1:{removed_port}:127.0.0.1:43030"]
        assert transport.client("home") is client
        assert not any(process.terminated for process in processes)
        assert transport.forward_published_port("home", kept, connection_id="kept") == kept_port
        transport.close_tcp("home", "kept")
        transport.close_tcp("home", "kept")
        assert len(cancelled) == 2
        assert not any(process.terminated for process in processes)
    finally:
        transport.close()
    assert all(process.terminated for process in processes)


def test_published_listener_replacement_and_dead_master_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    cancelled: list[str] = []

    def control(route: SSHRoute, action: str, forward: str) -> None:
        if action == "cancel":
            cancelled.append(forward)

    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(transport, "_control_forward", control)
    publication = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
    try:
        assert not transport.has_disconnected_connections()
        transport.forward_published_port("home", publication, connection_id="old")
        expected_port = transport.forward_published_port("home", publication, connection_id="new")
        assert not transport.has_disconnected_connections()
        assert len(cancelled) == 1
        assert len(processes) == 1
        assert not processes[0].terminated
        processes[0].return_code = 255
        assert transport.has_disconnected_connections()
        port = transport.forward_published_port("home", publication, connection_id="new")
        assert port == expected_port
        assert not transport.has_disconnected_connections()
        assert len(processes) == 2
        # A dead master's listener must not be cancelled on the replacement socket.
        assert len(cancelled) == 1
        assert transport.forward_published_port("home", publication, connection_id="new") == port
    finally:
        transport.close()


@pytest.mark.parametrize("failure", ["startup", "forward", "collision"])
def test_reconnect_keeps_port_reservation_across_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    processes: list[FakeProcess] = []
    factory = _master_factory(processes)
    failing = False
    forwards: list[str] = []

    def start(command: list[str], **kwargs: object) -> FakeProcess:
        process = factory(command, **kwargs)
        if failing and failure == "startup":
            process.return_code = 255
            cast(BinaryIO, kwargs["stderr"]).write(b"Connection refused")
        return process

    def control(_route: SSHRoute, _action: str, forward: str) -> None:
        forwards.append(forward)
        if failing and failure != "startup":
            raise TransportError("forward failed")

    monkeypatch.setattr(transport_module.subprocess, "Popen", start)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(transport, "_control_forward", control)
    publication = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
    try:
        port = transport.forward_published_port("home", publication, connection_id="container")
        processes[0].return_code = 255
        failing = True
        if failure == "collision":
            monkeypatch.setattr(transport, "_port_available", lambda candidate: candidate != port)
        for _ in range(2):
            with pytest.raises(TransportError):
                transport.forward_published_port("home", publication, connection_id="container")
            assert transport.has_disconnected_connections()
            assert [entry.local_port for entry in transport._tcp_forwards.values()] == [port]
        failing = False
        assert (
            transport.forward_published_port("home", publication, connection_id="container") == port
        )
        assert not transport.has_disconnected_connections()
        assert all(item == f"127.0.0.1:{port}:127.0.0.1:43040" for item in forwards)
    finally:
        transport.close()


def test_master_recovery_replaces_only_its_workspace_proxies_and_keeps_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    try:
        transport.client("home")
        transport.client("other")
        home_port = transport.forward_tcp(
            "home", "workspace-home", port=8005, options=[], connection_id="home-container"
        )
        other_port = transport.forward_tcp(
            "other", "workspace-other", port=8005, options=[], connection_id="other-container"
        )
        processes[0].return_code = 255
        assert transport.has_disconnected_connections()
        transport.client("home")
        assert processes[2].terminated
        assert not processes[1].terminated
        assert not processes[3].terminated
        assert (
            transport.forward_tcp(
                "home", "workspace-home", port=8005, options=[], connection_id="home-container"
            )
            == home_port
        )
        assert not transport.has_disconnected_connections()
        processes[-1].return_code = 255
        assert transport.has_disconnected_connections()
        assert (
            transport.forward_tcp(
                "home", "workspace-home", port=8005, options=[], connection_id="home-container"
            )
            == home_port
        )
        assert (
            transport.forward_tcp(
                "other", "workspace-other", port=8005, options=[], connection_id="other-container"
            )
            == other_port
        )
        assert not processes[3].terminated
    finally:
        transport.close()


def test_published_listener_cancel_failure_preserves_tracking_and_master(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    fail_cancel = True

    def control(route: SSHRoute, action: str, forward: str) -> None:
        if action == "cancel" and fail_cancel:
            raise TransportError("cancel failed")

    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(transport, "_control_forward", control)
    publication = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
    try:
        port = transport.forward_published_port("home", publication, connection_id="container")
        with pytest.raises(TransportError, match="cancel failed"):
            transport.close_tcp("home", "container")
        assert (
            transport.forward_published_port("home", publication, connection_id="container") == port
        )
        assert not processes[0].terminated
        fail_cancel = False
        transport.close_tcp("home", "container")
        assert not transport._tcp_forwards
    finally:
        transport.close()


@pytest.mark.parametrize("collision", [False, True])
def test_published_listener_only_retries_verified_bind_collisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, collision: bool
) -> None:
    processes: list[FakeProcess] = []
    attempts = 0
    occupied_port: int | None = None

    def control(route: SSHRoute, action: str, forward: str) -> None:
        nonlocal attempts, occupied_port
        attempts += 1
        if not collision or attempts == 1:
            if collision:
                occupied_port = int(forward.split(":")[1])
            raise TransportError("mux forward failed")

    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(transport, "_control_forward", control)
    monkeypatch.setattr(transport, "_port_available", lambda port: port != occupied_port)
    publication = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
    try:
        if collision:
            assert (
                40000
                <= transport.forward_published_port("home", publication, connection_id="c")
                <= 40099
            )
            assert attempts == 2
        else:
            for _ in range(2):
                with pytest.raises(TransportError, match="mux forward failed"):
                    transport.forward_published_port("home", publication, connection_id="c")
                assert not transport._tcp_forwards
            assert attempts == 2
        assert len(processes) == 1
        assert not processes[0].terminated
    finally:
        transport.close()


def test_tcp_forwards_isolate_ports_workspaces_and_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport(
        {"home", "other"},
        runtime_parent=tmp_path,
    )
    ports = []
    try:
        for host, destination, port in [
            ("home", "first", 8005),
            ("home", "first", 8080),
            ("home", "second", 8005),
            ("other", "first", 8005),
        ]:
            ports.append(
                transport.forward_tcp(
                    host, destination, port=port, options=[], connection_id=destination
                )
            )
        assert len(processes) == 4
        assert len(set(ports)) == 4
        assert not any(process.terminated for process in processes)
        transport.close_tcp("home", "first")
        assert all(process.terminated for process in processes[:2])
        assert not any(process.terminated for process in processes[2:])
    finally:
        transport.close()
    assert all(process.terminated for process in processes)


@pytest.mark.parametrize("available", [{40000, 40099}, {40099}, set()])
def test_tcp_port_pool_skips_occupied_ports_and_reports_exhaustion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, available: set[int]
) -> None:
    attempts: list[int] = []
    processes: list[FakeProcess] = []

    def bind(address: tuple[str, int]) -> None:
        host, port = address
        assert host == "127.0.0.1"
        attempts.append(port)
        if port not in available:
            raise OSError(errno.EADDRINUSE, "Address already in use")

    @contextmanager
    def probe() -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(bind=bind)

    monkeypatch.setattr(transport_module.socket, "socket", probe)
    monkeypatch.setattr(transport_module.SystemRandom, "shuffle", lambda self, ports: None)
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    try:
        for index, expected in enumerate(sorted(available)):
            assert (
                transport.forward_tcp(
                    "home" if index == 0 else "other",
                    f"workspace-{index}",
                    port=8005,
                    options=[],
                    connection_id=f"container-{index}",
                )
                == expected
            )
        with pytest.raises(
            TransportError, match="No available local SSH tunnel port in 40000-40099"
        ):
            transport.forward_tcp("other", "extra", port=8005, options=[], connection_id="extra")
        assert len(processes) == len(available)
        assert set(attempts) == set(range(40000, 40100))
        assert not any(process.terminated for process in processes)
    finally:
        transport.close()


@pytest.mark.parametrize("local_port", [None, 40000])
def test_tcp_forward_only_retries_local_bind_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, local_port: int | None
) -> None:
    processes: list[FakeProcess] = []
    factory = _master_factory(processes)

    def start(command: list[str], **kwargs: object) -> FakeProcess:
        process = factory(command, **kwargs)
        if len(processes) == 1:
            process.return_code = 255
            cast(BinaryIO, kwargs["stderr"]).write(
                b"bind [127.0.0.1]:40000: Address already in use\n"
                b"Could not request local forwarding."
            )
        return process

    monkeypatch.setattr(transport_module.subprocess, "Popen", start)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    try:
        if local_port is None:
            port = transport.forward_tcp(
                "home", "workspace", port=8005, options=[], connection_id="c"
            )
            assert 40000 <= port <= 40099
            assert len(processes) == 2
        else:
            with pytest.raises(TransportError, match="Address already in use"):
                transport.forward_tcp(
                    "home",
                    "workspace",
                    port=8005,
                    local_port=local_port,
                    options=[],
                    connection_id="c",
                )
            assert len(processes) == 1
            assert not list(transport.runtime_dir.glob("tcp-*.sock"))
    finally:
        transport.close()


def test_tcp_forward_replaces_conflicting_local_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []
    processes: list[FakeProcess] = []
    monkeypatch.setattr(transport_module.subprocess, "Popen", _master_factory(processes, commands))
    transport = PodmanTransport(
        {"home", "other"},
        runtime_parent=tmp_path,
    )

    try:
        transport.forward_tcp(
            "home",
            "workspace-home",
            port=3210,
            remote_host="10.88.0.1",
            local_port=3210,
            options=[],
            connection_id="home-service",
        )
        first_control = next(
            Path(value.split("=", 1)[1])
            for value in commands[0]
            if value.startswith("ControlPath=")
        )

        transport.forward_tcp(
            "other",
            "workspace-other",
            port=3210,
            remote_host="192.0.2.2",
            local_port=3210,
            options=[],
            connection_id="other-service",
        )

        assert len(processes) == 2
        assert processes[0].terminated is True
        assert processes[1].terminated is False
        assert not first_control.exists()
        assert commands[1][-3:] == ["-L", "127.0.0.1:3210:192.0.2.2:3210", "workspace-other"]
    finally:
        transport.close()


def test_tcp_forward_start_failure_is_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []

    def fail(command: list[str], **kwargs: object) -> FakeProcess:
        process = _master_factory(processes)(command, **kwargs)
        process.return_code = 255
        cast(BinaryIO, kwargs["stderr"]).write(b"Permission denied (publickey).")
        return process

    monkeypatch.setattr(transport_module.subprocess, "Popen", fail)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    try:
        for _ in range(2):
            with pytest.raises(TransportError, match="Permission denied"):
                transport.forward_tcp("home", "workspace", port=8005, options=[], connection_id="c")
        assert len(processes) == 2
        assert not list(transport.runtime_dir.glob("tcp-*.sock"))
    finally:
        transport.close()


def test_tcp_forward_timeout_terminates_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = FakeProcess()

    def start(*_args: object, **kwargs: object) -> FakeProcess:
        cast(BinaryIO, kwargs["stderr"]).write(b"authentication timed out")
        return process

    monkeypatch.setattr(transport_module, "_START_TIMEOUT", 0)
    monkeypatch.setattr(transport_module.subprocess, "Popen", start)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    try:
        with pytest.raises(
            TransportError,
            match=(
                "SSH master for 'workspace' did not create control socket "
                "within 0 seconds: authentication timed out"
            ),
        ):
            transport.forward_tcp("home", "workspace", port=8005, options=[], connection_id="c")
        assert process.terminated
    finally:
        transport.close()
