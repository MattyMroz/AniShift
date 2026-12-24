"""Changes made on the Lista tab: what they do before the resident answers, how they are taken back and the form."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Final

from rich.cells import cell_len
from rich.text import Text

from anishift.application import (
    EntryEdit,
    ListChanged,
    ListNotice,
    ListRow,
    MalChange,
    MalEntry,
    MalKind,
    MalListed,
    MalListError,
    MalStatus,
    MalTitle,
    encode_view,
    entry_added,
    entry_changed,
    entry_edited,
    list_notice_sentence,
)
from anishift.cli.interactive.anime_view import (
    LEAST_CELLS,
    beside_cover,
    cover_columns,
    fit,
    notice_lines,
    place_cover,
    spaced_symbols,
)
from anishift.cli.interactive.mal_list_view import (
    COLUMN_CHOICES,
    MINUS,
    NO_VALUE,
    WORDS,
    ListFilter,
    progress_text,
    shown_name,
    volumes_text,
)
from anishift.cli.interactive.menu import pack_keys, paint_form
from anishift.cli.interactive.pointer import CRUMB_SEPARATOR, POINTER, Click, ClickKind, mark_inert, mark_target
from anishift.cli.interactive.state_texts import safe_text
from anishift.text.plural import plural

__all__ = [
    "CONFIRM_ABOVE",
    "RATE_HINT",
    "Action",
    "EntryForm",
    "FormPainted",
    "Message",
    "Operation",
    "Question",
    "Speech",
    "addition",
    "change",
    "entries_text",
    "outcome",
    "removal",
    "render_form",
    "same_values",
    "score_text",
    "skipped_text",
    "undo",
    "watched",
]

# ── Constants ─────────────────────────────────────────────────────────────────

CONFIRM_ABOVE: Final[int] = 20
"""Entries one press may change without a second one."""

UNDO_HINT: Final[str] = "Ctrl+Z cofnij"
"""End of every message about a change that can be taken back."""

_FULL_ON_MAL: Final[str] = " · MAL daje tu zawsze pełną liczbę"
"""Why an undo brought a completed entry back with a higher number than it had."""

RATE_HINT: Final[str] = "oceń cyfrą 1\u20130"
"""Next step for a completed entry without a score."""

_TITLE_CELLS: Final[int] = 10
"""Fewest cells a title keeps in a message; a longer sentence is cut at its end instead."""

_BEST_SCORE: Final[int] = 10
"""Score the key 0 gives."""

_LONGEST: Final[int] = 99_999
"""Largest number of episodes, chapters or volumes the form takes for a title of unknown length."""

_SPARE_NUMBER: Final[int] = 999
"""Number the form leaves room for when the length of a title is unknown."""

_STATUSES: Final[tuple[MalStatus, ...]] = tuple(MalStatus)
"""Statuses in the order of the filters."""

_UNCHANGED: Final[str] = "bez zmian"
"""Value of a form row that leaves every marked entry as it is."""

_FULL_NUMBER: Final[str] = "pełna liczba"
"""Episodes, chapters or volumes of marked entries that all become completed."""

_SCORE_ROW: Final[int] = 1
"""Place of the score in the form, between the status and the numbers."""

_LABEL_GAP: Final[int] = 3
"""Blank cells between the longest label of the form and the values."""

_FEWEST_CELLS: Final[int] = 30
"""Fewest cells for the choices beside the cover, where every status still fits in 2 lines."""

_TITLE_ROWS: Final[int] = 2
"""Rows of the title of the form and of the blank line under it."""

_FORM_KEY: Final[str] = "mal_form:"
"""Prefix of the key a click in the form sends, followed by the row and by what was clicked in it."""

_MOVE_HINT: Final[str] = "↑↓ wybierz · ←→ zmień"
"""Keys of the form that change nothing in the list."""

_SAVE_HINT: Final[str] = f"{_MOVE_HINT} · cyfry wpisz · Backspace kasuj · Esc zapisz i wróć"
"""Keys of a form that saves what it shows when the owner leaves it."""

_ADD_HINT: Final[str] = f"{_MOVE_HINT} · Enter dodaj na listę · Esc wróć bez dodania"
"""Keys of an untouched form of a title outside the list."""

_QUESTION_HINT: Final[str] = "Enter zapisz · Esc wyjdź bez zapisu"
"""Keys of a form that asks whether to change many entries."""


# ── Types ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Message:
    """One sentence around a title, which alone shortens when the line is too narrow."""

    lead: str
    title: str = ""
    tail: str = ""

    def fitted(self, width: int) -> str:
        """Return the sentence with the title cut to what *width* leaves for it."""
        room: int = width - cell_len(self.lead) - cell_len(self.tail)
        return f"{self.lead}{fit(self.title, max(room, _TITLE_CELLS))}{self.tail}"


@dataclass(frozen=True, slots=True)
class Question:
    """A change that waits for a second press of the same *key* on the same entries."""

    key: str
    mal_ids: frozenset[int]
    message: Message


@dataclass(slots=True)
class _News:
    message: Message
    number: int | None = None
    painted: bool = False


class Action(StrEnum):
    """Resident command that carries out one operation."""

    CHANGE = "list_change_many"
    ADD = "list_add_many"
    REMOVE = "list_remove_many"


@dataclass(slots=True, eq=False)
class Operation:
    """One change of one or many entries, first as the panel expects it and later as the resident answered it."""

    kind: MalKind
    action: Action
    at: datetime
    edits: Mapping[int, EntryEdit]
    before: dict[int, ListRow] = field(default_factory=dict, repr=False)
    after: dict[int, ListRow] = field(default_factory=dict, repr=False)
    outside: Mapping[int, ListRow] = field(default_factory=dict, repr=False)
    hides: bool = False
    undoes: Operation | None = field(default=None, repr=False)
    left: int = 0
    skipped: int = 0
    failed: bool = False
    searched: bool = False

    def put_on(self, rows: MutableMapping[int, ListRow]) -> None:
        """Show this operation on *rows* before the resident answered."""
        for mal_id, edit in self.edits.items():
            if self.action is Action.REMOVE and mal_id in self.outside:
                rows[mal_id] = self.outside[mal_id]
            elif self.action is Action.REMOVE:
                rows.pop(mal_id, None)
            elif (row := _applied(self, rows, mal_id, edit)) is not None:
                rows[mal_id] = row

    def expect(self, rows: Mapping[int, ListRow]) -> None:
        """Remember the entries of *rows* around this operation until the resident answers with the real ones."""
        shown: dict[int, ListRow] = {mal_id: rows[mal_id] for mal_id in self.edits if mal_id in rows}
        self.before = dict(shown)
        self.put_on(shown)
        self.after = shown

    def rebase(self) -> None:
        """Take the values to be restored from the answer to the undone operation, which may differ from the guess."""
        if self.undoes is not None:
            self.edits = {mal_id: _restoring(self.undoes, mal_id) for mal_id in self.edits}

    def payload(self) -> dict[str, object]:
        """Return the content of the resident command."""
        seen: dict[int, dict[str, object]] = self._seen()
        if self.action is Action.REMOVE:
            removal: dict[str, object] = {"kind": self.kind.value, "mal_ids": list(self.edits)}
            if not self.hides:
                removal["hide"] = False
            if self.undoes is not None:
                removal["seen"] = [{"mal_id": mal_id, "listed": listed} for mal_id, listed in seen.items()]
            elif outside := [mal_id for mal_id in self.edits if (row := self.before.get(mal_id)) and not row.listed]:
                removal["outside"] = outside
            return removal
        changes: list[dict[str, object]] = [
            {"mal_id": mal_id, "edit": encode_view(edit), **({"seen": seen[mal_id]} if mal_id in seen else {})}
            for mal_id, edit in self.edits.items()
        ]
        return {"kind": self.kind.value, "changes": changes}

    def _seen(self) -> dict[int, dict[str, object]]:
        left: Mapping[int, ListRow] = {} if self.undoes is None else self.undoes.after
        return {
            mal_id: encode_view(listed)
            for mal_id in self.edits
            if mal_id in left and (listed := left[mal_id].listed) is not None
        }

    @property
    def changes_anything(self) -> bool:
        """Whether any entry differs around this operation."""
        return any(not same_values(self.before.get(mal_id), self.after.get(mal_id)) for mal_id in self.edits)


def _applied(operation: Operation, rows: Mapping[int, ListRow], mal_id: int, edit: EntryEdit) -> ListRow | None:
    adding: bool = operation.action is Action.ADD
    row: ListRow | None = operation.outside.get(mal_id) if adding else rows.get(mal_id)
    if row is None or (adding and mal_id in rows and rows[mal_id].listed is not None):
        return None
    try:
        written: MalChange = (
            entry_added(row.title, edit)
            if operation.action is Action.ADD
            else entry_edited(MalEntry(row.title, row.listed), edit)
        )
    except MalListError:
        return None
    return None if written == MalChange() else entry_changed(row, written, operation.at)


# ── Operations ────────────────────────────────────────────────────────────────


def change(rows: Sequence[ListRow], edits: Mapping[int, EntryEdit], at: datetime) -> Operation | None:
    """Return the operation that gives *rows* their *edits*, without the ones that change nothing."""
    differing: dict[int, EntryEdit] = {}
    for row in rows:
        edit: EntryEdit | None = edits.get(row.title.mal_id)
        if edit is None:
            continue
        written: MalChange = entry_edited(MalEntry(row.title, row.listed), edit)
        if not same_values(row, entry_changed(row, written, at)):
            differing[row.title.mal_id] = edit
    return Operation(rows[0].title.kind, Action.CHANGE, at, differing) if differing else None


def addition(row: ListRow, edit: EntryEdit, at: datetime) -> Operation:
    """Return the operation that adds the title of *row*, which is outside the list."""
    mal_id: int = row.title.mal_id
    return Operation(row.title.kind, Action.ADD, at, {mal_id: edit}, outside={mal_id: replace(row, listed=None)})


def removal(rows: Sequence[ListRow], at: datetime) -> Operation:
    """Return the operation that removes *rows* from the list and hides downloaded titles outside it."""
    kind: MalKind = rows[0].title.kind
    return Operation(kind, Action.REMOVE, at, {row.title.mal_id: EntryEdit() for row in rows}, hides=True)


def undo(done: Operation, rows: Mapping[int, ListRow], at: datetime) -> Operation:
    """Return the operation that takes *done* back, leaving every entry that something newer changed since."""
    differing: list[int] = [
        mal_id for mal_id in done.edits if not same_values(done.before.get(mal_id), done.after.get(mal_id))
    ]
    kept: list[int] = [mal_id for mal_id in differing if _untouched(done, mal_id, rows.get(mal_id))]
    action: Action = {Action.CHANGE: Action.CHANGE, Action.ADD: Action.REMOVE, Action.REMOVE: Action.ADD}[done.action]
    if _hid_outside(done):
        action = Action.REMOVE
    return Operation(
        done.kind,
        action,
        at,
        {mal_id: _restoring(done, mal_id) for mal_id in kept},
        outside={
            mal_id: replace(done.before[mal_id], listed=None)
            for mal_id in kept
            if mal_id in done.before and (action is Action.ADD or done.before[mal_id].listed is None)
        },
        undoes=done,
        left=len(differing) - len(kept),
    )


def _hid_outside(operation: Operation) -> bool:
    return operation.hides and bool(operation.before) and all(row.listed is None for row in operation.before.values())


def watched(answer: ListChanged, at: datetime) -> tuple[Operation | None, Message]:
    """Return the change made by marking one episode as watched, none when the list had it already, and its message."""
    row: ListRow = answer.entries[0]
    mal_id: int = row.title.mal_id
    before: dict[int, ListRow] = {item.title.mal_id: item for item in answer.before}
    older: ListRow | None = before.get(mal_id)
    operation: Operation = Operation(
        row.title.kind,
        Action.ADD if older is None or older.listed is None else Action.CHANGE,
        at,
        {mal_id: EntryEdit()},
        before=before,
        after={mal_id: row},
    )
    name: str = safe_text(shown_name(row.title))
    if operation.changes_anything:
        lead: str = "Dodano " if operation.action is Action.ADD else ""
        return operation, Message(lead, name, "".join(f" · {part}" for part in _row_differences(older, row)))
    progress: int = 0 if row.listed is None else row.listed.progress or 0
    return None, Message("", name, f" · MAL ma już {progress} · nic nie zmieniono")


def same_values(first: ListRow | None, second: ListRow | None) -> bool:
    """Return whether both rows say the same about status, score and progress."""
    if first is None or second is None:
        return first is second
    return _watched(first) == _watched(second) and _scored(first) == _scored(second)


def _watched(row: ListRow) -> tuple[MalStatus | None, int, int] | None:
    listed: MalListed | None = row.listed
    return None if listed is None else (listed.status, listed.progress or 0, listed.volumes or 0)


def _scored(row: ListRow) -> int:
    return 0 if row.listed is None else row.listed.score or 0


def _untouched(done: Operation, mal_id: int, current: ListRow | None) -> bool:
    after: ListRow | None = done.after.get(mal_id)
    before: ListRow | None = done.before.get(mal_id)
    if done.action is not Action.CHANGE or after is None or before is None or current is None:
        return same_values(after, current)
    watched: bool = _watched(before) == _watched(after) or _watched(after) == _watched(current)
    return watched and (_scored(before) == _scored(after) or _scored(after) == _scored(current))


def _restoring(done: Operation, mal_id: int) -> EntryEdit:
    before: ListRow | None = done.before.get(mal_id)
    after: ListRow | None = done.after.get(mal_id)
    if before is None or before.listed is None:
        return EntryEdit()
    listed: MalListed = before.listed
    edit: EntryEdit = EntryEdit()
    if after is None or _scored(before) != _scored(after):
        edit = replace(edit, score=_scored(before))
    if after is not None and _watched(before) == _watched(after):
        return edit
    edit = replace(edit, status=listed.status)
    title: MalTitle = before.title
    progress: int | None = _allowed(listed.progress, title.parts, status=listed.status)
    if title.kind is MalKind.ANIME:
        return replace(edit, progress=progress)
    return replace(edit, progress=progress, volumes=_allowed(listed.volumes, title.volumes, status=listed.status))


def _allowed(number: int | None, limit: int | None, *, status: MalStatus | None) -> int | None:
    if limit is None:
        return number or 0
    if status is MalStatus.COMPLETED and (number or 0) < limit:
        return None
    return min(number or 0, limit)


# ── Messages ──────────────────────────────────────────────────────────────────


class Speech:
    """The line under the table: a question, else the answer to the last key, else news not painted before."""

    def __init__(self) -> None:
        self.question: Question | None = None
        self._answer: Message | None = None
        self._about: Operation | None = None
        self._news: list[_News] = []
        self._heard: int = -1

    def begin(self) -> Question | None:
        """Forget what the owner has read as a new key arrives and return the question it may confirm."""
        question, self.question = self.question, None
        self._answer = self._about = None
        if self._news and self._news[0].painted:
            self._news.pop(0)
        return question

    def say(self, message: Message, about: Operation | None = None) -> None:
        """Answer the last key, *about* the change it made when it made one."""
        self._answer, self._about = message, about

    def correct(self, about: Operation, message: Message) -> None:
        """Replace the answer *about* one change, unless another key was pressed since."""
        if self._about is about:
            self._answer = message

    def warn(self, message: Message) -> None:
        """Tell a failure before any other news and drop the answer it makes untrue."""
        self._answer = self._about = None
        self._news.insert(0, _News(message))

    def add(self, message: Message) -> None:
        """Tell what happened without a key, after the failures of the keys and before the resident's notices."""
        self._answer = self._about = None
        self._news.insert(sum(item.number is None for item in self._news), _News(message))

    def hear(self, notices: Sequence[ListNotice]) -> None:
        """Queue the resident's *notices* that were not queued before, without the ones another panel has shown."""
        kept: set[int] = {notice.number for notice in notices}
        self._news = [item for item in self._news if item.number is None or item.painted or item.number in kept]
        for notice in notices:
            if notice.number <= self._heard:
                continue
            sentence: str = list_notice_sentence(notice)
            title: str = "" if notice.title is None else safe_text(shown_name(notice.title))
            self._news.append(_News(Message("", title, f" · {sentence}" if title else sentence), notice.number))
        self._heard = max([self._heard, *(notice.number for notice in notices)])

    def current(self) -> Message | None:
        """Return what the line says now."""
        if self.question is not None:
            return self.question.message
        return self._answer or (self._news[0].message if self._news else None)

    def painted(self) -> int | None:
        """Note that a frame showed the line and return the number of a notice the owner saw in it first."""
        if self.question is not None or self._answer is not None or not self._news or self._news[0].painted:
            return None
        self._news[0].painted = True
        return self._news[0].number


