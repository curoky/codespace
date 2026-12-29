"""Private tunnel HTTP API, worker supervision and process entry point."""

from __future__ import annotations

import asyncio
import fcntl
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from control.shared.config import RUNTIME_DIR, Config, HostId, ResourceNotFound, load_config
from control.shared.protocol import EndpointResult, HostView
from control.shared.sockets import TUNNEL_API_SOCKET
from control.tunnel import routes
from control.tunnel.transport import TunnelTransport
from control.tunnel.worker import HostWorker

type ContainerId = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Port = Annotated[int, Field(ge=1, le=65535)]
type Wait = Annotated[float, Query(ge=0, le=25)]


def create_app(config: Config, directory: Path = RUNTIME_DIR) -> FastAPI:
    transport = TunnelTransport(
        config.hosts, runtime_dir=directory, fixed_ports=config.all_fixed_ports()
    )
    hosts = {host: HostWorker(host, config, transport) for host in config.hosts}

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        handshakes = asyncio.Lock()
        tasks = [
            asyncio.create_task(work)
            for h in hosts.values()
            for work in (
                h.connection("mgmt", handshakes),
                h.connection("fwd", handshakes),
                h.events(directory),
                h.scans(),
            )
        ]
        try:
            yield
        finally:
            for h in hosts.values():
                h.stopping = True
                h.notify()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.to_thread(transport.close)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(ResourceNotFound)
    async def missing(_request: Request, _exc: ResourceNotFound) -> JSONResponse:
        return JSONResponse({"detail": "unconfigured placement"}, status_code=404)

    def worker(host: str) -> HostWorker:
        if host not in hosts:
            raise HTTPException(404, "unknown Host")
        return hosts[host]

    @app.get("/hosts/{host}/forwards")
    async def get(
        host: HostId,
        container_id: ContainerId | None = None,
        target_port: Port | None = None,
        released: bool = False,
        wait: Wait = 0,
    ) -> HostView | EndpointResult:
        h = worker(host)
        if container_id is None and target_port is None and not released:
            return h.snapshot()
        if container_id is None or (target_port is None) != released:
            raise HTTPException(422, "supply an instance and one of target_port or released")
        return await h.wait(container_id, target_port, released, wait)

    @app.put("/hosts/{host}/instances/{container_id}/forwards/{port}")
    async def demand(
        host: HostId, container_id: ContainerId, port: Port, wait: Wait = 0
    ) -> EndpointResult:
        h = worker(host)
        start = time.monotonic()
        deadline = start + wait
        h.wake.set()
        while True:
            view = h.snapshot()
            if h.stopping or not view.management:
                raise HTTPException(503, "management connection offline")
            if view.verified:
                instance = next(
                    (
                        i
                        for i in view.containers
                        if i.container_id == container_id and i.status == "running"
                    ),
                    None,
                )
                if instance:
                    config.require_target(instance.kind, instance.name, host)
                    break
                if h.scanned_at >= start:
                    raise HTTPException(404, "unknown running instance")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return EndpointResult(status="pending", container_id=container_id)
            try:
                await asyncio.wait_for(h.changed.wait(), timeout=remaining)
            except TimeoutError:
                return EndpointResult(status="pending", container_id=container_id)
        h.demands.add((container_id, port))
        h.wake.set()
        return await h.wait(container_id, port, False, max(0, deadline - time.monotonic()))

    return app


def main() -> None:
    RUNTIME_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (RUNTIME_DIR / "tunnel.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = RUNTIME_DIR / TUNNEL_API_SOCKET
        path.unlink(missing_ok=True)
        try:
            routes.clear_routes()
            uvicorn.run(create_app(load_config()), uds=str(path), workers=1, access_log=False)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
