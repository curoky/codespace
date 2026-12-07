"""Load provider credentials from the checkout's plaintext JSON store."""

from __future__ import annotations

import json
from pathlib import Path

from control.workspaces import GitProvider

SECRETS_PATH = Path(__file__).resolve().parents[3] / "tools/csecret/secrets.json"


def load_tokens() -> dict[GitProvider, str]:
    """Read the canonical provider keys once without exposing secret content."""
    try:
        store = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        if not isinstance(store, dict):
            raise ValueError("secrets must be an object")
    except OSError, UnicodeError, ValueError:
        raise RuntimeError(
            f"cannot load Codespace secrets {SECRETS_PATH}; check JSON file"
        ) from None

    providers: tuple[GitProvider, ...] = ("github", "gitlab")
    tokens: dict[GitProvider, str] = {}
    for provider in providers:
        key = f"codespace_{provider}_token"
        token = store.get(key)
        if not isinstance(token, str) or not token.strip():
            raise RuntimeError(f"cannot load {provider} token from secrets.json key {key!r}")
        tokens[provider] = token
    return tokens
