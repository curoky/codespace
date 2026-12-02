"""Exercise doctor probes and log privacy without modifying the live environment."""

import importlib
import json
import os
import subprocess
from pathlib import Path
from threading import Barrier
from types import ModuleType, SimpleNamespace

import pytest


@pytest.fixture
def snapshot() -> ModuleType:
    return importlib.import_module("workspace_doctor.snapshot")


@pytest.fixture
def logs() -> ModuleType:
    return importlib.import_module("workspace_doctor.summarize_logs")


def test_cgroup_v1_uses_visible_mount_root(
    snapshot: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text("3:memory:/private-host-id/container\n")
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "memory.limit_in_bytes").write_text("4096")
    (memory / "memory.usage_in_bytes").write_text("1024")
    mount = {
        "target": str(memory),
        "fsroot": "/private-host-id/container",
        "fstype": "cgroup",
        "fs-options": "rw,memory",
    }
    monkeypatch.setattr(
        snapshot,
        "command",
        lambda _: {"status": "ok", "value": json.dumps({"filesystems": [mount]})},
    )

    result = snapshot.cgroups(proc)

    metrics = result["value"][0]["metrics"]
    assert metrics["memory.limit_in_bytes"]["value"] == 4096
    assert metrics["memory.usage_in_bytes"]["value"] == 1024
    assert metrics["memory.oom_control"]["status"] == "absent"
    assert "private-host-id" not in json.dumps(result)


