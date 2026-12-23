"""Owner payload values and refusals as the resident panel's sanitized Polish text."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Final

from anishift.application import AdmissionConflict, EpisodeReason, RefusalReason
from anishift.application.events import sanitize_event_message
from anishift.cli.resident import WORKSPACE_CHANGING_REASON
from anishift.platform.local_control import TOO_MANY_CONNECTIONS, ControlError, ControlErrorCode
from anishift.text.plural import plural

__all__ = [
    "ALREADY_READY",
    "ANILIST_DOWN",
    "LIBRARY_FROM_NAME",
    "LIBRARY_PROBLEMS",
    "LIBRARY_READY",
    "LIBRARY_TO_CHECK",
    "LIBRARY_UNRECOGNIZED",
    "MARKING_WATCHED",
    "REMOVAL_BROKEN",
    "STATES",
    "TOO_MANY_WINDOWS",
    "UNDO_WAITS",
    "DeleteRun",
    "PendingRestore",
    "Removal",
    "StoppedDeletion",
    "batch_deletions",
    "clock_time",
    "date_time",
    "deleted_sets",
    "deleting_sets",
    "refusal_text",
    "restoring_rows",
    "rows",
    "safe_text",
    "settled_restores",
    "state_style",
    "state_word",
    "stopped_deletions",
    "stopped_notice",
    "undo_targets",
]

# ── Constants ─────────────────────────────────────────────────────────────────

STATES: Final[Mapping[str, tuple[str, str | None]]] = MappingProxyType(
    {
        EpisodeReason.EPISODE_NOT_AIRED: ("Przed emisją", "gray"),
        EpisodeReason.SUBSCRIPTION_AWAITING_AIRING: ("Czeka na emisję", None),
        EpisodeReason.SUBSCRIPTION_AWAITING_RELEASE: ("Czeka na wydanie", None),
        EpisodeReason.SUBSCRIPTION_AWAITING_POLISH: ("Czeka na PL", None),
        EpisodeReason.SUBSCRIPTION_NO_CERTAIN_RELEASE: ("Brak pewnego wydania", "warning"),
        EpisodeReason.NO_SUGGESTION: ("Brak pewnego wydania", "warning"),
        EpisodeReason.RESULT_MISSING: ("Do pobrania", None),
        "ordered": ("Zlecono", "success"),
        EpisodeReason.ADMITTED: ("Zlecono", "success"),
        AdmissionConflict.ADMITTED: ("Zlecono", "success"),
        EpisodeReason.WAITING_PREVIOUS_TRANSFER: ("W kolejce", None),
        "downloading": ("Pobieranie", None),
        "downloaded": ("Pobrane", "success"),
        EpisodeReason.SUBSCRIPTION_CHECKING: ("Sprawdzanie pliku", None),
        "processing": ("Przetwarzanie", None),
        "retrying": ("Ponawianie", None),
        "ready": ("Gotowe", "success"),
        "paused": ("Wstrzymane", None),
        EpisodeReason.SUBSCRIPTION_PAUSED: ("Wstrzymane", None),
        "cancelled": ("Anulowane", None),
        EpisodeReason.SUBSCRIPTION_CANCELLED: ("Anulowane", None),
        EpisodeReason.SUBSCRIPTION_EXHAUSTED: ("Próby wyczerpane", None),
        "attention": ("Do sprawdzenia", None),
        EpisodeReason.TRANSFER_FAILED: ("Błąd pobierania", "error"),
        EpisodeReason.SOURCE_FAILED: ("Błąd pobierania", "error"),
        "processing_failed": ("Błąd przetwarzania", "error"),
        EpisodeReason.PUBLICATION_FAILED: ("Błąd zapisu", "error"),
        EpisodeReason.FINALIZATION_FAILED: ("Błąd zapisu", "error"),
        EpisodeReason.LEGACY_UNREADABLE: ("Błąd zapisu", "error"),
        "restoring": ("Przywracanie", None),
        "review": ("Weryfikacja", None),
        "automation_off": ("Automat wyłączony", None),
        EpisodeReason.EPISODE_IN_PROGRESS: ("W toku", None),
        "possibly_admitted": ("Już zlecone?", None),
        AdmissionConflict.POSSIBLY_ADMITTED: ("Już zlecone?", None),
        AdmissionConflict.TRANSFER_RECORDED: ("Już pobierane", None),
        EpisodeReason.EPISODE_FILE_UNRESOLVED: ("Wskaż plik", None),
        EpisodeReason.EPISODE_NAME_WAITING: ("Czeka na AniList", None),
        EpisodeReason.PUBLICATION_MISSING: ("Brak pliku", None),
        EpisodeReason.CANCELLED_LEFT: ("Zostało po anulowaniu", None),
        EpisodeReason.PACK_IN_PROGRESS: ("Czeka na paczkę", None),
        EpisodeReason.SUBSCRIPTION_CHECK_SKIPPED: ("Niesprawdzony", None),
    }
)
"""Polish word and style of every state the panel names, keyed by the owner state, owner reason or panel phase."""

_STYLES: Final[Mapping[str, str]] = MappingProxyType(
    {word: style for word, style in STATES.values() if style is not None}
)
"""Style of each state word that has its own colour."""

MARKING_WATCHED: Final[str] = "Zaznaczam obejrzane…"
"""Notice of E until the resident answers."""

ANILIST_DOWN: Final[str] = "AniList nie odpowiada"
"""Beginning of every sentence about an AniList outage."""

_RETRY_PROBLEMS: Final[dict[str, str]] = {
    "retry_source_missing": "Brak lokalnego źródła; usuniętej treści nie można odtworzyć",
    "retry_reference_missing": "Brak zachowanej referencji wydania; wybierz wydanie ponownie w Anime",
    "retry_choose_one": (
        "Zakres zawiera lokalne materiały; wybierz jeden numer, aby zobaczyć właściwe dokończenie lub poprawkę"
    ),
    "retry_source_available": "Źródło jest już lokalnie; ponownie wybierz Ponów, aby przygotować Ręczny",
    "retry_acquisition_pending": "Wcześniejsze przekazanie nadal wymaga uzgodnienia; nie dodano drugiego pobrania",
    "legacy_subscription_retry": "Pobierz ten odcinek ponownie z Anime (P)",
}
"""Actionable retry refusals without claiming missing source bytes can be recovered."""

_CLIENT_PROBLEMS: Final[dict[str, str]] = {
    "The private torrent window was closed; downloads remain stopped until explicitly resumed": (
        "qBittorrent wyłączony · zlecenia czekają na wznowienie"
    ),
    "The private torrent client was taken over; automatic control is disabled": ("qBittorrent sterowany ręcznie"),
    "The private torrent client was opened manually; automatic control stopped": (
        "Otwarto qBittorrenta · sterowanie automatyczne wstrzymane"
    ),
    "The private torrent client could not start; resolve the problem and explicitly resume": (
        "Nie udało się uruchomić qBittorrenta · usuń przyczynę i wybierz Wznów"
    ),
}
"""Polish explanations of private client states surfaced by the transport boundary."""

_REFUSAL_TEXTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        RefusalReason.GROUP_RESERVED.value: "Inny panel zajął ten odcinek",
        RefusalReason.GROUP_PROCESSING.value: "Ten odcinek jest już przetwarzany",
        RefusalReason.GROUP_RELOCATING.value: "Gotowy odcinek jest przenoszony do biblioteki",
        RefusalReason.SESSION_CLOSED.value: "Połączenie z procesem w tle wygasło",
        RefusalReason.CLIENT_BOUND.value: "Ten panel jest już połączony w innej sesji",
        RefusalReason.NOT_RESERVED.value: "Najpierw zajmij odcinek, potem dodaj do niego plik",
        RefusalReason.FOREIGN_PREVIEW.value: "Ten wybór należy do innego panelu",
        RefusalReason.NOT_RESUMABLE.value: "Tej pracy nie da się wznowić",
        RefusalReason.PAUSED.value: "AniShift jest wstrzymany · wybierz Wznów, aby podjąć pracę",
        RefusalReason.SHUTTING_DOWN.value: "AniShift się kończy · nie przyjmuje już nowej pracy",
        RefusalReason.TRANSFER_METADATA_PENDING.value: (
            "Trwa przygotowanie pobrania · poczekaj na potwierdzenie wyboru plików"
        ),
    }
)
"""Polish sentence the panel shows for every refusal cause the resident names."""

_UNKNOWN_REFUSAL: Final[str] = "Proces w tle odrzucił polecenie"
"""Polish sentence for a refusal this version cannot name any more precisely."""

_CONTROL_PROBLEMS: Final[Mapping[ControlErrorCode, str]] = MappingProxyType(
    {
        ControlErrorCode.STALE_INSTANCE: "Proces w tle został uruchomiony ponownie · otwórz panel ponownie",
        ControlErrorCode.UNKNOWN_COMMAND: "Proces w tle nie obsługuje tego polecenia",
        ControlErrorCode.INVALID_PAYLOAD: "Proces w tle odrzucił niepoprawne dane polecenia",
        ControlErrorCode.STALE_PREVIEW: "Podgląd jest nieaktualny · przygotuj go ponownie",
        ControlErrorCode.CONFLICT: "Polecenie koliduje z bieżącą pracą",
        ControlErrorCode.ALREADY_PROCESSING: "Ten odcinek jest już przetwarzany",
        ControlErrorCode.REFUSED: _UNKNOWN_REFUSAL,
        ControlErrorCode.INTERNAL: "Wewnętrzny błąd procesu w tle · sprawdź log",
    }
)
"""Polish fallback for each public control code when no more precise reason is known."""

TOO_MANY_WINDOWS: Final[str] = "Za dużo otwartych okien AniShift · zamknij jedno z nich"
"""Why the resident refuses one more panel."""

_SUBSCRIPTION_PROBLEMS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "subscription_missing": "Tej subskrypcji już nie ma",
        "nothing_to_restore": "Brak usuniętej subskrypcji do przywrócenia",
        "subscription_exists": "Ten sezon jest już subskrybowany",
        "subscription_limit": "Osiągnięto limit subskrypcji; usuń jedną, aby dodać lub przywrócić",
        "subscription_not_airing": "Nie można zasubskrybować · seria już wyszła w całości",
        "subscription_cut_unknown": "Nie wiadomo, ile odcinków już wyemitowano · spróbuj później",
        "subscription_catalog_saved": f"{ANILIST_DOWN} · nową subskrypcję dodasz po powrocie AniList",
        "source_failed": "Nie udało się odczytać katalogu · spróbuj ponownie",
        "target_not_waiting": "Ten odcinek już nie czeka na polskie napisy",
    }
)
"""Polish subscription refusals selected by machine reason rather than application prose."""

LIBRARY_PROBLEMS: Final[Mapping[str, str]] = MappingProxyType(
    {
        WORKSPACE_CHANGING_REASON: "Pliki zmieniały się w trakcie odczytu · spróbuj ponownie",
        "library_set_missing": "Tego zestawu nie ma już w bibliotece",
        "library_result_missing": "Brakuje potwierdzonego głównego wyniku",
        "library_result_changed": "Główny wynik istnieje, ale jest zmieniony lub niepotwierdzony",
        "library_ownership_unknown": "Pochodzenie zestawu wymaga rozstrzygnięcia przed usunięciem",
        "library_source_held": "Źródło czeka na zwolnienie przez torrent",
        "library_source_missing": "Brakuje źródłowego pliku wideo tego zestawu",
        "library_scope_changed": "Zestaw zmienił się · przygotuj nowe potwierdzenie",
        "library_source_busy": "Plik jest nadal zapisywany lub niedostępny",
        "library_deleting": "Zestaw jest chroniony przez operację Kosza lub przywracania",
        "recycle_unsupported": "Kosz jest niedostępny dla tego środowiska",
        "recycle_unavailable": "Nie udało się potwierdzić dostępności operacji Kosza",
        "recycle_refused": "System odmówił przeniesienia pliku do Kosza",
        "recycle_held": "Plik jest otwarty w innym programie",
        "deletion_state_unsaved": "Nie udało się zapisać stanu programu",
        "recycle_timeout": "Upłynął limit operacji · jej wynik pozostaje niepewny",
        "recycle_cleanup_timeout": "Upłynął limit zamykania operacji · jej wynik pozostaje niepewny",
        "recycle_interrupted": "Operacja została przerwana · jej wynik pozostaje niepewny",
        "recycle_invalid_evidence": "Brak poprawnego potwierdzenia operacji Kosza",
        "recycle_incomplete": "System nie potwierdził pełnego wyniku operacji",
        "library_release_unavailable": "Nie można odczytać potwierdzenia zwolnienia torrenta",
        "restore_nothing": "Brak usuniętego zestawu do przywrócenia",
        "undo_nothing": "Nie ma czego cofnąć w Przetwarzaniu",
        "undo_cancelling": "Anulowanie jeszcze trwa · naciśnij Ctrl+Z za chwilę",
        "transfer_ended": "To pobieranie już się skończyło",
        "episode_ready": "Odcinek był już gotowy · nie ma czego cofać",
        "order_failed_before": "To pobieranie nie udało się już wcześniej · zamów odcinek ponownie w Anime",
        AdmissionConflict.ADMITTED.value: "Odcinek jest już zlecony",
        AdmissionConflict.POSSIBLY_ADMITTED.value: "Odcinek może być już zlecony · sprawdź go w Anime",
        AdmissionConflict.TRANSFER_RECORDED.value: "To wydanie już się pobiera",
        "restore_destination_occupied": "Miejsce przywracania jest zajęte · istniejący plik pozostawiono bez zmian",
        "restore_receipt_missing": "Brak dokładnego elementu w Koszu · mógł zostać opróżniony",
        "restore_unsupported_destination": "Przywracanie wymaga dostępnego miejsca na tym samym woluminie NTFS",
        "restore_unsafe_path": "Ścieżka przywracania jest niedostępna lub prowadzi przez dowiązanie",
        "restore_scope_changed": "Pliki przywracania zmieniły się · nie wykonano kolejnej operacji",
        "restore_interrupted": "Przywracanie przerwane · Ctrl+Z sprawdzi zapisany stan przed ponowieniem",
        "restore_incomplete": "System nie potwierdził pełnego przywrócenia",
        "restore_inflight": "Przywracanie wymaga rozliczenia zapisanej operacji",
    }
)
"""Polish explanations keyed by the owner's library reason codes."""


