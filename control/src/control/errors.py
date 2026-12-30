"""Errors passed from Control operations to their callers."""


class ResourceNotFound(Exception):
    """The requested resource or configured placement does not exist."""


class ResourceConflict(Exception):
    """The resource state prevents the requested operation."""


class TransportError(RuntimeError):
    """A Host connection or forwarding operation failed."""


def describe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"
