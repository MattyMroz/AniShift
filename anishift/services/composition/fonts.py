"""Find the fonts ASS subtitles name, check them by family and choose the font files a container gains."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path
from string import ascii_lowercase, ascii_uppercase, digits
from typing import TYPE_CHECKING, Final

from pysubs2 import SSAFile
from pysubs2.exceptions import Pysubs2Error

from anishift.services.fonts import FontIndex, FontMatch, system_font_paths
from anishift.services.fonts.index import family_name
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "attachment_font_names",
    "embedded_fonts",
    "font_attachments",
    "font_embedding_warnings",
    "font_names",
    "replace_lost_fonts",
    "used_font_files",
]

logger = get_logger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

_STYLE_LINE: Final[re.Pattern[str]] = re.compile(r"^Style:\s*([^,]*),([^,]*),", re.MULTILINE)
"""V4+ style line whose second field carries the font name."""

_INLINE_FONT: Final[re.Pattern[str]] = re.compile(r"\\fn(?!0\s*[\\}])([^\\}]+)")
"""Inline font override inside an event's override block; ``\\fn0`` returns to the style font instead of naming one."""

_FONTS_SECTION: Final[re.Pattern[str]] = re.compile(r"^\[fonts\]", re.IGNORECASE | re.MULTILINE)
"""Header of the subtitle section carrying font files."""

_EMBEDDED_ALPHABET: Final[dict[int, int]] = str.maketrans(
    "".join(chr(33 + value) for value in range(64)), f"{ascii_uppercase}{ascii_lowercase}{digits}+/"
)
"""Base64 letter of each character that ASS writes six bits of an embedded file with."""

_FONT_SUFFIXES: Final[frozenset[str]] = frozenset({".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2"})
"""Attachment extensions treated as fonts."""

_PRESENCE_WEIGHT: Final[int] = 400
"""Weight asked for when only whether a font name is carried matters, not which variant draws it."""


def font_names(subtitle: Path) -> frozenset[str]:
    """Return every font referenced by styles and inline overrides."""
    try:
        text: str = subtitle.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return frozenset()
    names: set[str] = {match.group(2).strip() for match in _STYLE_LINE.finditer(text)}
    names.update(match.group(1).strip() for match in _INLINE_FONT.finditer(text))
    return frozenset(name.lstrip("@") for name in names if name)


def attachment_font_names(attachment_names: tuple[str, ...]) -> frozenset[str]:
    """Return normalized filename stems of font attachments, not family names."""
    return frozenset(
        Path(name).stem.casefold() for name in attachment_names if Path(name).suffix.casefold() in _FONT_SUFFIXES
    )


def font_embedding_warnings(subtitles: Sequence[Path], fonts: Sequence[Path]) -> tuple[str, ...]:
    """Return a warning for every font the subtitles name that no face of the given font files carries."""
    index: FontIndex = FontIndex.build(fonts, ())
    return tuple(f"font not embedded: {name}" for name in sorted(_used_names(subtitles)) if not _carried(index, name))


def used_font_files(fonts: Sequence[Path], subtitles: Sequence[Path]) -> tuple[Path, ...]:
    """Return the font files carrying a font name the subtitles use in a style or an inline override."""
    names: frozenset[str] = _used_names(subtitles)
    return tuple(path for path in fonts if _carries_any(FontIndex.build((path,), ()), names))


def font_attachments(fonts: Sequence[Path], present: Sequence[Path]) -> tuple[tuple[Path, str], ...]:
    """Return each font file to add with a free attachment name, skipping content the container already has."""
    digests: set[str] = {_digest(path) for path in present}
    names: set[str] = {path.name.casefold() for path in present}
    chosen: list[tuple[Path, str]] = []
    for path in fonts:
        digest: str = _digest(path)
        if digest in digests:
            continue
        name: str = _free_name(path, names)
        digests.add(digest)
        names.add(name.casefold())
        chosen.append((path, name))
    return tuple(chosen)


def embedded_fonts(subtitle: Path, folder: Path) -> tuple[Path, ...]:
    """Write the font files an ASS subtitle carries in itself, which libass loads without any folder; return them."""
    text: str = subtitle.read_bytes().decode("utf-8-sig", errors="replace")
    if not _FONTS_SECTION.search(text):
        return ()
    try:
        carried: SSAFile = SSAFile.from_string(text, format_="ass")
    except (Pysubs2Error, ValueError) as error:
        logger.warning("Embedded fonts not read", subtitle=subtitle.name, error_class=type(error).__name__)
        return ()
    folder.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for number, lines in enumerate(carried.fonts_opaque.values()):
        letters: str = "".join(lines).translate(_EMBEDDED_ALPHABET)
        try:
            data: bytes = base64.b64decode(letters + "=" * (-len(letters) % 4))
        except ValueError:
            logger.warning("Embedded font skipped", subtitle=subtitle.name, number=number)
            continue
        written.append(folder / f"embedded-{number}.ttf")
        written[-1].write_bytes(data)
    return tuple(written)


def replace_lost_fonts(subtitle: Path, fonts: Sequence[Path], dialogue_font: Path) -> None:
    """Name the dialogue font in the subtitles for every font libass finds neither in the font files nor installed."""
    index: FontIndex = FontIndex.build(fonts, system_font_paths())
    lost: frozenset[str] = frozenset(name for name in font_names(subtitle) if not _carried(index, name))
    family: str = family_name(dialogue_font)
    if not lost or not family:
        return

    def renamed(found: re.Match[str]) -> str:
        start, end = (place - found.start() for place in found.span(found.lastindex or 0))
        name: str = found[0][start:end].strip().lstrip("@")
        return found[0][:start] + family + found[0][end:] if name in lost else found[0]

    text: str = subtitle.read_bytes().decode("utf-8-sig", errors="replace")
    subtitle.write_bytes(_INLINE_FONT.sub(renamed, _STYLE_LINE.sub(renamed, text)).encode())
    logger.info("Lost fonts drawn with the dialogue font", font_count=len(lost))


def _used_names(subtitles: Sequence[Path]) -> frozenset[str]:
    return frozenset(name for subtitle in subtitles for name in font_names(subtitle))


def _carries_any(index: FontIndex, names: frozenset[str]) -> bool:
    return any(_carried(index, name) for name in names)


def _carried(index: FontIndex, name: str) -> bool:
    match: FontMatch | None = index.match(name, weight=_PRESENCE_WEIGHT, italic=False)
    return match is not None and match.exact


def _free_name(path: Path, taken: set[str]) -> str:
    name: str = path.name
    number: int = 1
    while name.casefold() in taken:
        number += 1
        name = f"{path.stem} ({number}){path.suffix}"
    return name


def _digest(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
