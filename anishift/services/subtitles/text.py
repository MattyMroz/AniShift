"""Tag-safe text operations on ASS/SRT event text."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from itertools import accumulate, groupby, pairwise
from typing import Final, Literal

from pysubs2 import Color, SSAStyle

from anishift.text.boundaries import BREAKABLE_SPACES
from anishift.text.gaps import DASHES
from anishift.text.graphemes import split_graphemes
from anishift.text.markers import SPAN_MARKER, span_marker

__all__ = [
    "RE_TAG_BLOCK",
    "MarkerFault",
    "StyledVerse",
    "has_tags_inside_words",
    "is_drawing",
    "is_karaoke",
    "marked_text",
    "marker_fault",
    "marks_a_break",
    "reflow_visible_text",
    "replace_visible_text",
    "restore_markers",
    "styled_verses",
    "visible_text",
    "visible_verses",
]

# ── Constants ─────────────────────────────────────────────────────────────────

RE_TAG_BLOCK: Final[re.Pattern[str]] = re.compile(r"\{[^}]*\}")
"""One ASS override-tag block, ``{...}``."""

_RE_DRAW_TAG: Final[re.Pattern[str]] = re.compile(chr(92) + chr(92) + r"p[1-9]")
"""An ASS ``\\p1``-``\\p9`` tag switching the line into vector-drawing mode."""

_RE_KARAOKE_TAG: Final[re.Pattern[str]] = re.compile(chr(92) + chr(92) + r"[kK][fo]?[0-9]")
"""An ASS ``\\k``, ``\\K``, ``\\kf`` or ``\\ko`` tag timing a karaoke syllable."""

_RE_HTML_TAG: Final[re.Pattern[str]] = re.compile(r"<[^>]+>")
"""One HTML-style formatting tag as found in SRT text."""

_RE_SOFT_BREAKS: Final[re.Pattern[str]] = re.compile(r"\\[Nnh]")
"""ASS line-break and hard-space escapes, normalised to a space."""

_RE_SPACES: Final[re.Pattern[str]] = re.compile(r"\s+")
"""Any whitespace run, collapsed to a single space."""

_RE_LAYOUT_TOKEN: Final[re.Pattern[str]] = re.compile(r"(\{[^}]*\}|<[^>]+>|\\[Nnh]|\r?\n)")
"""Formatting or layout token embedded in subtitle event text."""

_RE_REFLOW_TOKEN: Final[re.Pattern[str]] = re.compile(_RE_LAYOUT_TOKEN.pattern + "|" + BREAKABLE_SPACES.pattern + "|.")
"""Layout tokens, breakable whitespace runs, and individual visible characters."""

_BREAK_TOKENS: Final[frozenset[str]] = frozenset(("\\N", "\\n", "\n", "\r\n"))
"""ASS and SRT line-break tokens."""

_ASS_HARD_SPACE: Final[str] = "\\h"
"""ASS non-breaking hard-space token."""

_MAX_MARKED_BOUNDARIES: Final[int] = 4
"""Most style boundaries of one line, two ranges, sent to the translator as span markers."""

_NEIGHBOUR_BOUNDARIES: Final[int] = 3
"""Boundaries of two ranges standing next to each other, the second opened where the first closes."""

_RE_ANIMATION: Final[re.Pattern[str]] = re.compile(r"\\t\([^()]*(?:\([^()]*\)[^()]*)*\)")
"""ASS ``\\t`` command with its arguments, one nested level of parentheses included."""

_RE_EMPHASIS: Final[re.Pattern[str]] = re.compile(r"\\(?P<letter>[ibus])(?P<value>[0-9]*)(?![a-z0-9])")
"""ASS command setting italic, bold, underline or strikeout; without a value it returns to the style."""

_RE_STYLE_COMMAND: Final[re.Pattern[str]] = re.compile(
    _RE_EMPHASIS.pattern
    + r"|\\(?P<colour>1?c|3c)(?!lip)(?:&?H?(?P<bgr>[0-9A-Fa-f]*)&?)"
    + r"|\\fs(?P<sign>[+-]?)(?P<size>[0-9.]*)(?![a-z])"
    + r"|\\fn(?P<face>[^\\}]*)"
    + r"|\\(?P<reset>r)[^\\}]*"
)
"""ASS command changing an attribute of ``_Look``."""

_RE_HTML_EMPHASIS: Final[re.Pattern[str]] = re.compile(r"<(?P<closing>/?)(?P<letter>[ibus])>", re.IGNORECASE)
"""SRT tag switching italic, bold, underline or strikeout on or off."""

_OPENING_PUNCTUATION: Final[frozenset[str]] = frozenset(("Ps", "Pi"))
"""Unicode categories of brackets and quotes that belong to the word after them."""

_BGR_MASK: Final[int] = 0xFFFFFF
"""Colour bits of an ASS colour value, without its alpha byte."""

type MarkerFault = Literal["missing", "misplaced", "empty", "whole_line"]
"""Why the span markers of a translation were refused and its style boundaries placed by text length."""

type _Edge = Literal["start", "end", "inside", "outside"]
"""Where a source tag sits relative to the word graphemes around it."""

_EDGE_PRIORITY: Final[tuple[_Edge, ...]] = ("start", "end", "inside", "outside")
"""Edge kept when tags from both sides of a verse break meet at one position."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Anchor:
    """One non-visible token anchored before a visible character offset."""

    segment: int
    offset: int
    value: str


