#!/usr/bin/env python3
"""Recreate Control on the Mac's rootful Podman Machine."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

NAME = "codespace-control"
SHARED = "/home/x/.ssh/codespace"


def podman(*args: str) -> str:
    return subprocess.check_output(  # noqa: S603
        ["podman", "--connection", "podman-machine-default-root", *args],  # noqa: S607
        text=True,
    ).strip()


def mount_plan(home: Path, reads: dict[str, str]) -> tuple[list[str], list[str]]:
    shared = home / ".ssh/codespace"
    if shared.is_symlink():
        raise ValueError(f"expected a dedicated directory: {shared}")
    shared.mkdir(mode=0o700, parents=True, exist_ok=True)
    shared.chmod(0o700)
    allowed = {"workspaces", "known_hosts.d"}
    for item in shared.iterdir():
        if item.name not in allowed or item.is_symlink() or not item.is_dir():
            raise ValueError(f"move the Mac-only file out of the shared directory: {item}")
    for name in allowed:
        directory = shared / name
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
        if any(p.is_symlink() or not p.is_file() for p in directory.iterdir()):
            raise ValueError(f"expected regular files in {directory}")

    mounts = ["--mount", f"type=bind,src={shared},dst={SHARED},rw"]
    files = []
    reserved = [PurePosixPath(p) for p in (SHARED, "/etc/codespace", "/opt/control", "/run")]
    private = (home / ".ssh/codespace-client").resolve()
    for source, destination in [("~/.ssh/config", "/home/x/.ssh/config"), *reads.items()]:
        path = home / source[2:] if source.startswith("~/") else Path(source)
        src = path.resolve(strict=True)
        dst = PurePosixPath(destination)
        if (
            not path.is_absolute()
            or dst.root != "/"
            or ".." in dst.parts
            or src.is_relative_to(shared.resolve())
            or src.is_relative_to(private)
            or path.is_relative_to(home / ".ssh/codespace-client")
            or path.is_relative_to(shared)
            or any(dst.is_relative_to(p) or p.is_relative_to(dst) for p in reserved)
            or "," in f"{src}{dst}"
        ):
            raise ValueError(f"invalid Host authentication input or destination: {source} -> {dst}")
        reserved.append(dst)
        mounts += ["--mount", f"type=bind,src={src},dst={dst},ro"]
        if src.is_dir() and str(dst) == "/var/lib/codespace/krb5-source":
            if {p.name for p in src.iterdir()} != {"krb5_ccache"} or (
                src / "krb5_ccache"
            ).is_symlink():
                raise ValueError(f"expected a dedicated Kerberos cache directory: {src}")
            src, dst = src / "krb5_ccache", dst / "krb5_ccache"
        if not src.is_file():
            raise ValueError(f"expected an individual authentication file: {src}")
        files.append(str(dst))
    return mounts, files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default="localhost/codespace-control:private")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("run on the target Mac")

    home = Path.home()
    settings = home / ".config/codespace/control-mounts.json"
    try:
        reads = json.loads(settings.read_bytes()) if settings.exists() else {}
        if not isinstance(reads, dict) or not all(isinstance(v, str) for v in reads.values()):
            raise ValueError(
                f"expected a JSON object mapping Mac files to container paths: {settings}"
            )
        mounts, files = mount_plan(home, reads)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    image = podman("image", "inspect", "--format", "{{.Id}}", args.image)
    ports = podman(
        "run",
        "--rm",
        "--network=none",
        "--read-only",
        "--user=x",
        *mounts,
        "--entrypoint=python",
        image,
        "/opt/control/deployment-plan.py",
        *files,
    ).splitlines()
    if not ports or not all(re.fullmatch(r"[0-9]+(?:-[0-9]+)?", port) for port in ports):
        parser.error("candidate image returned an invalid port plan")
    publish = [arg for port in ports for arg in ("-p", f"127.0.0.1:{port}:{port}/tcp")]
    existing = podman(
        "ps",
        "-a",
        "--filter",
        f"name=^{NAME}$",
        "--format",
        '{{.Names}} {{.Label "codespace.control"}}',
    )
    if existing and existing != f"{NAME} true":
        parser.error(f"{NAME} belongs to another application")
    podman("network", "create", "--ignore", NAME)
    podman(
        "run",
        "-d",
        "--replace",
        "--name",
        NAME,
        "--label=codespace.control=true",
        "--network",
        NAME,
        "--read-only",
        "--restart=unless-stopped",
        "--tmpfs",
        "/run:rw,exec,nosuid,nodev,mode=0755",
        *mounts,
        *publish,
        image,
    )
    url = "http://127.0.0.1:8003/"
    subprocess.run(  # noqa: S603
        [
            "/usr/bin/curl",
            "-fsS",
            "--noproxy",
            "*",
            "--retry",
            "20",
            "--retry-connrefused",
            "--retry-delay",
            "1",
            "--max-time",
            "2",
            "--retry-max-time",
            "20",
            "-o",
            "/dev/null",
            url,
        ],
        check=True,
    )
    print(url)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
