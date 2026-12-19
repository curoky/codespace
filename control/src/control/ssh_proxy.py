"""Zero-dependency OpenSSH ProxyCommand helper for Workspace SSH connections.

Reuses a per-Host ControlPersist master with a forwarded Podman Unix socket to
resolve the Workspace container's current IPv4 address, then replaces itself
with ``ssh -W <ip>:22 <host>`` so no Python process stays resident.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import quote

SSH_MUX_DIR = Path.home() / ".ssh/codespace/mux"
_PODMAN_SOCKET = "/run/podman/podman.sock"
_WORKSPACE_SSH_PORT = 22
_PERSIST = "10m"


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: Path, timeout: float = 10.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(str(self._socket_path))
        self.sock = sock


def _mux_paths(host: str) -> tuple[Path, Path]:
    SSH_MUX_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    SSH_MUX_DIR.chmod(0o700)
    digest = hashlib.sha256(host.encode()).hexdigest()[:12]
    return SSH_MUX_DIR / f"c-{digest}.sock", SSH_MUX_DIR / f"p-{digest}.sock"


def _ensure_master(host: str, control_path: Path, podman_path: Path) -> None:
    ssh_bin = _ssh_bin()
    subprocess.run(  # noqa: S603
        [
            ssh_bin,
            "-O",
            "exit",
            "-F",
            "/dev/null",
            "-o",
            "BatchMode=yes",
            "-o",
            f"ControlPath={control_path}",
            host,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )
    control_path.unlink(missing_ok=True)
    podman_path.unlink(missing_ok=True)
    old_umask = os.umask(0o077)
    try:
        result = subprocess.run(  # noqa: S603
            [
                ssh_bin,
                "-o",
                "BatchMode=yes",
                "-o",
                "ControlMaster=auto",
                "-o",
                f"ControlPersist={_PERSIST}",
                "-o",
                f"ControlPath={control_path}",
                "-o",
                "ConnectTimeout=10",
                "-o",
                "ServerAliveInterval=5",
                "-o",
                "ServerAliveCountMax=3",
                "-o",
                "Compression=no",
                "-o",
                "IPQoS=none",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "StreamLocalBindUnlink=yes",
                "-L",
                f"{podman_path}:{_PODMAN_SOCKET}",
                host,
                "true",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
    finally:
        os.umask(old_umask)
    if result.returncode != 0:
        detail = result.stderr.strip() or f"ssh exited with code {result.returncode}"
        raise RuntimeError(f"failed to connect to host {host!r}: {detail}")


def _inspect_container(podman_path: Path, container_name: str) -> dict[str, object]:
    conn = _UnixHTTPConnection(podman_path, timeout=10.0)
    try:
        conn.request("GET", f"/v4.0.0/libpod/containers/{quote(container_name, safe='')}/json")
        resp = conn.getresponse()
        body = resp.read()
    finally:
        conn.close()
    if resp.status == 404:
        raise RuntimeError(f"workspace container {container_name!r} not found")
    if resp.status != 200:
        raise RuntimeError(f"podman inspect failed ({resp.status})")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise RuntimeError("podman inspect returned invalid JSON")
    return data


def _extract_ipv4(attrs: dict[str, object], project: str, container_name: str) -> str:
    config = attrs.get("Config")
    labels = config.get("Labels") if isinstance(config, dict) else None
    if (
        not isinstance(labels, dict)
        or labels.get("codespace.kind") != "workspace"
        or labels.get("codespace.name") != project
    ):
        raise RuntimeError(
            f"container {container_name!r} does not match Workspace labels for {project!r}"
        )
    state = attrs.get("State")
    status = state.get("Status") if isinstance(state, dict) else None
    if status != "running":
        raise RuntimeError(f"workspace {container_name!r} is {status}")
    net_settings = attrs.get("NetworkSettings")
    networks = net_settings.get("Networks") if isinstance(net_settings, dict) else None
    if isinstance(networks, dict):
        for name in sorted(networks, key=lambda key: (key != "podman", key)):
            net = networks[name]
            raw_ip = net.get("IPAddress", "") if isinstance(net, dict) else ""
            if not isinstance(raw_ip, str) or not raw_ip:
                continue
            try:
                addr = ip_address(raw_ip)
            except ValueError:
                continue
            if addr.version == 4 and not addr.is_loopback and not addr.is_unspecified:
                return str(addr)
    raise RuntimeError(f"workspace container {container_name!r} has no IPv4 address")


def resolve_workspace_ipv4(host: str, project: str) -> tuple[Path, str]:
    """Ensure a reusable Host master exists and return ``(control_path, container_ipv4)``."""
    control_path, podman_path = _mux_paths(host)
    container_name = f"space-{project}"
    attrs: dict[str, object] | None = None
    if control_path.exists() and podman_path.exists():
        try:
            attrs = _inspect_container(podman_path, container_name)
        except OSError, http.client.HTTPException:
            attrs = None
    if attrs is None:
        _ensure_master(host, control_path, podman_path)
        attrs = _inspect_container(podman_path, container_name)
    return control_path, _extract_ipv4(attrs, project, container_name)


def _ssh_bin() -> str:
    ssh_bin = shutil.which("ssh")
    if ssh_bin is None:
        raise RuntimeError("ssh executable not found in PATH")
    return ssh_bin


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host")
    parser.add_argument("project")
    args = parser.parse_args()
    try:
        ssh_bin = _ssh_bin()
        control_path, address = resolve_workspace_ipv4(args.host, args.project)
    except Exception as exc:
        print(f"Workspace SSH: {exc}", file=sys.stderr)
        return 1
    os.execv(  # noqa: S606
        ssh_bin,
        [
            ssh_bin,
            "-o",
            "BatchMode=yes",
            "-o",
            "ControlMaster=no",
            "-o",
            f"ControlPath={control_path}",
            "-W",
            f"{address}:{_WORKSPACE_SSH_PORT}",
            args.host,
        ],
    )


if __name__ == "__main__":
    raise SystemExit(main())
