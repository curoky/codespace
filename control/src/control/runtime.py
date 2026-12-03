"""Composition root for the local control plane."""

from control import credentials
from control.access import Access
from control.config import Config
from control.host.runtime import HostRuntime
from control.host.transport import PodmanTransport
from control.inventory import Inventory
from control.operations import OperationStore
from control.services import ServiceLifecycle
from control.workspaces.lifecycle import WorkspaceLifecycle


class Runtime:
    def __init__(self, config: Config, *, transport: PodmanTransport | None = None) -> None:
        tokens = credentials.load_tokens()
        self.config = config
        if transport is None:
            fixed_ports = {
                port
                for project in config.projects.values()
                for port in project.tunnel_local_ports.values()
            }
            transport = PodmanTransport(config.hosts, fixed_ports=fixed_ports)
        self.hosts = HostRuntime(transport, config.hosts)
        self.operations = OperationStore()
        self.access = Access(self.hosts, config)
        self.inventory = Inventory(self.hosts, self.access)
        self.workspaces = WorkspaceLifecycle(
            self.hosts,
            forward_environment={
                name: host.forward_environment for name, host in config.hosts.items()
            },
            tokens=tokens,
        )
        self.services = ServiceLifecycle(self.hosts)
