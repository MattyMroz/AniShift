"""Keep the songs of one series in a season file whose translations the owner may edit."""

from __future__ import annotations

import json
import re
from base64 import b64decode, b64encode
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Final

from anishift.services.songs.errors import SongFileError
from anishift.services.songs.types import Mood, Song, SongColors, SongLine, Syllable
from anishift.utils.safe_fs import safe_replace

__all__ = ["load_season", "save_season"]

# ── Constants ─────────────────────────────────────────────────────────────────

_RE_COLOR: Final[re.Pattern[str]] = re.compile(r"#[0-9A-Fa-f]{6}")
"""Colour written as ``#RRGGBB``."""


# ── Files ─────────────────────────────────────────────────────────────────────


def load_season(path: Path) -> tuple[Song, ...]:
    """Return the songs of a season file, none when the file does not exist yet."""
    try:
        document: Mapping[str, Any] = json.loads(path.read_text(encoding="utf-8-sig"))
        return tuple(_song(entry) for entry in document["songs"])
    except FileNotFoundError:
        return ()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        message: str = f"Season file could not be read: {path.name}"
        raise SongFileError(message) from error


def save_season(path: Path, songs: Iterable[Song]) -> None:
    """Write the season file atomically."""
    entries: str = ",\n".join(_entry(song) for song in songs)
    temporary: Path = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(f'{{"songs": [\n{entries}\n]}}\n', encoding="utf-8")
        safe_replace(temporary, path)
    except OSError as error:
        message: str = f"Season file could not be written: {path.name}"
        raise SongFileError(message) from error


# ── Songs ─────────────────────────────────────────────────────────────────────


def _entry(song: Song) -> str:
    """Return one song as JSON with every sung line in one row, its translation first."""
    head: dict[str, str] = {
        "id": song.song_id,
        "name": song.name,
        "title": song.title,
        "mood": song.mood or "",
        "glow": song.colors.glow,
        "outline": song.colors.outline,
        "fingerprint": b64encode(song.fingerprint).decode("ascii"),
    }
    lines: str = ",\n".join(_line_entry(line) for line in song.lines)
    return f'{json.dumps(head, ensure_ascii=False, indent=1).removesuffix("\n}")},\n "lines": [\n{lines}\n ]\n}}'


def _line_entry(line: SongLine) -> str:
    fields: dict[str, object] = {
        "polish": line.polish,
        "source": line.source,
        "start_ms": line.start_ms,
        "end_ms": line.end_ms,
        "syllables": [[syllable.start_ms, syllable.length_ms, syllable.text] for syllable in line.syllables],
    }
    return "  " + json.dumps(fields, ensure_ascii=False)


def _song(entry: Mapping[str, Any]) -> Song:
    return Song(
        song_id=str(entry["id"]),
        name=str(entry["name"]),
        title=str(entry["title"]),
        colors=SongColors(_color(entry["glow"]), _color(entry["outline"])),
        lines=tuple(_line(line) for line in entry["lines"]),
        fingerprint=b64decode(entry["fingerprint"], validate=True),
        mood=Mood(entry["mood"]) if entry["mood"] else None,
    )


def _line(entry: Mapping[str, Any]) -> SongLine:
    return SongLine(
        start_ms=int(entry["start_ms"]),
        end_ms=int(entry["end_ms"]),
        source=str(entry["source"]),
        polish=str(entry["polish"]),
        syllables=tuple(Syllable(int(start), int(length), str(text)) for start, length, text in entry["syllables"]),
    )


def _color(value: str) -> str:
    if _RE_COLOR.fullmatch(value) is None:
        message: str = "Song colour must be written as #RRGGBB"
        raise ValueError(message)
    return value
