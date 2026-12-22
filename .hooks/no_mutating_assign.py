"""Reject an assignment that mutates the container its target indexes, because its result hangs on evaluation order."""

import ast
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from guard_files import Problem, Source, report

# ── Constants ─────────────────────────────────────────────────────────────────

CODE: Final[str] = "LINT005"
"""Code of this guard in a noqa comment."""

MUTATING_METHODS: Final[frozenset[str]] = frozenset(
    {
        "add",
        "append",
        "clear",
        "discard",
        "extend",
        "insert",
        "pop",
        "popitem",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "update",
    }
)
"""Names of built-in container methods that change the container in place."""

MUTATION_FIX: Final[str] = (
    "assign the mutating call to a variable in its own statement first, then use the variable "
    "and check the indexes, which now see the container after the call"
)
"""Fix text for an assignment that mutates the container its target indexes."""

# ── Rules ─────────────────────────────────────────────────────────────────────


def _indexed_objects(target: ast.expr) -> set[str]:
    return {ast.unparse(node.value) for node in ast.walk(target) if isinstance(node, ast.Subscript)}


def _mutated_objects(value: ast.expr) -> set[str]:
    return {
        ast.unparse(node.func.value)
        for node in ast.walk(value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATING_METHODS
    }


def _check_file(source: Source) -> Iterator[Problem]:
    for node in ast.walk(source.tree):
        if not isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) or node.value is None:
            continue
        targets: list[ast.expr] = node.targets if isinstance(node, ast.Assign) else [node.target]
        indexed: set[str] = {name for target in targets for name in _indexed_objects(target)}
        for name in indexed & _mutated_objects(node.value):
            yield Problem(node.lineno, f"'{name}' is mutated by the value assigned into it: {MUTATION_FIX}")


# ── Command line ──────────────────────────────────────────────────────────────


def main() -> int:
    """Print each assignment that mutates what its target indexes in the Python files of argv and return 1 on any."""
    return report(CODE, _check_file, map(Path, sys.argv[1:]))


if __name__ == "__main__":
    sys.exit(main())