def score_text(score: int) -> str:
    """Return the sentence part about *score*."""
    return f"ocena {score}" if score else "bez oceny"


def entries_text(count: int) -> str:
    """Return a number of entries in Polish."""
    return f"{count} {plural(count, 'wpis', 'wpisy', 'wpisów')}"


def skipped_text(count: int) -> str:
    """Return the sentence part about *count* marked entries that left the list, empty for none."""
    return f" · pominięto {entries_text(count)} spoza listy" if count else ""


def outcome(operation: Operation) -> Message:
    """Return what *operation* did, for the line under the table."""
    ids: list[int] = list(operation.edits)
    single: int | None = ids[0] if len(ids) == 1 else None
    row: ListRow | None = None if single is None else operation.after.get(single) or operation.before.get(single)
    lead, tail = _outcome_parts(operation, single)
    if row is None:
        return Message(f"{lead}{entries_text(len(ids))}{tail}")
    return Message(lead, safe_text(shown_name(row.title)), tail)


def raised_to_full(operation: Operation) -> bool:
    """Return whether an undo left a completed entry with a higher number than it had, as MyAnimeList always does."""
    if operation.undoes is None:
        return False
    return any(
        (before := operation.undoes.before.get(mal_id)) is not None
        and before.listed is not None
        and before.listed.status is MalStatus.COMPLETED
        and _watched(before) != _watched(row)
        for mal_id, row in operation.after.items()
    )


