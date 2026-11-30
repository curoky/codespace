"""Run bounded baseline probes together and return compact, non-secret facts."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from itertools import islice
from pathlib import Path
from typing import Annotated, cast
from urllib.parse import urlsplit

import typer

from workspace_doctor.snapshot import command, probe, read_text, snapshot, storage
from workspace_doctor.summarize_logs import summarize_file


def version(arguments: list[str]) -> dict[str, object]:
    executable = shutil.which(arguments[0])
    if executable is None:
        return {"status": "not_on_path"}
    try:
        result = subprocess.run(  # noqa: S603
            [executable, *arguments[1:]],
            env={**os.environ, "GOTOOLCHAIN": "local"},
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    except OSError:
        return {"status": "execution_error"}
    if result.returncode:
        return {"status": "command_failed", "exit_code": result.returncode}
    # Java uses stderr. Return a version token, never arbitrary CLI output.
    match = re.search(
        r"(?<![\d.])\d+\.\d+(?:\.\d+)*(?:[-+][a-zA-Z0-9.]+)?\b", result.stdout + result.stderr
    )
    return {"status": "ok", "version": match[0]} if match else {"status": "unrecognized_version"}


def logs() -> dict[str, object]:
    paths = sorted(islice(Path("/var/log").glob("s6.*.log"), 65))
    return {
        "truncated": len(paths) > 64,
        "files": {str(path): summarize_file(path, 200) for path in paths[:64]},
    }


def https(host: str) -> dict[str, object]:
    # Do not send proxy credentials or read curl's user configuration.
    if any(
        urlsplit(os.environ.get(key, "")).username is not None
        for key in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")
    ):
        return {"status": "credential_proxy_not_probed"}
    result = command(
        [
            "curl",
            "-q",
            "--silent",
            "--max-time",
            "3",
            "--output",
            "/dev/null",
            "--write-out",
            "%{http_code} %{ssl_verify_result}",
            f"https://{host}",
        ]
    )
    if result["status"] == "ok":
        values = str(result["value"]).split()
        result = {"status": "ok", "http_status": int(values[0]), "tls_verify": int(values[1])}
    elif result["status"] == "command_failed":
        result["status"] = {
            6: "dns_failed",
            7: "connection_failed",
            28: "timeout",
            35: "tls_handshake_failed",
            60: "tls_verify_failed",
        }.get(cast(int, result["exit_code"]), "command_failed")
    return result


def dns(host: str) -> dict[str, object]:
    result = command(["getent", "ahosts", host])
    if result["status"] == "ok":
        result = {
            "status": "ok",
            "address_count": len({line.split()[0] for line in str(result["value"]).splitlines()}),
        }
    return result


def network() -> dict[str, object]:
    route = command(["ip", "-j", "route", "show", "default"])
    if route["status"] == "ok":
        route = {"status": "ok", "default_route_present": bool(json.loads(str(route["value"])))}
    return {
        "route": route,
        "proxy_present": any(
            os.environ.get(key) for key in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")
        ),
    }


def listeners() -> dict[str, object]:
    result = command(["ss", "-lnt", "--no-header"])
    if result["status"] == "ok":
        return {
            "status": "ok",
            "tcp_addresses": [line.split()[3] for line in str(result["value"]).splitlines()],
        }
    return result


def gpu() -> dict[str, object]:
    if not Path("/dev/nvidiactl").exists():
        return {"status": "not_applicable"}
    result = command(
        [
            "nvidia-smi",
            "--query-gpu=index,name,driver_version,memory.total,memory.used",
            "--format=csv,noheader",
        ]
    )
    if result["status"] == "ok":
        rows = [line.split(", ") for line in str(result["value"]).splitlines()]
        result = {
            "status": "ok",
            "devices": [
                {
                    "index": int(row[0]),
                    "name": row[1],
                    "driver": row[2],
                    "memory_mib": int(row[3].split()[0]),
                    "used_mib": int(row[4].split()[0]),
                }
                for row in rows
            ],
        }
    return result


def health(name: str) -> dict[str, object]:
    arguments = ["curl", "-q", "--silent", "--max-time", "3", "--noproxy", "*"]
    if name in {"podman", "agent"}:
        socket = Path(
            "/run/user/5230/podman/podman.sock"
            if name == "podman"
            else "/run/codespace-control/agent.sock"
        )
        if not socket.is_socket():
            return {"status": "absent"}
        arguments.extend(
            [
                "--unix-socket",
                str(socket),
                "http://localhost/" + ("_ping" if name == "podman" else "status"),
            ]
        )
    else:
        definition = read_text(Path("/run/service") / name / "run")
        if name == "paseo":
            endpoint = re.search(r"http://127\.0\.0\.1:\d+/api/health", definition)
            if endpoint is None:
                return {"status": "endpoint_not_declared"}
            arguments.append(endpoint[0])
        else:
            port = re.search(r"--port\s+(\d+)", definition)
            if "--host 127.0.0.1" not in definition or port is None:
                return {"status": "endpoint_not_declared"}
            arguments.append(f"http://127.0.0.1:{port[1]}/nix-cache-info")
    arguments.extend(["--write-out", "\n%{http_code}"])
    result = command(arguments)
    if result["status"] != "ok":
        return result
    body, _, code = str(result["value"]).rpartition("\n")
    facts: dict[str, object] = {"status": "ok", "http_status": int(code)}
    if int(code) != 200:
        return facts
    if name == "podman":
        facts["responded_ok"] = body == "OK"
    elif name == "agent":
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        state = data.get("state")
        facts["state"] = (
            state
            if isinstance(state, str) and state in {"starting", "ready", "failed"}
            else "unknown"
        )
        facts["error_present"] = bool(data.get("error"))
    elif name == "paseo":
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        facts["responded_ok"] = data.get("status") == "ok"
    return facts


def profile(environment: dict[str, object]) -> dict[str, object]:
    program = (
        "import json,os; print(json.dumps({key:os.environ.get(key) for key in "
        + repr(list(environment))
        + "}))"
    )
    result = command(
        [
            "bash",
            "--noprofile",
            "--norc",
            "-c",
            "set -e; . /etc/profile.d/app.sh; "
            + shlex.quote(sys.executable)
            + " -c "
            + shlex.quote(program),
        ]
    )
    if result["status"] != "ok":
        return result
    after = json.loads(str(result["value"]))
    return {
        "status": "ok",
        "changed_variables": [key for key in environment if after.get(key) != environment[key]],
    }


def compact(facts: dict[str, object]) -> dict[str, object]:
    image = cast(dict[str, object], facts["image"])
    for entry in cast(dict[str, dict[str, object]], image["installation_entries"]).values():
        value = cast(dict[str, object], entry.get("value", {}))
        if "entries" in value:
            value["entry_count"] = len(cast(list[str], value.pop("entries")))
    environment = cast(dict[str, object], image["environment"])
    environment["path_entry_count"] = len(str(environment.pop("PATH", "")).split(":"))
    return facts


def timed(read: Callable[[], object]) -> dict[str, object]:
    started = time.monotonic()
    result = probe(read)
    result["duration_ms"] = round((time.monotonic() - started) * 1000)
    return result


def collect(*, offline: bool, details: bool) -> dict[str, object]:
    started = time.monotonic()
    jobs: dict[str, Callable[[], object]] = {
        "snapshot": snapshot,
        "logs": logs,
        "network": network,
        "listeners": listeners,
        "gpu": gpu,
    }
    for name in ("resource", "secret"):
        jobs["mount_" + name] = partial(storage, Path("/opt") / name)
    for name, arguments in {
        "python": ["python", "--version"],
        "uv": ["uv", "--version"],
        "node": ["node", "--version"],
        "java": ["java", "-XX:-UsePerfData", "-version"],
        "go": ["go", "version"],
        "nix": ["nix", "--version"],
        "gcc": ["gcc", "--version"],
        "clang": ["clang", "--version"],
        "rust_toolchain_metadata": ["rustup", "toolchain", "list"],
    }.items():
        jobs["version_" + name] = partial(version, arguments)
    for name in ("podman", "agent", "paseo", "nixcache"):
        jobs["health_" + name] = partial(health, name)
    if not offline:
        for host in ("pypi.org", "github.com"):
            jobs["dns_" + host] = partial(dns, host)
            jobs["https_" + host] = partial(https, host)
    # Executor shutdown waits for every probe; cancelling a Future cannot stop its thread.
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {name: executor.submit(timed, read) for name, read in jobs.items()}
        results = {name: future.result() for name, future in futures.items()}
    if results["snapshot"]["status"] == "ok":
        facts = cast(dict[str, object], results["snapshot"]["value"])
        image = cast(dict[str, object], facts["image"])
        results["profile_comparison"] = timed(
            partial(profile, cast(dict[str, object], image["environment"]))
        )
        if not details:
            compact(facts)
    return {
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "external_network": "skipped_offline" if offline else "probed",
        "probes": results,
    }


def main(
    offline: Annotated[
        bool, typer.Option(help="Skip public DNS/HTTPS; dependency setup also uses offline cache")
    ] = False,
    details: Annotated[
        bool, typer.Option(help="Include full installation inventory and PATH")
    ] = False,
) -> None:
    """Collect one parallel system/image baseline; health conclusions belong to the skill."""
    typer.echo(json.dumps(collect(offline=offline, details=details), separators=(",", ":")))


def cli() -> None:
    typer.run(main)
