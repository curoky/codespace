"""Exercise doctor probes and log privacy without modifying the live environment."""

import importlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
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


def test_snapshot_separates_system_and_image_without_collecting_credentials(
    snapshot: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SECRET_TOKEN", "private-token")
    monkeypatch.setattr(snapshot, "file_info", lambda _: {"target_available": True})
    monkeypatch.setattr(snapshot, "inventory", lambda _: {"entries": []})
    monkeypatch.setattr(snapshot, "storage", lambda _: {"bytes_available": 4096})
    monkeypatch.setattr(snapshot, "cgroups", lambda _: {"status": "ok", "value": []})
    monkeypatch.setattr(snapshot, "s6_services", lambda _: {"services": {}})
    monkeypatch.setattr(snapshot, "metric", lambda _: 0)
    monkeypatch.setattr(snapshot, "processes", lambda: {"count": 0})
    monkeypatch.setattr(
        snapshot.psutil, "Process", lambda _: SimpleNamespace(name=lambda: "s6-svscan")
    )
    monkeypatch.setattr(snapshot.psutil, "getloadavg", lambda: (0, 0, 0))
    for name in ("virtual_memory", "swap_memory"):
        monkeypatch.setattr(snapshot.psutil, name, lambda: SimpleNamespace(_asdict=dict))
    result = snapshot.snapshot()
    assert {"identity", "memory", "cgroups", "storage"} <= result["system"].keys()
    assert {"profile", "environment", "tools", "installation_entries", "s6", "payloads"} <= result[
        "image"
    ].keys()
    assert "private-token" not in json.dumps(result)
    assert "SECRET_TOKEN" not in result["image"]["environment"]


def test_native_s6_group_read_access_does_not_open_control(tmp_path: Path) -> None:
    executable = shutil.which("s6-svperms")
    if executable is None:
        pytest.skip("native s6-svperms is unavailable in this test environment")
    service = tmp_path / "service"
    supervise = service / "supervise"
    supervise.mkdir(parents=True, mode=0o700)
    (supervise / "status").write_bytes(b"fixture")
    # s6 publishes a readable status file; the supervise directory gates access.
    (supervise / "status").chmod(0o644)
    os.mkfifo(supervise / "control", mode=0o600)
    event = service / "event"
    event.mkdir(mode=0o700)
    events_before = event.stat().st_mode
    status_before = (supervise / "status").stat().st_mode

    result = subprocess.run(  # noqa: S603
        [executable, "-g", f":{os.getgid()}", str(service)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert supervise.stat().st_mode & stat.S_IXGRP
    assert (supervise / "status").stat().st_mode & stat.S_IRGRP
    assert (supervise / "status").stat().st_mode == status_before
    assert not (supervise / "control").stat().st_mode & stat.S_IWGRP
    assert event.stat().st_mode == events_before


def test_s6_down_ready_is_not_reported_healthy(
    snapshot: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = tmp_path / "service"
    (service / "supervise").mkdir(parents=True)
    (service / "supervise/status").write_bytes(b"fixture")
    (service / "notification-fd").write_text("3")

    def query(arguments: list[str]) -> dict[str, object]:
        if arguments[0] == "s6-svstat":
            assert arguments[2] == "up,wantedup,ready,pid,updownfor,readyfor,exitcode,signum"
            return {"status": "ok", "value": "false false true -1 60 60 0 -1"}
        return {"status": "ok", "value": "service"}

    monkeypatch.setattr(snapshot, "command", query)

    result = snapshot.s6_services(tmp_path)["services"]["service"]

    assert result["status"]["value"]["up"] is False
    assert result["status"]["value"]["ready"] is True
    assert result["notification_fd"]["value"] == 3


def test_log_metrics_do_not_count_as_errors(logs: ModuleType) -> None:
    result = logs.summarize(
        [
            json.dumps(
                {
                    "level": 30,
                    "msg": "ws_runtime_metrics",
                    "counters": {"errors": 5},
                    "token": "private-token",
                }
            )
        ]
    )
    assert result["levels"] == {"info": 1}
    assert not result["signatures"]
    assert "private-token" not in json.dumps(result)


def test_plain_warning_with_error_in_message_keeps_warning_level(logs: ModuleType) -> None:
    result = logs.summarize(["WARN unexpected error decrypting CEK: bad key"])
    assert result["levels"] == {"warning": 1}


def test_plain_log_without_level_keeps_unknown_severity(logs: ModuleType) -> None:
    result = logs.summarize(["list cache tags timed out"])
    assert result["levels"] == {"unclassified": 1}
    assert result["signatures"] == {"cache_index_timeout": 1}


@pytest.mark.parametrize(
    "line,severity",
    [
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


def test_log_cli_has_no_install_or_project_requirement(tmp_path: Path) -> None:
    path = tmp_path / "s6.fixture.log"
    path.write_text("WARN no space left on device\n")
    result = subprocess.run(  # noqa: S603
        [str(Path(sys.executable).parent / "workspace-doctor-logs"), str(path)],
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0
    assert json.loads(result.stdout)[str(path)]["signatures"] == {"no_space": 1}
    assert sorted(item.name for item in tmp_path.iterdir()) == ["s6.fixture.log"]


@pytest.fixture
def runner_environment(tmp_path: Path) -> dict[str, str]:
    """Stub only dependency preparation, retaining the native runner process lifecycle."""
    for command in ("bash", "setsid", "timeout"):
        if shutil.which(command) is None:
            pytest.skip(f"native {command} is unavailable")
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    worker = tmp_path / "worker.py"
    worker.write_text(
        "import json, os, signal, sys, time\n"
        "from pathlib import Path\n"
        "stage = Path(sys.argv[0]).name\n"
        "state = Path(os.environ['DOCTOR_STATE'])\n"
        "environment = Path(os.environ['TMPDIR'])\n"
        "if stage == 'uv':\n"
        "    venv = Path(os.environ['UV_PROJECT_ENVIRONMENT'])\n"
        "    assert venv.parent == environment\n"
        "    (environment / 'uv-fixture.lock').touch()\n"
        "    assert '--locked' in sys.argv and '--no-editable' in sys.argv\n"
        "    assert '--no-python-downloads' in sys.argv\n"
        "    (state / 'arguments.json').write_text(json.dumps(sys.argv[1:]))\n"
        "    (venv / 'bin').mkdir(parents=True)\n"
        "    for name in ('workspace-doctor',):\n"
        "        path = venv / 'bin' / name\n"
        "        path.write_text(Path(os.environ['DOCTOR_WORKER']).read_text())\n"
        "        path.chmod(0o755)\n"
        "else:\n"
        "    assert os.environ['PYTHONDONTWRITEBYTECODE'] == '1'\n"
        "    assert 'UV_PROJECT_ENVIRONMENT' not in os.environ\n"
        "    (state / 'cli-arguments.json').write_text(json.dumps(sys.argv[1:]))\n"
        "(state / stage).write_text(str(os.getpid()))\n"
        "if os.environ.get('DOCTOR_WAIT') == stage:\n"
        "    def stop(signum, frame):\n"
        "        assert any(environment.iterdir()), 'environment deleted before child exit'\n"
        "        (state / 'stopped').write_text(stage)\n"
        "        sys.exit(0)\n"
        "    signal.signal(signal.SIGTERM, stop)\n"
        "    signal.signal(signal.SIGINT, stop)\n"
        "    if os.environ.get('DOCTOR_IGNORE_TERM'):\n"
        "        signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "    (state / 'waiting').touch()\n"
        "    while True:\n"
        "        time.sleep(0.05)\n"
        "sys.exit(23 if os.environ.get('DOCTOR_FAIL') == stage else 0)\n"
    )
    executable_source = f"#!{sys.executable}\n" + worker.read_text()
    worker.write_text(executable_source)
    uv = bin_directory / "uv"
    uv.write_text(executable_source)
    uv.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    # Do not pass developer-specific uv settings into the isolated fixture.
    return {
        "PATH": f"{bin_directory}:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(temporary),
        "DOCTOR_STATE": str(state),
        "DOCTOR_WORKER": str(worker),
    }


def runner_command() -> list[str]:
    return [
        "/usr/bin/env",
        "bash",
        str(
            Path(__file__).resolve().parents[1]
            / "platform/container/workspace/rootfs/home/x/.codex/skills/doctor-workspace"
            / "scripts/run.sh"
        ),
    ]


@pytest.mark.parametrize("failure", [None, "uv", "workspace-doctor"])
def test_runner_cleans_temporary_environment_on_success_and_failure(
    runner_environment: dict[str, str], failure: str | None
) -> None:
    environment = {**runner_environment, "DOCTOR_FAIL": failure or ""}
    result = subprocess.run(  # noqa: S603
        runner_command(), env=environment, capture_output=True, text=True, timeout=10, check=False
    )
    assert result.returncode == (23 if failure else 0), result.stderr
    assert not list(Path(environment["TMPDIR"]).iterdir())

    state = Path(environment["DOCTOR_STATE"])
    assert (state / "uv").is_file()
    assert (state / "workspace-doctor").is_file() == (failure != "uv")
    arguments = json.loads((state / "arguments.json").read_text())
    assert arguments[arguments.index("--python") + 1] == (
        environment["HOME"] + "/.local/opt/uv/bin/python"
    )
    assert not Path(environment["HOME"]).exists()


@pytest.mark.parametrize("stage", ["uv", "workspace-doctor"])
@pytest.mark.parametrize("interrupt", [signal.SIGINT, signal.SIGTERM])
def test_runner_waits_for_cancelled_child_before_cleanup(
    runner_environment: dict[str, str], stage: str, interrupt: signal.Signals
) -> None:
    environment = {**runner_environment, "DOCTOR_WAIT": stage}
    state = Path(environment["DOCTOR_STATE"])
    with subprocess.Popen(  # noqa: S603
        runner_command(), env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    ) as process:
        try:
            deadline = time.monotonic() + 5
            while not (state / "waiting").exists():
                assert process.poll() is None, process.communicate()
                assert time.monotonic() < deadline, "child did not reach waiting state"
                time.sleep(0.01)
            process.send_signal(interrupt)
            _, stderr = process.communicate(timeout=10)
            assert process.returncode == 128 + interrupt, stderr
        finally:
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=10)
    assert (state / "stopped").read_text() == stage
    assert not list(Path(environment["TMPDIR"]).iterdir())
    child_pid = int((state / stage).read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


def test_runner_offline_applies_to_setup_and_forwards_cli_options(
    runner_environment: dict[str, str],
) -> None:
    result = subprocess.run(  # noqa: S603
        [*runner_command(), "--offline", "--details"],
        env=runner_environment,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    state = Path(runner_environment["DOCTOR_STATE"])
    assert "--offline" in json.loads((state / "arguments.json").read_text())
    assert json.loads((state / "cli-arguments.json").read_text()) == ["--offline", "--details"]
    assert not list(Path(runner_environment["TMPDIR"]).iterdir())


def test_runner_escalates_cancellation_when_child_ignores_term(
    runner_environment: dict[str, str],
) -> None:
    environment = {
        **runner_environment,
        "DOCTOR_WAIT": "workspace-doctor",
        "DOCTOR_IGNORE_TERM": "1",
    }
    state = Path(environment["DOCTOR_STATE"])
    with subprocess.Popen(  # noqa: S603
        runner_command(),
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            deadline = time.monotonic() + 5
            while not (state / "waiting").exists():
                assert process.poll() is None
                assert time.monotonic() < deadline
                time.sleep(0.01)
            process.terminate()
            process.communicate(timeout=10)
            assert process.returncode == 143
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=10)
    assert not list(Path(environment["TMPDIR"]).iterdir())
    child = int((state / "workspace-doctor").read_text())
    deadline = time.monotonic() + 2
    while True:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        assert time.monotonic() < deadline, "cancelled child remains alive"
        time.sleep(0.01)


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


@pytest.mark.parametrize(
    "output,version", [("v26.13.1", "26.13.1"), ("go version go1.27.4 linux/amd64", "1.27.4")]
)
def test_prefixed_version_tokens_are_not_truncated(
    baseline: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    output: str,
    version: str,
) -> None:
    monkeypatch.setattr(baseline.shutil, "which", lambda _: "/usr/bin/fixture")
    monkeypatch.setattr(
        baseline.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, output, ""),
    )
    assert baseline.version(["fixture", "--version"])["version"] == version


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