def _outcome_parts(  # noqa: PLR0911 - one sentence for each outcome
    operation: Operation, single: int | None
) -> tuple[str, str]:
    details: str = "".join(f" · {part}" for part in _differences(operation, single))
    if raised_to_full(operation):
        details += _FULL_ON_MAL
    left: str = f" · zmienione później, zostają: {operation.left}" if operation.left else ""
    match operation.action, operation.undoes:
        case Action.CHANGE, None:
            details += _rating_hint(operation) + skipped_text(operation.skipped)
            return "" if single is not None else "Zmieniono ", f"{details} · {UNDO_HINT}"
        case Action.ADD, None:
            return "Dodano ", f"{details} · {UNDO_HINT}"
        case Action.REMOVE, None if _hid_outside(operation):
            return "Ukryto na Liście: ", f" · {UNDO_HINT}"
        case Action.REMOVE, None:
            return "Usunięto ", f" · {UNDO_HINT}"
        case Action.REMOVE, Operation(hides=True):
            return "Przywrócono ", left
        case Action.ADD, _:
            return "Przywrócono ", details + left
        case Action.REMOVE, _:
            return "Cofnięto dodanie: ", left
        case _:
            return "Cofnięto: ", details + left


def _differences(operation: Operation, single: int | None) -> list[str]:
    pairs: list[tuple[ListRow | None, ListRow]] = [
        (operation.before.get(mal_id), row) for mal_id, row in operation.after.items()
    ]
    if single is not None:
        return [part for before, after in pairs for part in _row_differences(before, after)]
    statuses: Counter[str] = Counter(
        _status_text(after) for before, after in pairs if before is None or _status_text(before) != _status_text(after)
    )
    scores: set[int] = {
        _scored(after) for before, after in pairs if before is None or _scored(before) != _scored(after)
    }
    return [
        *(f"{status} {count}" for status, count in statuses.items()),
        *(score_text(score) for score in scores if len(scores) == 1),
    ]


