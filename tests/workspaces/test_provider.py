"""Deploy-key ownership matching for GitHub and GitLab."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from codespace.workspaces import GitProvider, provider


@pytest.mark.parametrize("kind", ["github", "gitlab"])
def test_register_replaces_owned_keys_and_revoke_preserves_others(
    monkeypatch: pytest.MonkeyPatch, kind: GitProvider
) -> None:
    title = "space:codespace/debug@home"
    keys = {1: title, 2: title, 3: "manual-key"}
    created = []

    def existing() -> list[SimpleNamespace]:
        return [
            SimpleNamespace(id=key_id, title=name, delete=lambda i=key_id: keys.pop(i))
            for key_id, name in keys.items()
        ]

    if kind == "github":
        repo = SimpleNamespace(
            get_keys=existing,
            create_key=lambda **payload: created.append(payload),
        )
        monkeypatch.setattr(
            provider,
            "Github",
            lambda **_kwargs: nullcontext(SimpleNamespace(get_repo=lambda _repo: repo)),
        )
    else:
        repo = SimpleNamespace(
            keys=SimpleNamespace(
                list=lambda **_kwargs: existing(), delete=keys.pop, create=created.append
            )
        )
        monkeypatch.setattr(
            provider.python_gitlab,
            "Gitlab",
            lambda **_kwargs: SimpleNamespace(
                projects=SimpleNamespace(get=lambda *_args, **_kw: repo)
            ),
        )

    provider.register(kind, "token", "owner/repo", title, "ssh-ed25519 PUBLIC")
    assert keys == {3: "manual-key"}
    assert len(created) == 1
    assert created[0]["title"] == title
    assert created[0]["read_only" if kind == "github" else "can_push"] is (kind == "gitlab")

    keys.update({4: title, 5: title})
    assert provider.revoke(kind, "token", "owner/repo", title) == 2
    assert provider.revoke(kind, "token", "owner/repo", title) == 0
    assert keys == {3: "manual-key"}
