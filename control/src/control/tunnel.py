"""Own the management and TCP forwarding SSH connections for each Host."""

from __future__ import annotations

import asyncio
import shlex
import signal
from contextlib import suppress
from pathlib import Path

from loguru import logger

from control.config.ports import DataTunnel
from control.config.schema import RUNTIME_DIR, Config, load_config
from control.host import HostSockets, proxy_jump
from control.ssh_files import write_private_file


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


def _ssh_command(host: str, control: Path, bindings: tuple[str, ...]) -> list[str]:
    command = [
        # Release the listeners even if the tunnel process is killed.
        "setpriv",
        "--pdeathsig",
        "TERM",
        "ssh",
        "-MN",
        "-S",
        str(control),
        "-oControlPersist=no",
        "-oForkAfterAuthentication=no",
        "-oClearAllForwardings=no",
        "-oServerAliveInterval=5",
        "-oServerAliveCountMax=3",
        "-oExitOnForwardFailure=yes",
        "-oStreamLocalBindUnlink=yes",
    ]
    for binding in bindings:
        command.extend(("-L", binding))
    command.append(host)
    return command


async def _connect(command: list[str], control: Path, startup: asyncio.Lock) -> int:
    master = None
    try:
        # Concurrent cold starts can fail GSSAPI authentication on the shared jump host.
        async with startup:
            master = await asyncio.create_subprocess_exec(
                *command, stdin=asyncio.subprocess.DEVNULL
            )
            try:
                async with asyncio.timeout(12):
                    while master.returncode is None and not control.is_socket():
                        await asyncio.sleep(0.1)
            except TimeoutError:
                await _stop(master)
        return await master.wait()
    finally:
        if master is not None:
            await _stop(master)
            control.unlink(missing_ok=True)


async def _maintain(
    command: list[str],
    control: Path,
    startup: asyncio.Lock,
    *,
    forwarded_socket: Path | None = None,
) -> None:
    control.unlink(missing_ok=True)
    while True:
        try:
            status = await _connect(command, control, startup)
            logger.warning("{}: SSH exited with status {}", control.name, status)
        except OSError as exc:
            logger.warning("{}: {!r}", control.name, exc)
        finally:
            if forwarded_socket is not None:
                forwarded_socket.unlink(missing_ok=True)
        await asyncio.sleep(5)


async def _serve(config: Config) -> None:
    stop = asyncio.Event()
    startup = asyncio.Lock()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async with asyncio.TaskGroup() as group:
        tasks = []
        dump = []
        for host in config.hosts:
            sockets = HostSockets(host)
            management = _ssh_command(
                host, sockets.management, (f"{sockets.podman}:/run/podman/podman.sock",)
            )
            tasks.append(
                group.create_task(
                    _maintain(
                        management,
                        sockets.management,
                        startup,
                        forwarded_socket=sockets.podman,
                    )
                )
            )
            dump.append(f"# {host} management\n{shlex.join(management)}")
            for tunnel, forwards in config.data_forwards[host].items():
                destination = host
                if tunnel == DataTunnel.JUMP:
                    try:
                        destination = await asyncio.to_thread(proxy_jump, host)
                    except ValueError as exc:
                        logger.error("{}", exc)
                        continue
                control = sockets.data_tunnel(tunnel)
                forwarding = _ssh_command(destination, control, tuple(forwards))
                tasks.append(group.create_task(_maintain(forwarding, control, startup)))
                dump.append(f"# {host} {tunnel} forwarding\n{shlex.join(forwarding)}")

        try:
            write_private_file(RUNTIME_DIR / "tunnels.txt", "\n\n".join(dump) + "\n")
        except OSError as exc:
            logger.warning("Could not write tunnel commands: {!r}", exc)

        await stop.wait()
        for task in tasks:
            task.cancel()


if __name__ == "__main__":
    asyncio.run(_serve(load_config()))