def _row_differences(before: ListRow | None, after: ListRow) -> list[str]:
    old: MalListed = MalListed() if before is None or before.listed is None else before.listed
    new: MalListed = after.listed or MalListed()
    parts: list[str] = []
    if (old.progress or 0) != (new.progress or 0):
        parts.append(progress_text(after.title, new))
    if (old.volumes or 0) != (new.volumes or 0):
        parts.append(f"tomy {volumes_text(after.title, new)}")
    if old.status is not new.status:
        parts.append(_status_text(after))
    if (old.score or 0) != (new.score or 0):
        parts.append(score_text(new.score or 0))
    return parts


def _rating_hint(operation: Operation) -> str:
    unrated: bool = any(
        row.listed is not None and row.listed.status is MalStatus.COMPLETED and not row.listed.score
        for row in operation.after.values()
    )
    return f" · {RATE_HINT}" if unrated else ""


def _status_text(row: ListRow) -> str:
    return "" if row.listed is None or row.listed.status is None else _label(row.title.kind, row.listed.status)


def _label(kind: MalKind, status: MalStatus) -> str:
    return WORDS[kind].filters[ListFilter(status.value)]


# ── Form ──────────────────────────────────────────────────────────────────────


class _Count:
    """One number of the form: episodes, chapters or volumes; none leaves every marked entry as it is."""

    def __init__(self, label: str, number: int | None, limit: int | None, *, completed: bool) -> None:
        self.label: str = label
        self.number: int | None = number
        self.limit: int = limit or _LONGEST
        self.typing: bool = False
        self._opened: int | None = number
        self._known: int | None = limit
        self._full: int | None = number if completed else None
        self._completed: bool = completed
        self._replaced: int | None = None
        self._filled: bool = False
        self._digits: int = len(str(limit or max(number or 0, _SPARE_NUMBER)))

    @property
    def moved(self) -> bool:
        """Whether the owner chose another number than the entry had."""
        return self.number != self._opened

    @property
    def lowered(self) -> bool:
        """Whether the number is below the full one, which a completed entry always has."""
        if self.number is None or (self._completed and not self.moved):
            return False
        return self._full is None or self.number < (self._known or self._full)

    def text(self) -> str:
        """Return the number beside the length of the title, as wide for every number."""
        return f"{self.number:>{self._digits}}/{self._known or '?'}"

    def put(self, number: int | None) -> None:
        """Set the number, at most the length of the title."""
        self.number = None if number is None else min(number, self.limit)
        self._filled = False

    def type(self, digit: int) -> None:
        """Replace the number with the first typed *digit* and put the next ones behind it."""
        self.put((self.number or 0) * 10 + digit if self.typing else digit)
        self.typing = True

    def erase(self, *, optional: bool) -> None:
        """Take the last digit away."""
        shorter: int = (self.number or 0) // 10
        self.put(None if optional and not shorter else shorter)
        self.typing = True

    def fill(self, *, marked: bool) -> None:
        """Take the full number of a completed entry, which every marked entry has on its own."""
        self._replaced, self._filled = self.number, True
        self._full = None if marked else self._known or self.number
        self.number = self._full

    def restore(self) -> None:
        """Bring the number from before the full one back."""
        if self._filled:
            self.number, self._filled = self._replaced, False


