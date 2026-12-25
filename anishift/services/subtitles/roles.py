"""Decide which subtitle lines the narrator reads, which he may read in a pause and which he never reads."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Final

from anishift.services.subtitles.classifier import (
    Category,
    classify_styles,
    dialogue_style,
    main_dialogue_style,
    screen_style,
    sung,
    written_in_capitals,
)
from anishift.services.subtitles.fuzzy import SURE, fall, rise
from anishift.services.subtitles.geometry import RenderProfile
from anishift.services.subtitles.text import is_drawing, visible_text
from anishift.text.boundaries import LATIN_SENTENCE_ENDINGS

if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from pysubs2 import SSAEvent, SSAFile, SSAStyle

    from anishift.services.subtitles.classifier import StyleVerdict

__all__ = ["Role", "caption_roles", "line_roles", "screen_edge", "song_spans", "title_like"]

# ── Constants ─────────────────────────────────────────────────────────────────


_CAPTION_COUNT: Final[tuple[float, float]] = (2, 6)
"""Different capital lines without a sentence mark over which a file writes its captions in capitals."""

_CAPTION_SHARE: Final[tuple[float, float]] = (0.3, 0.6)
"""Share of those lines among all capital lines over which a file writes its captions in capitals."""

_CAPTION_MINORITY: Final[tuple[float, float]] = (0.2, 0.5)
"""Share of capital lines among all lines under which capitals mark captions and are not the letters of the file."""

_CAPTION_SENTENCE: Final[float] = 0.75
"""Degree of the caption habit from which even a capital line with a sentence mark is a caption."""


_LONG_WORD: Final[int] = 4
"""Letters of the word that makes one capital word more than an abbreviation."""

_SONG_GAP_MS: Final[int] = 5000
"""Largest gap between consecutive song lines that still belong to the same song."""

_SONG_LINES: Final[tuple[float, float]] = (4, 8)
"""Different lines of a block over which it may be a song."""

_SONG_MS: Final[tuple[float, float]] = (20_000, 40_000)
"""Length of a block over which it may be a song."""

_SONG_SENTENCES: Final[tuple[float, float]] = (0.3, 0.6)
"""Share of lines ending with a sentence mark under which a block may be a song."""

_SONG_SPEECH: Final[tuple[float, float]] = (0.1, 0.3)
"""Share of the block under speech below which it may be a song."""

_SONG_COVER: Final[tuple[float, float]] = (0.4, 0.7)
"""Share of the block covered by its lines over which it may be a song."""

_SIZE_TOLERANCE: Final[float] = 0.1
"""Relative difference under which two font sizes count as one."""

_MIN_LETTERS: Final[int] = 2
"""Fewest letters an on-screen line needs before the narrator may read it."""

_MID_ROW: Final[frozenset[int]] = frozenset({4, 5, 6})
"""Numpad alignments of the middle screen row, where signs sit and dialogue does not."""

_DEFAULT_ALIGNMENT: Final[int] = 2
"""Numpad alignment of a line whose style is undefined."""

_NUMPAD_COLUMNS: Final[int] = 3
"""Alignment columns in one numpad row: left, centre and right."""

_EDGE_BOTTOM: Final[tuple[float, float]] = (0.7, 0.8)
"""Vertical position, as a share of the script height, over which a placed line reaches the bottom edge."""

_EDGE_TOP: Final[tuple[float, float]] = (0.2, 0.3)
"""Vertical position, as a share of the script height, under which a placed line reaches the top edge."""

_PROTECTED_MAX_WORDS: Final[int] = 3
"""Most words of a short unplaced line at a screen edge that stays speech in any letters, such as a shout."""

_TITLE_WORD_MIN_LETTERS: Final[int] = 4
"""Letters from which a word must start with a capital in title case."""

_TITLE_MIN_WORDS: Final[int] = 2
"""Fewest words of a title-case line."""

_RE_SENTENCE: Final[re.Pattern[str]] = re.compile("[" + re.escape(LATIN_SENTENCE_ENDINGS) + '"»”]|[—–-]' + r"\s*$")
"""Sentence mark or a trailing dash of an interrupted line, either of which makes a line speech."""

_RE_LINE_END: Final[re.Pattern[str]] = re.compile(r"[.!?…]\s*$")
"""Sentence mark at the very end of a line."""

_RE_WORD: Final[re.Pattern[str]] = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")  # noqa: RUF001 - typographic apostrophe
"""One word of letters, joined across apostrophes and hyphens."""

_RE_PLAIN_WORD: Final[re.Pattern[str]] = re.compile(r"(?<![\w'\u2019])[^\W\d_]+(?:['\u2019][^\W\d_]+)*")
"""One word of letters that a hyphen ends, so a stutter such as ``Y-Y-Y`` is no word in capitals."""

_RE_SOUND_EFFECT: Final[re.Pattern[str]] = re.compile(r"\*.*\*", re.S)
"""Visible text wholly between asterisks, a sound effect rather than a sign."""

_RE_SOUND: Final[re.Pattern[str]] = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|♪[^♪]*♪?")
"""Sound described in brackets, asterisks or notes, which does not show how a file writes its captions."""

_RE_NAMED: Final[re.Pattern[str]] = re.compile(r"\W*([^\W\d_][^:]*):[\W\d_]*(?:[^\W\d_][\W\d_]+)*([^\W\d_]{2,})?")
"""Name of the speaker before the line itself, as in ``ANNA: OK``, and the first word longer than one letter."""

_RE_EFFECT_GENERATED: Final[re.Pattern[str]] = re.compile(r"\{[^}]*Kara Effector", re.I)
"""Signature an effects template leaves in each generated piece, such as the letters of a ``Clip Paint`` caption."""

_RE_MID_ALIGN: Final[re.Pattern[str]] = re.compile(r"\\an[456]")
"""Inline alignment tags placing a line at mid frame height."""

_RE_ALIGN: Final[re.Pattern[str]] = re.compile(r"\\an([1-9])")
"""Inline numpad alignment tag."""

_RE_PLACED: Final[re.Pattern[str]] = re.compile(r"\\(?:pos|move|org)\(|\\fr[xyz]?\s*-?(?:0*[1-9]|0*\.0*[1-9])")
"""Tags placing a line by position, origin or a nonzero rotation."""

_RE_ANCHOR_Y: Final[re.Pattern[str]] = re.compile(
    r"\\(?:pos|move)\(\s*-?[0-9.]+\s*,\s*(-?(?:[0-9]+\.?[0-9]*|\.[0-9]+))"
)
"""Vertical coordinate of the first position or movement start of a line."""

_RE_DRESSED: Final[re.Pattern[str]] = re.compile(
    r"\\(?:pos|move|org|i?clip|fad|frz|t\(|fn|fs\d|[1-4]?c&H|[xy]?bord|[xy]?shad|blur|be\d|alpha|[1-4]a&H)"
)
"""Tag that places or animates a line or changes its font, size, colour, border, shadow, blur or transparency."""

_RE_SIGN_ACTOR: Final[re.Pattern[str]] = re.compile(
    r"(?i:signs?|text|captions?|credits?|sfx|messages?)\b(?!\s*/|\s+[A-Z][a-z]|(?i:.*\boverlap))"
    r"|(?i:.*\bsigns?|.*(?<!sub)title(?:card)?|signtext|signsrtol|signl)$"
)
"""Actor of a sign and its place or colour; ``text/Name``, ``Sign Holder`` and ``sign overlap`` mark speech."""

_RE_BARE_SIGN_ACTOR: Final[re.Pattern[str]] = re.compile(r"signs?|text", re.I)
"""Sign actor without a description, which releases also leave on plain speech by mistake."""

_RE_READER: Final[re.Pattern[str]] = re.compile(r"\w+\s*[-(,;:]\s*(.+?)\s*\)?")
"""Actor of one word and a description, which may be the name of the character reading the text."""

_RE_SONG_ACTOR: Final[re.Pattern[str]] = re.compile(r"(?:NC)?(?:OP|ED) ?\d*|(?i:opening|ending|insert song)")
"""Actor of an opening or ending line; ``Ed`` is the name of a character, so only capitals mark a song."""

_RE_SINGER: Final[re.Pattern[str]] = re.compile(r"(?:(?P<name>.+?)\s*[-(,;:/]\s*)?(?i:singing|(?P<song>song))\s*\)?")
"""Actor of a line a character sings, such as ``Anna; Singing``; ``Song`` may also be a part of a name."""

_RE_CREDIT: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:(?i:(?:subtitle )?(?:translation|timing|editing|typesetting|encoding)(?: check)?|quality (?:control|check)"
    r"|karaoke|qc|tlc|ts|napisy|tłumaczenie|korekta|edycja|redakcja)(?i: by)?(?:\s*:\s*|\s+-\s+)[^\W\d_a-ząćęłńóśźż]"
    r"|(?P<person>(?i:translators?|timer|editor|typesetter|encoder|tłumacz(?:ka|y)?|wspierający))(?:\s*:\s*|\s+-\s+)"
    r"[^\s,;]+(?:[,;] [^\s,;]+)*(?:\s*$| z | [^\W\d_a-ząćęłńóśźż]))"
)
"""Start of a subtitle credit: a task and a capital letter, or a ``person``, who may also speak, and only names."""

_RE_ADVERT: Final[re.Pattern[str]] = re.compile(
    r"(?:^\s*https?://.*|(?:https?://|\bdiscord\.gg/|:\s*www\.)\S*)[^\s.!?…]\s*$|\bfree fansub\b", re.I
)
"""Notice of a subtitle group: an address that starts or ends a line without a sentence mark, or its own words."""

_RE_CREDIT_STYLE: Final[re.Pattern[str]] = re.compile(r"credit|\bstaff\b", re.I)
"""Name of a style kept for the authors of the subtitles."""

_RE_CREDIT_ACTOR: Final[re.Pattern[str]] = re.compile(r"credits?", re.I)
"""Actor of a line naming the authors of the subtitles."""


# ── Types ─────────────────────────────────────────────────────────────────────


class Role(Enum):
    """What the narrator does with one line; only ``SPEECH`` is read as dialogue and only ``SIGN`` in a pause."""

    SPEECH = "speech"
    SIGN = "sign"
    SONG = "song"
    SILENT = "silent"


type _Block = list[tuple[int, int, int]]
"""Start, end and position of consecutive lines that may be one song."""


@dataclass(frozen=True, slots=True)
class _File:
    """What the whole file says about any of its lines.

    ``speakers`` come from the actor field and ``named`` from the text of lines such as ``ANNA: Come here``, which
    a caption such as ``DAY 2: ARRIVAL`` is not; ``common_actor`` stands on most dialogue lines, sign or not.
    """

    styles: Mapping[str, SSAStyle]
    categories: Mapping[str, Category]
    main_style: str | None
    speakers: frozenset[str]
    named: frozenset[str]
    common_actor: str | None
    captions: float
    height: int


# ── Roles ─────────────────────────────────────────────────────────────────────


def line_roles(
    subs: SSAFile, verdicts: Sequence[StyleVerdict], spoken_styles: Collection[str] | None = None
) -> tuple[Role, ...]:
    """Return the role of each Dialogue event; chosen ``spoken_styles`` alone decide what is speech."""
    dialogue: list[SSAEvent] = [event for event in subs.events if event.type == "Dialogue"]
    file: _File = _read_file(subs, dialogue, verdicts)
    if spoken_styles is not None:
        return tuple(
            Role.SPEECH if event.style in spoken_styles and not is_drawing(event.text) else _shown_role(event, file)
            for event in dialogue
        )
    roles: list[Role] = [_role(event, file) for event in dialogue]
    for position in _unnamed_songs(dialogue, roles):
        roles[position] = Role.SONG
    return tuple(roles)


def caption_roles(subs: SSAFile) -> tuple[Role, ...]:
    """Return the role of each event of an SRT file, whose styles and actors mark no sign, only captions in capitals."""
    dialogue: list[SSAEvent] = [event for event in subs.events if event.type == "Dialogue"]
    file: _File = _read_file(subs, dialogue, classify_styles(subs))
    return tuple(_shown_role(event, file) if _caption(event, file) else Role.SPEECH for event in dialogue)


def _role(event: SSAEvent, file: _File) -> Role:
    if _sung_by_character(_actor(event), file):
        return Role.SONG
    if not is_drawing(event.text) and _speech(event, file):
        return Role.SPEECH
    return _shown_role(event, file)


def _shown_role(event: SSAEvent, file: _File) -> Role:
    if sung(event):
        return Role.SONG
    if is_drawing(event.text) or _RE_EFFECT_GENERATED.search(event.text):
        return Role.SILENT
    text: str = visible_text(event.text)
    if sum(char.isalpha() for char in text) < _MIN_LETTERS or _RE_SOUND_EFFECT.fullmatch(text):
        return Role.SILENT
    kept_for_credits: bool = bool(_RE_CREDIT_STYLE.search(event.style) or _RE_CREDIT_ACTOR.fullmatch(_actor(event)))
    return Role.SILENT if kept_for_credits or _credit(event, file) else Role.SIGN


def _speech(event: SSAEvent, file: _File) -> bool:
    if _credit(event, file) or (_sign_actor(_actor(event), file) and not _plain_sentence(event, file)):
        return False
    if _dialogue_line(event, file):
        return not _vetoed(event, file) and not _caption(event, file)
    return _speech_in_rare_style(event, file)


def _speech_in_rare_style(event: SSAEvent, file: _File) -> bool:
    if screen_style(event.style) or not _looks_like_main(event.style, file) or _dressed(event, file):
        return False
    if _shown_role(event, file) is not Role.SIGN or _in_capitals(visible_text(event.text)):
        return False
    return bool(_RE_SENTENCE.search(visible_text(event.text))) or _actor(event) in file.speakers


# ── Lines ─────────────────────────────────────────────────────────────────────


def _dialogue_line(event: SSAEvent, file: _File) -> bool:
    category: Category = file.categories.get(event.style, Category.UNCERTAIN)
    return dialogue_style(event.style, category) and not _RE_MID_ALIGN.search(event.text)


def _plain_sentence(event: SSAEvent, file: _File) -> bool:
    if event.style != file.main_style or not _RE_BARE_SIGN_ACTOR.fullmatch(_actor(event)):
        return False
    return not _dressed(event, file) and bool(_RE_SENTENCE.search(visible_text(event.text)))


def _credit(event: SSAEvent, file: _File) -> bool:
    text: str = visible_text(event.text)
    if _RE_ADVERT.search(text):
        return True
    credit: re.Match[str] | None = _RE_CREDIT.prefixmatch(text)
    if credit is None or _RE_LINE_END.search(text):
        return False
    return credit["person"] is None or _actor(event) not in file.speakers


def _caption(event: SSAEvent, file: _File) -> bool:
    text: str = visible_text(event.text)
    if not _dialogue_line(event, file) or not _in_capitals(text):
        return False
    if _actor(event) in file.speakers or _named(text) in file.named:
        return False
    return file.captions >= (_CAPTION_SENTENCE if _RE_SENTENCE.search(text) else SURE)


def _named(text: str) -> str | None:
    name: re.Match[str] | None = _RE_NAMED.prefixmatch(text)
    return name[1] if name else None


def _in_capitals(text: str) -> bool:
    words: list[str] = [word for word in _RE_PLAIN_WORD.findall(text) if len(word) > 1]
    if not words or not all(char.isupper() for word in words for char in word if char.isalpha()):
        return False
    return max(map(len, words)) >= _LONG_WORD or (len(words) > 1 and set(words) != {"OK"})


def _vetoed(event: SSAEvent, file: _File) -> bool:
    plain: str = visible_text(event.text)
    if _RE_SENTENCE.search(plain) or "," in plain:
        return False
    placed: bool = _placed(event, file.styles.get(event.style))
    words: list[str] = _RE_WORD.findall(plain)
    edge: float = screen_edge(event, file.styles.get(event.style), file.height)
    if len(words) <= _PROTECTED_MAX_WORDS and not placed and edge >= SURE:
        return False
    return written_in_capitals(plain) or (placed and _title_case(words))


def _dressed(event: SSAEvent, file: _File) -> bool:
    return bool(_RE_DRESSED.search(event.text)) or _placed(event, file.styles.get(event.style))


def _placed(event: SSAEvent, style: SSAStyle | None) -> bool:
    alignment: int = _alignment(event, style)
    if _RE_PLACED.search(event.text) or alignment in _MID_ROW:
        return True
    return (alignment - 1) % _NUMPAD_COLUMNS != (_style_alignment(style) - 1) % _NUMPAD_COLUMNS


def _alignment(event: SSAEvent, style: SSAStyle | None) -> int:
    inline: list[str] = _RE_ALIGN.findall(event.text)
    return int(inline[-1]) if inline else _style_alignment(style)


def _style_alignment(style: SSAStyle | None) -> int:
    return int(style.alignment) if style is not None else _DEFAULT_ALIGNMENT


def screen_edge(event: SSAEvent, style: SSAStyle | None, height: int) -> float:
    """Return the degree, from 0 to 1, to which a line sits at the top or bottom edge of the screen."""
    anchor: re.Match[str] | None = _RE_ANCHOR_Y.search(event.text)
    if anchor is None or height <= 0:
        return 0.0 if _alignment(event, style) in _MID_ROW else 1.0
    share: float = float(anchor[1]) / height
    return max(rise(share, *_EDGE_BOTTOM), fall(share, *_EDGE_TOP))


def title_like(text: str) -> bool:
    """Tell whether a visible text is written in capitals or in title case."""
    return written_in_capitals(text) or _title_case(_RE_WORD.findall(text))


def _title_case(words: list[str]) -> bool:
    long_words: list[str] = [word for word in words if len(word) >= _TITLE_WORD_MIN_LETTERS]
    return len(words) >= _TITLE_MIN_WORDS and bool(long_words) and all(word[0].isupper() for word in long_words)


# ── Actors ────────────────────────────────────────────────────────────────────


def _actor(event: SSAEvent) -> str:
    return event.name.strip()


def _sign_actor(name: str, file: _File) -> bool:
    if name == file.common_actor and not name.lower().startswith("sign"):
        return False
    reader: re.Match[str] | None = _RE_READER.fullmatch(name)
    return bool(_RE_SIGN_ACTOR.prefixmatch(name)) and not (reader and reader[1] in file.speakers)


def _sung_by_character(name: str, file: _File) -> bool:
    singer: re.Match[str] | None = _RE_SINGER.fullmatch(name)
    return singer is not None and (singer["song"] is None or singer["name"] in file.speakers)


# ── Files ─────────────────────────────────────────────────────────────────────


def _read_file(subs: SSAFile, dialogue: Sequence[SSAEvent], verdicts: Sequence[StyleVerdict]) -> _File:
    categories: dict[str, Category] = {verdict.style: verdict.category for verdict in verdicts}
    names: Counter[str] = Counter(_actor(event) for event in dialogue if categories.get(event.style) is Category.DIALOG)
    texts: list[str] = [
        visible_text(event.text)
        for event in dialogue
        if categories.get(event.style) is not Category.SIGN and not is_drawing(event.text)
    ]
    named: frozenset[str] = frozenset(
        name[1] for text in texts if (name := _RE_NAMED.prefixmatch(text)) and name[2] and not name[2].isupper()
    )
    capitals: list[str] = [
        text for text in texts if _in_capitals(_RE_SOUND.sub(" ", text)) and _named(text) not in named
    ]
    return _File(
        styles=subs.styles,
        categories=categories,
        main_style=main_dialogue_style(verdicts),
        speakers=frozenset(name for name in names if name and not _RE_SIGN_ACTOR.prefixmatch(name)),
        named=named,
        common_actor=next((name for name, lines in names.items() if lines > names.total() / 2), None),
        captions=_caption_habit(capitals, len(texts)),
        height=RenderProfile.from_subs(subs, None).play_res_y,
    )


def _caption_habit(capitals: Sequence[str], lines: int) -> float:
    if not capitals:
        return 0.0
    different: set[str] = set(capitals)
    labels: int = sum(not _RE_SENTENCE.search(text) for text in different)
    return min(
        rise(labels, *_CAPTION_COUNT),
        rise(labels / len(different), *_CAPTION_SHARE),
        fall(len(capitals) / lines, *_CAPTION_MINORITY),
    )


def _looks_like_main(name: str, file: _File) -> bool:
    style: SSAStyle | None = file.styles.get(name)
    main: SSAStyle | None = file.styles.get(file.main_style or "")
    if style is None or main is None or int(style.alignment) in _MID_ROW:
        return False
    same_size: bool = abs(style.fontsize - main.fontsize) <= _SIZE_TOLERANCE * main.fontsize
    return style.fontname.lower() == main.fontname.lower() and same_size


# ── Songs ─────────────────────────────────────────────────────────────────────


def song_spans(dialogue: Sequence[SSAEvent], roles: Sequence[Role]) -> list[tuple[int, int]]:
    """Return each song as one span over its lines, joining lines up to ``_SONG_GAP_MS`` apart."""
    lines: _Block = [
        (event.start, event.end, position)
        for position, (event, role) in enumerate(zip(dialogue, roles, strict=True))
        if role is Role.SONG
    ]
    return [(block[0][0], max(end for _, end, _ in block)) for block in _blocks(lines)]


def _unnamed_songs(dialogue: Sequence[SSAEvent], roles: Sequence[Role]) -> list[int]:
    groups: defaultdict[tuple[str, str], _Block] = defaultdict(list)
    speech: list[tuple[int, int]] = []
    for position, (event, role) in enumerate(zip(dialogue, roles, strict=True)):
        if role is Role.SONG or sung(event) or is_drawing(event.text) or not visible_text(event.text):
            continue
        if _RE_SONG_ACTOR.fullmatch(_actor(event)):
            groups["actor", _actor(event)].append((event.start, event.end, position))
        elif role is Role.SPEECH:
            speech.append((event.start, event.end))
        elif not _RE_PLACED.search(event.text):
            groups["style", event.style].append((event.start, event.end, position))
    return [
        position
        for lines in groups.values()
        for block in _blocks(lines)
        if _song_degree(block, dialogue, speech) >= SURE
        for _, _, position in block
    ]


def _blocks(lines: _Block) -> Iterator[_Block]:
    block: _Block = []
    for line in sorted(lines):
        if block and line[0] - max(end for _, end, _ in block) > _SONG_GAP_MS:
            yield block
            block = []
        block.append(line)
    if block:
        yield block


def _song_degree(block: _Block, dialogue: Sequence[SSAEvent], speech: Sequence[tuple[int, int]]) -> float:
    texts: set[str] = {visible_text(dialogue[position].text) for _, _, position in block}
    start: int = block[0][0]
    end: int = max(end for _, end, _ in block)
    length: int = max(1, end - start)
    sentences: int = sum(bool(_RE_LINE_END.search(text)) for text in texts)
    spoken: int = sum(max(0, min(last, end) - max(first, start)) for first, last in speech)
    return min(
        rise(len(texts), *_SONG_LINES),
        rise(length, *_SONG_MS),
        fall(sentences / len(texts), *_SONG_SENTENCES),
        fall(spoken / length, *_SONG_SPEECH),
        rise(sum(last - first for first, last, _ in block) / length, *_SONG_COVER),
    )
