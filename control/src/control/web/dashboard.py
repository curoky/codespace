"""Project the control plane's latest inventory into the browser-facing Dashboard."""

from __future__ import annotations

from control.access import PortTunnel
from control.config import Config
from control.inventory import HostFailure, HostInventory, WorkspaceImageCheck
from control.resources import Resource
from control.runtime import Runtime
from control.workspaces import Workspace, editor_url


def _workspace_view(
    workspace: Workspace,
    image_check: WorkspaceImageCheck | None,
    tunnels: list[PortTunnel],
) -> dict[str, object]:
    latest_image_id = image_check.latest_image_id if image_check is not None else None
    return {
        **workspace.model_dump(exclude={"container_id", "image_id"}),
        "ssh_command": f"ssh {workspace.ssh_alias}",
        "trae_url": editor_url(workspace.ssh_alias, workspace.open_path),
        "trae_cn_url": editor_url(workspace.ssh_alias, workspace.open_path, scheme="trae-cn"),
        "vscode_url": editor_url(workspace.ssh_alias, workspace.open_path, scheme="vscode"),
        "tunnels": _tunnel_views(tunnels),
        "image_update": {
            "image": workspace.image,
            "current_image_id": workspace.image_id,
            "latest_image_id": latest_image_id,
            "checked_at": (image_check.checked_at.isoformat() if image_check is not None else None),
            "error": image_check.error if image_check is not None else None,
            "outdated": (
                workspace.status == "running"
                and latest_image_id is not None
                and workspace.image_id != latest_image_id
            ),
        },
    }


def _tunnel_views(tunnels: list[PortTunnel]) -> list[dict[str, object]]:
    return [
        {
            "target": tunnel.target,
            "protocol": "tcp",
            "host_ip": tunnel.publication.host_ip if tunnel.publication is not None else None,
            "published": tunnel.publication.published if tunnel.publication is not None else None,
            "local_port": tunnel.local_port,
            "error": tunnel.error,
        }
        for tunnel in tunnels
    ]


def _project_host(config: Config, project: str, host: str) -> dict[str, str | None]:
    container = config.resolved_project_container(project, host)
    return {"name": host, "platform": container.platform, "image": container.image}


def build(runtime: Runtime) -> dict[str, object]:
    config = runtime.config
    snapshot = runtime.inventory.snapshot()
    collected = snapshot.hosts
    inventories = [result for result in collected.values() if isinstance(result, HostInventory)]
    workspaces = [workspace for inventory in inventories for workspace in inventory.workspaces]
    services = {
        (service.host, service.service): service
        for inventory in inventories
        for service in inventory.services
    }
    image_checks = {
        (inventory.host, *key): check
        for inventory in inventories
        for key, check in inventory.image_checks.items()
    }
    tunnels = {
        (inventory.host, resource_id): ports
        for inventory in inventories
        for resource_id, ports in inventory.tunnels.items()
    }
    return {
        "refreshing": snapshot.refreshing,
        "hosts": [
            {
                "id": result.host,
                "status": (
                    "online"
                    if isinstance(result, HostInventory)
                    else result.status
                    if isinstance(result, HostFailure)
                    else "loading"
                ),
                "workspace_count": (
                    len(result.workspaces) if isinstance(result, HostInventory) else None
                ),
                "error": result.error if isinstance(result, HostFailure) else None,
            }
            for result in collected.values()
        ],
        "projects": [
            {
                "id": project_id,
                "hosts": [_project_host(config, project_id, host) for host in project.hosts],
                "source": project.source,
                "description": project.description,
                "open_path": project.resolved_open_path(),
                "tunnel_remote_ports": config.project_tunnel_remote_ports(project_id),
            }
            for project_id, project in config.projects.items()
        ],
        "workspaces": [
            _workspace_view(
                workspace,
                image_checks.get((workspace.host, workspace.image, workspace.platform)),
                tunnels.get((workspace.host, workspace.id), []),
            )
            for workspace in sorted(
                workspaces,
                key=lambda item: (item.project, item.workspace),
            )
        ],
        "services": [
            {
                "id": service_id,
                "hosts": [
                    {
                        "host": host_name,
                        "desired_image": config.resolved_service_container(
                            service_id, host_name
                        ).image,
                        "tunnels": _tunnel_views(
                            tunnels.get((host_name, Resource(host_name, service_id).id), [])
                        ),
                        "tunnel_remote_ports": service.tunnel_remote_ports,
                        "container": services.get((host_name, service_id)),
                    }
                    for host_name in service.hosts
                ],
            }
            for service_id, service in config.services.items()
        ],
        "operations": sorted(runtime.operations.list(), key=lambda item: item.kind == "service"),
        "tokens": runtime.workspaces.token_status(),
    }
