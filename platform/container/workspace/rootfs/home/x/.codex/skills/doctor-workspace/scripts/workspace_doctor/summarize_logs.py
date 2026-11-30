"""Summarize s6 logs without returning raw messages, credentials or identifiers."""

import json
import os
import re
import stat
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, JsonValue, ValidationError


class LogRecord(BaseModel):
    # Only retain fields needed for classification; private nested fields are discarded.
    model_config = ConfigDict(extra="ignore")
    level: JsonValue = None
    message: JsonValue = Field(default="", validation_alias=AliasChoices("msg", "message"))
    provider: JsonValue = None


def read_tail(path: Path, lines: int) -> tuple[list[str], bool]:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("not a regular file")
        offset = max(0, size - 262144)
        stream.seek(offset)
        data = stream.read(262144)
    if offset:
        _, _, data = data.partition(b"\n")
    records = data.decode("utf-8", errors="replace").splitlines()
    return records[-lines:], offset > 0 or len(records) > lines


def summarize(records: list[str]) -> dict[str, object]:
    levels: Counter[str] = Counter()
    incidents: Counter[str] = Counter()
    providers: Counter[str] = Counter()
    for line in records:
        try:
            record = LogRecord.model_validate_json(line)
        except ValidationError:
            record = None
        if record is not None:
            level = record.level
            if isinstance(level, int) and not isinstance(level, bool):
                severity = "error" if level >= 50 else "warning" if level >= 40 else "info"
            else:
                severity = {
                    "trace": "trace",
                    "debug": "debug",
                    "info": "info",
                    "warn": "warning",
                    "warning": "warning",
                    "error": "error",
                    "fatal": "error",
                }.get(str(level).lower(), "unknown")
            message = record.message
            text = message.lower() if isinstance(message, str) else ""
            # Ignore keys/counters named 'error' inside informational metrics.
            levels[severity] += 1
            if severity not in {"warning", "error"}:
                continue
            provider = record.provider
            if isinstance(provider, str) and provider in (
                "codex",
                "claude",
                "gemini",
                "copilot",
                "opencode",
                "pi",
                "antigravity",
                "muse",
            ):
                providers[provider] += 1
        else:
            text = line.lower()
            # Read explicit labels, not incidental severity words inside messages.
            label = re.search(
                r"(?:^\s*\[?|\blevel=)(trace|debug|info|warn|warning|error|fatal|panic)"
                r"(?:[\s:\]]|$)",
                text,
            )
            if label:
                severity = {
                    "warn": "warning",
                    "fatal": "error",
                    "panic": "error",
                }.get(label[1], label[1])
            else:
                severity = "unclassified"
            levels[severity] += 1
        signatures = {
            "history_bad_key": "failed to decode history record" in text and "bad key" in text,
            "cache_index_timeout": "list cache tags" in text
            and ("timed out" in text or "deadline exceeded" in text),
            "cache_index_refreshed": "cache index refreshed" in text,
            "provider_refresh_failed": "provider" in text
            and "refresh" in text
            and "failed" in text,
            "permission_denied": "permission denied" in text,
            "no_space": "no space left on device" in text,
            "connection_refused": "connection refused" in text,
            "address_in_use": "address already in use" in text,
        }
        incidents.update(name for name, matches in signatures.items() if matches)
    return {
        "sampled_lines": len(records),
        "levels": dict(levels),
        "signatures": dict(incidents),
        "provider_warnings": dict(providers),
    }


def summarize_file(path: Path, lines: int) -> dict[str, object]:
    # Explicit paths still cannot turn this helper into an auth/secret file reader.
    if not re.fullmatch(r"s6\.[a-zA-Z0-9_-]+\.log", path.name):
        return {"status": "not_s6_log"}
    try:
        records, truncated = read_tail(path, lines)
        return {"status": "ok", "truncated": truncated, **summarize(records)}
    except PermissionError:
        return {"status": "permission_denied"}
    except FileNotFoundError:
        return {"status": "absent"}
    except OSError:
        return {"status": "io_error"}
    except ValueError:
        return {"status": "invalid_file"}


def main(
    paths: Annotated[
        list[Path] | None, typer.Argument(help="s6.<service>.log files; default: /var/log")
    ] = None,
    lines: Annotated[int, typer.Option(min=1, max=1000, help="Tail lines per log")] = 200,
) -> None:
    """Summarize s6 log levels and known signatures without echoing private text."""
    paths = paths or sorted(Path("/var/log").glob("s6.*.log"))
    if len(paths) > 64:
        raise typer.BadParameter("at most 64 log files per invocation")
    typer.echo(json.dumps({str(path): summarize_file(path, lines) for path in paths}, indent=2))


def cli() -> None:
    typer.run(main)


if __name__ == "__main__":
    cli()
