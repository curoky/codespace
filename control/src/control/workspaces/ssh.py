"""Workspace SSH routes using the macOS client contract."""

from __future__ import annotations

import argparse
import base64
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from control.host import runtime
from control.host.container import container_ip, container_status
from control.host.ssh import SSHRoute, ssh_base_options
from control.host.transport import PodmanTransport
from control.resources import Resource, ResourceConflict
from control.workspaces import WORKSPACE_SSH_PORT, Workspace

if TYPE_CHECKING:
    from podman.domain.containers import Container

# Read the macOS main config directly; routes remain mutable Home state.
SSH_CONFIG_PATH = Path.home() / ".ssh/config"
SSH_ROUTES_DIR = Path.home() / ".ssh/codespace/workspaces"
SSH_KNOWN_HOSTS_DIR = Path.home() / ".ssh/codespace/known_hosts.d"


def container_address(running: Container) -> str:
    # Workspace sshd binds IPv4, including on dual-stack Podman networks.
    if (address := container_ip(running, ipv4_only=True)) is None:
        raise RuntimeError(f"workspace container {running.name!r} has no IPv4 address for SSH")
    return address


def _proxy_command(route: SSHRoute, address: str) -> list[str]:
    return [
        "ssh",
        *ssh_base_options(route.control_path),
        "-W",
        f"{address}:{WORKSPACE_SSH_PORT}",
        route.host,
    ]


def connection_options(workspace: Workspace, route: SSHRoute, address: str) -> list[str]:
    """Apply the fixed client contract through the Host's authenticated connection."""
    return [
        "-F",
        str(SSH_CONFIG_PATH),
        "-o",
        f"Port={WORKSPACE_SSH_PORT}",
        "-o",
        f"HostKeyAlias={workspace.ssh_alias}",
        "-o",
        f"ProxyCommand={shlex.join(_proxy_command(route, address))}",
    ]


def write_host_key(workspace: Workspace, public_key: bytes) -> None:
    """Pin the Ed25519 key returned by the management channel for this deployment."""
    blob = ed25519_blob(public_key)
    if blob is None:
        raise RuntimeError(f"invalid SSH host public key for {workspace.id!r}")
    content = f"{workspace.ssh_alias} ssh-ed25519 {blob.decode('ascii')}\n"
    _write_file(SSH_KNOWN_HOSTS_DIR / workspace.ssh_alias, content)


def ed25519_blob(public_key: bytes) -> bytes | None:
    """Extract the encoded SSH blob from a single Ed25519 public key line."""
    # The 51-byte SSH blob contains the algorithm and a 32-byte public key.
    match = re.fullmatch(rb"ssh-ed25519 ([A-Za-z0-9+/]{68})(?: [^\r\n]*)?\n?", public_key)
    if match is None or not base64.b64decode(match[1]).startswith(
        b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"
    ):
        return None
    return match[1]


def write_route(workspace: Workspace) -> None:
    """Publish or refresh the SSH route for an enrolled Workspace."""
    if not (SSH_KNOWN_HOSTS_DIR / workspace.ssh_alias).is_file():
        return
    proxy = shlex.join(
        [
            sys.executable,
            "-I",
            "-m",
            "control.workspaces.ssh",
            workspace.host,
            workspace.project,
            workspace.workspace,
        ]
    ).replace("%", "%%")
    content = "\n".join(
        [
            f"Host {workspace.ssh_alias}",
            f"  HostKeyAlias {workspace.ssh_alias}",
            f"  Port {WORKSPACE_SSH_PORT}",
            f"  ProxyCommand {proxy}",
            "",
        ]
    )
    _write_file(SSH_ROUTES_DIR / workspace.ssh_alias, content)


def _write_file(path: Path, content: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        dir=path.parent,
        text=True,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def remove_route(workspace: Workspace) -> None:
    """Remove the external SSH route and its pinned key on removal or replacement."""
    (SSH_ROUTES_DIR / workspace.ssh_alias).unlink(missing_ok=True)
    (SSH_KNOWN_HOSTS_DIR / workspace.ssh_alias).unlink(missing_ok=True)


def _main() -> int:
    """Resolve the current container address and relay SSH for an external client."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("project")
    parser.add_argument("workspace")
    args = parser.parse_args()
    resource = Resource(args.host, args.workspace, args.project)

    # OpenSSH sends SIGHUP when closing its ProxyCommand. Unwind the Host master too.
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.default_int_handler)
    transport = PodmanTransport([resource.host])
    try:
        running = runtime.require_container(transport.client(resource.host), resource)
        if (status := container_status(running)) != "running":
            raise ResourceConflict(f"workspace {resource.id!r} is {status}")
        address = container_address(running)
        route = transport.ssh_route(resource.host)
        return subprocess.run(_proxy_command(route, address), check=False).returncode  # noqa: S603
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Workspace SSH: {exc}", file=sys.stderr)
        return 1
    finally:
        transport.close()


if __name__ == "__main__":
    raise SystemExit(_main())
