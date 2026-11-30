"""Paseo startup authentication and credential privacy."""

# ruff: noqa: S603

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

_WORKSPACE = Path(__file__).resolve().parents[1] / "platform/container/workspace"
_SERVICE = _WORKSPACE / "rootfs/etc/s6/s6-rc.d/paseo"


@pytest.fixture
def paseo_entrypoint(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    node_executable = shutil.which("node")
    if node_executable is None:
        pytest.skip("Paseo password validation requires Node.js")
    paseo = tmp_path / "paseo"
    paseo.write_text(
        '#!/usr/bin/env bash\nset -eu\ntest "$1 $2" = "daemon run"\n'
        'test "$PASEO_PASSWORD" = "$TEST_SECRET"\nprintf "started\\n"\n'
    )
    paseo.chmod(0o755)
    csecret = tmp_path / "csecret"
    csecret.write_text(
        '#!/usr/bin/env bash\nset -eu\ntest "$1 $2" = "get paseo_password"\n'
        'printf %s "$TEST_SECRET"\nexit "$TEST_SECRET_EXIT"\n'
    )
    csecret.chmod(0o755)
    node = tmp_path / "node"
    node.write_text(f'#!/usr/bin/env bash\nexec {shlex.quote(node_executable)} "$@"\n')
    node.chmod(0o755)
    profile = _WORKSPACE / "rootfs/etc/profile.d/app.sh"
    script = tmp_path / "run.sh"
    script.write_text(
        (_SERVICE / "run.sh")
        .read_text()
        .replace("/etc/profile.d/app.sh", str(profile))
        .replace("/home/x/.local/bin/csecret", str(csecret))
        .replace("/home/x/.local/opt/node/tools/bin/paseo", str(paseo))
    )
    return script, {
        "HOME": str(tmp_path),
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "TEST_SECRET": "fixture-password",
        "TEST_SECRET_EXIT": "0",
    }


def test_paseo_passes_password_to_daemon_without_logging_it(
    paseo_entrypoint: tuple[Path, dict[str, str]],
) -> None:
    script, environment = paseo_entrypoint
    result = subprocess.run(
        ["/bin/bash", str(script)],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == "started\n"
    assert environment["TEST_SECRET"] not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("secret", "secret_exit"),
    [("partial-secret", "1"), ("", "0"), (" \t", "0"), ("\ufeff", "0")],
)
def test_paseo_does_not_start_without_a_valid_password(
    paseo_entrypoint: tuple[Path, dict[str, str]],
    secret: str,
    secret_exit: str,
) -> None:
    script, environment = paseo_entrypoint
    result = subprocess.run(
        ["/bin/bash", str(script)],
        env={
            **environment,
            "TEST_SECRET": secret,
            "TEST_SECRET_EXIT": secret_exit,
        },
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert not result.stdout
