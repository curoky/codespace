"""Workspace agent contract and HTTP-over-UDS client."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Annotated, Literal, overload

import httpx
from podman.domain.containers import Container
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

from control.host.spec import NonBlankString
from control.host.ssh import TransportError
from control.host.transport import PodmanTransport
from control.workspaces import CONTROL_MOUNT, RepoGitState, Workspace

_RESPONSE_LIMIT = 64 * 1024
_DEFAULT_TIMEOUT = 30.0
_POLL_INTERVAL = 0.2


class AgentError(RuntimeError):
    """Raised when the workspace agent rejects or returns an invalid request."""


class AgentUnavailable(AgentError):
    """Raised when the workspace agent socket cannot be reached."""


class _StatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    public_key: NonBlankString | None
    error: NonBlankString | None


class BootstrapStatus(_StatusResponse):
    state: Literal["starting", "ready"]
    error: None


class ProviderStatus(_StatusResponse):
    state: Literal["awaiting-provider"]
    public_key: NonBlankString
    error: None


class FailedStatus(_StatusResponse):
    state: Literal["failed"]
    error: NonBlankString


type AgentStatus = Annotated[
    BootstrapStatus | ProviderStatus | FailedStatus, Field(discriminator="state")
]
_STATUS: TypeAdapter[AgentStatus] = TypeAdapter(AgentStatus)


class _ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    detail: NonBlankString


class _T3Pairing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    credential: SecretStr = Field(min_length=1)


class _PaseoConnection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    password: SecretStr = Field(min_length=1)


def connect(
    actual: Workspace, transport: PodmanTransport, running: Container
) -> WorkspaceAgentClient:
    """Locate the deployed Agent socket from its actual control mount."""
    control_source = next(
        (
            mount["Source"]
            for mount in running.attrs.get("Mounts", [])
            if mount["Destination"] == CONTROL_MOUNT
        ),
        None,
    )
    if control_source is None:
        raise AgentError(f"workspace {actual.id!r} is missing its Agent control mount")
    return WorkspaceAgentClient(
        partial(
            transport.forward_socket,
            actual.host,
            f"{control_source}/agent.sock",
            connection_id=actual.container_id,
        )
    )


class WorkspaceAgentClient:
    """Call the fixed workspace agent API through a local Unix socket."""

    def __init__(self, resolve_socket: Callable[[], Path]) -> None:
        self._resolve_socket = resolve_socket

    def status(self) -> AgentStatus:
        try:
            return _STATUS.validate_python(self._request("GET", "/status"))
        except ValidationError as exc:
            raise AgentError("workspace agent returned an invalid status") from exc

    def git_state(self) -> RepoGitState:
        try:
            return RepoGitState.model_validate(self._request("GET", "/git-state"))
        except ValidationError as exc:
            raise AgentError("workspace agent returned an invalid Git state") from exc

    def authorize_provider(self) -> None:
        """Release checkout after deploy-key registration; repeating this is safe."""
        if self._request("POST", "/provider-ready") is not None:
            raise AgentError("workspace agent returned an invalid authorization response")

    def t3_pairing(self) -> SecretStr:
        try:
            return _T3Pairing.model_validate(self._request("POST", "/t3code/pair")).credential
        except AgentError, ValidationError:
            pass
        # Do not retain validation input or HTTP bodies in exception chains/logs.
        raise AgentError("workspace agent could not issue a T3 pairing code; check T3 availability")

    def paseo_password(self) -> SecretStr:
        try:
            password = _PaseoConnection.model_validate(
                self._request("POST", "/paseo/connection")
            ).password
            if password.get_secret_value().strip():
                return password
        except AgentError, ValidationError:
            pass
        # Never retain the secret or response body in an exception chain.
        raise AgentError("workspace agent could not read the Paseo password; check csecret")

    @overload
    def wait_for(
        self, state: Literal["awaiting-provider"], *, timeout: float
    ) -> ProviderStatus: ...

    @overload
    def wait_for(self, state: Literal["ready"], *, timeout: float) -> BootstrapStatus: ...

    def wait_for(
        self,
        state: Literal["awaiting-provider", "ready"],
        *,
        timeout: float,
    ) -> BootstrapStatus | ProviderStatus:
        """Wait for the desired state, retrying only socket availability."""
        deadline = time.monotonic() + timeout
        last_unavailable: AgentUnavailable | None = None
        while time.monotonic() < deadline:
            try:
                status = self.status()
            except AgentUnavailable as exc:
                last_unavailable = exc
            else:
                if status.state == "failed":
                    raise AgentError(status.error)
                if status.state == state:
                    return status
            time.sleep(_POLL_INTERVAL)
        detail = f": {last_unavailable}" if last_unavailable is not None else ""
        raise AgentUnavailable(
            f"workspace agent did not reach {state!r} within {timeout:g}s{detail}"
        )

    def _request(
        self,
        method: str,
        target: str,
    ) -> object:
        try:
            socket_path = self._resolve_socket()
        except TransportError as exc:
            raise AgentUnavailable(f"workspace agent SSH forward is unavailable: {exc}") from exc
        try:
            with (
                httpx.Client(
                    transport=httpx.HTTPTransport(uds=str(socket_path)),
                    base_url="http://localhost",
                    timeout=_DEFAULT_TIMEOUT,
                    trust_env=False,
                ) as client,
                client.stream(method, target) as response,
            ):
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    raw.extend(chunk)
                    if len(raw) > _RESPONSE_LIMIT:
                        raise AgentError("workspace agent response exceeds 64 KiB")
        except httpx.RequestError as exc:
            raise AgentUnavailable(
                f"workspace agent at {socket_path} is unavailable: {exc}"
            ) from exc
        try:
            decoded = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AgentError("workspace agent returned invalid JSON") from exc
        if not response.is_success:
            try:
                error = _ErrorResponse.model_validate(decoded)
            except ValidationError as exc:
                raise AgentError(
                    f"workspace agent returned an invalid error response ({response.status_code})"
                ) from exc
            raise AgentError(
                f"workspace agent {method} {target} failed ({response.status_code}): {error.detail}"
            )
        return decoded
