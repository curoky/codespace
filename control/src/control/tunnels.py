"""Own the management and TCP forwarding SSH connections for each Host."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from loguru import logger

from control.shared.config import RUNTIME_DIR, Config, load_config
from control.shared.ssh_sockets import HostSockets

_KERBEROS_CACHE = Path("/var/lib/codespace/krb5-source/krb5_ccache")


class TunnelError(RuntimeError):
    """OpenSSH could not establish or retain a tunnel."""


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    with suppress(ProcessLookupError):
        process.terminate()
    try:
        await asyncio.wait_for(process.wait(), timeout=2)
    except TimeoutError:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def _register(host: str, control: Path, bindings: tuple[str, ...]) -> None:
    command = ["ssh", "-F", "/dev/null", "-S", str(control), "-O", "forward"]
    for binding in bindings:
        command.extend(("-L", binding))
    process = await asyncio.create_subprocess_exec(
        *command, host, stdin=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    try:
        _, stderr = await process.communicate()
        if process.returncode:
            raise TunnelError(f"cannot bind forwards: {stderr.decode(errors='replace').strip()}")
    finally:
        await _stop(process)


async def _connect(host: str, control: Path, bindings: tuple[str, ...]) -> None:
    with TemporaryDirectory(prefix="ssh-", dir=control.parent) as directory:
        staging = Path(directory) / "mux"
        env = os.environ.copy()
        if _KERBEROS_CACHE.is_file():
            ticket = Path(directory) / "krb5_ccache"
            shutil.copyfile(_KERBEROS_CACHE, ticket)
            ticket.chmod(0o600)
            env["KRB5CCNAME"] = f"FILE:{ticket}"
        command = [
            # The master must release its listeners even if the tunnel process is killed.
            "setpriv",
            "--pdeathsig",
            "TERM",
            "ssh",
            "-MN",
            "-S",
            str(staging),
            "-oBatchMode=yes",
            "-oStrictHostKeyChecking=yes",
            "-oUpdateHostKeys=no",
            "-oControlPersist=no",
            "-oForkAfterAuthentication=no",
            "-oClearAllForwardings=yes",
            "-oConnectTimeout=10",
            "-oServerAliveInterval=5",
            "-oServerAliveCountMax=3",
            "-oExitOnForwardFailure=yes",
            "-oStreamLocalBindUnlink=yes",
            host,
        ]
        master = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.DEVNULL, env=env
        )
        try:
            async with asyncio.timeout(30):
                while not staging.is_socket():
                    if master.returncode is not None:
                        raise TunnelError(f"SSH exited with status {master.returncode}")
                    await asyncio.sleep(0.05)
                if bindings:
                    await _register(host, staging, bindings)
            # Expose the native socket only after every listener is bound.
            staging.replace(control)
            raise TunnelError(f"SSH exited with status {await master.wait()}")
        finally:
            control.unlink(missing_ok=True)
            await _stop(master)


async def _maintain(
    host: str, control: Path, bindings: tuple[str, ...], *, forwarded_socket: Path | None = None
) -> None:
    control.unlink(missing_ok=True)
    while True:
        try:
            await _connect(host, control, bindings)
        except (OSError, TunnelError, TimeoutError) as exc:
            logger.warning("{}: {!r}", control.name, exc)
        finally:
            if forwarded_socket is not None:
                forwarded_socket.unlink(missing_ok=True)
        await asyncio.sleep(5)


async def _serve(config: Config) -> None:
    RUNTIME_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async with asyncio.TaskGroup() as group:
        tasks = []
        for host in config.hosts:
            sockets = HostSockets(host, RUNTIME_DIR)
            tasks.append(
                group.create_task(
                    _maintain(
                        host,
                        sockets.management,
                        (f"{sockets.podman}:/run/podman/podman.sock",),
                        forwarded_socket=sockets.podman,
                    )
                )
            )
            forwards = tuple(
                endpoint.ssh_forward
                for target, placement in config.placements.items()
                if target.host == host
                for endpoint in placement.endpoints.values()
            )
            tasks.append(group.create_task(_maintain(host, sockets.forwarding, forwards)))
        await stop.wait()
        for task in tasks:
            task.cancel()


if __name__ == "__main__":
    asyncio.run(_serve(load_config()))
