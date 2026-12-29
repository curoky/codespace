"""Publish and reclaim generated Mac SSH aliases for live Workspace forwards."""

from __future__ import annotations

import contextlib
from pathlib import Path

from control.shared.config import Target
from control.shared.ssh_files import write_private_file

SSH_ROUTES_DIR = Path.home() / ".ssh/codespace/workspaces"


def write_route(target: Target, container_id: str, port: int) -> None:
    content = (
        f"# codespace {target.host} {container_id}\n"
        f"Host {target.ssh_alias}\n  HostName 127.0.0.1\n"
        f"  HostKeyAlias {target.ssh_alias}\n  Port {port}\n"
    )
    write_private_file(SSH_ROUTES_DIR / target.ssh_alias, content)


def clear_routes() -> None:
    """The sole route publisher rebuilds generated files after acquiring its daemon lock."""
    for path in SSH_ROUTES_DIR.glob("space-*"):
        path.unlink(missing_ok=True)


def retain_routes(host: str, active: dict[str, str]) -> None:
    for path in SSH_ROUTES_DIR.glob("space-*"):
        with contextlib.suppress(FileNotFoundError):
            with path.open(encoding="utf-8") as route:
                header = route.readline().strip().split()
            if header[:3] == ["#", "codespace", host] and header[3:] != [active.get(path.name)]:
                path.unlink(missing_ok=True)
