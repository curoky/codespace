"""Web operations and per-Host exclusion for remote mutations."""

from __future__ import annotations

from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Lock
from typing import Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict

from control.host import HostConnection
from control.shared.config import (
    RUNTIME_DIR,
    Config,
    GitProvider,
    ResourceConflict,
    ResourceKind,
    Target,
    describe_error,
)
from control.shared.ssh_files import publish_routes
from control.web import credentials

type OperationStatus = Literal["queued", "running", "failed"]
type Progress = Callable[[str], None]


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: ResourceKind
    name: str
    host: str
    status: OperationStatus
    stage: str
    error: str | None = None


class OperationStore:
    """Track one active or failed lifecycle operation per Host and Target."""

    def __init__(self, secrets: tuple[str, ...] = ()) -> None:
        self._secrets = tuple(sorted({v for v in secrets if v}, key=len, reverse=True))
        self._operations: dict[str, Operation] = {}
        self._lock = Lock()
        self._busy: set[str] = set()

    def redact(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, "[redacted]")
        return value

    def reserve(self, target: Target) -> Operation:
        operation = Operation(
            id=target.id,
            kind=target.kind,
            name=target.name,
            host=target.host,
            status="queued",
            stage="queued",
        )
        with self._lock:
            if target.host in self._busy:
                raise ResourceConflict(f"operation already running for {target.id!r}")
            self._busy.add(target.host)
            self._operations[target.id] = operation
        return operation

    def _record(
        self, target_id: str, status: OperationStatus, stage: str, error: str | None = None
    ) -> None:
        with self._lock:
            self._operations[target_id] = self._operations[target_id].model_copy(
                update={"status": status, "stage": stage, "error": error}
            )

    @contextmanager
    def run(self, target: Target, *, reraise: bool = False) -> Generator[Progress]:
        def stage(message: str) -> None:
            self._record(target.id, "running", self.redact(message))

        try:
            yield stage
        except Exception as exc:
            detail = self.redact(describe_error(exc))
            logger.error("failed operation {}: {}", target.id, detail)
            self._record(target.id, "failed", "failed", detail)
            if reraise:
                raise
        else:
            with self._lock:
                del self._operations[target.id]
        finally:
            with self._lock:
                self._busy.remove(target.host)

    @contextmanager
    def maintenance(self, host: str) -> Generator[None]:
        with self._lock:
            if host in self._busy:
                raise ResourceConflict(f"host {host} is busy")
            self._busy.add(host)
        try:
            yield
        finally:
            with self._lock:
                self._busy.remove(host)

    def dismiss_failed(self, target: Target) -> bool:
        with self._lock:
            existing = self._operations.get(target.id)
            if existing is None:
                return False
            if existing.status != "failed":
                raise ResourceConflict(f"operation for {target.id!r} is still {existing.status}")
            del self._operations[target.id]
            return True

    def for_host(self, host: str) -> list[Operation]:
        with self._lock:
            return [op for op in self._operations.values() if op.host == host]


class Runtime:
    def __init__(
        self,
        config: Config,
        *,
        tokens: dict[GitProvider, str] | None = None,
    ) -> None:
        self.config = config
        self.tokens = (
            tokens if tokens is not None else credentials.load_tokens(config.required_providers())
        )
        self.hosts = {
            name: HostConnection(
                name,
                tuple(
                    entry
                    for target, placement in config.port_plan.items()
                    if target.host == name
                    for entry in placement.endpoints.values()
                ),
            )
            for name in sorted(config.hosts)
        }
        self.operations = OperationStore((*self.tokens.values(), *config.secrets.values()))

    @contextmanager
    def running(self) -> Generator[None]:
        RUNTIME_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        publish_routes(self.config, Path.home() / ".ssh/codespace/workspaces")
        stop = Event()
        with ThreadPoolExecutor(max_workers=max(1, len(self.hosts))) as workers:
            futures = [workers.submit(connection.run, stop) for connection in self.hosts.values()]
            try:
                yield
            finally:
                stop.set()
                for future in futures:
                    future.result()
