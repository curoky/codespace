"""Workspace pin format and atomic writes to the shared Mac SSH directory."""

from __future__ import annotations

import base64
import os
import re
import tempfile
from pathlib import Path

from loguru import logger

from control.config.schema import WORKSPACE_SSH_PORT, Config, Target
from control.host import proxy_jump

SSH_ROUTES_DIR = Path.home() / ".ssh/codespace"
SSH_KNOWN_HOSTS_DIR = SSH_ROUTES_DIR / "known_hosts.d"

_ED25519_KEY_RE = re.compile(r"^ssh-ed25519 ([A-Za-z0-9+/]{68})(?: [^\r\n]*)?\r?\n?$")
_ED25519_PREFIX = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"


def host_key_path(target: Target) -> Path:
    return SSH_KNOWN_HOSTS_DIR / target.ssh_alias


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


def enrolled(target: Target, container_id: str) -> bool:
    path = host_key_path(target)
    try:
        fields = path.read_text(encoding="utf-8").removesuffix("\n").split(" ")
    except FileNotFoundError:
        return False
    if (
        len(fields) not in (3, 4)
        or fields[0] != target.ssh_alias
        or ed25519_public_key(" ".join(fields[1:3])) is None
        or (len(fields) == 4 and not re.fullmatch(r"[0-9a-f]{64}", fields[3]))
    ):
        raise ValueError(f"invalid Workspace SSH registration: {path}")
    # OpenSSH may learn a key on first use. Only Control adds the container ID.
    return fields[3:] == [container_id]


def write_host_key(target: Target, container_id: str, public_key: str) -> None:
    normalized = ed25519_public_key(public_key)
    if normalized is None or not re.fullmatch(r"[0-9a-f]{64}", container_id):
        raise ValueError(f"invalid Workspace identity for {target.id}")
    write_private_file(host_key_path(target), f"{target.ssh_alias} {normalized} {container_id}\n")


def write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def publish_routes(config: Config, directory: Path) -> set[str]:
    """Publish Workspace aliases and report Hosts with an invalid jump route."""
    stale = set(directory.glob("workspace-*.conf"))
    routes = {
        target: placement.endpoints[WORKSPACE_SSH_PORT]
        for target, placement in config.placements.items()
        if target.kind == "workspace"
    }
    jumps: dict[str, str] = {}
    failed_hosts = set()
    for host in sorted({target.host for target, endpoint in routes.items() if endpoint.proxy_jump}):
        try:
            jumps[host] = proxy_jump(host)
        except ValueError as exc:
            failed_hosts.add(host)
            logger.error("{}", exc)

    for target, endpoint in routes.items():
        if endpoint.proxy_jump and target.host in failed_hosts:
            continue
        access_options = ""
        if endpoint.tunnel is None:
            access_options = (
                "  StrictHostKeyChecking yes\n"
                "  UserKnownHostsFile ~/.ssh/codespace/known_hosts.d/%k\n"
            )
        jump = jumps[target.host] if endpoint.proxy_jump else "none"
        path = directory / f"workspace-{target.name}.{target.host}.conf"
        write_private_file(
            path,
            f"Host {target.ssh_alias}\n  HostName {endpoint.address}\n"
            f"  HostKeyAlias {target.ssh_alias}\n  Port {endpoint.port}\n"
            f"{access_options}  ProxyJump {jump}\n",
        )
        stale.discard(path)
    for path in stale:
        if path.is_file(follow_symlinks=False):
            path.unlink(missing_ok=True)
    return failed_hosts
