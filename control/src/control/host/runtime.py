"""Shared container deployment primitives and Host-level reconciliation locks."""

from collections.abc import Callable, Collection
from threading import Lock

from podman import PodmanClient
from podman.domain.containers import Container

from control.host import container, host
from control.host.spec import ContainerSpec
from control.host.ssh import SSHRoute
from control.host.transport import PodmanTransport
from control.resources import Resource, ResourceNotFound


def require_container(client: PodmanClient, resource: Resource) -> Container:
    found = container.find_container(client, resource.container_name, labels=resource.labels)
    if found is None:
        raise ResourceNotFound(
            f"{resource.kind} container {resource.container_name!r} "
            f"not found on host {resource.host!r}"
        )
    return found


def prepare(
    client: PodmanClient,
    *,
    route: SSHRoute,
    spec: ContainerSpec,
    path: str,
    stage: Callable[[str], None],
) -> None:
    stage("checking networks and secrets")
    container.require_dependencies(client, spec)
    stage(f"pulling image {spec.image}")
    container.pull_image(client, spec.image, spec.platform, spec.pull_policy)
    stage("preparing data root")
    host.prepare_directories(route, list(dict.fromkeys([path, *spec.data_directories(path)])))


class HostRuntime:
    def __init__(self, transport: PodmanTransport, hosts: Collection[str]) -> None:
        self.transport = transport
        self.locks = {name: Lock() for name in hosts}

    def remove(self, resource: Resource, running: Container) -> None:
        container.remove_container(running)
        self.transport.close_forwards(resource.host, running.id)
