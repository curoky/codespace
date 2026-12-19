"""Protect local work and reject unsafe Git updates."""

import json
import subprocess
from pathlib import Path

import pytest

from .conftest import _HELPER, git, run_pull


@pytest.mark.parametrize("state", ["dirty", "untracked", "ahead", "index.lock"])
def test_unsafe_source_is_untouched(
    repository: tuple[Path, Path], environment: dict[str, str], state: str
) -> None:
    _, checkout = repository
    if state in {"dirty", "ahead"}:
        (checkout / "tracked").write_text("local work\n")
        if state == "ahead":
            git(checkout, environment, "add", "tracked")
            git(checkout, environment, "commit", "-m", "local")
    elif state == "untracked":
        (checkout / "local").write_text("local work\n")
    else:
        (checkout / ".git" / state).touch()
    head = git(checkout, environment, "rev-parse", "HEAD")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == head
    if state in {"dirty", "ahead"}:
        assert (checkout / "tracked").read_text() == "local work\n"
    if state == "untracked":
        assert (checkout / "local").read_text() == "local work\n"


def test_invalid_source_list_is_rejected_before_sync(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    _, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    sources_file = checkout.parent / ".invalid-sources.json"
    sources_file.write_text(json.dumps([str(checkout), "relative/path"]), encoding="utf-8")
    result = subprocess.run(
        [_HELPER],
        env={
            **environment,
            "CODESPACE_SOURCES_FILE": str(sources_file),
        },
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert result.returncode != 0
    assert git(checkout, environment, "rev-parse", "HEAD") == head


def test_hidden_index_changes_are_skipped(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    _, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    git(checkout, environment, "update-index", "--skip-worktree", "tracked")
    (checkout / "tracked").write_text("hidden local work\n")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == head
    assert (checkout / "tracked").read_text() == "hidden local work\n"


@pytest.mark.parametrize("attributes", ["info", "incoming"])
def test_checkout_filters_do_not_execute(
    repository: tuple[Path, Path], environment: dict[str, str], attributes: str
) -> None:
    publisher, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    marker = checkout.parent / "filter-executed"
    filter_script = checkout.parent / "filter.sh"
    filter_script.write_text('#!/bin/sh\ntouch "$FILTER_MARKER"\ncat\n')
    filter_script.chmod(0o755)
    for direction in ("clean", "smudge"):
        git(checkout, environment, "config", f"filter.fixture.{direction}", str(filter_script))
    if attributes == "info":
        (checkout / ".git/info/attributes").write_text("tracked filter=fixture\n")
    else:
        (publisher / ".gitattributes").write_text("tracked filter=fixture\n")
        git(publisher, environment, "add", ".gitattributes")
        git(publisher, environment, "commit", "-m", "introduce checkout filter")
        git(publisher, environment, "push")

    result = run_pull({**environment, "FILTER_MARKER": str(marker)}, checkout)

    assert result.returncode == 0, result.stderr
    assert not marker.exists()
    assert git(checkout, environment, "rev-parse", "HEAD") == head


def test_incoming_submodules_are_not_merged(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    commit = git(publisher, environment, "rev-parse", "HEAD")
    git(publisher, environment, "update-index", "--add", "--cacheinfo", f"160000,{commit},child")
    git(publisher, environment, "commit", "-m", "add submodule entry")
    git(publisher, environment, "push")
    head = git(checkout, environment, "rev-parse", "HEAD")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == head