@dataclass(frozen=True, slots=True)
class FormLine:
    """One row of the form with its shown value and every value to choose from; a number has none to choose from."""

    label: str
    value: str
    options: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FormPainted:
    """Frame of the form with the rows of the cover slot beside it, 0 without one."""

    text: Text
    cover_rows: int = 0


class EntryForm:
    """Status, score and numbers of one entry, or of all marked ones, where every row starts unchanged."""

    def __init__(self, rows: Sequence[ListRow], *, marked: bool = False, status: MalStatus = MalStatus.PLANNED) -> None:
        self.rows: tuple[ListRow, ...] = tuple(rows)
        self.marked: bool = marked
        self.adding: bool = not marked and rows[0].listed is None
        self.row: int = 0
        self.skipped: int = 0
        self.kind: MalKind = rows[0].title.kind
        title: MalTitle = rows[0].title
        listed: MalListed = rows[0].listed or MalListed(status=status)
        self._chosen: MalStatus | None = None if marked else listed.status
        self._score: int | None = None if marked else listed.score or 0
        self._statuses: tuple[MalStatus | None, ...] = (None, *_STATUSES) if marked else _STATUSES
        self._scores: tuple[int | None, ...] = (*((None,) if marked else ()), *range(_BEST_SCORE + 1))
        self._opened: tuple[MalStatus | None, int | None] = (self._chosen, self._score)
        numbers: list[tuple[str, int | None, int | None]] = [(WORDS[self.kind].parts, listed.progress, title.parts)]
        if self.kind is MalKind.MANGA:
            numbers.append(("Tomy", listed.volumes, title.volumes))
        completed: bool = self._chosen is MalStatus.COMPLETED
        self._counts: tuple[_Count, ...] = tuple(
            _Count(label, None if marked else number or 0, None if marked else limit, completed=completed)
            for label, number, limit in numbers
        )
        self.title: str = f"Zaznaczone: {len(rows)}" if marked else spaced_symbols(safe_text(shown_name(title)))

    @property
    def status(self) -> MalStatus | None:
        """Chosen status, except that fewer episodes than the full number are never completed."""
        lowered: bool = any(count.lowered for count in self._counts)
        return MalStatus.CURRENT if self._chosen is MalStatus.COMPLETED and lowered else self._chosen

    @property
    def touched(self) -> bool:
        """Whether the form shows anything else than it opened with."""
        return (self.status, self._score) != self._opened or any(count.moved for count in self._counts)

    def lines(self) -> tuple[FormLine, ...]:
        """Return the rows of the form from the top."""
        numbers: list[str] = [self._shown(count) for count in self._counts]
        slot: int = max(map(len, numbers))
        return (
            FormLine("Status", self._status_name(self.status), tuple(map(self._status_name, self._statuses))),
            FormLine("Ocena", self._score_name(self._score), tuple(map(self._score_name, self._scores))),
            *(FormLine(count.label, text.rjust(slot)) for count, text in zip(self._counts, numbers, strict=True)),
        )

    def _status_name(self, status: MalStatus | None) -> str:
        if status is None:
            return _UNCHANGED if self.marked else NO_VALUE
        return _label(self.kind, status)

    @staticmethod
    def _score_name(score: int | None) -> str:
        return _UNCHANGED if score is None else str(score or "brak")

    def _shown(self, count: _Count) -> str:
        if not self.marked:
            return count.text()
        value: str = _FULL_NUMBER if self.status is MalStatus.COMPLETED else _UNCHANGED
        return (value if count.number is None else str(count.number)).center(len(_FULL_NUMBER))

    def point(self, index: int) -> None:
        """Put the cursor on the row *index*."""
        self.row = min(max(index, 0), _SCORE_ROW + len(self._counts))
        self._end_typing()

    def _end_typing(self) -> None:
        for count in self._counts:
            count.typing = False

    @property
    def _count(self) -> _Count | None:
        return self._counts[self.row - _SCORE_ROW - 1] if self.row > _SCORE_ROW else None

    def handle(self, key: str) -> None:
        """Change the form by one *key*."""
        digit: str = key.removeprefix("text:")
        if key.startswith(_FORM_KEY):
            self._click(key.removeprefix(_FORM_KEY))
        elif key in {"up", "down"}:
            self.point(self.row + (1 if key == "down" else -1))
        elif key in {"left", "right"}:
            self._step(1 if key == "right" else -1)
        elif key in {"backspace", "delete"}:
            self._erase(key)
        elif len(digit) == 1 and digit in "0123456789":
            self._type(int(digit))

    def _click(self, target: str) -> None:
        row, _, place = target.partition(":")
        self.point(int(row))
        if place in {"+", "-"}:
            self._step(1 if place == "+" else -1)
        elif place and self.row == _SCORE_ROW:
            self._score = self._scores[int(place)]
        elif place:
            self._choose(self._statuses[int(place)])

    def _erase(self, key: str) -> None:
        if self.row == _SCORE_ROW:
            self._score = self._scores[0]
        elif self._count is not None and key == "backspace":
            self._count.erase(optional=self.marked)

    def _type(self, digit: int) -> None:
        if self.row == _SCORE_ROW:
            self._score = digit or _BEST_SCORE
        elif self._count is not None:
            self._count.type(digit)

    def renewed(self, rows: Sequence[ListRow]) -> EntryForm:
        """Return the form of the same entries as *rows* have them now, with the choices that still stand on them."""
        form: EntryForm = EntryForm(rows, marked=self.marked)
        form.row = self.row
        form.skipped = self.skipped + len(self.rows) - len(rows)
        if self.marked or _scored(rows[0]) == _scored(self.rows[0]):
            form._score = self._score
        if self.marked or _watched(rows[0]) == _watched(self.rows[0]):
            form._chosen, form._counts = self._chosen, self._counts
        return form

    def edits(self, rows: Sequence[ListRow]) -> dict[int, EntryEdit]:
        """Return what the owner changed in the form as the edit of each of *rows*."""
        return {row.title.mal_id: self._edit(row) for row in rows}

    def _edit(self, row: ListRow) -> EntryEdit:
        if self.adding:
            return _written(self.status, self._score, [count.number for count in self._counts])
        status, score = self._opened
        numbers: list[int | None] = [
            min(count.number, limit or _LONGEST) if count.moved and count.number is not None else None
            for count, limit in zip(self._counts, (row.title.parts, row.title.volumes), strict=False)
        ]
        return _written(
            _status_beside(row, numbers) if self.status is status else self.status,
            None if self._score == score else self._score,
            numbers,
        )

    def _step(self, direction: int) -> None:
        self._end_typing()
        count: _Count | None = self._count
        if count is not None:
            count.put(_stepped(count.number, direction, count.limit, optional=self.marked))
        elif self.row == _SCORE_ROW:
            self._score = _neighbour(self._scores, self._score, direction)
        else:
            self._choose(_neighbour(self._statuses, self.status, direction))

    def _choose(self, status: MalStatus | None) -> None:
        for count in self._counts if status is not self.status else ():
            if status is MalStatus.COMPLETED:
                count.fill(marked=self.marked)
            else:
                count.restore()
        self._chosen = status


