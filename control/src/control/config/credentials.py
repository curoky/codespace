"""Read the runtime Workspace key and decrypted provider credentials."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from control.config.schema import RUNTIME_DIR, WORKSPACE_KEY_SECRET, GitProvider

SECRETS_PATH = RUNTIME_DIR / "secrets.json"
WORKSPACE_KEY_PATH = Path("/run/secrets") / WORKSPACE_KEY_SECRET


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
    """Read the same mounted key that csecret uses to decrypt Control's files."""
    try:
        key = WORKSPACE_KEY_PATH.read_bytes().removesuffix(b"\n")
    except OSError:
        raise RuntimeError(f"cannot read Workspace key from {WORKSPACE_KEY_PATH}") from None
    if not key.strip() or any(c in key for c in b"\0\r\n"):
        raise RuntimeError(f"invalid Workspace key in {WORKSPACE_KEY_PATH}")
    return key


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
