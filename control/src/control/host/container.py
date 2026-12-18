"""Podman options, metadata, and container lifecycle primitives."""

from __future__ import annotations

import json
import posixpath
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import cast

from podman import PodmanClient
from podman.api.output_utils import demux_output
from podman.domain.containers import Container
from podman.errors import NotFound, PodmanError
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_fixed

from control.host.spec import ContainerSpec, ImagePlatform, PublishedPort, PullPolicy, SecretSpec

_READY_TIMEOUT = 30.0
_READY_INTERVAL = 0.25
_PULL_TIMEOUT = 15 * 60.0
_LOG_TAIL = 2000


def require_dependencies(client: PodmanClient, spec: ContainerSpec) -> None:
    for name in spec.networks:
        if not client.networks.exists(name):
            raise RuntimeError(f"Podman network {name!r} must be created on the Host")
    for secret in spec.secrets:
        require_secret(client, secret.source)


def podman_options(
    client: PodmanClient, spec: ContainerSpec, *, random_tcp_ports: Collection[int] = ()
) -> dict[str, object]:
    """Translate the resolved Compose service to podman-py create options."""
    bind_mounts = [
        {**volume.model_dump(), "source": volume.bind_source()}
        for volume in spec.volumes
        if volume.type == "bind"
    ]
    named_volumes = {
        volume.source: {
            "bind": volume.target,
            "mode": "ro" if volume.read_only else "rw",
        }
        for volume in spec.volumes
        if volume.type == "volume"
    }
    ports: dict[str, tuple[str, int]] = {
        f"{port.target}/{port.protocol}": (port.host_ip, port.published or 0) for port in spec.ports
    }
    for target in random_tcp_ports:
        ports.setdefault(f"{target}/tcp", ("127.0.0.1", 0))
    options: dict[str, object] = {
        "network_mode": spec.network_mode,
        "restart_policy": {"Name": spec.restart},
        "privileged": spec.privileged,
        "cap_add": spec.cap_add,
        "security_opt": spec.security_opt,
        "ulimits": [
            {"Name": resource, "Soft": limit.soft, "Hard": limit.hard}
            for resource, limit in spec.ulimits.items()
        ],
        "environment": spec.environment,
        "devices": spec.devices,
        "ports": ports,
        "mounts": bind_mounts,
        "volumes": named_volumes,
    }
    if spec.networks:
        options["networks"] = {name: {} for name in spec.networks}
    if spec.platform is not None:
        options["platform"] = spec.platform
    if spec.pids_limit is not None:
        options["pids_limit"] = spec.pids_limit
    if spec.shm_size is not None:
        options["shm_size"] = spec.shm_size
    if spec.ipc is not None:
        options["ipc_mode"] = spec.ipc
    secret_mounts = _resolve_secrets(client, spec.secrets)
    if secret_mounts:
        options["secrets"] = secret_mounts
    return options


def create_container(
    client: PodmanClient,
    *,
    name: str,
    spec: ContainerSpec,
    labels: Mapping[str, str],
    random_tcp_ports: Collection[int] = (),
) -> Container:
    """Create a detached container from one resolved Compose service."""
    options = {
        **podman_options(client, spec, random_tcp_ports=random_tcp_ports),
        "name": name,
        "labels": dict(labels),
    }
    # podman-py exposes additional create options through untyped **kwargs.
    created = client.containers.run(spec.image, detach=True, **options)  # type: ignore[arg-type]
    if not isinstance(created, Container):
        raise TypeError(f"expected Container, got {type(created)}")
    wait_running(created)
    return created


def _resolve_secrets(
    client: PodmanClient,
    secrets: Sequence[SecretSpec],
) -> list[dict[str, object]]:
    mounts: list[dict[str, object]] = []
    for secret in secrets:
        require_secret(client, secret.source)
        mount: dict[str, object] = {
            "source": secret.source,
            "uid": int(secret.uid) if secret.uid is not None else 0,
            "gid": int(secret.gid) if secret.gid is not None else 0,
            "mode": secret.mode,
        }
        if secret.target is not None:
            mount["target"] = secret.target
        mounts.append(mount)
    return mounts


def require_secret(client: PodmanClient, name: str) -> None:
    if not client.secrets.exists(name):
        raise RuntimeError(
            f"Podman secret {name!r} is not registered on the host; "
            "run `codespace secrets sync --apply` first"
        )


def pull_image(
    client: PodmanClient,
    image: str,
    platform: ImagePlatform | None,
    policy: PullPolicy = "always",
) -> None:
    """Pull an image while surfacing errors from the streaming API."""
    pull_client = PodmanClient(
        base_url=client.api.base_url.geturl(),
        version=client.api.version,
        timeout=_PULL_TIMEOUT,
    )
    try:
        events = cast(
            "Iterator[dict[str, str]]",
            pull_client.images.pull(
                image, stream=True, decode=True, policy=policy, platform=platform
            ),
        )
        for event in events:
            error = event.get("error")
            if error:
                raise PodmanError(f"failed to pull {image}: {error}")
    finally:
        pull_client.close()  # type: ignore[no-untyped-call]