def _status_beside(row: ListRow, numbers: Sequence[int | None]) -> MalStatus | None:
    title, listed = row.title, row.listed or MalListed()
    if listed.status is not MalStatus.COMPLETED:
        return listed.status if numbers[0] is not None and numbers[0] == title.parts else None
    highest: tuple[int, ...] = (title.parts or listed.progress or 0, title.volumes or listed.volumes or 0)
    lowered: bool = any(number is not None and number < full for number, full in zip(numbers, highest, strict=False))
    return MalStatus.CURRENT if lowered else None


def _written(status: MalStatus | None, score: int | None, numbers: Sequence[int | None]) -> EntryEdit:
    return EntryEdit(status, score, numbers[0], numbers[1] if len(numbers) > 1 else None)


def _neighbour[T](choices: Sequence[T], chosen: T, direction: int) -> T:
    position: int = choices.index(chosen) if chosen in choices else -1
    return choices[min(max(position + direction, 0), len(choices) - 1)]


def _stepped(value: int | None, direction: int, highest: int, *, optional: bool) -> int | None:
    if value is None:
        return 0 if direction > 0 else None
    if optional and value == 0 and direction < 0:
        return None
    return min(max(value + direction, 0), highest)


def _append_target(line: Text, label: str, style: str, row: int, place: str) -> None:
    line.append(label, style=style)
    mark_target(line, len(line) - len(label), len(line), Click(ClickKind.KEY, key=f"{_FORM_KEY}{row}:{place}"))