LIBRARY_UNRECOGNIZED: Final[str] = "Nie rozpoznano"
"""Library title gathering the sets whose names carry no title, season or episode."""

LIBRARY_FROM_NAME: Final[str] = "z nazwy"
"""State of a Library title known only from the names of its files."""

LIBRARY_READY: Final[str] = "Gotowe"
"""State of a Library title or episode whose results are confirmed."""

LIBRARY_TO_CHECK: Final[str] = "do sprawdzenia"
"""Words after the number of a Library title's sets with a problem."""


def state_word(state: str) -> str:
    """Return the one Polish word of *state*."""
    return STATES[state][0]


def state_style(word: str) -> str | None:
    """Return the style of a state word, or None for a word without its own colour."""
    return _STYLES.get(word)


@dataclass(frozen=True, slots=True)
class PendingRestore:
    """One undo the panel shows as restoring until the owner answers and settles it."""

    operation_id: str
    answered: bool = False


UNDO_WAITS: Final[str] = "Usuwanie jeszcze trwa · naciśnij Ctrl+Z po jego końcu"
"""Notice of a Ctrl+Z pressed while a Del is still being carried out."""


REMOVAL_BROKEN: Final[str] = "Usuwanie przerwane"
"""Reason of a removal that ended without any reason of its own."""

