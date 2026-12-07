"""Tests for the final configuration, placement, and identity contracts."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from pydantic import ValidationError

from control.config import Config, load_config


def test_example_config_connects_image_consumers_to_their_dependencies() -> None:
    control_dir = Path(__file__).resolve().parents[1]
    config = load_config(control_dir / "config.example.yaml")
    workspace = config.workspace_spec("codespace", "h100", "default").container
    credentials = config.service_spec("credential-share", "h100")
    scheduler = config.service_spec("transcription-scheduler", "h100")
    models = config.service_spec("transcription-models", "h100")

    for container in (workspace, credentials.container, scheduler.container, models.container):
        assert container.network_mode == "bridge"
        assert not container.networks
    assert any(
        mount.type == "volume" and mount.target == "/opt/toolpack" and mount.read_only
        for mount in workspace.volumes
    )
    credential_dir = "/home/x/credentials"
    assert not any(mount.target == credential_dir for mount in credentials.container.volumes)
    assert any(
        secret.source == "huggingface_token" and secret.source in config.secrets
        for secret in models.container.secrets
    )

    remote_dir = control_dir.parent / "remote"
    share_run = (
        remote_dir / "support/credential-share/rootfs/etc/s6/s6-rc.d/credential-share/run"
    ).read_text(encoding="utf-8")
    assert f"rclone serve webdav {credential_dir}\n" in share_run
    mount_run = (
        remote_dir / "workspace/rootfs/etc/s6/s6-rc.d/services/secret-mount/run"
    ).read_text(encoding="utf-8")
    assert f"http://{credentials.resource.container_name}:8080" in mount_run
    scheduler_config = yaml.safe_load(
        (remote_dir / "applications/transcription/scheduler/scheduler.yaml").read_text(
            encoding="utf-8"
        )
    )
    assert {urlsplit(instance["url"]).hostname for instance in scheduler_config["instances"]} == {
        models.resource.container_name
    }


def test_example_config_matches_fixed_tunnels_to_host_publications() -> None:
    config = load_config(Path(__file__).resolve().parents[1] / "config.example.yaml")
    assert not config.projects["codespace"].tunnel_local_ports
    assert all(
        port.published is None
        for port in config.resolved_project_container("codespace", "cpu1").ports
    )

    project = "standalone-binaries"
    tunnels = config.projects[project].tunnel_local_ports
    assert set(tunnels) == {f"48040@{host}" for host in config.projects[project].hosts}
    for endpoint in tunnels:
        published, host = endpoint.split("@")
        assert any(
            port.target == 8040 and port.published == int(published) and port.host_ip == "127.0.0.1"
            for port in config.resolved_project_container(project, host).ports
        )


def test_tunnel_remote_ports_default_and_project_override(config: Config) -> None:
    data = config.model_dump()
    data["project_defaults"]["tunnel_remote_ports"] = [8005, 8080]
    data["projects"]["scratch"]["tunnel_remote_ports"] = []
    data["projects"]["personal"]["tunnel_remote_ports"] = [3000]
    parsed = Config.model_validate(data)

    assert parsed.project_tunnel_remote_ports("codespace") == [8005, 8080]
    assert parsed.project_tunnel_remote_ports("scratch") == []
    assert parsed.project_tunnel_remote_ports("personal") == [3000]


def test_project_tunnel_local_ports_do_not_override_default_remote_ports(config: Config) -> None:
    data = config.model_dump()
    data["project_defaults"]["tunnel_remote_ports"] = [8008]
    data["projects"]["codespace"]["tunnel_local_ports"] = {"42005@home": 50010}
    parsed = Config.model_validate(data)

    assert parsed.project_tunnel_remote_ports("codespace") == [8008]
    assert parsed.projects["codespace"].tunnel_local_ports == {"42005@home": 50010}


@pytest.mark.parametrize(
    ("endpoint", "port"),
    [("home:48040", 50010), ("65536@home", 50010), ("48040@office", 50010), ("48040@home", 65536)],
)
def test_rejects_invalid_project_local_tunnel_port(
    config: Config, endpoint: str, port: int
) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["tunnel_local_ports"] = {endpoint: port}

    with pytest.raises(ValidationError, match="tunnel_local_ports"):
        Config.model_validate(data)


def test_rejects_reusing_a_local_tunnel_port_on_another_host(config: Config) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["tunnel_local_ports"] = {"42005@home": 50010}
    data["projects"]["service-api"]["tunnel_local_ports"] = {"42005@office": 50010}

    with pytest.raises(ValidationError, match="duplicate local tunnel port 50010"):
        Config.model_validate(data)


def test_rejects_publication_mapping_in_tunnel_remote_ports(config: Config) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["tunnel_remote_ports"] = [8007, {"42005@home": 50010}]

    with pytest.raises(ValidationError, match="tunnel_remote_ports"):
        Config.model_validate(data)


def test_service_tunnel_remote_ports_preserve_explicit_publications(config: Config) -> None:
    data = config.model_dump()
    data["services"]["support"]["tunnel_remote_ports"] = [8080, 8008]
    data["services"]["support"]["container"]["ports"] = [
        {"target": 8080, "published": 8110, "host_ip": "127.0.0.1"},
        {"target": 8081, "published": 8111, "host_ip": "127.0.0.1"},
        {
            "target": 5353,
            "published": 5353,
            "host_ip": "127.0.0.1",
            "protocol": "udp",
        },
    ]

    parsed = Config.model_validate(data)

    spec = parsed.service_spec("support", "home")
    assert spec.tunnel_remote_ports == [8080, 8008]
    ports = spec.container.ports
    assert [(port.target, port.published, port.protocol) for port in ports] == [
        (8080, 8110, "tcp"),
        (8081, 8111, "tcp"),
        (5353, 5353, "udp"),
    ]


def test_load_config_uses_project_yaml_independently_of_home_and_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    control_dir = Path(__file__).resolve().parents[1]
    content = (control_dir / "config.example.yaml").read_bytes()
    expected = load_config(control_dir / "config.example.yaml")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    def read_bytes(path: Path) -> bytes:
        assert path == control_dir / "config.yaml"
        return content

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    assert load_config() == expected


def test_load_config_requires_plaintext_even_when_ciphertext_and_home_config_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    control_dir = tmp_path / "control"
    control_dir.mkdir()
    (control_dir / "config.yaml.gpg").write_bytes(b"ciphertext")
    home_config = tmp_path / ".config/codespace/config.yaml"
    home_config.parent.mkdir(parents=True)
    example = Path(__file__).resolve().parents[1] / "config.example.yaml"
    home_config.write_bytes(example.read_bytes())
    monkeypatch.setenv("HOME", str(tmp_path))

    with pytest.raises(FileNotFoundError):
        load_config(control_dir / "config.yaml")


@pytest.mark.parametrize(
    "content",
    [
        b"- invalid\n",
        b"private-data: [\n",
        (
            b"hosts: {}\nproject_defaults:\n  container:\n    image: 123\n"
            b"secrets:\n  key: private-data\n"
        ),
    ],
)
def test_load_config_hides_invalid_yaml_and_schema_content(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "config.yaml"
    path.write_bytes(content)

    with pytest.raises(ValueError, match="invalid Codespace config") as exc:
        load_config(path)
    assert "private-data" not in str(exc.value)


@pytest.mark.parametrize(
    ("project", "url", "path"),
    [
        ("codespace", "git@github.com:curoky/codespace.git", "/workspace/codespace"),
        ("personal", "git@github.com:curoky/codespace.git", "/workspace/codespace"),
        ("scratch", None, "/workspace"),
    ],
)
def test_source_derives_clone_url_and_open_path(
    config: Config, project: str, url: str | None, path: str
) -> None:
    spec = config.workspace_spec(project, "home", "default")
    assert spec.open_path == path
    if url is None:
        assert spec.source == []
    else:
        assert spec.source[0].clone_url == url
        assert spec.source[0].resolved_checkout_path() == path


def test_multiple_sources_use_first_checkout_as_default_open_path(config: Config) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["source"].append(
        {
            "type": "gitlab",
            "repository": "group/service-api",
            "checkout_path": "/workspace/api",
        }
    )

    spec = Config.model_validate(data).workspace_spec("codespace", "home", "default")

    assert [source.resolved_checkout_path() for source in spec.source] == [
        "/workspace/codespace",
        "/workspace/api",
    ]
    assert spec.open_path == "/workspace/codespace"


@pytest.mark.parametrize(
    "second",
    [
        {"type": "github", "repository": "curoky/codespace"},
        {
            "type": "gitlab",
            "repository": "group/service-api",
            "checkout_path": "/workspace/codespace/subdirectory",
        },
    ],
)
def test_multiple_sources_reject_duplicate_or_overlapping_checkouts(
    config: Config, second: dict[str, object]
) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["source"].append(second)

    with pytest.raises(ValidationError, match=r"duplicate source|overlapping checkout path"):
        Config.model_validate(data)


def test_project_layers_apply_host_defaults_and_merge_volumes_by_source_or_target(
    config: Config,
) -> None:
    data = config.model_dump()
    data["hosts"]["home"]["container"] = {
        "environment": {"HOST": "1"},
        "devices": ["/dev/fuse"],
        "pids_limit": 64,
        "volumes": ["/host/base:/data"],
    }
    data["projects"]["codespace"]["container"] = {
        "environment": {"PROJECT": "1"},
        "cap_add": ["NET_RAW"],
        "privileged": True,
        "volumes": ["${RESOURCE_DATA}/workspace:/workspace.enc"],
    }
    data["projects"]["codespace"]["container"]["pids_limit"] = 128
    data["projects"]["codespace"]["container"]["volumes"].append("/host/project:/data:ro")
    data["projects"]["codespace"]["container"]["image"] = "workspace:project"

    parsed = Config.model_validate(data)
    resolved = parsed.resolved_project_container("codespace", "home")

    assert resolved.environment == {
        "HOST": "1",
        "PROJECT": "1",
    }
    assert resolved.devices == ["/dev/fuse"]
    assert resolved.cap_add == ["NET_RAW"]
    assert resolved.privileged is True
    assert resolved.pids_limit == 128
    volumes = {volume.target: volume for volume in resolved.volumes}
    assert volumes["/data"].source == "/host/project"
    assert volumes["/data"].read_only is True
    assert "/host/base" not in {volume.source for volume in resolved.volumes}
    assert volumes["/workspace.enc"].source == "${RESOURCE_DATA}/workspace"
    assert "/workspace" not in volumes
    assert resolved.image == "workspace:project"


def test_service_layers_apply_host_defaults_before_service(config: Config) -> None:
    data = config.model_dump()
    data["hosts"]["home"]["container"] = {
        "devices": ["/dev/fuse"],
        "pids_limit": 64,
    }
    data["services"]["support"]["container"]["image"] = "support:pinned"
    data["services"]["support"]["container"]["environment"] = {"SERVICE": "1"}

    parsed = Config.model_validate(data)
    resolved = parsed.resolved_service_container("support", "home")

    assert parsed.service_spec("support", "home").image == "support:pinned"
    assert resolved.environment == {"SERVICE": "1"}
    assert resolved.devices == ["/dev/fuse"]
    assert resolved.pids_limit == 64


@pytest.mark.parametrize(
    ("override", "cleared"),
    [
        (None, False),
        ({}, False),
        ({"environment": None, "devices": None, "pids_limit": None}, False),
        ({"environment": {}, "devices": [], "volumes": [], "pids_limit": 0}, True),
    ],
)
def test_container_overrides_distinguish_null_from_empty(
    config: Config, override: object, cleared: bool
) -> None:
    data = config.model_dump()
    data["hosts"]["home"]["container"] = {
        "environment": {"HOST": "1"},
        "devices": ["/dev/fuse"],
        "pids_limit": 64,
    }
    data["projects"]["scratch"]["container"] = override
    configured = Config.model_validate(data)
    resolved = configured.workspace_spec("scratch", "home", "default").container

    assert resolved.environment == {"HOST": "1"}
    assert resolved.devices == ([] if cleared else ["/dev/fuse"])
    assert resolved.pids_limit == (0 if cleared else 64)
    assert bool(resolved.volumes) is not cleared


def test_service_resolves_data_without_mutating_config(config: Config) -> None:
    data = config.model_dump()
    data["services"]["vllm"]["container"]["volumes"] = [
        "${RESOURCE_DATA}:/data:ro",
        "/host/cache:/cache",
        {"type": "bind", "source": "${RESOURCE_DATA}/models", "target": "/models"},
    ]
    configured = Config.model_validate(data)
    spec = configured.service_spec("vllm", "office")

    resolved = spec.container.resolve_data_path("/home/x/codespace/services/vllm")

    assert [volume.model_dump() for volume in resolved.volumes] == [
        {
            "type": "bind",
            "source": "/home/x/codespace/services/vllm",
            "target": "/data",
            "read_only": True,
        },
        {"type": "bind", "source": "/host/cache", "target": "/cache", "read_only": False},
        {
            "type": "bind",
            "source": "/home/x/codespace/services/vllm/models",
            "target": "/models",
            "read_only": False,
        },
    ]
    assert [volume.source for volume in spec.container.volumes] == [
        "${RESOURCE_DATA}",
        "/host/cache",
        "${RESOURCE_DATA}/models",
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"open_path": "/workspace/../etc"},
        {"source": [{"type": "github", "repository": "owner/.."}]},
    ],
)
def test_project_rejects_escaping_paths(config: Config, fields: dict[str, object]) -> None:
    data = config.model_dump()
    data["projects"]["codespace"].update(fields)
    with pytest.raises(ValidationError, match="must not contain"):
        Config.model_validate(data)


def test_unknown_host_reference_is_rejected(config: Config) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["hosts"] = ["missing"]

    with pytest.raises(ValidationError, match="unknown host"):
        Config.model_validate(data)


def test_encrypted_project_requires_workspace_key_mount(config: Config) -> None:
    data = config.model_dump()
    data["projects"]["codespace"]["encrypted"] = True
    data["projects"]["codespace"]["container"] = {"secrets": []}

    with pytest.raises(ValidationError, match="must mount secret 'codespace_workspace_key'"):
        Config.model_validate(data)


def test_workspace_key_value_is_not_allowed_in_yaml(config: Config, tmp_path: Path) -> None:
    data = config.model_dump()
    data["secrets"]["codespace_workspace_key"] = "private-data"
    with pytest.raises(ValidationError, match=r"secrets\.json"):
        Config.model_validate(data)

    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid Codespace config") as error:
        load_config(path)
    assert "private-data" not in str(error.value)


def test_project_inherits_default_encryption(config: Config) -> None:
    data = config.model_dump()
    data["project_defaults"]["encrypted"] = True
    data["project_defaults"]["container"]["secrets"] = [{"source": "codespace_workspace_key"}]

    inherited = Config.model_validate(data)
    assert inherited.workspace_spec("codespace", "home", "default").encrypted is True

    data["projects"]["codespace"]["encrypted"] = False
    overridden = Config.model_validate(data)
    assert overridden.workspace_spec("codespace", "home", "default").encrypted is False
