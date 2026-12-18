"""Tests for canonical container models and Podman translation."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets are opened.

import json
from types import SimpleNamespace

import pytest
from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import APIError
from pydantic import ValidationError
from requests import PreparedRequest, Response

from control.host import container
from control.host.spec import ContainerSpec, PortSpec, PublishedPort, SecretSpec, VolumeSpec


def test_exec_reads_stdout_by_container_id(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str | None, str | None, object]] = []
    replies = iter([b'{"Id":"exec-id"}', b"\x01\x00\x00\x00\x00\x00\x00\x020\n", b'{"ExitCode":0}'])

    def send(request: PreparedRequest, **_kwargs: object) -> Response:
        body = json.loads(request.body) if isinstance(request.body, (str, bytes)) else None
        calls.append((request.method, request.path_url, body))
        response = Response()
        response.request = request
        response.status_code = 200
        response._content = next(replies)
        return response

    with PodmanClient(base_url="unix:///unused") as client:
        monkeypatch.setattr(client.api, "send", send)
        actual = Container(attrs={"Id": "container-id", "Name": "reusable"}, client=client.api)
        command = ["/usr/bin/id", "-u"]
        assert container.exec_stdout(actual, command, user="0") == b"0\n"

        prefix = client.api.path_prefix
        assert calls == [
            (
                "POST",
                f"{prefix}containers/container-id/exec",
                {"Cmd": command, "User": "0", "AttachStdout": True},
            ),
            ("POST", f"{prefix}exec/exec-id/start", {"Detach": False, "Tty": False}),
            ("GET", f"{prefix}exec/exec-id/json", None),
        ]


@pytest.mark.parametrize("stop_status", [204, 304, 500])
def test_remove_preserves_client_timeout_and_requires_successful_stop(
    monkeypatch: pytest.MonkeyPatch, stop_status: int
) -> None:
    calls: list[tuple[str | None, str | None, object]] = []

    def send(request: PreparedRequest, **kwargs: object) -> Response:
        calls.append((request.method, request.path_url, kwargs["timeout"]))
        response = Response()
        response.request = request
        response.status_code = stop_status if request.method == "POST" else 204
        response._content = b'{"cause":"stop failed","message":"stop failed"}'
        return response

    with PodmanClient(base_url="unix:///unused", timeout=60) as client:
        monkeypatch.setattr(client.api, "send", send)
        running = Container(
            attrs={"Id": "container-id"},
            client=client.api,
            collection=client.containers,
        )
        if stop_status == 500:
            with pytest.raises(APIError, match="stop failed"):
                container.remove_container(running)
        else:
            container.remove_container(running)

        prefix = client.api.path_prefix
        assert calls == [
            ("POST", f"{prefix}containers/container-id/stop", 60),
            *(
                [("DELETE", f"{prefix}containers/container-id?force=True", 60)]
                if stop_status != 500
                else []
            ),
        ]


def test_find_container_checks_ownership_in_one_inspect() -> None:
    actual = Container(attrs={"Config": {"Labels": {"codespace.kind": "service"}}})
    calls: list[str] = []
    client = SimpleNamespace(
        containers=SimpleNamespace(get=lambda name: (calls.append(name), actual)[-1])
    )

    assert (
        container.find_container(
            client,  # type: ignore[arg-type]
            "codespace-service-image-maintenance",
            labels={"codespace.kind": "service"},
        )
        is actual
    )
    assert calls == ["codespace-service-image-maintenance"]
    with pytest.raises(RuntimeError, match="required labels"):
        container.find_container(
            client,  # type: ignore[arg-type]
            "codespace-service-image-maintenance",
            labels={"codespace.kind": "workspace"},
        )


@pytest.mark.parametrize(
    ("volumes", "error"),
    [
        (["/host:/first:ro", "/host:/second"], None),
        (["/host:/data", {"type": "bind", "source": "/other", "target": "/data"}], "targets"),
        (["shared-data:/first", "shared-data:/second"], "sources"),
    ],
)
def test_volume_uniqueness_distinguishes_bind_and_named_mounts(
    volumes: list[object], error: str | None
) -> None:
    if error:
        with pytest.raises(ValidationError, match=error):
            ContainerSpec.model_validate({"image": "image", "volumes": volumes})
    else:
        spec = ContainerSpec.model_validate({"image": "image", "volumes": volumes})
        assert [volume.target for volume in spec.volumes] == ["/first", "/second"]


def test_volume_short_and_long_syntax_are_normalized() -> None:
    short = VolumeSpec.model_validate("/host:/data:ro")
    long = VolumeSpec(type="bind", source="/host", target="/data", read_only=True)
    assert short == long


@pytest.mark.parametrize(
    ("volume", "message"),
    [("/only-one", "source:target"), ("/host:/container:shared", "ro.*rw")],
)
def test_volume_short_syntax_rejects_invalid_entries(volume: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        VolumeSpec.model_validate(volume)


def test_volume_rejects_parent_traversal_in_target() -> None:
    with pytest.raises(ValidationError, match="must not contain"):
        VolumeSpec(type="bind", source="/host/data", target="/tmp/../workspace")


def test_volume_rejects_relative_source() -> None:
    with pytest.raises(ValidationError, match="absolute path"):
        VolumeSpec(type="bind", source="relative", target="/data")


def test_runtime_rejects_unresolved_resource_data_source() -> None:
    volume = VolumeSpec(type="bind", source="${RESOURCE_DATA}", target="/data")
    with pytest.raises(ValueError):
        container.create_container(
            SimpleNamespace(),  # type: ignore[arg-type]
            name="codespace-service-image-maintenance",
            spec=ContainerSpec(image="image", volumes=[volume]),
            labels={},
        )


@pytest.mark.parametrize("source", ["${OTHER_DATA}", "/${DATA}"])
def test_volume_rejects_unknown_source_interpolation(source: str) -> None:
    with pytest.raises(ValidationError, match=r"only .*RESOURCE_DATA"):
        VolumeSpec(type="bind", source=source, target="/data")


def test_duplicate_port_target_is_rejected() -> None:
    with pytest.raises(ValidationError, match="published more than once"):
        ContainerSpec(
            image="image",
            ports=[
                PortSpec(target=80, published=8080, host_ip="127.0.0.1"),
                PortSpec(target=80, published=8081, host_ip="127.0.0.1"),
            ],
        )


def test_podman_mapping_separates_mounts_and_preserves_explicit_ports() -> None:
    spec = ContainerSpec.model_validate(
        {
            "image": "image",
            "ports": [
                {"target": 8080, "published": 8110, "host_ip": "::1"},
                {"target": 8040, "host_ip": "0.0.0.0"},
            ],
            "secrets": [{"source": "token", "uid": "5230", "mode": 0o400}],
            "volumes": ["resource:/opt/toolpack:ro", "/host/cache:/cache"],
        }
    )
    client = SimpleNamespace(secrets=SimpleNamespace(exists=lambda _name: True))
    options = container.podman_options(client, spec, random_tcp_ports=[8080, 8008, 8040])  # type: ignore[arg-type]

    assert options["ports"] == {
        "8080/tcp": ("::1", 8110),
        "8008/tcp": ("127.0.0.1", 0),
        "8040/tcp": ("0.0.0.0", 0),
    }
    assert options["secrets"] == [{"source": "token", "uid": 5230, "gid": 0, "mode": 0o400}]
    assert options["volumes"] == {"resource": {"bind": "/opt/toolpack", "mode": "ro"}}
    assert options["mounts"] == [
        {"type": "bind", "source": "/host/cache", "target": "/cache", "read_only": False}
    ]


def test_named_networks_map_to_podman_attachments() -> None:
    spec = ContainerSpec(image="image", networks=["development", "support"])
    options = container.podman_options(SimpleNamespace(), spec)  # type: ignore[arg-type]

    assert options["network_mode"] == "bridge"
    assert options["networks"] == {"development": {}, "support": {}}


@pytest.mark.parametrize(
    ("network_mode", "networks", "message"),
    [
        ("host", ["development"], "require bridge"),
        ("bridge", ["development", "development"], "must be unique"),
    ],
)
def test_named_networks_reject_incompatible_options(
    network_mode: str, networks: list[str], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        ContainerSpec(image="image", network_mode=network_mode, networks=networks)


@pytest.mark.parametrize("host_ip", ["127.0.0.1", "fd00::1"])
def test_publication_reads_actual_binding(host_ip: str) -> None:
    running = Container(
        attrs={
            "NetworkSettings": {
                "Ports": {
                    "8008/tcp": [{"HostIp": host_ip, "HostPort": "42345"}],
                }
            }
        }
    )

    assert container.published_ports(running) == [
        PublishedPort(target=8008, published=42345, host_ip=host_ip)
    ]


def test_missing_secret_fails_before_container_creation() -> None:
    client = SimpleNamespace(secrets=SimpleNamespace(exists=lambda _name: False))
    spec = ContainerSpec(
        image="image",
        secrets=[SecretSpec(source="api_token")],
    )

    with pytest.raises(RuntimeError, match="codespace secrets sync --apply"):
        container.create_container(
            client,  # type: ignore[arg-type]
            name="name",
            spec=spec,
            labels={},
        )


@pytest.mark.parametrize(
    ("root", "target"),
    [
        ("/data/workspaces", "/data/workspaces"),
        ("/data/workspaces", "/data/other"),
        ("relative", "/data/workspaces/project/workspace"),
    ],
)
def test_remove_data_directory_rejects_unsafe_target(root: str, target: str) -> None:
    with pytest.raises(RuntimeError, match="refusing to remove"):
        container.remove_data_directory(
            SimpleNamespace(),  # type: ignore[arg-type]
            "image",
            root,
            target,
        )


def test_wait_running_reports_exit_state_and_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    stopped = SimpleNamespace(
        name="space-codespace-default",
        status="exited",
        attrs={"State": {"Status": "exited", "ExitCode": 127, "OOMKilled": False, "Error": ""}},
        reload=lambda: None,
        logs=lambda **_kwargs: iter([b"env: 'execlineb': No such file or directory\n"]),
    )

    def fail(_container: object) -> None:
        raise container._ContainerNotRunning("not running")

    monkeypatch.setattr(container, "_reload_until_running", fail)

    with pytest.raises(
        RuntimeError,
        match=(
            r"container space-codespace-default did not reach running state "
            r"\(status=exited, exit_code=127\): env: 'execlineb': No such file or directory"
        ),
    ):
        container.wait_running(stopped)  # type: ignore[arg-type]


@pytest.mark.parametrize("exit_code", [0, 1, None])
def test_remove_data_requires_zero_exit_and_always_removes_helper(
    monkeypatch: pytest.MonkeyPatch, exit_code: int | None
) -> None:
    helper = Container(attrs={"Id": "helper", "Name": "helper"})
    events: list[str] = []
    monkeypatch.setattr(helper, "wait", lambda: exit_code)
    monkeypatch.setattr(helper, "logs", lambda **_kwargs: iter([b"rm failed"]))
    monkeypatch.setattr(helper, "remove", lambda **_kwargs: events.append("removed"))
    client = SimpleNamespace(containers=SimpleNamespace(run=lambda *_args, **_kwargs: helper))

    if exit_code == 0:
        container.remove_data_directory(client, "image", "/data", "/data/workspace")  # type: ignore[arg-type]
    else:
        with pytest.raises(RuntimeError, match="rm failed"):
            container.remove_data_directory(client, "image", "/data", "/data/workspace")  # type: ignore[arg-type]
    assert events == ["removed"]


@pytest.mark.parametrize("event", [{"error": "pull failed"}, "invalid event"])
def test_pull_does_not_ignore_invalid_events(
    monkeypatch: pytest.MonkeyPatch, event: object
) -> None:
    closed: list[bool] = []
    pull_client = SimpleNamespace(
        images=SimpleNamespace(pull=lambda *_args, **_kwargs: iter([event])),
        close=lambda: closed.append(True),
    )
    client = SimpleNamespace(
        api=SimpleNamespace(base_url=SimpleNamespace(geturl=lambda: "unix:///socket"), version="1")
    )
    monkeypatch.setattr(container, "PodmanClient", lambda **_kwargs: pull_client)

    with pytest.raises((container.PodmanError, AttributeError)):
        container.pull_image(  # type: ignore[arg-type]
            client,
            "image",
            "linux/amd64",
            "never",
        )
    assert closed == [True]