def test_cgroup_v2_namespace_and_unlimited_limits(
    snapshot: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = tmp_path / "proc"
    (proc / "self").mkdir(parents=True)
    (proc / "self/cgroup").write_text("0::/\n")
    group = tmp_path / "cgroup"
    group.mkdir()
    (group / "memory.max").write_text("max")
    (group / "memory.current").write_text("512")
    mount = {
        "target": str(group),
        "fsroot": "/hidden-host-subtree",
        "fstype": "cgroup2",
        "fs-options": "rw",
    }
    monkeypatch.setattr(
        snapshot,
        "command",
        lambda _: {"status": "ok", "value": json.dumps({"filesystems": [mount]})},
    )

    result = snapshot.cgroups(proc)

    assert result["value"][0]["version"] == 2
    assert result["value"][0]["metrics"]["memory.max"]["value"] is None
    assert result["value"][0]["metrics"]["memory.current"]["value"] == 512
    assert "hidden-host-subtree" not in json.dumps(result)


@pytest.mark.parametrize("membership", ["/other/container", "/mounted/../secret", "relative"])
def test_cgroup_mapping_does_not_guess_ancestor(snapshot: ModuleType, membership: str) -> None:
    with pytest.raises(ValueError):
        snapshot.cgroup_directory({"target": "/sys/fs/cgroup", "fsroot": "/mounted"}, membership)


@pytest.mark.parametrize(
    "name,value", [("cpu.cfs_quota_us", "-1"), ("memory.limit_in_bytes", "9223372036854771712")]
)
def test_v1_unlimited_values_are_not_capacity(
    snapshot: ModuleType, tmp_path: Path, name: str, value: str
) -> None:
    path = tmp_path / name
    path.write_text(value)
    assert snapshot.metric(path) is None


def test_inventory_reports_broken_link_without_running_commands(
    snapshot: ModuleType, tmp_path: Path
) -> None:
    launcher = tmp_path / "launcher"
    launcher.write_text("#!/bin/sh\nexit 99\n")
    launcher.chmod(0o755)
    (tmp_path / "broken").symlink_to(tmp_path / "absent")

    result = snapshot.inventory(tmp_path)

    assert result["entries"] == ["broken", "launcher"]
    assert result["executable_entries"] == 1
    assert result["issues"]["broken"]["value"]["target_available"] is False
    assert not result["truncated"]


def test_command_timeout_and_private_stderr(
    snapshot: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(snapshot.shutil, "which", lambda _: "/usr/bin/fixture")

    def timed_out(*args: object, **kwargs: object) -> None:
        assert kwargs["timeout"] == 5
        raise subprocess.TimeoutExpired("fixture", 5, stderr="private-token")

    monkeypatch.setattr(snapshot.subprocess, "run", timed_out)
    assert snapshot.command(["fixture"]) == {"status": "timeout"}
    monkeypatch.setattr(
        snapshot.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 111, "", "private-token"),
    )
    assert snapshot.command(["fixture"]) == {"status": "command_failed", "exit_code": 111}


def test_permission_failures_remain_unknown_facts(snapshot: ModuleType) -> None:
    def denied() -> None:
        raise PermissionError(13, "private path")

    assert snapshot.probe(denied) == {"status": "permission_denied"}


@pytest.mark.parametrize(
    "error,status", [("AccessDenied", "permission_denied"), ("NoSuchProcess", "absent")]
)
def test_psutil_failures_remain_unknown_facts(
    snapshot: ModuleType, error: str, status: str
) -> None:
    def unavailable() -> None:
        raise getattr(snapshot.psutil, error)(pid=1)

    assert snapshot.probe(unavailable) == {"status": status}


def test_process_inventory_is_bounded_and_omits_private_fields(
    snapshot: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    def process_iter(fields: list[str], ad_value: object) -> object:
        assert fields == ["pid", "ppid", "name", "status"]
        assert ad_value is None
        for pid in range(5000):
            yield SimpleNamespace(
                info={
                    "pid": pid,
                    "ppid": 1,
                    "name": "fixture",
                    "status": snapshot.psutil.STATUS_ZOMBIE if pid == 0 else None,
                    "cmdline": ["private-token"],
                }
            )

    monkeypatch.setattr(snapshot.psutil, "process_iter", process_iter)
    result = snapshot.processes()
    assert result["count"] == 4096
    assert result["truncated"]
    assert result["unreadable"] == 4095
    assert len(result["zombies"]) == 1
    assert "private-token" not in json.dumps(result)


@pytest.mark.parametrize(
    "line,severity",
    [
        ("WARN unexpected error decrypting CEK: bad key", "warning"),
        ("list cache tags timed out", "unclassified"),
        ("request completed with error counter=0", "unclassified"),
        ("INFO request completed with error counter=0", "info"),
        ("time=2026-11-30 level=error message=failed", "error"),
        ('{"level":"info","msg":"request completed with error counter=0"}', "info"),
    ],
)
def test_log_severity_requires_explicit_label(logs: ModuleType, line: str, severity: str) -> None:
    assert logs.summarize([line])["levels"] == {severity: 1}


def test_log_summary_never_returns_messages_or_private_fields(logs: ModuleType) -> None:
    result = logs.summarize(
        [
            json.dumps(
                {
                    "level": 30,
                    "msg": "ws_runtime_metrics",
                    "counters": {"errors": 5},
                    "token": "private-token",
                }
            ),
            json.dumps(
                {
                    "level": 40,
                    "msg": "Background provider refresh failed password=short-secret",
                    "provider": "copilot",
                    "error": {"authorization": "Bearer private-token"},
                }
            ),
            "WARN failed to decode history record short-id: bad key, "
            "given decryption key: private-key",
            "list cache tags timed out: https://user:password@example.invalid/path?token=private-token",
            "cache index refreshed: 10 entries",
        ]
    )
    assert result["levels"].get("info") == 1
    assert not result["levels"].get("error")
    assert result["signatures"] == {
        "provider_refresh_failed": 1,
        "history_bad_key": 1,
        "cache_index_timeout": 1,
        "cache_index_refreshed": 1,
    }
    assert result["provider_warnings"] == {"copilot": 1}
    output = json.dumps(result)
    for private in (
        "short-secret",
        "private-token",
        "private-key",
        "short-id",
        "example.invalid",
        "password",
    ):
        assert private not in output


def test_log_tail_is_bounded_and_drops_partial_first_line(logs: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "s6.fixture.log"
    path.write_text("x" * 300000 + "\nfirst\nsecond\nthird\n")
    records, truncated = logs.read_tail(path, 2)
    assert records == ["second", "third"]
    assert truncated


def test_log_reader_rejects_secret_paths_symlinks_and_fifos(
    logs: ModuleType, tmp_path: Path
) -> None:
    secret = tmp_path / "auth.json"
    secret.write_text("private-token")
    assert logs.summarize_file(secret, 100)["status"] == "not_s6_log"
    link = tmp_path / "s6.link.log"
    link.symlink_to(secret)
    assert logs.summarize_file(link, 100)["status"] == "io_error"
    fifo = tmp_path / "s6.fifo.log"
    os.mkfifo(fifo)
    assert logs.summarize_file(fifo, 100)["status"] == "invalid_file"


@pytest.fixture
def baseline() -> ModuleType:
    return importlib.import_module("workspace_doctor.baseline")


@pytest.mark.parametrize("details", [False, True])
def test_fast_baseline_is_parallel_offline_and_preserves_unknown_facts(
    baseline: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    details: bool,
) -> None:
    barrier = Barrier(2)

    def facts() -> dict[str, object]:
        barrier.wait(timeout=2)
        return {
            "system": {"cgroups": {"status": "permission_denied"}},
            "image": {
                "environment": {"PATH": "/bin:/fixture"},
                "installation_entries": {
                    "/fixture": {
                        "status": "ok",
                        "value": {
                            "entries": ["entry"],
                            "truncated": True,
                            "issues": {"broken": {"status": "absent"}},
                        },
                    }
                },
            },
        }

    def logs() -> dict[str, object]:
        barrier.wait(timeout=2)
        return {"truncated": True}

    monkeypatch.setattr(baseline, "snapshot", facts)
    monkeypatch.setattr(baseline, "logs", logs)
    for name in ("network", "listeners", "gpu"):
        monkeypatch.setattr(baseline, name, lambda: {"status": "ok"})
    for name in ("version", "health", "storage"):
        monkeypatch.setattr(baseline, name, lambda _: {"status": "ok"})

    def compared(environment: dict[str, object]) -> dict[str, object]:
        assert environment["PATH"] == "/bin:/fixture"
        return {"status": "ok", "changed_variables": []}

    monkeypatch.setattr(baseline, "profile", compared)

    def no_external(_: str) -> None:
        pytest.fail("offline mode attempted an external probe")

    monkeypatch.setattr(baseline, "dns", no_external)
    monkeypatch.setattr(baseline, "https", no_external)
    result = baseline.collect(offline=True, details=details)
    assert result["external_network"] == "skipped_offline"
    probes = result["probes"]
    facts = probes["snapshot"]["value"]
    assert facts["system"]["cgroups"]["status"] == "permission_denied"
    entry = facts["image"]["installation_entries"]["/fixture"]["value"]
    assert entry["truncated"] and entry["issues"]["broken"]["status"] == "absent"
    assert ("entries" in entry) == details
    assert ("PATH" in facts["image"]["environment"]) == details
    assert probes["logs"]["value"]["truncated"]
    assert all("duration_ms" in probe for probe in probes.values())


def test_version_reads_stderr_without_echoing_private_values(
    baseline: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(baseline.shutil, "which", lambda _: "/usr/bin/java")
    monkeypatch.setattr(
        baseline.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args,
            0,
            "",
            'openjdk version "27.0.1.1" token=private-token',
        ),
    )
    assert baseline.version(["java", "-version"]) == {"status": "ok", "version": "27.0.1.1"}


def test_https_distinguishes_tls_errors_and_never_sends_proxy_credentials(
    baseline: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        baseline, "command", lambda _: {"status": "command_failed", "exit_code": 60}
    )
    assert baseline.https("example.invalid")["status"] == "tls_verify_failed"
    monkeypatch.setenv("HTTPS_PROXY", "http://user:private-token@example.invalid:8080")
    assert baseline.https("example.invalid") == {"status": "credential_proxy_not_probed"}


def test_local_health_excludes_private_response_fields_and_rejects_invalid_json_shape(
    baseline: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(baseline.Path, "is_socket", lambda _: True)
    monkeypatch.setattr(
        baseline,
        "command",
        lambda _: {
            "status": "ok",
            "value": json.dumps(
                {
                    "state": "ready",
                    "error": None,
                    "public_key": "private-token",
                }
            )
            + "\n200",
        },
    )
    assert baseline.health("agent") == {
        "status": "ok",
        "http_status": 200,
        "state": "ready",
        "error_present": False,
    }
    monkeypatch.setattr(baseline, "command", lambda _: {"status": "ok", "value": "[]\n200"})
    assert baseline.probe(lambda: baseline.health("agent")) == {"status": "invalid_data"}
