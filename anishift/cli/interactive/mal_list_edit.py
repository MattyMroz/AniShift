"""Changes made on the Lista tab: what they do before the resident answers, how they are taken back and the form."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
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
    encode_view,
    entry_added,
    entry_changed,
    entry_edited,
    list_notice_sentence,
)
from anishift.cli.interactive.anime_view import fit
from anishift.cli.interactive.mal_list_view import FILTER_LABELS, ListFilter, progress_text, shown_name
from anishift.cli.interactive.menu import with_footer
from anishift.cli.interactive.pointer import POINTER, mark_inert, mark_row
from anishift.cli.interactive.state_texts import safe_text
from anishift.text.plural import plural

__all__ = [
    "CONFIRM_ABOVE",
    "RATE_HINT",
    "Action",
    "EntryForm",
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
    "undo",
    "watched",
]

# ── Constants ─────────────────────────────────────────────────────────────────

CONFIRM_ABOVE: Final[int] = 20
"""Entries one press may change without a second one."""

UNDO_HINT: Final[str] = "Ctrl+Z cofnij"
"""End of every message about a change that can be taken back."""

RATE_HINT: Final[str] = "oceń cyfrą 1\u20130"
"""Next step for a completed entry without a score."""

_TITLE_CELLS: Final[int] = 10
"""Fewest cells a title keeps in a message; a longer sentence is cut at its end instead."""

_SCORE_WORDS: Final[Mapping[int, str]] = MappingProxyType(
    {
        10: "arcydzieło",
        9: "ma fajny pomysł",
        8: "coś ją wyróżnia",
        7: "normalna",
        6: "przeciętniak",
        **dict.fromkeys(range(1, 6), "szkoda czasu"),
    }
)
"""The owner's own meaning of every score."""

_BEST_SCORE: Final[int] = 10
"""Score the key 0 gives."""

_LONGEST: Final[int] = 99_999
"""Largest number of episodes the form takes for a title of unknown length."""

_STATUSES: Final[tuple[MalStatus, ...]] = tuple(MalStatus)
"""Statuses in the order of the filters."""

_UNCHANGED: Final[str] = "bez zmian"
"""Value of a form row that leaves every marked entry as it is."""

_FULL_NUMBER: Final[str] = "pełna liczba"
"""Episodes of marked entries that all become completed."""

_FORM_CELLS: Final[int] = 40
"""Width by which the form is centered, so a changed value never moves it."""

_FORM_HINT: Final[str] = "↑↓ wybierz · ←→ zmień · Enter zapisz · Esc anuluj"
"""Keys of the form."""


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

    action: Action
    at: datetime
    edits: Mapping[int, EntryEdit]
    before: dict[int, ListRow] = field(default_factory=dict, repr=False)
    """Entries before the change; a title that was outside the list is missing."""
    after: dict[int, ListRow] = field(default_factory=dict, repr=False)
    """Entries after the change; a removed one is missing."""
    outside: Mapping[int, ListRow] = field(default_factory=dict, repr=False)
    """Rows without a list state: titles to be added, or the ones a removal leaves visible outside the list."""
    hides: bool = False
    """Whether a removal also keeps the titles out of the tab."""
    undoes: Operation | None = field(default=None, repr=False)
    left: int = 0
    """Entries of the undone change that something newer has changed since, so they stay."""
    failed: bool = False
    """Whether the change never entered, so there is nothing to take back."""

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

    def payload(self, kind: MalKind) -> dict[str, object]:
        """Return the content of the resident command."""
        seen: dict[int, dict[str, object]] = self._seen()
        if self.action is Action.REMOVE:
            removal: dict[str, object] = {"kind": kind.value, "mal_ids": list(self.edits)}
            if not self.hides:
                removal["hide"] = False
            if self.undoes is not None:
                removal["seen"] = [{"mal_id": mal_id, "listed": listed} for mal_id, listed in seen.items()]
            return removal
        changes: list[dict[str, object]] = [
            {"mal_id": mal_id, "edit": encode_view(edit), **({"seen": seen[mal_id]} if mal_id in seen else {})}
            for mal_id, edit in self.edits.items()
        ]
        return {"kind": kind.value, "changes": changes}

    def _seen(self) -> dict[int, dict[str, object]]:
        """Return the state the undone operation left, because only that one may be taken back."""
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
        # The entry changed under a waiting operation; the resident refuses it and the refusal is told then.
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
    return Operation(Action.CHANGE, at, differing) if differing else None


