from __future__ import annotations

import ast
from pathlib import Path
from typing import Final

from anishift import cli
from anishift.cli.interactive import pointer
from anishift.cli.interactive.pointer import POINTER

_CLI_ROOT: Final[Path] = Path(cli.__file__).parent

_OWNER: Final[Path] = Path(pointer.__file__)


def _strings(path: Path) -> list[tuple[int, str]]:
    tree: ast.Module = ast.parse(path.read_text(encoding="utf-8"))
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_every_pointer_and_field_prompt_takes_the_one_pointer_glyph() -> None:
    found: list[str] = [
        f"{path.relative_to(_CLI_ROOT)}:{line} {value!r}"
        for path in sorted(_CLI_ROOT.rglob("*.py"))
        if path != _OWNER
        for line, value in _strings(path)
        if POINTER in value or value.lstrip(" ").startswith("> ")
    ]

    assert found == []
