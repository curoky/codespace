"""Workspace T3 Code server-only archive installation contracts."""

# ruff: noqa: S104, S603

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from codespace.config import load_config

_WORKSPACE = Path(__file__).resolve().parents[1] / "platform/container/workspace"
_HOME = _WORKSPACE / "rootfs/home/x"
_SERVICE = _WORKSPACE / "rootfs/etc/s6/s6-rc.d/t3code"


def test_t3code_uses_an_isolated_checksum_pinned_cli_archive() -> None:
    dockerfile = (_WORKSPACE / "Dockerfile").read_text()
    stage = dockerfile.split("FROM docker.io/debian:stable-slim AS stage_t3code\n", 1)[1]
    stage = stage.split("\nFROM ", 1)[0]

    assert re.search(
        r"ADD --checksum=sha256:[0-9a-f]{64} \\\n"
        r"  https://github\.com/pingdotgg/t3code/releases/download/"
        r"v(?P<version>\d+\.\d+\.\d+)/t3-(?P=version)-linux-x64\.tar\.gz",
        stage,
    )
    assert "node-tool install t3" not in dockerfile
    assert "nixpkgs_unstable.t3code" not in dockerfile
    assert "apt-get" not in stage
    assert "t3 service install" not in stage
    assert "t3 up" not in stage


def test_t3code_extracts_the_complete_runtime_directly() -> None:
    dockerfile = (_WORKSPACE / "Dockerfile").read_text()
    stage = dockerfile.split("FROM docker.io/debian:stable-slim AS stage_t3code\n", 1)[1]
    stage = stage.split("\nFROM ", 1)[0]

    assert "mkdir -p /home/x/.local/opt/t3code" in stage
    assert "tar -xzf /tmp/t3code.tar.gz --strip-components=1 -C /home/x/.local/opt/t3code" in stage
    assert "rm /tmp/t3code.tar.gz" in stage
    assert "\n  test " not in stage
    assert "--version" not in stage
    assert "ln -s" not in stage
    launcher = _WORKSPACE / "rootfs/home/x/.local/bin/t3"
    assert launcher.readlink() == Path("../opt/t3code/t3")


def test_t3code_payload_is_user_owned_and_keeps_lazy_assembly() -> None:
    dockerfile = (_WORKSPACE / "Dockerfile").read_text()
    runtime = dockerfile.split("FROM docker.io/$BASE_IMAGE AS workspace\n", 1)[1]

    copy = (
        "COPY --link --chown=5230:5230 --from=stage_t3code "
        "/home/x/.local/opt/t3code /home/x/.local/opt/t3code"
    )
    assert runtime.index(copy) > runtime.index("bash /tmp/install-s6.sh")
    assert "--from=stage_t3code /home/x/.local/bin/" not in runtime
    assert "stage_t3code" not in (_WORKSPACE / "resource.Dockerfile").read_text()


def test_t3code_native_policy_selects_the_existing_llmbox_provider() -> None:
    policy = json.loads((_WORKSPACE / "rootfs/etc/t3code/policy.json").read_text())
    settings = policy["settings"]
    instance = settings["providerInstances.codex"]
    profile = tomllib.loads((_HOME / ".codex/llmbox.config.toml.template").read_text())

    assert policy["schemaVersion"] == 1
    assert instance["locked"] is True
    assert instance["value"]["driver"] == "codex"
    assert instance["value"]["config"] == {
        "binaryPath": "/nix/var/nix/profiles/default/bin/codex",
        "homePath": "/home/x/.codex-profile-llmbox",
    }
    paseo = json.loads((_HOME / ".paseo/config.json").read_text())
    assert (
        instance["value"]["config"]["homePath"]
        == paseo["agents"]["providers"]["codex"]["env"]["CODEX_HOME"]
    )
    for key in ("defaultModelSelection", "textGenerationModelSelection"):
        assert settings[key] == {
            "value": {"instanceId": "codex", "model": profile["model"]},
            "locked": False,
        }
    assert settings["enableAgentBrowserAccess"] == {"value": False, "locked": False}
    assert settings["worktreeCleanup"] == {"value": {"mode": "off"}, "locked": False}
    assert policy["limits"] == {"telemetry": False, "updates": {"mode": "off"}}
    assert not (_HOME / ".t3").is_symlink()
    assert "T3CODE_" not in (_WORKSPACE / "rootfs/etc/profile.d/app.sh").read_text()


def test_t3code_s6_service_waits_for_credentials_and_persistent_workspace() -> None:
    assert (_SERVICE.parent / "default/contents.d/t3code").is_file()
    assert {path.name for path in (_SERVICE / "dependencies.d").iterdir()} == {
        "custom-job",
        "gocryptfs-workspace",
    }
    run = (_SERVICE / "run").read_text()
    assert (_SERVICE / "type").read_text().strip() == "longrun"
    assert os.access(_SERVICE / "run", os.X_OK)
    assert os.access(_SERVICE / "run.sh", os.X_OK)
    assert "s6-setuidgid x\ns6-env HOME=/home/x\ncd /workspace" in run
    assert "http://127.0.0.1:8040/" in run
    assert "-o /dev/null" in run
    assert ">/dev/null" not in run
    assert run.index("s6-notifyoncheck") < run.index("s6-setuidgid")
    assert (_SERVICE / "notification-fd").read_text().strip() == "3"
    assert int((_SERVICE / "timeout-up").read_text()) > 60000
    assert "redirfd -w 2 /var/log/s6.t3code.log" in run
    assert "install -d -o 5230 -g 5230 -m 0700 -- /home/x/.t3" in run
    assert run.index("install -d") < run.index("s6-setuidgid")
    assert "chown -R" not in run
    wsl = _WORKSPACE.parents[1] / "wsl/rootfs/etc/s6/s6-rc.d/wsl/contents.d"
    assert not (wsl / "t3code").exists()


def test_t3code_uses_host_port_publication_instead_of_ssh_tunnels() -> None:
    config = load_config(_WORKSPACE.parents[2] / "config.example.yaml")
    for project in config.projects:
        assert 8040 not in config.project_tunnel_ports(project)
        assert 3773 not in config.project_tunnel_ports(project)
    for host in config.projects["codespace"].hosts:
        container = config.resolved_project_container("codespace", host)
        publication = next(port for port in container.ports if port.target == 8040)
        assert publication.published == 8040
        assert publication.host_ip == "0.0.0.0"
        assert publication.protocol == "tcp"


def test_t3code_native_home_is_persisted_by_a_managed_bind() -> None:
    config = load_config(_WORKSPACE.parents[2] / "config.example.yaml")
    for project, configured in config.projects.items():
        for host in configured.hosts:
            container = config.resolved_project_container(project, host)
            mount = next(volume for volume in container.volumes if volume.target == "/home/x/.t3")
            assert mount.type == "bind"
            assert mount.source == "${RESOURCE_DATA}/cache/t3code"
            assert not mount.read_only
            assert "/srv/codespace/fixture/cache/t3code" in container.data_directories(
                "/srv/codespace/fixture"
            )
    assert "/workspace/.t3code" not in (_SERVICE / "run.sh").read_text()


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
    assert "ln -s" not in (_SERVICE / "run.sh").read_text()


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
