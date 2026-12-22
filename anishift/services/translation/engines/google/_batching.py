"""Index-preserving batched translation for the Google engine."""

from __future__ import annotations

from typing import TYPE_CHECKING

from anishift.errors import ErrorCode, TransientError
from anishift.services.translation.chunking import ZERO_WIDTH
from anishift.services.translation.engines.google.constants import LINE_SEPARATOR
from anishift.services.translation.errors import TranslationError
from anishift.services.translation.types import BatchedLine

if TYPE_CHECKING:
    from collections.abc import Callable


def _chunks(texts: list[str], batch_size: int, max_chars: int) -> list[list[str]]:
    """Split lines into chunks bounded by line count and character budget."""
    chunks: list[list[str]] = []
    current: list[str] = []
    current_chars = 0
    for text in texts:
        line_chars = len(text) + len(LINE_SEPARATOR)
        too_many = len(current) >= batch_size
        too_long = bool(current) and current_chars + line_chars > max_chars
        if too_many or too_long:
            chunks.append(current)
            current = []
            current_chars = 0
        current.append(text)
        current_chars += line_chars
    if current:
        chunks.append(current)
    return chunks


def _restore(text: str) -> str:
    """Strip zero-width separators and surrounding whitespace from a segment."""
    return text.replace(ZERO_WIDTH, "").strip()


def _per_line(
    prepared: list[str],
    translate_joined: Callable[[str], str],
) -> list[BatchedLine]:
    """Translate each line in its own call; pad source on a failure of that line alone."""
    out: list[BatchedLine] = []
    for line in prepared:
        try:
            translated = translate_joined(line)
        except Exception as error:
            if _ends_file(error):
                raise
            out.append(BatchedLine(text=line, ok=False))
            continue
        out.extend(_map_parts([line], [translated]))
    return out


def _translate_chunk(
    prepared: list[str],
    translate_joined: Callable[[str], str],
) -> list[BatchedLine]:
    """Translate one chunk via separator -> newline -> per-line ladder."""
    try:
        joined = LINE_SEPARATOR.join(prepared)
        result = translate_joined(joined)
        parts = result.split(LINE_SEPARATOR)
        if len(parts) == len(prepared):
            return _map_parts(prepared, parts)

        joined_nl = "\n".join(prepared)
        result_nl = translate_joined(joined_nl)
        parts_nl = result_nl.split("\n")
        if len(parts_nl) == len(prepared):
            return _map_parts(prepared, parts_nl)
    except Exception as error:
        if _ends_file(error):
            raise
    return _per_line(prepared, translate_joined)


def _ends_file(error: Exception) -> bool:
    """Whether *error* meets every further line too, so the ladder must report it instead of padding lines."""
    cancelled: bool = isinstance(error, TranslationError) and error.context.code is ErrorCode.CANCELLED
    return cancelled or isinstance(error, TransientError)


def _map_parts(prepared: list[str], parts: list[str]) -> list[BatchedLine]:
    """Map translated parts to lines; empty output for non-empty input pads source."""
    out: list[BatchedLine] = []
    for source, part in zip(prepared, parts, strict=True):
        restored = _restore(part)
        if not restored and source.strip():
            out.append(BatchedLine(text=source, ok=False))
        else:
            out.append(BatchedLine(text=restored, ok=True))
    return out


def translate_lines(
    texts: list[str],
    *,
    batch_size: int,
    max_chars: int,
    translate_joined: Callable[[str], str],
) -> list[BatchedLine]:
    """Translate lines with index<->index mapping guaranteed by construction."""
    if not texts:
        return []
    out: list[BatchedLine] = []
    for chunk in _chunks(texts, batch_size, max_chars):
        out.extend(_translate_chunk(chunk, translate_joined))
    return out


__all__ = ["translate_lines"]
