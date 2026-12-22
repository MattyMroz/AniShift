"""Share how the guards read Python files, tell a test from a program and honor a silenced line."""

import ast
import io
import re
import tokenize
from collections.abc import Callable, Iterable
from pathlib import Path, PurePath
from typing import Final, NamedTuple

# ── Constants ─────────────────────────────────────────────────────────────────

TEST_DIRS: Final[frozenset[str]] = frozenset({"test", "tests", "__tests__", "spec", "specs"})
"""Directory names that mark every file below them as a test; ruff.toml repeats them."""

TEST_INFIXES: Final[tuple[str, ...]] = (".test.", ".spec.")
"""File name infixes of the *.test.* and *.spec.* test conventions."""

SCRIPT_BLOCK: Final[re.Pattern[str]] = re.compile(r"^# /// script\n((?:#(?: .*)?\n)*?)# ///$", re.MULTILINE)
"""Block with which uv picks the Python and the libraries of a script; its content is a group."""

# ── Types ─────────────────────────────────────────────────────────────────────


class Problem(NamedTuple):
    """One report about a line."""

    line: int
    text: str


class Source(NamedTuple):
    """One parsed Python file."""

    path: Path
    tree: ast.Module
    comments: list[tokenize.TokenInfo]


# ── Files ─────────────────────────────────────────────────────────────────────


def is_test_file(path: PurePath) -> bool:
    """Tell whether the name of a file or of a folder above it marks a test."""
    if {part.lower() for part in path.parts} & TEST_DIRS:
        return True
    name: str = path.name.lower()
    stem: str = name.split(".")[0]
    return (
        name == "conftest.py"
        or stem.startswith("test_")
        or stem.endswith("_test")
        or any(infix in name for infix in TEST_INFIXES)
    )


def read(path: Path) -> Source:
    """Parse a file that ruff has already accepted, so a broken one ends with the error of Python."""
    data: bytes = path.read_bytes()
    tokens: Iterable[tokenize.TokenInfo] = tokenize.tokenize(io.BytesIO(data).readline)
    return Source(path, ast.parse(data, str(path)), [token for token in tokens if token.type == tokenize.COMMENT])


def script_block(path: Path) -> re.Match[str] | None:
    """Find the block for uv in the text of a script, whose line ends are read as LF."""
    return SCRIPT_BLOCK.search(path.read_bytes().decode().replace("\r\n", "\n"))


# ── Report ────────────────────────────────────────────────────────────────────


def report(code: str, check: Callable[[Source], Iterable[Problem]], paths: Iterable[Path]) -> int:
    """Print what the check finds, without the lines whose noqa names the code, and return 1 when a line is left."""
    silencer: re.Pattern[str] = re.compile(rf"#\s*noqa:\s*(?:[A-Z]+\d+[,\s]+)*{code}\b")
    found: bool = False
    for path in paths:
        source: Source = read(path)
        problems: list[Problem] = sorted(check(source))
        silencers: list[tokenize.TokenInfo] = [
            comment for comment in source.comments if silencer.search(comment.string)
        ]
        silenced: set[int] = {comment.start[0] for comment in silencers}
        # A comment without code beside it may quote the form.
        beside_code: set[int] = {comment.start[0] for comment in silencers if comment.line[: comment.start[1]].strip()}
        needless: str = (
            f"nothing to silence here: move the comment to the line of the problem or delete the code {code}"
        )
        lines: list[Problem] = [problem for problem in problems if problem.line not in silenced]
        lines += [Problem(line, needless) for line in beside_code - {problem.line for problem in problems}]
        for problem in sorted(lines):
            print(f"{path.as_posix()}:{problem.line}: {code} {problem.text}")
            found = True
    return int(found)
