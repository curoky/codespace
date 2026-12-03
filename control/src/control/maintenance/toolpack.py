"""Plan and fill the codespace-toolpack named volume on every Host."""

from __future__ import annotations

import shlex
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal, cast

import typer
from podman import PodmanClient
from podman.domain.containers import Container
from podman.errors import APIError, PodmanError
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Column, Table

from control.config import CONFIG_PATH, load_config
from control.host.transport import PodmanTransport

TOOLPACK_VOLUME = "codespace-toolpack"
_DIGEST_MARKER = ".codespace-toolpack-digest"
_CLIENT_TIMEOUT = 30 * 60.0
_LOG_TAIL = 2000

type Action = Literal["create", "fill", "skip"]

app = typer.Typer(add_completion=False, no_args_is_help=True)


@app.command("sync")
def _sync(
    apply: Annotated[bool, typer.Option("--apply", help="Apply Toolpack changes.")] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Refill even if the volume is already populated.")
    ] = False,
) -> None:
    """Create and fill the codespace-toolpack volume on every Host."""
    sync(apply=apply, force=force)


def sync(
    *,
    apply: bool,
    force: bool = False,
    config_path: Path = CONFIG_PATH,
    console: Console | None = None,
) -> None:
    """Inspect and optionally fill the Toolpack volume on every Host."""
    target = console or Console()
    config = load_config(config_path)
    hosts = sorted(config.hosts)
    toolpack_image = config.project_defaults.toolpack_image
    if toolpack_image is None:
        raise typer.BadParameter("project_defaults.toolpack_image must be configured")
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[bold]{task.fields[host]}[/bold]"),
        TextColumn("{task.description}"),
        TimeElapsedColumn(),
        console=target,
        transient=True,
        disable=not target.is_terminal,
    )
    tasks = {host: progress.add_task("queued", host=host, total=None) for host in hosts}

    def plan_host(host: str, client: PodmanClient) -> Action:
        task = tasks[host]

        def stage(status: str) -> None:
            progress.update(task, description=status)

        try:
            action = _plan_host(
                client,
                toolpack_image=toolpack_image,
                force=force,
                stage=stage,
            )
        except BaseException:
            progress.update(task, description="[red]failed[/red]")
            raise
        progress.update(task, description=action, completed=1, total=1)
        return action

    with (
        progress,
        closing(PodmanTransport(hosts, client_timeout=_CLIENT_TIMEOUT)) as transport,
        ThreadPoolExecutor() as executor,
    ):

        def scan_host(host: str) -> Action:
            progress.update(tasks[host], description="connecting")
            try:
                return plan_host(host, transport.client(host))
            except BaseException:
                progress.update(tasks[host], description="[red]failed[/red]")
                raise

        actions = list(executor.map(scan_host, hosts))
        states = list(zip(hosts, actions, strict=True))

        target.print("Plan using local images:")
        _print_plan(target, states)
        if apply:

            def refresh_host(host: str) -> tuple[Action, str]:
                client = transport.client(host)
                progress.update(tasks[host], description="pulling image", completed=0, total=None)
                try:
                    _pull_image(client, toolpack_image)
                    action = plan_host(host, client)
                    digest = _image_digest(client, toolpack_image) if action != "skip" else ""
                    return action, digest
                except BaseException:
                    progress.update(tasks[host], description="[red]failed[/red]")
                    raise

            refreshed = list(executor.map(refresh_host, hosts))
            states = [
                (host, action) for host, (action, _digest) in zip(hosts, refreshed, strict=True)
            ]
            target.print("Plan after pulling images:")
            _print_plan(target, states)

            def fill_host(host: str, plan: tuple[Action, str]) -> None:
                action, digest = plan
                if action == "skip":
                    return
                progress.update(tasks[host], description="filling volume", completed=0, total=None)
                try:
                    _fill_volume(
                        transport.client(host), toolpack_image, action=action, digest=digest
                    )
                except BaseException:
                    progress.update(tasks[host], description="[red]failed[/red]")
                    raise
                progress.update(tasks[host], description=action, completed=1, total=1)

            list(executor.map(fill_host, hosts, refreshed))

    pending = sum(action != "skip" for _host, action in states)
    if apply:
        target.print(f"Filled {pending} Toolpack volume(s).")
    else:
        target.print(f"Dry run: {pending} volume(s); pass --apply to execute.")


def _print_plan(console: Console, states: list[tuple[str, Action]]) -> None:
    table = Table("Host", Column("Action", no_wrap=True))
    for host, action in states:
        table.add_row(host, action)
    console.print(table)


def _pull_image(client: PodmanClient, toolpack_image: str) -> None:
    events = cast(
        "Iterator[dict[str, str]]",
        client.images.pull(toolpack_image, stream=True, decode=True, policy="always"),
    )
    for event in events:
        if error := event.get("error"):
            raise PodmanError(f"failed to pull {toolpack_image}: {error}")


def _plan_host(
    client: PodmanClient,
    *,
    toolpack_image: str,
    force: bool,
    stage: Callable[[str], None] | None = None,
) -> Action:
    report = stage or (lambda _status: None)
    report("checking volume")
    if not client.volumes.exists(TOOLPACK_VOLUME):
        return "create"
    if force:
        return "fill"
    report("checking digest")
    try:
        exit_code, _detail = _run_helper(
            client,
            toolpack_image,
            (
                f"grep -Fqx -- {shlex.quote(_image_digest(client, toolpack_image))} "
                f"/dst/{_DIGEST_MARKER}"
            ),
            read_only=True,
        )
    except APIError:
        return "fill"
    return "skip" if exit_code == 0 else "fill"


def _fill_volume(client: PodmanClient, toolpack_image: str, *, action: Action, digest: str) -> None:
    if action == "create":
        client.volumes.create(TOOLPACK_VOLUME)
    script = (
        "find /dst -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + "
        "&& cp -a /opt/toolpack/. /dst/ "
        f"&& printf '%s\\n' {shlex.quote(digest)} > /dst/{_DIGEST_MARKER}"
    )
    exit_code, detail = _run_helper(client, toolpack_image, script, read_only=False)
    if exit_code != 0:
        raise RuntimeError(f"Toolpack fill failed ({exit_code}): {detail}")


def _image_digest(client: PodmanClient, toolpack_image: str) -> str:
    digest = client.images.get(toolpack_image).attrs.get("Digest")
    if not isinstance(digest, str) or not digest:
        raise RuntimeError(f"{toolpack_image} has no digest")
    return digest


def _run_helper(
    client: PodmanClient,
    toolpack_image: str,
    script: str,
    *,
    read_only: bool,
) -> tuple[int, str]:
    mode = "ro" if read_only else "rw"
    helper = client.containers.run(
        toolpack_image,
        name=None,
        entrypoint=["/bin/sh"],
        command=["-c", script],
        detach=True,
        user="0",
        security_opt=["disable"],
        volumes={TOOLPACK_VOLUME: {"bind": "/dst", "mode": mode}},
    )
    if not isinstance(helper, Container):
        raise RuntimeError("expected a detached Toolpack container")
    try:
        exit_code = helper.wait()
        logs = helper.logs(
            stdout=True,
            stderr=True,
            stream=False,
            timestamps=True,
            tail=_LOG_TAIL,
        )
        raw = logs if isinstance(logs, bytes) else b"".join(logs)
        return exit_code, raw.decode("utf-8", "replace").strip()
    finally:
        helper.remove(force=True)


if __name__ == "__main__":
    app()
