"""Tests for the fixed HTTP-over-UDS Workspace agent client."""

# ruff: noqa: S603, S607

from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from codespace.operations import describe_error
from codespace.workspaces import agent


@pytest.fixture
def responses() -> list[httpx.Response]:
    return []


@pytest.fixture
def client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, responses: list[httpx.Response]
) -> agent.WorkspaceAgentClient:
    monkeypatch.setattr(
        httpx,
        "HTTPTransport",
        lambda **_kwargs: httpx.MockTransport(lambda _request: responses[-1]),
    )
    return agent.WorkspaceAgentClient(tmp_path / "agent.sock")


def test_invalid_response_is_rejected(
    client: agent.WorkspaceAgentClient,
    monkeypatch: pytest.MonkeyPatch,
    responses: list[httpx.Response],
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(agent.time, "sleep", sleeps.append)
    responses.append(
        httpx.Response(200, json={"state": "awaiting-provider", "public_key": None, "error": None})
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


def test_wait_retries_socket_availability_and_bootstrap_progress(
    client: agent.WorkspaceAgentClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[str] = []
    sleeps: list[float] = []
    responses = iter(
        [
            agent.AgentUnavailable("socket not ready"),
            agent.BootstrapStatus(state="starting", public_key=None, error=None),
            agent.ProviderStatus(state="awaiting-provider", public_key="PUBLIC", error=None),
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

    ready = client.wait_for("awaiting-provider", timeout=1)

    assert ready.public_key == "PUBLIC"
    assert len(attempts) == 3
    assert len(sleeps) == 2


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
        lambda: agent.BootstrapStatus(state="starting", public_key=None, error=None),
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


def test_missing_socket_is_unavailable(tmp_path: Path) -> None:
    with pytest.raises(agent.AgentUnavailable) as caught:
        agent.WorkspaceAgentClient(tmp_path / "missing.sock").status()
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


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"password": "sensitive", "extra": True}),
        httpx.Response(200, json={"password": " "}),
        httpx.Response(200, content=b"sensitive"),
        httpx.Response(500, json={"detail": "sensitive"}),
    ],
)
def test_paseo_password_errors_do_not_retain_credentials(
    client: agent.WorkspaceAgentClient,
    responses: list[httpx.Response],
    response: httpx.Response,
) -> None:
    responses.append(response)
    with pytest.raises(agent.AgentError) as caught:
        client.paseo_password()
    assert "sensitive" not in describe_error(caught.value)
    assert caught.value.__context__ is None


@contextmanager
def running_image_agent(
    binary: Path,
    home: Path,
    sources: list[dict[str, object]],
    *,
    checkout: Path | None = None,
    environment: dict[str, str] | None = None,
) -> Iterator[agent.WorkspaceAgentClient]:
    home.mkdir(parents=True, exist_ok=True)
    helper = checkout or (
        Path(__file__).resolve().parents[2]
        / "platform/container/workspace/rootfs/opt/codespace/bin/checkout"
    )
    with tempfile.TemporaryDirectory(prefix="agent-", dir="/tmp") as directory:
        socket = Path(directory) / "agent.sock"
        with subprocess.Popen(
            [str(binary), "--socket", str(socket), "--checkout", str(helper)],
            env={
                **os.environ,
                "HOME": str(home),
                "CODESPACE_SOURCES": json.dumps(sources),
                "CODESPACE_OPEN_PATH": str(home / "open path"),
                **(environment or {}),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ) as process:
            try:
                yield agent.WorkspaceAgentClient(socket)
            finally:
                process.terminate()
                try:
                    stdout, stderr = process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise
                assert process.returncode == 0, stdout + stderr
                assert not socket.exists()


def test_image_empty_workspace_protocol(
    workspace_agent_binary: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    with running_image_agent(workspace_agent_binary, tmp_path, []) as client:
        assert client.wait_for("ready", timeout=5).model_dump() == {
            "state": "ready",
            "public_key": None,
            "error": None,
        }
        with pytest.raises(agent.AgentError, match="empty workspace"):
            client.git_state()
        with pytest.raises(agent.AgentError, match=r"failed \(409\)"):
            client.authorize_provider()
        with pytest.raises(agent.AgentError, match="could not issue a T3 pairing code"):
            client.t3_pairing()
        with pytest.raises(agent.AgentError, match="could not read the Paseo password"):
            client.paseo_password()


def test_image_paseo_password_protocol(workspace_agent_binary: Path, tmp_path: Path) -> None:
    secret = 'paseo?&=# +"/password'
    helper = tmp_path / ".local/bin/csecret"
    helper.parent.mkdir(parents=True)
    helper.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' {shlex.quote('  ' + secret + '  ')}\n")
    helper.chmod(0o755)
    with running_image_agent(workspace_agent_binary, tmp_path, []) as client:
        client.wait_for("ready", timeout=5)
        password = client.paseo_password()
        assert password.get_secret_value() == secret
        assert secret not in repr(password)


def test_image_checks_out_and_inspects_multiple_real_repositories(
    workspace_agent_binary: Path, tmp_path: Path
) -> None:
    sources: list[dict[str, object]] = []
    for index in range(2):
        remote = tmp_path / f"remote-{index}"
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
        sources.append(
            {
                "type": "git",
                "clone_url": str(remote),
                "checkout_path": str(tmp_path / f"checkout-{index}"),
                "args": [],
            }
        )
    with running_image_agent(workspace_agent_binary, tmp_path, sources) as client:
        client.wait_for("ready", timeout=5)
        assert client.git_state().model_dump() == {
            "unpushed": False,
            "uncommitted": False,
            "detail": [],
        }
        (tmp_path / "checkout-0/untracked.txt").write_text("local work\n")
        subprocess.run(
            [
                "git",
                "-C",
                str(tmp_path / "checkout-1"),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "commit",
                "--allow-empty",
                "-qm",
                "unpublished",
            ],
            check=True,
        )
        state = client.git_state()
        assert state.uncommitted and state.unpushed
        assert any("checkout-0" in detail for detail in state.detail)
        assert any("checkout-1" in detail for detail in state.detail)


@pytest.mark.parametrize("checkout_fails", [False, True])
def test_image_provider_lifecycle_over_real_socket(
    workspace_agent_binary: Path, tmp_path: Path, checkout_fails: bool
) -> None:
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh/git_deploy_key_ed25519.pub").write_text("ssh-ed25519 PUBLIC\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    git = bin_dir / "git"
    git.write_text("#!/usr/bin/env bash\nprintf 'Permission denied (publickey)' >&2\nexit 128\n")
    git.chmod(0o755)
    checkout = tmp_path / "checkout"
    checkout.write_text(
        "#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" >checkout-args\n"
        + ("printf 'checkout failed' >&2\nexit 42\n" if checkout_fails else "")
    )
    checkout.chmod(0o755)
    sources: list[dict[str, object]] = [
        {
            "type": "github",
            "clone_url": "git@example.com:owner/repo.git",
            "checkout_path": "/workspace/repo",
            "args": ["--depth=1"],
        }
    ]
    with running_image_agent(
        workspace_agent_binary,
        tmp_path,
        sources,
        checkout=checkout,
        environment={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
    ) as client:
        assert client.wait_for("awaiting-provider", timeout=5).public_key == "ssh-ed25519 PUBLIC"
        assert not (tmp_path / "checkout-args").exists()
        client.authorize_provider()
        if checkout_fails:
            with pytest.raises(agent.AgentError, match="checkout failed"):
                client.wait_for("ready", timeout=5)
            assert client.status().state == "failed"
            with pytest.raises(agent.AgentError, match=r"failed \(409\)"):
                client.authorize_provider()
        else:
            client.wait_for("ready", timeout=5)
            client.authorize_provider()
            client.authorize_provider()
        assert (tmp_path / "checkout-args").read_text().splitlines() == [
            "git@example.com:owner/repo.git",
            "/workspace/repo",
            "--depth=1",
        ]
