"""Local HTTP server, API routes, and Dashboard JSON projection."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from anyio import CapacityLimiter, create_task_group, sleep, to_thread
from anyio.abc import TaskGroup
from fastapi import APIRouter, BackgroundTasks, FastAPI, Query, Request
from fastapi import Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from control import lifecycle
from control.config import (
    HostId,
    ResourceConflict,
    ResourceId,
    ResourceNotFound,
    Target,
    describe_error,
    load_config,
)
from control.runtime import (
    HostFailure,
    HostInventory,
    Operation,
    Progress,
    Runtime,
    TunnelInfo,
)

STATIC_DIR = Path(__file__).parent / "static"

IdPath = Annotated[ResourceId, ApiPath()]
HostPath = Annotated[HostId, ApiPath()]


class _NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _error(_request: Request, exc: Exception) -> JSONResponse:
    match exc:
        case ResourceNotFound():
            status, detail = 404, str(exc)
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
    return JSONResponse(status_code=status, content={"error": detail})


def _tunnel_views(tunnels: list[TunnelInfo]) -> list[dict[str, object]]:
    return [
        {
            "target": tunnel.target_port,
            "local_port": tunnel.local_port,
            "host_ip": tunnel.publication.host_ip if tunnel.publication is not None else None,
            "published": tunnel.publication.published if tunnel.publication is not None else None,
            "error": tunnel.error,
        }
        for tunnel in tunnels
    ]


def build_dashboard(runtime: Runtime) -> dict[str, object]:
    config = runtime.config
    snapshot = runtime.inventory.snapshot()
    inventories = [state for state in snapshot.hosts.values() if isinstance(state, HostInventory)]
    containers = {
        (info.kind, info.name, info.host): info for inv in inventories for info in inv.containers
    }
    tunnels = {
        (inv.host, target_id): items
        for inv in inventories
        for target_id, items in inv.tunnels.items()
    }
    operations = {op.id: op for op in runtime.operations.list()}

    hosts = [
        {
            "id": state.host,
            "status": (
                "online"
                if isinstance(state, HostInventory)
                else state.status
                if isinstance(state, HostFailure)
                else "loading"
            ),
            "container_count": (
                len(state.containers) if isinstance(state, HostInventory) else None
            ),
            "error": state.error if isinstance(state, HostFailure) else None,
        }
        for state in snapshot.hosts.values()
    ]

    projects = []
    for project_id, project in config.projects.items():
        open_path = quote(project.resolved_open_path(), safe="/")
        placements = []
        for host in project.hosts:
            target = Target("workspace", project_id, host)
            info = containers.get(("workspace", project_id, host))
            alias = quote(target.ssh_alias, safe="")
            placements.append(
                {
                    "host": host,
                    "desired_image": config.container_image(target),
                    "status": info.status if info is not None else None,
                    "image": info.image if info is not None else None,
                    "published_ports": (
                        [
                            {
                                "target": p.target,
                                "published": p.published,
                                "host_ip": p.host_ip,
                                "protocol": p.protocol,
                            }
                            for p in info.published_ports
                        ]
                        if info is not None
                        else []
                    ),
                    "ssh_command": f"ssh {target.ssh_alias}",
                    "vscode_url": f"vscode://vscode-remote/ssh-remote+{alias}{open_path}",
                    "tunnels": _tunnel_views(tunnels.get((host, target.id), [])),
                    "operation": (
                        operations[target.id].model_dump() if target.id in operations else None
                    ),
                }
            )
        projects.append(
            {
                "id": project_id,
                "description": project.description,
                "sources": [
                    source.url if source.type == "git" else f"{source.type}:{source.repository}"
                    for source in project.source
                ],
                "hosts": placements,
            }
        )

    services = []
    for service_id, service in config.services.items():
        placements = []
        for host in service.hosts:
            target = Target("service", service_id, host)
            info = containers.get(("service", service_id, host))
            placements.append(
                {
                    "host": host,
                    "desired_image": config.container_image(target),
                    "status": info.status if info is not None else None,
                    "image": info.image if info is not None else None,
                    "published_ports": (
                        [
                            {
                                "target": p.target,
                                "published": p.published,
                                "host_ip": p.host_ip,
                                "protocol": p.protocol,
                            }
                            for p in info.published_ports
                        ]
                        if info is not None
                        else []
                    ),
                    "tunnels": _tunnel_views(tunnels.get((host, target.id), [])),
                    "operation": (
                        operations[target.id].model_dump() if target.id in operations else None
                    ),
                }
            )
        services.append({"id": service_id, "hosts": placements})

    return {
        "refreshing": snapshot.refreshing,
        "busy": any(op.status in {"queued", "running"} for op in operations.values()),
        "hosts": hosts,
        "projects": projects,
        "services": services,
    }


def _create_router(runtime: Runtime, refresh: Callable[[str | None], None]) -> APIRouter:
    api = APIRouter(prefix="/api")
    config = runtime.config
    operations = runtime.operations

    async def after_change[Result](host: str, action: Callable[[], Result]) -> Result:
        try:
            return await run_in_threadpool(action)
        finally:
            refresh(host)

    def enqueue(
        target: Target, background: BackgroundTasks, action: Callable[[Progress], None]
    ) -> Operation:
        operation = operations.reserve(target)

        def execute() -> None:
            with operations.run(target) as stage:
                action(stage)

        background.add_task(after_change, target.host, execute)
        return operation

    def run_now[Result](target: Target, action: Callable[[Progress], Result]) -> Result:
        operations.reserve(target)
        with operations.run(target, reraise=True) as stage:
            return action(stage)

    def read_logs(target: Target, response: Response) -> dict[str, str]:
        response.headers["Cache-Control"] = "no-store"
        return {"logs": lifecycle.read_logs(config, runtime.transport, target)}

    @api.get("/dashboard")
    async def dashboard(response: Response) -> dict[str, object]:
        response.headers["Cache-Control"] = "no-store"
        return build_dashboard(runtime)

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
            lambda stage: lifecycle.deploy_workspace(
                config, runtime.transport, runtime.tokens, project, host, mode=mode, stage=stage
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
    async def delete_workspace(
        project: IdPath,
        host: HostPath,
        purge: Annotated[bool, Query()] = False,
    ) -> dict[str, bool]:
        target = config.require_target("workspace", project, host)

        def execute() -> None:
            run_now(
                target,
                lambda stage: lifecycle.remove_workspace(
                    config,
                    runtime.transport,
                    runtime.tokens,
                    project,
                    host,
                    purge=purge,
                    stage=stage,
                ),
            )

        await after_change(host, execute)
        return {"deleted": True, "data_removed": purge}

    @api.get("/workspaces/{project}/{host}/logs")
    def workspace_logs(project: IdPath, host: HostPath, response: Response) -> dict[str, str]:
        return read_logs(Target("workspace", project, host), response)

    @api.post("/workspaces/{project}/{host}/pair-t3")
    def pair_t3(request: Request, project: IdPath, host: HostPath) -> JSONResponse:
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"} or request.headers.get(
            "origin"
        ) != str(request.base_url).rstrip("/"):
            raise StarletteHTTPException(403, "T3 pairing requires a same-origin request")
        target = config.require_target("workspace", project, host)
        pairing = run_now(
            target,
            lambda stage: lifecycle.pair_t3(config, runtime.transport, project, host, stage=stage),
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
            lambda stage: lifecycle.apply_service(
                config, runtime.transport, service, host, stage=stage
            ),
        )

    @api.delete("/services/{service}/{host}")
    async def remove_service(
        service: IdPath,
        host: HostPath,
        purge: Annotated[bool, Query()] = False,
    ) -> dict[str, bool]:
        target = config.require_target("service", service, host)

        def execute() -> bool:
            return run_now(
                target,
                lambda stage: lifecycle.remove_service(
                    config, runtime.transport, service, host, purge=purge, stage=stage
                ),
            )

        removed = await after_change(host, execute)
        return {"removed": removed, "data_removed": purge}

    @api.get("/services/{service}/{host}/logs")
    def service_logs(service: IdPath, host: HostPath, response: Response) -> dict[str, str]:
        return read_logs(Target("service", service, host), response)

    @api.delete("/services/{service}/{host}/operation")
    def dismiss_service_operation(service: IdPath, host: HostPath) -> dict[str, bool]:
        target = config.require_target("service", service, host)
        return {"dismissed": operations.dismiss_failed(target)}

    return api


def create_app(*, runtime: Runtime | None = None) -> FastAPI:
    runtime = runtime if runtime is not None else Runtime(load_config())
    inventory = runtime.inventory
    dashboard_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for asset in ("app.css", "app.js"):
        version = sha256((STATIC_DIR / asset).read_bytes()).hexdigest()[:16]
        url = f"/static/{asset}"
        dashboard_html = dashboard_html.replace(f'"{url}"', f'"{url}?v={version}"')
    tasks: TaskGroup | None = None

    def refresh(host: str | None = None) -> None:
        if tasks is not None and inventory.request([host] if host is not None else None):
            tasks.start_soon(inventory.refresh)

    async def index() -> HTMLResponse:
        refresh()
        return HTMLResponse(dashboard_html, headers={"Cache-Control": "no-cache"})

    async def monitor(group: TaskGroup) -> None:
        limit = CapacityLimiter(1)
        while True:
            await sleep(5)
            if await to_thread.run_sync(inventory.request_reconnect, limiter=limit):
                group.start_soon(inventory.refresh)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        nonlocal tasks
        try:
            async with create_task_group() as group:
                tasks = group
                refresh()
                group.start_soon(monitor, group)
                try:
                    yield
                finally:
                    inventory.stop()
                    group.cancel_scope.cancel()
        finally:
            tasks = None
            runtime.transport.close()

    app = FastAPI(
        title="codespace", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.mount("/static", _NoCacheStaticFiles(directory=STATIC_DIR), name="static")
    for error_type in (
        StarletteHTTPException,
        ResourceNotFound,
        ResourceConflict,
        RequestValidationError,
        Exception,
    ):
        app.add_exception_handler(error_type, _error)
    app.add_api_route("/", index, methods=["GET"])
    app.include_router(_create_router(runtime, refresh))
    return app