def addition(row: ListRow, edit: EntryEdit, at: datetime) -> Operation:
    """Return the operation that adds the title of *row*, which is outside the list."""
    mal_id: int = row.title.mal_id
    return Operation(Action.ADD, at, {mal_id: edit}, outside={mal_id: replace(row, listed=None)})


def removal(rows: Sequence[ListRow], at: datetime) -> Operation:
    """Return the operation that removes *rows* from the list and hides downloaded titles outside it."""
    return Operation(Action.REMOVE, at, {row.title.mal_id: EntryEdit() for row in rows}, hides=True)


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
    """Return whether *operation* only hid titles that were outside the list anyway."""
    return operation.hides and bool(operation.before) and all(row.listed is None for row in operation.before.values())


def watched(answer: ListChanged, at: datetime) -> tuple[Operation | None, Message]:
    """Return the change made by marking one episode as watched, none when the list had it already, and its message."""
    row: ListRow = answer.entries[0]
    mal_id: int = row.title.mal_id
    before: dict[int, ListRow] = {item.title.mal_id: item for item in answer.before}
    older: ListRow | None = before.get(mal_id)
    operation: Operation = Operation(
        Action.ADD if older is None or older.listed is None else Action.CHANGE,
        at,
        {mal_id: EntryEdit()},
        before=before,
        after={mal_id: row},
    )
    name: str = safe_text(shown_name(row.title))
    if operation.changes_anything:
        return operation, Message("", name, "".join(f" · {part}" for part in _row_differences(older, row)))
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
    parts: int | None = before.title.parts
    progress: int = listed.progress or 0
    if listed.status is MalStatus.COMPLETED and parts is not None and progress < parts:
        # MAL gives a completed entry its full number, so the smaller one that was there cannot come back.
        return edit
    volumes: int | None = None if before.title.kind is MalKind.ANIME else listed.volumes or 0
    # A title that MAL shortened since keeps more episodes than it has, and the resident refuses that number.
    return replace(edit, progress=progress if parts is None else min(progress, parts), volumes=volumes)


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

    def hear(self, notices: Sequence[ListNotice]) -> None:
        """Queue the resident's *notices* that were not queued before."""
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
    """Return *score* with the owner's word for it."""
    return f"ocena {score}: {_SCORE_WORDS[score]}" if score else "bez oceny"


def entries_text(count: int) -> str:
    """Return a number of entries in Polish."""
    return f"{count} {plural(count, 'wpis', 'wpisy', 'wpisów')}"


def outcome(operation: Operation) -> Message:
    """Return what *operation* did, for the line under the table."""
    ids: list[int] = list(operation.edits)
    single: int | None = ids[0] if len(ids) == 1 else None
    row: ListRow | None = None if single is None else operation.after.get(single) or operation.before.get(single)
    lead, tail = _outcome_parts(operation, single)
    if row is None:
        return Message(f"{lead}{entries_text(len(ids))}{tail}")
    return Message(lead, safe_text(shown_name(row.title)), tail)


