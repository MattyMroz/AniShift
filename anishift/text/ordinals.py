"""Polish numbers of episodes, chapters and parts, as figures for the screen and as words for the narrator."""

from __future__ import annotations

import re
from collections import Counter
from typing import Final

from anishift.text.markers import SPAN_MARKER

__all__ = ["numbers_as_figures", "numbers_as_words"]

# ── Constants ─────────────────────────────────────────────────────────────────

_MASCULINE: Final[str] = "odcinek|epizod|rozdział|tom|akt|sezon|test"
"""Title words that take a masculine ordinal."""

_FEMININE: Final[str] = "część|księga"
"""Title words that take a feminine ordinal."""

_THOUSAND: Final[int] = 1000
"""Number with its own ordinal, and the word before every larger one."""

_LARGEST: Final[int] = 1999
"""Largest number written in words; the narrator reads a larger one as figures."""

_UNITS: Final[tuple[str, ...]] = (
    "pierwszy",
    "drugi",
    "trzeci",
    "czwarty",
    "piąty",
    "szósty",
    "siódmy",
    "ósmy",
    "dziewiąty",
    "dziesiąty",
    "jedenasty",
    "dwunasty",
    "trzynasty",
    "czternasty",
    "piętnasty",
    "szesnasty",
    "siedemnasty",
    "osiemnasty",
    "dziewiętnasty",
)
"""Masculine ordinals from 1 to 19."""

_TENS: Final[tuple[str, ...]] = (
    "dwudziesty",
    "trzydziesty",
    "czterdziesty",
    "pięćdziesiąty",
    "sześćdziesiąty",
    "siedemdziesiąty",
    "osiemdziesiąty",
    "dziewięćdziesiąty",
)
"""Masculine ordinals of the tens from 20 to 90."""

_HUNDREDS: Final[tuple[str, ...]] = (
    "sto",
    "dwieście",
    "trzysta",
    "czterysta",
    "pięćset",
    "sześćset",
    "siedemset",
    "osiemset",
    "dziewięćset",
)
"""Cardinals of the hundreds, which stay cardinal before a smaller ordinal."""

_ROUND_HUNDREDS: Final[tuple[str, ...]] = (
    "setny",
    "dwusetny",
    "trzechsetny",
    "czterechsetny",
    "pięćsetny",
    "sześćsetny",
    "siedemsetny",
    "osiemsetny",
    "dziewięćsetny",
)
"""Masculine ordinals of the round hundreds."""

_NUMBERED_TITLE: Final[re.Pattern[str]] = re.compile(
    rf"\b(?P<title>(?P<feminine>{_FEMININE})|{_MASCULINE})\s+(?P<number>[1-9][0-9]{{0,3}})"
    r"(?![\w%]|[.,:][0-9]|\s*[-‑–—−~〜/]\s*[0-9])",  # noqa: RUF001 - every dash a range is written with
    re.IGNORECASE,
)
"""A title word followed by a whole number in figures, not by a range, a fraction or a label such as ``12A``."""

_FIGURES: Final[re.Pattern[str]] = re.compile(r"(?<![0-9])[0-9]{1,4}(?![0-9])")
"""One whole number short enough to be a number of a title."""

_TITLE: Final[re.Pattern[str]] = re.compile(
    rf"\b(?:(?P<feminine>{_FEMININE})|{_MASCULINE})(?:\s|{SPAN_MARKER.pattern})+", re.IGNORECASE
)
"""A title word with the space and the style markers before its number."""


# ── Numbers ───────────────────────────────────────────────────────────────────


def numbers_as_words(text: str) -> str:
    """Write the number after every title word as an ordinal, so the narrator declines it."""
    return _NUMBERED_TITLE.sub(_worded, text)


def numbers_as_figures(text: str, source: str) -> str:
    """Write the ordinal after a title word in figures when *source* shows that number and *text* lost it."""
    missing: list[int] = _lost_numbers(text, source)
    written: list[str] = []
    done: int = 0
    for title in _TITLE.finditer(text):
        # The larger number first, because "dwudziesty" also begins "dwudziesty pierwszy".
        for number in sorted(missing, reverse=True):
            ordinal: str = _feminine(_ordinal(number)) if title["feminine"] else _ordinal(number)
            words: re.Match[str] | None = re.compile(rf"{r'\s+'.join(ordinal.split())}\b", re.IGNORECASE).match(
                text, title.end()
            )
            if words is not None:
                written += [text[done : title.end()], str(number)]
                done = words.end()
                missing.remove(number)
                break
    return "".join([*written, text[done:]])


def _lost_numbers(text: str, source: str) -> list[int]:
    shown: Counter[int] = Counter(_numbers(text))
    lost: list[int] = []
    for number in _numbers(source):
        if shown[number]:
            shown[number] -= 1
        elif 1 <= number <= _LARGEST:
            lost.append(number)
    return lost


def _numbers(text: str) -> list[int]:
    return [int(figures) for figures in _FIGURES.findall(SPAN_MARKER.sub("", text))]


def _worded(match: re.Match[str]) -> str:
    number: int = int(match["number"])
    if number > _LARGEST:
        return match[0]
    ordinal: str = _ordinal(number)
    return f"{match['title']} {_feminine(ordinal) if match['feminine'] else ordinal}"


def _ordinal(number: int) -> str:
    if number > _THOUSAND:
        return f"tysiąc {_ordinal(number - _THOUSAND)}"
    if number == _THOUSAND:
        return "tysięczny"
    hundreds, rest = divmod(number, 100)
    if not rest:
        return _ROUND_HUNDREDS[hundreds - 1]
    prefix: str = f"{_HUNDREDS[hundreds - 1]} " if hundreds else ""
    if rest <= len(_UNITS):
        return f"{prefix}{_UNITS[rest - 1]}"
    tens, units = divmod(rest, 10)
    return f"{prefix}{_TENS[tens - 2]}{f' {_UNITS[units - 1]}' if units else ''}"


def _feminine(ordinal: str) -> str:
    irregular: dict[str, str] = {"drugi": "druga", "trzeci": "trzecia"}
    return " ".join(irregular.get(word, f"{word[:-1]}a" if word.endswith("y") else word) for word in ordinal.split())