@dataclass(frozen=True, slots=True)
class _TextLayout:
    """Visible segments and out-of-band formatting/layout metadata."""

    segments: tuple[str, ...]
    breaks: tuple[str, ...]
    tags: tuple[_Anchor, ...]
    hard_spaces: tuple[_Anchor, ...]


@dataclass(frozen=True, slots=True)
class _Boundary:
    """Source tags sharing one visible position and the word edge that position touches."""

    segment: int
    offset: int
    edge: _Edge
    values: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Look:
    """Style attributes whose change between words separates a speaker, a stressed word or a sign title."""

    emphasis: frozenset[str]
    fill: int
    outline: int
    size: float
    face: str = field(compare=False)

    def differs(self, other: _Look) -> bool:
        """Tell whether two pieces of text look different, their typeface included."""
        return self != other or self.face != other.face


@dataclass(frozen=True, slots=True)
class StyledVerse:
    """One source verse with the break after it, the style in force where it starts and the looks of its text."""

    raw: str
    closing: str
    style: SSAStyle
    looks: tuple[_Look, ...]


@dataclass(frozen=True, slots=True)
class _Marking:
    """Source boundaries that span markers carry, as positions among the graphemes of all verses."""

    cuts: tuple[int, ...]
    ranges: tuple[tuple[int, int], ...]
    opened: frozenset[str] = frozenset()
    seams: frozenset[int] = frozenset()


# ── Texts ─────────────────────────────────────────────────────────────────────


def is_drawing(text: str) -> bool:
    """Tell whether an event's raw text is a vector drawing."""
    return bool(_RE_DRAW_TAG.search(text))


def is_karaoke(text: str) -> bool:
    """Tell whether an event's raw text times karaoke syllables."""
    return bool(_RE_KARAOKE_TAG.search(text))


def visible_text(text: str, *, preserve_hard_spaces: bool = False) -> str:
    """Return the human-visible text of an event as a single line."""
    without_tags = RE_TAG_BLOCK.sub("", text)
    without_html = _RE_HTML_TAG.sub("", without_tags)
    if preserve_hard_spaces:
        without_html = without_html.replace(_ASS_HARD_SPACE, "\u00a0")
    normalised = _RE_SOFT_BREAKS.sub(" ", without_html)
    if preserve_hard_spaces:
        return BREAKABLE_SPACES.sub(" ", normalised).strip()
    return _RE_SPACES.sub(" ", normalised).strip()


def visible_verses(text: str) -> tuple[str, ...]:
    """Return visible source verses while retaining authored line boundaries."""
    layout = _parse_layout(text)
    return tuple(_RE_SPACES.sub(" ", segment).strip() for segment in layout.segments)


def styled_verses(text: str, style: SSAStyle | None = None) -> tuple[StyledVerse, ...]:
    """Return the verses of an event over its ``style``, each with one look for every run of visible text."""
    base: _Look = _style_look(style)
    look: _Look = base
    tokens: list[str] = _RE_LAYOUT_TOKEN.split(text)
    verses: list[StyledVerse] = []
    start: int = 0
    for index in (*(at for at, token in enumerate(tokens) if token in _BREAK_TOKENS), len(tokens)):
        before: SSAStyle = _in_look(style, look)
        looks: list[_Look] = []
        for position, token in enumerate(tokens[start:index], start):
            if position % 2:
                look = _overridden(look, token, base)
            elif token.strip():
                looks.append(look)
        verses.append(
            StyledVerse("".join(tokens[start:index]), "".join(tokens[index : index + 1]), before, tuple(looks))
        )
        start = index + 1
    return tuple(verses)


def has_tags_inside_words(text: str) -> bool:
    """Tell whether tags cut a word, as in a gradient drawn letter by letter."""
    return any(
        boundary.edge == "inside" and not all(map(_is_comment, boundary.values))
        for boundary in _boundaries(_parse_layout(text), merge_verses=False)
    )


def marked_text(text: str, style: SSAStyle | None = None) -> str:
    """Return visible text with up to two ranges that look different from the event's ``style`` as span markers."""
    layout: _TextLayout = _parse_layout(text)
    marking: _Marking | None = _marking(layout, style)
    if marking is None:
        return visible_text(text)
    graphemes: tuple[str, ...] = _graphemes(layout.segments)
    openings: dict[int, str] = {}
    closings: dict[int, str] = {}
    for number, (start, end) in enumerate(marking.ranges, 1):
        openings[_hugged_offset(graphemes, start, closing=False)] = span_marker(number)
        closings[_hugged_offset(graphemes, end, closing=True)] = span_marker(number, closing=True)
    verse_starts: set[int] = set(_segment_starts(layout.segments))
    parts: list[str] = []
    for position, grapheme in enumerate((*graphemes, "")):
        parts.append(closings.get(position, ""))
        parts.append(" " if position in verse_starts else "")
        parts.append(openings.get(position, ""))
        parts.append(grapheme)
    return _RE_SPACES.sub(" ", "".join(parts)).strip()


