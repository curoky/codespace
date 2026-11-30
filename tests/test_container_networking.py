"""Behavior checks for executable container entrypoints."""

# ruff: noqa: S104, S603, S607

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_CONTAINER = Path(__file__).resolve().parents[1] / "platform/container"


def _s6_longrun_directories() -> list[Path]:
    return sorted(
        path.parent
        for path in _CONTAINER.glob("**/rootfs/etc/s6/s6-rc.d/*/type")
        if path.read_text().strip() == "longrun"
    )


def test_linux_app_profile_prioritizes_managed_tools_and_preserves_inherited_environment(
    tmp_path: Path,
) -> None:
    profile = _CONTAINER / "workspace/rootfs/etc/profile.d/app.sh"
    inherited = {
        "LANG": "C",
        "LC_ALL": "C",
        "LANGUAGE": "C",
        "XDG_CACHE_HOME": "/project/cache",
        "XDG_CONFIG_HOME": "/project/config",
        "XDG_DATA_HOME": "/project/data",
        "XDG_RUNTIME_DIR": "/project/runtime",
        "TMPDIR": "/project/tmp",
        "http_proxy": "http://project-proxy:3128",
        "HTTP_PROXY": "http://project-proxy:3128",
        "no_proxy": "project.internal",
        "NO_PROXY": "project.internal",
    }
    result = subprocess.run(
        [
            "/bin/bash",
            "-c",
            'uname() { echo Linux; }; . "$1"; . "$1"; env -0',
            "profile-test",
            str(profile),
        ],
        env={
            **inherited,
            "HOME": str(tmp_path),
            "PATH": "/project/venv/bin:/usr/bin:/bin",
            "JAVA_HOME": "/project/jdk",
            "CARGO_HOME": "/project/cargo",
            "RUSTUP_HOME": "/project/rustup",
            "CUDA_HOME": "/project/cuda",
            "LD_LIBRARY_PATH": "/project/lib",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    environment = dict(item.split("=", 1) for item in result.stdout.split("\0") if item)
    assert {key: environment[key] for key in inherited} == inherited
    entries = environment["PATH"].split(":")
    assert entries[0] == str(tmp_path / ".local/bin")
    assert entries.index(str(tmp_path / ".local/opt/uv/bin")) < entries.index("/usr/bin")
    assert entries.index("/nix/var/nix/profiles/default/bin") < entries.index("/usr/bin")
    assert len(entries) == len(set(entries))
    assert {"/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/sbin"}.isdisjoint(entries)
    assert str(Path(environment["JAVA_HOME"]) / "bin") in entries
    assert environment["CARGO_HOME"] != environment["RUSTUP_HOME"]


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


@pytest.mark.parametrize(
    "environment_yaml",
    [
        "name: smoke\ndependencies:\n  - python=3.14\n",
        "name: 'smoke' # quoted name\ndependencies:\n"
        "  - pip:\n      - example\n  - 'python=3.14'\n",
    ],
)
def test_conda_uses_the_current_home_for_its_installation_and_environment_helper(
    tmp_path: Path,
    environment_yaml: str,
) -> None:
    home = tmp_path / "client home"
    root = home / ".local/opt/conda"
    conda = root / "bin/conda"
    conda.parent.mkdir(parents=True)
    record = tmp_path / "calls"
    conda.write_text(
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "root = pathlib.Path(os.environ['CONDA_ROOT'])\n"
        "with pathlib.Path(os.environ['TEST_RECORD']).open('a') as output:\n"
        "    output.write(json.dumps([str(root), os.environ['PATH'], sys.argv[1:]]) + '\\n')\n"
        "if sys.argv[1] == 'create':\n"
        "    (root / 'envs/smoke/compiler_compat').mkdir(parents=True)\n"
        "if sys.argv[1:3] == ['env', 'export']:\n"
        "    print('name: smoke')\n"
    )
    conda.chmod(0o755)
    environment_file = tmp_path / "environment.yaml"
    environment_file.write_text(environment_yaml)
    # GNU getopt belongs to the Linux image, not the native macOS test environment.
    getopt = tmp_path / "getopt"
    getopt.write_text(
        f"#!{sys.executable}\n"
        "import shlex, sys\n"
        "arguments = sys.argv[sys.argv.index('--') + 1:]\n"
        "print(shlex.join([*arguments, '--']))\n"
    )
    getopt.chmod(0o755)
    subprocess.run(
        [
            "bash",
            str(_CONTAINER / "workspace/scripts/install-conda-environment.sh"),
            "-e",
            str(environment_file),
        ],
        env={
            **os.environ,
            "HOME": str(home),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "TEST_RECORD": str(record),
        },
        check=True,
        capture_output=True,
        text=True,
    )
    calls = [json.loads(line) for line in record.read_text().splitlines()]
    assert [call[2] for call in calls] == [
        ["create", "-n", "smoke", "python=3.14", "-y", "--no-default-packages"],
        ["env", "update", "-f", str(environment_file)],
        ["env", "export", "-n", "smoke"],
    ]
    assert all(call[0] == str(root) and call[1].startswith(f"{root}/bin:") for call in calls)
    assert environment_file.with_name("environment-lock.yaml").read_text() == "name: smoke\n"


@pytest.mark.skipif(
    sys.platform != "linux" or os.uname().machine != "x86_64",
    reason="Workspace Python installations target Linux x86_64",
)
def test_uv_discovers_linked_python_and_creates_a_venv(tmp_path: Path) -> None:
    version = ".".join(str(part) for part in sys.version_info[:3])
    minor = ".".join(str(part) for part in sys.version_info[:2])
    environment = dict(os.environ)
    environment.pop("VIRTUAL_ENV", None)
    runtime = subprocess.run(
        [
            "uv",
            "python",
            "find",
            "--no-project",
            "--no-config",
            "--managed-python",
            "--offline",
            "--no-python-downloads",
            version,
        ],
        env=environment,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    runtime_root = Path(runtime.stdout.strip()).parent.parent
    python_root = tmp_path / "python"
    installation = python_root / f"cpython-{version}-linux-x86_64-gnu"
    installation.mkdir(parents=True)
    alias = python_root / f"cpython-{minor}-linux-x86_64-gnu"
    alias.symlink_to(installation.name)
    declarations = _CONTAINER / "workspace/rootfs/home/x/.local/opt/uv/python"
    declaration = next(
        path
        for path in declarations.iterdir()
        if path.name != ".DS_Store" and not path.is_symlink()
    )
    for child in declaration.iterdir():
        if child.name == ".DS_Store":
            continue
        (installation / child.name).symlink_to(runtime_root / child.name)
    environment["UV_PYTHON_INSTALL_DIR"] = str(python_root)
    for requested in (minor, version):
        result = subprocess.run(
            [
                "uv",
                "python",
                "find",
                "--no-project",
                "--no-config",
                "--managed-python",
                "--offline",
                "--no-python-downloads",
                requested,
            ],
            env=environment,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        )
        assert Path(result.stdout.strip()) == installation / "bin" / f"python{minor}"
    venv = tmp_path / "venv"
    subprocess.run(
        [
            "uv",
            "venv",
            "--managed-python",
            "--offline",
            "--no-python-downloads",
            "--python",
            version,
            str(venv),
        ],
        env=environment,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    result = subprocess.run(
        [
            str(venv / "bin/python"),
            "-c",
            "import ssl, ctypes, json, sys; print(sys.version.split()[0])",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == version
    alias_venv = tmp_path / "alias-venv"
    subprocess.run(
        [
            "uv",
            "venv",
            "--managed-python",
            "--offline",
            "--no-python-downloads",
            "--python",
            str(alias / "bin" / f"python{minor}"),
            str(alias_venv),
        ],
        env=environment,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert (alias_venv / "bin/python").readlink() == alias / "bin" / f"python{minor}"
    assert f"home = {alias / 'bin'}" in (alias_venv / "pyvenv.cfg").read_text()
    result = subprocess.run(
        [
            str(alias_venv / "bin/python"),
            "-c",
            "import ssl, ctypes, json, sys; print(sys.version.split()[0])",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == version


@pytest.mark.parametrize("name", ["node-tool", "java-tool"])
def test_compiled_tool_needs_no_python_environment(
    tmp_path: Path, workspace_binaries: dict[str, Path], name: str
) -> None:
    environment = {
        "HOME": str(tmp_path),
        "PATH": "/missing",
        "VIRTUAL_ENV": str(tmp_path / "caller"),
        "UV_PROJECT_ENVIRONMENT": str(tmp_path / "project"),
    }
    result = subprocess.run(
        [str(workspace_binaries[name]), "--help"],
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    assert name in result.stdout
    assert not (tmp_path / "project").exists()


@pytest.mark.skipif(shutil.which("docker") is None, reason="Docker Buildx is required")
@pytest.mark.parametrize("no_cache", [False, True])
def test_workspace_bake_resolves_publication_plan(no_cache: bool) -> None:
    root = _CONTAINER.parent.parent
    arguments = [
        "docker",
        "buildx",
        "bake",
        "--file",
        "platform/container/workspace/docker-bake.hcl",
        "--provenance=false",
        "--print",
    ]
    if no_cache:
        arguments.append("--no-cache")
    result = subprocess.run(
        [*arguments, "workspace"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    plan = json.loads(result.stdout)
    assert plan["target"]
    assert set(plan["group"]["workspace"]["targets"]) == set(plan["target"])
    exported_refs = []
    for target in plan["target"].values():
        assert target["target"] == "workspace"
        assert target["args"]["BASE_IMAGE"]
        assert target["tags"]
        assert target.get("no-cache", False) is no_cache
        imported = {cache["ref"] for cache in target["cache-from"]}
        exported = [cache["ref"] for cache in target["cache-to"]]
        assert imported == set(exported)
        exported_refs.extend(exported)
        assert target["output"]
        assert all(output["push"] == "true" for output in target["output"])
    assert exported_refs
    assert len(exported_refs) == len(set(exported_refs))


@pytest.mark.parametrize("service", _s6_longrun_directories())
def test_s6_longrun_entrypoints_are_executable(service: Path) -> None:
    assert os.access(service / "run", os.X_OK)


@pytest.mark.parametrize("service", ["vllm", "sglang"])
def test_inference_entrypoint_uses_fixed_bridge_listener(tmp_path: Path, service: str) -> None:
    venv = tmp_path / "venv"
    binary = venv / "bin" / ("vllm" if service == "vllm" else "python")
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$@\"\n")
    binary.chmod(0o755)
    source = (_CONTAINER / f"services/{service}/rootfs/opt/{service}/serve.sh").read_text()
    script = tmp_path / f"{service}-serve.sh"
    script.write_text(source.replace(f"/opt/{service}/venv", str(venv)))
    environment = {key: value for key, value in os.environ.items() if not key.startswith("SERVE_")}
    environment["SERVE_EXTRA_ARGS"] = "--max-model-len 8192"

    result = subprocess.run(
        ["bash", str(script)],
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    args = result.stdout.splitlines()
    assert args[args.index("--host") + 1] == "0.0.0.0"
    assert args[args.index("--port") + 1] == "8080"
    if service == "vllm":
        assert args[-2:] == ["--max-model-len", "8192"]
