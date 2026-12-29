"""Tests for configuration schema, layering, validation, and credential loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from podman.domain.containers_create import CreateMixin

from control.shared.config import Config, Target, load_config, resolve_container_run
from control.web import credentials

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[1] / "config.example.yaml"


def _base_config() -> dict[str, object]:
    return {
        "hosts": {
            "cpu1": {
                "container": {
                    "devices": ["/dev/fuse"],
                    "volumes": ["/etc/krb5.conf:/etc/krb5.conf:ro"],
                }
            },
            "h100": {"container": {"devices": ["nvidia.com/gpu=all"]}},
        },
        "project_defaults": {
            "toolpack_image": "ghcr.io/curoky/codespace:workspace-toolpack",
            "tunnel_remote_ports": [8007, 8008],
            "container": {
                "image": "ghcr.io/curoky/codespace:workspace-debian13",
                "ports": [{"target": 8040, "host_ip": "0.0.0.0"}],  # noqa: S104
                "volumes": [
                    "${RESOURCE_DATA}/workspace:/workspace.enc",
                    "${RESOURCE_DATA}/cache:/home/x/.cache",
                ],
                "environment": {"BASE": "1", "SHARED": "default"},
            },
        },
        "projects": {
            "plain": {
                "hosts": ["cpu1"],
                "source": [{"type": "github", "repository": "curoky/codespace"}],
                "tunnel_local_ports": {8040: {"cpu1": 50010}},
                "container": {
                    "volumes": ["${RESOURCE_DATA}/workspace:/workspace"],
                    "environment": {"SHARED": "override"},
                },
            },
            "encrypted": {
                "hosts": ["cpu1", "h100"],
                "source": [{"type": "git", "url": "git@git.example.com:team/repo.git"}],
            },
        },
        "services": {
            "vllm": {
                "hosts": ["h100"],
                "tunnel_remote_ports": [8080, 8008],
                "tunnel_local_ports": {8080: {"h100": 50080}},
                "container": {"image": "ghcr.io/curoky/codespace:service-vllm"},
            }
        },
    }


def test_example_config_is_valid() -> None:
    config = load_config(_EXAMPLE_CONFIG)
    assert "codespace" in config.projects
    assert "credential-share" in config.services
    assert (
        config.tunnel_local_port(Target("workspace", "standalone-binaries", "cpu1"), 8040) == 50010
    )
    assert config.all_fixed_ports() == {50010, 50020}
    # Every example container config resolves to a valid podman-py payload without translation loss.
    for project_id, project in config.projects.items():
        for host in project.hosts:
            target = Target("workspace", project_id, host)
            image, _policy, opts, _dirs = resolve_container_run(
                config.resolved_container(target), f"/data/workspaces/{project_id}"
            )
            payload = CreateMixin._render_payload(
                {**opts, "image": image, "name": target.container_name}
            )
            assert payload["image"] == image
    for service_id, service in config.services.items():
        for host in service.hosts:
            target = Target("service", service_id, host)
            image, _policy, opts, _dirs = resolve_container_run(
                config.resolved_container(target), f"/data/services/{service_id}"
            )
            payload = CreateMixin._render_payload(
                {**opts, "image": image, "name": target.container_name}
            )
            assert payload["image"] == image


def test_volume_and_env_layering_replaces_workspace_mount() -> None:
    config = Config.model_validate(_base_config())
    plain = config.resolved_container(Target("workspace", "plain", "cpu1"))
    _image, _policy, opts, data_dirs = resolve_container_run(plain, "/data/workspaces/plain")
    mounts = {(m["source"], m["target"]) for m in opts["mounts"]}
    assert ("/data/workspaces/plain/workspace", "/workspace") in mounts
    assert ("/data/workspaces/plain/workspace", "/workspace.enc") not in mounts
    assert ("/etc/krb5.conf", "/etc/krb5.conf") in mounts
    assert "/data/workspaces/plain/workspace" in data_dirs
    assert opts["environment"] == {"BASE": "1", "SHARED": "override"}

    encrypted = config.resolved_container(Target("workspace", "encrypted", "cpu1"))
    _img, _pol, enc_opts, _dirs = resolve_container_run(encrypted, "/data/workspaces/encrypted")
    assert any(m["target"] == "/workspace.enc" for m in enc_opts["mounts"])


def test_compose_syntax_and_arbitrary_options_pass_through() -> None:
    raw = _base_config()
    raw["projects"]["plain"]["container"].update(  # type: ignore[index]
        {
            "restart": "on-failure:3",
            "ipc": "host",
            "ulimits": {"memlock": {"soft": -1, "hard": -1}, "nofile": 65535},
            "secrets": [
                {"source": "codespace_workspace_key", "uid": "5230", "gid": "5230", "mode": 0o400}
            ],
            "networks": ["mesh"],
            "ports": [
                {"target": 8040, "published": 48040, "host_ip": "127.0.0.1"},
                "127.0.0.1:9000:9000/udp",
            ],
            "extra_hosts": ["api.internal:10.0.0.5"],
            "mem_limit": "16g",
            "stop_timeout": 20,
            "dns": ["1.1.1.1"],
        }
    )
    config = Config.model_validate(raw)
    image, _policy, opts, _dirs = resolve_container_run(
        config.resolved_container(Target("workspace", "plain", "cpu1")), "/data/ws"
    )
    payload = CreateMixin._render_payload({**opts, "image": image, "name": "space-plain"})
    assert payload["resource_limits"]["memory"]["limit"] == 16 * 1024**3
    assert payload["stop_timeout"] == 20
    assert payload["dns_server"] == ["1.1.1.1"]
    assert payload["restart_policy"] == "on-failure"
    assert payload["restart_tries"] == 3
    assert payload["ipcns"] == {"nsmode": "host"}
    assert payload["r_limits"] == [
        {"type": "memlock", "hard": -1, "soft": -1},
        {"type": "nofile", "hard": 65535, "soft": 65535},
    ]
    assert payload["secrets"] == [
        {"source": "codespace_workspace_key", "uid": 5230, "gid": 5230, "mode": 256}
    ]
    assert payload["networks"] == {"mesh": {}}
    assert payload["hostadd"] == ["api.internal:10.0.0.5"]
    assert payload["portmappings"] == [
        {"container_port": 8040, "protocol": "tcp", "host_ip": "127.0.0.1", "host_port": 48040},
        {"container_port": 9000, "protocol": "udp", "host_ip": "127.0.0.1", "host_port": 9000},
    ]


def test_config_rejects_invalid_tunnels_and_networks() -> None:
    # Local port referencing a host not configured on the project
    raw = _base_config()
    raw["projects"]["plain"]["tunnel_local_ports"] = {8040: {"h100": 50010}}  # type: ignore[index]
    with pytest.raises(ValueError, match="unconfigured host"):
        Config.model_validate(raw)

    # Duplicate local port across project and service
    raw = _base_config()
    raw["services"]["vllm"]["tunnel_local_ports"] = {8080: {"h100": 50010}}  # type: ignore[index]
    with pytest.raises(ValueError, match="duplicate local port"):
        Config.model_validate(raw)

    # Workspace with host network mode
    raw = _base_config()
    raw["projects"]["plain"]["container"]["network_mode"] = "host"  # type: ignore[index]
    with pytest.raises(ValueError, match="container IP"):
        Config.model_validate(raw)

    # Workspace key cannot live in config.yaml secrets
    raw = _base_config()
    raw["secrets"] = {"codespace_workspace_key": "nope"}
    with pytest.raises(ValueError, match=r"secrets\.json"):
        Config.model_validate(raw)


def test_config_rejects_overlapping_checkout_paths() -> None:
    raw = _base_config()
    raw["projects"]["plain"]["source"] = [  # type: ignore[index]
        {"type": "github", "repository": "a/repo", "checkout_path": "/workspace/app"},
        {"type": "github", "repository": "b/other", "checkout_path": "/workspace/app/sub"},
    ]
    with pytest.raises(ValueError, match="overlapping checkout path"):
        Config.model_validate(raw)


def test_credentials_loads_only_requested_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "secrets.json"
    store.write_text(
        json.dumps(
            {
                "codespace_workspace_key": "ws-key",
                "codespace_github_token": "gh-token",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(credentials, "SECRETS_PATH", store)

    assert credentials.load_workspace_key() == "ws-key"
    assert credentials.load_tokens([]) == {}
    assert credentials.load_tokens(["github"]) == {"github": "gh-token"}
    with pytest.raises(RuntimeError, match="gitlab token"):
        credentials.load_tokens(["gitlab"])
