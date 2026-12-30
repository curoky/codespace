"""GitHub and GitLab deploy-key operations via PyGithub and python-gitlab."""

from __future__ import annotations

from dataclasses import dataclass

import gitlab as python_gitlab
from github import Auth, Github

from control.config.schema import GitProvider

_TIMEOUT = 30.0


@dataclass(frozen=True, slots=True)
class DeployKey:
    id: int
    title: str


def list_keys(provider: GitProvider, token: str, repo: str) -> list[DeployKey]:
    """List all deploy keys attached to one repository."""
    match provider:
        case "github":
            with Github(auth=Auth.Token(token), timeout=int(_TIMEOUT)) as github:
                return [
                    DeployKey(id=int(key.id), title=str(key.title))
                    for key in github.get_repo(repo).get_keys()
                ]
        case "gitlab":
            gl = python_gitlab.Gitlab(private_token=token, timeout=_TIMEOUT)
            project = gl.projects.get(repo, lazy=True)
            return [
                DeployKey(id=int(key.id), title=str(key.title))
                for key in project.keys.list(get_all=True)
            ]


def delete_keys(provider: GitProvider, token: str, repo: str, key_ids: list[int]) -> None:
    """Delete deploy keys by provider ID from one repository."""
    if not key_ids:
        return
    match provider:
        case "github":
            with Github(auth=Auth.Token(token), timeout=int(_TIMEOUT)) as github:
                repository = github.get_repo(repo)
                for key_id in key_ids:
                    repository.get_key(key_id).delete()
        case "gitlab":
            gl = python_gitlab.Gitlab(private_token=token, timeout=_TIMEOUT)
            project = gl.projects.get(repo, lazy=True)
            for key_id in key_ids:
                project.keys.delete(key_id)


def register_key(
    provider: GitProvider,
    token: str,
    repo: str,
    title: str,
    public_key: str,
) -> None:
    """Replace matching deploy keys and register one read-write key."""
    match provider:
        case "github":
            with Github(auth=Auth.Token(token), timeout=int(_TIMEOUT)) as github:
                repository = github.get_repo(repo)
                for github_key in repository.get_keys():
                    if github_key.title == title:
                        github_key.delete()
                repository.create_key(title=title, key=public_key, read_only=False)
        case "gitlab":
            gl = python_gitlab.Gitlab(private_token=token, timeout=_TIMEOUT)
            project = gl.projects.get(repo, lazy=True)
            for gitlab_key in project.keys.list(get_all=True):
                if gitlab_key.title == title:
                    project.keys.delete(gitlab_key.id)
            project.keys.create({"title": title, "key": public_key, "can_push": True})


def revoke_key(provider: GitProvider, token: str, repo: str, title: str) -> int:
    """Delete every deploy key with the deterministic title."""
    matching = [key.id for key in list_keys(provider, token, repo) if key.title == title]
    delete_keys(provider, token, repo, matching)
    return len(matching)
