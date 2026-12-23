"""Split a displayed sign into the parts its source draws apart, each translated and laid out on its own."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Final

from anishift.services.subtitles.classifier import sung
from anishift.services.subtitles.fuzzy import fall, nor, rise
from anishift.services.subtitles.text import (
    has_tags_inside_words,
    is_drawing,
    is_karaoke,
    styled_verses,
    visible_text,
)
from anishift.text.boundaries import SENTENCE_ENDINGS

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pysubs2 import SSAEvent, SSAStyle

    from anishift.services.subtitles.text import StyledVerse

__all__ = ["PART_SEPARATOR", "SignPart", "sign_parts"]

# ── Constants ─────────────────────────────────────────────────────────────────

PART_SEPARATOR: Final[str] = "\n"
"""Character between the translated parts of one sign."""

_LITTLE: Final[float] = 0.25
"""Weight of evidence that decides only when nothing speaks against it."""

_MEDIUM: Final[float] = 0.5
"""Weight of evidence that needs support against its equal."""

_MUCH: Final[float] = 0.7
"""Weight of evidence that yields only to a line plainly left open."""

_NEARLY_ALL: Final[float] = 0.85
"""Weight of evidence that yields only to several others together."""

_FULL_LINE: Final[tuple[float, float]] = (0.85, 1.0)
"""Share of the widest line that a line with the next word added takes when its break changes from chosen to forced."""

_SMALL_STARTS: Final[tuple[float, float]] = (0.4, 0.9)
"""Share of lines starting with a small letter over which such a start stops telling that a sentence runs on."""

_LABEL_WORDS: Final[int] = 5
"""Most words of a label ending in a colon at the start of a list item."""

_RE_OPEN_WORD: Final[re.Pattern[str]] = re.compile(
    "a|an|the|of|from|into|as|than|who|which|and|or|but|nor|my|your|its|our|their"
)
"""English word no sentence ends with."""

_RE_LINKING_WORD: Final[re.Pattern[str]] = re.compile(_RE_OPEN_WORD.pattern + "|in|on|at|by|for|with|to|his|her")
"""Word a title writes in small letters; the last ones may also end a sentence."""

_RE_OPEN_MARK: Final[re.Pattern[str]] = re.compile(r"(?:[,;&-]|['\u2019]s)$")
"""Comma, hyphen or possessive that leaves a line open."""

_RE_LINKING_START: Final[re.Pattern[str]] = re.compile(r"(?:And|Or|But|Nor|Shall|Who)\b")
"""Capitalized word that continues a title rather than opens one."""

_RE_WORD: Final[re.Pattern[str]] = re.compile(r"[^\W\d_]+")
"""Run of letters."""

_RE_ASIDE: Final[re.Pattern[str]] = re.compile(r"\([^)]*\)")
"""Text in brackets, written in small letters in any title."""

_RE_LIST_ITEM: Final[re.Pattern[str]] = re.compile(r"[•·*▪■●◆○–—-]|\(?\d+[.)]\s")
"""Bullet, dash or number opening a list item."""

_RE_INDENT: Final[re.Pattern[str]] = re.compile(r"\s*((?:\\h)*)\s*")
"""Spaces and hard spaces a line starts with."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class SignPart:
    """Raw source lines translated together, the style in force where they start, their indent and the break after."""

    text: str
    style: SSAStyle | None
    indent: str = ""
    closing: str = ""


# ── Parts ─────────────────────────────────────────────────────────────────────


def sign_parts(event: SSAEvent, style: SSAStyle | None, *, restyled: str | None = None) -> tuple[SignPart, ...]:
    """Return the parts of a sign in source order, cut from its ``restyled`` text; one part holds all of its text."""
    drawn: str = event.text if restyled is None else restyled
    whole: tuple[SignPart, ...] = (SignPart(drawn, style),)
    if sung(event) or is_karaoke(event.text) or is_drawing(event.text) or has_tags_inside_words(event.text):
        return whole
    verses: tuple[StyledVerse, ...] = styled_verses(event.text, style)
    blocks: list[list[int]] = _blocks(verses)
    frame: float = max((_width(verse, visible_text(verse.raw)) for verse in verses if verse.looks), default=0.0) or 1.0
    starts: list[int] = [
        below[0]
        for above, below in pairwise(blocks)
        if below[0] - above[-1] > 1 or _opens_a_part(verses[above[-1]], verses[below[0]], frame)
    ]
    if not starts:
        return whole
    starts.extend(line for block in blocks for line in _list_items(verses, block))
    cut: tuple[StyledVerse, ...] = styled_verses(drawn, style)
    return tuple(_part(cut[start:end]) for start, end in pairwise((0, *sorted(starts), len(cut))))


def _blocks(verses: Sequence[StyledVerse]) -> list[list[int]]:
    blocks: list[list[int]] = []
    for index, verse in enumerate(verses):
        if not verse.looks:
            continue
        if blocks and blocks[-1][-1] == index - 1 and not verse.looks[0].differs(verses[index - 1].looks[-1]):
            blocks[-1].append(index)
        else:
            blocks.append([index])
    return blocks


