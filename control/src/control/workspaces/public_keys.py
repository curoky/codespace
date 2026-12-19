"""Read the Workspace's public keys through the Host SSH forward."""

from collections.abc import Callable

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_delay, wait_fixed

from control.host.ssh import TransportError

HOST_KEY = "/ssh/ssh_host_ed25519_key.pub"
DEPLOY_KEY = "/deploy/git_deploy_key_ed25519.pub"
_MAX_KEY_BYTES = 4096


@retry(
    retry=retry_if_exception_type((TransportError, httpx.TransportError)),
    stop=stop_after_delay(15),
    wait=wait_fixed(0.2),
    reraise=True,
)
def read(resolve_port: Callable[[], int], path: str) -> bytes:
    """Retry transport errors while rclone starts or the Host forward reconnects."""
    port = resolve_port()
    with (
        httpx.Client(transport=httpx.HTTPTransport(trust_env=False), trust_env=False) as client,
        client.stream("GET", f"http://127.0.0.1:{port}{path}") as response,
    ):
        response.raise_for_status()
        key = bytearray()
        for chunk in response.iter_bytes(chunk_size=_MAX_KEY_BYTES):
            key.extend(chunk)
            if len(key) > _MAX_KEY_BYTES:
                raise RuntimeError(f"workspace public key {path} exceeds {_MAX_KEY_BYTES} bytes")
    return bytes(key)