def marker_fault(text: str, new_text: str, style: SSAStyle | None = None) -> MarkerFault | None:
    """Tell why the span markers of ``new_text`` cannot place the tags of ``text``, or None when none are needed."""
    source: _TextLayout = _parse_layout(text)
    marking: _Marking | None = _marking(source, style)
    if marking is None or visible_text(text) == visible_text(new_text):
        return None
    placed: dict[int, int] | MarkerFault = _marked_positions(source, _parse_layout(new_text), marking)
    return None if isinstance(placed, dict) else placed


def marks_a_break(text: str, new_text: str, style: SSAStyle | None = None) -> bool:
    """Tell whether an intact span marker of ``new_text`` places tags that stand at a verse break of ``text``."""
    source: _TextLayout = _parse_layout(text)
    marking: _Marking | None = _marking(source, style)
    if marking is None or not marking.seams or visible_text(text) == visible_text(new_text):
        return False
    return isinstance(_marked_positions(source, _parse_layout(new_text), marking), dict)


def restore_markers(marked: str, verses: tuple[str, ...]) -> tuple[str, ...]:
    """Re-insert the span markers of ``marked`` into verses re-broken from its marker-free text."""
    if not verses or not SPAN_MARKER.search(marked):
        return verses
    openings: dict[int, str] = {}
    closings: dict[int, str] = {}
    seen: int = 0
    cursor: int = 0
    for match in SPAN_MARKER.finditer(marked):
        seen += sum(not character.isspace() for character in marked[cursor : match.start()])
        bucket: dict[int, str] = closings if match.group(0)[1] == "/" else openings
        bucket[seen] = bucket.get(seen, "") + match.group(0)
        cursor = match.end()
    restored: list[list[str]] = [[] for _ in verses]
    seen = 0
    for index, character in ((index, character) for index, verse in enumerate(verses) for character in verse):
        if character.isspace():
            restored[index].append(character)
            continue
        restored[index].extend((openings.pop(seen, ""), character))
        seen += 1
        restored[index].append(closings.pop(seen, ""))
    restored[-1].extend((*closings.values(), *openings.values()))
    return tuple("".join(parts) for parts in restored)


def replace_visible_text(text: str, new_text: str, style: SSAStyle | None = None, *, guess_breaks: bool = False) -> str:
    """Replace visible text, its tags kept over the event's ``style``; ``guess_breaks`` ignores verse break markers."""
    if visible_text(text) == visible_text(new_text):
        return text
    source = _parse_layout(text)
    target = _parse_layout(new_text)
    tags: tuple[_Anchor, ...] = _placed_tags(source, target, style, guess_breaks=guess_breaks)
    hard_spaces = _map_anchors(source.hard_spaces, source.segments, target.segments)
    rendered = [_render_segment(segment, index, tags, hard_spaces) for index, segment in enumerate(target.segments)]
    breaks = source.breaks if len(source.segments) == len(target.segments) else target.breaks
    return _join_segments(rendered, breaks)


def reflow_visible_text(text: str, verses: tuple[str, ...]) -> str:
    """Replace whitespace-only layout without moving tags relative to visible characters."""
    if is_drawing(text):
        return text
    if visible_text(text) != visible_text(" ".join(verses)):
        msg: str = "Reflow must preserve the visible words"
        raise ValueError(msg)
    boundaries: set[int] = set()
    boundary: int = 0
    for verse in verses[:-1]:
        boundary += len("".join(verse.split()))
        boundaries.add(boundary)
    parts: list[str] = []
    offset: int = 0
    previous_space: bool = False
    for match in _RE_REFLOW_TOKEN.finditer(text):
        token: str = match.group(0)
        space: bool = token in _BREAK_TOKENS or bool(BREAKABLE_SPACES.fullmatch(token))
        if space and offset and not previous_space:
            parts.append("\\N" if offset in boundaries else " ")
        if space:
            previous_space = True
            continue
        if token in {_ASS_HARD_SPACE, "\u00a0", "\u202f"}:
            parts.append(token)
            previous_space = False
            continue
        if RE_TAG_BLOCK.fullmatch(token) or _RE_HTML_TAG.fullmatch(token):
            parts.append(token)
            continue
        previous_space = False
        parts.append(token)
        offset += 1
    return "".join(parts)


# ── Boundaries ────────────────────────────────────────────────────────────────


def _parse_layout(text: str) -> _TextLayout:
    """Parse visible segments without sending formatting tokens downstream."""
    segments: list[str] = [""]
    breaks: list[str] = []
    tags: list[_Anchor] = []
    hard_spaces: list[_Anchor] = []
    cursor = 0
    for match in _RE_LAYOUT_TOKEN.finditer(text):
        segments[-1] += text[cursor : match.start()]
        token = match.group(0)
        offset = _grapheme_count(segments[-1])
        if token in _BREAK_TOKENS:
            breaks.append(token)
            segments.append("")
        elif token == _ASS_HARD_SPACE:
            hard_spaces.append(_Anchor(len(segments) - 1, offset, token))
            segments[-1] += " "
        else:
            tags.append(_Anchor(len(segments) - 1, offset, token))
        cursor = match.end()
    segments[-1] += text[cursor:]
    return _TextLayout(tuple(segments), tuple(breaks), tuple(tags), tuple(hard_spaces))


