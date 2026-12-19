"""Load credentials from the checkout's plaintext JSON store."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from control.config import WORKSPACE_KEY_SECRET, GitProvider

SECRETS_PATH = Path(__file__).resolve().parents[3] / "tools/csecret/secrets.json"


def _load_store() -> dict[str, object]:
    try:
        store = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        if not isinstance(store, dict):
            raise ValueError("secrets must be an object")
        return store
    except OSError, UnicodeError, ValueError:
        raise RuntimeError(
            f"cannot load Codespace secrets {SECRETS_PATH}; check JSON file"
        ) from None


def load_workspace_key() -> str:
    """Read the key used to provision the Workspace Podman secret."""
    key = _load_store().get(WORKSPACE_KEY_SECRET)
    if not isinstance(key, str) or not key.strip() or any(c in key for c in "\0\r\n"):
        raise RuntimeError(
            f"cannot load Workspace key from secrets.json key {WORKSPACE_KEY_SECRET!r}"
        )
    return key


def load_tokens(providers: Iterable[GitProvider] = ("github", "gitlab")) -> dict[GitProvider, str]:
    """Read the requested provider tokens once without exposing secret values."""
    requested = sorted(set(providers))
    if not requested:
        return {}
    store = _load_store()
    tokens: dict[GitProvider, str] = {}
    for provider in requested:
        key = f"codespace_{provider}_token"
        token = store.get(key)
        if not isinstance(token, str) or not token.strip():
            raise RuntimeError(f"cannot load {provider} token from secrets.json key {key!r}")
        tokens[provider] = token
    return tokens