ALREADY_READY: Final[str] = "Odcinek był już gotowy · Del usunie jego pliki"
"""Reason a cancelled episode comes back: its files reached the workspace before the cancellation."""


@dataclass(slots=True)
class Removal:
    """What one Del has taken away so far, counted by the workers sharing it."""

    single: bool
    deleted: int = 0
    cancelled: int = 0

    def notice(self) -> str:
        """Return the counts and the Ctrl+Z hint once anything is gone."""
        deleted: str = "Usunięto" if self.single else f"Usunięto {self.deleted}"
        cancelled: str = "Anulowano" if self.single else f"Anulowano {self.cancelled}"
        return joined(
            deleted if self.deleted else "",
            cancelled if self.cancelled else "",
            "Ctrl+Z cofnij" if self.deleted or self.cancelled else "",
        )


@dataclass(frozen=True, slots=True)
class StoppedDeletion:
    """One accepted deletion that ended with files left on disk."""

    left: int
    total: int
    reason: str


@dataclass(slots=True)
class DeleteRun:
    """What every Del since the last other key took and left, so a later success never hides an earlier refusal."""

    deleted: set[str] = field(default_factory=set)
    cancelled: set[str] = field(default_factory=set)
    refusals: dict[str, str] = field(default_factory=dict)
    stopped: list[StoppedDeletion] = field(default_factory=list)

    def again(self, rows: Iterable[str]) -> None:
        """Forget the refusals of *rows* a new Del aims at."""
        for row in rows:
            self.refusals.pop(row, None)

    def delete(self, row: str) -> None:
        """Count one row whose files are on their way to the Recycle Bin."""
        self.deleted.add(row)

    def cancel(self, rows: Iterable[str]) -> None:
        """Count the cancelled *rows*, except those already known to have been ready."""
        self.cancelled.update(row for row in rows if row not in self.refusals)

    def refuse(self, rows: Iterable[str], reason: str) -> None:
        """Count *rows* Del did not take, each once and with its newest reason."""
        for row in rows:
            self.cancelled.discard(row)
            self.refusals[row] = reason

    def standing(self) -> str:
        """Return what has to stay on screen until a key other than Del, or nothing when everything worked."""
        stopped: str = stopped_notice(self.stopped)
        if not self.refusals:
            return stopped
        taken: str = Removal(single=False, deleted=len(self.deleted), cancelled=len(self.cancelled)).notice()
        reason: str = Counter(self.refusals.values()).most_common(1)[0][0]
        count: str = f"Nie usunięto {len(self.refusals)}" if taken or len(self.refusals) > 1 else ""
        return joined(taken, count, reason, stopped)

    def notice(self, latest: Removal) -> str:
        """Return the outcome of the *latest* Del, or of all of them once one was refused."""
        return self.standing() if self.refusals else joined(latest.notice(), stopped_notice(self.stopped))