def _boundaries(layout: _TextLayout, *, merge_verses: bool) -> tuple[_Boundary, ...]:
    """Group source tags by position, across verse breaks when the verses are re-flowed."""
    graphemes: tuple[tuple[str, ...], ...] = tuple(split_graphemes(segment) for segment in layout.segments)
    starts: tuple[int, ...] = _segment_starts(layout.segments)
    boundaries: list[_Boundary] = []
    previous: tuple[int, int] | None = None
    for anchor in layout.tags:
        key: tuple[int, int] = (
            (0, starts[anchor.segment] + anchor.offset) if merge_verses else (anchor.segment, anchor.offset)
        )
        edge: _Edge = _edge(graphemes[anchor.segment], anchor.offset)
        if key == previous:
            last: _Boundary = boundaries[-1]
            edge = min(last.edge, edge, key=_EDGE_PRIORITY.index)
            boundaries[-1] = _Boundary(last.segment, last.offset, edge, (*last.values, anchor.value))
            continue
        boundaries.append(_Boundary(anchor.segment, anchor.offset, edge, (anchor.value,)))
        previous = key
    return tuple(boundaries)


def _edge(graphemes: tuple[str, ...], offset: int) -> _Edge:
    """Tell which side of a source position holds word graphemes."""
    before: bool = offset > 0 and _is_word_grapheme(graphemes[offset - 1])
    after: bool = offset < len(graphemes) and _is_word_grapheme(graphemes[offset])
    if before and after:
        return "inside"
    if after:
        return "start"
    return "end" if before else "outside"


# ── Markings ──────────────────────────────────────────────────────────────────


def _marking(layout: _TextLayout, style: SSAStyle | None) -> _Marking | None:
    """Return the style boundaries of a line that fit the span markers, those at verse breaks only when they fit too."""
    if not layout.tags:
        return None
    starts: tuple[int, ...] = _segment_starts(layout.segments)
    lengths: tuple[int, ...] = tuple(_grapheme_count(segment) for segment in layout.segments)
    interior: tuple[_Boundary, ...] = tuple(
        boundary
        for boundary in _boundaries(layout, merge_verses=False)
        if 0 < boundary.offset < lengths[boundary.segment] and not all(map(_is_comment, boundary.values))
    )
    if any(boundary.edge == "inside" for boundary in interior):
        return None
    looks: tuple[_Look, ...] = _looks(layout, style)
    seams: frozenset[int] = frozenset(
        position for position in starts[1:-1] if 0 < position < len(looks) and looks[position - 1] != looks[position]
    )
    inner: tuple[int, ...] = tuple(starts[boundary.segment] + boundary.offset for boundary in interior)
    if not seams:
        if interior and _switches_off_nothing(interior[0], looks, inner[0]):
            return None
        return _fitted_marking(layout, style, looks, inner)
    whole: _Marking | None = _fitted_marking(layout, style, looks, tuple(sorted({*inner, *seams})), added=True)
    return replace(whole, seams=seams) if whole is not None else _fitted_marking(layout, style, looks, inner)


def _switches_off_nothing(first: _Boundary, looks: tuple[_Look, ...], position: int) -> bool:
    """Tell whether a line's first boundary only repeats a switch-off of an emphasis that is not on."""
    switched_off: bool = any(
        match["value"] == "0" for value in first.values for match in _RE_EMPHASIS.finditer(_still(value))
    )
    return switched_off and looks[position - 1].emphasis <= looks[position].emphasis


def _fitted_marking(
    layout: _TextLayout, style: SSAStyle | None, looks: tuple[_Look, ...], cuts: tuple[int, ...], *, added: bool = False
) -> _Marking | None:
    """Pair boundaries into ranges, or return None when they break the limits of the span markers."""
    if not cuts:
        return None
    opened: frozenset[str] = _opened_at_line_start(looks, cuts, style)
    if opened:
        cuts = (0, *cuts)
    if len(cuts) > _MAX_MARKED_BOUNDARIES:
        return None
    worded: list[bool] = [_has_words(piece) for piece in _pieces(layout.segments, list(cuts))]
    picked: tuple[int, ...] = tuple(range(1, len(worded), 2))
    if len(cuts) == _NEIGHBOUR_BOUNDARIES and not worded[-1]:
        picked = (1, 2)
    if not all(worded[index] for index in picked):
        return None
    if (added or opened) and not any(has for index, has in enumerate(worded) if index not in picked):
        return None
    ends: tuple[int, ...] = (*cuts, len(looks))
    return _Marking(cuts, tuple((ends[index - 1], ends[index]) for index in picked), opened)


def _opened_at_line_start(looks: tuple[_Look, ...], cuts: tuple[int, ...], style: SSAStyle | None) -> frozenset[str]:
    """Return the emphasis a line opens and its first boundary closes, unless the whole line is based on it."""
    closed: frozenset[str] = looks[cuts[0] - 1].emphasis - looks[cuts[0]].emphasis
    reopened: frozenset[str] = frozenset().union(
        *(looks[cut].emphasis - looks[cut - 1].emphasis for cut in cuts[1:] if cut < len(looks))
    )
    if closed <= looks[0].emphasis & looks[-1].emphasis & reopened:
        return frozenset()
    return closed & (looks[0].emphasis - _style_look(style).emphasis)


def _style_look(style: SSAStyle | None) -> _Look:
    """Return the look of text without override tags."""
    base: SSAStyle = SSAStyle() if style is None else style
    switched: dict[str, bool] = {"i": base.italic, "b": base.bold, "u": base.underline, "s": base.strikeout}
    return _Look(
        frozenset(letter for letter, enabled in switched.items() if enabled),
        _bgr(base.primarycolor),
        _bgr(base.outlinecolor),
        float(base.fontsize),
        base.fontname,
    )


