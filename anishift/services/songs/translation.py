"""Write the Polish version of one song and let the model edit it once."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

from anishift.services.llm.errors import LlmError
from anishift.services.llm.types import LlmMessage, LlmRequest, LlmResponse, LlmRole, TextPart
from anishift.services.songs.errors import SongTranslationError
from anishift.services.songs.prompts import SongPrompts, load_prompts
from anishift.services.songs.types import CatalogSong, Mood, SongLine
from anishift.services.translation.engines.llm.line_contract import (
    ParsedResponse,
    is_output_limit,
    parse_response,
    serialize_request,
)
from anishift.utils.logger import get_logger

__all__ = [
    "EDITOR_TEMPERATURE",
    "WRITER_TEMPERATURE",
    "LineTranslator",
    "SongModels",
    "TranslatedSong",
    "translate_song",
]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

WRITER_TEMPERATURE: Final[float] = 0.8
"""Sampling temperature the writing prompt was tuned with."""

EDITOR_TEMPERATURE: Final[float] = 0.3
"""Sampling temperature the editing prompt was tuned with."""

_ATTEMPTS: Final[int] = 2
"""Requests for the first version of one song: the writing and one correction."""

_CUT_ANSWER: Final[str] = "Odpowiedź urwała się przed końcem."
"""Reason sent back when the first answer reached the output limit."""

_RE_SONG_HEADING: Final[re.Pattern[str]] = re.compile(r"^#+ *Piosenka\s*$", re.M)
"""Heading between the literal meaning and the song."""

_RE_MOOD: Final[re.Pattern[str]] = re.compile(r"^\W*Nastrój[^\w\n]+(\w+)", re.M)
"""First word of the mood line."""


# ── Types ─────────────────────────────────────────────────────────────────────


class LineTranslator(Protocol):
    """The part of ``LlmService`` a song needs."""

    def complete(self, request: LlmRequest) -> LlmResponse:
        """Run one completion request."""
        ...


@dataclass(frozen=True, slots=True)
class SongModels:
    """Services that write and edit a song; two, because the temperature belongs to the whole ``LlmService``."""

    writer: LineTranslator
    editor: LineTranslator


@dataclass(frozen=True, slots=True)
class TranslatedSong:
    """Polish text of every line in order, and the mood when the model named a known one."""

    texts: tuple[str, ...] = field(repr=False)
    mood: Mood | None


# ── Translations ──────────────────────────────────────────────────────────────


def translate_song(models: SongModels, song: CatalogSong, lines: Sequence[SongLine], *, about: str) -> TranslatedSong:
    """Return the edited song, or its first version after a broken edit; raise when that version breaks twice."""
    prompts: SongPrompts = load_prompts()
    numbers: range = range(1, len(lines) + 1)
    records: str = serialize_request([(number, line.source) for number, line in zip(numbers, lines, strict=True)])
    talk: list[LlmMessage] = [
        _message(LlmRole.SYSTEM, prompts.system),
        _message(LlmRole.USER, prompts.rules, _background(song, about), f"# Rekordy\n\n{records}"),
    ]
    answer, written = _write(models.writer, talk, prompts, song, numbers)
    talk += [_message(LlmRole.ASSISTANT, answer), _message(LlmRole.USER, prompts.edit)]
    texts: tuple[str, ...] = _edit(models.editor, talk, song, numbers) or written
    changed: int = sum(text != first for text, first in zip(texts, written, strict=True))
    logger.info("Song translated", song=song.name, lines=len(texts), edited=changed)
    return TranslatedSong(texts, _mood(answer))


def _write(
    writer: LineTranslator, talk: list[LlmMessage], prompts: SongPrompts, song: CatalogSong, numbers: range
) -> tuple[str, tuple[str, ...]]:
    """Return the first answer with correct numbers and its song, adding a refused answer to the talk."""
    for attempt in range(1, _ATTEMPTS + 1):
        response: LlmResponse = writer.complete(LlmRequest(tuple(talk)))
        parsed: ParsedResponse = parse_response(_song_part(response.text), numbers, partial=False)
        cut: bool = is_output_limit(response.finish_reason)
        if parsed.violation is None and not cut:
            return response.text, _texts(parsed, numbers)
        reason: str = _CUT_ANSWER if cut or parsed.violation is None else parsed.violation.message
        logger.warning("Song translation rejected", song=song.name, attempt=attempt, cut=cut, reason=reason)
        talk += [_message(LlmRole.ASSISTANT, response.text), _message(LlmRole.USER, prompts.correct(reason))]
    message: str = "The model returned an incomplete song twice"
    raise SongTranslationError(message)


def _edit(
    editor: LineTranslator, talk: Sequence[LlmMessage], song: CatalogSong, numbers: range
) -> tuple[str, ...] | None:
    """Return the edited song, none when the edit failed, was cut or broke the numbers."""
    try:
        response: LlmResponse = editor.complete(LlmRequest(tuple(talk)))
    except LlmError as error:
        logger.warning("Song edit failed", song=song.name, reason=type(error).__name__)
        return None
    edited: ParsedResponse = parse_response(response.text, numbers, partial=False)
    cut: bool = is_output_limit(response.finish_reason)
    if edited.violation is None and not cut:
        return _texts(edited, numbers)
    logger.warning(
        "Song edit rejected", song=song.name, cut=cut, violation=edited.violation and edited.violation.kind.value
    )
    return None


def _message(role: LlmRole, *texts: str) -> LlmMessage:
    return LlmMessage(role, tuple(TextPart(text) for text in texts))


def _background(song: CatalogSong, about: str) -> str:
    return f"# Seria\n\n{about}\n\nPiosenka: {song.title}, wykonanie: {song.singers or 'nieznane'}."


# ── Answers ───────────────────────────────────────────────────────────────────


def _song_part(answer: str) -> str:
    parts: list[str] = _RE_SONG_HEADING.split(answer, maxsplit=1)
    return parts[1] if len(parts) > 1 else ""


def _texts(parsed: ParsedResponse, numbers: range) -> tuple[str, ...]:
    return tuple(parsed.entries[number] for number in numbers)


def _mood(answer: str) -> Mood | None:
    named: re.Match[str] | None = _RE_MOOD.search(answer)
    return None if named is None else Mood.named(named[1])