def joined(*parts: str) -> str:
    """Join the notice *parts* that say anything."""
    return " · ".join(part for part in parts if part)


def stopped_deletions(
    snapshot: Mapping[str, object], accepted: Collection[str]
) -> tuple[set[str], list[StoppedDeletion]]:
    """Return the *accepted* operations the owner has not settled yet and those it settled with files left."""
    entries: dict[str, Mapping[str, object]] = {
        str(item.get("operation_id")): item for item in rows(snapshot.get("deletions"))
    }
    waiting: set[str] = {item for item in accepted if item not in entries or entries[item].get("active")}
    return waiting, [
        StoppedDeletion(int(str(item.get("remaining", 0))), int(str(item.get("total", 0))), str(item["problem"]))
        for operation, item in entries.items()
        if operation in accepted and operation not in waiting and item.get("problem")
    ]


def stopped_notice(stopped: Collection[StoppedDeletion]) -> str:
    """Return how many files the stopped deletions left and why the first one stopped, or nothing without one."""
    if not stopped:
        return ""
    left: int = sum(item.left for item in stopped)
    total: int = sum(item.total for item in stopped)
    reason: str = next(iter(stopped)).reason
    text: str = LIBRARY_PROBLEMS.get(reason) or _REFUSAL_TEXTS.get(reason) or REMOVAL_BROKEN
    kept: str = plural(left, "został", "zostały", "zostało")
    return f"Nie usunięto wszystkiego · {kept} {left} z {total} {plural(total, 'pliku', 'plików', 'plików')} · {text}"


