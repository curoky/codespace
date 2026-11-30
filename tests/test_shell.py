"""Shell PATH preservation, SSH login, and custom host completion."""

# ruff: noqa: S603

import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_WORKSPACE = _ROOT / "platform/container/workspace/rootfs"
_MACOS = _ROOT / "platform/macos/rootfs/Users/x"


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_shared_profile_preserves_inherited_environment_on_repeated_loading(
    system: str, shell: str, tmp_path: Path
) -> None:
    executable = _native(shell)
    home = tmp_path / "home with spaces"
    profile = _WORKSPACE / "etc/profile.d/app.sh"
    inherited = {"XDG_CACHE_HOME": "/project/cache", "http_proxy": "http://project-proxy:3128"}
    # Zsh always reads its system zshenv, even with -f; isolate its initial PATH.
    script = (
        "PATH=/usr/bin:/bin; "
        f"uname() {{ printf '%s\\n' {system}; }}; "
        '. "$1"; PATH="/project/bin:$PATH"; expected="$PATH"; '
        '. "$1"; test "$PATH" = "$expected"; '
        '"$2" -0'
    )
    result = subprocess.run(
        [executable, "-f", "-eu", "-c", script, "profile-test", str(profile), _native("env")],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", **inherited},
        capture_output=True,
        text=True,
        check=True,
    )
    environment = dict(item.split("=", 1) for item in result.stdout.split("\0") if item)
    assert {key: environment[key] for key in inherited} == inherited
    assert not home.exists()
    entries = environment["PATH"].split(":")
    assert entries[:2] == ["/project/bin", str(home / ".local/bin")]
    assert len(entries) == len(set(entries))


@pytest.mark.parametrize(
    ("login", "interactive", "ssh", "project_exists", "open_path_available"),
    [
        (True, True, True, True, True),
        (False, True, True, True, True),
        (True, False, True, True, True),
        (True, True, False, True, True),
        (True, True, True, False, True),
        (True, True, True, True, False),
    ],
)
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
    completions = home / (
        "workspace/codespace/platform/container/workspace/rootfs/home/x/"
        ".local/share/zsh/site-functions"
        if system == "Darwin"
        else ".local/share/zsh/site-functions"
    )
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


@pytest.mark.parametrize("inherited_versions", [[], [24, 26], [26, 24]])
def test_macos_shell_preserves_inherited_node_selection(
    inherited_versions: list[int], tmp_path: Path
) -> None:
    executable = _native("zsh")
    home = tmp_path / "home with spaces"
    profile = _WORKSPACE / "etc/profile.d/app.sh"
    link = home / "workspace/codespace"
    link.parent.mkdir(parents=True)
    link.symlink_to(_ROOT, target_is_directory=True)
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


def _native(tool: str) -> str:
    executable = shutil.which(tool)
    if executable is None:
        pytest.skip(f"Native {tool} is unavailable")
    return executable
