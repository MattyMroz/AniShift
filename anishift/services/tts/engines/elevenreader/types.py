"""Value types of the ElevenReader engine: account, sign-in, stream state and the redo mode."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import datetime

__all__ = [
    "AccountCleanup",
    "AccountSettings",
    "AlignmentChunk",
    "DocumentTrace",
    "ElevenReaderVoice",
    "LibraryState",
    "PlayerState",
    "Redo",
    "SessionRecord",
    "SignInOutcome",
    "SignOutOutcome",
    "UploadedRead",
]


@dataclass(frozen=True, slots=True)
class ElevenReaderVoice:
    """One selectable ElevenReader voice."""

    alias: str
    label: str
    voice_id: str


class Redo(StrEnum):
    """How a part the server left unread is recorded again and put in place of the bad recording."""

    LINE = "line"
    """The bad part alone; its recording replaces the bad part."""

    PARAGRAPH = "paragraph"
    """The bad part with the part before and after it as one document; that whole recording replaces all three."""


class LibraryState(StrEnum):
    """What the library page showed."""

    READY = "ready"
    SIGNED_OUT = "signed_out"
    UNAVAILABLE = "unavailable"


class SignInOutcome(StrEnum):
    """Result of a sign-in action: a window opened for the owner, or a driven window that waited for the sign-in."""

    OPENED = "opened"
    SIGNED_IN = "signed_in"
    SIGNED_OUT = "signed_out"
    BUSY = "busy"
    NO_CHROME = "no_chrome"
    FAILED = "failed"


class SignOutOutcome(StrEnum):
    """Result of the sign-out action that deletes the ElevenReader cookies and site data."""

    SIGNED_OUT = "signed_out"
    BUSY = "busy"
    NO_CHROME = "no_chrome"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AccountSettings:
    """Default voice and playback speed of the account; None marks a field the account did not report."""

    voice_id: str | None
    speed: float | None


@dataclass(frozen=True, slots=True)
class DocumentTrace:
    """One uploaded document until it is deleted: its read id once known, else its upload window and title digests."""

    pressed_at: float
    listed_by: float
    titles: frozenset[str]
    read_id: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """Last sign-in state, owed account cleanup and last App Check renewal, without secrets or document text."""

    signed_in: bool
    checked_at: datetime
    restore: AccountSettings | None = None
    documents: tuple[DocumentTrace, ...] = ()
    app_check_renewed_at: datetime | None = None

    @property
    def delete_document(self) -> bool:
        """Whether an uploaded document may still be in the library."""
        return bool(self.documents)

    @property
    def cleanup_pending(self) -> bool:
        """Whether the account may still hold an uploaded document or changed settings."""
        return self.restore is not None or self.delete_document


@dataclass(slots=True)
class AccountCleanup:
    """Account changes to undo: settings and every uploaded document not yet deleted."""

    restore: AccountSettings | None = None
    documents: list[DocumentTrace] = field(default_factory=list)

    @property
    def pending(self) -> tuple[str, ...]:
        """Return the kinds of steps still to run, in execution order."""
        kinds: list[str] = []
        if self.restore is not None:
            kinds.append("restore_settings")
        if any(document.read_id is not None for document in self.documents):
            kinds.append("delete_read")
        if any(document.read_id is None for document in self.documents):
            kinds.append("delete_orphan")
        return tuple(kinds)

    def swap(self, old: DocumentTrace, new: DocumentTrace) -> None:
        """Put *new* in place of *old*."""
        self.documents[self.documents.index(old)] = new


@dataclass(frozen=True, slots=True)
class UploadedRead:
    """Library entry created by one upload; id and token stay in memory only."""

    read_id: str = field(repr=False)
    char_count: int
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class PlayerState:
    """Player position and document length, both in characters."""

    value: float
    length: float


@dataclass(frozen=True, slots=True)
class AlignmentChunk:
    """Characters of one audio chunk with times relative to the chunk start; *silent* marks text sent without speech."""

    offset_ms: float
    chars: tuple[str, ...]
    starts_ms: tuple[float, ...]
    durations_ms: tuple[float, ...]
    silent: bool = False