def _number(line: FormLine, row: int) -> list[Text]:
    painted: Text = Text()
    _append_target(painted, MINUS, "gray", row, "-")
    painted.append(f" {line.value} ", style="brand_accent")
    _append_target(painted, "+", "gray", row, "+")
    return [painted]


def _options(line: FormLine, row: int, width: int) -> list[Text]:
    painted: list[Text] = [Text()]
    for place, option in enumerate(line.options):
        if painted[-1] and painted[-1].cell_len + cell_len(f" · {option}") > width:
            painted.append(Text())
        if painted[-1]:
            painted[-1].append(" · ", style="gray")
        _append_target(painted[-1], option, "brand_accent" if option == line.value else "gray", row, str(place))
    return painted


def _name(line: FormLine, row: int, *, pointed: bool) -> Text:
    name: Text = Text().append(f"{POINTER} " if pointed else "  ", style="brand_accent")
    _append_target(name, line.label, "brand_accent" if pointed else "white_bold", row, "")
    return mark_inert(name)


def _field(name: Text, values: Sequence[Text], label_cells: int) -> list[Text]:
    heads: list[Text] = [name, *(Text() for _ in values[1:])]
    for head, value in zip(heads, values, strict=True):
        head.pad_right(label_cells - head.cell_len)
        head.append_text(value)
    return heads