def _in_look(style: SSAStyle | None, look: _Look) -> SSAStyle:
    styled: SSAStyle = SSAStyle() if style is None else style.copy()
    styled.italic, styled.bold, styled.underline, styled.strikeout = (letter in look.emphasis for letter in "ibus")
    styled.primarycolor = _colour(look.fill, styled.primarycolor.a)
    styled.outlinecolor = _colour(look.outline, styled.outlinecolor.a)
    styled.fontsize = look.size
    styled.fontname = look.face
    return styled


def _colour(bgr: int, alpha: int) -> Color:
    return Color(bgr & 0xFF, bgr >> 8 & 0xFF, bgr >> 16, alpha)


def _bgr(colour: Color) -> int:
    return colour.b << 16 | colour.g << 8 | colour.r


def _looks(layout: _TextLayout, style: SSAStyle | None) -> tuple[_Look, ...]:
    """Return the look of every grapheme of all verses."""
    base: _Look = _style_look(style)
    starts: tuple[int, ...] = _segment_starts(layout.segments)
    look: _Look = base
    looks: list[_Look] = []
    for anchor in layout.tags:
        looks.extend([look] * (starts[anchor.segment] + anchor.offset - len(looks)))
        look = _overridden(look, anchor.value, base)
    looks.extend([look] * (starts[-1] - len(looks)))
    return tuple(looks)


def _overridden(look: _Look, value: str, base: _Look) -> _Look:
    """Return ``look`` after one formatting token, animated changes left out."""
    html: re.Match[str] | None = _RE_HTML_EMPHASIS.fullmatch(value)
    if html is not None:
        return _emphasized(look, html["letter"].lower(), on=not html["closing"])
    if not value.startswith("{"):
        return look
    for match in _RE_STYLE_COMMAND.finditer(_still(value)):
        if match["reset"]:
            look = base
        elif match["letter"]:
            letter: str = match["letter"]
            look = _emphasized(look, letter, on=int(match["value"]) > 0 if match["value"] else letter in base.emphasis)
        elif match["colour"] == "3c":
            look = replace(look, outline=int(match["bgr"], 16) & _BGR_MASK if match["bgr"] else base.outline)
        elif match["colour"]:
            look = replace(look, fill=int(match["bgr"], 16) & _BGR_MASK if match["bgr"] else base.fill)
        elif match["face"] is not None:
            look = replace(look, face=match["face"].strip() or base.face)
        else:
            look = replace(look, size=_font_size(match["sign"], match["size"], look.size, base.size))
    return look


def _still(value: str) -> str:
    """Return a tag block without its animated commands."""
    return _RE_ANIMATION.sub("", value)


def _emphasized(look: _Look, letter: str, *, on: bool) -> _Look:
    return replace(look, emphasis=look.emphasis | {letter} if on else look.emphasis - {letter})


def _font_size(sign: str, digits: str, current: float, base: float) -> float:
    """Return the size after a font size command; a signed value changes it by tenths, zero returns to the style."""
    try:
        value: float = float(digits)
    except ValueError:
        return base
    if sign:
        value = current * (1 + float(f"{sign}{digits}") / 10)
    return value if value > 0 else base


def _is_comment(value: str) -> bool:
    """Tell whether a tag token is an override block without commands, an invisible comment."""
    return value.startswith("{") and "\\" not in value


def _hugged_offset(graphemes: tuple[str, ...], offset: int, *, closing: bool) -> int:
    """Move a marker over whitespace so it touches the words it wraps."""
    while closing and offset > 0 and graphemes[offset - 1].isspace():
        offset -= 1
    while not closing and offset < len(graphemes) and graphemes[offset].isspace():
        offset += 1
    return offset


# ── Placements ────────────────────────────────────────────────────────────────


def _placed_tags(
    source: _TextLayout, target: _TextLayout, style: SSAStyle | None, *, guess_breaks: bool
) -> tuple[_Anchor, ...]:
    """Place every source tag on the translated text, at the span markers where they are intact."""
    guessed: tuple[_Anchor, ...] = _scaled_tags(source, target)
    marking: _Marking | None = _marking(source, style)
    placed: dict[int, int] | MarkerFault = "missing" if marking is None else _marked_positions(source, target, marking)
    if marking is None or not isinstance(placed, dict):
        return guessed
    if guess_breaks:
        placed = {cut: position for cut, position in placed.items() if cut not in marking.seams}
    source_starts: tuple[int, ...] = _segment_starts(source.segments)
    target_starts: tuple[int, ...] = _segment_starts(target.segments)
    tags: list[tuple[int, str]] = []
    for anchor, guess in zip(source.tags, guessed, strict=True):
        position: int = source_starts[anchor.segment] + anchor.offset
        if position == 0:
            staying, moving = _split_emphasis(anchor.value, marking.opened)
            tags.extend(((0, staying), (placed.get(0, 0), moving)))
            continue
        lower: int = max((place for cut, place in placed.items() if cut <= position), default=0)
        upper: int = min((place for cut, place in placed.items() if cut >= position), default=target_starts[-1])
        tags.append((min(max(target_starts[guess.segment] + guess.offset, lower), upper), anchor.value))
    tags.sort(key=lambda tag: tag[0])
    return tuple(_anchored(offset, value, target_starts) for offset, value in tags if value)


