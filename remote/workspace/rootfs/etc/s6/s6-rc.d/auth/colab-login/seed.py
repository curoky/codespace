"""Seed the Google Colab CLI keyring from a csecret-managed refresh token."""

import json
import os
import sys
from importlib import resources
from pathlib import Path

import keyring
from colab_cli.auth import KEYRING_SERVICE_NAME, KEYRING_USERNAME


def _existing_matches(expected: dict[str, str]) -> bool:
    raw = keyring.get_password(KEYRING_SERVICE_NAME, KEYRING_USERNAME)
    if not raw:
        return False
    try:
        current = json.loads(raw)
    except json.JSONDecodeError:
        return False
    if not isinstance(current, dict):
        return False
    return all(current.get(key) == value for key, value in expected.items())


def _ensure_non_keychain_backend() -> None:
    root = keyring.get_keyring()
    backends = getattr(root, "backends", [root])
    for backend in backends:
        if type(backend).__module__.startswith("keyring.backends.macOS"):
            raise RuntimeError(
                "colab-login: refusing to use macOS Keychain; "
                "configure ~/.config/python_keyring/keyringrc.cfg"
            )


def _tighten_keyring_permissions() -> None:
    root = keyring.get_keyring()
    backends = getattr(root, "backends", [root])
    for backend in backends:
        file_path = getattr(backend, "file_path", None)
        if isinstance(file_path, (str, os.PathLike)):
            path = Path(file_path)
            if path.is_file():
                path.chmod(0o600)


def main() -> int:
    refresh_token = sys.stdin.read()
    if not refresh_token or any(ch.isspace() for ch in refresh_token):
        print("colab-login: missing or invalid colab_refresh_token", file=sys.stderr)
        return 1

    try:
        _ensure_non_keychain_backend()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    oauth_config = json.loads(
        resources.files("colab_cli").joinpath("oauth_config.json").read_text(encoding="utf-8")
    )
    installed = oauth_config["installed"]
    payload = {
        "client_id": installed["client_id"],
        "client_secret": installed["client_secret"],
        "token_uri": installed["token_uri"],
        "refresh_token": refresh_token,
    }

    os.umask(0o077)
    if not _existing_matches(payload):
        keyring.set_password(
            KEYRING_SERVICE_NAME,
            KEYRING_USERNAME,
            json.dumps(payload),
        )
    _tighten_keyring_permissions()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
