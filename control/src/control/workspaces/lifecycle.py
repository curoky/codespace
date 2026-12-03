"""Workspace creation, replacement, and removal."""

from collections.abc import Mapping
from typing import Literal

from loguru import logger
from podman import PodmanClient

from control.host import container, host, runtime
from control.host.runtime import HostRuntime
from control.operations import Progress, describe_error
from control.resources import Resource, ResourceConflict
from control.workspaces import (
    GitProvider,
    ProviderSource,
    RepoGitState,
    Source,
    Workspace,
    WorkspaceSpec,
    agent,
    list_workspaces,
    provider,
    read_workspace,
    ssh,
)
from control.workspaces.bootstrap import authorize_checkout, container_spec


def _check_inventory(client: PodmanClient, spec: WorkspaceSpec) -> None:
    for existing in list_workspaces(client, spec.host):
        if existing.project == spec.project and existing.workspace == spec.workspace:
            raise ResourceConflict(f"workspace {spec.id!r} already exists")
        if existing.container_name == spec.container_name:
            raise ResourceConflict(
                f"container name collision on host {spec.host!r}: "
                f"{spec.id!r} and {existing.id!r} both use {spec.container_name!r}"
            )
        if existing.ssh_host_port == spec.ssh_host_port:
            raise ResourceConflict(
                f"SSH forwarding port collision on host {spec.host!r}: "
                f"{spec.id!r} and {existing.id!r} both map to {spec.ssh_host_port}; "
                "choose a different workspace name"
            )


def check_rebuild(actual: Workspace, spec: WorkspaceSpec) -> None:
    if [source.model_dump(exclude={"args"}) for source in actual.source] != [
        source.model_dump(exclude={"args"}) for source in spec.source
    ]:
        raise ResourceConflict(
            f"workspace {actual.id!r} source changed; delete and recreate it instead"
        )
    if actual.encrypted != spec.encrypted:
        raise ResourceConflict(
            f"workspace {actual.id!r} encryption changed; delete and recreate it instead"
        )


class WorkspaceLifecycle:
    def __init__(
        self,
        hosts: HostRuntime,
        *,
        forward_environment: Mapping[str, list[str]],
        tokens: Mapping[GitProvider, str],
    ) -> None:
        self._hosts = hosts
        self._forward_environment = forward_environment
        self._tokens = tokens

    def token_status(self) -> dict[GitProvider, bool]:
        return {"github": "github" in self._tokens, "gitlab": "gitlab" in self._tokens}

    def provider_credentials(self, sources: list[Source]) -> list[tuple[ProviderSource, str]]:
        return [
            (source, self._tokens[source.type])
            for source in sources
            if isinstance(source, ProviderSource)
        ]

    def deploy(
        self, spec: WorkspaceSpec, stage: Progress, *, mode: Literal["create", "rebuild"]
    ) -> None:
        transport = self._hosts.transport
        if mode == "create":
            stage("checking inventory")
            credentials = self.provider_credentials(spec.source)
            client = transport.client(spec.host)
            route = transport.ssh_route(spec.host)
            _check_inventory(client, spec)
            previous = None
        else:
            stage("checking container")
            client = transport.client(spec.host)
            running = runtime.require_container(client, spec.resource)
            actual = read_workspace(running, spec.host)
            check_rebuild(actual, spec)
            credentials = self.provider_credentials(spec.source)
            route = transport.ssh_route(spec.host)
            previous = (running, actual)

        names = self._forward_environment[spec.host]
        forwarded: dict[str, str] = {}
        if names:
            stage("reading host environment")
            forwarded = host.read_environment(route, names)
        path = host.remote_data_paths(route).workspace(spec.project, spec.workspace)
        deployment = container_spec(spec, path, forwarded)
        if previous is not None:
            deployment = deployment.model_copy(update={"pull_policy": "always"})
        runtime.prepare(client, route=route, spec=deployment, path=path, stage=stage)

        stage("creating container" if previous is None else "replacing container")
        with self._hosts.locks[spec.host]:
            if previous is not None:
                self._hosts.remove(spec.resource, previous[0])
                ssh.remove_route(previous[1])
                stage("creating container")
            created = container.create_container(
                client, name=spec.container_name, spec=deployment, labels=spec.labels()
            )
        authorize_checkout(spec, created, transport, credentials, stage)

    def inspect_deletion(self, resource: Resource) -> RepoGitState:
        """Read repository state without starting or changing the Workspace."""
        transport = self._hosts.transport
        with self._hosts.locks[resource.host]:
            running = runtime.require_container(transport.client(resource.host), resource)
            actual = read_workspace(running, resource.host)
            if not actual.source:
                return RepoGitState(unpushed=False, uncommitted=False, detail=[])
            if actual.status != "running":
                raise ResourceConflict(
                    f"container {actual.id!r} is {actual.status}; "
                    "repository state cannot be inspected while it is not running"
                )
            return agent.connect(actual, transport, running).git_state()

    def remove(self, resource: Resource, *, purge: bool) -> None:
        transport = self._hosts.transport
        client = transport.client(resource.host)
        running = runtime.require_container(client, resource)
        actual = read_workspace(running, resource.host)
        self._revoke_keys(actual)
        if purge:
            data = host.remote_data_paths(transport.ssh_route(resource.host))
            running.stop(timeout=10, ignore=True)
            container.remove_data_directory(
                client,
                actual.image,
                data.workspaces,
                data.workspace(actual.project, actual.workspace),
                platform=None if actual.platform == "native" else actual.platform,
            )
        with self._hosts.locks[resource.host]:
            self._hosts.remove(resource, running)
            ssh.remove_route(actual)

    def _revoke_keys(self, actual: Workspace) -> None:
        for source, token in self.provider_credentials(actual.source):
            try:
                provider.revoke(source.type, token, source.repository, actual.id)
            except Exception as exc:
                logger.warning(
                    "failed to revoke deploy key for {} from {}:{}; "
                    "continuing Workspace removal because deleting the container "
                    "destroys its private key: {}",
                    actual.id,
                    source.type,
                    source.repository,
                    describe_error(exc),
                )
