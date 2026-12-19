"""Local Git repositories for source synchronization tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_HELPER = _ROOT / "rootfs/opt/codespace/bin/pull-sources"


def git(path: Path, environment: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture(scope="session")
def environment(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    home = tmp_path_factory.mktemp("git-home")
    return {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.test",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.test",
    }


@pytest.fixture(scope="session")
def repository_seed(tmp_path_factory: pytest.TempPathFactory, environment: dict[str, str]) -> Path:
    root = tmp_path_factory.mktemp("git-seed")
    remote = root / "remote.git"
    git(root, environment, "init", "--bare", "--initial-branch=main", str(remote))
    publisher = root / "publisher"
    publisher.mkdir()
    git(publisher, environment, "init", "--initial-branch=main")
    (publisher / "tracked").write_text("base\n")
    (publisher / ".gitignore").write_text("ignored\n")
    git(publisher, environment, "add", ".")
    git(publisher, environment, "commit", "-m", "initial")
    # Relative remotes keep each copied repository set independent of the seed.
    git(publisher, environment, "remote", "add", "origin", "../remote.git")
    git(publisher, environment, "push", "-u", "origin", "main")
    checkout = root / "checkout"
    git(root, environment, "clone", str(remote), str(checkout))
    git(checkout, environment, "remote", "set-url", "origin", "../remote.git")
    (publisher / "tracked").write_text("upstream\n")
    git(publisher, environment, "add", ".")
    git(publisher, environment, "commit", "-m", "upstream")
    git(publisher, environment, "push")
    return root


@pytest.fixture
def repository(tmp_path: Path, repository_seed: Path) -> tuple[Path, Path]:
    root = tmp_path / "project with spaces\nand newline"
    shutil.copytree(repository_seed, root)
    return root / "publisher", root / "checkout"


def run_pull(environment: dict[str, str], *checkouts: Path) -> subprocess.CompletedProcess[str]:
    sources_file = (
        checkouts[0].parent / ".sources.json" if checkouts else Path("/nonexistent-sources.json")
    )
    if checkouts:
        sources_file.write_text(json.dumps([str(path) for path in checkouts]), encoding="utf-8")
    return subprocess.run(
        [_HELPER],
        env={
            **environment,
            "CODESPACE_SOURCES_FILE": str(sources_file),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