def _anchored(position: int, value: str, starts: tuple[int, ...]) -> _Anchor:
    """Return the anchor of a position counted over all verses."""
    segment: int = max(index for index, start in enumerate(starts[:-1]) if start <= position)
    return _Anchor(segment, position - starts[segment], value)


def _split_emphasis(value: str, letters: frozenset[str]) -> tuple[str, str]:
    """Split a line-start token into what styles the whole line and what switches ``letters`` on."""
    html: re.Match[str] | None = _RE_HTML_EMPHASIS.fullmatch(value)
    if html is not None:
        return ("", value) if html["letter"].lower() in letters else (value, "")
    animated: list[tuple[int, int]] = [match.span() for match in _RE_ANIMATION.finditer(value)]
    moving: list[re.Match[str]] = [
        match
        for match in _RE_EMPHASIS.finditer(value)
        if match["letter"] in letters
        and match["value"].strip("0")
        and not any(start <= match.start() < end for start, end in animated)
    ]
    if not moving:
        return value, ""
    edges: list[int] = [0, *(edge for match in moving for edge in match.span()), len(value)]
    staying: str = "".join(value[start:end] for start, end in zip(edges[::2], edges[1::2], strict=True))
    return "" if staying == "{}" else staying, "{" + "".join(match[0] for match in moving) + "}"


def _scaled_tags(source: _TextLayout, target: _TextLayout) -> tuple[_Anchor, ...]:
    """Place every source tag by its share of the text length, moved to the nearest word edge."""
    boundaries: tuple[_Boundary, ...] = _boundaries(source, merge_verses=len(source.segments) != len(target.segments))
    positions: tuple[_Anchor, ...] = _map_anchors(
        tuple(_Anchor(boundary.segment, boundary.offset, "") for boundary in boundaries),
        source.segments,
        target.segments,
    )
    snapped: list[_Anchor] = []
    for position, boundary in zip(positions, boundaries, strict=True):
        floor: int = snapped[-1].offset if snapped and snapped[-1].segment == position.segment else -1
        snapped.append(_snapped(position, boundary.edge, target.segments, floor))
    positions = tuple(snapped)
    positions = _spread_inside(boundaries, positions, target.segments)
    return _monotonic_anchors(
        tuple(
            _Anchor(position.segment, position.offset, value)
            for boundary, position in zip(boundaries, positions, strict=True)
            for value in boundary.values
        )
    )


def _marked_positions(source: _TextLayout, target: _TextLayout, marking: _Marking) -> dict[int, int] | MarkerFault:
    """Return the translated position of every marked source boundary, or why its span markers are refused."""
    markers: tuple[_Anchor, ...] = tuple(anchor for anchor in target.tags if SPAN_MARKER.fullmatch(anchor.value))
    if not markers:
        return "missing"
    expected: list[str] = [
        span_marker(number + 1, closing=closing) for number in range(len(marking.ranges)) for closing in (False, True)
    ]
    if [anchor.value for anchor in markers] != expected:
        return "misplaced"
    starts: tuple[int, ...] = _segment_starts(target.segments)
    offsets: list[int] = [starts[anchor.segment] + anchor.offset for anchor in markers]
    spans: list[tuple[int, int]] = list(zip(offsets[::2], offsets[1::2], strict=True))
    fault: MarkerFault | None = _span_fault(_graphemes(target.segments), spans)
    if fault is not None:
        return fault
    placed: dict[int, int] = {end: span[1] for (_, end), span in zip(marking.ranges, spans, strict=True)}
    placed.update((start, span[0]) for (start, _), span in zip(marking.ranges, spans, strict=True))
    placed = {cut: placed[cut] for cut in marking.cuts}
    seams: set[int] = set(marking.cuts) - {0}
    parted: bool = bool(seams) and len(marking.cuts) > 1 and marking.seams.issuperset(seams)
    if parted and _loses_a_part(source, target, placed):
        return "misplaced"
    if not _has_unmarked_words(source, marking, marking.cuts) or _has_unmarked_words(
        target, marking, tuple(placed.values())
    ):
        return placed
    second_part: int | None = _second_part(target, marking, spans[0][1])
    return "whole_line" if second_part is None else {marking.cuts[0]: second_part}


def _span_fault(graphemes: tuple[str, ...], spans: list[tuple[int, int]]) -> MarkerFault | None:
    if any(all(map(str.isspace, graphemes[start:end])) for start, end in spans):
        return "empty"
    cuts_a_word: bool = any(_edge(graphemes, offset) == "inside" for span in spans for offset in span)
    return "misplaced" if cuts_a_word else None


def _loses_a_part(source: _TextLayout, target: _TextLayout, placed: dict[int, int]) -> bool:
    """Tell whether a source part between the boundaries keeps none of the translated words."""
    before: list[tuple[str, ...]] = _pieces(source.segments, list(placed))
    after: list[tuple[str, ...]] = _pieces(target.segments, list(placed.values()))
    return any(_has_words(part) and not _has_words(kept) for part, kept in zip(before, after, strict=True))


