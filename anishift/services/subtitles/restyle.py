"""Owner's dialogue font and the dialogue and sign styles drawn with it."""

from __future__ import annotations

import re
from collections import Counter
from copy import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from pysubs2 import Color, SSAStyle

from anishift.errors import ErrorCode, ErrorContext
from anishift.services.fonts import FontFace, letter_shape, polish_missing, read_faces
from anishift.services.fonts.index import family_name
from anishift.services.subtitles.classifier import sung
from anishift.services.subtitles.errors import SubtitleError
from anishift.services.subtitles.fuzzy import nor, rise
from anishift.services.subtitles.geometry import RenderProfile, drawn_faces
from anishift.services.subtitles.text import RE_TAG_BLOCK, is_drawing, is_karaoke

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from pysubs2 import SSAEvent, SSAFile

    from anishift.services.fonts import FontIndex, FontMatch, LetterShape
    from anishift.services.subtitles.types import Decision, LayoutReport

__all__ = [
    "DialogueFont",
    "clone_source",
    "drop_dialogue_colors",
    "restyle_dialogue",
    "restyle_signs",
    "with_family",
]

# ── Constants ─────────────────────────────────────────────────────────────────

_CLONE_LABEL: Final[str] = "dialog"
"""Word in the parenthesized suffix of a style cloned for the dialogue font, numbered from 2 when a name is taken."""

_BOLD_WEIGHT: Final[int] = 600
"""Smallest weight class libass treats as bold when it matches a face to a style."""

_MPV_HEIGHT: Final[float] = 720.0
"""Window height at which mpv sizes text subtitles, borders, shadows and margins."""

_MPV_SIZE: Final[float] = 51.0
"""Font size of the owner's mpv text subtitles at ``_MPV_HEIGHT``."""

_MPV_BORDER: Final[float] = 2.0
"""Border width of the owner's mpv text subtitles at ``_MPV_HEIGHT``."""

_MPV_SHADOW: Final[float] = 1.25
"""Shadow offset of the owner's mpv text subtitles at ``_MPV_HEIGHT``."""

_MPV_MARGIN_Y: Final[float] = 44.0
"""Bottom margin of the owner's mpv text subtitles at ``_MPV_HEIGHT``."""

_MPV_TEXT: Final[Color] = Color(255, 255, 255, 0)
"""Opaque white text of the owner's mpv subtitles."""

_MPV_EDGE: Final[Color] = Color(0, 0, 0, 0)
"""Opaque black border of the owner's mpv subtitles."""

_MPV_SHADOW_COLOR: Final[Color] = Color(0, 0, 0, 128)
"""Half transparent black shadow of the owner's mpv subtitles."""

_VIDEO_HEIGHT: Final[float] = 1080.0
"""Video height assumed for borders and shadows of a file that does not scale them with the script."""

_RE_CLONE: Final[re.Pattern[str]] = re.compile(rf"(?P<source>.+) \({_CLONE_LABEL}(?: (?:[2-9]|[1-9][0-9]+))?\)")
"""Whole name of a dialogue clone, capturing the style it was made from."""

_RE_NAMED_RESET: Final[re.Pattern[str]] = re.compile(r"\\r([^\\}]+)")
"""ASS ``\\r<style>`` reset naming the style it restores, inside one override block."""

_FALLBACK_STYLE: Final[str] = "Default"
"""Style that libass draws a line with when the file does not define the style of the line."""

_RE_COLOR: Final[re.Pattern[str]] = re.compile(r"\\(?:[1-4]c|c(?!lip))[^\\})]*")
"""ASS color override of a text, its border or its shadow, inside one override block."""

_RE_FONT_NAME: Final[re.Pattern[str]] = re.compile(r"\\fn([^\\}]*)")
"""ASS ``\\fn<name>`` font override; an empty name restores the style font."""

_SERIFS: Final[tuple[float, float]] = (0.25, 0.9)
"""Difference in serif width, in stems, over which two faces turn from alike to another kind."""

_CONTRASTS: Final[tuple[float, float]] = (0.5, 1.8)
"""Difference in thick to thin stroke ratio over which two faces turn from alike to another kind."""

_BENDS: Final[tuple[float, float]] = (0.005, 0.02)
"""Difference in stem bend, in stems, over which two faces turn from alike to one drawn by hand."""

_LIKELY: Final[float] = 0.5
"""Degree from which a statement is more true than false."""


@dataclass(frozen=True, slots=True)
class DialogueFont:
    """Family of the owner's dialogue font as written, every file of it drawing all Polish letters, and bold-only."""

    family: str
    files: tuple[Path, ...]
    bold: bool = False

    @classmethod
    def from_file(cls, path: Path) -> DialogueFont:
        """Read the chosen font file and its sibling variants; raise SubtitleError when the file is unusable."""
        if not path.is_file():
            raise _unusable(ErrorCode.FILE_NOT_FOUND, f"Dialogue font file is missing: {path.name}")
        family: str = family_name(path)
        faces: tuple[FontFace, ...] = read_faces(path)
        if not family or not faces:
            raise _unusable(ErrorCode.CONFIG_INVALID, f"Dialogue font has no readable face with a family: {path.name}")
        if any(polish_missing(face) for face in faces):
            raise _unusable(ErrorCode.CONFIG_INVALID, f"Dialogue font lacks Polish letters: {path.name}")
        variants: list[Path] = [
            sibling for sibling in sorted(path.parent.iterdir()) if sibling != path and _is_variant(sibling, family)
        ]
        files: tuple[Path, ...] = (path, *variants)
        weights: list[bool] = [face.bold or face.weight >= _BOLD_WEIGHT for file in files for face in read_faces(file)]
        return cls(family, files, all(weights))


