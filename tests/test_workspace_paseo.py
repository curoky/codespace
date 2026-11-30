"""Paseo startup authentication and native configuration consumption."""

# ruff: noqa: S603

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

_WORKSPACE = Path(__file__).resolve().parents[1] / "platform/container/workspace"
_HOME = _WORKSPACE / "rootfs/home/x"
_SERVICE = _WORKSPACE / "rootfs/etc/s6/s6-rc.d/paseo"


@pytest.fixture
def paseo_entrypoint(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    node_executable = shutil.which("node")
    if node_executable is None:
        pytest.skip("Paseo password validation requires Node.js")
    paseo = tmp_path / "paseo"
    paseo.write_text(
        '#!/usr/bin/env bash\nset -eu\ntest "$1 $2" = "daemon run"\n'
        'test -z "${PASEO_LISTEN+x}${PASEO_RELAY_ENABLED+x}${PASEO_DICTATION_ENABLED+x}"\n'
        'test -z "${PASEO_VOICE_MODE_ENABLED+x}${PASEO_WEB_UI_ENABLED+x}"\n'
        'test "$PASEO_PASSWORD" = "$TEST_SECRET"\nprintf "%s\\n%s\\n" "$HOME" "$PATH"\n'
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


def test_paseo_foreground_entrypoint_loads_profile_and_requires_password(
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

    home, path = result.stdout.splitlines()
    assert home == environment["HOME"]
    assert str(Path(home) / ".local/opt/node/nodejs26/bin") in path.split(":")
    assert "/nix/var/nix/profiles/default/bin" in path.split(":")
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


@pytest.mark.parametrize("edited", [False, True])
def test_paseo_native_file_configuration(edited: bool, tmp_path: Path) -> None:
    paseo = shutil.which("paseo")
    node = shutil.which("node")
    if paseo is None or node is None:
        pytest.skip("Native Paseo settings require the installed isolated CLI")
    packages = Path(paseo).parent.parent / "envs/@getpaseo/cli/node_modules/.pnpm"
    modules = list(
        packages.glob(
            "@getpaseo+server@*/node_modules/@getpaseo/server/dist/server/server/config.js"
        )
    )
    assert len(modules) == 1
    persisted = json.loads((_HOME / ".paseo/config.json").read_text())
    if edited:
        persisted["features"]["dictation"]["enabled"] = True
        persisted["features"]["voiceMode"]["enabled"] = True
        persisted["features"]["webUi"]["enabled"] = False
    script = """
        const {resolveConfigFromPersisted} = await import(process.argv[1]);
        const {resolveRequestedSpeechProviders} = await import(process.argv[2]);
        const {createProviderEnv} = await import(
            new URL('./agent/provider-launch-config.js', process.argv[1])
        );
        const persisted = JSON.parse(process.argv[3]);
        const env = {};
        const config = resolveConfigFromPersisted(process.env.HOME, persisted, {env});
        const speech = resolveRequestedSpeechProviders({env, persisted});
        const codexEnv = createProviderEnv({
            baseEnv: {HOME: process.env.HOME, CODEX_HOME: '/fixture/other-codex-home'},
            runtimeSettings: config.agentProviderSettings.codex,
        });
        console.log(JSON.stringify({
            listen: config.listen, relay: config.relayEnabled, webUi: config.webUi.enabled,
            dictation: speech.dictationStt.enabled,
            voice: [speech.voiceTurnDetection, speech.voiceStt, speech.voiceTts]
                .map(x => x.enabled),
            codexHome: codexEnv.CODEX_HOME, codexUserHome: codexEnv.HOME,
        }));
    """
    result = subprocess.run(
        [
            node,
            "--input-type=module",
            "-e",
            script,
            modules[0].as_uri(),
            (modules[0].parent / "speech/speech-config-resolver.js").as_uri(),
            json.dumps(persisted),
        ],
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout) == {
        "listen": persisted["daemon"]["listen"],
        "relay": persisted["daemon"]["relay"]["enabled"],
        "webUi": persisted["features"]["webUi"]["enabled"],
        "dictation": persisted["features"]["dictation"]["enabled"],
        "voice": [persisted["features"]["voiceMode"]["enabled"]] * 3,
        "codexHome": persisted["agents"]["providers"]["codex"]["env"]["CODEX_HOME"],
        "codexUserHome": str(tmp_path),
    }
