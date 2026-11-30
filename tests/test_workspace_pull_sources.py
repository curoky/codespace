"""Exercise source-only Git synchronization with disposable local remotes."""

# ruff: noqa: S603, S607

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HELPER = _ROOT / "platform/container/workspace/rootfs/opt/codespace/bin/pull-sources"


def git(path: Path, environment: dict[str, str], *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir()
    return {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.test",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.test",
        "CODESPACE_SOURCES": "[]",
    }


@pytest.fixture
def repository(tmp_path: Path, environment: dict[str, str]) -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    git(tmp_path, environment, "init", "--bare", "--initial-branch=main", str(remote))
    publisher = tmp_path / "publisher"
    publisher.mkdir()
    git(publisher, environment, "init", "--initial-branch=main")
    (publisher / "tracked").write_text("base\n")
    (publisher / ".gitignore").write_text("ignored\n")
    git(publisher, environment, "add", ".")
    git(publisher, environment, "commit", "-m", "initial")
    git(publisher, environment, "remote", "add", "origin", str(remote))
    git(publisher, environment, "push", "-u", "origin", "main")
    checkout = tmp_path / "project with spaces\nand newline"
    git(tmp_path, environment, "clone", str(remote), str(checkout))
    (publisher / "tracked").write_text("upstream\n")
    git(publisher, environment, "add", ".")
    git(publisher, environment, "commit", "-m", "upstream")
    git(publisher, environment, "push")
    return publisher, checkout


def run_pull(
    environment: dict[str, str], *checkouts: Path, source_type: str = "git"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_HELPER],
        env={
            **environment,
            "CODESPACE_SOURCES": json.dumps(
                [{"type": source_type, "checkout_path": str(path)} for path in checkouts]
            ),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )


@pytest.mark.parametrize("source_type", ["git", "github", "gitlab"])
def test_fast_forward_only_declared_sources(
    repository: tuple[Path, Path], environment: dict[str, str], source_type: str
) -> None:
    publisher, checkout = repository
    undeclared = checkout.parent / "undeclared"
    git(checkout.parent, environment, "clone", "--local", str(checkout), str(undeclared))
    old_head = git(undeclared, environment, "rev-parse", "HEAD")

    result = run_pull(environment, checkout, source_type=source_type)

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )
    assert (checkout / "tracked").read_text() == "upstream\n"
    assert git(undeclared, environment, "rev-parse", "HEAD") == old_head


@pytest.mark.parametrize(
    "state",
    [
        "dirty",
        "staged",
        "untracked",
        "ahead",
        "detached",
        "no-upstream",
        "MERGE_HEAD",
        "CHERRY_PICK_HEAD",
        "REVERT_HEAD",
        "rebase-merge",
        "rebase-apply",
        "sequencer",
        "BISECT_LOG",
        "index.lock",
        "HEAD.lock",
        "packed-refs.lock",
        "refs/heads/main.lock",
    ],
)
def test_unsafe_source_is_untouched(
    repository: tuple[Path, Path], environment: dict[str, str], state: str
) -> None:
    _, checkout = repository
    if state in {"dirty", "staged", "ahead"}:
        (checkout / "tracked").write_text("local work\n")
        if state in {"staged", "ahead"}:
            git(checkout, environment, "add", "tracked")
        if state == "ahead":
            git(checkout, environment, "commit", "-m", "local")
    elif state == "untracked":
        (checkout / "local").write_text("local work\n")
    elif state == "detached":
        git(checkout, environment, "checkout", "--detach")
    elif state == "no-upstream":
        git(checkout, environment, "branch", "--unset-upstream")
    else:
        (checkout / ".git" / state).touch()
    head = git(checkout, environment, "rev-parse", "HEAD")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert "skip" in result.stdout
    assert git(checkout, environment, "rev-parse", "HEAD") == head
    if state in {"dirty", "staged", "ahead"}:
        assert (checkout / "tracked").read_text() == "local work\n"
    if state == "untracked":
        assert (checkout / "local").read_text() == "local work\n"