def restyle_dialogue(subs: SSAFile, decisions: Sequence[Decision], font: DialogueFont, report: LayoutReport) -> SSAFile:
    """Return a copy whose spoken lines use their style's clone in the owner's mpv look."""
    spoken: dict[str, SSAStyle] = _spoken_styles(subs, decisions)
    if not spoken:
        return subs
    clones: dict[str, str] = _clone_names(subs.styles, spoken)
    out: SSAFile = copy(subs)
    out.styles = _with_clones(subs.styles, spoken, clones, font, RenderProfile.from_subs(subs, None))
    out.events = _restyled_events(subs.events, decisions, clones)
    report.restyled_styles += len(clones)
    return out


def drop_dialogue_colors(events: Sequence[SSAEvent], decisions: Sequence[Decision]) -> list[SSAEvent]:
    """Return the events without color tags in the spoken lines, so all dialogue has the color of its style."""
    remaining: Iterator[Decision] = iter(decisions)
    return [
        _uncolored(event) if event.type == "Dialogue" and next(remaining) == "spoken" else event for event in events
    ]


def restyle_signs(
    subs: SSAFile,
    decisions: Sequence[Decision],
    font: DialogueFont,
    *,
    index: FontIndex | None = None,
    attached: frozenset[Path] = frozenset(),
) -> tuple[SSAFile, dict[int, str]]:
    """Return a copy with a font clone of each sign style and the clone of each displayed text by Dialogue index.

    A sign outside songs keeps its own style when every face drawing it is attached to the episode, has all Polish
    letters and draws letters of another kind than the dialogue font: with serifs, of thin and thick strokes or by hand.
    """
    own: LetterShape | None = _dialogue_shape(font, index) if attached else None
    profile: RenderProfile = RenderProfile.from_subs(subs, index)
    dialogue: list[SSAEvent] = [event for event in subs.events if event.type == "Dialogue"]
    minority: set[str] = _minority_spoken(dialogue, decisions)
    plain: list[int] = [
        position
        for position, (event, decision) in enumerate(zip(dialogue, decisions, strict=True))
        if decision != "spoken"
        and event.style in subs.styles
        and not is_drawing(event.text)
        and not is_karaoke(event.text)
        and (own is None or sung(event) or not _keeps_font(drawn_faces(event, profile), attached, own))
    ]
    if not plain:
        return subs, {}
    clones: dict[str, str] = {
        clone_source(name): name
        for name, style in subs.styles.items()
        if clone_source(name) not in {name, *minority} and style.fontname == font.family
    }
    taken: set[str] = set(subs.styles)
    styles: dict[str, SSAStyle] = dict(subs.styles)
    for name in dict.fromkeys(dialogue[position].style for position in plain):
        if name not in clones:
            clones[name] = _clone_name(name, taken)
            taken.add(clones[name])
            styles[clones[name]] = _family_copy(subs.styles[name], font)
    out: SSAFile = copy(subs)
    out.styles = styles
    return out, {position: clones[dialogue[position].style] for position in plain}


def with_family(text: str, family: str) -> str:
    """Return the text with every named font override drawing with the family."""
    return RE_TAG_BLOCK.sub(
        lambda block: _RE_FONT_NAME.sub(lambda name: f"\\fn{family}" if name[1] else name[0], block[0]), text
    )


def clone_source(name: str) -> str:
    """Return the style a dialogue clone name was made from, or the name itself when it names no clone."""
    match: re.Match[str] | None = _RE_CLONE.fullmatch(name)
    return name if match is None else match.group("source")


def _dialogue_shape(font: DialogueFont, index: FontIndex | None) -> LetterShape | None:
    match: FontMatch | None = None if index is None else index.match(font.family, weight=400, italic=False)
    return None if match is None else letter_shape(match.face)


def _keeps_font(matches: Sequence[FontMatch | None], attached: frozenset[Path], own: LetterShape) -> bool:
    return bool(matches) and all(
        match is not None
        and match.exact
        and match.face.path in attached
        and not polish_missing(match.face)
        and _another_kind(letter_shape(match.face), own)
        for match in matches
    )


def _another_kind(shape: LetterShape | None, own: LetterShape) -> bool:
    if shape is None:
        return False
    unlike: float = nor(
        rise(abs(shape.serif - own.serif), *_SERIFS),
        rise(abs(shape.contrast - own.contrast), *_CONTRASTS),
        rise(abs(shape.bend - own.bend), *_BENDS),
    )
    return unlike >= _LIKELY


