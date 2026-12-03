"""HTTP input, output, and background execution for control-plane commands."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi import Path as ApiPath
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from control.access import DesktopApp
from control.operations import Operation, Progress
from control.resources import HostId, Resource, ResourceId
from control.runtime import Runtime
from control.web.dashboard import build
from control.workspaces import RepoGitState

IdPath = Annotated[ResourceId, ApiPath()]
HostPath = Annotated[HostId, ApiPath()]
PortPath = Annotated[int, ApiPath(ge=1, le=65535)]


class CreateWorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: HostId
    workspace: ResourceId


class DeleteWorkspaceQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purge: bool = False


def _workspace_id(project: IdPath, host: HostPath, workspace: IdPath) -> Resource:
    return Resource(host, workspace, project)


WorkspaceId = Annotated[Resource, Depends(_workspace_id)]


def create_router(runtime: Runtime, refresh: Callable[[], None]) -> APIRouter:
    api = APIRouter(prefix="/api")
    workspace_routes = APIRouter(prefix="/projects/{project}/hosts/{host}/workspaces/{workspace}")
    service_routes = APIRouter(prefix="/services/{service}/hosts/{host}")
    config = runtime.config
    operations = runtime.operations

    async def after_change[Result](action: Callable[[], Result]) -> Result:
        try:
            return await run_in_threadpool(action)
        finally:
            refresh()

    def enqueue(
        resource: Resource, background: BackgroundTasks, action: Callable[[Progress], None]
    ) -> Operation:
        operation = operations.reserve(resource)

        def execute() -> None:
            with operations.run(resource) as stage:
                action(stage)

        background.add_task(after_change, execute)
        return operation

    def run_now[Result](resource: Resource, action: Callable[[Progress], Result]) -> Result:
        operations.reserve(resource)
        with operations.run(resource, reraise=True) as stage:
            return action(stage)

    def placed_workspace(resource: WorkspaceId) -> Resource:
        config.require_placement(resource)
        return resource

    def placed_service(service: IdPath, host: HostPath) -> Resource:
        resource = Resource(host, service)
        config.require_placement(resource)
        return resource

    WorkspaceTarget = Annotated[Resource, Depends(placed_workspace)]
    ServiceTarget = Annotated[Resource, Depends(placed_service)]

    @api.get("/dashboard")
    async def dashboard() -> dict[str, object]:
        return build(runtime)

    @api.post("/dashboard/refresh", status_code=202)
    async def refresh_dashboard() -> dict[str, bool]:
        refresh()
        return {"refreshing": True}

    def deploy_workspace(
        project: str,
        host: str,
        workspace: str,
        *,
        mode: Literal["create", "rebuild"],
        background: BackgroundTasks,
    ) -> Operation:
        spec = config.workspace_spec(project, host, workspace)
        runtime.workspaces.provider_credentials(spec.source)
        return enqueue(
            spec.resource,
            background,
            lambda stage: runtime.workspaces.deploy(spec, stage, mode=mode),
        )

    @api.post("/projects/{project}/workspaces", status_code=202)
    def create_workspace(
        project: IdPath, payload: CreateWorkspaceRequest, background: BackgroundTasks
    ) -> Operation:
        return deploy_workspace(
            project, payload.host, payload.workspace, mode="create", background=background
        )

    @workspace_routes.post("/rebuild", status_code=202)
    def rebuild_workspace(
        project: IdPath, host: HostPath, workspace: IdPath, background: BackgroundTasks
    ) -> Operation:
        return deploy_workspace(project, host, workspace, mode="rebuild", background=background)

    @workspace_routes.get("/deletion-check")
    def inspect_workspace_deletion(resource: WorkspaceTarget) -> RepoGitState:
        return runtime.workspaces.inspect_deletion(resource)

    @workspace_routes.delete("")
    async def delete_workspace(
        resource: WorkspaceId,
        query: Annotated[DeleteWorkspaceQuery, Query()],
    ) -> dict[str, bool]:
        def remove(stage: Progress) -> None:
            stage("removing")
            runtime.workspaces.remove(resource, purge=query.purge)

        def execute() -> None:
            config.require_placement(resource)
            run_now(resource, remove)

        await after_change(execute)
        return {"deleted": True, "data_removed": query.purge}

    def desktop_response(
        request: Request, resource: Resource, application: DesktopApp
    ) -> JSONResponse:
        label, field = (
            ("T3 pairing", "credential")
            if application == "t3code"
            else ("Paseo connection", "password")
        )
        # Credentials are disclosed only to the local WebUI and never cached.
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1"} or request.headers.get(
            "origin"
        ) != str(request.base_url).rstrip("/"):
            raise HTTPException(403, f"{label} requires a same-origin request")
        config.require_placement(resource)
        instance = run_now(
            resource, lambda stage: runtime.access.desktop_connection(resource, application, stage)
        )
        return JSONResponse(
            {
                "address": instance.address,
                "port": instance.port,
                field: instance.secret.get_secret_value(),
            },
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @workspace_routes.post("/t3code/pair")
    def pair_workspace_t3code(request: Request, resource: WorkspaceId) -> JSONResponse:
        return desktop_response(request, resource, "t3code")

    @workspace_routes.post("/paseo/connection")
    def workspace_paseo_connection(request: Request, resource: WorkspaceId) -> JSONResponse:
        return desktop_response(request, resource, "paseo")

    @service_routes.post("/apply", status_code=202)
    def apply_service(service: IdPath, host: HostPath, background: BackgroundTasks) -> Operation:
        spec = config.service_spec(service, host)
        return enqueue(spec.resource, background, lambda stage: runtime.services.apply(spec, stage))

    @service_routes.delete("")
    async def remove_service(
        service: IdPath, host: HostPath, purge: Annotated[bool, Query()] = False
    ) -> dict[str, bool]:
        def execute() -> bool:
            spec = config.service_spec(service, host)

            def remove(stage: Progress) -> bool:
                stage("removing")
                return runtime.services.remove(spec, purge=purge)

            return run_now(spec.resource, remove)

        removed = await after_change(execute)
        return {"removed": removed, "data_removed": purge}

    def logs(resource: Resource) -> dict[str, str]:
        return {"logs": runtime.access.logs(resource)}

    def tunnel(resource: Resource, port: int) -> RedirectResponse:
        local_port = runtime.access.open_tunnel(resource, port)
        return RedirectResponse(f"http://127.0.0.1:{local_port}/", status_code=303)

    def dismiss(resource: Resource) -> dict[str, bool]:
        return {"dismissed": operations.dismiss_failed(resource)}

    @workspace_routes.get("/logs")
    def workspace_logs(resource: WorkspaceTarget) -> dict[str, str]:
        return logs(resource)

    @workspace_routes.get("/tunnels/{port}")
    def open_workspace_tunnel(resource: WorkspaceTarget, port: PortPath) -> RedirectResponse:
        return tunnel(resource, port)

    @api.delete("/projects/{project}/hosts/{host}/operations/{workspace}")
    def dismiss_workspace_operation(resource: WorkspaceTarget) -> dict[str, bool]:
        return dismiss(resource)

    @service_routes.get("/logs")
    def service_logs(resource: ServiceTarget) -> dict[str, str]:
        return logs(resource)

    @service_routes.get("/tunnels/{port}")
    def open_service_tunnel(resource: ServiceTarget, port: PortPath) -> RedirectResponse:
        return tunnel(resource, port)

    @service_routes.delete("/operation")
    def dismiss_service_operation(resource: ServiceTarget) -> dict[str, bool]:
        return dismiss(resource)

    api.include_router(workspace_routes)
    api.include_router(service_routes)
    return api
