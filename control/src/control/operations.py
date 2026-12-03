"""Thread-safe process-local lifecycle operation state."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from threading import Lock
from traceback import format_exc
from typing import Literal

from loguru import logger
from pydantic import BaseModel, ConfigDict

from control.resources import Resource, ResourceConflict, ResourceKind

type OperationStatus = Literal["queued", "running", "failed"]
type Progress = Callable[[str], None]


def describe_error(exc: BaseException) -> str:
    """Render an exception and its cause chain without repeating messages."""
    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = str(current).strip()
        rendered = f"{type(current).__name__}: {text}" if text else type(current).__name__
        if rendered not in parts:
            parts.append(rendered)
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)


class Operation(BaseModel):
    """One in-flight or failed lifecycle operation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: ResourceKind
    host: str
    resource: str
    project: str | None = None
    status: OperationStatus
    stage: str
    error: str | None = None


class OperationStore:
    """Track one operation per Host and deterministic resource identity."""

    def __init__(self) -> None:
        self._operations: dict[tuple[str, str], Operation] = {}
        self._lock = Lock()

    def reserve(self, resource: Resource) -> Operation:
        key = (resource.host, resource.id)
        operation = Operation(
            id=resource.id,
            kind=resource.kind,
            host=resource.host,
            resource=resource.name,
            project=resource.project,
            status="queued",
            stage="queued",
        )
        with self._lock:
            existing = self._operations.get(key)
            if existing is not None and existing.status in {"queued", "running"}:
                raise ResourceConflict(
                    f"operation already running for {operation.id!r} on host {operation.host!r}"
                )
            self._operations[key] = operation
        return operation

    def _record(
        self,
        key: tuple[str, str],
        status: OperationStatus,
        stage: str,
        error: str | None = None,
    ) -> None:
        with self._lock:
            self._operations[key] = self._operations[key].model_copy(
                update={"status": status, "stage": stage, "error": error}
            )

    @contextmanager
    def run(self, resource: Resource, *, reraise: bool = False) -> Generator[Progress]:
        """Complete a queued operation or retain its failure without rollback."""
        key = (resource.host, resource.id)

        def stage(message: str) -> None:
            self._record(key, "running", message)

        try:
            yield stage
        except Exception as exc:
            # Loguru's diagnostic tracebacks can include provider credentials in locals.
            logger.error(
                "failed operation {} on Host {}:\n{}", resource.id, resource.host, format_exc()
            )
            self._record(key, "failed", "failed", describe_error(exc))
            if reraise:
                raise
        else:
            with self._lock:
                del self._operations[key]

    def dismiss_failed(self, resource: Resource) -> bool:
        with self._lock:
            key = (resource.host, resource.id)
            operation = self._operations.get(key)
            if operation is None:
                return False
            if operation.status != "failed":
                raise ResourceConflict(
                    f"operation for {resource.id!r} on host {resource.host!r} "
                    f"is still {operation.status}"
                )
            del self._operations[key]
            return True

    def list(self) -> list[Operation]:
        with self._lock:
            return [operation for _, operation in sorted(self._operations.items())]
