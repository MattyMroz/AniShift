"""Reject a module-level constant without Final or a docstring, so it stays as written and says what it holds."""

import ast
import itertools
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from guard_files import Problem, Source, is_test_file, report

# ── Constants ─────────────────────────────────────────────────────────────────

CODE: Final[str] = "LINT002"
"""Code of this guard in a noqa comment."""

# ── Rules ─────────────────────────────────────────────────────────────────────


def _type_names(annotation: ast.expr) -> set[str]:
    names: set[str] = {node.id for node in ast.walk(annotation) if isinstance(node, ast.Name)}
    return names | {node.attr for node in ast.walk(annotation) if isinstance(node, ast.Attribute)}


def _defined_name(node: ast.stmt) -> str | None:
    match node:
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=ast.expr()):
            types: set[str] = _type_names(annotation)
            is_constant: bool = "Final" in types or (name.isupper() and "TypeAlias" not in types)
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            text: str = ast.unparse(value)
            is_alias: bool = "Literal[" in text or "TypeAlias" in text or (" | " in text and name[0].isupper())
            is_constant = is_alias or name.isupper()
        case _:
            return None
    return name if is_constant and not name.startswith("__") else None


def _is_bare_string(node: ast.stmt | None) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)


def _check_file(source: Source) -> Iterator[Problem]:
    for node, following in itertools.zip_longest(source.tree.body, source.tree.body[1:]):
        name: str | None = _defined_name(node)
        if name is None:
            continue
        # The guard of types reports a constant without any type.
        if isinstance(node, ast.AnnAssign) and "Final" not in _type_names(node.annotation):
            yield Problem(node.lineno, f"constant '{name}' needs Final: write it as {name}: Final[<type>] = ...")
        if not _is_bare_string(following):
            yield Problem(node.lineno, f"constant '{name}' needs a docstring below it")


# ── Command line ──────────────────────────────────────────────────────────────


def main() -> int:
    """Print each constant without Final or a docstring in the Python files of argv and return 1 on any."""
    return report(CODE, _check_file, [path for path in map(Path, sys.argv[1:]) if not is_test_file(path)])


if __name__ == "__main__":
    sys.exit(main())
