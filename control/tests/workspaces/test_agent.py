"""Tests for the fixed HTTP Workspace agent client."""

# ruff: noqa: S603, S607

from __future__ import annotations

import json
import os
import socket
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from control.host.ssh import TransportError
from control.operations import describe_error
from control.workspaces import agent


@pytest.fixture
def responses() -> list[httpx.Response]:
    return []


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, responses: list[httpx.Response]
) -> agent.WorkspaceAgentClient:
    monkeypatch.setattr(
        httpx,
        "HTTPTransport",
        lambda **_kwargs: httpx.MockTransport(lambda _request: responses[-1]),
    )
    return agent.WorkspaceAgentClient(lambda: 8089)


def test_invalid_response_is_rejected(
    client: agent.WorkspaceAgentClient,
    monkeypatch: pytest.MonkeyPatch,
    responses: list[httpx.Response],
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(agent.time, "sleep", sleeps.append)
    responses.append(
        httpx.Response(200, json={"state": "awaiting-provider", "error": "unexpected error"})
    )

    with pytest.raises(agent.AgentError, match="invalid status") as caught:
        client.wait_for("ready", timeout=1)

    assert isinstance(caught.value.__cause__, ValidationError)
    assert sleeps == []


def test_invalid_git_state_is_not_treated_as_clean(
    client: agent.WorkspaceAgentClient,
    responses: list[httpx.Response],
) -> None:
    responses.append(httpx.Response(200, json={"unpushed": False}))

    with pytest.raises(agent.AgentError, match="invalid Git state") as caught:
        client.git_state()

    assert isinstance(caught.value.__cause__, ValidationError)


def test_provider_authorization_rejects_invalid_response(
    client: agent.WorkspaceAgentClient, responses: list[httpx.Response]
) -> None:
    responses.append(httpx.Response(200, json={"authorized": True}))

    with pytest.raises(agent.AgentError, match="invalid authorization response"):
        client.authorize_provider()


def test_malformed_http_error_is_rejected(
    client: agent.WorkspaceAgentClient,
    responses: list[httpx.Response],
) -> None:
    responses.append(httpx.Response(409, json={"error": "wrong schema"}))

    with pytest.raises(agent.AgentError, match="invalid error response"):
        client.git_state()


def test_wait_retries_connection_failures_and_bootstrap_progress(
    client: agent.WorkspaceAgentClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[str] = []
    sleeps: list[float] = []
    responses = iter(
        [
            agent.AgentUnavailable("endpoint not ready"),
            agent.BootstrapStatus(state="starting", error=None),
            agent.BootstrapStatus(state="awaiting-provider", error=None),
        ]
    )

    def status() -> agent.AgentStatus:
        attempts.append("status")
        response = next(responses)
        if isinstance(response, agent.AgentUnavailable):
            raise response
        return response

    monkeypatch.setattr(client, "status", status)
    monkeypatch.setattr(agent.time, "sleep", sleeps.append)

    client.wait_for("awaiting-provider", timeout=1)
    assert len(attempts) == 3
    assert len(sleeps) == 2


def test_wait_resolves_port_again_after_ssh_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = iter([8001, None, 8002])

    def resolve() -> int:
        port = next(routes)
        if port is None:
            raise TransportError("SSH master is reconnecting")
        return port

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.port == 8001:
            raise httpx.ConnectError("old listener disconnected", request=request)
        assert request.url.port == 8002
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"state": "ready", "error": None})

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_kwargs: httpx.MockTransport(respond))
    monkeypatch.setattr(agent.time, "sleep", lambda _seconds: None)

    client = agent.WorkspaceAgentClient(resolve)
    client.wait_for("ready", timeout=1)


