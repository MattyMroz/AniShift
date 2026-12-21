"""Reject text that is not UTF-8, U+FFFD and mojibake, so a read without an encoding cannot break a file unseen."""

import argparse
import sys
from pathlib import Path
from typing import Final, NamedTuple

# ── Constants ─────────────────────────────────────────────────────────────────

REPLACEMENT_CHAR: Final[bytes] = b"\xef\xbf\xbd"
"""UTF-8 bytes of U+FFFD, the character that a failed decode leaves."""

POLISH_TEXT_CHARS: Final[str] = "".join(
    map(
        chr,
        (
            *(0x0105, 0x0107, 0x0119, 0x0142, 0x0144, 0x00F3, 0x015B, 0x017A, 0x017C),
            *(0x0104, 0x0106, 0x0118, 0x0141, 0x0143, 0x00D3, 0x015A, 0x0179, 0x017B),
            *(0x201E, 0x201D, 0x2013, 0x2014),
        ),
    )
)
"""Polish letters, quotes and dashes whose UTF-8 bytes become mojibake when a Windows code page reads them."""

MOJIBAKE_CODE_PAGES: Final[tuple[str, ...]] = ("cp1250", "cp1252")
"""Windows code pages with which PowerShell reads a UTF-8 file that has no byte order mark."""

SAVE_HINT: Final[str] = "save the file as UTF-8; read and write it with an explicit UTF-8 encoding"
"""Fix text for a line that a read or write without an explicit encoding damaged."""

# ── Types ─────────────────────────────────────────────────────────────────────


class InvalidByte(NamedTuple):
    """Byte that is not UTF-8, with its place in the file."""

    line: int
    offset: int
    value: int


# ── Mojibake ──────────────────────────────────────────────────────────────────


def _windows_char(byte: int, code_page: str) -> str:
    try:
        return bytes((byte,)).decode(code_page)
    except UnicodeDecodeError:
        return chr(byte)


def _misread(text: str, code_page: str) -> str:
    return "".join(_windows_char(byte, code_page) for byte in text.encode())


def _build_mojibake() -> dict[bytes, str]:
    sequences: dict[bytes, str] = {}
    for char in POLISH_TEXT_CHARS:
        for first in MOJIBAKE_CODE_PAGES:
            once: str = _misread(char, first)
            sequences.setdefault(once.encode(), char)
            for second in MOJIBAKE_CODE_PAGES:
                sequences.setdefault(_misread(once, second).encode(), char)
    return dict(sorted(sequences.items(), key=lambda item: len(item[0]), reverse=True))


MOJIBAKE: Final[dict[bytes, str]] = _build_mojibake()
"""Polish character keyed by the UTF-8 bytes of its mojibake."""

# ── Rules ─────────────────────────────────────────────────────────────────────


def _first_invalid_byte(data: bytes) -> InvalidByte | None:
    try:
        data.decode()
    except UnicodeDecodeError as error:
        return InvalidByte(line=data.count(b"\n", 0, error.start) + 1, offset=error.start, value=data[error.start])
    return None


def _line_problem(line: bytes, *, ascii_only: bool) -> str | None:
    if ascii_only:
        return None if line.isascii() else "ascii only: non-ASCII byte: write the text in ASCII"
    if REPLACEMENT_CHAR in line:
        return f"encoding: U+FFFD replacement character: retype the lost character and {SAVE_HINT}"
    for sequence, char in MOJIBAKE.items():
        if sequence in line:
            code_points: str = " ".join(f"U+{ord(found):04X}" for found in sequence.decode())
            return (
                f"encoding: mojibake {code_points} of {char!a} "
                f"(UTF-8 read once or twice as {' or '.join(MOJIBAKE_CODE_PAGES)}): retype {char!a} and {SAVE_HINT}"
            )
    return None


# ── Command line ──────────────────────────────────────────────────────────────


def main() -> int:
    """Print each offending line of the files in argv and return 1 when there is one."""
    parser: argparse.ArgumentParser = argparse.ArgumentParser(prog="no_broken_encoding")
    parser.add_argument("--ascii", action="store_true", help="reject every non-ASCII byte")
    parser.add_argument("paths", nargs="*", type=Path)
    args: argparse.Namespace = parser.parse_args()
    paths: list[Path] = args.paths
    ascii_only: bool = args.ascii

    problems: list[str] = []
    for path in paths:
        if not path.is_file():
            continue
        data: bytes = path.read_bytes()
        broken: InvalidByte | None = None if ascii_only else _first_invalid_byte(data)
        if broken is not None:
            text: str = f"byte 0x{broken.value:02x} at offset {broken.offset} is not UTF-8: {SAVE_HINT}"
            problems.append(f"{path}:{broken.line}: encoding: {text}")
        for number, line in enumerate(data.splitlines(), start=1):
            problem: str | None = _line_problem(line, ascii_only=ascii_only)
            if problem is not None:
                problems.append(f"{path}:{number}: {problem}")

    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