def remove_data_directory(
    client: PodmanClient,
    image: str,
    data_root: str,
    target: str,
    *,
    platform: ImagePlatform | None = None,
) -> None:
    """Remove one directory strictly below a managed data root."""
    normalized_root = posixpath.normpath(data_root)
    normalized_target = posixpath.normpath(target)
    if (
        not normalized_root.startswith("/")
        or not normalized_target.startswith("/")
        or posixpath.commonpath((normalized_root, normalized_target)) != normalized_root
        or normalized_target == normalized_root
    ):
        raise RuntimeError(f"refusing to remove {target!r} outside root {data_root!r}")
    helper = client.containers.run(
        image,
        name=None,
        entrypoint=["/bin/rm"],
        command=["-rf", "--", normalized_target],
        detach=True,
        platform=platform,
        user="0",
        security_opt=["disable"],
        mounts=[{"type": "bind", "source": normalized_root, "target": normalized_root}],
    )
    if not isinstance(helper, Container):
        raise RuntimeError("expected a detached directory-removal container")
    try:
        exit_code = helper.wait()
        if exit_code != 0:
            detail = container_logs(helper).strip()
            raise RuntimeError(f"failed to remove {target!r} ({exit_code}): {detail}")
    finally:
        helper.remove(force=True)


def remove_container(container: Container) -> None:
    # An explicit stop timeout makes podman-py shorten the HTTP request timeout.
    container.stop(ignore=True)
    container.remove(force=True)


def exec_stdout(container: Container, command: list[str], *, user: str) -> bytes:
    """Run a command against the inspected container ID over the managed Podman connection."""
    # podman-py's Container.exec_run addresses the reusable container name.
    api = container.client
    if api is None:
        raise RuntimeError(f"container {container.id!r} has no Podman API connection")
    response = api.post(
        f"/containers/{container.id}/exec",
        data=json.dumps({"Cmd": command, "User": user, "AttachStdout": True}),
    )
    response.raise_for_status()
    exec_id = response.json()["Id"]
    output = api.post(f"/exec/{exec_id}/start", data=json.dumps({"Detach": False, "Tty": False}))
    output.raise_for_status()
    status = api.get(f"/exec/{exec_id}/json")
    status.raise_for_status()
    if status.json()["ExitCode"] != 0:
        raise RuntimeError(f"{command[0]} failed in container {container.id!r}")
    stdout, _ = demux_output(output.content)  # type: ignore[no-untyped-call]
    return cast("bytes | None", stdout) or b""


def find_container(
    client: PodmanClient, name: str, *, labels: Mapping[str, str]
) -> Container | None:
    """Look up a deterministic name and verify ownership before any operation."""
    try:
        found = client.containers.get(name)
    except NotFound:
        return None
    if any(found.labels.get(key) != value for key, value in labels.items()):
        raise RuntimeError(f"container {name!r} exists without the required labels")
    return found


def container_status(container: Container) -> str:
    # Libpod list returns State as a string; inspect returns State.Status.
    state = container.attrs["State"]
    return cast("str", state if isinstance(state, str) else state["Status"])


def container_image_id(container: Container) -> str:
    # Libpod list returns ImageID; inspect returns the same value as Image.
    value = container.attrs.get("ImageID", container.attrs.get("Image"))
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"container {container.id!r} has no image ID")
    return value


def local_image_id(client: PodmanClient, image: str) -> str:
    value = client.images.get(image).id
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"image {image!r} has no local image ID")
    return value


def container_logs(container: Container) -> str:
    result = container.logs(
        stdout=True,
        stderr=True,
        stream=False,
        timestamps=True,
        tail=_LOG_TAIL,
    )
    raw = b"".join(cast("Iterator[bytes]", result))
    return raw.decode("utf-8", "replace")


def published_ports(container: Container) -> list[PublishedPort]:
    """Read actual bindings from Libpod list or inspect, including port ranges."""
    ports: list[PublishedPort] = []
    if "NetworkSettings" in container.attrs:
        for destination, bindings in (
            container.attrs["NetworkSettings"].get("Ports") or {}
        ).items():
            target, protocol = destination.split("/")
            for binding in bindings or []:
                ports.append(
                    PublishedPort(
                        target=int(target),
                        protocol=protocol,
                        host_ip=binding["HostIp"],
                        published=int(binding["HostPort"]),
                    )
                )
    else:
        for binding in container.attrs.get("Ports") or []:
            # List responses also contain exposed ports without a Host publication.
            if not binding.get("host_port"):
                continue
            for offset in range(binding.get("range", 1)):
                ports.append(
                    PublishedPort(
                        target=binding["container_port"] + offset,
                        protocol=binding["protocol"],
                        host_ip=binding["host_ip"],
                        published=binding["host_port"] + offset,
                    )
                )
    return sorted(
        ports, key=lambda port: (port.target, port.protocol, port.host_ip, port.published)
    )


class _ContainerNotRunning(Exception):
    pass


def wait_running(container: Container) -> None:
    try:
        _reload_until_running(container)
    except _ContainerNotRunning:
        container.reload()
        state = container.attrs["State"]
        details = [f"status={container.status}"]
        if isinstance(state, dict):
            exit_code = state.get("ExitCode")
            if exit_code is not None:
                details.append(f"exit_code={exit_code}")
            if state.get("OOMKilled"):
                details.append("oom_killed=true")
            if error := state.get("Error"):
                details.append(f"error={error}")
        logs = container_logs(container).strip()
        suffix = f": {logs}" if logs else ""
        raise RuntimeError(
            f"container {container.name} did not reach running state ({', '.join(details)}){suffix}"
        ) from None


@retry(
    retry=retry_if_exception_type(_ContainerNotRunning),
    stop=stop_after_delay(_READY_TIMEOUT),
    wait=wait_fixed(_READY_INTERVAL),
    reraise=True,
)
def _reload_until_running(container: Container) -> None:
    container.reload()
    if container.status != "running":
        raise _ContainerNotRunning(f"container {container.name} did not reach running state")
