"""Try the rules of docs/work/29-spoken-sign-split on top of the spoken and displayed decisions of the product."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from anishift.services.subtitles import classifier, service
from anishift.services.subtitles.classifier import Category
from anishift.services.subtitles.fuzzy import fall, nor, rise
from anishift.services.subtitles.text import is_drawing, visible_text

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from pysubs2 import SSAEvent, SSAStyle

    from anishift.services.subtitles.types import Decision, SubtitleSplit

# ── Constants ─────────────────────────────────────────────────────────────────

LOOK_WEIGHTS: Final[Mapping[str, float]] = {"font": 0.45, "size": 0.4, "placed": 0.3, "colour": 0.2, "edge": 0.2}
"""Weight of each change of look at the start of a line; no single change makes a line a sign."""

LOOK_SIGN: Final[float] = 0.5
"""Combined weight of the changes from which a line is a sign."""

LOOK_PLAIN: Final[float] = 0.4
"""Combined weight of the changes from which a shown line no longer looks like speech."""

SENTENCE_FACTOR: Final[float] = 0.85
"""Factor on the combined weight of a line with a sentence mark, because losing speech is worse than reading a sign."""

SIZE_TOLERANCE: Final[float] = 0.1
"""Relative difference under which two font sizes count as one."""

CAPTION_COUNT: Final[tuple[float, float]] = (2, 6)
"""Different capital lines without a sentence mark over which a file writes its captions in capitals."""

CAPTION_SHARE: Final[tuple[float, float]] = (0.3, 0.6)
"""Share of those lines among all capital lines over which a file writes its captions in capitals."""

CAPTION_LABEL: Final[float] = 0.5
"""Degree of the caption habit from which a capital line without a sentence mark is a sign."""

CAPTION_SENTENCE: Final[float] = 0.75
"""Degree of the caption habit from which a capital line with a sentence mark is a sign."""

LONG_WORD: Final[int] = 4
"""Letters of the word that makes one capital word more than an abbreviation."""

SONG_LINES: Final[tuple[float, float]] = (4, 8)
"""Different lines of a block over which it may be a song."""

SONG_MS: Final[tuple[float, float]] = (20_000, 40_000)
"""Length of a block over which it may be a song."""

SONG_SENTENCES: Final[tuple[float, float]] = (0.3, 0.6)
"""Share of lines ending with a sentence mark under which a block may be a song."""

SONG_SPEECH: Final[tuple[float, float]] = (0.1, 0.3)
"""Share of the block under speech below which it may be a song."""

SONG_COVER: Final[tuple[float, float]] = (0.4, 0.7)
"""Share of the block covered by its lines over which it may be a song."""

SONG_SURE: Final[float] = 0.5
"""Degree from which a block is a song."""

_RE_OPENING: Final[re.Pattern[str]] = re.compile(r"(?:\s*\{[^}]*\})+")
"""Tag blocks before the first visible character of a line."""

_RE_FONT: Final[re.Pattern[str]] = re.compile(r"\\fn([^\\}]+)")
"""Font family tag."""

_RE_SIZE: Final[re.Pattern[str]] = re.compile(r"\\fs(\d+(?:\.\d+)?)")
"""Absolute font size tag."""

_RE_COLOUR: Final[re.Pattern[str]] = re.compile(r"\\[1-4]?c&H")
"""Colour tag of the text, border or shadow."""

_RE_EDGE: Final[re.Pattern[str]] = re.compile(r"\\(?:[xy]?bord|[xy]?shad|blur|be|alpha|[1-4]a)")
"""Border, shadow, blur or transparency tag."""

_RE_LETTERS: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w'’])[^\W\d_]+(?:['’][^\W\d_]+)*"  # noqa: RUF001 - typographic apostrophe
)
"""One word of letters; a hyphen ends it, so a stutter such as ``Y-Y-Y`` is no word in capitals."""

_RE_LINE_END: Final[re.Pattern[str]] = re.compile(r"[.!?…]\s*$")
"""Sentence mark at the very end of a line."""

_RE_ACTOR: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:(?:signs?|text|captions?|credits?|sfx|messages?)\b(?!\s*/)(?!.*\boverlap)"
    r"|(?:.*\bsigns?|.*title(?:card)?|signtext|signsrtol|signl)\s*$)",
    re.IGNORECASE,
)
"""Actor of a sign; ``text/Name`` is a character reading the text and ``Sign Overlap`` is speech moved by a sign."""

_RE_SONG_ACTOR: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:(?:nc)?(?:op|ed)\d*|opening|ending|insert song)\s*", re.IGNORECASE
)
"""Actor of a song line; ``Ed`` is also a name, so its lines still have to look like a song."""

_RE_BARE_ACTOR: Final[re.Pattern[str]] = re.compile(r"\s*(?:signs?|text)\s*", re.IGNORECASE)
"""Sign actor without a description, which releases also leave on plain speech by mistake."""

_RE_CREDIT: Final[re.Pattern[str]] = re.compile(
    r"\s*(?i:(?:subtitle )?(?:translat(?:ion|or)|timing|edit(?:ing|or)|typesetting)(?: check)?"
    r"|quality (?:control|check)|napisy|tłumacz(?:enie|ka)?|korekta|edycja|redakcja)"
    r"(?i: by)?\s*[:-]\s*[^\W\d_a-ząćęłńóśźż]"
)
"""Start of a subtitle credit: a role in Polish or English, a colon or a hyphen, then a capitalized name."""

_RE_CREDIT_STYLE: Final[re.Pattern[str]] = re.compile(r"credit|\bstaff\b|napisy", re.IGNORECASE)
"""Name of a style kept for the authors of the subtitles."""

_RE_CREDIT_ACTOR: Final[re.Pattern[str]] = re.compile(r"\s*credits?\s*", re.IGNORECASE)
"""Actor of a line naming the authors of the subtitles."""


# ── Types ─────────────────────────────────────────────────────────────────────

type Look = frozenset[str]
"""Changes of look at the start of one line, keys of ``LOOK_WEIGHTS``."""

type Block = list[tuple[int, int, int]]
"""Start, end and position of the consecutive shown lines of one style."""


@dataclass(frozen=True, slots=True)
class Proposal:
    """Decision of each Dialogue event and the rule that changed it, empty where the product already agrees."""

    decisions: tuple[Decision, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _File:
    styles: Mapping[str, SSAStyle]
    main: str | None
    usual: frozenset[tuple[str, str]]
    speakers: frozenset[str]
    captions: float


# ── Rules ─────────────────────────────────────────────────────────────────────


def propose(split: SubtitleSplit) -> Proposal:
    """Return the decisions of one ASS file under the proposed rules."""
    dialogue: list[SSAEvent] = [event for event in split.subs.events if event.type == "Dialogue"]
    looks: list[Look] = [_look(event, split.subs.styles.get(event.style)) for event in dialogue]
    file: _File = _read_file(split, dialogue, looks)
    decisions: list[Decision] = []
    reasons: list[str] = []
    for event, look, decision in zip(dialogue, looks, split.decisions, strict=True):
        reason: str = _reason(event, look, file, spoken=decision == "spoken")
        changed: Decision = "displayed" if decision == "spoken" else "spoken"
        decisions.append(changed if reason else decision)
        reasons.append(reason)
    for position in _songs(dialogue, decisions):
        if decisions[position] == "spoken":
            decisions[position] = "displayed"
            reasons[position] = "song"
    return Proposal(tuple(decisions), tuple(reasons))


def _reason(event: SSAEvent, look: Look, file: _File, *, spoken: bool) -> str:
    if not spoken:
        return "speech" if _speech(event, look, file) else ""
    text: str = visible_text(event.text)
    if _RE_CREDIT.match(text) and not classifier._RE_SENTENCE.search(text):
        return "credit"
    if _RE_ACTOR.match(event.name) and not _plain_sentence(event, look, file):
        return "actor"
    if _look_weight(event, look, file) >= LOOK_SIGN:
        return "look"
    return "capitals" if _caption(event, file) else ""


def _speech(event: SSAEvent, look: Look, file: _File) -> bool:
    if event.style == file.main or classifier.never_narrated(event) or classifier._RE_NOTE.search(event.style):
        return False
    if _RE_ACTOR.match(event.name) or not _like_main(event.style, file) or _capitals(event):
        return False
    if "placed" in look or _look_weight(event, look, file) >= LOOK_PLAIN:
        return False
    return bool(classifier._RE_SENTENCE.search(visible_text(event.text))) or event.name.strip() in file.speakers


def _plain_sentence(event: SSAEvent, look: Look, file: _File) -> bool:
    if event.style != file.main or look or not _RE_BARE_ACTOR.fullmatch(event.name):
        return False
    return not classifier._RE_POS.search(event.text) and bool(classifier._RE_PUNCT.search(event.plaintext))


def _caption(event: SSAEvent, file: _File) -> bool:
    if not _capitals(event):
        return False
    sentence: bool = bool(classifier._RE_SENTENCE.search(visible_text(event.text)))
    if sentence and event.name.strip() in file.speakers:
        return False
    return file.captions >= (CAPTION_SENTENCE if sentence else CAPTION_LABEL)


# ── Lines ─────────────────────────────────────────────────────────────────────


def _look(event: SSAEvent, style: SSAStyle | None) -> Look:
    opening: re.Match[str] | None = _RE_OPENING.prefixmatch(event.text)
    tags: str = opening[0] if opening else ""
    changes: set[str] = set()
    fonts: list[str] = _RE_FONT.findall(tags)
    if fonts and (style is None or fonts[-1].strip().lower() != style.fontname.lower()):
        changes.add("font")
    sizes: list[str] = _RE_SIZE.findall(tags)
    if sizes and (style is None or abs(float(sizes[-1]) / style.fontsize - 1) > SIZE_TOLERANCE):
        changes.add("size")
    if classifier._placed(event, classifier._alignment(event, style), classifier._style_alignment(style)):
        changes.add("placed")
    if _RE_COLOUR.search(tags):
        changes.add("colour")
    if _RE_EDGE.search(tags):
        changes.add("edge")
    return frozenset(changes)


def _look_weight(event: SSAEvent, look: Look, file: _File) -> float:
    weight: float = nor(*(LOOK_WEIGHTS[change] for change in look if (event.style, change) not in file.usual))
    sentence: bool = bool(classifier._RE_SENTENCE.search(visible_text(event.text)))
    return weight * SENTENCE_FACTOR if sentence else weight


def _capitals(event: SSAEvent) -> bool:
    words: list[str] = [word for word in _RE_LETTERS.findall(visible_text(event.text)) if len(word) > 1]
    if not words or not all(word.isupper() for word in words):
        return False
    return max(map(len, words)) >= LONG_WORD or (len(words) > 1 and set(words) != {"OK"})


# ── Files ─────────────────────────────────────────────────────────────────────


def _read_file(split: SubtitleSplit, dialogue: Sequence[SSAEvent], looks: Sequence[Look]) -> _File:
    categories: dict[str, Category] = {verdict.style: verdict.category for verdict in split.verdicts}
    speech: set[str] = {style for style, category in categories.items() if category is Category.DIALOG}
    lines: Counter[str] = Counter(event.style for event in dialogue)
    changes: Counter[tuple[str, str]] = Counter(
        (event.style, change) for event, look in zip(dialogue, looks, strict=True) for change in look
    )
    names: set[str] = {event.name.strip() for event in dialogue if event.style in speech}
    capitals: set[str] = {
        visible_text(event.text)
        for event in dialogue
        if categories.get(event.style) is not Category.SIGN and not is_drawing(event.text) and _capitals(event)
    }
    return _File(
        styles=split.subs.styles,
        main=classifier.main_dialogue_style(split.verdicts),
        usual=frozenset(key for key, count in changes.items() if key[0] in speech and count * 2 > lines[key[0]]),
        speakers=frozenset(name for name in names if name and not _RE_ACTOR.match(name)),
        captions=_caption_habit(capitals),
    )


def _caption_habit(capitals: set[str]) -> float:
    if not capitals:
        return 0.0
    labels: int = sum(not classifier._RE_SENTENCE.search(text) for text in capitals)
    return min(rise(labels, *CAPTION_COUNT), rise(labels / len(capitals), *CAPTION_SHARE))


def _like_main(name: str, file: _File) -> bool:
    style: SSAStyle | None = file.styles.get(name)
    main: SSAStyle | None = file.styles.get(file.main or "")
    if style is None or main is None or int(style.alignment) in classifier._MID_ROW:
        return False
    return style.fontname.lower() == main.fontname.lower() and abs(style.fontsize / main.fontsize - 1) <= SIZE_TOLERANCE


# ── Songs and credits ─────────────────────────────────────────────────────────


def never_read(split: SubtitleSplit, decisions: Sequence[Decision]) -> dict[int, str]:
    """Return the shown events that are a song without a song name or a credit, which no pause makes readable."""
    dialogue: list[SSAEvent] = [event for event in split.subs.events if event.type == "Dialogue"]
    silent: dict[int, str] = dict.fromkeys(_songs(dialogue, decisions), "song")
    for position, (event, decision) in enumerate(zip(dialogue, decisions, strict=True)):
        named: bool = bool(_RE_CREDIT_STYLE.search(event.style) or _RE_CREDIT_ACTOR.fullmatch(event.name))
        if decision == "displayed" and (named or _RE_CREDIT.match(visible_text(event.text))):
            silent[position] = "credit"
    return silent


def _songs(dialogue: Sequence[SSAEvent], decisions: Sequence[Decision]) -> list[int]:
    groups: defaultdict[str, Block] = defaultdict(list)
    speech: list[tuple[int, int]] = []
    for position, (event, decision) in enumerate(zip(dialogue, decisions, strict=True)):
        if classifier.sung(event) or is_drawing(event.text) or not visible_text(event.text):
            continue
        if _RE_SONG_ACTOR.fullmatch(event.name):
            groups[event.name].append((event.start, event.end, position))
        elif decision == "spoken":
            speech.append((event.start, event.end))
        elif not classifier._RE_PLACED.search(event.text):
            groups[f"style {event.style}"].append((event.start, event.end, position))
    return [
        position
        for lines in groups.values()
        for block in _blocks(lines)
        if _song_degree(block, dialogue, speech) >= SONG_SURE
        for _, _, position in block
    ]


def _blocks(lines: Block) -> Iterator[Block]:
    block: Block = []
    for line in sorted(lines):
        if block and line[0] - max(end for _, end, _ in block) > service._SONG_GAP_MS:
            yield block
            block = []
        block.append(line)
    yield block


def _song_degree(block: Block, dialogue: Sequence[SSAEvent], speech: Sequence[tuple[int, int]]) -> float:
    texts: set[str] = {visible_text(dialogue[position].text) for _, _, position in block}
    start: int = block[0][0]
    end: int = max(end for _, end, _ in block)
    length: int = max(1, end - start)
    sentences: int = sum(bool(_RE_LINE_END.search(text)) for text in texts)
    spoken: int = sum(max(0, min(last, end) - max(first, start)) for first, last in speech)
    return min(
        rise(len(texts), *SONG_LINES),
        rise(length, *SONG_MS),
        fall(sentences / len(texts), *SONG_SENTENCES),
        fall(spoken / length, *SONG_SPEECH),
        rise(sum(last - first for first, last, _ in block) / length, *SONG_COVER),
    )
