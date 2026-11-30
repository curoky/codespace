"""Native configuration discovery, overrides, and writes outside repository sources."""

# ruff: noqa: S603

import ctypes
import ctypes.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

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


@pytest.fixture
def cache_environment(tmp_path: Path) -> dict[str, str]:
    return _shell_environment("workspace-profile", tmp_path)


def _shell_environment(platform: str, tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home with spaces"
    home.mkdir()
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    macos = platform.startswith("macos-")
    if platform.endswith("-profile"):
        command = ['. "$1"; env -0', str(_WORKSPACE / "etc/profile.d/app.sh")]
    else:
        source = (
            _WORKSPACE / "home/x/.zshrc" if platform == "workspace-shell" else _MACOS / ".zshrc"
        )
        # Export assignments are shell-compatible; do not run platform plugins or Brew.
        exports = "\n".join(
            line for line in source.read_text().splitlines() if line.startswith("export ")
        )
        command = [
            f'. "$1"; {exports}\nenv -0',
            str(_WORKSPACE / "etc/profile.d/app.sh"),
        ]
    system = "Darwin" if macos else "Linux"
    command[0] = f"uname() {{ printf '%s\\n' {system}; }}; {command[0]}"
    result = subprocess.run(
        ["/bin/bash", "-eu", "-c", command[0], "cache-test", *command[1:]],
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(item.split("=", 1) for item in result.stdout.split("\0") if item)


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_shared_profile_is_idempotent_and_keeps_platform_environments_separate(
    system: str, shell: str, tmp_path: Path
) -> None:
    executable = _native(shell)
    home = tmp_path / "home with spaces"
    profile = _WORKSPACE / "etc/profile.d/app.sh"
    # Zsh always reads its system zshenv, even with -f; isolate that initial state.
    script = (
        "PATH=/usr/bin:/bin; "
        "unset CONDA_PLUGINS_AUTO_ACCEPT_TOS WORKSPACE BUILDAH_ISOLATION NIX_PATH "
        "CUDA_HOME LD_LIBRARY_PATH GOPROXY UV_SYSTEM_CERTS "
        "HOMEBREW_NO_ANALYTICS HOMEBREW_NO_AUTO_UPDATE "
        "XDG_CACHE_HOME XDG_CONFIG_HOME XDG_DATA_HOME XDG_RUNTIME_DIR TMPDIR; "
        f"uname() {{ printf '%s\\n' {system}; }}; "
        '. "$1"; PATH="/project/bin:$PATH"; expected="$PATH"; '
        '. "$1"; test "$PATH" = "$expected"; '
        '"$2" -0'
    )
    result = subprocess.run(
        [executable, "-f", "-eu", "-c", script, "profile-test", str(profile), _native("env")],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    environment = dict(item.split("=", 1) for item in result.stdout.split("\0") if item)
    assert not any(key.startswith("XDG_") or key == "TMPDIR" for key in environment)
    assert not home.exists()
    entries = environment["PATH"].split(":")
    assert entries[:2] == ["/project/bin", str(home / ".local/bin")]
    assert len(entries) == len(set(entries))
    linux_only = {
        "WORKSPACE",
        "NIX_PATH",
        "CUDA_HOME",
        "LD_LIBRARY_PATH",
        "CONDA_PLUGINS_AUTO_ACCEPT_TOS",
        "BUILDAH_ISOLATION",
    }
    macos_only = {"UV_SYSTEM_CERTS", "HOMEBREW_NO_ANALYTICS", "HOMEBREW_NO_AUTO_UPDATE"}
    if system == "Linux":
        assert linux_only.issubset(environment)
        assert macos_only.isdisjoint(environment)
        assert "/opt/podman/bin" in entries
    else:
        assert macos_only.issubset(environment)
        assert linux_only.isdisjoint(environment)
        assert not any(
            path.startswith(("/opt/resource/", "/opt/podman/", "/usr/local/cuda/"))
            for path in entries
        )


def test_macos_t3code_profile_ignores_all_runtime_state() -> None:
    git = _native("git")
    profile = Path("platform/macos/rootfs/Users/x/.codex-profile-llmbox")
    runtime_paths = [
        "auth.json",
        "llmbox.auth.json",
        "sessions/fixture.jsonl",
        "state_5.sqlite",
        "state_5.sqlite-wal",
        "models_cache.json",
        ".tmp/fixture",
        "future-runtime-state",
    ]
    result = subprocess.run(
        [git, "check-ignore", "--no-index", *[str(profile / name) for name in runtime_paths]],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert set(result.stdout.splitlines()) == {str(profile / name) for name in runtime_paths}
    result = subprocess.run(
        [
            git,
            "check-ignore",
            "--no-index",
            *[str(profile / name) for name in (".gitignore", "config.toml", "AGENTS.md", "skills")],
        ],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert not result.stdout


@pytest.mark.parametrize("login", [False, True])
@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize("ssh", [False, True])
@pytest.mark.parametrize("project_exists", [False, True])
@pytest.mark.parametrize("open_path_available", [False, True])
def test_workspace_ssh_login_enters_project_only(
    login: bool,
    interactive: bool,
    ssh: bool,
    project_exists: bool,
    open_path_available: bool,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home with spaces"
    home.mkdir()
    project = tmp_path / "workspace with spaces/codespace"
    if project_exists:
        project.mkdir(parents=True)
    open_path_file = tmp_path / "container environment/CODESPACE_OPEN_PATH"
    if open_path_available:
        open_path_file.parent.mkdir()
        open_path_file.write_text(str(project))
    # Relocate only the s6 input; Zsh loads .zlogin and changes cwd natively.
    (home / ".zlogin").write_text(
        (_WORKSPACE / "home/x/.zlogin")
        .read_text()
        .replace(
            "/run/s6/container_environment/CODESPACE_OPEN_PATH", shlex.quote(str(open_path_file))
        )
    )
    result = subprocess.run(
        [
            _native("zsh"),
            "-d",
            *(["-l"] if login else []),
            *(["-i"] if interactive else []),
            "-c",
            'print -r -- "$PWD"',
        ],
        env={
            "HOME": str(home),
            "ZDOTDIR": str(home),
            "PATH": "/usr/bin:/bin",
            "CODESPACE_OPEN_PATH": "/unrelated/client/path",
            **({"SSH_CONNECTION": "192.0.2.1 54321 192.0.2.2 22"} if ssh else {}),
        },
        cwd=home,
        capture_output=True,
        text=True,
        check=True,
    )
    enters_project = login and interactive and ssh and open_path_available
    assert result.stdout.strip() == str(project if enters_project and project_exists else home)
    if enters_project and not project_exists:
        assert "no such file or directory" in result.stderr
    else:
        assert result.stderr == ""


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
@pytest.mark.parametrize("inherited_exports", [False, True])
def test_zshrc_preserves_completion_and_plugin_contracts(
    system: str, inherited_exports: bool, tmp_path: Path
) -> None:
    home = tmp_path / "home with spaces"
    macos = system == "Darwin"
    shell = _MACOS / ".zshrc" if macos else _WORKSPACE / "home/x/.zshrc"
    zsh = (
        home / ".local/store/zsh-plugins/share/oh-my-zsh"
        if macos
        else Path("/usr/local/store/zsh-plugins/share/oh-my-zsh")
    )
    dump = home / ".cache/oh-my-zsh/zcompdump"
    user_config = home / ".config/zsh"
    user_config.mkdir(parents=True)
    for name in ("aliases", "functions", "git"):
        (user_config / f"{name}.zsh").symlink_to(_WORKSPACE / f"home/x/.config/zsh/{name}.zsh")
    # Run the actual rc in Zsh; isolate platform managers and trace plugin loading.
    script = r"""
        PATH=/project/bin:/usr/bin:/bin:/project/bin
        profile_source="$1"
        platform_system="$3"
        uname() { print -r -- "$platform_system"; }
        function /opt/homebrew/bin/brew() { :; }
        ulimit() { :; }
        autoload() { :; }
        compinit() {
          [[ -o HIST_FIND_NO_DUPS && -o HIST_SAVE_NO_DUPS ]]
          completion_args=("$@")
          loaded_sources+=(compinit)
        }
        source() {
          if [[ "$1" = */app.sh ]]; then
            builtin source "$profile_source"
          else
            loaded_sources+=("$1")
            case "$1" in
              */lib/history.zsh) unsetopt HIST_FIND_NO_DUPS HIST_SAVE_NO_DUPS ;;
              */lib/key-bindings.zsh)
                bindkey -e
                bindkey '^R' history-incremental-search-backward
                alias l='ls -lah'
                ;;
              */atuin.plugin.zsh)
                _atuin_search() { :; }
                zle -N atuin-search _atuin_search
                bindkey '^R' atuin-search
                ZSH_AUTOSUGGEST_STRATEGY=(atuin)
                ;;
              */.config/zsh/*.zsh) builtin source "$1" ;;
              */zsh-autosuggestions.zsh)
                [[ "$ZSH_AUTOSUGGEST_STRATEGY[1]" = atuin ]]
                [[ "$ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE" = 40 ]]
                [[ "$ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE" = 'fg=244' ]]
                (( $+functions[psgrep] ))
                ;;
            esac
          fi
        }
        fpath=("/inherited path" /inherited /inherited)
        loaded_sources=()
        builtin source "$2"
        [[ ${#path} = ${#${(u)path}} ]]
        [[ "${path[(r)/project/bin]}" = /project/bin ]]
        [[ "$fpath[-2]" = "/inherited path" && "$fpath[-1]" = /inherited ]]
        [[ "$fpath[1]" = "$HOME/.local/share/zsh/site-functions" ]]
        [[ ${#fpath} = ${#${(u)fpath}} ]]
        [[ "$completion_args[1]" = "$4" && "$completion_args[2]" = -d ]]
        [[ "$completion_args[3]" = "$5" ]]
        [[ "$ZSH_CACHE_DIR" = "$HOME/.cache/oh-my-zsh" && -d "$ZSH_CACHE_DIR" ]]
        [[ "$HISTFILE" = "$HOME/.zsh_history" ]]
        zstyle -a ':completion::complete:ssh:argument-1:hosts' hosts ssh_hosts
        (( $#ssh_hosts == 0 ))
        ! zstyle -a ':completion::complete:ping:argument-1:hosts' hosts ssh_hosts
        zstyle -a ':completion::complete:ssh:argument-1:' tag-order ssh_tags
        [[ "${(j: :)ssh_tags}" = 'hosts -' ]]
        ! zstyle -a ':completion::complete:ssh:option-l-1:' tag-order ssh_tags
        [[ -o HIST_FIND_NO_DUPS && -o HIST_SAVE_NO_DUPS ]]
        [[ "$(bindkey -M emacs '^R')" = *atuin-search ]]
        [[ "${aliases[l]}" = 'eza-wrapper -la' ]]
        [[ "${functions[psgrep]}" = *'grep --color'* ]]
        [[ "${(j: :)ZSH_HIGHLIGHT_HIGHLIGHTERS}" = 'main brackets cursor' ]]
        [[ "$ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE" = 40 ]]
        [[ "$ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE" = 'fg=244' ]]
        for parameter in ZSH ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE; do
          [[ "${parameters[$parameter]}" = *export* ]] && exported=yes || exported=no
          [[ "$exported" = "$6" ]]
        done
        print -rN -- "${loaded_sources[@]}"
    """
    result = subprocess.run(
        [
            _native("zsh"),
            "-f",
            "-eu",
            "-c",
            script,
            "zshrc-test",
            str(_WORKSPACE / "etc/profile.d/app.sh"),
            str(shell),
            system,
            "-i",
            str(dump),
            "yes" if inherited_exports else "no",
        ],
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            **(
                {
                    "ZSH": "/inherited/zsh",
                    "ZSH_AUTOSUGGEST_BUFFER_MAX_SIZE": "99",
                    "ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE": "fg=123",
                }
                if inherited_exports
                else {}
            ),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    expected = []
    if not macos:
        expected.append(str(home / ".local/opt/conda/etc/profile.d/conda.sh"))
    expected.extend(
        [
            str(zsh / "lib/history.zsh"),
            "compinit",
            *(
                str(zsh / f"lib/{name}.zsh")
                for name in ("completion", "key-bindings", "directories", "git")
            ),
            str(zsh / "plugins/extract/extract.plugin.zsh"),
            str(zsh / "plugins/git/git.plugin.zsh"),
        ]
    )
    expected.extend(
        str(zsh / f"custom/plugins/{name}/{name}.plugin.zsh") for name in ("starship", "atuin")
    )
    autosuggestions = str(zsh / "custom/plugins/zsh-autosuggestions/zsh-autosuggestions.zsh")
    user_files = ("aliases", "functions", "git")
    expected.extend(str(home / f".config/zsh/{name}.zsh") for name in user_files)
    expected.append(autosuggestions)
    expected.append(str(zsh / "custom/plugins/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh"))
    actual = [item for item in result.stdout.split("\0") if item]
    # Nix startup is macOS-only and conditional on the native installation.
    if macos:
        actual = [
            item
            for item in actual
            if item != "/nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh"
        ]
    assert actual == expected


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("ssh ", "all-hosts"),
        ("ssh space", "workspace-hosts"),
        ("ssh fixture-user@space", "workspace-hosts"),
        ("ssh -p 22 space", "workspace-hosts"),
        ("ssh no-such-host", "none"),
        ("ssh -l fixture", "user"),
    ],
)
def test_zsh_ssh_completion_reads_nested_config_with_generic_hosts(
    system: str, command: str, expected: str, tmp_path: Path
) -> None:
    zsh = _native("zsh")
    capability = subprocess.run(
        [zsh, "-f", "-c", "zmodload zsh/zpty"], capture_output=True, text=True, check=False
    )
    if capability.returncode != 0:
        pytest.skip("Native SSH completion checks require Zsh's zsh/zpty module")
    home = tmp_path / "home with spaces"
    routes = home / ".ssh/codespace/workspaces"
    routes.mkdir(parents=True)
    completions = home / ".local/share/zsh/site-functions"
    completions.mkdir(parents=True)
    (completions / "_ssh_hosts").symlink_to(
        _WORKSPACE / "home/x/.local/share/zsh/site-functions/_ssh_hosts"
    )
    (home / ".ssh/config").write_text(
        "# Config comments must not create per-line temporary input.\n" * 400
        + "Include codespace/config\nHost=direct-host\n"
    )
    (home / ".ssh/codespace/config").write_text("Include codespace/workspaces/*\nHost space-*\n")
    aliases = ["space-example-default-cpu1", "space-example-default-h100"]
    for alias in aliases:
        (routes / alias).write_text(f"Host {alias}\n  Port 2222\n")
    (home / ".ssh/known_hosts").write_text("generic-host ssh-ed25519 fixture\n")
    shell = _MACOS / ".zshrc" if system == "Darwin" else _WORKSPACE / "home/x/.zshrc"
    child = r"""
        function /opt/homebrew/bin/brew() { :; }
        source() { :; }
        ulimit() { :; }
        RUSTUP_HOME="$HOME/.local/opt/rust/rustup"
        builtin source "$TEST_ZSHRC"
        autoload -Uz +X _ssh_hosts
        print -r -- "__SSH_SOURCE__=${functions_source[_ssh_hosts]}"
        zstyle ':completion:*:*:ssh:*:users' users fixture-user _terminusd
        bindkey -e
        compadd() {
          local -a matches
          builtin compadd -O matches "$@"
          captured+=("${matches[@]}")
          builtin compadd "$@"
        }
        _capture_ssh() {
          local -a captured
          _main_complete
          print -r -- __SSH_MATCHES_BEGIN__
          print -rl -- "${captured[@]}"
          print -r -- __SSH_COMPLETION_DONE__
        }
        zle -C capture-ssh complete-word _capture_ssh
        bindkey '^I' capture-ssh
        PS1=''
    """
    (home / ".zshrc").write_text(child)
    script = r"""
        zmodload zsh/zpty
        zpty completion "${(q)1} -d -i"
        {
          zpty -w -n completion "$2"$'\t'
          zpty -r completion output '*__SSH_COMPLETION_DONE__*'
          print -r -- "$output"
        } always {
          zpty -d completion
        }
    """
    result = subprocess.run(
        [zsh, "-f", "-c", script, "ssh-test", zsh, command],
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "TERM": "xterm",
            "TEST_ZSHRC": str(shell),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    matches = set(
        result.stdout.split("__SSH_MATCHES_BEGIN__", 1)[1]
        .split("__SSH_COMPLETION_DONE__", 1)[0]
        .split()
    )
    assert f"__SSH_SOURCE__={completions / '_ssh_hosts'}" in result.stdout
    if expected == "user":
        assert matches == {"fixture-user"}
    elif expected == "none":
        assert not matches
    else:
        assert matches == set(aliases) | ({"direct-host"} if expected == "all-hosts" else set())


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_zshrc_compinit_caches_and_skips_insecure_completions(system: str, tmp_path: Path) -> None:
    home = tmp_path / "home with spaces"
    safe = tmp_path / "safe completions"
    insecure = tmp_path / "insecure completions"
    for directory, name in ((safe, "safe"), (insecure, "insecure")):
        directory.mkdir(mode=0o755)
        (directory / f"_codespace_{name}").write_text(f"#compdef codespace-{name}\n")
    insecure.chmod(0o777)
    shell = _MACOS / ".zshrc" if system == "Darwin" else _WORKSPACE / "home/x/.zshrc"
    initialization = shell.read_text().split('source "$ZSH/lib/completion.zsh"', 1)[0]
    script = r"""
        PATH=/usr/bin:/bin
        platform_system="$4"
        profile_source="$5"
        uname() { print -r -- "$platform_system"; }
        function /opt/homebrew/bin/brew() { :; }
        ulimit() { :; }
        source() {
          if [[ "$1" = */app.sh ]]; then
            builtin source "$profile_source"
          fi
          return 0
        }
        fpath=("$1" "$2" "${fpath[@]}")
        eval "$3"
        [[ "${_comps[codespace-safe]}" = _codespace_safe ]]
        [[ -z "${_comps[codespace-insecure]-}" ]]
        [[ "$_comp_dumpfile" = "$ZSH_CACHE_DIR/zcompdump" && -s "$_comp_dumpfile" ]]
        [[ "$ZSH_CACHE_DIR" = "$HOME/.cache/oh-my-zsh" ]]
        [[ "$HISTFILE" = "$HOME/.zsh_history" ]]
        eval "$3"
        [[ "${_comps[codespace-safe]}" = _codespace_safe ]]
        [[ -z "${_comps[codespace-insecure]-}" ]]
    """
    subprocess.run(
        [
            _native("zsh"),
            "-f",
            "-eu",
            "-c",
            script,
            "compinit-test",
            str(safe),
            str(insecure),
            initialization,
            system,
            str(_WORKSPACE / "etc/profile.d/app.sh"),
        ],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_macos_and_workspace_shells_prepare_xdg_directories(system: str, tmp_path: Path) -> None:
    home = tmp_path / "home with spaces"
    profile = _WORKSPACE / "etc/profile.d/app.sh"
    if system == "Darwin":
        link = home / ".config/codespace/app.sh"
        link.parent.mkdir(parents=True)
        link.symlink_to(profile)
        initialization = (_MACOS / ".zshrc").read_text().split("# history", 1)[0]
    else:
        initialization = (_WORKSPACE / "home/x/.zshrc").read_text().split("ulimit -Sn", 1)[0]
        initialization = initialization.replace(
            "source /etc/profile.d/app.sh", f"source {shlex.quote(str(profile))}", 1
        )
    script = (
        "PATH=/usr/bin:/bin; "
        f"uname() {{ printf '%s\\n' {system}; }}; "
        "function /opt/homebrew/bin/brew() { :; }; "
        'eval "$1"; tempfile="$("$3" "$TMPDIR/test.XXXXXX")"; '
        'test "${tempfile%/*}" = "$TMPDIR"; test -f "$tempfile"; '
        'expected="$PATH"; . "$2"; test "$PATH" = "$expected"; "$4" -0'
    )
    result = subprocess.run(
        [
            _native("zsh"),
            "-f",
            "-eu",
            "-c",
            script,
            "xdg-test",
            initialization,
            str(profile),
            _native("mktemp"),
            _native("env"),
        ],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", "TMPDIR": "/project/tmp"},
        capture_output=True,
        text=True,
        check=True,
    )
    environment = dict(item.split("=", 1) for item in result.stdout.split("\0") if item)
    for variable, relative in {
        "XDG_CACHE_HOME": ".cache",
        "XDG_CONFIG_HOME": ".config",
        "XDG_DATA_HOME": ".local/share",
        "XDG_RUNTIME_DIR": ".cache/runtime",
        "TMPDIR": ".cache/tmp",
    }.items():
        assert environment[variable] == str(home / relative)
        assert (home / relative).is_dir()


@pytest.mark.parametrize("inherited_versions", [[], [24, 26], [26, 24]])
def test_macos_shell_preserves_inherited_node_selection(
    inherited_versions: list[int], tmp_path: Path
) -> None:
    executable = _native("zsh")
    home = tmp_path / "home with spaces"
    profile = _WORKSPACE / "etc/profile.d/app.sh"
    link = home / ".config/codespace/app.sh"
    link.parent.mkdir(parents=True)
    link.symlink_to(profile)
    for version in (24, 26):
        node = home / f".local/opt/node/nodejs{version}/bin/node"
        node.parent.mkdir(parents=True)
        node.write_text(f"#!/bin/sh\nprintf '%s\\n' node{version}\n")
        node.chmod(0o755)
    initialization = (_MACOS / ".zshrc").read_text().split("# history", 1)[0]
    initial_paths = ":".join(
        [
            *(str(home / f".local/opt/node/nodejs{version}/bin") for version in inherited_versions),
            "/usr/bin",
            "/bin",
        ]
    )
    expected_version = inherited_versions[0] if inherited_versions else 26
    script = (
        'PATH="$4"; '
        "unset HOMEBREW_NO_ANALYTICS HOMEBREW_NO_AUTO_UPDATE; "
        "uname() { printf 'Darwin\\n'; }; "
        "function /opt/homebrew/bin/brew() { "
        'test "$1" = shellenv; '
        'printf \'test "%s:%s" = "1:1"\\n\' '
        '"${HOMEBREW_NO_ANALYTICS:-}" "${HOMEBREW_NO_AUTO_UPDATE:-}"; '
        "printf '%s\\n' 'export PATH=\"/opt/homebrew/bin:/opt/homebrew/sbin:$PATH\"'; "
        "}; "
        f'eval "$1"; test "$(node)" = node{expected_version}; '
        'PATH="/project/bin:$PATH"; expected="$PATH"; '
        '. "$2"; test "$PATH" = "$expected"; '
        f'eval "$1"; test "$(node)" = node{expected_version}; '
        '"$3" -0'
    )
    result = subprocess.run(
        [
            executable,
            "-f",
            "-eu",
            "-c",
            script,
            "shell-init-test",
            initialization,
            str(profile),
            _native("env"),
            initial_paths,
        ],
        env={
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "GOPROXY": "https://proxy.example.invalid",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    environment = dict(item.split("=", 1) for item in result.stdout.split("\0") if item)
    assert environment["GOPROXY"] == "https://proxy.example.invalid"
    entries = environment["PATH"].split(":")
    assert len(entries) == len(set(entries))
    if len(inherited_versions) == 2:
        first, second = inherited_versions
        assert entries.index(str(home / f".local/opt/node/nodejs{first}/bin")) < entries.index(
            str(home / f".local/opt/node/nodejs{second}/bin")
        )
    else:
        assert str(home / ".local/opt/node/nodejs24/bin") not in entries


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
    shutil.copytree(_WORKSPACE / "etc", workspace_home.parents[1] / "etc", symlinks=True)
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
    assert user_config.read_bytes() == original
    assert source.read_bytes() == original
    assert "fixture-token" not in output


def test_antigravity_native_config_writes_stay_outside_source(tmp_path: Path) -> None:
    agy = _native("agy")
    macos = tmp_path / "platform/macos"
    workspace_home = tmp_path / "platform/container/workspace/rootfs/home/x"
    shutil.copytree(_ROOT / "platform/macos", macos, symlinks=True)
    shutil.copytree(_WORKSPACE / "home/x", workspace_home, symlinks=True)
    shutil.copytree(_WORKSPACE / "etc", workspace_home.parents[1] / "etc", symlinks=True)
    source = workspace_home / ".gemini/config/config.json"
    original = source.read_bytes()
    mcp_source = workspace_home / ".gemini/config/mcp_config.json"
    original_mcp = mcp_source.read_bytes()
    home = tmp_path / "home with spaces"
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    command = [str(macos / "maintenance/home-links.sh")]
    _run(command, environment, tmp_path)
    user_config = home / ".gemini/config/config.json"
    assert not user_config.is_symlink()
    assert not user_config.samefile(source)
    assert user_config.read_bytes() == original
    assert user_config.stat().st_mode & 0o777 == 0o600
    user_mcp = home / ".gemini/config/mcp_config.json"
    assert not user_mcp.is_symlink()
    assert not user_mcp.samefile(mcp_source)
    assert user_mcp.stat().st_mode & 0o777 == 0o600
    assert _run([agy, "mcp", "list"], environment, tmp_path) == "No MCP servers configured."
    _run(
        [
            agy,
            "mcp",
            "add",
            "--header",
            "Authorization: Bearer fixture-token",
            "fixture",
            "https://mcp.example.invalid/mcp",
        ],
        environment,
        tmp_path,
    )
    mcp_contents = user_mcp.read_bytes()
    server = json.loads(mcp_contents)["mcpServers"]["fixture"]
    assert server["headers"]["Authorization"] == "Bearer fixture-token"
    assert "https://mcp.example.invalid/mcp" in _run([agy, "mcp", "list"], environment, tmp_path)
    assert mcp_source.read_bytes() == original_mcp
    plugin = home / ".gemini/config/plugins/swarm/plugin.json"
    plugin.parent.mkdir(parents=True)
    plugin.write_text('{"name":"swarm","disabled":true}\n')
    plugins = json.loads(_run([agy, "plugin", "list", "--json"], environment, tmp_path))
    assert plugins == [{"name": "swarm", "enabled": True, "path": str(plugin.parent)}]
    _run([agy, "plugin", "disable", "swarm"], environment, tmp_path)
    preferences = user_config.read_bytes()
    assert json.loads(preferences)["plugins"]["swarm"]["enabled"] is False
    assert source.read_bytes() == original
    output = _run(command, environment, tmp_path)
    assert "fixture-token" not in output
    assert user_config.read_bytes() == original
    assert source.read_bytes() == original
    assert user_mcp.read_bytes() == original_mcp
    assert mcp_source.read_bytes() == original_mcp


def test_codex_native_mcp_writes_stay_outside_source(tmp_path: Path) -> None:
    codex = _native("codex")
    macos = tmp_path / "platform/macos"
    workspace_home = tmp_path / "platform/container/workspace/rootfs/home/x"
    shutil.copytree(_ROOT / "platform/macos", macos, symlinks=True)
    shutil.copytree(_WORKSPACE / "home/x", workspace_home, symlinks=True)
    shutil.copytree(_WORKSPACE / "etc", workspace_home.parents[1] / "etc", symlinks=True)
    source = workspace_home / ".codex/config.toml"
    original = source.read_bytes()
    home = tmp_path / "home with spaces"
    environment = {
        "HOME": str(home),
        "CODEX_HOME": str(home / ".codex"),
        "PATH": os.environ["PATH"],
    }
    command = [str(macos / "maintenance/home-links.sh")]
    _run(command, environment, tmp_path)
    user_config = home / ".codex/config.toml"
    assert not user_config.is_symlink()
    assert not user_config.samefile(source)
    assert user_config.stat().st_mode & 0o777 == 0o600
    _run(
        [codex, "app-server", "--strict-config", "--print-startup-config"],
        environment,
        tmp_path,
    )
    assert json.loads(_run([codex, "mcp", "list", "--json"], environment, tmp_path)) == []
    _run(
        [
            codex,
            "mcp",
            "add",
            "fixture",
            "--env",
            "FIXTURE_TOKEN=fixture-token",
            "--",
            "fixture-mcp",
        ],
        environment,
        tmp_path,
    )
    contents = user_config.read_bytes()
    assert tomllib.loads(contents.decode())["mcp_servers"]["fixture"]["env"] == {
        "FIXTURE_TOKEN": "fixture-token"
    }
    assert source.read_bytes() == original
    output = _run(command, environment, tmp_path)
    assert "fixture-token" not in output
    assert user_config.read_bytes() == original
    assert source.read_bytes() == original


def _native(tool: str) -> str:
    executable = shutil.which(tool)
    if executable is None:
        pytest.skip(f"Native {tool} is unavailable")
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


def _atuin_scalars() -> dict[str, object]:
    config = tomllib.loads((_WORKSPACE / "home/x/.config/atuin/config.toml").read_text())
    settings = _flatten(config)
    arrays = {key for key, value in settings.items() if isinstance(value, list)}
    return {key: value for key, value in settings.items() if key not in arrays}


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


@pytest.mark.parametrize("macos", [False, True])
def test_nix_native_file_settings(
    macos: bool, cache_environment: dict[str, str], tmp_path: Path
) -> None:
    executable = _native("nix")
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


def test_macos_go_proxy_uses_native_defaults_and_user_config(tmp_path: Path) -> None:
    go = _native("go")
    shell = _shell_environment("macos-shell", tmp_path)
    home = Path(shell["HOME"])
    environment = {"HOME": str(home), "PATH": os.environ["PATH"]}
    user_config = Path(_run([go, "env", "GOENV"], environment, tmp_path))
    assert user_config.is_relative_to(home)
    assert not user_config.exists()
    assert "GOPROXY" not in shell
    shell_environment = {**shell, "PATH": os.environ["PATH"]}
    assert _run([go, "env", "GOPROXY"], shell_environment, tmp_path) == _run(
        [go, "env", "GOPROXY"], environment, tmp_path
    )
    _run([go, "env", "-w", "GOPROXY=https://proxy.example.invalid"], environment, tmp_path)
    assert user_config.is_file()
    assert not user_config.is_symlink()
    assert _run([go, "env", "GOPROXY"], environment, tmp_path) == "https://proxy.example.invalid"
    assert (
        _run([go, "env", "GOPROXY"], shell_environment, tmp_path) == "https://proxy.example.invalid"
    )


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


@pytest.mark.parametrize("remote", ["empty", "workspace", "logs", "files"])
def test_rclone_native_backends(remote: str, tmp_path: Path) -> None:
    executable = _native("rclone")
    base = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    command = [executable, "backend", "features", f"{remote}:", "--config"]
    resolved = json.loads(_run([*command, str(_WORKSPACE / "etc/rclone.conf")], base, tmp_path))
    assert resolved["Name"] == remote
    assert resolved["Root"] == ""
