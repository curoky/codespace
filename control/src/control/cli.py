"""Codespace command-line interface for humans, agents, and maintenance tasks."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import Annotated

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from control import credentials, lifecycle, maintenance, podman
from control.config import Config, Target, describe_error, load_config
from control.web.app import create_app

app = typer.Typer(add_completion=False, no_args_is_help=True)
workspace_app = typer.Typer(add_completion=False, no_args_is_help=True, help="Manage Workspaces.")
service_app = typer.Typer(add_completion=False, no_args_is_help=True, help="Manage Services.")
secrets_app = typer.Typer(add_completion=False, no_args_is_help=True, help="Manage Podman secrets.")
toolpack_app = typer.Typer(
    add_completion=False, no_args_is_help=True, help="Manage Toolpack volume."
)
prune_app = typer.Typer(add_completion=False, no_args_is_help=True, help="Prune unused resources.")

app.add_typer(workspace_app, name="workspace")
app.add_typer(service_app, name="service")
app.add_typer(secrets_app, name="secrets")
app.add_typer(toolpack_app, name="toolpack")
app.add_typer(prune_app, name="prune")


def _transport(config: Config) -> podman.HostTransport:
    return podman.HostTransport(config.hosts, fixed_ports=config.all_fixed_ports())


def _stage_printer(as_json: bool) -> lifecycle.Progress:
    if as_json:
        return lambda _msg: None
    err = Console(stderr=True)
    return lambda msg: err.print(f"• {msg}")


def _emit(payload: dict[str, object], *, as_json: bool, summary: str) -> None:
    if as_json:
        typer.echo(json.dumps(payload, separators=(",", ":")))
    else:
        Console().print(summary)


@app.command()
def serve() -> None:
    """Run the localhost-only Web dashboard and persistent SSH tunnel daemon."""
    uvicorn.run(create_app(), host="127.0.0.1", port=8003, workers=1)


@app.command()
def status(
    as_json: Annotated[bool, typer.Option("--json", help="Output machine-readable JSON.")] = False,
) -> None:
    """Inspect managed Workspaces and Services across all configured Hosts."""
    config = load_config()
    hosts = sorted(config.hosts)
    with closing(_transport(config)) as transport, ThreadPoolExecutor() as executor:

        def scan(host: str) -> tuple[str, str, str | None, list[podman.ContainerInfo]]:
            try:
                items = podman.list_containers(transport.client(host), host)
            except Exception as exc:
                return (host, "offline", describe_error(exc), [])
            return (host, "online", None, items)

        results = list(executor.map(scan, hosts))

    if as_json:
        payload = {
            "hosts": [
                {
                    "host": host,
                    "status": host_status,
                    "error": error,
                    "containers": [
                        {
                            "kind": item.kind,
                            "name": item.name,
                            "host": item.host,
                            "status": item.status,
                            "image": item.image,
                            "ip": item.ip,
                            "published_ports": [
                                {
                                    "target": p.target,
                                    "published": p.published,
                                    "host_ip": p.host_ip,
                                    "protocol": p.protocol,
                                }
                                for p in item.published_ports
                            ],
                            **(
                                {"ssh_alias": item.target.ssh_alias}
                                if item.kind == "workspace"
                                else {}
                            ),
                        }
                        for item in items
                    ],
                }
                for host, host_status, error, items in results
            ]
        }
        typer.echo(json.dumps(payload, separators=(",", ":")))
        return

    console = Console()
    table = Table("Host", "Kind", "Name", "Status", "IP", "Image")
    for host, host_status, error, items in results:
        if host_status != "online":
            table.add_row(host, "-", "-", f"[red]{host_status}[/red]", "-", error or "")
            continue
        if not items:
            table.add_row(host, "-", "-", "empty", "-", "-")
        for item in items:
            table.add_row(
                item.host,
                item.kind,
                item.name,
                item.status,
                item.ip or "-",
                item.image,
            )
    console.print(table)


@workspace_app.command("create")
def workspace_create(
    project: str,
    host: str,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Create a Workspace container for a configured Project and Host."""
    config = load_config()
    tokens = credentials.load_tokens(config.required_providers())
    with closing(_transport(config)) as transport:
        lifecycle.deploy_workspace(
            config, transport, tokens, project, host, mode="create", stage=_stage_printer(as_json)
        )
    target = Target("workspace", project, host)
    _emit(
        {"created": True, "id": target.id, "ssh_alias": target.ssh_alias},
        as_json=as_json,
        summary=f"Created {target.id} (ssh {target.ssh_alias})",
    )


