"""Tests for configuration schema, layering, validation, and credential loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from podman.domain.containers_create import CreateMixin

from control.config import credentials
from control.config.options import resolve_container_run
from control.config.schema import Config, Target, load_config

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[1] / "deployment.example.yaml"


def _base_config() -> dict[str, object]:
    return {
        "hosts": {
            "cpu1": {
                "container": {
                    "devices": ["/dev/fuse"],
                    "mounts": [
                        {
                            "type": "bind",
                            "source": "/etc/krb5.conf",
                            "target": "/etc/krb5.conf",
                            "read_only": True,
                        }
                    ],
                }
            },
            "h100": {"container": {"devices": ["nvidia.com/gpu=all"]}},
        },
        "project_defaults": {
            "encrypt": True,
            "toolpack_image": "ghcr.io/curoky/codespace:workspace-toolpack",
            "container": {
                "image": "ghcr.io/curoky/codespace:workspace-debian13",
                "mounts": [
                    {
                        "type": "bind",
                        "source": "${RESOURCE_DATA}/workspace.plain",
                        "target": "/workspace.plain",
                    },
                    {
                        "type": "bind",
                        "source": "${RESOURCE_DATA}/workspace.enc",
                        "target": "/workspace.enc",
                    },
                    {
                        "type": "bind",
                        "source": "${RESOURCE_DATA}/cache",
                        "target": "/home/x/.cache",
                    },
                ],
                "environment": {"BASE": "1", "SHARED": "default"},
            },
        },
        "projects": {
            "plain": {
                "encrypt": False,
                "hosts": {
                    "cpu1": {
                        "ports": [
                            {"target": 8040, "published": 31040, "local": 50010},
                            {"target": 22, "published": 41000, "local": 41000},
                        ]
                    }
                },
                "source": [{"type": "github", "repository": "curoky/codespace"}],
                "container": {
                    "mounts": [
                        {
                            "type": "bind",
                            "source": "/etc/krb5.conf",
                            "target": "/etc/krb5-copy.conf",
                        }
                    ],
                    "environment": {"SHARED": "override"},
                },
            },
            "encrypted": {
                "hosts": {
                    "cpu1": {
                        "ports": [
                            {"target": 22, "published": 41100, "local": 41100},
                            {"target": 8040, "published": 41101, "local": 41101},
                        ]
                    },
                    "h100": {
                        "ports": [
                            {"target": 22, "published": 41110, "local": 41110},
                            {"target": 8040, "published": 41111, "local": 41111},
                        ]
                    },
                },
                "source": [{"type": "git", "url": "git@git.example.com:team/repo.git"}],
            },
        },
        "services": {
            "vllm": {
                "hosts": {
                    "h100": {
                        "ports": [
                            {"target": 8080, "published": 50080, "local": 50080},
                            {"target": 8008, "published": 41201, "local": 41201},
                        ]
                    }
                },
                "container": {"image": "ghcr.io/curoky/codespace:service-vllm"},
            }
        },
    }


def test_example_config_is_valid() -> None:
    config = load_config(_EXAMPLE_CONFIG)
    assert "codespace" in config.projects
    assert "credential-share" in config.services
    entry = config.placements[Target("workspace", "standalone-binaries", "cpu1")].endpoints[8040]
    assert entry.local == 50010 and entry.publication.published == 50010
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


def test_workspace_mounts_are_independent_of_encryption_mode() -> None:
    config = Config.model_validate(_base_config())
    plain = config.resolved_container(Target("workspace", "plain", "cpu1"))
    _image, _policy, opts, data_dirs = resolve_container_run(plain, "/data/workspaces/plain")
    mounts = {(m["source"], m["target"]) for m in opts["mounts"]}
    assert ("/data/workspaces/plain/workspace.plain", "/workspace.plain") in mounts
    assert ("/data/workspaces/plain/workspace.enc", "/workspace.enc") in mounts
    assert ("/etc/krb5.conf", "/etc/krb5.conf") in mounts
    assert ("/etc/krb5.conf", "/etc/krb5-copy.conf") in mounts
    assert "/data/workspaces/plain/workspace.plain" in data_dirs
    assert "/data/workspaces/plain/workspace.enc" in data_dirs
    assert opts["environment"] == {
        "BASE": "1",
        "SHARED": "override",
        "CODESPACE_WORKSPACE_ENCRYPT": "false",
    }

    encrypted = config.resolved_container(Target("workspace", "encrypted", "cpu1"))
    _img, _pol, enc_opts, _dirs = resolve_container_run(encrypted, "/data/workspaces/encrypted")
    assert {m["target"] for m in enc_opts["mounts"]} >= {"/workspace.plain", "/workspace.enc"}
    assert enc_opts["environment"]["CODESPACE_WORKSPACE_ENCRYPT"] == "true"


def test_config_rejects_duplicate_mount_targets_across_layers() -> None:
    raw = _base_config()
    raw["projects"]["plain"]["container"]["mounts"][0]["target"] = "/etc/krb5.conf/"  # type: ignore[index]
    with pytest.raises(ValueError, match=r"duplicate mount target '/etc/krb5\.conf'"):
        Config.model_validate(raw)


def test_native_container_options_pass_through() -> None:
    raw = _base_config()
    project = raw["projects"]["plain"]  # type: ignore[index]
    project["hosts"]["cpu1"]["ports"] = [
        {"target": 8040, "published": 48040, "local": 50010},
        {"target": 9000, "published": 9000, "protocol": "udp"},
        {"target": 22, "published": 41000, "local": 41000},
    ]
    project["container"].update(
        {
            "restart_policy": {"Name": "on-failure", "MaximumRetryCount": 3},
            "ipc_mode": "host",
            "ulimits": [
                {"Name": "memlock", "Soft": -1, "Hard": -1},
                {"Name": "nofile", "Soft": 65535, "Hard": 65535},
            ],
            "secrets": [
                {"source": "codespace_workspace_key", "uid": 5230, "gid": 5230, "mode": 0o400}
            ],
            "networks": {"mesh": {}},
            "extra_hosts": {"api.internal": "10.0.0.5"},
            "mem_limit": "16g",
            "stop_timeout": 20,
            "dns": ["1.1.1.1"],
        }
    )
    config = Config.model_validate(raw)
    image, _policy, opts, _dirs = resolve_container_run(
        config.resolved_container(Target("workspace", "plain", "cpu1")), "/data/ws"
    )
    payload = CreateMixin._render_payload(
        {**opts, "image": image, "name": "codespace-workspace-plain"}
    )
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
    assert payload["portmappings"][:2] == [
        {"container_port": 8040, "protocol": "tcp", "host_ip": "127.0.0.1", "host_port": 48040},
        {"container_port": 9000, "protocol": "udp", "host_ip": "127.0.0.1", "host_port": 9000},
    ]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("volumes", ["/host:/container"]),
        ("mounts", ["/host:/container"]),
        ("mounts", [{"type": "bind", "source": "${RESOURCE_DATA}/../shared", "target": "/data"}]),
        ("environment", ["KEY=value"]),
        ("restart", "unless-stopped"),
        ("networks", ["mesh"]),
        ("secrets", ["example"]),
    ],
)
def test_container_config_rejects_other_syntax(key: str, value: object) -> None:
    raw = _base_config()
    raw["project_defaults"]["container"][key] = value  # type: ignore[index]
    with pytest.raises(ValueError, match=r"project_defaults\.container"):
        Config.model_validate(raw)


def test_config_rejects_invalid_endpoints_and_networks() -> None:
    raw = _base_config()
    hosts = raw["projects"]["plain"]["hosts"]  # type: ignore[index]
    hosts["unknown"] = hosts.pop("cpu1")
    with pytest.raises(ValueError, match="unknown host"):
        Config.model_validate(raw)

    # Duplicate local port across project and service
    raw = _base_config()
    raw["services"]["vllm"]["hosts"]["h100"]["ports"][0]["local"] = 50010  # type: ignore[index]
    with pytest.raises(ValueError, match="duplicate local port"):
        Config.model_validate(raw)

    raw = _base_config()
    raw["projects"]["plain"]["hosts"]["cpu1"]["ports"][0].pop("local")  # type: ignore[index]
    with pytest.raises(ValueError, match="must forward SSH and T3"):
        Config.model_validate(raw)

    # Workspace with host network mode
    raw = _base_config()
    raw["projects"]["plain"]["container"]["network_mode"] = "host"  # type: ignore[index]
    with pytest.raises(ValueError, match="published ports"):
        Config.model_validate(raw)

    # Workspace key cannot live in deployment.yaml secrets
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

    assert credentials.load_tokens([]) == {}
    assert credentials.load_tokens(["github"]) == {"github": "gh-token"}
    with pytest.raises(RuntimeError, match="gitlab token"):
        credentials.load_tokens(["gitlab"])


def test_workspace_key_is_read_from_the_mounted_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_file = tmp_path / "workspace-key"
    monkeypatch.setattr(credentials, "WORKSPACE_KEY_PATH", key_file)
    store = tmp_path / "secrets.json"
    store.write_text('{"codespace_workspace_key":"different-fixture"}')
    monkeypatch.setattr(credentials, "SECRETS_PATH", store)

    with pytest.raises(RuntimeError, match="cannot read Workspace key"):
        credentials.load_workspace_key()
    key_file.write_bytes(b"fixture-key-with-spaces \n")
    assert credentials.load_workspace_key() == b"fixture-key-with-spaces "
    for contents in (b"", b" \n", b"fixture\r\n", b"fixture\n\n", b"fixture\x00key"):
        key_file.write_bytes(contents)
        with pytest.raises(RuntimeError, match="invalid Workspace key"):
            credentials.load_workspace_key()


def test_fixed_endpoints_are_stable_across_config_additions() -> None:
    raw = _base_config()
    target = Target("workspace", "plain", "cpu1")
    ports = raw["projects"]["plain"]["hosts"]["cpu1"]["ports"]  # type: ignore[index]
    ports[0]["host_ip"] = "0.0.0.0"  # noqa: S104
    ports.append({"target": 9876, "published": 12345})
    cfg = Config.model_validate(raw)
    placement = cfg.placements[target]
    assert placement.endpoints[8040].ssh_forward == "0.0.0.0:50010:127.0.0.1:31040"
    assert placement.endpoints[22].ssh_forward == "0.0.0.0:41000:127.0.0.1:41000"
    assert 9876 not in placement.endpoints
    assert placement.podman_bindings()["9876/tcp"] == [("127.0.0.1", 12345)]
    assert placement.podman_bindings()["8040/tcp"] == [("0.0.0.0", 31040)]  # noqa: S104
    raw["services"]["extra"] = {"hosts": {"cpu1": {}}, "container": {"image": "extra"}}  # type: ignore[index]
    assert Config.model_validate(raw).placements[target] == placement


def test_remote_collision_rejected() -> None:
    raw = _base_config()
    raw["projects"]["encrypted"]["hosts"]["cpu1"]["ports"][1]["published"] = 31040  # type: ignore[index]
    with pytest.raises(ValueError, match="duplicate Host TCP port"):
        Config.model_validate(raw)


@pytest.mark.parametrize(
    ("binding", "error"),
    [
        ({"target": 9876}, "published"),
        ({"target": 9876, "published": 0}, "greater than or equal to 1"),
        ({"target": 9876, "published": 12001, "local": 65536}, "less than or equal to 65535"),
        (
            {"target": 9876, "published": 12001, "local": 12001, "protocol": "udp"},
            "only TCP ports",
        ),
    ],
)
def test_invalid_port_declarations_are_rejected(binding: dict, error: str) -> None:
    raw = _base_config()
    raw["projects"]["plain"]["hosts"]["cpu1"]["ports"].append(binding)  # type: ignore[index]
    with pytest.raises(ValueError, match=error):
        Config.model_validate(raw)


def test_standalone_publications_check_network_and_protocol() -> None:
    raw = _base_config()
    service = raw["services"]["vllm"]  # type: ignore[index]
    ports = service["hosts"]["h100"]["ports"] = [
        {"target": 53, "published": 31000, "protocol": "udp"},
        {"target": 53, "published": 31000},
    ]
    options = service["container"]
    Config.model_validate(raw)
    options["network_mode"] = "none"
    with pytest.raises(ValueError, match="network that supports published ports"):
        Config.model_validate(raw)
    del options["network_mode"]
    ports.append({"target": 8053, "published": 31000, "host_ip": "0.0.0.0", "protocol": "udp"})  # noqa: S104
    with pytest.raises(ValueError, match="duplicate Host UDP port 31000"):
        Config.model_validate(raw)


def test_ambiguous_or_native_port_declarations_fail() -> None:
    raw = _base_config()
    raw["projects"]["plain"]["hosts"]["cpu1"]["ports"].append(  # type: ignore[index]
        {"target": 8040, "published": 32000, "local": 32000, "host_ip": "::1"}
    )
    with pytest.raises(ValueError, match="multiple Mac forwards"):
        Config.model_validate(raw)

    for key, value in [("ports", {"8040/tcp": 32000}), ("publish_all_ports", True)]:
        raw = _base_config()
        raw["project_defaults"]["container"][key] = value  # type: ignore[index]
        with pytest.raises(ValueError, match=r"hosts\.<host>\.ports"):
            Config.model_validate(raw)


def test_configuration_error_reports_the_field_without_private_values(tmp_path: Path) -> None:
    raw = _base_config()
    raw["projects"]["plain"]["hosts"] = ["cpu1"]
    raw["secrets"] = {"private": "fixture-sensitive-value"}
    path = tmp_path / "deployment.yaml"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match=r"projects.plain.hosts") as error:
        load_config(path)
    assert "fixture-sensitive-value" not in str(error.value)
