"""Exercise successful updates and isolate failed sources."""

import shutil
from pathlib import Path

from .conftest import git, run_pull


def test_sync_only_updates_declared_source_without_user_side_effects(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    undeclared = checkout.parent / "undeclared"
    shutil.copytree(checkout, undeclared)
    head = git(checkout, environment, "rev-parse", "HEAD")

    git(checkout, environment, "config", "branch.main.mergeOptions", "--squash")
    git(publisher, environment, "push", "origin", "HEAD:refs/heads/other")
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
    for name in ("post-merge", "reference-transaction"):
        hook = checkout / ".git" / "hooks" / name
        hook.write_text("#!/bin/sh\ntouch hook-executed\n")
        hook.chmod(0o755)

    result = run_pull(
        {**environment, "GIT_DIR": str(undeclared / ".git"), "GIT_WORK_TREE": str(undeclared)},
        checkout,
    )

    assert result.returncode == 0, result.stderr
    assert git(checkout, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )
    assert (checkout / "tracked").read_text() == "upstream\n"
    assert git(undeclared, environment, "rev-parse", "HEAD") == head
    assert git(checkout, environment, "rev-parse", "unrelated") == head
    assert fetch_head.read_text() == "keep existing fetch metadata\n"
    assert not (checkout / "hook-executed").exists()


def test_ignored_collision_preserves_local_data_without_blocking_other_sources(
    repository: tuple[Path, Path], environment: dict[str, str]
) -> None:
    publisher, checkout = repository
    other = checkout.parent / "other"
    shutil.copytree(checkout, other)
    head = git(checkout, environment, "rev-parse", "HEAD")
    (checkout / "ignored").write_text("local ignored data\n")
    (publisher / "ignored").write_text("upstream data\n")
    git(publisher, environment, "add", "-f", "ignored")
    git(publisher, environment, "commit", "-m", "track formerly ignored file")
    git(publisher, environment, "push")

    result = run_pull(environment, checkout, other)

    assert result.returncode != 0
    assert git(checkout, environment, "rev-parse", "HEAD") == head
    assert (checkout / "ignored").read_text() == "local ignored data\n"
    assert git(other, environment, "rev-parse", "HEAD") == git(
        publisher, environment, "rev-parse", "HEAD"
    )
