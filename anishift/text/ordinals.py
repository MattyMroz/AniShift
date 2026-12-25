"""Polish numbers of episodes, chapters and parts, as figures for the screen and as words for the narrator."""

from __future__ import annotations

import re
from typing import Final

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
    rf"\b(?P<title>(?P<feminine>{_FEMININE})|{_MASCULINE})\s+(?P<number>[1-9][0-9]*)(?![0-9]|[.,:/-][0-9])",
    re.IGNORECASE,
)
"""A title word followed by a whole number in figures."""


# ── Numbers ───────────────────────────────────────────────────────────────────


def numbers_as_words(text: str) -> str:
    """Write the number after every title word as an ordinal, so the narrator declines it."""
    return _NUMBERED_TITLE.sub(_worded, text)


def numbers_as_figures(text: str, source: str) -> str:
    """Write the ordinal after every title word in figures when *source* has that number in figures."""
    figures: set[int] = {int(found) for found in re.findall(r"[0-9]+", source)}
    ordinals: dict[int, str] = {number: _ordinal(number) for number in figures if 1 <= number <= _LARGEST}
    for number, ordinal in sorted(ordinals.items(), key=lambda pair: len(pair[1].split()), reverse=True):
        for titles, form in ((_MASCULINE, ordinal), (_FEMININE, _feminine(ordinal))):
            words: str = r"\s+".join(form.split())
            text = re.sub(rf"\b({titles})(\s+){words}\b", rf"\g<1>\g<2>{number}", text, flags=re.IGNORECASE)
    return text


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
