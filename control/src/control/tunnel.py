"""Own the management and TCP forwarding SSH connections for each Host."""

from __future__ import annotations

import asyncio
import signal
from contextlib import suppress
from pathlib import Path

from loguru import logger

from control.config.schema import RUNTIME_DIR, Config, load_config
from control.host import HostSockets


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


async def _connect(host: str, control: Path, bindings: tuple[str, ...]) -> int:
    command = [
        # Release the listeners even if the tunnel process is killed.
        "setpriv",
        "--pdeathsig",
        "TERM",
        "ssh",
        "-MN",
        "-S",
        str(control),
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oUpdateHostKeys=no",
        "-oControlPersist=no",
        "-oForkAfterAuthentication=no",
        "-oClearAllForwardings=no",
        "-oConnectTimeout=10",
        "-oServerAliveInterval=5",
        "-oServerAliveCountMax=3",
        "-oExitOnForwardFailure=yes",
        "-oStreamLocalBindUnlink=yes",
    ]
    for binding in bindings:
        command.extend(("-L", binding))
    master = await asyncio.create_subprocess_exec(*command, host, stdin=asyncio.subprocess.DEVNULL)
    try:
        return await master.wait()
    finally:
        await _stop(master)
        control.unlink(missing_ok=True)


async def _maintain(
    host: str, control: Path, bindings: tuple[str, ...], *, forwarded_socket: Path | None = None
) -> None:
    control.unlink(missing_ok=True)
    while True:
        try:
            status = await _connect(host, control, bindings)
            logger.warning("{}: SSH exited with status {}", control.name, status)
        except OSError as exc:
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
