"""Workspace T3 Code startup, credential privacy, and state preservation."""

# ruff: noqa: S603

import subprocess
from pathlib import Path

import pytest

_WORKSPACE = Path(__file__).resolve().parents[1] / "platform/container/workspace"
_HOME = _WORKSPACE / "rootfs/home/x"
_SERVICE = _WORKSPACE / "rootfs/etc/s6/s6-rc.d/t3code"


@pytest.fixture
def t3code_entrypoint(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    (codex_home / "llmbox.config.toml").write_text('model_provider = "llmbox"\n')
    (codex_home / "llmbox.auth.json").write_text('{"access_token":"fixture-token"}\n')
    (codex_home / "AGENTS.md").write_text("Fixture rules\n")
    (codex_home / "skills").mkdir()
    shared_home = tmp_path / ".codex-profile-llmbox"
    shared_home.mkdir()
    for entry in (_HOME / ".codex-profile-llmbox").iterdir():
        (shared_home / entry.name).symlink_to(entry.readlink())
    (tmp_path / ".t3").mkdir()
    t3 = tmp_path / "t3"
    t3.write_text(
        "#!/usr/bin/env bash\nset -eu\n"
        'test "$*" = "serve --host 0.0.0.0 --port 8040 --base-dir $TEST_BASE"\n'
        'test -s "$HOME/.codex-profile-llmbox/config.toml"\n'
        'printf "%s\\n%s\\n" "$HOME" "$PATH" >"$TEST_RECORD"\n'
        'printf "startup-pairing-token\\n"\nprintf "stderr-only\\n" >&2\n'
    )
    t3.chmod(0o755)
    script = tmp_path / "run.sh"
    script.write_text(
        (_SERVICE / "run.sh")
        .read_text()
        .replace("/etc/profile.d/app.sh", str(_WORKSPACE / "rootfs/etc/profile.d/app.sh"))
        .replace("/home/x/.local/bin/t3", str(t3))
        .replace("/home/x/.codex", str(codex_home))
        .replace("/home/x/.t3", str(tmp_path / ".t3"))
    )
    return script, {
        "HOME": str(tmp_path),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "TEST_BASE": str(tmp_path / ".t3"),
        "TEST_RECORD": str(tmp_path / "invocation"),
    }


def test_t3code_entrypoint_uses_image_codex_home_without_private_assembly(
    t3code_entrypoint: tuple[Path, dict[str, str]],
) -> None:
    script, environment = t3code_entrypoint
    base = Path(environment["TEST_BASE"])
    assert not base.is_symlink()
    assert base.is_dir()
    subprocess.run(
        ["/bin/bash", str(script)], env=environment, capture_output=True, text=True, check=True
    )
    assert not (base / "codex").exists()


def test_t3code_entrypoint_keeps_pairing_tokens_out_of_logs_and_preserves_state(
    t3code_entrypoint: tuple[Path, dict[str, str]],
) -> None:
    script, environment = t3code_entrypoint
    base = Path(environment["TEST_BASE"])
    (base / "userdata").mkdir(parents=True)
    settings = base / "userdata/settings.json"
    settings.write_text('{"enableAgentBrowserAccess":true}\n')
    history = Path(environment["HOME"]) / ".codex-profile-llmbox/history.jsonl"
    history.write_text("fixture-history\n")
    previous_home = base / "codex"
    previous_home.mkdir()
    previous_config = previous_home / "config.toml"
    previous_config.write_text("fixture-previous-config\n")

    for _ in range(2):
        result = subprocess.run(
            ["/bin/bash", str(script)],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stdout == ""
        assert result.stderr == "stderr-only\n"
        assert "startup-pairing-token" not in result.stdout + result.stderr
    home, path = Path(environment["TEST_RECORD"]).read_text().splitlines()
    assert home == environment["HOME"]
    assert str(Path(home) / ".local/opt/node/nodejs26/bin") in path.split(":")
    for name, target in (
        ("config.toml", "llmbox.config.toml"),
        ("AGENTS.md", "AGENTS.md"),
        ("skills", "skills"),
    ):
        assert (Path(home) / ".codex-profile-llmbox" / name).readlink() == Path(
            "../.codex"
        ) / target
    assert not (Path(home) / ".codex-profile-llmbox/auth.json").exists()
    assert previous_config.read_text() == "fixture-previous-config\n"
    assert settings.read_text() == '{"enableAgentBrowserAccess":true}\n'
    assert history.read_text() == "fixture-history\n"


@pytest.mark.parametrize("missing", ["llmbox.config.toml", "llmbox.auth.json"])
def test_t3code_does_not_start_without_llmbox_inputs(
    missing: str, t3code_entrypoint: tuple[Path, dict[str, str]]
) -> None:
    script, environment = t3code_entrypoint
    (Path(environment["HOME"]) / ".codex" / missing).unlink()
    result = subprocess.run(
        ["/bin/bash", str(script)], env=environment, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert "requires the custom-job LLMBox" in result.stderr
    assert not Path(environment["TEST_RECORD"]).exists()
    assert not (Path(environment["TEST_BASE"]) / "codex").exists()
