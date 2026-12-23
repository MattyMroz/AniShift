"""Split a displayed sign into the parts its source draws apart, each translated and laid out on its own."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Final

from anishift.services.subtitles.classifier import sung
from anishift.services.subtitles.fuzzy import nor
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

_LABEL_WORDS: Final[int] = 5
"""Most words of a label ending in a colon at the start of a list item."""

_RE_OPEN_END: Final[re.Pattern[str]] = re.compile(
    r"(?:[,;&-]|['\u2019]s|\b(?:a|an|the|of|in|on|at|by|for|from|with|to|into|as|than|that|who|which|and|or|but|nor"
    r"|my|your|his|her|its|our|their))$",
    re.IGNORECASE,
)
"""End of a line whose sentence runs on: a comma, a hyphen, a possessive or an English linking word."""

_RE_LINKING_START: Final[re.Pattern[str]] = re.compile(r"(?:And|Or|But|Nor|Shall|Who)\b")
"""Capitalized word that continues a title rather than opens one."""

_RE_LIST_ITEM: Final[re.Pattern[str]] = re.compile(r"[•·*▪■●◆○–—-]|\(?\d+[.)]\s")
"""Bullet, dash or number opening a list item."""

_RE_INDENT: Final[re.Pattern[str]] = re.compile(r"\s*((?:\\h)*)\s*")
"""Spaces and hard spaces a line starts with."""

_FINISHED_ENDS: Final[str] = SENTENCE_ENDINGS + ':)]”"'
"""Last characters of a finished line."""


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
    starts: list[int] = [below[0] for above, below in pairwise(blocks) if _opens_a_part(verses, above[-1], below[0])]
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


def _opens_a_part(verses: Sequence[StyledVerse], above: int, below: int) -> bool:
    if below - above > 1:
        return True
    before, after = verses[above].looks, verses[below].looks
    returns: bool = before != after and not after[-1].differs(before[-1])
    ended, opened = visible_text(verses[above].raw), visible_text(verses[below].raw)
    return nor(_stands_apart(ended, opened), _MEDIUM * (not returns)) >= nor(_runs_on(ended, opened), _MEDIUM * returns)


def _list_items(verses: Sequence[StyledVerse], block: Sequence[int]) -> list[int]:
    lines: list[str] = [visible_text(verses[index].raw) for index in block]
    prose: bool = any(map(_continues, lines[1:])) and any(line[-1] in SENTENCE_ENDINGS for line in lines)
    widest: int = max(map(len, lines))
    items: list[int] = []
    for index, (ended, opened) in zip(block[1:], pairwise(lines), strict=True):
        wrapped: bool = prose and len(f"{ended} {opened.split()[0]}") > widest
        paragraph: float = nor(_NEARLY_ALL * (ended[-1] in SENTENCE_ENDINGS), _MEDIUM * wrapped)
        if _stands_apart(ended, opened) > nor(_runs_on(ended, opened), paragraph):
            items.append(index)
    return items


def _stands_apart(ended: str, opened: str) -> float:
    label: bool = any(word.endswith(":") for word in opened.split()[:_LABEL_WORDS])
    return nor(
        _MUCH * label,
        _NEARLY_ALL * bool(_RE_LIST_ITEM.match(opened)),
        _MEDIUM * (ended[-1] in _FINISHED_ENDS),
        _LITTLE * (not _continues(opened)),
    )


def _runs_on(ended: str, opened: str) -> float:
    return nor(_NEARLY_ALL * bool(_RE_OPEN_END.search(ended)), _MEDIUM * _continues(opened))


def _continues(opened: str) -> bool:
    return opened[0].islower() or bool(_RE_LINKING_START.match(opened))
