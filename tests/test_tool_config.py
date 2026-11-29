"""Tool defaults agree across native configuration files and environment consumers."""

# ruff: noqa: S603

import configparser
import ctypes
import ctypes.util
import json
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[1]
_WORKSPACE = _ROOT / "platform/container/workspace/rootfs"
_MACOS = _ROOT / "platform/macos/rootfs/Users/x"
_CONFIGS = {
    "ruff": ".config/ruff/ruff.toml",
    "mypy": ".config/mypy/config",
}
_VARIABLES = {
    "npm": "NPM_CONFIG_CACHE",
    "ruff": "RUFF_CACHE_DIR",
    "mypy": "MYPY_CACHE_DIR",
}


@pytest.fixture(params=["workspace-profile", "workspace-shell", "macos-shell"])
def platform_source(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def cache_environment(platform_source: str, tmp_path: Path) -> dict[str, str]:
    return _shell_environment(platform_source, tmp_path)


def _shell_environment(platform: str, tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home with spaces"
    home.mkdir()
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    if platform == "workspace-profile":
        command = ['. "$1"; env -0', str(_WORKSPACE / "etc/profile.d/app.sh")]
    else:
        source = (
            _WORKSPACE / "home/x/.zshrc" if platform == "workspace-shell" else _MACOS / ".zshrc"
        )
        # Export assignments are shell-compatible; do not run platform plugins or Brew.
        exports = "\n".join(
            line for line in source.read_text().splitlines() if line.startswith("export ")
        )
        command = (
            [f'. "$1"; {exports}\nenv -0', str(_WORKSPACE / "etc/profile.d/app.sh")]
            if platform == "workspace-shell"
            else [f"{exports}\nenv -0"]
        )
    result = subprocess.run(
        ["/bin/bash", "-eu", "-c", command[0], "cache-test", *command[1:]],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(item.split("=", 1) for item in result.stdout.split("\0") if item)


def _native_path(tool: str, setting: str, environment: dict[str, str], project: Path) -> Path:
    if tool == "npm":
        npm = shutil.which("npm")
        if npm is None:
            pytest.skip("Native npm checks require Node.js; home distribution is checked by Bats")
        command = [npm, "config", "get", setting]
        environment = {**environment, "NPM_CONFIG_GLOBALCONFIG": os.devnull}
    elif tool == "ruff":
        command = [sys.executable, "-m", "ruff", "check", "--show-settings", "sample.py"]
    else:
        command = [sys.executable, "-m", "mypy", "-v", "sample.py"]
    result = subprocess.run(
        command,
        env=environment,
        cwd=project,
        capture_output=True,
        text=True,
        check=True,
    )
    if tool == "npm":
        return Path(result.stdout.strip())
    if tool == "ruff":
        match = re.search(r'^cache_dir = "(.+)"$', result.stdout, re.MULTILINE)
    else:
        match = re.search(r"^LOG:\s+Cache Dir:\s+(.+)$", result.stderr, re.MULTILINE)
    assert match is not None, result.stdout + result.stderr
    return Path(match[1])


@pytest.mark.parametrize(
    ("tool", "setting", "variable", "relative_path"),
    [
        ("ruff", "cache", "RUFF_CACHE_DIR", ".cache/ruff"),
        ("mypy", "cache", "MYPY_CACHE_DIR", ".cache/mypy"),
    ],
)
@pytest.mark.parametrize("mode", ["file", "environment", "both"])
def test_tool_defaults_agree_across_sources(
    tool: str,
    setting: str,
    variable: str,
    relative_path: str,
    mode: str,
    cache_environment: dict[str, str],
    tmp_path: Path,
) -> None:
    home = Path(cache_environment["HOME"])
    project = tmp_path / "project"
    project.mkdir()
    (project / "sample.py").write_text("value: int = 1\n")
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    if mode != "environment":
        config = home / _CONFIGS[tool]
        config.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_WORKSPACE / "home/x" / _CONFIGS[tool], config)
    if mode != "file":
        environment[variable] = cache_environment[variable]
    expected = home / relative_path
    assert _native_path(tool, setting, environment, project) == expected
    if tool == "mypy":
        assert expected.is_dir()


@pytest.mark.parametrize("with_user_config", [False, True])
def test_npm_cache_uses_environment_without_file_default(
    with_user_config: bool, cache_environment: dict[str, str], tmp_path: Path
) -> None:
    home = Path(cache_environment["HOME"])
    if with_user_config:
        shutil.copyfile(_WORKSPACE / "home/x/.npmrc", home / ".npmrc")
    environment = {
        "HOME": str(home),
        "PATH": os.environ["PATH"],
        "NPM_CONFIG_CACHE": cache_environment["NPM_CONFIG_CACHE"],
    }
    assert _native_path("npm", "cache", environment, tmp_path) == home / ".cache/npm"


def test_npm_prefix_is_discovered_from_file_without_environment_override(
    cache_environment: dict[str, str], tmp_path: Path
) -> None:
    home = Path(cache_environment["HOME"])
    shutil.copyfile(_WORKSPACE / "home/x/.npmrc", home / ".npmrc")
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    assert "NPM_CONFIG_PREFIX" not in cache_environment
    assert _native_path("npm", "prefix", environment, tmp_path) == home / ".local"


@pytest.mark.parametrize("tool", _VARIABLES)
def test_project_cache_override_respects_native_precedence(tool: str, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "project"
    project.mkdir()
    (project / "sample.py").write_text("value: int = 1\n")
    file_cache = project / "file-cache"
    environment_cache = project / "environment-cache"
    config = {
        "npm": (".npmrc", f"cache={file_cache}\n"),
        "ruff": ("ruff.toml", f'cache-dir = "{file_cache}"\n'),
        "mypy": ("mypy.ini", f"[mypy]\ncache_dir = {file_cache}\n"),
    }
    filename, contents = config[tool]
    (project / filename).write_text(contents)
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    assert _native_path(tool, "cache", environment, project) == file_cache
    environment[_VARIABLES[tool]] = str(environment_cache)
    assert _native_path(tool, "cache", environment, project) == environment_cache


def test_macos_npm_native_credentials_stay_outside_source(tmp_path: Path) -> None:
    npm = _native("npm")
    shell = _shell_environment("macos-shell", tmp_path)
    macos = tmp_path / "platform/macos"
    workspace_home = tmp_path / "platform/container/workspace/rootfs/home/x"
    shutil.copytree(_ROOT / "platform/macos", macos, symlinks=True)
    shutil.copytree(_WORKSPACE / "home/x", workspace_home, symlinks=True)
    source = workspace_home / ".npmrc"
    original = source.read_bytes()
    environment = {
        "HOME": shell["HOME"],
        "PATH": os.environ["PATH"],
        "NPM_CONFIG_GLOBALCONFIG": os.devnull,
    }
    command = [str(macos / "maintenance/home-links.sh")]
    _run(command, environment, tmp_path)
    user_config = Path(shell["HOME"]) / ".npmrc"
    assert not user_config.is_symlink()
    assert not user_config.samefile(source)
    assert user_config.stat().st_mode & 0o777 == 0o600
    _run(
        [
            npm,
            "config",
            "set",
            "//registry.example.invalid/:_authToken=fixture-token",
            "--location=user",
        ],
        environment,
        tmp_path,
    )
    credentials = user_config.read_bytes()
    assert b"fixture-token" in credentials
    assert source.read_bytes() == original
    output = _run(command, environment, tmp_path)
    assert user_config.read_bytes() == credentials
    assert source.read_bytes() == original
    assert "fixture-token" not in output


def _native(tool: str) -> str:
    executable = shutil.which(tool)
    if executable is None:
        pytest.skip(f"Native {tool} is unavailable; declaration checks remain mandatory")
    return executable


def _run(command: list[str], environment: dict[str, str], directory: Path) -> str:
    return subprocess.run(
        command, env=environment, cwd=directory, capture_output=True, text=True, check=True
    ).stdout.strip()


def _flatten(config: dict[str, object], prefix: str = "") -> dict[str, object]:
    settings = {}
    for key, value in config.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            settings.update(_flatten(value, name))
        else:
            settings[name] = value
    return settings


def _value(value: object, home: str) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    return str(value).replace("~/", f"{home}/")


def _s6_environment(service: str) -> dict[str, str]:
    return dict(
        shlex.split(line)[1].split("=", 1)
        for line in (_WORKSPACE / "etc/s6/s6-rc.d" / service / "run").read_text().splitlines()
        if line.startswith("s6-env ")
    )


def _atuin_scalars() -> dict[str, object]:
    config = tomllib.loads((_WORKSPACE / "home/x/.config/atuin/config.toml").read_text())
    settings = _flatten(config)
    arrays = {key for key, value in settings.items() if isinstance(value, list)}
    return {key: value for key, value in settings.items() if key not in arrays}


def test_tool_file_and_environment_declarations(
    platform_source: str, cache_environment: dict[str, str]
) -> None:
    macos = platform_source == "macos-shell"
    assert not {"NIX_CONFIG", "BAT_THEME", "CONDA_AUTO_ACTIVATE", "NPM_CONFIG_PREFIX"}.intersection(
        cache_environment
    )
    assert not any(key.startswith("ATUIN_") for key in cache_environment)
    assert (_WORKSPACE / "home/x/.npmrc").read_text().splitlines() == ["prefix=${HOME}/.local"]
    assert not (_MACOS / "Library/Application Support/go/env").exists()
    assert "GOENV" not in cache_environment
    kerberos = configparser.ConfigParser()
    kerberos.read(
        _MACOS / "Library/Preferences/edu.mit.Kerberos" if macos else _WORKSPACE / "etc/krb5.conf"
    )
    key = "default_cc_name" if macos else "default_ccache_name"
    assert kerberos["libdefaults"][key] == cache_environment["KRB5CCNAME"]
    if macos:
        uv = tomllib.loads((_MACOS / ".config/uv/uv.toml").read_text())
        assert (
            _value(uv["system-certs"], cache_environment["HOME"])
            == cache_environment["UV_SYSTEM_CERTS"]
        )
        assert cache_environment["GOPROXY"] == "https://goproxy.cn,direct"
    else:
        conda = yaml.safe_load((_WORKSPACE / "home/x/.config/conda/condarc").read_text())
        assert conda["auto_activate"] is False
        assert conda["plugins"]["auto_accept_tos"] is True
        assert cache_environment["CONDA_PLUGINS_AUTO_ACCEPT_TOS"] in {"yes", "true", "1"}
        nix = (_WORKSPACE / "home/x/.config/nix/nix.conf").read_text()
        assert "nix-path = /home/x/.nix-defexpr/channels" in nix
        assert cache_environment["NIX_PATH"] == f"{cache_environment['HOME']}/.nix-defexpr/channels"


@pytest.mark.parametrize("consumer", ["s6", "launchd"])
def test_atuin_server_uses_service_environment_without_duplicate_file(consumer: str) -> None:
    environment = (
        dict(
            shlex.split(line)[1].split("=", 1)
            for line in (_WORKSPACE / "etc/s6/archive/atuin-server/run").read_text().splitlines()
            if line.startswith("s6-env ")
        )
        if consumer == "s6"
        else plistlib.loads((_MACOS / "Library/LaunchAgents/sh.atuin.server.plist").read_bytes())[
            "EnvironmentVariables"
        ]
    )
    assert {
        key: environment[key] for key in ("ATUIN_HOST", "ATUIN_PORT", "ATUIN_OPEN_REGISTRATION")
    } == {
        "ATUIN_HOST": "127.0.0.1",
        "ATUIN_PORT": "8002",
        "ATUIN_OPEN_REGISTRATION": "false",
    }
    assert not (_WORKSPACE / "home/x/.config/atuin/server.toml").exists()


@pytest.mark.parametrize("consumer", ["s6", "launchd"])
def test_atuin_daemon_uses_file_without_environment_overrides(consumer: str) -> None:
    environment = (
        _s6_environment("atuin-daemon")
        if consumer == "s6"
        else plistlib.loads((_MACOS / "Library/LaunchAgents/sh.atuin.daemon.plist").read_bytes())[
            "EnvironmentVariables"
        ]
    )
    assert not any(key.startswith("ATUIN_") for key in environment)


def test_atuin_native_file_settings(cache_environment: dict[str, str], tmp_path: Path) -> None:
    executable = _native("atuin")
    home = Path(cache_environment["HOME"])
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    config = home / ".config/atuin/config.toml"
    config.parent.mkdir(parents=True)
    shutil.copyfile(_WORKSPACE / "home/x/.config/atuin/config.toml", config)
    for key, value in _atuin_scalars().items():
        assert _run([executable, "config", "get", "-r", key], environment, tmp_path) == _value(
            value, str(home)
        )


def test_bat_native_file_theme(cache_environment: dict[str, str], tmp_path: Path) -> None:
    executable = _native("bat")
    home = Path(cache_environment["HOME"])
    config = home / ".config/bat/config"
    config.parent.mkdir(parents=True)
    shutil.copyfile(_WORKSPACE / "home/x/.config/bat/config", config)
    theme = shlex.split(config.read_text())[0].removeprefix("--theme=")
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    sample = tmp_path / "sample.py"
    sample.write_text("value: int = 1\n")
    command = [executable, "--color=always", "--paging=never", "--style=plain", str(sample)]
    expected = _run([*command, "--theme", theme], environment, tmp_path)
    assert _run(command, environment, tmp_path) == expected


def test_nix_native_file_settings(
    platform_source: str, cache_environment: dict[str, str], tmp_path: Path
) -> None:
    executable = _native("nix")
    macos = platform_source == "macos-shell"
    system = _MACOS / ".config/nix/nix.conf" if macos else _WORKSPACE / "etc/nix/nix.conf"
    config = tmp_path / "nix.conf"
    config.write_text(system.read_text())
    environment = {
        "HOME": cache_environment["HOME"],
        "PATH": os.environ["PATH"],
        "NIX_CONF_DIR": str(tmp_path),
        "NIX_USER_CONF_FILES": os.devnull,
    }
    if not macos:
        environment["HOME"] = "/home/x"
        environment["NIX_USER_CONF_FILES"] = str(_WORKSPACE / "home/x/.config/nix/nix.conf")
    resolved = json.loads(_run([executable, "config", "show", "--json"], environment, tmp_path))
    reference = [executable, "config", "show", "--json"]
    keys = []
    for line in system.read_text().splitlines():
        if " = " in line:
            key, value = line.split(" = ", 1)
            if key == "extra-substituters":
                assert value in resolved["substituters"]["value"]
                continue
            keys.append(key)
            reference.extend(["--option", key, value])
    # Nix normalizes values, including implicit feature dependencies and "auto" jobs.
    expected = json.loads(_run(reference, environment, tmp_path))
    for key in keys:
        assert resolved[key]["value"] == expected[key]["value"]
    if not macos:
        assert resolved["nix-path"]["value"] == ["/home/x/.nix-defexpr/channels"]


@pytest.mark.parametrize("mode", ["file", "environment", "both"])
def test_workspace_nix_native_search_path(mode: str, tmp_path: Path) -> None:
    environment = {
        "HOME": "/home/x",
        "PATH": os.environ["PATH"],
        "NIX_CONF_DIR": str(tmp_path),
        "NIX_USER_CONF_FILES": (
            str(_WORKSPACE / "home/x/.config/nix/nix.conf") if mode != "environment" else os.devnull
        ),
    }
    if mode != "file":
        environment["NIX_PATH"] = "/home/x/.nix-defexpr/channels"
    resolved = json.loads(
        _run(
            [
                _native("nix"),
                "--extra-experimental-features",
                "nix-command",
                "config",
                "show",
                "--json",
            ],
            environment,
            tmp_path,
        )
    )
    assert resolved["nix-path"]["value"] == ["/home/x/.nix-defexpr/channels"]


@pytest.mark.parametrize("mode", ["file", "environment", "both"])
def test_macos_uv_native_defaults(mode: str, tmp_path: Path) -> None:
    shell = _shell_environment("macos-shell", tmp_path)
    environment = {"HOME": shell["HOME"], "PATH": os.environ["PATH"]}
    config = Path(shell["HOME"]) / ".config/uv/uv.toml"
    if mode != "environment":
        config.parent.mkdir(parents=True)
        shutil.copyfile(_MACOS / ".config/uv/uv.toml", config)
    if mode != "file":
        environment["UV_SYSTEM_CERTS"] = shell["UV_SYSTEM_CERTS"]
    result = subprocess.run(
        [_native("uv"), "--show-settings", "cache", "dir"],
        env=environment,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "system_certs: true" in result.stdout


def test_macos_go_proxy_uses_environment_and_allows_native_user_config(tmp_path: Path) -> None:
    go = _native("go")
    shell = _shell_environment("macos-shell", tmp_path)
    home = Path(shell["HOME"])
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    user_config = Path(_run([go, "env", "GOENV"], environment, tmp_path))
    assert user_config.is_relative_to(home)
    assert not user_config.exists()
    proxy_environment = {**environment, "GOPROXY": shell["GOPROXY"]}
    assert _run([go, "env", "GOPROXY"], proxy_environment, tmp_path) == shell["GOPROXY"]
    _run([go, "env", "-w", "GOPROXY=https://proxy.example.invalid"], environment, tmp_path)
    assert user_config.is_file()
    assert not user_config.is_symlink()
    assert _run([go, "env", "GOPROXY"], environment, tmp_path) == "https://proxy.example.invalid"
    assert _run([go, "env", "GOPROXY"], proxy_environment, tmp_path) == shell["GOPROXY"]


@pytest.mark.parametrize("mode", ["file", "environment", "both"])
def test_conda_native_settings(mode: str, tmp_path: Path) -> None:
    shell = _shell_environment("workspace-profile", tmp_path)
    conda = Path(_native("conda")).resolve()
    python = conda.parent.parent / "bin/python"
    if not python.is_file():
        pytest.skip("Conda's native settings test requires its own Python runtime")
    config = tmp_path / "condarc"
    config.write_text(
        (_WORKSPACE / "home/x/.config/conda/condarc").read_text() if mode != "environment" else ""
    )
    environment = {"HOME": shell["HOME"], "PATH": os.environ["PATH"], "CONDARC": str(config)}
    if mode != "file":
        environment.update((key, value) for key, value in shell.items() if key.startswith("CONDA_"))
    script = (
        "from conda.base.context import context, reset_context; reset_context(); "
        "context.plugin_manager.load_settings(); "
        "print(context.plugins.auto_accept_tos); "
        "print(context.auto_activate)"
    )
    plugin, auto_activate = _run([str(python), "-c", script], environment, tmp_path).splitlines()
    assert plugin == "True"
    assert auto_activate == ("True" if mode == "environment" else "False")


@pytest.mark.parametrize("mode", ["file", "environment", "both"])
def test_kerberos_native_cache_name(mode: str, tmp_path: Path) -> None:
    macos = sys.platform == "darwin"
    shell = _shell_environment("macos-shell" if macos else "workspace-profile", tmp_path)
    config = (
        _MACOS / "Library/Preferences/edu.mit.Kerberos" if macos else _WORKSPACE / "etc/krb5.conf"
    )
    environment = {"HOME": shell["HOME"], "PATH": os.environ["PATH"]}
    if macos:
        if mode != "environment":
            target = Path(shell["HOME"]) / "Library/Preferences/edu.mit.Kerberos"
            target.parent.mkdir(parents=True)
            shutil.copyfile(config, target)
    else:
        environment["KRB5_CONFIG"] = str(config) if mode != "environment" else os.devnull
    if mode != "file":
        environment["KRB5CCNAME"] = shell["KRB5CCNAME"]
    library = ctypes.util.find_library("krb5")
    if library is None:
        pytest.skip("Native Kerberos library is unavailable")
    script = (
        "import ctypes; "
        f"lib = ctypes.CDLL({library!r}); "
        "lib.krb5_init_context.argtypes = [ctypes.POINTER(ctypes.c_void_p)]; "
        "lib.krb5_cc_default_name.argtypes = [ctypes.c_void_p]; "
        "lib.krb5_cc_default_name.restype = ctypes.c_char_p; "
        "lib.krb5_free_context.argtypes = [ctypes.c_void_p]; "
        "context = ctypes.c_void_p(); assert lib.krb5_init_context(ctypes.byref(context)) == 0; "
        "print(lib.krb5_cc_default_name(context).decode()); lib.krb5_free_context(context)"
    )
    assert _run([sys.executable, "-c", script], environment, tmp_path) == shell["KRB5CCNAME"]


@pytest.mark.parametrize("service", ["rclone-http", "rclone-webdav"])
def test_rclone_service_uses_file_without_environment_overrides(service: str) -> None:
    environment = _s6_environment(service)
    assert not any(key.startswith("RCLONE_CONFIG_") for key in environment)
    assert (
        "--config /etc/rclone.conf" in (_WORKSPACE / "etc/s6/s6-rc.d" / service / "run").read_text()
    )


@pytest.mark.parametrize("remote", ["empty", "workspace", "logs", "files"])
def test_rclone_native_backends(remote: str, tmp_path: Path) -> None:
    executable = _native("rclone")
    base = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    command = [executable, "backend", "features", f"{remote}:", "--config"]
    resolved = json.loads(_run([*command, str(_WORKSPACE / "etc/rclone.conf")], base, tmp_path))
    assert resolved["Name"] == remote
    assert resolved["Root"] == ""


def test_trae_shared_environment_and_relay_setting(cache_environment: dict[str, str]) -> None:
    config = tomllib.loads((_WORKSPACE / "home/x/.trae/traecli.toml").read_text())
    assert cache_environment["TRAE_SEED_SUPER_RELAY_ENABLED"] == _value(
        config["seed_super_relay_enabled"], cache_environment["HOME"]
    )
    assert cache_environment["TRAECLI_TRACE_ENABLED"] == "false"
    endpoint = config["trae_telemetry"]["endpoint_override"]
    for key in (
        "TRAECLI_TRACE_INGEST_ENDPOINT",
        "TRAECLI_METRICS_ENDPOINT",
        "TRAECLI_FILE_LOG_ENDPOINT",
        "TRAE_ACTIVE_FEEDBACK_REPORT_ENDPOINT",
        "TRAEX_FEEDBACK_UPLOAD_BASE_URL",
        "TRAECLI_FEEDBACK_UPLOAD_BASE_URL",
    ):
        assert cache_environment[key] == endpoint
