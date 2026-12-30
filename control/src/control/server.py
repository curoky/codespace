"""HTTP API and static Dashboard delivery."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, FastAPI, Request, Response
from fastapi import Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from control import containers, deploy, ssh_files
from control.config.ports import DataTunnel
from control.config.schema import (
    WEB_PORT,
    WORKSPACE_SSH_PORT,
    Config,
    HostId,
    ResourceId,
    ResourceKind,
    Target,
    load_config,
)
from control.errors import ResourceConflict, ResourceNotFound, TransportError, describe_error
from control.operations import Operation, Progress, Runtime

LISTEN_ADDRESS = "0.0.0.0"  # noqa: S104 - the container runtime forwards access from the Mac
WEB_DIR = Path(__file__).with_name("web")


def dashboard_layout(config: Config) -> dict[str, object]:
    projects = [
        {
            "id": name,
            "description": project.description,
            "sources": [
                s.url if s.type == "git" else f"{s.type}:{s.repository}" for s in project.source
            ],
            "hosts": list(project.hosts),
        }
        for name, project in config.projects.items()
    ]
    services = [
        {"id": name, "hosts": list(service.hosts)} for name, service in config.services.items()
    ]
    return {"hosts": sorted(config.hosts), "projects": projects, "services": services}


def host_status(runtime: Runtime, host: str) -> dict[str, object]:
    connection = runtime.hosts.get(host)
    if connection is None:
        raise ResourceNotFound(f"unknown host: {host}")
    config = runtime.config
    operations = {op.id: op for op in runtime.operations.for_host(host)}
    placements = {
        target: placement for target, placement in config.placements.items() if target.host == host
    }
    names = {target.container_name for target in placements}
    tunnel_status: dict[DataTunnel, bool] = {}
    try:
        inventory = {
            info.target: info
            for info in containers.list_containers(connection.client, host, names=names)
        }
    except TransportError as exc:
        inventory = {}
        status, error = "offline", runtime.operations.redact(str(exc))
    else:
        tunnel_status = {
            tunnel: connection.data_tunnel_online(tunnel) for tunnel in config.data_forwards[host]
        }
        status = "online"
        error = None
        if host in runtime.failed_ssh_routes:
            error = "Workspace SSH jump configuration is invalid"
        elif not all(tunnel_status.values()):
            error = "TCP forwarding connection is unavailable"

    rows: dict[ResourceKind, dict[str, dict[str, object]]] = {"workspace": {}, "service": {}}
    for target, placement in placements.items():
        info = inventory.get(target)
        published_ports = info.published_ports if info else []
        active = info is not None and info.status == "running"
        endpoints = [
            {
                "target": port,
                "address": entry.address,
                "port": entry.port,
                "published": entry.publication.published,
                "host_ip": entry.publication.host_ip,
                "ready": active
                and entry.matches(published_ports)
                and (not entry.proxy_jump or host not in runtime.failed_ssh_routes)
                and (entry.tunnel is None or tunnel_status.get(entry.tunnel, False)),
            }
            for port, entry in placement.endpoints.items()
        ]
        row: dict[str, object] = {
            "desired_image": config.container_image(target),
            "image": info.image if info else None,
            "status": info.status if info else None,
            "published_ports": published_ports,
            "operation": operations.get(target.id),
            "endpoints": endpoints,
        }
        if target.kind == "workspace":
            alias = target.ssh_alias
            open_path = quote(config.projects[target.name].resolved_open_path(), safe="/")
            row["ssh_command"] = f"ssh {alias}"
            row["vscode_url"] = f"vscode://vscode-remote/ssh-remote+{quote(alias)}{open_path}"
            row["ssh_ready"] = (
                info is not None
                and any(
                    entry["target"] == WORKSPACE_SSH_PORT and entry["ready"] for entry in endpoints
                )
                and ssh_files.enrolled(target, info.container_id)
            )
        rows[target.kind][target.name] = row
    return {
        "host": host,
        "status": status,
        "error": error,
        "container_count": len(inventory),
        "busy": any(op.status != "failed" for op in operations.values()),
        "placements": rows,
    }


IdPath = Annotated[ResourceId, ApiPath()]
HostPath = Annotated[HostId, ApiPath()]


def create_router(runtime: Runtime) -> APIRouter:
    api = APIRouter(prefix="/api")
    config = runtime.config
    operations = runtime.operations
    layout = dashboard_layout(config)

    def enqueue(
        target: Target, background: BackgroundTasks, action: Callable[[Progress], None]
    ) -> Operation:
        operation = operations.reserve(target)

        def execute() -> None:
            with operations.run(target) as stage:
                action(stage)

        background.add_task(execute)
        return operation

    def run_now[Result](target: Target, action: Callable[[Progress], Result]) -> Result:
        operations.reserve(target)
        with operations.run(target, reraise=True) as stage:
            return action(stage)

    def read_logs(target: Target, response: Response) -> dict[str, str]:
        response.headers["Cache-Control"] = "no-store"
        return {"logs": operations.redact(deploy.read_logs(runtime.hosts[target.host], target))}

    def remove(target: Target) -> dict[str, bool]:
        removed = run_now(
            target,
            lambda stage: deploy.remove_target(
                config, runtime.hosts[target.host], runtime.tokens, target, stage=stage
            ),
        )
        return {"removed": removed}

    @api.get("/dashboard")
    def dashboard(response: Response) -> dict[str, object]:
        response.headers["Cache-Control"] = "no-store"
        return layout

    @api.get("/hosts/{host}")
    def get_host(host: HostPath, response: Response) -> dict[str, object]:
        response.headers["Cache-Control"] = "no-store"
        return host_status(runtime, host)

    def _deploy_workspace(
        project: str,
        host: str,
        *,
        mode: Literal["create", "rebuild"],
        background: BackgroundTasks,
    ) -> Operation:
        target = config.require_target("workspace", project, host)
        return enqueue(
            target,
            background,
            lambda stage: deploy.deploy_workspace(
                config, runtime.hosts[host], runtime.tokens, target, mode=mode, stage=stage
            ),
        )

    @api.post("/workspaces/{project}/{host}/create", status_code=202)
    def create_workspace(project: IdPath, host: HostPath, background: BackgroundTasks) -> Operation:
        return _deploy_workspace(project, host, mode="create", background=background)

    @api.post("/workspaces/{project}/{host}/rebuild", status_code=202)
    def rebuild_workspace(
        project: IdPath, host: HostPath, background: BackgroundTasks
    ) -> Operation:
        return _deploy_workspace(project, host, mode="rebuild", background=background)

    @api.delete("/workspaces/{project}/{host}")
    def delete_workspace(project: IdPath, host: HostPath) -> dict[str, bool]:
        return remove(config.require_target("workspace", project, host))

    @api.get("/workspaces/{project}/{host}/logs")
    def workspace_logs(project: IdPath, host: HostPath, response: Response) -> dict[str, str]:
        return read_logs(config.require_target("workspace", project, host), response)

    @api.post("/workspaces/{project}/{host}/pair-t3")
    def pair_t3(request: Request, project: IdPath, host: HostPath) -> JSONResponse:
        if "origin" not in request.headers:
            raise StarletteHTTPException(403, "T3 pairing requires a same-origin request")
        target = config.require_target("workspace", project, host)
        pairing = run_now(
            target,
            lambda stage: deploy.pair_t3(config, runtime.hosts[host], target, stage=stage),
        )
        return JSONResponse(
            {
                "address": pairing.address,
                "port": pairing.port,
                "credential": pairing.credential.get_secret_value(),
            },
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @api.delete("/workspaces/{project}/{host}/operation")
    def dismiss_workspace_operation(project: IdPath, host: HostPath) -> dict[str, bool]:
        target = config.require_target("workspace", project, host)
        return {"dismissed": operations.dismiss_failed(target)}

    @api.post("/services/{service}/{host}/apply", status_code=202)
    def apply_service(service: IdPath, host: HostPath, background: BackgroundTasks) -> Operation:
        target = config.require_target("service", service, host)
        return enqueue(
            target,
            background,
            lambda stage: deploy.apply_service(config, runtime.hosts[host], target, stage=stage),
        )

    @api.delete("/services/{service}/{host}")
    def remove_service(service: IdPath, host: HostPath) -> dict[str, bool]:
        return remove(config.require_target("service", service, host))

    @api.get("/services/{service}/{host}/logs")
    def service_logs(service: IdPath, host: HostPath, response: Response) -> dict[str, str]:
        return read_logs(config.require_target("service", service, host), response)

    @api.delete("/services/{service}/{host}/operation")
    def dismiss_service_operation(service: IdPath, host: HostPath) -> dict[str, bool]:
        target = config.require_target("service", service, host)
        return {"dismissed": operations.dismiss_failed(target)}

    return api


class _NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _error(request: Request, exc: Exception) -> JSONResponse:
    match exc:
        case ResourceNotFound():
            status, detail = 404, str(exc)
        case TransportError():
            status, detail = 503, str(exc)
        case ResourceConflict():
            status, detail = 409, str(exc)
        case StarletteHTTPException():
            status, detail = exc.status_code, str(exc.detail)
        case RequestValidationError():
            status = 422
            detail = "; ".join(
                f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
                for item in exc.errors()
            )
        case _:
            status, detail = 500, describe_error(exc)
    return JSONResponse(
        status_code=status, content={"error": request.app.state.runtime.operations.redact(detail)}
    )


def create_app(*, runtime: Runtime | None = None) -> FastAPI:
    runtime = runtime if runtime is not None else Runtime(load_config())
    dashboard_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    async def index() -> HTMLResponse:
        return HTMLResponse(dashboard_html, headers={"Cache-Control": "no-cache"})

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        with runtime.running():
            yield

    app = FastAPI(
        title="codespace", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    @app.middleware("http")
    async def local_only(request: Request, call_next: Callable) -> Response:
        origin = request.headers.get("origin")
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"} or (
            request.method not in {"GET", "HEAD"}
            and (
                request.headers.get("sec-fetch-site") == "cross-site"
                or (origin is not None and origin != str(request.base_url).rstrip("/"))
            )
        ):
            return JSONResponse({"error": "local same-origin request required"}, status_code=403)
        try:
            return await call_next(request)
        except Exception as exc:
            # Keep backend exceptions out of the ASGI server traceback and access logs.
            return _error(request, exc)

    app.state.runtime = runtime
    app.mount("/static", _NoCacheStaticFiles(directory=WEB_DIR), name="static")
    for error_type in (
        StarletteHTTPException,
        RequestValidationError,
    ):
        app.add_exception_handler(error_type, _error)
    app.add_api_route("/", index, methods=["GET"])
    app.include_router(create_router(runtime))
    return app


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(), host=LISTEN_ADDRESS, port=WEB_PORT, workers=1, proxy_headers=False)


if __name__ == "__main__":
    main()