def _second_part(target: _TextLayout, marking: _Marking, end: int) -> int | None:
    """Return where the second of two parts swapped around a verse break starts, or None when nothing follows."""
    if len(marking.cuts) != 1 or marking.cuts[0] not in marking.seams:
        return None
    graphemes: tuple[str, ...] = _graphemes(target.segments)
    start: int | None = next((i for i in range(end, len(graphemes)) if _is_word_grapheme(graphemes[i])), None)
    while start is not None and start > end and _leads_a_part(graphemes[start - 1]):
        start -= 1
    return None if start is None else _hugged_offset(graphemes, start, closing=False)


def _leads_a_part(grapheme: str) -> bool:
    """Tell whether a grapheme before a word opens its line: a speaker dash, a bracket, a quote or a space."""
    return grapheme.isspace() or grapheme in DASHES or unicodedata.category(grapheme[0]) in _OPENING_PUNCTUATION


def _has_unmarked_words(layout: _TextLayout, marking: _Marking, cuts: tuple[int, ...]) -> bool:
    """Tell whether any word grapheme lies outside the ranges once their boundaries stand at ``cuts``."""
    marked: set[int] = {marking.cuts.index(start) + 1 for start, _ in marking.ranges}
    return any(
        _has_words(piece) for index, piece in enumerate(_pieces(layout.segments, list(cuts))) if index not in marked
    )


def _graphemes(segments: tuple[str, ...]) -> tuple[str, ...]:
    """Return the graphemes of all verses in one run."""
    return tuple(grapheme for segment in segments for grapheme in split_graphemes(segment))


def _pieces(segments: tuple[str, ...], cuts: list[int]) -> list[tuple[str, ...]]:
    """Return the graphemes between consecutive global ``cuts`` across all verses."""
    graphemes: tuple[str, ...] = _graphemes(segments)
    return [graphemes[start:end] for start, end in pairwise((0, *cuts, len(graphemes)))]


def _has_words(graphemes: tuple[str, ...]) -> bool:
    """Tell whether a grapheme run holds at least one word grapheme."""
    return any(_is_word_grapheme(grapheme) for grapheme in graphemes)


def _map_anchors(
    anchors: tuple[_Anchor, ...],
    source: tuple[str, ...],
    target: tuple[str, ...],
) -> tuple[_Anchor, ...]:
    """Map source offsets monotonically onto translated visible segments."""
    if len(source) == len(target):
        return tuple(_map_within_segment(anchor, source, target) for anchor in anchors)
    return tuple(_map_globally(anchor, source, target) for anchor in anchors)


def _map_within_segment(
    anchor: _Anchor,
    source: tuple[str, ...],
    target: tuple[str, ...],
) -> _Anchor:
    """Map one anchor proportionally inside the corresponding verse."""
    source_length = _grapheme_count(source[anchor.segment])
    target_length = _grapheme_count(target[anchor.segment])
    offset = _scaled_offset(anchor.offset, source_length, target_length)
    return _Anchor(anchor.segment, offset, anchor.value)


def _map_globally(
    anchor: _Anchor,
    source: tuple[str, ...],
    target: tuple[str, ...],
) -> _Anchor:
    """Map one anchor across layouts with different verse counts."""
    source_offset = sum(_grapheme_count(segment) for segment in source[: anchor.segment]) + anchor.offset
    target_offset = _scaled_offset(
        source_offset,
        sum(_grapheme_count(segment) for segment in source),
        sum(_grapheme_count(segment) for segment in target),
    )
    consumed = 0
    for segment_index, segment in enumerate(target):
        boundary = consumed + _grapheme_count(segment)
        if target_offset <= boundary or segment_index == len(target) - 1:
            return _Anchor(segment_index, target_offset - consumed, anchor.value)
        consumed = boundary
    return _Anchor(0, 0, anchor.value)


def _scaled_offset(offset: int, source_length: int, target_length: int) -> int:
    """Scale one bounded grapheme offset onto another string length."""
    if source_length <= 0:
        return 0
    return min(target_length, round(offset * target_length / source_length))


def _snapped(anchor: _Anchor, edge: _Edge, target: tuple[str, ...], floor: int) -> _Anchor:
    """Move a mapped tag out of a translated word unless it sat inside a source word, staying past ``floor``."""
    spans: tuple[tuple[int, int], ...] = _word_spans(target[anchor.segment])
    if edge == "inside" or not spans or not 0 < anchor.offset < _grapheme_count(target[anchor.segment]):
        return anchor
    offset: int
    if edge == "start":
        offset = _opening_boundary(anchor.offset, spans, floor)
    elif edge == "end":
        offset = _closing_boundary(anchor.offset, spans)
    else:
        offset = _nearest_boundary(anchor.offset, spans)
    return _Anchor(anchor.segment, offset, anchor.value)


def _spread_inside(
    boundaries: tuple[_Boundary, ...],
    anchors: tuple[_Anchor, ...],
    target: tuple[str, ...],
) -> tuple[_Anchor, ...]:
    """Give consecutive in-word effect tags distinct translated graphemes wherever the room allows."""
    spread: list[_Anchor] = list(anchors)
    end: int = 0
    runs: groupby[tuple[bool, int], tuple[_Boundary, _Anchor]] = groupby(
        zip(boundaries, anchors, strict=True), key=lambda pair: (pair[0].edge == "inside", pair[1].segment)
    )
    for (inside, segment), run in runs:
        start: int = end
        end = start + len(tuple(run))
        if not inside:
            continue
        lower: int = anchors[start - 1].offset if start and anchors[start - 1].segment == segment else 0
        upper: int = (
            anchors[end].offset
            if end < len(anchors) and anchors[end].segment == segment
            else _grapheme_count(target[segment])
        )
        offsets: list[int] = _spread([anchor.offset for anchor in anchors[start:end]], lower, upper)
        spread[start:end] = [_Anchor(segment, offset, "") for offset in offsets]
    return tuple(spread)