def undo_targets(snapshot: Mapping[str, object], *, processing: bool) -> list[Mapping[str, object]]:
    """Return the deletions Ctrl+Z of one tab restores, chosen as the owner chooses them, or none when it refuses."""
    shown: list[Mapping[str, object]] = [
        item for item in _deletions(snapshot) if bool(item.get("unrecorded")) is processing
    ]
    cancelled: object = snapshot.get("cancelled_batch") if processing else None
    if cancelled is not None:
        return [item for item in shown if item.get("batch") == cancelled and _restorable(item)]
    newest: Mapping[str, object] | None = next((item for item in reversed(shown) if _restorable(item)), None)
    if newest is None:
        return []
    chosen: list[Mapping[str, object]] = batch_deletions(snapshot, str(newest.get("operation_id")))
    if any(item.get("active") for item in shown[shown.index(chosen[0]) :]):
        return []
    return chosen


def batch_deletions(snapshot: Mapping[str, object], operation_id: str) -> list[Mapping[str, object]]:
    """Return the unrestored deletion *operation_id* with the restorable deletions of the same Del."""
    shown: list[Mapping[str, object]] = _deletions(snapshot)
    batch: object = next((item.get("batch") for item in shown if item.get("operation_id") == operation_id), None)
    return [
        item
        for item in shown
        if item.get("operation_id") == operation_id
        or (batch is not None and item.get("batch") == batch and _restorable(item))
    ]


