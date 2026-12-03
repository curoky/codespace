"""Service specifications, inventory, and replacement lifecycle."""

from __future__ import annotations

from podman import PodmanClient
from podman.domain.containers import Container
from pydantic import BaseModel, ConfigDict, Field

from control.host import container, host, runtime
from control.host.container import container_status, published_ports
from control.host.runtime import HostRuntime
from control.host.spec import ContainerSpec, PublishedPort
from control.operations import Progress
from control.resources import LABEL_IMAGE, LABEL_KIND, HostId, Resource, ResourceId

LABEL_SERVICE = "codespace.service"


class ServiceMetadata(BaseModel):
    """Service identity and metadata shared by desired and deployed state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: ResourceId
    host: HostId

    @property
    def resource(self) -> Resource:
        return Resource(self.host, self.service)

    @property
    def id(self) -> str:
        return self.resource.id


class ServiceSpec(ServiceMetadata):
    """Resolved Service placement on one Host."""

    container: ContainerSpec
    tunnel_remote_ports: list[int]

    @property
    def image(self) -> str:
        return self.container.image

    def labels(self) -> dict[str, str]:
        return {**self.resource.labels, LABEL_IMAGE: self.image}


class Service(ServiceMetadata):
    """One actual Service container read from Podman labels."""

    image: str
    container_id: str
    status: str
    published_ports: list[PublishedPort] = Field(default_factory=list)


def list_services(client: PodmanClient, host: str) -> list[Service]:
    return sorted(
        (
            read_service(container, host)
            for container in client.containers.list(
                all=True, filters={"label": f"{LABEL_KIND}=service"}
            )
        ),
        key=lambda item: item.service,
    )


def read_service(container: Container, host: str) -> Service:
    return Service(
        service=container.labels[LABEL_SERVICE],
        host=host,
        image=container.labels[LABEL_IMAGE],
        container_id=container.id,
        status=container_status(container),
        published_ports=published_ports(container),
    )


class ServiceLifecycle:
    def __init__(self, hosts: HostRuntime) -> None:
        self._hosts = hosts

    def apply(self, spec: ServiceSpec, stage: Progress) -> None:
        stage("checking inventory")
        resource = spec.resource
        transport = self._hosts.transport
        client = transport.client(spec.host)
        route = transport.ssh_route(spec.host)
        previous = container.find_container(client, resource.container_name, labels=resource.labels)
        path = host.remote_data_paths(route).service(spec.service)
        deployment = spec.container.resolve_data_path(path)
        runtime.prepare(client, route=route, spec=deployment, path=path, stage=stage)

        stage("replacing container")
        with self._hosts.locks[spec.host]:
            if previous is not None:
                self._hosts.remove(resource, previous)
            stage("creating container")
            container.create_container(
                client,
                name=resource.container_name,
                spec=deployment,
                labels=spec.labels(),
                random_tcp_ports=spec.tunnel_remote_ports,
            )

    def remove(self, spec: ServiceSpec, *, purge: bool) -> bool:
        resource = spec.resource
        transport = self._hosts.transport
        client = transport.client(spec.host)
        running = container.find_container(client, resource.container_name, labels=resource.labels)
        if running is not None:
            with self._hosts.locks[spec.host]:
                self._hosts.remove(resource, running)
        if purge:
            data = host.remote_data_paths(transport.ssh_route(spec.host))
            container.remove_data_directory(
                client, spec.image, data.services, data.service(spec.service)
            )
        return running is not None
