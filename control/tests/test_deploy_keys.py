"""Tests for GitHub and GitLab deploy-key operations."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from control.web import deploy_keys


def test_github_register_replaces_matching_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    deleted: list[int] = []
    created: list[dict[str, object]] = []

    class _FakeRepo:
        def get_keys(self) -> list[object]:
            return [
                SimpleNamespace(id=1, title="other", delete=lambda: deleted.append(1)),
                SimpleNamespace(
                    id=2, title="workspace:demo@cpu1", delete=lambda: deleted.append(2)
                ),
            ]

        def create_key(self, **kwargs: object) -> None:
            created.append(kwargs)

    class _FakeGithub:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> _FakeGithub:
            return self

        def __exit__(self, *_args: object) -> None:
            return

        def get_repo(self, repo: str) -> _FakeRepo:
            assert repo == "org/repo"
            return _FakeRepo()

    monkeypatch.setattr(deploy_keys, "Github", _FakeGithub)
    deploy_keys.register_key(
        "github", "gh-secret", "org/repo", "workspace:demo@cpu1", "ssh-ed25519 AAAA"
    )
    assert deleted == [2]
    assert created == [
        {"title": "workspace:demo@cpu1", "key": "ssh-ed25519 AAAA", "read_only": False}
    ]


def test_gitlab_revoke_deletes_matching_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    deleted: list[int] = []

    class _FakeKeys:
        def list(self, *, get_all: bool) -> list[object]:
            assert get_all is True
            return [
                SimpleNamespace(id=10, title="workspace:demo@cpu1"),
                SimpleNamespace(id=11, title="workspace:demo@cpu1"),
                SimpleNamespace(id=12, title="keep"),
            ]

        def delete(self, key_id: int) -> None:
            deleted.append(key_id)

    class _FakeProjects:
        def get(self, repo: str, *, lazy: bool) -> object:
            assert repo == "group/sub/repo"
            assert lazy is True
            return SimpleNamespace(keys=_FakeKeys())

    class _FakeGitlab:
        def __init__(self, *, private_token: str, timeout: float) -> None:
            assert private_token == "gl-secret"
            assert timeout > 0
            self.projects = _FakeProjects()

    monkeypatch.setattr(deploy_keys.python_gitlab, "Gitlab", _FakeGitlab)
    removed = deploy_keys.revoke_key("gitlab", "gl-secret", "group/sub/repo", "workspace:demo@cpu1")
    assert removed == 2
    assert deleted == [10, 11]
