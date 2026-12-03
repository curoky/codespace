"""Codespace command-line entry point."""

from __future__ import annotations

import typer
import uvicorn

from control.maintenance import keys, secrets, toolpack, workspaces
from control.web.app import create_app

app = typer.Typer(add_completion=False, no_args_is_help=True)
app.add_typer(secrets.app, name="secrets")
app.add_typer(workspaces.app, name="workspaces")
app.add_typer(keys.app, name="deploy-keys")
app.add_typer(toolpack.app, name="toolpack")


@app.command()
def serve() -> None:
    """Run the fixed localhost-only, single-worker Web application."""
    uvicorn.run(create_app(), host="127.0.0.1", port=8003, workers=1)
