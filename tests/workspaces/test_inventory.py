"""Workspace inventory must use complete deployed metadata."""

# ruff: noqa: S104 - Podman publication fixtures; no sockets are opened.

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from codespace import workspaces as inventory
from codespace.config import Config


@pytest.fixture
def deployed(config: Config) -> SimpleNamespace:
    spec = config.workspace_spec("codespace", "home", "debug")
    return SimpleNamespace(
        id="container-id",
        name=spec.container_name,
        labels=spec.labels(),
        attrs={"State": "running", "ImageID": "sha256:current"},
    )


@pytest.mark.parametrize(
    ("label", "value", "error"),
    [
        ("codespace.open-path", None, KeyError),
        ("codespace.encrypted", "invalid", KeyError),
        ("codespace.open-path", "/workspace/../etc", ValidationError),
        ("codespace.source", '[{"type":"github"}]', ValidationError),
    ],
)
def test_inventory_rejects_incomplete_metadata(
    deployed: SimpleNamespace, label: str, value: str | None, error: type[Exception]
) -> None:
    if value is None:
        del deployed.labels[label]
    else:
        deployed.labels[label] = value
    with pytest.raises(error):
        inventory.read_workspace(deployed, "home")  # type: ignore[arg-type]


def test_inventory_rejects_name_mismatching_labels(deployed: SimpleNamespace) -> None:
    deployed.name = "space-other-debug"
    with pytest.raises(RuntimeError, match="expected name"):
        inventory.read_workspace(deployed, "home")  # type: ignore[arg-type]


@pytest.mark.parametrize("project", ["codespace", "scratch"])
def test_created_labels_round_trip_inventory(config: Config, project: str) -> None:
    spec = config.workspace_spec(project, "home", "debug")
    deployed = SimpleNamespace(
        id="container-id",
        name=spec.container_name,
        labels=spec.labels(),
        attrs={"State": {"Status": "running"}, "Image": "sha256:current"},
    )
    assert inventory.read_workspace(deployed, "home") == spec.to_workspace(  # type: ignore[arg-type]
        "container-id", "sha256:current", status="running"
    )


@pytest.mark.parametrize(
    "metadata",
    [
        {
            "Ports": [
                {"container_port": 9000, "protocol": "tcp"},
                {
                    "container_port": 8040,
                    "host_port": 49101,
                    "host_ip": "0.0.0.0",
                    "protocol": "tcp",
                    "range": 2,
                },
            ]
        },
        {
            "NetworkSettings": {
                "Ports": {
                    "9000/tcp": None,
                    "8040/tcp": [{"HostIp": "0.0.0.0", "HostPort": "49101"}],
                    "8041/tcp": [{"HostIp": "0.0.0.0", "HostPort": "49102"}],
                }
            }
        },
    ],
)
def test_inventory_reads_allocated_ports_from_list_and_inspect(
    deployed: SimpleNamespace, metadata: dict[str, object]
) -> None:
    deployed.attrs.update(metadata)
    actual = inventory.read_workspace(deployed, "home")  # type: ignore[arg-type]

    assert [(port.target, port.published) for port in actual.published_ports] == [
        (8040, 49101),
        (8041, 49102),
    ]
    assert all(port.host_ip == "0.0.0.0" for port in actual.published_ports)