def _spread(offsets: list[int], lower: int, upper: int) -> list[int]:
    """Make offsets strictly increasing between ``lower`` and ``upper``, or spread them evenly when room is short."""
    room: int = upper - lower - 1
    if room <= 0:
        return [min(max(offset, lower), upper) for offset in offsets]
    if len(offsets) > room:
        return [lower + 1 + index * room // len(offsets) for index in range(len(offsets))]
    spread: list[int] = []
    previous: int = lower
    for index, offset in enumerate(offsets):
        previous = min(max(offset, previous + 1), upper - len(offsets) + index)
        spread.append(previous)
    return spread


def _monotonic_anchors(anchors: tuple[_Anchor, ...]) -> tuple[_Anchor, ...]:
    """Keep source tag order when several ranges collapse onto one word."""
    offsets: dict[int, int] = {}
    ordered: list[_Anchor] = []
    for anchor in anchors:
        offset = max(anchor.offset, offsets.get(anchor.segment, 0))
        offsets[anchor.segment] = offset
        ordered.append(_Anchor(anchor.segment, offset, anchor.value))
    return tuple(ordered)


def _word_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Return grapheme spans of each whitespace-separated word without its outer punctuation."""
    spans: list[tuple[int, int]] = []
    index: int = 0
    for _, group in groupby(split_graphemes(text), key=str.isspace):
        token: tuple[str, ...] = tuple(group)
        letters: list[int] = [index + offset for offset, grapheme in enumerate(token) if _is_word_grapheme(grapheme)]
        if letters:
            spans.append((letters[0], letters[-1] + 1))
        index += len(token)
    return tuple(spans)


def _is_word_grapheme(grapheme: str) -> bool:
    """Tell whether a grapheme is part of a word rather than whitespace or punctuation."""
    return not grapheme.isspace() and not unicodedata.category(grapheme[0]).startswith("P")


def _opening_boundary(offset: int, spans: tuple[tuple[int, int], ...], floor: int) -> int:
    """Snap an opening tag to the start of its containing or next word that lies past ``floor``."""
    for start, end in spans:
        if start > floor and (offset <= start or offset < end):
            return start
    return next((start for start, end in spans if offset <= start or offset < end), spans[-1][0])


def _closing_boundary(offset: int, spans: tuple[tuple[int, int], ...]) -> int:
    """Snap a closing tag to the end of its containing or preceding word."""
    previous_end: int = 0
    for start, end in spans:
        if offset <= start:
            return previous_end
        if offset <= end:
            return end
        previous_end = end
    return spans[-1][1]


def _nearest_boundary(offset: int, spans: tuple[tuple[int, int], ...]) -> int:
    """Snap a tag inside a word to that word's nearer edge."""
    for start, end in spans:
        if start < offset < end:
            return start if offset - start <= end - offset else end
    return offset


def _segment_starts(segments: tuple[str, ...]) -> tuple[int, ...]:
    """Return the global grapheme offset where every verse starts."""
    return tuple(accumulate((_grapheme_count(segment) for segment in segments), initial=0))


# ── Verses ────────────────────────────────────────────────────────────────────


def _render_segment(
    text: str,
    segment_index: int,
    tags: tuple[_Anchor, ...],
    hard_spaces: tuple[_Anchor, ...],
) -> str:
    """Insert mapped tags and hard spaces into one translated verse."""
    graphemes = split_graphemes(text)
    tag_map: dict[int, list[str]] = {}
    for anchor in tags:
        if anchor.segment == segment_index:
            tag_map.setdefault(anchor.offset, []).append(anchor.value)
    hard_offsets = [anchor.offset for anchor in hard_spaces if anchor.segment == segment_index]
    replacements: set[int] = _hard_space_positions(graphemes, hard_offsets)
    parts: list[str] = []
    for offset in range(len(graphemes) + 1):
        parts.extend(tag_map.get(offset, ()))
        if offset < len(graphemes):
            parts.append("\\h" if offset in replacements else graphemes[offset])
    return "".join(parts)


def _hard_space_positions(graphemes: tuple[str, ...], offsets: list[int]) -> set[int]:
    """Choose nearest whitespace replacements without splitting target words."""
    spaces = [index for index, grapheme in enumerate(graphemes) if grapheme.isspace()]
    replacements: set[int] = set()
    for offset in offsets:
        available = [index for index in spaces if index not in replacements]
        if available:
            replacements.add(min(available, key=lambda index: abs(index - offset)))
    return replacements


def _grapheme_count(text: str) -> int:
    """Count extended grapheme clusters, the safe insertion boundaries."""
    return len(split_graphemes(text))


def _join_segments(segments: list[str], breaks: tuple[str, ...]) -> str:
    """Join rendered segments with their selected authored break tokens."""
    parts: list[str] = []
    for index, segment in enumerate(segments):
        if index:
            parts.append(breaks[index - 1])
        parts.append(segment)
    return "".join(parts)
