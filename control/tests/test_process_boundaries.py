"""Keep implementation imports inside their owning process, including delayed imports."""

import ast
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"


def _imports(source: Path) -> Iterator[str]:
    package = ".".join(source.parent.relative_to(SRC).parts)
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)


@pytest.mark.parametrize(
    ("package", "forbidden"),
    [("web", {"tunnel"}), ("tunnel", {"web"}), ("shared", {"web", "tunnel"})],
)
def test_process_imports(package: str, forbidden: set[str]) -> None:
    blocked = {f"control.{name}" for name in forbidden}
    for source in (SRC / "control" / package).rglob("*.py"):
        for module in _imports(source):
            assert ".".join(module.split(".")[:2]) not in blocked, f"{source} imports {module}"
