"""Local HTTP app and inventory worker lifetime."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from anyio import CapacityLimiter, create_task_group, sleep, to_thread
from anyio.abc import TaskGroup
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Scope

from control.config import load_config
from control.operations import describe_error
from control.resources import ResourceConflict, ResourceNotFound
from control.runtime import Runtime
from control.web.api import create_router

STATIC_DIR = Path(__file__).parent / "static"


class DashboardStaticFiles(StaticFiles):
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


def _index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


def create_app(*, runtime: Runtime | None = None) -> FastAPI:
    runtime = runtime if runtime is not None else Runtime(load_config())
    inventory = runtime.inventory
    tasks: TaskGroup | None = None

    def refresh() -> None:
        if tasks is not None and inventory.request():
            tasks.start_soon(inventory.refresh)

    async def monitor(group: TaskGroup) -> None:
        limit = CapacityLimiter(1)
        while True:
            await sleep(5)
            if await to_thread.run_sync(inventory.request_reconnect, limiter=limit):
                group.start_soon(inventory.refresh)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal tasks
        try:
            async with create_task_group() as group:
                tasks = group
                refresh()
                group.start_soon(monitor, group)
                try:
                    yield
                finally:
                    # AnyIO waits for Host calls already running in a worker thread.
                    inventory.stop()
                    group.cancel_scope.cancel()
        finally:
            tasks = None
            runtime.hosts.transport.close()

    app = FastAPI(
        title="codespace", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.mount("/static", DashboardStaticFiles(directory=STATIC_DIR), name="static")
    for error_type in (
        StarletteHTTPException,
        ResourceNotFound,
        ResourceConflict,
        RequestValidationError,
        Exception,
    ):
        app.add_exception_handler(error_type, _error)
    app.add_api_route("/", _index, methods=["GET"])
    app.include_router(create_router(runtime, refresh))
    return app