def restoring_rows(
    snapshot: Mapping[str, object], restoring: Mapping[str, PendingRestore], *, unrecorded: bool
) -> list[Mapping[str, object]]:
    """Return one restoring row per pending undo of a Library set, or of a Processing set when ``unrecorded``."""
    entries: dict[str, Mapping[str, object]] = {
        str(item.get("operation_id")): item for item in rows(snapshot.get("deletions"))
    }
    return [
        {
            "set_id": set_id,
            "material_id": f"restoring:{set_id}",
            "name": entries[pending.operation_id].get("name", ""),
            "stage": "waiting",
            "restoring": True,
        }
        for set_id, pending in restoring.items()
        if pending.operation_id in entries and bool(entries[pending.operation_id].get("unrecorded")) is unrecorded
    ]


def settled_restores(
    snapshot: Mapping[str, object], restoring: Mapping[str, PendingRestore]
) -> tuple[dict[str, PendingRestore], str]:
    """Keep undos the owner has not settled, adopt its active ones and explain the first that failed."""
    entries: dict[str, Mapping[str, object]] = {
        str(item.get("operation_id")): item for item in rows(snapshot.get("deletions"))
    }
    kept: dict[str, PendingRestore] = {}
    problem: str = ""
    for set_id, pending in restoring.items():
        item: Mapping[str, object] | None = entries.get(pending.operation_id)
        if (item is not None and item.get("restoring")) or not pending.answered:
            kept[set_id] = pending
        elif item is not None and not item.get("restored") and not problem:
            problem = str(item.get("restore_problem") or "restore_incomplete")
    for operation_id, item in entries.items():
        if item.get("restoring") and str(item.get("set_id")) not in kept:
            kept[str(item.get("set_id"))] = PendingRestore(operation_id, answered=True)
    return kept, LIBRARY_PROBLEMS.get(problem, LIBRARY_PROBLEMS["restore_incomplete"]) if problem else ""


def deleting_sets(snapshot: Mapping[str, object], hidden: Collection[str] = ()) -> set[str]:
    """Return the sets hidden for deletion and those the owner is recycling now."""
    return {*hidden, *(str(item["set_id"]) for item in _deletions(snapshot) if item.get("active"))}


def deleted_sets(snapshot: Mapping[str, object], hidden: Collection[str] = ()) -> set[str]:
    """Return the sets being deleted and those whose recycled files have neither come back nor been replaced."""
    return deleting_sets(snapshot, hidden) | {
        str(item["set_id"])
        for item in _deletions(snapshot)
        if item.get("total")
        and item.get("recycled") == item.get("total")
        and not item.get("gone")
        and not item.get("returned")
    }


def refusal_text(problem: BaseException) -> str:
    """Translate ControlError reasons and codes, otherwise return sanitized exception text."""
    reason: str = problem.reason if isinstance(problem, ControlError) else ""
    if reason == TOO_MANY_CONNECTIONS:
        return TOO_MANY_WINDOWS
    if reason in _RETRY_PROBLEMS:
        return _RETRY_PROBLEMS[reason]
    if reason in _SUBSCRIPTION_PROBLEMS:
        return _SUBSCRIPTION_PROBLEMS[reason]
    fallback: str = safe_text(str(problem))
    if isinstance(problem, ControlError):
        fallback = (
            _CONTROL_PROBLEMS[problem.code]
            if problem.answered
            else (
                "Brak potwierdzonej odpowiedzi procesu w tle · sprawdź, czy proces działa, "
                "oraz Historię i log przed ponowieniem"
            )
        )
    return _REFUSAL_TEXTS.get(reason) or LIBRARY_PROBLEMS.get(reason) or fallback or _UNKNOWN_REFUSAL


def clock_time(moment: str) -> str:
    """Return the local hour and minute of one ISO moment."""
    return f"{datetime.fromisoformat(moment).astimezone():%H:%M}"


def date_time(moment: datetime) -> str:
    """Return the local day, month, hour and minute of one moment."""
    return f"{moment.astimezone():%d.%m %H:%M}"


def safe_text(value: object) -> str:
    """Return owner text sanitized for the terminal, with private client states in Polish."""
    message: str = sanitize_event_message(str(value)) or ""
    return _CLIENT_PROBLEMS.get(message, message)


def rows(value: object) -> list[Mapping[str, object]]:
    """Return the mappings of an owner payload list, or none when the value is not a list."""
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _deletions(snapshot: Mapping[str, object]) -> list[Mapping[str, object]]:
    return [item for item in rows(snapshot.get("deletions")) if not item.get("restored")]


def _restorable(deletion: Mapping[str, object]) -> bool:
    return bool(deletion.get("recycled") or deletion.get("uncertain")) and not deletion.get("gone")