def _label_cells(form: EntryForm) -> int:
    return 2 + max(cell_len(line.label) for line in form.lines()) + _LABEL_GAP


def _fields(form: EntryForm, room: int, budget: int, least: int) -> tuple[list[list[Text]], int]:
    lines: tuple[FormLine, ...] = form.lines()
    label_cells: int = _label_cells(form)
    values: list[list[Text]] = [
        _options(line, row, max(room - label_cells, 1)) if line.options else _number(line, row)
        for row, line in enumerate(lines)
    ]
    width: int = min(max(label_cells + max(value.cell_len for painted in values for value in painted), least), room)
    for value in (value for painted in values for value in painted):
        value.pad_left((width - label_cells - value.cell_len) // 2)
    left_over: int = budget - _TITLE_ROWS - sum(map(len, values))
    if left_over < 0:
        values = [
            [Text(line.value, style="brand_accent")] if line.options else painted
            for line, painted in zip(lines, values, strict=True)
        ]
    fields: list[list[Text]] = [
        _field(_name(line, row, pointed=row == form.row), painted, label_cells)
        for row, (line, painted) in enumerate(zip(lines, values, strict=True))
    ]
    if left_over >= len(fields) - 1:
        for spaced in fields[1:]:
            spaced.insert(0, Text())
    return fields, width


def _form_hint(form: EntryForm, *, asking: bool) -> str:
    if asking:
        return _QUESTION_HINT
    return _ADD_HINT if form.adding and not form.touched else _SAVE_HINT


def render_form(  # noqa: PLR0913
    form: EntryForm,
    columns: int,
    rows: int,
    message: str,
    covers: Sequence[tuple[int, int]] = (),
    *,
    asking: bool = False,
) -> FormPainted:
    """Paint *form* like a table, a field in a row, beside the first slot of *covers* that fits, above *message*.

    No value moves the form. A low window closes the gaps, then shows the chosen values only, then as many rows as fit
    with the one under the cursor among them.
    """
    hints: tuple[str, ...] = pack_keys((_form_hint(form, asking=asking),), max(columns - 2, 1))
    told: list[str] = notice_lines(message, max(columns - 2, 1)) or [""]
    budget: int = rows - len(hints) - len(told) - 1
    fewest: int = _label_cells(form) + _FEWEST_CELLS
    cover: tuple[int, int] | None = next(
        (box for box in covers if box[1] <= budget and (beside_cover(columns, box) or 0) >= fewest), None
    )
    room: int = (None if cover is None else beside_cover(columns, cover)) or max(columns - 2, 1)
    fields, width = _fields(form, room, budget, 0 if cover is None else LEAST_CELLS)
    path: str = CRUMB_SEPARATOR.join((COLUMN_CHOICES[form.kind].name, form.title))
    title: Text = Text(fit(path, room), style="white_bold")
    footer: tuple[str | Text, ...] = (*(Text(line, style="gray") for line in told), *hints)
    if cover is None:
        left: int = max((columns - width) // 2, 1)
        return FormPainted(paint_form(title, fields, form.row, left, footer, columns, rows))
    block: int = max(width, title.cell_len)
    margin, left = cover_columns(columns, cover, block)
    title_left: int = max(min((columns - title.cell_len) // 2, left + block - title.cell_len), left)
    text: Text = paint_form(title, fields, form.row, left, footer, columns, rows, title_left=title_left)
    painted: list[Text] = list(text.split("\n", allow_blank=True))
    filled: list[int] = [index for index, line in enumerate(painted[:budget]) if line.plain.strip()]
    place_cover(painted, cover, margin, range(budget), range(filled[0], filled[-1] + 1), {}, None)
    return FormPainted(Text("\n").join(painted), cover[1])