@workspace_app.command("rebuild")
def workspace_rebuild(
    project: str,
    host: str,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Pull the latest image and rebuild an existing Workspace container."""
    config = load_config()
    tokens = credentials.load_tokens(config.required_providers())
    with closing(_transport(config)) as transport:
        lifecycle.deploy_workspace(
            config, transport, tokens, project, host, mode="rebuild", stage=_stage_printer(as_json)
        )
    target = Target("workspace", project, host)
    _emit(
        {"rebuilt": True, "id": target.id, "ssh_alias": target.ssh_alias},
        as_json=as_json,
        summary=f"Rebuilt {target.id} (ssh {target.ssh_alias})",
    )


@workspace_app.command("rm")
def workspace_rm(
    project: str,
    host: str,
    purge: Annotated[bool, typer.Option("--purge", help="Also delete Workspace data.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Remove a Workspace container and optionally purge its data directory."""
    config = load_config()
    tokens = credentials.load_tokens(config.required_providers())
    with closing(_transport(config)) as transport:
        lifecycle.remove_workspace(
            config, transport, tokens, project, host, purge=purge, stage=_stage_printer(as_json)
        )
    target = Target("workspace", project, host)
    _emit(
        {"deleted": True, "id": target.id, "data_removed": purge},
        as_json=as_json,
        summary=f"Removed {target.id}" + (" (data purged)" if purge else ""),
    )


@workspace_app.command("pair-t3")
def workspace_pair_t3(
    project: str,
    host: str,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Issue a short-lived T3 Code pairing code for a running Workspace."""
    config = load_config()
    with closing(_transport(config)) as transport:
        pairing = lifecycle.pair_t3(config, transport, project, host, ensure_forward=False)
    payload: dict[str, object] = {
        "credential": pairing.credential.get_secret_value(),
    }
    _emit(payload, as_json=as_json, summary=pairing.credential.get_secret_value())


@workspace_app.command("logs")
def workspace_logs(project: str, host: str) -> None:
    """Print recent container logs for a Workspace."""
    config = load_config()
    with closing(_transport(config)) as transport:
        typer.echo(
            lifecycle.read_logs(config, transport, Target("workspace", project, host)), nl=False
        )


@service_app.command("apply")
def service_apply(
    service: str,
    host: str,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Create or replace a Service container on one Host."""
    config = load_config()
    with closing(_transport(config)) as transport:
        lifecycle.apply_service(config, transport, service, host, stage=_stage_printer(as_json))
    target = Target("service", service, host)
    _emit({"applied": True, "id": target.id}, as_json=as_json, summary=f"Applied {target.id}")


@service_app.command("rm")
def service_rm(
    service: str,
    host: str,
    purge: Annotated[bool, typer.Option("--purge", help="Also delete Service data.")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Remove a Service container and optionally purge its data directory."""
    config = load_config()
    with closing(_transport(config)) as transport:
        removed = lifecycle.remove_service(
            config, transport, service, host, purge=purge, stage=_stage_printer(as_json)
        )
    target = Target("service", service, host)
    _emit(
        {"removed": removed, "id": target.id, "data_removed": purge},
        as_json=as_json,
        summary=f"Removed {target.id}" if removed else f"{target.id} was not deployed",
    )


@service_app.command("logs")
def service_logs(service: str, host: str) -> None:
    """Print recent container logs for a Service."""
    config = load_config()
    with closing(_transport(config)) as transport:
        typer.echo(
            lifecycle.read_logs(config, transport, Target("service", service, host)), nl=False
        )


@secrets_app.command("sync")
def secrets_sync(
    apply: Annotated[bool, typer.Option("--apply", help="Apply secret changes.")] = False,
) -> None:
    """Synchronize configured Podman secrets to every Host."""
    maintenance.sync_secrets(load_config(), apply=apply)


@toolpack_app.command("sync")
def toolpack_sync(
    apply: Annotated[bool, typer.Option("--apply", help="Apply Toolpack changes.")] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Refill even if already populated.")
    ] = False,
) -> None:
    """Create and fill the codespace-toolpack named volume on every Host."""
    maintenance.sync_toolpack(load_config(), apply=apply, force=force)


@prune_app.command("workspaces")
def prune_workspaces_cmd(
    apply: Annotated[bool, typer.Option("--apply", help="Delete unused Workspace data.")] = False,
) -> None:
    """Delete Workspace data without a matching managed container."""
    maintenance.prune_workspaces(load_config(), apply=apply)


@prune_app.command("deploy-keys")
def prune_deploy_keys_cmd(
    apply: Annotated[bool, typer.Option("--apply", help="Delete unused deploy keys.")] = False,
) -> None:
    """Delete GitHub/GitLab deploy keys unused by managed Workspaces."""
    maintenance.prune_deploy_keys(load_config(), apply=apply)
