"""Classify subtitle styles using the measured mm_avh heuristic."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Final

from anishift.services.subtitles.fuzzy import rise
from anishift.services.subtitles.text import is_drawing

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pysubs2 import SSAEvent, SSAFile

__all__ = [
    "Category",
    "StyleVerdict",
    "classify_styles",
    "dedup_animation",
    "dialogue_style",
    "main_dialogue_style",
    "screen_style",
    "sung",
    "written_in_capitals",
]

# ── Constants ─────────────────────────────────────────────────────────────────

_BACKSLASH: Final[str] = chr(92)
"""Literal backslash used to build ASS tag expressions."""


# ── ASS tag signatures ──────────────────────────────────────────────────────
_RE_POS: Final[re.Pattern[str]] = re.compile(_BACKSLASH + _BACKSLASH + r"(pos|move|clip|frz|fad|org|t\()")
"""Positioning and animation tags typical of on-screen typesetting."""

_RE_KARA: Final[re.Pattern[str]] = re.compile(_BACKSLASH + _BACKSLASH + r"[kK][fo]?[0-9]")
"""Karaoke timing tags typical of song lines."""

_RE_PUNCT: Final[re.Pattern[str]] = re.compile(r'[.!?…»"]')
"""Sentence punctuation signalling dialogue."""


# ── Style-name signatures (supporting, not decisive on their own) ───────────
_RE_SONG: Final[re.Pattern[str]] = re.compile(
    r"\bop\b|\bed\b|opening|ending|song|lyric|piosenk|karaoke|insert.?song|theme", re.I
)
"""Style names suggesting an opening, ending or insert song."""

_RE_SONG_NAME: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[^a-z])(?:nc)?(?:op|ed|ins|insert|in(?=[0-9]))(?:[0-9]+|up|down|bg)?(?:$|[^a-z])", re.I
)
"""Song style names written as release codes, such as ``EDup``, ``OP_EN_blue``, ``ED1 - ENG`` or ``IN01``."""

_RE_SONG_CREDIT: Final[re.Pattern[str]] = re.compile(r"\S\s+-\s+\S.*\[[a-z]{2,3}\](?:\s*\d+)?\s*$", re.I)
"""Song style names written as a credit with a language tag, such as ``East Of Eden - Ghost Sequence [PL]``."""

_RE_NOTE: Final[re.Pattern[str]] = re.compile(r"disclaimer|\bnote\b|notka|przypis|tln|t/n|credit|copyright", re.I)
"""Style names suggesting a translator note or credit."""

_RE_SIGN: Final[re.Pattern[str]] = re.compile(
    r"sign|znak|kartka|title|next_ep|acquired|chyron|chapter|^ts$|typeset|caption.?box|box$", re.I
)
"""Style names suggesting an on-screen sign, title or chapter card."""

_RE_DLG: Final[re.Pattern[str]] = re.compile(
    r"default|main|dialog|narrat|italic|flashback|tirets|thought|mysli|myśli|alter|overlap|\bsub(title)?\b|\balt\b",
    re.I,
)
"""Style names suggesting dialogue, narration or thoughts."""


# ── Capitals ────────────────────────────────────────────────────────────────
_CAPS_SHARE: Final[tuple[float, float]] = (0.6, 0.85)
"""Share of capital letters over which a line becomes written in capitals."""

_CAPS_MIN_LETTERS: Final[int] = 2
"""Fewest letters a line needs before its capitals count."""

_DEGREE_TRUE: Final[float] = 0.5
"""Fuzzy degree from which a line counts as written in capitals."""


# ── Animation deduplication thresholds ──────────────────────────────────────
_DEDUP_MIN_REPEAT: Final[int] = 5
"""Minimum repeated lines required for animation deduplication."""

_DEDUP_WINDOW_MS: Final[int] = 2000
"""Maximum median start gap for animation deduplication."""


# ── Style classification thresholds ─────────────────────────────────────────
_DRAW_SIGN_RATIO: Final[float] = 0.30
"""Vector-drawing line ratio above which a style is a sign (shape)."""

_KARA_SONG_RATIO: Final[float] = 0.30
"""Karaoke line ratio above which a style is an OP/ED song."""

_DLG_MAX_POS_RATIO: Final[float] = 0.50
"""Max positioning ratio for the confident-dialogue-variant shortcut."""

_SCORE_DIALOG: Final[float] = 0.55
"""Score at or above which a style is classified as DIALOG."""

_SCORE_SIGN: Final[float] = 0.25
"""Score at or below which a style is classified as SIGN."""

_FRAC_DIALOG_MIN: Final[float] = 0.20
"""File-share ratio at or above which a style earns the share score."""

_POS_LOW_MAX: Final[float] = 0.40
"""Positioning ratio below which a style earns the low-positioning score."""

_PUNCT_MIN: Final[float] = 0.30
"""Punctuation ratio above which a style earns the punctuation score."""

_AVG_TEXT_MIN: Final[int] = 12
"""Average plain-text length at or above which a style earns the length score."""

_POS_HIGH_MIN: Final[float] = 0.60
"""Positioning ratio above which a style is penalised as typesetting."""


class Category(Enum):
    """Subtitle style category for auto mode."""

    DIALOG = "DIALOG"
    SIGN = "SIGN"
    UNCERTAIN = "UNCERTAIN"


@dataclass(slots=True, frozen=True)
class StyleVerdict:
    """Classification verdict for a single style."""

    style: str
    category: Category
    confidence: float
    line_count: int
    raw_line_count: int


@dataclass(slots=True)
class _StyleMetrics:
    n: int = 0
    raw_n: int = 0
    pos: int = 0
    draw: int = 0
    kara: int = 0
    punct: int = 0
    txt: int = 0


def dedup_animation(events: list[SSAEvent]) -> tuple[list[SSAEvent], int]:
    """Collapse repeated typesetting animation lines into one occurrence."""
    by_key: dict[tuple[str, str], list[SSAEvent]] = defaultdict(list)
    for event in events:
        by_key[(event.style, event.plaintext.strip())].append(event)

    keep: list[SSAEvent] = []
    removed = 0
    for (_style, text), group in by_key.items():
        if len(group) < _DEDUP_MIN_REPEAT or not text:
            keep.extend(group)
            continue
        starts = sorted(event.start for event in group)
        diffs = [starts[i + 1] - starts[i] for i in range(len(starts) - 1)]
        median_gap = sorted(diffs)[len(diffs) // 2] if diffs else 0
        if median_gap >= _DEDUP_WINDOW_MS:
            keep.extend(group)
            continue
        keep.append(min(group, key=lambda event: event.start))
        removed += len(group) - 1
    return keep, removed


def _classify_metrics(metrics: _StyleMetrics, style: str, total: int) -> tuple[Category, float]:
    n = metrics.n
    pos, draw, kara, punct = metrics.pos / n, metrics.draw / n, metrics.kara / n, metrics.punct / n
    avg, frac = metrics.txt / n, metrics.n / total
    if draw > _DRAW_SIGN_RATIO or kara > _KARA_SONG_RATIO:
        return Category.SIGN, 0.95
    if _song_style(style) or _RE_NOTE.search(style):
        return Category.SIGN, 0.9
    if _RE_DLG.search(style) and pos < _DLG_MAX_POS_RATIO and draw == 0:
        return Category.DIALOG, 0.85
    score = 0.0
    if frac >= _FRAC_DIALOG_MIN:
        score += 0.35
    if pos < _POS_LOW_MAX:
        score += 0.25
    if punct > _PUNCT_MIN:
        score += 0.20
    if avg >= _AVG_TEXT_MIN:
        score += 0.10
    if _RE_DLG.search(style):
        score += 0.15
    if _RE_SIGN.search(style):
        score -= 0.25
    if pos > _POS_HIGH_MIN:
        score -= 0.30
    if score >= _SCORE_DIALOG:
        return Category.DIALOG, round(min(score, 0.99), 2)
    if score <= _SCORE_SIGN:
        return Category.SIGN, round(min(1 - score, 0.95), 2)
    return Category.UNCERTAIN, 0.5


def classify_styles(subs: SSAFile) -> list[StyleVerdict]:
    """Classify every style used by Dialogue events."""
    events = [event for event in subs.events if event.type == "Dialogue"]
    if not events:
        return []
    deduped, _ = dedup_animation(events)
    total = len(deduped)
    metrics: dict[str, _StyleMetrics] = defaultdict(_StyleMetrics)
    for event in events:
        metrics[event.style].raw_n += 1
    for event in deduped:
        entry = metrics[event.style]
        entry.n += 1
        if _RE_POS.search(event.text):
            entry.pos += 1
        if is_drawing(event.text):
            entry.draw += 1
        if _RE_KARA.search(event.text):
            entry.kara += 1
        plain = event.plaintext
        entry.txt += len(plain)
        if _RE_PUNCT.search(plain):
            entry.punct += 1
    verdicts: list[StyleVerdict] = []
    for style, entry in sorted(metrics.items(), key=lambda kv: -kv[1].n):
        if entry.n == 0:
            continue
        category, confidence = _classify_metrics(entry, style, total)
        verdicts.append(StyleVerdict(style, category, confidence, entry.n, entry.raw_n))
    return verdicts


def main_dialogue_style(verdicts: Sequence[StyleVerdict]) -> str | None:
    """Return the DIALOG style with the most lines, or None when no style is DIALOG."""
    dialogue: list[StyleVerdict] = [verdict for verdict in verdicts if verdict.category is Category.DIALOG]
    return max(dialogue, key=lambda verdict: verdict.line_count).style if dialogue else None


def dialogue_style(style: str, category: Category) -> bool:
    """Tell whether the lines of a style are dialogue by default: by its verdict, or by its name when uncertain."""
    return category is Category.DIALOG or (category is Category.UNCERTAIN and bool(_RE_DLG.search(style)))


def screen_style(style: str) -> bool:
    """Tell whether a style name suggests text that nobody says: a sign, a translator note or a credit."""
    return bool(_RE_SIGN.search(style) or _RE_NOTE.search(style))


def written_in_capitals(text: str) -> bool:
    """Tell whether a visible text is written in capitals, from 72.5% capital letters among at least two."""
    letters: list[str] = [char for char in text if char.isalpha()]
    if len(letters) < _CAPS_MIN_LETTERS:
        return False
    return rise(sum(char.isupper() for char in letters) / len(letters), *_CAPS_SHARE) >= _DEGREE_TRUE


def sung(event: SSAEvent) -> bool:
    """Tell whether a line belongs to a song by its style name or karaoke tags."""
    return _song_style(event.style) or bool(_RE_KARA.search(event.text))


def _song_style(style: str) -> bool:
    return bool(_RE_SONG.search(style) or _RE_SONG_NAME.search(style) or _RE_SONG_CREDIT.search(style))
