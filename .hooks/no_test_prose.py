"""Reject comments and bare strings in test files, because a test says what it checks by its name and assertions."""

import ast
import re
import sys
import tokenize
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from guard_files import Problem, Source, is_test_file, report, script_block

# ── Constants ─────────────────────────────────────────────────────────────────

CODE: Final[str] = "LINT006"
"""Code of this guard in a noqa comment."""

PYTHON_DIRECTIVE_PREFIXES: Final[tuple[str, ...]] = (
    "# noqa",
    "# type:",
    "# pragma",
    "# pyright:",
    "# ruff: noqa",
    "# fmt:",
    "# jscpd:",
)
"""Prefixes of Python comments that address a tool."""

SHEBANG: Final[str] = "#!"
"""Opening of an interpreter line, which a Python file may have as its first line."""

JS_DIRECTIVE_MARKS: Final[tuple[str, ...]] = (
    "eslint",
    "@ts",
    "prettier",
    "biome",
    "c8",
    "istanbul",
    "v8",
)
"""Substrings that make a JS/TS comment a tool directive."""

JS_SUFFIXES: Final[frozenset[str]] = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"})
"""File extensions read as JavaScript or TypeScript; every other file is Python."""

TEMPLATE_QUOTE: Final[str] = "`"
"""Backtick that opens a template literal, the only literal that can span lines."""

ALWAYS_OPEN: Final[frozenset[str]] = frozenset({'"', TEMPLATE_QUOTE})
"""Quotes that open a literal in any position, also after a tag or inside JSX text."""

APOSTROPHE: Final[str] = "'"
"""Quote that JSX text also uses as an apostrophe, so only its context shows whether it opens a literal."""

EXPRESSION_PRECEDERS: Final[frozenset[str]] = frozenset("(,=:[!&|?{};+-*%~^<>.")
"""Characters after which an apostrophe or a slash starts a literal."""

EXPRESSION_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "return",
        "typeof",
        "case",
        "in",
        "of",
        "do",
        "else",
        "void",
        "delete",
        "new",
        "yield",
        "await",
        "throw",
        "from",
        "import",
        "extends",
        "as",
        "default",
        "satisfies",
        "module",
    }
)
"""Keywords after which an apostrophe or a slash starts a literal."""

JS_NAME_CHARS: Final[str] = "_$"
"""Characters other than letters and digits that can appear in a JS/TS name."""

PROSE_FIX: Final[str] = "remove it and put what it says into a test, function or variable name"
"""Fix text for a comment or a bare string in a test file."""

# ── Python ────────────────────────────────────────────────────────────────────


def _line_number_at(source: str, index: int) -> int:
    return source.count("\n", 0, index) + 1


def _is_python_directive(token: tokenize.TokenInfo) -> bool:
    comment: str = token.string.strip()
    shebang: bool = token.start == (1, 0) and comment.startswith(SHEBANG)
    return shebang or comment.startswith(PYTHON_DIRECTIVE_PREFIXES)


def _script_block_lines(path: Path) -> range:
    block: re.Match[str] | None = script_block(path)
    if block is None:
        return range(0)
    first: int = _line_number_at(block.string, block.start())
    return range(first, _line_number_at(block.string, block.end()) + 1)


def _check_python(source: Source) -> Iterator[Problem]:
    for_uv: range = _script_block_lines(source.path)
    for comment in source.comments:
        if not _is_python_directive(comment) and comment.start[0] not in for_uv:
            yield Problem(comment.start[0], f"comment not allowed in tests: {comment.string.strip()}: {PROSE_FIX}")
    for node in ast.walk(source.tree):
        match node:
            case ast.Expr(value=ast.Constant(value=str())):
                yield Problem(node.end_lineno or 0, f"docstring not allowed in tests: {PROSE_FIX}")


# ── JavaScript and TypeScript ─────────────────────────────────────────────────


def _is_directive(body: str) -> bool:
    return any(mark in body for mark in JS_DIRECTIVE_MARKS)


def _skip_string(source: str, start: int) -> int:
    quote: str = source[start]
    index: int = start + 1
    while index < len(source):
        if source[index] == "\\":
            index += 2
        elif source[index] == quote:
            return index + 1
        elif source[index] == "\n" and quote != TEMPLATE_QUOTE:
            return index
        else:
            index += 1
    return len(source)


def _opens_literal(source: str, last: int) -> bool:
    if last < 0 or source[last] in EXPRESSION_PRECEDERS:
        return True
    word_start: int = last
    while word_start >= 0 and (source[word_start].isalnum() or source[word_start] in JS_NAME_CHARS):
        word_start -= 1
    return source[word_start + 1 : last + 1] in EXPRESSION_KEYWORDS


def _skip_regex(source: str, start: int) -> int:
    index: int = start + 1
    in_class: bool = False
    while index < len(source):
        char: str = source[index]
        if char == "\\":
            index += 2
            continue
        if char == "\n":
            return start + 1
        if in_class:
            in_class = char != "]"
        elif char == "[":
            in_class = True
        elif char == "/":
            return index + 1
        index += 1
    return start + 1


def _check_js(path: Path) -> list[str]:
    source: str = path.read_bytes().decode("utf-8-sig")
    problems: list[str] = []
    last: int = -1
    index: int = 0
    while index < len(source):
        char: str = source[index]
        pair: str = source[index : index + 2]
        if pair == "//":
            end: int = source.find("\n", index)
            end = len(source) if end == -1 else end
            body: str = source[index + 2 : end]
            if not _is_directive(body):
                problems.append(
                    f"{path}:{_line_number_at(source, index)}: comment not allowed in tests: "
                    f"//{body.strip()}: {PROSE_FIX}"
                )
            index = end
            continue
        if pair == "/*":
            end = source.find("*/", index + 2)
            end = len(source) if end == -1 else end
            if not _is_directive(source[index + 2 : end]):
                problems.append(
                    f"{path}:{_line_number_at(source, index)}: block comment not allowed in tests: {PROSE_FIX}"
                )
            index = end + 2
            continue
        if char in ALWAYS_OPEN or (char == APOSTROPHE and _opens_literal(source, last)):
            index = _skip_string(source, index)
        elif char == "/" and _opens_literal(source, last):
            index = _skip_regex(source, index)
        else:
            index += 1
        if not char.isspace():
            last = index - 1
    return problems


# ── Command line ──────────────────────────────────────────────────────────────


def main() -> int:
    """Print each comment and bare string in the test files of argv and return 1 when there is one."""
    tests: list[Path] = [path for path in map(Path, sys.argv[1:]) if is_test_file(path)]
    problems: list[str] = [problem for path in tests if path.suffix in JS_SUFFIXES for problem in _check_js(path)]
    print(*problems, sep="\n", end="\n" if problems else "")
    return report(CODE, _check_python, [path for path in tests if path.suffix not in JS_SUFFIXES]) or int(
        bool(problems)
    )


if __name__ == "__main__":
    sys.exit(main())
