"""Tests for reusable system-SSH Podman socket forwards over one ControlMaster."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets bind wildcard addresses.

from __future__ import annotations

import errno
import os
import socket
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

from control.host import ssh as openssh
from control.host import transport as transport_module
from control.host.spec import PublishedPort
from control.host.ssh import SSHRoute, TransportError
from control.host.transport import PodmanTransport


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


@contextmanager
def _transport(parent: Path, hosts: set[str]) -> Iterator[PodmanTransport]:
    transport = PodmanTransport(hosts, runtime_parent=parent)
    try:
        yield transport
    finally:
        transport.close()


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
    if command[2] == "forward" and forward.startswith("/"):
        Path(forward.split(":", 1)[0]).touch()
    return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")


@pytest.fixture(autouse=True)
def _fake_podman_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport_module, "PodmanClient", FakeClient)
    monkeypatch.setattr(openssh.subprocess, "run", _ok_run)


def test_transport_default_socket_paths_fit_macos_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[list[str]] = []
    host = "h" * 63
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory([], commands))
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

    monkeypatch.setattr(openssh.subprocess, "Popen", start)
    monkeypatch.setattr(openssh, "_START_TIMEOUT", 5)
    session = openssh.start_session(control_path, "home", options=[])
    try:
        deadline = time.monotonic() + 5
        while not completed_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert completed_path.exists()
        assert session.is_running()
        stderr_path = control_path.with_suffix(".stderr")
        assert stderr_path.stat().st_size == 4194304
        assert stat.S_IMODE(stderr_path.stat().st_mode) == 0o600
        assert openssh._tunnel_stderr(control_path) == "y" * 65536
    finally:
        session.close()
    assert not stderr_path.exists()


def test_transport_reuses_live_master_and_rebuilds_dead_master(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    clients: list[FakeClient] = []

    def client_factory(*, base_url: str, timeout: float | None = None) -> FakeClient:
        client = FakeClient(base_url, timeout)
        clients.append(client)
        return client

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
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


def test_initial_connection_failure_needs_retry_but_unattempted_host_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    start = _master_factory(processes)

    def connect(command: list[str], **kwargs: object) -> FakeProcess:
        process = start(command, **kwargs)
        if len(processes) == 1:
            process.return_code = 255
            cast(BinaryIO, kwargs["stderr"]).write(b"Connection refused")
        return process

    monkeypatch.setattr(openssh.subprocess, "Popen", connect)
    with _transport(tmp_path, {"home", "other"}) as transport:
        assert transport.unavailable_hosts() == set()
        with pytest.raises(TransportError, match="Connection refused"):
            transport.client("home")
        assert transport.unavailable_hosts() == {"home"}
        transport.client("home")
        assert transport.unavailable_hosts() == set()


def test_shutdown_closes_other_masters_when_a_client_close_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport(["healthy", "broken"], runtime_parent=tmp_path)
    transport.client("healthy")
    broken = transport.client("broken")

    def fail_close() -> None:
        raise RuntimeError("client close failed")

    monkeypatch.setattr(broken, "close", fail_close)
    with pytest.raises(RuntimeError, match="client close failed"):
        transport.close()

    assert all(process.terminated for process in processes)
    assert not transport.runtime_dir.exists()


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

    monkeypatch.setattr(openssh.subprocess, "Popen", process_factory)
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

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(openssh.subprocess, "run", run_factory)
    transport = PodmanTransport(
        {"home"},
        runtime_parent=tmp_path,
    )
    transport.client("home")
    remote_socket = "/home/x/codespace/workspaces/codespace/debug/control/agent.sock"

    first = transport.forward_socket("home", remote_socket, connection_id="container")
    second = transport.forward_socket("home", remote_socket, connection_id="container")

    assert first == second
    assert first.name.startswith("agent-")
    # Only one ``ssh -O forward`` runs; the second call reuses the live forward.
    assert len(forward_commands) == 1
    command = forward_commands[0]
    assert command[:5] == ["ssh", "-O", "forward", "-F", "/dev/null"]
    assert command[-2] == f"{first}:{remote_socket}"

    transport.close()
    assert processes[0].terminated is True


def test_agent_listeners_follow_container_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    commands: list[list[str]] = []

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        return _ok_run(command, **kwargs)

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(openssh.subprocess, "run", run)
    with _transport(tmp_path, {"home"}) as transport:
        remote = "/workspace/control/agent.sock"
        path = transport.forward_socket("home", remote, connection_id="old")
        kept = transport.forward_socket("home", "/other/agent.sock", connection_id="kept")
        assert transport.forward_socket("home", remote, connection_id="new") == path
        transport.close_forwards("home", "old")
        assert path.exists()
        transport.retain_forwards("home", ["kept"])
        assert not path.exists()
        assert kept.exists()
        actions = [command[2] for command in commands if command[-2] == f"{path}:{remote}"]
        assert actions == ["forward", "cancel", "forward", "cancel"]
        assert len(processes) == 1
        assert not processes[0].terminated


def test_slow_mux_does_not_block_another_host_or_share_its_pending_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = Event()
    released = Event()

    def control(route: SSHRoute, action: str, _binding: str) -> None:
        if action == "forward" and route.host == "home":
            entered.set()
            assert released.wait(5)

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory([]))
    monkeypatch.setattr(openssh, "control_forward", control)
    monkeypatch.setattr(transport_module.SystemRandom, "shuffle", lambda self, ports: None)
    publication = PublishedPort(target=8005, published=43005, host_ip="127.0.0.1")
    with _transport(tmp_path, {"home", "other"}) as transport:
        monkeypatch.setattr(transport, "_port_available", lambda _port: True)
        transport.client("home")
        transport.client("other")

        def forward(host: str) -> int:
            return transport.forward_published_port(host, publication, connection_id="c")

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(forward, "home")
            try:
                assert entered.wait(2)
                assert executor.submit(transport.unavailable_hosts).result(timeout=2) == set()
                assert executor.submit(forward, "other").result(timeout=2) == 40001
            finally:
                released.set()
            assert first.result(timeout=2) == 40000


def test_tcp_forward_reuses_serializes_and_rebuilds_connections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []
    processes: list[FakeProcess] = []
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes, commands))
    transport = PodmanTransport(
        {"home"},
        runtime_parent=tmp_path,
    )

    def connect(connection_id: str = "container-1") -> int:
        return transport.forward_tcp(
            "home",
            "workspace",
            port=8005,
            workspace_options=lambda _route: ["-F", "/tmp/workspace.conf", "-o", "Port=22000"],
            connection_id=connection_id,
        )

    try:
        with ThreadPoolExecutor(max_workers=4) as executor:
            ports = list(executor.map(lambda _: connect(), range(4)))
        assert len(set(ports)) == 1
        assert 40000 <= ports[0] <= 40099
        assert len(processes) == 2
        command = commands[1]
        assert command[-1] == "workspace"
        assert "-L" not in command
        assert command[:2] == ["ssh", "-N"]
        assert "ControlPersist=no" in command
        assert "ExitOnForwardFailure=yes" in command
        assert "GatewayPorts=no" in command
        assert "BatchMode=yes" in command
        assert "/tmp/workspace.conf" in command
        assert "Port=22000" in command

        connect("container-2")
        assert processes[1].terminated
        assert len(processes) == 3

        processes[2].return_code = 255
        connect("container-2")
        assert len(processes) == 4

        transport.close_forwards("home", "container-2")
        assert processes[3].terminated
        transport.close_forwards("home", "container-2")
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
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))

    def forward(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(command)
        return _ok_run(command, **kwargs)

    monkeypatch.setattr(openssh.subprocess, "run", forward)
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
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    try:
        for host, port, connection_id in [
            ("home", 43001, "running"),
            ("home", 43002, "removed"),
            ("home", 43003, "removed"),
            ("other", 43002, "removed"),
        ]:
            transport.forward_tcp(
                host,
                f"workspace-{host}",
                port=port,
                workspace_options=lambda _route: [],
                connection_id=connection_id,
            )
        transport.retain_forwards("home", ["running"])
        assert [p.terminated for p in processes] == [False, False, True, False, False]
        transport.close_forwards("home", "running")
        assert [p.terminated for p in processes] == [False, True, True, False, False]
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

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    monkeypatch.setattr(openssh, "control_forward", control)
    try:
        client = transport.client("home")
        kept = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
        removed = PublishedPort(target=8030, published=43030, host_ip="127.0.0.1")
        kept_port = transport.forward_published_port("home", kept, connection_id="kept")
        removed_port = transport.forward_published_port("home", removed, connection_id="removed")
        transport.forward_published_port("other", removed, connection_id="removed")
        assert len(processes) == 2
        transport.retain_forwards("home", ["kept"])
        assert cancelled == [f"127.0.0.1:{removed_port}:127.0.0.1:43030"]
        assert transport.client("home") is client
        assert not any(process.terminated for process in processes)
        assert transport.forward_published_port("home", kept, connection_id="kept") == kept_port
        transport.close_forwards("home", "kept")
        transport.close_forwards("home", "kept")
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

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(openssh, "control_forward", control)
    publication = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
    try:
        assert transport.unavailable_hosts() == set()
        transport.forward_published_port("home", publication, connection_id="old")
        expected_port = transport.forward_published_port("home", publication, connection_id="new")
        assert transport.unavailable_hosts() == set()
        assert len(cancelled) == 1
        assert len(processes) == 1
        assert not processes[0].terminated
        processes[0].return_code = 255
        assert transport.unavailable_hosts() == {"home"}
        port = transport.forward_published_port("home", publication, connection_id="new")
        assert port == expected_port
        assert transport.unavailable_hosts() == set()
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

    monkeypatch.setattr(openssh.subprocess, "Popen", start)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(openssh, "control_forward", control)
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
            assert transport.unavailable_hosts() == {"home"}
        failing = False
        assert (
            transport.forward_published_port("home", publication, connection_id="container") == port
        )
        assert transport.unavailable_hosts() == set()
        assert all(item == f"127.0.0.1:{port}:127.0.0.1:43040" for item in forwards)
    finally:
        transport.close()


def test_workspaces_reconnect_once_and_keep_each_port_reserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    fail = False

    def control(route: SSHRoute, action: str, _binding: str) -> None:
        if fail and route.host == "workspace" and action == "forward":
            raise TransportError("mux disconnected")

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(openssh, "control_forward", control)
    monkeypatch.setattr(transport_module.SystemRandom, "shuffle", lambda self, ports: None)
    with _transport(tmp_path, {"home", "other"}) as transport:
        monkeypatch.setattr(transport, "_port_available", lambda _port: True)

        def forward(port: int) -> int:
            return transport.forward_tcp(
                "home",
                "workspace",
                port=port,
                connection_id="c",
                workspace_options=lambda _route: [],
            )

        assert [forward(8005), forward(8006)] == [40000, 40001]
        assert len(processes) == 2
        processes[1].return_code = 255
        fail = True
        with pytest.raises(TransportError, match="mux disconnected"):
            forward(8005)
        assert transport.unavailable_hosts() == {"home"}
        assert transport.forward_tcp("other", "other", port=8005, connection_id="other") == 40002
        fail = False
        assert [forward(8005), forward(8006)] == [40000, 40001]
        assert len(processes) == 4
        assert transport.unavailable_hosts() == set()


def test_master_recovery_replaces_only_its_workspace_proxies_and_keeps_ports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    try:
        transport.client("home")
        transport.client("other")
        home_port = transport.forward_tcp(
            "home",
            "workspace-home",
            port=8005,
            workspace_options=lambda _route: [],
            connection_id="home-container",
        )
        other_port = transport.forward_tcp(
            "other",
            "workspace-other",
            port=8005,
            workspace_options=lambda _route: [],
            connection_id="other-container",
        )
        processes[0].return_code = 255
        assert transport.unavailable_hosts() == {"home"}
        transport.client("home")
        assert processes[2].terminated
        assert not processes[1].terminated
        assert not processes[3].terminated
        assert (
            transport.forward_tcp(
                "home",
                "workspace-home",
                port=8005,
                workspace_options=lambda _route: [],
                connection_id="home-container",
            )
            == home_port
        )
        assert transport.unavailable_hosts() == set()
        processes[-1].return_code = 255
        assert transport.unavailable_hosts() == {"home"}
        assert (
            transport.forward_tcp(
                "home",
                "workspace-home",
                port=8005,
                workspace_options=lambda _route: [],
                connection_id="home-container",
            )
            == home_port
        )
        assert (
            transport.forward_tcp(
                "other",
                "workspace-other",
                port=8005,
                workspace_options=lambda _route: [],
                connection_id="other-container",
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

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(openssh, "control_forward", control)
    publication = PublishedPort(target=8040, published=43040, host_ip="127.0.0.1")
    try:
        port = transport.forward_published_port("home", publication, connection_id="container")
        with pytest.raises(TransportError, match="cancel failed"):
            transport.close_forwards("home", "container")
        assert (
            transport.forward_published_port("home", publication, connection_id="container") == port
        )
        assert not processes[0].terminated
        fail_cancel = False
        transport.close_forwards("home", "container")
        assert not transport.unavailable_hosts()
    finally:
        transport.close()


def test_cancel_retry_releases_a_listener_already_removed_by_openssh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    attempts = 0

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal attempts
        if command[2] != "cancel":
            return _ok_run(command, **kwargs)
        attempts += 1
        if attempts == 1:
            raise subprocess.TimeoutExpired(command, 30)
        return subprocess.CompletedProcess(
            command,
            0,
            stderr=(
                b"mux_client_forward: forwarding request failed: port not forwarded\n"
                b"muxclient: master cancel forward request failed\n"
            ),
        )

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(openssh.subprocess, "run", run)
    monkeypatch.setattr(transport_module.SystemRandom, "shuffle", lambda self, ports: None)
    with _transport(tmp_path, {"home"}) as transport:
        old = transport.forward_tcp("home", "home", port=8005, connection_id="old")
        keep = transport.forward_tcp("home", "home", port=8006, connection_id="keep")
        with pytest.raises(TransportError, match="timed out"):
            transport.close_forwards("home", "old")

        transport.retain_forwards("home", {"keep"})

        assert transport.forward_tcp("home", "home", port=8006, connection_id="keep") == keep
        assert transport.forward_tcp("home", "home", port=8005, connection_id="new") == old
        assert len(processes) == 1
        assert not processes[0].terminated


def test_mux_cancel_reports_master_errors_even_when_ssh_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        openssh.subprocess,
        "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(
            command,
            0,
            stderr=(
                b"mux_client_forward: forwarding request failed: port not found\n"
                b"muxclient: master cancel forward request failed\n"
            ),
        ),
    )
    with pytest.raises(TransportError, match="port not found"):
        openssh.control_forward(SSHRoute("home", Path("/tmp/master.sock")), "cancel", "a:b")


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

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    monkeypatch.setattr(openssh, "control_forward", control)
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
                assert not transport.unavailable_hosts()
            assert attempts == 2
        assert len(processes) == 1
        assert not processes[0].terminated
    finally:
        transport.close()


def test_tcp_forwards_isolate_ports_workspaces_and_hosts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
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
                    host,
                    destination,
                    port=port,
                    workspace_options=lambda _route: [],
                    connection_id=destination,
                )
            )
        assert len(processes) == 5  # Two Host masters and three Workspace masters.
        assert len(set(ports)) == 4
        assert not any(process.terminated for process in processes)
        transport.close_forwards("home", "first")
        assert [process.terminated for process in processes] == [False, True, False, False, False]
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

    def setsockopt(level: int, option: int, value: int) -> None:
        assert (level, option, value) == (socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    @contextmanager
    def probe() -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(bind=bind, setsockopt=setsockopt)

    monkeypatch.setattr(transport_module.socket, "socket", probe)
    monkeypatch.setattr(transport_module.SystemRandom, "shuffle", lambda self, ports: None)
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home", "other"}, runtime_parent=tmp_path)
    try:
        for index, expected in enumerate(sorted(available)):
            assert (
                transport.forward_tcp(
                    "home" if index == 0 else "other",
                    "home" if index == 0 else "other",
                    port=8005,
                    connection_id=f"container-{index}",
                )
                == expected
            )
        with pytest.raises(
            TransportError, match="No available local SSH tunnel port in 40000-40099"
        ):
            transport.forward_tcp("other", "other", port=8006, connection_id="extra")
        assert len(processes) == (2 if available else 1)
        assert set(attempts) == set(range(40000, 40100))
        assert not any(process.terminated for process in processes)
    finally:
        transport.close()


def test_fixed_publications_keep_their_ports_regardless_of_host_scan_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory([]))
    monkeypatch.setattr(PodmanTransport, "_port_available", staticmethod(lambda _port: True))
    monkeypatch.setattr(transport_module.SystemRandom, "shuffle", lambda self, ports: None)
    publication = PublishedPort(target=8040, published=48040, host_ip="127.0.0.1")
    pins = {"home": 40000, "other": 50010}

    for order in [("home", "other"), ("other", "home")]:
        transport = PodmanTransport(pins.keys(), runtime_parent=tmp_path, fixed_ports=pins.values())
        try:
            assert (
                transport.forward_tcp("home", "home", port=8000, connection_id="service") == 40001
            )
            for host in order:
                assert (
                    transport.forward_published_port(
                        host, publication, connection_id=host, local_port=pins[host]
                    )
                    == pins[host]
                )
        finally:
            transport.close()


def test_occupied_fixed_port_does_not_fall_back_to_a_different_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory([]))
    attempts = []

    def available(port: int) -> bool:
        attempts.append(port)
        return port != 50010

    with _transport(tmp_path, {"home"}) as transport:
        monkeypatch.setattr(transport, "_port_available", available)
        with pytest.raises(TransportError, match="Local SSH tunnel port 50010 is already in use"):
            transport.forward_tcp(
                "home", "home", port=48040, connection_id="workspace", local_port=50010
            )
        assert attempts == [50010]


def test_fixed_forward_can_rebind_after_previous_listener_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory([]))
    publication = PublishedPort(target=8040, published=48040, host_ip="127.0.0.1")
    with _transport(tmp_path, {"home"}) as transport:
        with socket.socket() as listener, socket.socket() as client:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            listener.listen()

            def forward() -> int:
                return transport.forward_published_port(
                    "home", publication, connection_id="workspace", local_port=port
                )

            with pytest.raises(
                TransportError, match=f"Local SSH tunnel port {port} is already in use"
            ):
                forward()
            client.connect(("127.0.0.1", port))
            connection, _ = listener.accept()
            # The server closes first, leaving its local port in TIME_WAIT.
            connection.close()
            assert client.recv(1) == b""

        assert forward() == port


def test_workspace_port_bind_failure_preserves_other_listeners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    bindings: list[str] = []

    def control(_route: SSHRoute, action: str, binding: str) -> None:
        if action == "forward":
            bindings.append(binding)
            if binding.endswith(":8006"):
                raise TransportError("cannot open second listener")

    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    monkeypatch.setattr(openssh, "control_forward", control)
    with _transport(tmp_path, {"home"}) as transport:

        def forward(port: int) -> int:
            return transport.forward_tcp(
                "home",
                "workspace",
                port=port,
                workspace_options=lambda _route: [],
                connection_id="c",
            )

        port = forward(8005)
        with pytest.raises(TransportError, match="cannot open second listener"):
            forward(8006)
        assert forward(8005) == port
        assert len(bindings) == 2
        assert len(processes) == 2
        assert not any(process.terminated for process in processes)


def test_workspace_proxy_is_replaced_when_endpoint_owner_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []
    monkeypatch.setattr(openssh.subprocess, "Popen", _master_factory(processes))
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    try:
        for owner in ("old-container", "new-container"):
            transport.forward_tcp(
                "home",
                "workspace",
                port=8005,
                workspace_options=lambda _route: [],
                connection_id=owner,
            )
        transport.close_forwards("home", "old-container")

        assert [p.terminated for p in processes] == [False, True, False]
    finally:
        transport.close()


def test_tcp_forward_start_failure_is_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    processes: list[FakeProcess] = []

    def fail(command: list[str], **kwargs: object) -> FakeProcess:
        process = _master_factory(processes)(command, **kwargs)
        if command[-1] == "workspace":
            process.return_code = 255
            cast(BinaryIO, kwargs["stderr"]).write(b"Permission denied (publickey).")
        return process

    monkeypatch.setattr(openssh.subprocess, "Popen", fail)
    transport = PodmanTransport({"home"}, runtime_parent=tmp_path)
    try:
        for _ in range(2):
            with pytest.raises(TransportError, match="Permission denied"):
                transport.forward_tcp(
                    "home",
                    "workspace",
                    port=8005,
                    workspace_options=lambda _route: [],
                    connection_id="c",
                )
        assert len(processes) == 3
        assert not list(transport.runtime_dir.glob("workspace-*.sock"))
    finally:
        transport.close()


def test_tcp_forward_timeout_terminates_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = FakeProcess()

    def start(*_args: object, **kwargs: object) -> FakeProcess:
        cast(BinaryIO, kwargs["stderr"]).write(b"authentication timed out")
        return process

    monkeypatch.setattr(openssh, "_START_TIMEOUT", 0)
    monkeypatch.setattr(openssh.subprocess, "Popen", start)
    with pytest.raises(
        TransportError,
        match=(
            "SSH master for 'workspace' did not create control socket "
            "within 0 seconds: authentication timed out"
        ),
    ):
        openssh.start_session(tmp_path / "control.sock", "workspace", options=[])
    assert process.terminated
