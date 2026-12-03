"""Collect bounded, read-only facts; leave health judgments to the doctor skill."""

import errno
import json
import os
import platform
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import cast

import psutil
import typer


def probe(read: Callable[[], object]) -> dict[str, object]:
    try:
        return {"status": "ok", "value": read()}
    except psutil.AccessDenied:
        return {"status": "permission_denied"}
    except psutil.NoSuchProcess:
        return {"status": "absent"}
    except OSError as error:
        reason = {
            errno.EACCES: "permission_denied",
            errno.EPERM: "permission_denied",
            errno.ENOENT: "absent",
        }.get(error.errno or 0, "io_error")
        return {"status": reason}
    except ValueError, KeyError, IndexError:
        return {"status": "invalid_data"}


def read_text(path: Path) -> str:
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("not a regular file")
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("input too large")
    return data.decode("utf-8")


def command(arguments: list[str]) -> dict[str, object]:
    executable = shutil.which(arguments[0])
    if executable is None:
        return {"status": "tool_missing"}
    try:
        result = subprocess.run(  # noqa: S603
            [executable, *arguments[1:]],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except OSError:
        return {"status": "execution_error"}
    # stderr can contain private paths or values; never return it.
    if result.returncode:
        return {"status": "command_failed", "exit_code": result.returncode}
    if len(result.stdout) > 65536:
        return {"status": "output_too_large"}
    return {"status": "ok", "value": result.stdout.strip()}


def file_info(path: Path) -> dict[str, object]:
    link = path.lstat()
    try:
        target = path.stat()
    except FileNotFoundError:
        return {"symlink": stat.S_ISLNK(link.st_mode), "target_available": False}
    return {
        "mode": oct(stat.S_IMODE(target.st_mode)),
        "uid": target.st_uid,
        "gid": target.st_gid,
        "symlink": stat.S_ISLNK(link.st_mode),
        "target_available": True,
        "resolved": str(path.resolve()),
        "regular_file": stat.S_ISREG(target.st_mode),
        "readable": os.access(path, os.R_OK),
        "writable": os.access(path, os.W_OK),
        "executable": os.access(path, os.X_OK),
    }


def inventory(directory: Path) -> dict[str, object]:
    # Only inspect one directory level; do not descend into payloads or caches.
    with os.scandir(directory) as entries:
        sample = list(islice(entries, 2049))
        paths = [Path(entry.path) for entry in sample[:2048] if not entry.name.startswith(".")]
    issues = {}
    executable_count = 0
    for path in paths:
        info = probe(partial(file_info, path))
        value = cast(dict[str, object], info.get("value", {}))
        if info["status"] != "ok" or not value["target_available"]:
            issues[path.name] = info
        else:
            executable_count += bool(value["executable"])
    return {
        "truncated": len(sample) > 2048,
        "entries": sorted(path.name for path in paths),
        "executable_entries": executable_count,
        "issues": issues,
    }


def metric(path: Path) -> object:
    value = read_text(path).strip()
    if value == "max":
        return None
    if value.isdecimal() or re.fullmatch(r"-\d+", value):
        number = int(value)
        if path.name in {"memory.limit_in_bytes", "cpu.cfs_quota_us"}:
            return None if number < 0 or number >= 2**63 - 2**20 else number
        return number
    # cgroup/PSI fields are numeric; do not echo arbitrary contents on parse failure.
    if not re.fullmatch(r"[a-z0-9_=.,\s-]*", value):
        raise ValueError("invalid metric")
    return value


def cgroup_directory(mount: dict[str, str], membership: str) -> Path:
    member = PurePosixPath(membership)
    root = PurePosixPath(mount["fsroot"])
    if ".." in member.parts or ".." in root.parts or not member.is_absolute():
        raise ValueError("invalid cgroup path")
    # A cgroup namespace may report '/' even when mountinfo exposes a host subtree.
    relative = PurePosixPath(".") if member == PurePosixPath("/") else member.relative_to(root)
    return Path(mount["target"]) / relative


def cgroups(proc: Path) -> dict[str, object]:
    mounts = command(
        ["findmnt", "--json", "-t", "cgroup,cgroup2", "-o", "TARGET,FSROOT,FSTYPE,FS-OPTIONS"]
    )
    if mounts["status"] != "ok":
        return mounts
    memberships = {}
    for line in read_text(proc / "self/cgroup").splitlines():
        _, controller_names, path = line.split(":", 2)
        for controller in controller_names.split(","):
            memberships[controller] = path
    measurements = []
    v1 = {
        "cpu": ["cpu.cfs_quota_us", "cpu.cfs_period_us", "cpu.stat"],
        "cpuset": ["cpuset.cpus"],
        "memory": [
            "memory.limit_in_bytes",
            "memory.usage_in_bytes",
            "memory.failcnt",
            "memory.oom_control",
        ],
        "pids": ["pids.max", "pids.current", "pids.events"],
    }
    for mount in json.loads(str(mounts["value"]))["filesystems"]:
        if mount["fstype"] == "cgroup2":
            controllers = [""]
            names = [
                "cpu.max",
                "cpu.stat",
                "memory.max",
                "memory.current",
                "memory.events",
                "pids.max",
                "pids.current",
                "pids.events",
            ]
        else:
            controllers = sorted(set(mount["fs-options"].split(",")) & v1.keys())
            names = [name for controller in controllers for name in v1[controller]]
        if not controllers:
            continue
        controller = controllers[0]
        location = probe(partial(cgroup_directory, mount, memberships.get(controller, "")))
        item: dict[str, object] = {
            "version": 2 if controller == "" else 1,
            "controllers": controllers,
        }
        if location["status"] == "ok":
            directory = Path(str(location["value"]))
            item["metrics"] = {name: probe(partial(metric, directory / name)) for name in names}
        else:
            item["location"] = location
        measurements.append(item)
    return {"status": "ok" if measurements else "absent", "value": measurements}


def storage(path: Path) -> dict[str, object]:
    info = file_info(path)
    filesystem = os.statvfs(path)
    info["capacity"] = psutil.disk_usage(str(path))._asdict()
    info["inodes"] = {"total": filesystem.f_files, "available": filesystem.f_favail}
    mount = command(["findmnt", "--json", "-T", str(path), "-o", "TARGET,FSTYPE,VFS-OPTIONS"])
    if mount["status"] == "ok":
        mount["value"] = json.loads(str(mount["value"]))["filesystems"]
    info["mount"] = mount
    return info


def s6_services(directory: Path) -> dict[str, object]:
    services = {}
    fields = ["up", "wantedup", "ready", "pid", "updownfor", "readyfor", "exitcode", "signum"]
    with os.scandir(directory) as entries:
        paths = [
            Path(entry.path) for entry in islice(entries, 65) if not entry.name.startswith(".")
        ]

    def service_status(path: Path) -> dict[str, object]:
        status = probe((path / "supervise/status").stat)
        if status["status"] == "ok":
            status = command(["s6-svstat", "-o", ",".join(fields), str(path)])
            if status["status"] == "ok":
                values = str(status["value"]).split()
                if len(values) != len(fields) or any(
                    value not in {"true", "false"} for value in values[:3]
                ):
                    status = {"status": "invalid_data"}
                else:
                    try:
                        status["value"] = {
                            key: value == "true" if index < 3 else int(value)
                            for index, (key, value) in enumerate(zip(fields, values, strict=True))
                        }
                    except ValueError:
                        status = {"status": "invalid_data"}
        return {
            "status": status,
            "notification_fd": probe(partial(metric, path / "notification-fd")),
        }

    with ThreadPoolExecutor(max_workers=8) as executor:
        services = dict(
            zip(
                (path.name for path in sorted(paths[:64])),
                executor.map(service_status, sorted(paths[:64])),
                strict=True,
            )
        )
    return {
        "services": services,
        "truncated": len(paths) > 64,
        "active_graph": command(["s6-rc", "-a", "list"]),
    }


def processes() -> dict[str, object]:
    fields = ["pid", "ppid", "name", "status"]
    records = [
        {field: process.info[field] for field in fields}
        for process in islice(psutil.process_iter(fields, ad_value=None), 4097)
    ]
    return {
        "count": min(len(records), 4096),
        "truncated": len(records) > 4096,
        "unreadable": sum(record["status"] is None for record in records[:4096]),
        "zombies": [
            record for record in records[:4096] if record["status"] == psutil.STATUS_ZOMBIE
        ],
    }


def snapshot() -> dict[str, object]:
    home = Path.home()
    proc = Path("/proc")
    paths = [
        home,
        Path(os.environ.get("WORKSPACE", "/workspace")),
        Path("/tmp"),  # noqa: S108 - inspect metadata only, never create temporary files.
        Path("/var/log"),
        Path("/dev/shm"),  # noqa: S108 - inspect shared-memory capacity only.
    ]
    environment = {
        key: os.environ.get(key)
        for key in (
            "PATH",
            "WORKSPACE",
            "JAVA_HOME",
            "RUSTUP_HOME",
            "CARGO_HOME",
            "UV_TOOL_DIR",
            "UV_TOOL_BIN_DIR",
            "UV_PYTHON_INSTALL_DIR",
            "UV_PYTHON_BIN_DIR",
            "CUDA_HOME",
            "LD_LIBRARY_PATH",
            "BUILDAH_ISOLATION",
            "TMUX_CONF_LOCAL",
        )
    }
    tools = {}
    for name in (
        "python",
        "python3",
        "uv",
        "node",
        "java",
        "javac",
        "rustup",
        "rustc",
        "cargo",
        "go",
        "nix",
        "gcc",
        "g++",
        "clang",
        "git",
        "ssh",
        "s6-svstat",
        "s6-svperms",
        "node-tool",
        "java-tool",
        "podman",
        "nvcc",
        "nvidia-smi",
    ):
        executable = shutil.which(name)
        tools[name] = (
            probe(partial(file_info, Path(executable))) if executable else {"status": "not_on_path"}
        )
    directories = [
        Path("/usr/local/bin"),
        Path("/usr/local/sbin"),
        Path("/usr/local/profile"),
        Path("/nix/var/nix/profiles/default/bin"),
        home / ".local/opt/uv/bin",
        home / ".local/opt/node/tools/bin",
        home / ".local/opt/java/tools/bin",
        Path("/opt/toolpack/usr/local/bin"),
        Path("/opt/toolpack/home/x/.local/opt/uv/bin"),
        Path("/opt/toolpack/home/x/.local/opt/java/tools/bin"),
    ]
    return {
        "time": datetime.now(UTC).isoformat(),
        "system": {
            "identity": {
                "uid": os.getuid(),
                "gid": os.getgid(),
                "kernel": os.uname().release,
                "architecture": os.uname().machine,
                "os": probe(
                    lambda: {
                        key: value
                        for key, value in platform.freedesktop_os_release().items()
                        if key in {"ID", "VERSION_ID", "PRETTY_NAME"}
                    }
                ),
                "pid1": probe(lambda: psutil.Process(1).name()),
            },
            "load_average": probe(psutil.getloadavg),
            "memory_scope": "proc-visible host totals; use cgroup limits for container capacity",
            "memory": probe(lambda: psutil.virtual_memory()._asdict()),
            "swap": probe(lambda: psutil.swap_memory()._asdict()),
            "processes": probe(processes),
            "pressure": {
                name: probe(partial(metric, proc / "pressure" / name))
                for name in ("cpu", "memory", "io")
            },
            "cgroups": probe(lambda: cgroups(proc)),
            "storage": {str(path): probe(partial(storage, path)) for path in paths},
        },
        "image": {
            "profile": probe(lambda: file_info(Path("/etc/profile.d/app.sh"))),
            "environment": environment,
            "tools": tools,
            "installation_entries": {
                str(path): probe(partial(inventory, path)) for path in directories
            },
            "s6": probe(lambda: s6_services(Path("/run/service"))),
            "payloads": {
                str(path): probe(partial(file_info, path))
                for path in (
                    Path("/opt/toolpack"),
                    Path("/opt/secret"),
                    Path("/dev/fuse"),
                    Path("/dev/nvidiactl"),
                    Path("/run/cdi/nvidia.yaml"),
                )
            },
        },
    }


def main() -> None:
    """Collect system and image facts without running installations or repairs."""
    typer.echo(json.dumps(snapshot(), indent=2))


def cli() -> None:
    typer.run(main)


if __name__ == "__main__":
    cli()
