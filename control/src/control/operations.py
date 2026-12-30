"""Web operations and per-Host exclusion for remote mutations."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from threading import Lock
from typing import Literal, TextIO

from loguru import logger
from pydantic import BaseModel, ConfigDict

from control.config import credentials
from control.config.schema import Config, GitProvider, ResourceKind, Target
from control.errors import ResourceConflict, describe_error
from control.host import HostConnection, acquire_host_lock
from control.ssh_files import SSH_ROUTES_DIR, publish_routes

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
        self._secrets = secrets
        self._operations: dict[str, Operation] = {}
        self._lock = Lock()
        self._host_locks: dict[str, TextIO] = {}

    def redact(self, value: str) -> str:
        return credentials.redact(value, self._secrets)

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
            self._host_locks[target.host] = acquire_host_lock(target.host)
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
                self._host_locks.pop(target.host).close()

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
        self.hosts = {name: HostConnection(name) for name in sorted(config.hosts)}
        self.failed_ssh_routes: set[str] = set()
        self.operations = OperationStore((*self.tokens.values(), *config.secrets.values()))

    @contextmanager
    def running(self) -> Generator[None]:
        try:
            self.failed_ssh_routes = publish_routes(self.config, SSH_ROUTES_DIR)
            yield
        finally:
            for connection in self.hosts.values():
                connection.close()
