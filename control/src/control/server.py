"""HTTP API and static Dashboard delivery."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, FastAPI, Query, Request, Response
from fastapi import Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from control import containers, deploy, ssh_files
from control.config.schema import (
    WEB_PORT,
    WORKSPACE_SSH_PORT,
    Config,
    HostId,
    ResourceId,
    Target,
    load_config,
)
from control.errors import ResourceConflict, ResourceNotFound, TransportError, describe_error
from control.operations import Operation, Progress, Runtime

LISTEN_ADDRESS = "0.0.0.0"  # noqa: S104 - the container runtime forwards access from the Mac
WEB_DIR = Path(__file__).with_name("web")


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
        items = containers.list_containers(connection.client, host)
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
    def delete_workspace(
        project: IdPath,
        host: HostPath,
        purge: Annotated[bool, Query()] = False,
    ) -> dict[str, bool]:
        target = config.require_target("workspace", project, host)

        deleted, data_removed = run_now(
            target,
            lambda stage: deploy.remove_target(
                config, runtime.hosts[host], runtime.tokens, target, purge=purge, stage=stage
            ),
        )
        return {"deleted": deleted, "data_removed": data_removed}

    @api.get("/workspaces/{project}/{host}/logs")
    def workspace_logs(project: IdPath, host: HostPath, response: Response) -> dict[str, str]:
        return read_logs(config.require_target("workspace", project, host), response)

    @api.post("/workspaces/{project}/{host}/pair-t3")
    def pair_t3(request: Request, project: IdPath, host: HostPath) -> JSONResponse:
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"} or request.headers.get(
            "origin"
        ) != str(request.base_url).rstrip("/"):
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
    def remove_service(
        service: IdPath,
        host: HostPath,
        purge: Annotated[bool, Query()] = False,
    ) -> dict[str, bool]:
        target = config.require_target("service", service, host)

        removed, data_removed = run_now(
            target,
            lambda stage: deploy.remove_target(
                config, runtime.hosts[host], runtime.tokens, target, purge=purge, stage=stage
            ),
        )
        return {"removed": removed, "data_removed": data_removed}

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
    for asset in ("app.css", "app.js"):
        version = sha256((WEB_DIR / asset).read_bytes()).hexdigest()[:16]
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
    app.mount("/static", _NoCacheStaticFiles(directory=WEB_DIR), name="static")
    for error_type in (
        StarletteHTTPException,
        ResourceNotFound,
        ResourceConflict,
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