def _part(verses: Sequence[StyledVerse]) -> SignPart:
    last: int = max(index for index, verse in enumerate(verses) if verse.looks)
    raw: str = "".join(verse.raw.lstrip() + verse.closing for verse in verses[:last]) + verses[last].raw.lstrip()
    indent: re.Match[str] | None = _RE_INDENT.match(raw)
    closing: str = verses[last].closing + "".join(verse.raw + verse.closing for verse in verses[last + 1 :])
    return SignPart(_RE_INDENT.sub("", raw, count=1), verses[0].style, indent[1] if indent else "", closing)


# ── Evidence ──────────────────────────────────────────────────────────────────


def _opens_a_part(above: StyledVerse, below: StyledVerse, frame: float) -> bool:
    ended, opened = visible_text(above.raw), visible_text(below.raw)
    finished: bool = ended[-1] in SENTENCE_ENDINGS + ":"
    labelled: bool = above.looks[0].differs(above.looks[-1])
    accented: bool = not finished and not labelled and not below.looks[-1].differs(above.looks[-1])
    apart: float = nor(
        _item(opened),
        _MEDIUM * (not accented),
        _MEDIUM * finished,
        _LITTLE * (_capitalized(opened) and _in_sentence_case(opened)),
    )
    runs_on: float = nor(
        _left_open(ended),
        _MEDIUM * accented,
        (_MEDIUM if _in_sentence_case(ended) else _LITTLE) * _continues(opened),
        _LITTLE * rise(_width(above, _with_next_word(ended, opened)) / frame, *_FULL_LINE),
    )
    return apart >= runs_on


def _list_items(verses: Sequence[StyledVerse], block: Sequence[int]) -> list[int]:
    lines: list[str] = [visible_text(verses[index].raw) for index in block]
    seams: list[tuple[str, str]] = list(pairwise(lines))
    widest: int = max(map(len, lines))
    full: list[float] = [rise(len(_with_next_word(*seam)) / widest, *_FULL_LINE) for seam in seams]
    small: int = sum(map(_continues, lines))
    text: bool = any(map(_in_sentence_case, lines))
    prose: bool = any(line[-1] in SENTENCE_ENDINGS for line in lines) and (
        0 < small < len(lines) or " ".join(lines).isupper()
    )
    indents: list[bool] = [_indented(verses[index]) for index in block]
    items: list[int] = []
    for index, (ended, opened), filled in zip(block[1:], seams, full, strict=True):
        wrapped: float = filled * sum(full) / len(full)
        name: bool = _in_sentence_case(ended) and _capitalized(opened) and not _in_sentence_case(opened)
        finished: bool = ended[-1] in SENTENCE_ENDINGS
        apart: float = nor(
            _LITTLE,
            _item(opened),
            _MEDIUM * (1.0 - wrapped),
            _MEDIUM * (ended[-1] == ":" or (finished and not text)),
            _LITTLE * (_capitalized(opened) and _in_sentence_case(opened)),
            _MUCH * (any(indents) and not _indented(verses[index]) and _capitalized(opened)),
        )
        runs_on: float = nor(
            _left_open(ended),
            _NEARLY_ALL * ended.endswith(" that"),
            _NEARLY_ALL * (finished and text),
            _MUCH * _continues(opened) * fall(small / len(lines), *_SMALL_STARTS),
            _LITTLE * wrapped * (not finished),
            _MEDIUM * wrapped * (prose and not finished),
            _LITTLE * wrapped * name,
        )
        if apart >= runs_on:
            items.append(index)
    return items


def _item(opened: str) -> float:
    label: bool = any(word.endswith(":") for word in opened.split()[:_LABEL_WORDS])
    return nor(_MUCH * label, _NEARLY_ALL * bool(_RE_LIST_ITEM.match(opened)))


def _left_open(ended: str) -> float:
    last: str = ended.rsplit(maxsplit=1)[-1]
    if _RE_OPEN_WORD.fullmatch(last if len(last) == 1 else last.casefold()) or _RE_OPEN_MARK.search(ended):
        return _NEARLY_ALL
    return _MEDIUM * bool(_RE_LINKING_WORD.fullmatch(last))


def _continues(opened: str) -> bool:
    letters: re.Match[str] | None = _RE_WORD.search(opened.split(maxsplit=1)[0])
    return bool(_RE_LINKING_START.match(opened)) or (letters is not None and letters[0][0].islower())


def _capitalized(opened: str) -> bool:
    return opened[0].isupper()


def _in_sentence_case(line: str) -> bool:
    words: list[str] = _RE_WORD.findall(_RE_ASIDE.sub("", line))
    small: bool = any(len(word) > 1 and word[0].islower() and not _RE_LINKING_WORD.fullmatch(word) for word in words)
    return small and len(line.split()) > 1


def _indented(verse: StyledVerse) -> bool:
    indent: re.Match[str] | None = _RE_INDENT.match(verse.raw)
    return bool(indent and indent[1])


# ── Widths ────────────────────────────────────────────────────────────────────


def _width(verse: StyledVerse, text: str) -> float:
    return len(text) * verse.looks[-1].size


def _with_next_word(ended: str, opened: str) -> str:
    return f"{ended} {opened.split(maxsplit=1)[0]}"
