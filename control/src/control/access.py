"""Access to actual container logs, TCP endpoints, and T3 pairing."""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import SecretStr

from control import workspaces
from control.config import Config
from control.host import container, runtime
from control.host.runtime import HostRuntime
from control.host.spec import PublishedPort
from control.operations import Progress, describe_error
from control.resources import Resource, ResourceConflict, ResourceNotFound
from control.services import Service, read_service
from control.workspaces import (
    WORKSPACE_MANAGEMENT_PORTS,
    WORKSPACE_T3_PORT,
    Workspace,
    agent,
    read_workspace,
    ssh,
)


@dataclass(frozen=True, slots=True)
class T3Pairing:
    address: str
    port: int
    credential: SecretStr


@dataclass(frozen=True, slots=True)
class PortTunnel:
    target: int
    publication: PublishedPort | None
    local_port: int | None
    error: str | None


class Access:
    def __init__(self, hosts: HostRuntime, config: Config) -> None:
        self._hosts = hosts
        self._config = config

    def logs(self, resource: Resource) -> str:
        found = runtime.require_container(self._hosts.transport.client(resource.host), resource)
        return container.container_logs(found)

    def _forward(
        self,
        actual: Workspace | Service,
        target: int,
        publication: PublishedPort | None,
        host_workspaces: Sequence[Workspace] | None = None,
        *,
        workspace_address: str | None = None,
    ) -> int:
        transport = self._hosts.transport
        if publication is not None:
            local_port = (
                self._fixed_port(actual, publication, host_workspaces)
                if isinstance(actual, Workspace)
                else None
            )
            return transport.forward_published_port(
                actual.host, publication, connection_id=actual.container_id, local_port=local_port
            )
        if not isinstance(actual, Workspace) or workspace_address is None:
            raise RuntimeError("Unpublished ports require a Workspace SSH address")
        return transport.forward_tcp(
            actual.host,
            actual.ssh_alias,
            port=target,
            workspace_options=lambda route: ssh.connection_options(
                actual, route, workspace_address
            ),
            connection_id=actual.container_id,
        )

    def _fixed_port(
        self,
        actual: Workspace,
        publication: PublishedPort,
        host_workspaces: Sequence[Workspace] | None,
    ) -> int | None:
        project = self._config.projects.get(actual.project)
        key = f"{publication.published}@{actual.host}"
        if project is None or (local_port := project.tunnel_local_ports.get(key)) is None:
            return None

        if host_workspaces is None:
            client = self._hosts.transport.client(actual.host)
            host_workspaces = workspaces.list_workspaces(client, actual.host)
        others = (
            item
            for item in host_workspaces
            if item.container_id != actual.container_id
            and item.project == actual.project
            and item.status == "running"
        )
        if any(
            binding.protocol == "tcp"
            and binding.published == publication.published
            and (item is not actual or binding != publication)
            for item in (actual, *others)
            for binding in item.published_ports
        ):
            raise ResourceConflict(f"{key} matches multiple TCP publications in {actual.project!r}")
        return local_port

    def _endpoints(self, actual: Workspace | Service) -> list[tuple[int, PublishedPort | None]]:
        endpoints: list[tuple[int, PublishedPort | None]] = [
            (port.target, port) for port in actual.published_ports if port.protocol == "tcp"
        ]
        if isinstance(actual, Workspace) and actual.project in self._config.projects:
            published = {target for target, _ in endpoints}
            endpoints.extend(
                (target, None)
                for target in dict.fromkeys(
                    self._config.project_tunnel_remote_ports(actual.project)
                )
                if target not in WORKSPACE_MANAGEMENT_PORTS and target not in published
            )
        return endpoints

    def reconcile(
        self,
        actual: Workspace | Service,
        host_workspaces: Sequence[Workspace],
        *,
        published: bool,
    ) -> list[PortTunnel]:
        if actual.status != "running":
            return []
        endpoints = [
            (target, publication)
            for target, publication in self._endpoints(actual)
            if (publication is not None) == published
        ]
        workspace_address = None
        if endpoints and not published and isinstance(actual, Workspace):
            try:
                client = self._hosts.transport.client(actual.host)
                workspace_address = ssh.container_address(
                    client.containers.get(actual.container_id)
                )
            except Exception as exc:
                return [
                    PortTunnel(target, None, None, describe_error(exc)) for target, _ in endpoints
                ]
        tunnels = []
        for target, publication in endpoints:
            try:
                port = self._forward(
                    actual,
                    target,
                    publication,
                    host_workspaces,
                    workspace_address=workspace_address,
                )
            except Exception as exc:
                tunnels.append(PortTunnel(target, publication, None, describe_error(exc)))
            else:
                tunnels.append(PortTunnel(target, publication, port, None))
        return tunnels

    def open_tunnel(self, resource: Resource, port: int) -> int:
        with self._hosts.locks[resource.host]:
            found = runtime.require_container(self._hosts.transport.client(resource.host), resource)
            actual = (
                read_service(found, resource.host)
                if resource.project is None
                else read_workspace(found, resource.host)
            )
            if actual.status != "running":
                raise ResourceConflict(
                    f"{resource.kind} {actual.id!r} is not running ({actual.status})"
                )
            matches = [
                publication for target, publication in self._endpoints(actual) if target == port
            ]
            if not matches:
                raise ResourceNotFound(
                    f"{resource.kind} {actual.id!r} does not publish TCP port {port}"
                )
            if len(matches) != 1:
                raise ResourceConflict(
                    f"TCP port {port} has multiple publications; use a dashboard tunnel address"
                )
            publication = matches[0]
            address = ssh.container_address(found) if publication is None else None
            return self._forward(actual, port, publication, workspace_address=address)

    def pair_t3(self, resource: Resource, stage: Progress) -> T3Pairing:
        target = WORKSPACE_T3_PORT
        transport = self._hosts.transport
        with self._hosts.locks[resource.host]:
            stage("pairing T3 Code")
            running = runtime.require_container(transport.client(resource.host), resource)
            actual = read_workspace(running, resource.host)
            if actual.status != "running":
                raise ResourceConflict(f"workspace {actual.id!r} is not running")
            bindings = [
                port
                for port in actual.published_ports
                if port.protocol == "tcp" and port.target == target
            ]
            if len(bindings) != 1:
                raise ResourceConflict(f"T3 requires one TCP publication of port {target}")
            port = self._forward(actual, target, bindings[0])
            client = agent.connect(actual, transport, running)
            return T3Pairing("127.0.0.1", port, client.t3_pairing())
