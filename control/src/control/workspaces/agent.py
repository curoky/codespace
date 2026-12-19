"""Workspace Agent HTTP contract and client."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Annotated, Literal

import httpx
from podman.domain.containers import Container
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

from control.host.spec import NonBlankString
from control.host.ssh import TransportError
from control.host.transport import PodmanTransport
from control.workspaces import WORKSPACE_AGENT_PORT, RepoGitState, Workspace, management_endpoint

_RESPONSE_LIMIT = 64 * 1024
_DEFAULT_TIMEOUT = 30.0
_POLL_INTERVAL = 0.2


class AgentError(RuntimeError):
    """Raised when the workspace agent rejects or returns an invalid request."""


class AgentUnavailable(AgentError):
    """Raised when the Workspace Agent cannot be reached."""


class _StatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class BootstrapStatus(_StatusResponse):
    state: Literal["starting", "awaiting-provider", "ready"]
    error: None


class FailedStatus(_StatusResponse):
    state: Literal["failed"]
    error: NonBlankString


type AgentStatus = Annotated[BootstrapStatus | FailedStatus, Field(discriminator="state")]
_STATUS: TypeAdapter[AgentStatus] = TypeAdapter(AgentStatus)


class _ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    detail: NonBlankString


class _T3Pairing(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    credential: SecretStr = Field(min_length=1)


def connect(
    actual: Workspace, transport: PodmanTransport, running: Container
) -> WorkspaceAgentClient:
    """Use Host SSH to reach the deployed container's IP address."""
    return WorkspaceAgentClient(
        management_endpoint(actual, transport, running, WORKSPACE_AGENT_PORT)
    )


class WorkspaceAgentClient:
    """Call the Workspace Agent API through the Host port forward."""

    def __init__(self, resolve_port: Callable[[], int]) -> None:
        self._resolve_port = resolve_port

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

    def wait_for(
        self,
        state: Literal["awaiting-provider", "ready"],
        *,
        timeout: float,
    ) -> None:
        """Wait for the desired state, retrying only connection failures."""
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
                    return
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
            port = self._resolve_port()
        except TransportError as exc:
            raise AgentUnavailable(f"workspace agent SSH forward is unavailable: {exc}") from exc
        try:
            with (
                httpx.Client(
                    base_url=f"http://127.0.0.1:{port}",
                    transport=httpx.HTTPTransport(trust_env=False),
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
                f"workspace agent on local port {port} is unavailable: {exc}"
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