def _spoken_styles(subs: SSAFile, decisions: Sequence[Decision]) -> dict[str, SSAStyle]:
    dialogue: list[SSAEvent] = [event for event in subs.events if event.type == "Dialogue"]
    fallback: SSAStyle = subs.styles.get(_FALLBACK_STYLE, SSAStyle())
    return {
        event.style: subs.styles.get(event.style, fallback)
        for event, decision in zip(dialogue, decisions, strict=True)
        if decision == "spoken"
    }


def _clone_names(styles: Mapping[str, SSAStyle], spoken: Mapping[str, SSAStyle]) -> dict[str, str]:
    taken: set[str] = set(styles)
    clones: dict[str, str] = {}
    for style in spoken:
        clones[style] = _clone_name(style, taken)
        taken.add(clones[style])
    return clones


def _minority_spoken(dialogue: Sequence[SSAEvent], decisions: Sequence[Decision]) -> set[str]:
    lines: Counter[str] = Counter(clone_source(event.style) for event in dialogue)
    spoken: Counter[str] = Counter(
        clone_source(event.style) for event, decision in zip(dialogue, decisions, strict=True) if decision == "spoken"
    )
    return {style for style, count in spoken.items() if 2 * count <= lines[style]}


def _clone_name(style: str, taken: set[str]) -> str:
    name: str = f"{style} ({_CLONE_LABEL})"
    number: int = 1
    while name in taken:
        number += 1
        name = f"{style} ({_CLONE_LABEL} {number})"
    return name


def _with_clones(
    styles: Mapping[str, SSAStyle],
    spoken: Mapping[str, SSAStyle],
    clones: Mapping[str, str],
    font: DialogueFont,
    profile: RenderProfile,
) -> dict[str, SSAStyle]:
    result: dict[str, SSAStyle] = {}
    for name in dict.fromkeys((*styles, *spoken)):
        if name in styles:
            result[name] = styles[name]
        if name in spoken:
            result[clones[name]] = _mpv_look(_family_copy(spoken[name], font), profile)
    return result


def _mpv_look(style: SSAStyle, profile: RenderProfile) -> SSAStyle:
    script: float = profile.play_res_y / _MPV_HEIGHT
    edge: float = script if profile.scaled_border else _VIDEO_HEIGHT / _MPV_HEIGHT
    style.fontsize = round(_MPV_SIZE * script, 2)
    style.primarycolor = _MPV_TEXT
    style.outlinecolor = _MPV_EDGE
    style.backcolor = _MPV_SHADOW_COLOR
    style.outline = round(_MPV_BORDER * edge, 2)
    style.shadow = round(_MPV_SHADOW * edge, 2)
    style.borderstyle = 1
    style.scalex = style.scaley = 100.0
    style.spacing = 0.0
    style.angle = 0.0
    style.marginv = round(_MPV_MARGIN_Y * script)
    return style


def _family_copy(style: SSAStyle, font: DialogueFont) -> SSAStyle:
    clone: SSAStyle = style.copy()
    clone.fontname = font.family
    clone.bold = clone.bold or font.bold
    return clone


def _restyled_events(
    events: Sequence[SSAEvent], decisions: Sequence[Decision], clones: Mapping[str, str]
) -> list[SSAEvent]:
    remaining: Iterator[Decision] = iter(decisions)
    result: list[SSAEvent] = []
    for event in events:
        if event.type != "Dialogue":
            result.append(event)
            continue
        moves: bool = next(remaining) == "spoken" and event.style in clones
        result.append(_moved(event, clones) if moves else event)
    return result


def _moved(event: SSAEvent, clones: Mapping[str, str]) -> SSAEvent:
    moved: SSAEvent = event.copy()
    moved.style = clones[event.style]
    moved.text = RE_TAG_BLOCK.sub(
        lambda block: _RE_NAMED_RESET.sub(lambda reset: _reset_to(reset, clones), block.group()), event.text
    )
    return moved


def _uncolored(event: SSAEvent) -> SSAEvent:
    text: str = RE_TAG_BLOCK.sub(_without_colors, event.text)
    if text == event.text:
        return event
    plain: SSAEvent = event.copy()
    plain.text = text
    return plain


def _without_colors(block: re.Match[str]) -> str:
    tags, colors = _RE_COLOR.subn("", block.group())
    return "" if colors and tags == "{}" else tags


def _reset_to(reset: re.Match[str], clones: Mapping[str, str]) -> str:
    target: str | None = clones.get(reset.group(1))
    return reset.group() if target is None else f"\\r{target}"


def _is_variant(path: Path, family: str) -> bool:
    if not path.is_file() or family_name(path).casefold() != family.casefold():
        return False
    faces: tuple[FontFace, ...] = read_faces(path)
    key: str = family.casefold()
    return bool(faces) and all(key in face.family_names and not polish_missing(face) for face in faces)


def _unusable(code: ErrorCode, message: str) -> SubtitleError:
    return SubtitleError(context=ErrorContext(code=code, message=message))
