"""Local HTTP server, API routes, and Dashboard JSON projection."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, FastAPI, Query, Request
from fastapi import Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from control.host import TransportError
from control.shared import inventory, ssh_files
from control.shared.config import (
    WORKSPACE_SSH_PORT,
    Config,
    HostId,
    ResourceConflict,
    ResourceId,
    ResourceNotFound,
    Target,
    describe_error,
    load_config,
)
from control.web import lifecycle, maintenance
from control.web.runtime import Operation, Progress, Runtime


class ApplyOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    apply: bool = False


class ToolpackOptions(ApplyOptions):
    force: bool = False


DEFAULT_APPLY = ApplyOptions()
DEFAULT_TOOLPACK = ToolpackOptions()

STATIC_DIR = Path(__file__).parent / "static"

IdPath = Annotated[ResourceId, ApiPath()]
HostPath = Annotated[HostId, ApiPath()]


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


def dashboard_layout(config: Config) -> dict[str, object]:
    projects = []
    for name, project in config.projects.items():
        placements = []
        open_path = quote(config.open_path(name), safe="/")
        for host in project.hosts:
            target = Target("workspace", name, host)
            placements.append(
                {
                    "host": host,
                    "desired_image": config.container_image(target),
                    "ssh_command": f"ssh {target.ssh_alias}",
                    "vscode_url": f"vscode://vscode-remote/ssh-remote+{quote(target.ssh_alias)}{open_path}",
                }
            )
        projects.append(
            {
                "id": name,
                "description": project.description,
                "sources": [
                    s.url if s.type == "git" else f"{s.type}:{s.repository}" for s in project.source
                ],
                "hosts": placements,
            }
        )
    services = [
        {
            "id": name,
            "hosts": [
                {
                    "host": host,
                    "desired_image": config.container_image(Target("service", name, host)),
                }
                for host in service.hosts
            ],
        }
        for name, service in config.services.items()
    ]
    return {"hosts": sorted(config.hosts), "projects": projects, "services": services}


def host_status(runtime: Runtime, host: str) -> dict[str, object]:
    connection = runtime.hosts.get(host)
    if connection is None:
        raise ResourceNotFound(f"unknown host: {host}")
    operations = runtime.operations.for_host(host)
    try:
        items = inventory.list_containers(connection.client, host)
    except TransportError as exc:
        return {
            "host": host,
            "status": "offline",
            "error": runtime.operations.redact(str(exc)),
            "containers": [],
            "operations": operations,
        }
    forwarding = connection.forwarding
    rows = []
    for info in items:
        placement = runtime.config.placements.get(info.target)
        if placement is None:
            continue
        entries = placement.endpoints
        ready = {
            port
            for port, entry in entries.items()
            if forwarding and info.status == "running" and entry.matches(info.published_ports)
        }
        row = {
            **asdict(info),
            "endpoints": [
                {
                    "target": port,
                    "local_port": entry.local,
                    "published": entry.publication.published,
                    "host_ip": entry.publication.host_ip,
                    "ready": port in ready,
                }
                for port, entry in entries.items()
            ],
        }
        if info.kind == "workspace":
            row["ssh_ready"] = WORKSPACE_SSH_PORT in ready and ssh_files.enrolled(
                info.target, info.container_id
            )
        rows.append(row)
    return {
        "host": host,
        "status": "online",
        "error": None if forwarding else "TCP forwarding connection is unavailable",
        "containers": rows,
        "operations": operations,
    }


def _create_router(runtime: Runtime) -> APIRouter:
    api = APIRouter(prefix="/api")
    config = runtime.config
    operations = runtime.operations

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
        config.require_target(target.kind, target.name, target.host)
        return {"logs": operations.redact(lifecycle.read_logs(runtime.hosts[target.host], target))}

    @api.get("/dashboard")
    def dashboard(response: Response) -> dict[str, object]:
        response.headers["Cache-Control"] = "no-store"
        return dashboard_layout(config)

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
            lambda stage: lifecycle.deploy_workspace(
                config, runtime.hosts[host], runtime.tokens, project, host, mode=mode, stage=stage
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

        def execute() -> tuple[bool, bool]:
            return run_now(
                target,
                lambda stage: lifecycle.remove_workspace(
                    config,
                    runtime.hosts[host],
                    runtime.tokens,
                    project,
                    host,
                    purge=purge,
                    stage=stage,
                ),
            )

        deleted, data_removed = await run_in_threadpool(execute)
        return {"deleted": deleted, "data_removed": data_removed}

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
            lambda stage: lifecycle.pair_t3(
                config, runtime.hosts[host], project, host, stage=stage
            ),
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
                config, runtime.hosts[host], service, host, stage=stage
            ),
        )

    @api.delete("/services/{service}/{host}")
    async def remove_service(
        service: IdPath,
        host: HostPath,
        purge: Annotated[bool, Query()] = False,
    ) -> dict[str, bool]:
        target = config.require_target("service", service, host)

        def execute() -> tuple[bool, bool]:
            return run_now(
                target,
                lambda stage: lifecycle.remove_service(
                    config, runtime.hosts[host], service, host, purge=purge, stage=stage
                ),
            )

        removed, data_removed = await run_in_threadpool(execute)
        return {"removed": removed, "data_removed": data_removed}

    @api.get("/services/{service}/{host}/logs")
    def service_logs(service: IdPath, host: HostPath, response: Response) -> dict[str, str]:
        return read_logs(Target("service", service, host), response)

    @api.delete("/services/{service}/{host}/operation")
    def dismiss_service_operation(service: IdPath, host: HostPath) -> dict[str, bool]:
        target = config.require_target("service", service, host)
        return {"dismissed": operations.dismiss_failed(target)}

    def maintain(action: Callable[[str], maintenance.Rows]) -> dict[str, object]:
        def on_host(host: str) -> dict[str, object]:
            try:
                with operations.maintenance(host):
                    return {"host": host, "status": "ok", "items": action(host)}
            except ResourceConflict as exc:
                return {"host": host, "status": "busy", "error": str(exc)}
            except Exception as exc:
                return {
                    "host": host,
                    "status": "error",
                    "error": operations.redact(describe_error(exc)),
                }

        with ThreadPoolExecutor() as executor:
            results = list(executor.map(on_host, sorted(config.hosts)))
        if results and all(row["status"] == "busy" for row in results):
            raise ResourceConflict("configured hosts are busy")
        return {"hosts": results}

    @api.post("/maintenance/secrets/sync")
    def secrets_sync(options: ApplyOptions = DEFAULT_APPLY) -> dict[str, object]:
        return maintain(
            lambda host: maintenance.sync_secrets(config, runtime.hosts[host], apply=options.apply)
        )

    @api.post("/maintenance/toolpack/sync")
    def toolpack_sync(options: ToolpackOptions = DEFAULT_TOOLPACK) -> dict[str, object]:
        return maintain(
            lambda host: maintenance.sync_toolpack(
                config, runtime.hosts[host], apply=options.apply, force=options.force
            )
        )

    @api.post("/maintenance/prune/workspaces")
    def prune_workspaces(options: ApplyOptions = DEFAULT_APPLY) -> dict[str, object]:
        return maintain(
            lambda host: maintenance.prune_workspaces(
                config, runtime.hosts[host], apply=options.apply
            )
        )

    @api.post("/maintenance/prune/deploy-keys")
    def prune_keys(options: ApplyOptions = DEFAULT_APPLY) -> dict[str, object]:
        return maintain(
            lambda host: maintenance.prune_deploy_keys(
                config, runtime.hosts[host], runtime.tokens, apply=options.apply
            )
        )

    return api


def create_app(*, runtime: Runtime | None = None) -> FastAPI:
    runtime = runtime if runtime is not None else Runtime(load_config())
    dashboard_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for asset in ("app.css", "app.js"):
        version = sha256((STATIC_DIR / asset).read_bytes()).hexdigest()[:16]
        url = f"/static/{asset}"
        dashboard_html = dashboard_html.replace(f'"{url}"', f'"{url}?v={version}"')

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
    app.mount("/static", _NoCacheStaticFiles(directory=STATIC_DIR), name="static")
    for error_type in (
        StarletteHTTPException,
        ResourceNotFound,
        ResourceConflict,
        RequestValidationError,
    ):
        app.add_exception_handler(error_type, _error)
    app.add_api_route("/", index, methods=["GET"])
    app.include_router(_create_router(runtime))
    return app


def main() -> None:
    import uvicorn

    from control.shared.config import LISTEN_ADDRESS, WEB_PORT

    uvicorn.run(create_app(), host=LISTEN_ADDRESS, port=WEB_PORT, workers=1, proxy_headers=False)


if __name__ == "__main__":
    main()
