"""Layer native Podman options and resolve resource mount paths at deployment."""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from pydantic import AfterValidator, ConfigDict, Field, StrictBool, StrictInt, with_config

RESOURCE_DATA_PLACEHOLDER = "${RESOURCE_DATA}"

type ContainerOptions = dict[str, Any]
type PullPolicy = Literal["always", "missing", "never"]
type NonBlank = Annotated[str, Field(pattern=r"\S")]


@with_config(ConfigDict(extra="allow"))
class MountOptions(TypedDict, extra_items=Any):
    type: Literal["bind", "tmpfs", "volume"]
    source: NonBlank
    target: NonBlank
    read_only: NotRequired[StrictBool]


def _validate_mount(mount: MountOptions) -> MountOptions:
    target = PurePosixPath(mount["target"])
    if not target.is_absolute() or ".." in target.parts:
        raise ValueError("mount target must be an absolute path without '..'")

    source = mount["source"]
    if mount["type"] == "volume":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", source):
            raise ValueError("volume source must be a Podman volume name")
        if mount.keys() - {"type", "source", "target", "read_only"}:
            raise ValueError("volume mounts support type, source, target, and read_only")
    elif mount["type"] == "bind":
        prefix = RESOURCE_DATA_PLACEHOLDER + "/"
        if source.startswith(prefix):
            relative = source.removeprefix(prefix)
            path = PurePosixPath(relative)
            if path.is_absolute() or ".." in path.parts or str(path) != relative:
                raise ValueError(f"paths below {RESOURCE_DATA_PLACEHOLDER} must be normalized")
        elif source != RESOURCE_DATA_PLACEHOLDER:
            path = PurePosixPath(source)
            if "$" in source or not path.is_absolute() or ".." in path.parts:
                raise ValueError(
                    f"bind source must be absolute or start with {RESOURCE_DATA_PLACEHOLDER}"
                )
    return mount


class SecretOptions(TypedDict):
    source: NonBlank
    target: NotRequired[NonBlank]
    uid: NotRequired[StrictInt]
    gid: NotRequired[StrictInt]
    mode: NotRequired[StrictInt]


@with_config(ConfigDict(extra="allow"))
class ContainerLayer(TypedDict, total=False, extra_items=Any):
    image: NonBlank
    pull_policy: PullPolicy
    environment: dict[str, str]
    mounts: list[Annotated[MountOptions, AfterValidator(_validate_mount)]]
    secrets: list[SecretOptions]
    network_mode: str
    networks: dict[NonBlank, dict[str, Any]]
    extra_hosts: dict[str, str]
    restart_policy: dict[str, str | StrictInt]
    ulimits: list[dict[str, str | StrictInt]]


def _validate_container_layer(options: ContainerLayer) -> ContainerLayer:
    keys = options.keys()
    if {"ports", "publish_all_ports"} & keys:
        raise ValueError("declare all published ports under the placement's hosts.<host>.ports")
    if {"name", "labels", "detach"} & keys:
        raise ValueError("container name, labels, and detach are managed by Control")
    if {"restart", "ipc", "pid", "uts", "cgroup", "network", "volumes"} & keys:
        raise ValueError(
            "use podman-py container keys and declare all mounts under container.mounts"
        )
    return options


type ContainerConfig = Annotated[ContainerLayer, AfterValidator(_validate_container_layer)]


def merge_container(*layers: Mapping[str, Any] | None) -> ContainerOptions:
    """Overlay options by key, environment by name, and mounts by source or target."""
    merged: ContainerOptions = {}
    for layer in layers:
        if layer is None:
            continue
        for key, value in layer.items():
            if value is None:
                continue
            if key == "environment":
                merged.setdefault("environment", {}).update(value)
            elif key == "mounts":
                entries = merged.setdefault("mounts", [])
                if not value:
                    entries.clear()
                for mount in value:
                    for index, entry in enumerate(entries):
                        if entry["target"] == mount["target"] or (
                            mount["type"] != "tmpfs"
                            and entry["type"] == mount["type"]
                            and entry["source"] == mount["source"]
                        ):
                            entries[index] = copy.deepcopy(mount)
                            break
                    else:
                        entries.append(copy.deepcopy(mount))
            else:
                merged[key] = copy.deepcopy(value)
    return merged


def container_secret_names(container: Mapping[str, Any]) -> list[str]:
    return [secret["source"] for secret in container.get("secrets", [])]


def resolve_container_run(
    container: Mapping[str, Any],
    data_path: str,
) -> tuple[str, PullPolicy, ContainerOptions, list[str]]:
    options: ContainerOptions = copy.deepcopy(dict(container))
    image = options.pop("image")
    pull_policy = options.pop("pull_policy", "missing")

    root = PurePosixPath(data_path)
    data_dirs = []
    mounts = []
    volumes = {}
    for mount in options.pop("mounts", []):
        source = mount["source"]
        if mount["type"] == "volume":
            volumes[source] = {
                "bind": mount["target"],
                "mode": "ro" if mount.get("read_only") else "rw",
            }
        else:
            if mount["type"] == "bind":
                if source.startswith(RESOURCE_DATA_PLACEHOLDER):
                    source = data_path + source.removeprefix(RESOURCE_DATA_PLACEHOLDER)
                    mount["source"] = source
                if PurePosixPath(source).is_relative_to(root):
                    data_dirs.append(source)
            mounts.append(mount)

    if mounts:
        options["mounts"] = mounts
    if volumes:
        options["volumes"] = volumes
    return image, pull_policy, options, list(dict.fromkeys(data_dirs))