def test_ignored_collision_reports_failure_and_preserves_local_data(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    (checkout / "ignored").write_text("local ignored data\n")
    (publisher / "ignored").write_text("upstream data\n")
    git(publisher, environment, "add", "-f", "ignored")
    git(publisher, environment, "commit", "-m", "track formerly ignored file")
    git(publisher, environment, "push")

    result = run_pull(environment, checkout)

    assert result.returncode != 0
    assert "would be overwritten" in result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == head
    assert (checkout / "ignored").read_text() == "local ignored data\n"


def test_merge_options_cannot_turn_sync_into_squash(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    git(checkout, environment, "config", "branch.main.mergeOptions", "--squash")
    git(checkout, environment, "config", "merge.autoStash", "true")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )
    assert git(checkout, environment, "status", "--porcelain") == ""


def test_hooks_do_not_execute(repository: tuple[Path, Path], environment: dict[str, str]) -> None:
    _, checkout = repository
    for name in ("post-merge", "reference-transaction"):
        hook = checkout / ".git" / "hooks" / name
        hook.write_text("#!/bin/sh\ntouch hook-executed\n")
        hook.chmod(0o755)

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert not (checkout / "hook-executed").exists()


def test_failed_source_does_not_block_later_sources(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    broken = checkout.parent / "broken"
    git(checkout.parent, environment, "clone", "--local", str(checkout), str(broken))
    git(broken, environment, "remote", "set-url", "origin", str(checkout.parent / "absent"))

    result = run_pull(environment, broken, checkout)

    assert result.returncode != 0
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )


@pytest.mark.parametrize("change", ["edit", "branch"])
def test_changes_during_fetch_are_not_overwritten(
    repository: tuple[Path, Path], environment: dict[str, str], change: str
) -> None:
    _, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    commands = checkout.parent / "commands"
    commands.mkdir()
    wrapper = commands / "git"
    wrapper.write_text(
        '#!/usr/bin/env bash\nset -eu\n"$REAL_GIT" "$@"\n'
        'for arg in "$@"; do\n'
        "  if [[ $arg == fetch ]]; then\n"
        "    if [[ $FETCH_CHANGE == edit ]]; then\n"
        '      printf "new local work\\n" >tracked\n'
        "    else\n"
        '      "$REAL_GIT" checkout -b changed-during-fetch\n'
        "    fi\n"
        "  fi\ndone\n"
    )
    wrapper.chmod(0o755)
    real_git = shutil.which("git")
    assert real_git is not None

    result = run_pull(
        {
            **environment,
            "PATH": f"{commands}:{environment['PATH']}",
            "REAL_GIT": real_git,
            "FETCH_CHANGE": change,
        },
        checkout,
    )

    assert result.returncode == 0, result.stderr
    assert "skip" in result.stdout
    assert git(checkout, environment, "rev-parse", "HEAD") == head
    if change == "edit":
        assert (checkout / "tracked").read_text() == "new local work\n"
    else:
        assert git(checkout, environment, "branch", "--show-current") == "changed-during-fetch"


@pytest.mark.parametrize("sources", ["", "null", "{}", "[] []", '[{"type":"git"}]', "[1]"])
def test_invalid_environment_is_rejected(environment: dict[str, str], sources: str) -> None:
    result = subprocess.run(
        [_HELPER],
        env={**environment, "CODESPACE_SOURCES": sources},
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0


def test_empty_sources_and_missing_checkout_are_no_ops(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    assert run_pull(environment).returncode == 0
    assert run_pull(environment, tmp_path / "not-yet-cloned").returncode == 0


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_hidden_index_changes_are_skipped(
    repository: tuple[Path, Path], environment: dict[str, str], flag: str
) -> None:
    _, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    git(checkout, environment, "update-index", flag, "tracked")
    (checkout / "tracked").write_text("hidden local work\n")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert "skip" in result.stdout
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
    assert "skip" in result.stdout
    assert not marker.exists()
    assert git(checkout, environment, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("tree", ["head", "incoming"])
def test_submodule_trees_are_skipped(
    repository: tuple[Path, Path], environment: dict[str, str], tree: str
) -> None:
    publisher, checkout = repository
    commit = git(publisher, environment, "rev-parse", "HEAD")
    git(publisher, environment, "update-index", "--add", "--cacheinfo", f"160000,{commit},child")
    git(publisher, environment, "commit", "-m", "add submodule entry")
    git(publisher, environment, "push")
    if tree == "head":
        git(checkout, environment, "fetch")
        git(checkout, environment, "merge", "--ff-only", "@{upstream}")
        (publisher / "tracked").write_text("next upstream\n")
        git(publisher, environment, "add", "tracked")
        git(publisher, environment, "commit", "-m", "next upstream")
        git(publisher, environment, "push")
    head = git(checkout, environment, "rev-parse", "HEAD")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert "skip" in result.stdout
    assert git(checkout, environment, "rev-parse", "HEAD") == head


def test_fetch_does_not_update_unrelated_refs_or_fetch_head(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    head = git(checkout, environment, "rev-parse", "HEAD")
    git(publisher, environment, "branch", "other")
    git(publisher, environment, "push", "origin", "other")
    git(checkout, environment, "branch", "unrelated")
    git(
        checkout,
        environment,
        "config",
        "--add",
        "remote.origin.fetch",
        "+refs/heads/other:refs/heads/unrelated",
    )
    fetch_head = checkout / ".git/FETCH_HEAD"
    fetch_head.write_text("keep existing fetch metadata\n")

    result = run_pull(environment, checkout)

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )
    assert git(checkout, environment, "rev-parse", "unrelated") == head
    assert fetch_head.read_text() == "keep existing fetch metadata\n"


def test_repository_environment_does_not_redirect_sync(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    other = checkout.parent / "other"
    git(checkout.parent, environment, "clone", "--local", str(checkout), str(other))
    head = git(other, environment, "rev-parse", "HEAD")

    result = run_pull(
        {**environment, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}, checkout
    )

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )
    assert git(other, environment, "rev-parse", "HEAD") == head


def test_only_fetch_has_a_timeout(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    _, checkout = repository
    commands = checkout.parent / "commands"
    commands.mkdir()
    log = checkout.parent / "timeout-calls"
    wrapper = commands / "timeout"
    wrapper.write_text(
        '#!/bin/sh\nset -eu\nprintf "%s\\n" "$*" >>"$TIMEOUT_LOG"\nshift 2\nexec "$@"\n'
    )
    wrapper.chmod(0o755)

    result = run_pull(
        {**environment, "PATH": f"{commands}:{environment['PATH']}", "TIMEOUT_LOG": str(log)},
        checkout,
    )

    assert result.returncode == 0, result.stderr
    calls = log.read_text().splitlines()
    assert len(calls) == 1
    assert " fetch " in calls[0]


def test_cron_reads_only_named_source_environment(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    saved_environment = checkout.parent / "environment"
    saved_environment.mkdir()
    (saved_environment / "CODESPACE_SOURCES").write_text(
        json.dumps([{"type": "git", "checkout_path": str(checkout)}], indent=2)
    )
    crontab = _ROOT / "platform/container/workspace/rootfs/etc/supercronic/crontab"
    command = next(
        line.split(maxsplit=5)[5]
        for line in crontab.read_text().splitlines()
        if line.startswith("*/10")
    )
    assert "envdir" not in command
    command = command.replace("/run/s6/container_environment", str(saved_environment)).replace(
        "/opt/codespace/bin/pull-sources", str(_HELPER)
    )

    result = subprocess.run(
        ["sh", "-c", command], env=environment, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )


def test_service_base_owns_its_empty_crontab() -> None:
    dockerfile = (_ROOT / "platform/container/services/s6/Dockerfile").read_text()
    assert "workspace/rootfs/etc/supercronic/crontab" not in dockerfile
    assert "touch /etc/supercronic/crontab" in dockerfile
