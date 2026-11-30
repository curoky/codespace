"""Container startup ordering and s6 permission boundaries."""

# ruff: noqa: S603

import os
import shutil
import subprocess
from pathlib import Path

import pytest

_CONTAINER = Path(__file__).resolve().parents[1] / "platform/container"


@pytest.mark.parametrize(
    "platform,failure,events",
    [
        ("workspace", "", ["init", "grant", "bundle"]),
        ("workspace", "init", ["init"]),
        ("workspace", "grant", ["init", "grant"]),
        ("workspace", "bundle", ["init", "grant", "bundle"]),
        ("services/s6", "", ["init", "bundle"]),
        ("services/s6", "init", ["init"]),
        ("services/s6", "bundle", ["init", "bundle"]),
    ],
)
def test_native_rc_init_authorizes_workspace_before_bundle_without_opening_control(
    tmp_path: Path, platform: str, failure: str, events: list[str]
) -> None:
    launcher = shutil.which("bash")
    permissions = shutil.which("s6-svperms")
    if launcher is None or permissions is None:
        pytest.skip("native bash/s6 tools are unavailable")
    runtime = tmp_path / "run"
    (runtime / "s6/container_environment").mkdir(parents=True)
    (runtime / "s6/container_environment/PATH").write_text("/untrusted/bin")
    services = runtime / "service"
    service_names = ["podman", "space in name", "sshd"]
    for name in service_names:
        service = services / name
        supervise = service / "supervise"
        supervise.mkdir(parents=True, mode=0o700)
        (supervise / "status").write_bytes(b"fixture")
        (supervise / "status").chmod(0o644)
        os.mkfifo(supervise / "control", mode=0o600)
        (service / "event").mkdir(mode=0o700)
    trace = tmp_path / "trace"
    grant = tmp_path / "grant"
    grant.write_text(
        '#!/usr/bin/env bash\nprintf "grant\\n" >> "$RC_INIT_TRACE"\n'
        'if [[ "$RC_INIT_FAILURE" = grant ]]; then exit 23; fi\n'
        f'exec "{permissions}" "$@"\n'
    )
    grant.chmod(0o755)
    source = (_CONTAINER / platform / "rootfs/etc/s6/skel/rc.init").read_text()
    # Keep the full init program, remapping only fixture paths, group and grant instrumentation.
    script = tmp_path / "rc.init"
    script.write_text(
        source.replace("/run/", f"{runtime}/")
        .replace("5230", str(os.getgid()))
        .replace("/usr/local/bin/s6-svperms", str(grant))
    )
    result = subprocess.run(
        [
            launcher,
            "-c",
            's6-rc-init() { printf "init\\n" >> "$RC_INIT_TRACE"; '
            '[[ "$RC_INIT_FAILURE" != init ]]; }; '
            's6-rc() { printf "bundle\\n" >> "$RC_INIT_TRACE"; '
            '[[ "$RC_INIT_FAILURE" != bundle ]]; }; '
            'export -f s6-rc-init s6-rc; exec bash "$1" default',
            "rc-init-test",
            str(script),
        ],
        env={**os.environ, "RC_INIT_TRACE": str(trace), "RC_INIT_FAILURE": failure},
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    assert (result.returncode == 0) == (not failure), result.stderr
    assert trace.read_text().splitlines() == events
    assert not (runtime / "s6/container_environment/PATH").exists()
    authorized = platform == "workspace" and failure not in {"init", "grant"}
    for name in service_names:
        service = services / name
        supervise = service / "supervise"
        assert supervise.stat().st_mode & 0o777 == (0o710 if authorized else 0o700)
        assert supervise.stat().st_gid == os.getgid()
        assert (supervise / "status").stat().st_mode & 0o777 == 0o644
        assert (supervise / "control").stat().st_mode & 0o777 == 0o600
        assert (service / "event").stat().st_mode & 0o777 == 0o700
