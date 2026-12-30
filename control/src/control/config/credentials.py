"""Read the Workspace key and provider credentials from the mounted store."""

from __future__ import annotations

import json
from collections.abc import Iterable

from control.config.schema import CONFIG_DIR, WORKSPACE_KEY_SECRET, GitProvider

SECRETS_PATH = CONFIG_DIR / "secrets.json"


def redact(value: str, secrets: Iterable[str]) -> str:
    for secret in sorted({secret for secret in secrets if secret}, key=len, reverse=True):
        value = value.replace(secret, "[redacted]")
    return value


def load_store() -> dict[str, object]:
    try:
        store = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        if not isinstance(store, dict):
            raise ValueError("secrets must be an object")
        return store
    except OSError, UnicodeError, ValueError:
        raise RuntimeError(
            f"cannot load Codespace secrets {SECRETS_PATH}; check JSON file"
        ) from None


def load_workspace_key() -> bytes:
    """Read the Workspace key for Host secret synchronization."""
    key = load_store().get(WORKSPACE_KEY_SECRET)
    if not isinstance(key, str) or not key.strip() or any(c in key for c in "\0\r\n"):
        raise RuntimeError(f"invalid {WORKSPACE_KEY_SECRET} in {SECRETS_PATH}")
    return key.encode("utf-8")


def load_tokens(providers: Iterable[GitProvider]) -> dict[GitProvider, str]:
    """Read the requested provider tokens once without exposing secret values."""
    requested = sorted(set(providers))
    if not requested:
        return {}
    store = load_store()
    tokens: dict[GitProvider, str] = {}
    for provider in requested:
        key = f"codespace_{provider}_token"
        token = store.get(key)
        if not isinstance(token, str) or not token.strip():
            raise RuntimeError(f"cannot load {provider} token from secrets.json key {key!r}")
        tokens[provider] = token
    return tokens
