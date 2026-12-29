"""Register and remove trusted Workspace identities through the Control process."""

from __future__ import annotations

import re

from control.shared.config import Target
from control.shared.ssh_files import ed25519_public_key, enrolled, host_key_path, write_private_file


def write_host_key(target: Target, container_id: str, public_key: str) -> None:
    normalized = ed25519_public_key(public_key)
    if normalized is None or not re.fullmatch(r"[0-9a-f]{64}", container_id):
        raise RuntimeError(f"invalid Workspace identity for {target.id!r}")
    write_private_file(host_key_path(target), f"{target.ssh_alias} {normalized} {container_id}\n")


def forget_host_key(target: Target, container_id: str) -> None:
    if enrolled(target, container_id):
        host_key_path(target).unlink(missing_ok=True)
