"""Behavior tests for the Workspace container's cohesive lifecycle CLI."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

_WORKSPACE_CLI = Path(__file__).resolve().parents[1] / "rootfs/opt/codespace/bin/workspace"
_CHECKOUT_CLI = Path(__file__).resolve().parents[1] / "rootfs/opt/codespace/bin/checkout"


def test_ready_returns_public_keys_without_creating_workspace(tmp_path: Path) -> None:
    workspace_root = tmp_path / "workspace"
    host_key = tmp_path / "ssh_host_ed25519_key.pub"
    deploy_key = tmp_path / "git_deploy_key_ed25519.pub"
    host_key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAhost host\n", encoding="utf-8")
    deploy_key.write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAdeploy codespace\n", encoding="utf-8"
    )
    result = subprocess.run(
        [str(_WORKSPACE_CLI), "ready", "--timeout", "2"],
        env={
            **os.environ,
            "WORKSPACE_SERVICE_DIR": str(tmp_path / "no-services"),
            "WORKSPACE_SSH_HOST_KEY": str(host_key),
            "WORKSPACE_DEPLOY_KEY": str(deploy_key),
            "WORKSPACE_ROOT": str(workspace_root),
        },
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )

    assert not workspace_root.exists()
    assert json.loads(result.stdout) == {
        "ssh_host_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAhost host",
        "deploy_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAdeploy codespace",
    }


@pytest.mark.parametrize("open_suffix", ["", "nested/dir"])
def test_ready_checkout_and_prepare_are_idempotent(tmp_path: Path, open_suffix: str) -> None:
    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    remote = tmp_path / "origin.git"
    git_env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.test",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.test",
    }
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(remote)], env=git_env, check=True
    )
    seed = tmp_path / "seed"
    seed.mkdir()
    subprocess.run(
        ["git", "-C", str(seed), "init", "--initial-branch=main"], env=git_env, check=True
    )
    (seed / "hello.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "."], env=git_env, check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "init"], env=git_env, check=True)
    subprocess.run(
        ["git", "-C", str(seed), "remote", "add", "origin", str(remote)], env=git_env, check=True
    )
    subprocess.run(
        ["git", "-C", str(seed), "push", "-u", "origin", "main"], env=git_env, check=True
    )

    target = workspace_root / "repo"
    open_path = target / open_suffix
    host_key = tmp_path / "ssh_host_ed25519_key.pub"
    deploy_key = tmp_path / "git_deploy_key_ed25519.pub"
    host_key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAhost host\n", encoding="utf-8")
    deploy_key.write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAdeploy codespace\n", encoding="utf-8"
    )
    sources_file = tmp_path / "state/sources.json"
    cli_env = {
        **git_env,
        "WORKSPACE_SERVICE_DIR": str(tmp_path / "no-services"),
        "WORKSPACE_SSH_HOST_KEY": str(host_key),
        "WORKSPACE_DEPLOY_KEY": str(deploy_key),
        "WORKSPACE_ROOT": str(workspace_root),
        "WORKSPACE_CHECKOUT_BIN": str(_CHECKOUT_CLI),
        "CODESPACE_SOURCES_FILE": str(sources_file),
    }

    for _ in range(2):
        existed = target.exists()
        subprocess.run([str(_WORKSPACE_CLI), "ready", "--timeout", "2"], env=cli_env, check=True)
        assert target.exists() == existed
        subprocess.run(
            [str(_WORKSPACE_CLI), "checkout", str(remote), str(target)], env=cli_env, check=True
        )
        subprocess.run([str(_WORKSPACE_CLI), "prepare", str(open_path)], env=cli_env, check=True)

    assert open_path.is_dir()
    assert (target / ".git").is_dir()
    assert (target / "hello.txt").read_text(encoding="utf-8") == "hi\n"
    assert json.loads(sources_file.read_text(encoding="utf-8")) == [str(target)]


def test_prepare_creates_open_path_without_sources(tmp_path: Path) -> None:
    workspace_root = tmp_path / "workspace"
    open_path = workspace_root / "nested/dir"
    subprocess.run(
        [str(_WORKSPACE_CLI), "prepare", str(open_path)],
        env={**os.environ, "WORKSPACE_ROOT": str(workspace_root)},
        check=True,
    )
    assert open_path.is_dir()


@pytest.mark.parametrize("path", ["relative", "{parent}/outside", "{root}/../outside"])
def test_prepare_rejects_invalid_paths(tmp_path: Path, path: str) -> None:
    workspace_root = tmp_path / "workspace"
    result = subprocess.run(
        [str(_WORKSPACE_CLI), "prepare", path.format(parent=tmp_path, root=workspace_root)],
        env={**os.environ, "WORKSPACE_ROOT": str(workspace_root)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert not workspace_root.exists()
    assert not (tmp_path / "outside").exists()


def test_ready_waits_when_service_dir_exists_without_services(tmp_path: Path) -> None:
    service_dir = tmp_path / "service"
    service_dir.mkdir()
    host_key = tmp_path / "ssh_host_ed25519_key.pub"
    deploy_key = tmp_path / "git_deploy_key_ed25519.pub"
    host_key.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAhost host\n", encoding="utf-8")
    deploy_key.write_text(
        "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAdeploy codespace\n", encoding="utf-8"
    )

    result = subprocess.run(
        [str(_WORKSPACE_CLI), "ready", "--timeout", "1"],
        env={
            **os.environ,
            "HOME": "/root",
            "WORKSPACE_HOME": str(tmp_path),
            "WORKSPACE_SERVICE_DIR": str(service_dir),
            "WORKSPACE_SSH_HOST_KEY": str(host_key),
            "WORKSPACE_DEPLOY_KEY": str(deploy_key),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert result.returncode != 0
    assert "timed out" in result.stderr


def test_pair_t3_outputs_credential_and_scrubs_errors(tmp_path: Path) -> None:
    fake_t3 = tmp_path / "t3"
    fake_t3.write_text(
        '#!/usr/bin/env bash\nprintf \'{"credential":"secret-code-123","extra":1}\\n\'\n',
        encoding="utf-8",
    )
    fake_t3.chmod(0o755)

    ok = subprocess.run(
        [str(_WORKSPACE_CLI), "pair-t3"],
        env={
            **os.environ,
            "WORKSPACE_T3_BIN": str(fake_t3),
            "WORKSPACE_T3_BASE_DIR": str(tmp_path),
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(ok.stdout) == {"credential": "secret-code-123"}

    fake_t3.write_text('#!/usr/bin/env bash\necho "leaked-token" >&2\nexit 1\n', encoding="utf-8")
    failed = subprocess.run(
        [str(_WORKSPACE_CLI), "pair-t3"],
        env={
            **os.environ,
            "WORKSPACE_T3_BIN": str(fake_t3),
            "WORKSPACE_T3_BASE_DIR": str(tmp_path),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert failed.returncode != 0
    assert "leaked-token" not in failed.stdout + failed.stderr
