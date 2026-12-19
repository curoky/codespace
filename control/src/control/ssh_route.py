"""Local macOS SSH route and pinned Ed25519 host-key management."""

from __future__ import annotations

import base64
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path

from control.config import WORKSPACE_SSH_PORT, Target

SSH_ROUTES_DIR = Path.home() / ".ssh/codespace/workspaces"
SSH_KNOWN_HOSTS_DIR = Path.home() / ".ssh/codespace/known_hosts.d"
_PROXY_SCRIPT = Path(__file__).resolve().with_name("ssh_proxy.py")

_ED25519_KEY_RE = re.compile(r"^ssh-ed25519 ([A-Za-z0-9+/]{68})(?: [^\r\n]*)?\r?\n?$")
_ED25519_PREFIX = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"


def ed25519_public_key(raw: str) -> str | None:
    """Normalize a single-line Ed25519 public key or return None if invalid."""
    match = _ED25519_KEY_RE.fullmatch(raw.strip())
    if match is None:
        return None
    blob = match.group(1)
    try:
        decoded = base64.b64decode(blob, validate=True)
    except ValueError:
        return None
    if not decoded.startswith(_ED25519_PREFIX) or len(decoded) != len(_ED25519_PREFIX) + 32:
        return None
    return f"ssh-ed25519 {blob}"


def write_host_key(target: Target, public_key: str) -> None:
    """Pin the Ed25519 SSH host key for one Workspace target."""
    normalized = ed25519_public_key(public_key)
    if normalized is None:
        raise RuntimeError(f"invalid SSH host public key for {target.id!r}")
    _write_file(SSH_KNOWN_HOSTS_DIR / target.ssh_alias, f"{target.ssh_alias} {normalized}\n")


def write_route(target: Target) -> None:
    """Publish or refresh the SSH route for an enrolled Workspace."""
    if not (SSH_KNOWN_HOSTS_DIR / target.ssh_alias).is_file():
        return
    proxy = shlex.join(
        [
            sys.executable,
            "-I",
            str(_PROXY_SCRIPT),
            target.host,
            target.name,
        ]
    ).replace("%", "%%")
    content = "\n".join(
        [
            f"Host {target.ssh_alias}",
            f"  HostKeyAlias {target.ssh_alias}",
            f"  Port {WORKSPACE_SSH_PORT}",
            f"  ProxyCommand {proxy}",
            "",
        ]
    )
    _write_file(SSH_ROUTES_DIR / target.ssh_alias, content)


def remove_route(target: Target) -> None:
    """Remove the local SSH route and pinned host key."""
    (SSH_ROUTES_DIR / target.ssh_alias).unlink(missing_ok=True)
    (SSH_KNOWN_HOSTS_DIR / target.ssh_alias).unlink(missing_ok=True)


def _write_file(path: Path, content: str) -> None:
    if path.is_file():
        try:
            if (path.stat().st_mode & 0o777) == 0o600 and path.read_text(
                encoding="utf-8"
            ) == content:
                return
        except OSError:
            pass
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