def _outcome_parts(  # noqa: PLR0911 - one sentence for each outcome
    operation: Operation, single: int | None
) -> tuple[str, str]:
    details: str = "".join(f" · {part}" for part in _differences(operation, single))
    left: str = f" · zmienione później, zostają: {operation.left}" if operation.left else ""
    match operation.action, operation.undoes:
        case Action.CHANGE, None:
            return "" if single is not None else "Zmieniono ", f"{details}{_rating_hint(operation)} · {UNDO_HINT}"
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
    return "" if row.listed is None or row.listed.status is None else _label(row.listed.status)


def _label(status: MalStatus) -> str:
    return FILTER_LABELS[ListFilter(status.value)]


# ── Form ──────────────────────────────────────────────────────────────────────


class _FormRow(StrEnum):
    STATUS = "Status"
    SCORE = "Ocena"
    PROGRESS = "Odcinki"


class EntryForm:
    """Status, score and episodes of one entry, or of all marked ones, where every row starts unchanged."""

    def __init__(self, rows: Sequence[ListRow], *, marked: bool = False, status: MalStatus = MalStatus.PLANNED) -> None:
        self.rows: tuple[ListRow, ...] = tuple(rows)
        """Entries as they were when the form opened."""
        self.marked: bool = marked
        self.adding: bool = not marked and rows[0].listed is None
        self.row: int = 0
        listed: MalListed = rows[0].listed or MalListed(status=status)
        self._parts: int | None = None if marked else rows[0].title.parts
        self._chosen: MalStatus | None = None if marked else listed.status
        self._score: int | None = None if marked else listed.score or 0
        self._number: int | None = None if marked else listed.progress or 0
        self._full: int | None = self._number if self._chosen is MalStatus.COMPLETED else None
        self._replaced: int | None = None
        self._filled: bool = False
        self._typing: bool = False
        self._opened: tuple[MalStatus | None, int | None, int | None] = (self._chosen, self._score, self._number)
        name: str = safe_text(shown_name(rows[0].title))
        self.title: str = f"ZAZNACZONE: {len(rows)}" if marked else name

    @property
    def status(self) -> MalStatus | None:
        """Chosen status, except that fewer episodes than the full number are never completed."""
        lowered: bool = self._number is not None and (self._full is None or self._number < self._full)
        return MalStatus.CURRENT if self._chosen is MalStatus.COMPLETED and lowered else self._chosen

    def values(self) -> tuple[tuple[str, str], ...]:
        """Return the label and the shown value of every row."""
        status: str = _UNCHANGED if self.marked else "–"
        if self.status is not None:
            status = _label(self.status)
        score: str = _UNCHANGED if self._score is None else "brak"
        if self._score:
            score = f"{self._score}: {_SCORE_WORDS[self._score]}"
        number: str = _FULL_NUMBER if self.status is MalStatus.COMPLETED else _UNCHANGED
        if self._number is not None:
            number = str(self._number) if self.marked else f"{self._number}/{self._parts or '?'}"
        return tuple(zip(_FormRow, (status, score, number), strict=True))

    def point(self, index: int) -> None:
        """Put the cursor on the row *index*."""
        self.row = min(max(index, 0), len(_FormRow) - 1)
        self._typing = False

    def handle(self, key: str) -> None:
        """Change the form by one *key*."""
        row: _FormRow = tuple(_FormRow)[self.row]
        digit: str = key.removeprefix("text:")
        if key in {"up", "down"}:
            self.point(self.row + (1 if key == "down" else -1))
        elif key in {"left", "right"}:
            self._typing = False
            self._step(row, 1 if key == "right" else -1)
        elif row is _FormRow.PROGRESS and key == "backspace":
            shorter: int = (self._number or 0) // 10
            self._set_number(None if self.marked and not shorter else shorter)
            self._typing = True
        elif len(digit) == 1 and digit in "0123456789":
            self._type(row, int(digit))

    def edits(self, rows: Sequence[ListRow]) -> dict[int, EntryEdit]:
        """Return what the owner changed in the form as the edit of each of *rows*."""
        if self.marked:
            return {row.title.mal_id: self._marked_edit(row) for row in rows}
        status, score, number = self._opened
        edit: EntryEdit = EntryEdit(status=self.status, score=self._score, progress=self._number)
        if not self.adding:
            # The full number alone would complete the entry, so episodes always go with the status beside them.
            moved: bool = self._number != number
            edit = EntryEdit(
                status=self.status if moved or self.status is not status else None,
                score=self._score if self._score != score else None,
                progress=self._number if moved else None,
            )
        return {row.title.mal_id: edit for row in rows}

    def _marked_edit(self, row: ListRow) -> EntryEdit:
        listed: MalListed = row.listed or MalListed()
        if self._number is None:
            return EntryEdit(status=self.status, score=self._score)
        number: int = min(self._number, _LONGEST if row.title.parts is None else row.title.parts)
        status: MalStatus | None = self.status or listed.status
        if status is MalStatus.COMPLETED and number < (row.title.parts or listed.progress or 0):
            status = MalStatus.CURRENT
        return EntryEdit(status=status, score=self._score, progress=number)

    def _step(self, row: _FormRow, direction: int) -> None:
        if row is _FormRow.STATUS:
            statuses: tuple[MalStatus | None, ...] = (None, *_STATUSES) if self.marked else _STATUSES
            position: int = statuses.index(self.status) if self.status in statuses else -1
            self._choose(statuses[min(max(position + direction, 0), len(statuses) - 1)])
        elif row is _FormRow.SCORE:
            self._score = _stepped(self._score, direction, _BEST_SCORE, optional=self.marked)
        else:
            self._set_number(_stepped(self._number, direction, self._parts or _LONGEST, optional=self.marked))

    def _type(self, row: _FormRow, digit: int) -> None:
        if row is _FormRow.SCORE:
            self._score = digit or _BEST_SCORE
        elif row is _FormRow.PROGRESS:
            self._set_number((self._number or 0) * 10 + digit if self._typing else digit)
            self._typing = True

    def _set_number(self, number: int | None) -> None:
        self._number = None if number is None else min(number, self._parts or _LONGEST)
        self._filled = False

    def _choose(self, status: MalStatus | None) -> None:
        if status is self.status:
            return
        if status is MalStatus.COMPLETED:
            self._replaced, self._filled = self._number, True
            self._full = None if self.marked else self._parts or self._number
            self._number = self._full
        elif self._filled:
            # Passing by Obejrzane on the way to another status must not leave the full number behind.
            self._number, self._filled = self._replaced, False
        self._chosen = status