def test_wait_remains_bounded(
    client: agent.WorkspaceAgentClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter([0.0, 0.0, 2.0])
    sleeps: list[float] = []
    monkeypatch.setattr(agent.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(agent.time, "sleep", sleeps.append)
    monkeypatch.setattr(
        client,
        "status",
        lambda: agent.BootstrapStatus(state="starting", error=None),
    )

    with pytest.raises(agent.AgentUnavailable, match="did not reach 'ready'"):
        client.wait_for("ready", timeout=1)

    assert len(sleeps) == 1


@pytest.mark.parametrize("content", [b"not-json", b"\xff"])
def test_invalid_json_fails_without_retry(
    client: agent.WorkspaceAgentClient,
    responses: list[httpx.Response],
    monkeypatch: pytest.MonkeyPatch,
    content: bytes,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(agent.time, "sleep", sleeps.append)
    response = httpx.Response(200, content=content)
    responses.append(response)

    with pytest.raises(agent.AgentError, match="invalid JSON"):
        client.wait_for("ready", timeout=1)

    assert sleeps == []
    assert response.is_closed


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("oversized", agent.AgentError),
        ("read", agent.AgentUnavailable),
        ("interrupt", KeyboardInterrupt),
    ],
)
def test_stream_is_bounded_and_closed_on_failure(
    client: agent.WorkspaceAgentClient,
    responses: list[httpx.Response],
    failure: str,
    expected: type[BaseException],
) -> None:
    consumed: list[int] = []
    closed: list[bool] = []

    class Stream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for _ in range(20):
                consumed.append(8192)
                yield b"x" * 8192
                if failure == "read":
                    raise httpx.ReadTimeout("response stalled")
                if failure == "interrupt":
                    raise KeyboardInterrupt

        def close(self) -> None:
            closed.append(True)

    response = httpx.Response(200, stream=Stream())
    responses.append(response)
    with pytest.raises(expected) as caught:
        client.status()

    assert sum(consumed) <= 64 * 1024 + 8192
    assert closed == [True]
    assert response.is_closed
    if failure == "oversized":
        assert str(caught.value) == "workspace agent response exceeds 64 KiB"
        assert not isinstance(caught.value, agent.AgentUnavailable)
    elif failure == "read":
        assert isinstance(caught.value.__cause__, httpx.ReadTimeout)


def test_unavailable_tcp_listener() -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        client = agent.WorkspaceAgentClient(lambda: unused.getsockname()[1])
        with pytest.raises(agent.AgentUnavailable) as caught:
            client.status()
    assert isinstance(caught.value.__cause__, httpx.ConnectError)


@pytest.mark.parametrize("body", [b'{"credential":"sensitive","extra":true}', b"sensitive"])
def test_pairing_errors_do_not_retain_credentials(
    client: agent.WorkspaceAgentClient, responses: list[httpx.Response], body: bytes
) -> None:
    responses.append(httpx.Response(200, content=body))
    with pytest.raises(agent.AgentError) as caught:
        client.t3_pairing()
    assert "sensitive" not in describe_error(caught.value)
    assert caught.value.__context__ is None


@contextmanager
def running_image_agent(
    binary: Path,
    home: Path,
    sources: list[dict[str, object]],
) -> Iterator[agent.WorkspaceAgentClient]:
    home.mkdir(parents=True, exist_ok=True)
    helper = (
        Path(__file__).resolve().parents[3] / "remote/workspace/rootfs/opt/codespace/bin/checkout"
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with subprocess.Popen(
        [
            str(binary),
            "--listen",
            f"127.0.0.1:{port}",
            "--checkout",
            str(helper),
        ],
        env={
            **os.environ,
            "HOME": str(home),
            "CODESPACE_SOURCES": json.dumps(sources),
            "CODESPACE_OPEN_PATH": str(home / "open path"),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            yield agent.WorkspaceAgentClient(lambda: port)
        finally:
            process.terminate()
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            assert process.returncode == 0, stdout + stderr


def test_image_checkout_and_git_state_protocol(
    workspace_agent_binary: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent, "_POLL_INTERVAL", 0.01)
    remote = tmp_path / "remote"
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "init", "-q", str(remote)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(remote),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-qm",
            "initial",
        ],
        check=True,
    )
    sources: list[dict[str, object]] = [
        {"type": "git", "clone_url": str(remote), "checkout_path": str(checkout), "args": []}
    ]
    with running_image_agent(workspace_agent_binary, tmp_path, sources) as client:
        client.wait_for("ready", timeout=5)
        (checkout / "untracked.txt").write_text("local work\n")
        state = client.git_state()
        assert state.uncommitted and not state.unpushed
        assert any("untracked.txt" in detail for detail in state.detail)


def test_t3_pairing_over_agent_http(workspace_agent_binary: Path, tmp_path: Path) -> None:
    cli = tmp_path / ".local/opt/t3code/t3"
    cli.parent.mkdir(parents=True)
    cli.write_text("#!/bin/sh\nprintf '%s\\n' '{\"credential\":\"fixture-code\"}'\n")
    cli.chmod(0o755)

    with running_image_agent(workspace_agent_binary, tmp_path, []) as client:
        client.wait_for("ready", timeout=5)
        assert client.t3_pairing().get_secret_value() == "fixture-code"