def _stepped(value: int | None, direction: int, highest: int, *, optional: bool) -> int | None:
    if value is None:
        return 0 if direction > 0 else None
    if optional and value == 0 and direction < 0:
        return None
    return min(max(value + direction, 0), highest)


def render_form(form: EntryForm, columns: int, rows: int, message: str) -> Text:
    """Paint *form* in the layout of the settings rows with *message* above its keys."""
    left: int = max((columns - _FORM_CELLS) // 2, 1)
    values: tuple[tuple[str, str], ...] = form.values()
    content: Text = Text("\n" * max((rows - len(values) - 5) // 2, 0))
    title: str = fit(form.title, max(columns - left - 1, 1))
    content.append(" " * left)
    content.append_text(mark_inert(Text(title, style="white_bold")))
    content.append("\n\n")
    for index, (label, value) in enumerate(values):
        chosen: bool = index == form.row
        content.append(" " * left)
        content.append_text(mark_inert(Text(f"{POINTER} " if chosen else "  ", style="brand_accent")))
        content.append_text(mark_inert(Text(label, style="brand_accent" if chosen else "white_bold")))
        content.append_text(mark_inert(Text(" · ", style="gray")))
        content.append(value, style="gray")
        mark_row(content, index, opens=False)
        content.append("\n")
    return with_footer(content, (Text(message, style="gray"), _FORM_HINT), columns, rows)
