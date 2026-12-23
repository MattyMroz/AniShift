"""Rows, progress labels, actions and History texts of the panel's Processing tab."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Final

from rich.text import Text

from anishift.application import DELETION_BATCH, EpisodeReason, HistoryEvent, RetryProposal, TaskKind
from anishift.cli.interactive.actions import PANEL_ACTIONS, Action, ScreenActions
from anishift.cli.interactive.progress import RichRunProgress, stage_label
from anishift.cli.interactive.state_texts import STATES, clock_time, deleting_sets, rows, safe_text, state_word
from anishift.errors import ErrorCode
from anishift.text.plural import plural

__all__ = [
    "HISTORY_PROBLEMS",
    "HISTORY_SPAN",
    "HISTORY_UNAVAILABLE",
    "NO_HISTORY",
    "NO_PROCESSING",
    "cancel_command",
    "cancel_target",
    "deletable_set",
    "delete_refusal",
    "download_progress",
    "failed_group",
    "failed_order",
    "failure_reason",
    "held",
    "history_actions",
    "history_entry",
    "material_name",
    "pause_toggle",
    "processing_actions",
    "processing_rows",
    "retry_entry",
    "row_ids",
    "shared_removal",
]

# ── Constants ─────────────────────────────────────────────────────────────────

_DOWNLOAD_PROBLEMS: Final[dict[str, str]] = {
    "The automation state could not be saved, so nothing changed": "Błąd zapisu stanu",
    "The download destination could not be read, so no name was reserved": "Folder nieczytelny",
    "Something took a name reserved for this download; clear that name and retry": "Nazwa pliku zajęta",
    "No file list was received for this download; resume it to keep waiting": "Brak listy plików",
    "This download no longer matches its saved file selection or folder": "Pliki się zmieniły",
    "The client does not show this download; resume it to check again": "qBittorrent go nie widzi",
    "This download was stopped before its file list arrived and cannot resume safely": "Zatrzymane za wcześnie",
    "The client kept refusing the files of this download; resume it to try again": "Błąd wyboru plików",
    "The files of this download could not be checked; resume it to try again": "Błąd odczytu plików",
}
"""Short Polish cause of each download problem the owner reports, by its owner sentence."""

_STOPPED_STATES: Final[frozenset[str]] = frozenset({"pausedDL", "stoppedDL", "pausedUP", "stoppedUP"})
"""Client states of a stopped transfer."""

_READINESS_LABELS: Final[dict[str, str]] = {
    "subtitle_source_missing": "Brak napisów",
    "sidecar_missing": "Brak napisów obok",
    "ambiguous_sidecar": "Kilka plików napisów",
    "video_missing": "Brak wideo",
    "content_source_missing": "Brak źródła",
    "ambiguous_content_source": "Kilka źródeł",
    "source_incomplete": "Plik niekompletny",
    "source_path_collision": "Konflikt nazw",
    "unsupported_source": "Nieobsługiwany plik",
    "image_missing": "Brak okładki",
    "ambiguous_image": "Kilka okładek",
    "place_starts_no_work": "Folder bez Auto",
    "cancelled_left": state_word("cancelled_left"),
    "processing_failed": state_word("processing_failed"),
}
"""Short Polish cause of a workspace material that waits for the user, not for a queue."""

_HISTORY_LABELS: Final[dict[str, str]] = {
    "order_admitted": "przyjęto zamówienie",
    "download_confirmed": "pobrano źródło",
    "regeneration": "przyjęto regenerację",
    "processing_success": "ukończono",
    "processing_error": "błąd",
    "processing_interrupted": "przerwano",
    "delete_outcome": "usuwanie",
    "subscription_finished": "subskrypcja zakończona",
}
"""Operation boundary labels shown once per logical material."""

HISTORY_PROBLEMS: Final[dict[str, str]] = {
    "history_corrupt": "Historia niedostępna · uszkodzony zapis; przetwarzanie działa dalej",
    "history_unavailable": "Historia niedostępna · błąd odczytu lub zapisu; przetwarzanie działa dalej",
}
"""Persistent observation warnings distinct from an empty history."""

HISTORY_SPAN: Final[str] = "Historia z ostatnich 30 dni"
"""Help line naming how far back the default history reaches."""


NO_PROCESSING: Final[str] = "Brak aktywnego przetwarzania"
"""Only line of an empty Processing list."""

NO_HISTORY: Final[str] = "Brak pozycji"
"""Only line of an empty History list."""

HISTORY_UNAVAILABLE: Final[str] = "Historia niedostępna"
"""Only line of a History list the owner could not read."""

_RETRY_LABELS: Final[dict[str, str]] = {
    "manual": "Popraw wybrany lokalny materiał w Ręcznym · wybór zakresu przebudowy",
    "reacquire": "Pobierz ponownie zachowane wydanie · nowe jawne zamówienie",
}
"""Only row of a local or remote retry proposal, by the owner's retry route."""

_TRANSFER_LABELS: Final[dict[str, str]] = {
    "queuedDL": state_word(EpisodeReason.WAITING_PREVIOUS_TRANSFER),
    "uploading": state_word("downloaded"),
    "stalledUP": state_word("downloaded"),
    "forcedUP": state_word("downloaded"),
    "queuedUP": state_word("downloaded"),
    "moving": "Przenoszenie",
}
"""Labels of the remaining torrent client states of a recorded download."""

_RETRY_HELPS: Final[str] = "P może pomóc"
"""Advice for a failure that may pass on the next attempt."""

_RETRY_LATER: Final[str] = "P pomoże po odnowieniu limitu"
"""Advice for a failure caused by a spent request or usage limit."""

_RETRY_FUTILE: Final[str] = "P sam nie pomoże"
"""Advice for a failure that repeats until its input or settings change."""

_FAILURE_REASONS: Final[dict[str, tuple[str, str]]] = {
    ErrorCode.TIMEOUT: ("przekroczony czas", _RETRY_HELPS),
    ErrorCode.CANCELLED: ("przerwane", _RETRY_HELPS),
    ErrorCode.CONFIG_INVALID: ("błędne ustawienia", _RETRY_FUTILE),
    ErrorCode.CONFIG_MISSING: ("brak ustawienia", _RETRY_FUTILE),
    ErrorCode.FILE_NOT_FOUND: ("brak pliku", _RETRY_FUTILE),
    ErrorCode.IO_ERROR: ("błąd odczytu lub zapisu pliku", _RETRY_HELPS),
    ErrorCode.BINARY_NOT_FOUND: ("brak programu pomocniczego", _RETRY_FUTILE),
    ErrorCode.BINARY_HASH_MISMATCH: ("uszkodzony program pomocniczy", _RETRY_FUTILE),
    ErrorCode.EXTRACTION_FAILED: ("nie udało się wyjąć ścieżek z wideo", _RETRY_HELPS),
    ErrorCode.TRACK_NOT_FOUND: ("brak ścieżki w pliku wideo", _RETRY_FUTILE),
    ErrorCode.MEDIA_PROBE_FAILED: ("nie da się odczytać pliku wideo", _RETRY_FUTILE),
    ErrorCode.MEDIA_UNSUPPORTED: ("nieobsługiwany plik", _RETRY_FUTILE),
    ErrorCode.SUBTITLE_PARSE_FAILED: ("nie da się odczytać napisów", _RETRY_FUTILE),
    ErrorCode.TRANSLATION_FAILED: ("tłumaczenie się nie powiodło", _RETRY_HELPS),
    ErrorCode.TRANSLATION_AUTH_FAILED: ("tłumacz odrzucił klucz API", _RETRY_FUTILE),
    ErrorCode.TRANSLATION_ENGINE_ERROR: ("błąd usługi tłumaczenia", _RETRY_HELPS),
    ErrorCode.TRANSLATION_QUOTA_EXHAUSTED: ("wyczerpany limit tłumacza", _RETRY_LATER),
    ErrorCode.TRANSLATION_RATE_LIMITED: ("limit zapytań tłumacza", _RETRY_LATER),
    ErrorCode.LLM_AUTH_FAILED: ("model odrzucił klucz API", _RETRY_FUTILE),
    ErrorCode.LLM_CONFIG_INVALID: ("błędne ustawienia modelu", _RETRY_FUTILE),
    ErrorCode.LLM_CONTEXT_EXCEEDED: ("za długi tekst dla modelu", _RETRY_FUTILE),
    ErrorCode.LLM_MODEL_INVALID: ("nieznany model", _RETRY_FUTILE),
    ErrorCode.LLM_OUTPUT_BLOCKED: ("model zablokował odpowiedź", _RETRY_FUTILE),
    ErrorCode.LLM_PAYMENT_REQUIRED: ("brak środków na koncie modelu", _RETRY_FUTILE),
    ErrorCode.LLM_PROVIDER_UNAVAILABLE: ("usługa modelu niedostępna", _RETRY_HELPS),
    ErrorCode.LLM_QUOTA_EXHAUSTED: ("wyczerpany limit modelu", _RETRY_LATER),
    ErrorCode.LLM_RATE_LIMITED: ("limit zapytań modelu", _RETRY_LATER),
    ErrorCode.LLM_REQUEST_FAILED: ("zapytanie do modelu się nie powiodło", _RETRY_HELPS),
    ErrorCode.TTS_FAILED: ("lektor nie nagrał odcinka", _RETRY_HELPS),
    ErrorCode.TTS_AUTH_FAILED: ("lektor odrzucił logowanie", _RETRY_FUTILE),
    ErrorCode.TTS_CONFIG_INVALID: ("błędne ustawienia lektora", _RETRY_FUTILE),
    ErrorCode.TTS_ENGINE_ERROR: ("błąd usługi lektora", _RETRY_HELPS),
    ErrorCode.TTS_ENGINE_UNAVAILABLE: ("usługa lektora niedostępna", _RETRY_HELPS),
    ErrorCode.TTS_INPUT_INVALID: ("lektor odrzucił tekst do przeczytania", _RETRY_FUTILE),
    ErrorCode.TTS_CLIP_INVALID: ("uszkodzone nagranie linii", _RETRY_HELPS),
    ErrorCode.TTS_NETWORK_ERROR: ("błąd sieci lektora", _RETRY_HELPS),
    ErrorCode.TTS_QUOTA_EXHAUSTED: ("wyczerpany limit lektora", _RETRY_LATER),
    ErrorCode.TTS_RATE_LIMITED: ("limit zapytań lektora", _RETRY_LATER),
    ErrorCode.TTS_RESUME_CONFLICT: ("niezgodny zapis postępu lektora", _RETRY_HELPS),
    ErrorCode.TTS_RESUME_ERROR: ("błąd zapisu postępu lektora", _RETRY_HELPS),
    ErrorCode.TTS_RESUME_SCHEMA: ("nieczytelny zapis postępu lektora", _RETRY_HELPS),
    ErrorCode.TTS_TIMEOUT: ("lektor nie odpowiedział na czas", _RETRY_HELPS),
    ErrorCode.TTS_UNSUPPORTED: ("lektor tego nie obsługuje", _RETRY_FUTILE),
    ErrorCode.TTS_VOICE_INVALID: ("nieznany głos lektora", _RETRY_FUTILE),
    ErrorCode.AUDIO_FAILED: ("błąd dźwięku", _RETRY_HELPS),
    ErrorCode.COMPOSITION_FAILED: ("nie udało się złożyć pliku", _RETRY_HELPS),
    ErrorCode.NETWORK_ERROR: ("błąd sieci", _RETRY_HELPS),
    ErrorCode.API_ERROR: ("błąd usługi", _RETRY_HELPS),
}
"""Short Polish reason and retry advice of each error code a processing task reports."""

_UNEXPECTED_FAILURE: Final[tuple[str, str]] = ("nieoczekiwany błąd, szczegóły w logu (L)", _RETRY_HELPS)
"""Reason and advice of an error code without its own entry."""

_UNKNOWN_FAILURE: Final[str] = "powód w logu (L)"
"""Reason of a failure whose error code the owner no longer holds."""

_TRANSFER_STATES: Final[frozenset[str]] = frozenset({"admitted", "pending_send", "accepted", "failed", "complete"})
"""Owner states of a download whose row Processing lists, from its order to the start of its processing."""

_NOT_SHOWN: Final[str] = _DOWNLOAD_PROBLEMS["The client does not show this download; resume it to check again"]
"""Label of an ordered download the client has not confirmed, whose progress nobody knows."""


def processing_rows(
    payload: Mapping[str, object],
    runs: Mapping[str, tuple[str, RichRunProgress]],
    hidden: Collection[str] = (),
    restoring: Collection[Mapping[str, object]] = (),
    cancelled: Collection[tuple[str, str]] = (),
) -> list[Mapping[str, object]]:
    """Return downloads, admitted, started, restoring and to-check work, minus rows being deleted or cancelled."""
    running: set[str] = {
        str(item["request_id"])
        for item in rows(payload.get("requests"))
        if item.get("state") in {"accepted", "running"}
    }
    processing: list[Mapping[str, object]] = [
        item
        for item in rows(payload.get("materials"))
        if item.get("stage") == "processing"
        and item.get("state") in {"accepted", "running"}
        and str(item.get("run_id")) in running
        and (progress := runs.get(str(item.get("run_id")))) is not None
        and progress[1].group_active(str(item.get("group_id")))
    ]
    downloads: list[Mapping[str, object]] = [
        item
        for item in rows(payload.get("materials"))
        if (
            item.get("acquisition_state") in _TRANSFER_STATES
            or (item.get("acquisition_state") == "uncertain" and item.get("admission_id"))
        )
        and item.get("stage") in {"download", "waiting"}
        and not item.get("attention")
        and item.get("reason") != EpisodeReason.PUBLICATION_MISSING
    ]
    preparing: list[Mapping[str, object]] = [
        {**item, "stage": "waiting", "reason": "preparing", "admitted_processing": True}
        for item in rows(payload.get("materials"))
        if item.get("stage") == "processing"
        and item.get("state") in {"accepted", "running"}
        and str(item.get("run_id")) in running
        and (
            (progress := runs.get(str(item.get("run_id")))) is None
            or progress[1].group_pending(str(item.get("group_id")))
        )
    ]
    attention: list[Mapping[str, object]] = [item for item in rows(payload.get("materials")) if item.get("attention")]
    deleting: set[str] = deleting_sets(payload, hidden)
    listed: list[Mapping[str, object]] = [
        item
        for item in [*downloads, *preparing, *processing, *attention]
        if item.get("set_id") not in deleting and cancel_target(item) not in cancelled
    ]
    present: set[object] = {item.get("set_id") for item in listed}
    return [*listed, *(item for item in restoring if item.get("set_id") not in present)]


def row_ids(materials: list[Mapping[str, object]]) -> list[str]:
    """Return the identity each processing row keeps across snapshots."""
    return [
        str(item["acquisition_id"])
        if item.get("acquisition_id")
        and sum(other.get("acquisition_id") == item["acquisition_id"] for other in materials) == 1
        else str(item.get("material_id") or f"{item.get('run_id')}:{item.get('group_id')}")
        for item in materials
    ]


def held(snapshot: Mapping[str, object], item: Mapping[str, object]) -> bool:
    """Answer whether the global pause holds this automatic row."""
    return bool(snapshot.get("paused")) and item.get("automatic") is not False


def material_name(item: Mapping[str, object]) -> str:
    """Return the row's source name, or ``Materiał`` for an absent or ID-only label."""
    name: str = safe_text(item.get("name", ""))
    if not name or name in {item.get("info_hash"), item.get("material_id"), item.get("group_id")}:
        return "Materiał"
    return name


def download_progress(  # noqa: PLR0911
    item: Mapping[str, object], snapshot: Mapping[str, object], *, connected: bool
) -> tuple[str, float | None]:
    """Return the label and measured fraction of a download row."""
    fraction: object = item.get("progress")
    measured: float | None = float(fraction) if isinstance(fraction, (int, float)) else None
    if item.get("restoring"):
        return state_word("restoring"), None
    if item.get("attention"):
        return _attention_label(item, snapshot), None
    if item.get("stage") == "waiting":
        return _waiting_label(item, snapshot), None
    stopped: str | None = _unmoving_label(item)
    if stopped is not None:
        return stopped, None
    if item.get("reason") == EpisodeReason.WAITING_PREVIOUS_TRANSFER:
        return state_word(EpisodeReason.WAITING_PREVIOUS_TRANSFER), None
    if not connected or snapshot.get("transfers_problem"):
        return "Brak połączenia", None
    state: object = item.get("state")
    if state in _STOPPED_STATES and item.get("acquisition_state") != "pending_send":
        return _stopped_label(item, snapshot), measured
    if state in {"metaDL", "forcedMetaDL"} or item.get("acquisition_state") == "pending_send":
        return "Łączenie", measured
    if state is None:
        return "Łączenie", None
    if state in {"error", "missingFiles"}:
        return state_word(EpisodeReason.TRANSFER_FAILED), None
    if state in {"downloading", "forcedDL", "stalledDL"}:
        return state_word("downloading"), measured
    return _TRANSFER_LABELS.get(str(state), "Sprawdzanie"), measured


def failed_group(item: Mapping[str, object]) -> str | None:
    """Return the group whose failed processing P retries on this row, or None elsewhere."""
    group: object = item.get("group_id")
    return str(group) if item.get("reason") == "processing_failed" and group else None


def failed_order(item: Mapping[str, object]) -> str | None:
    """Return the admission whose failed download P orders again on this row, or None elsewhere."""
    admission: object = item.get("admission_id")
    return str(admission) if item.get("acquisition_state") == "failed" and admission else None


def shared_removal(item: Mapping[str, object], covered: int) -> Text | None:
    """Return the line naming how many rows one Del on this row takes away together, or None for a single one."""
    target: tuple[str, str] | None = None if deletable_set(item) is not None else cancel_target(item)
    if target is None or covered < 2:  # noqa: PLR2004
        return None
    whole: str = "całą paczkę" if target[0] == "info_hash" else "całe zlecenie"
    return Text(f"Del anuluje {whole} · {covered} {_episodes(covered)}", style="gray")


def failure_reason(item: Mapping[str, object]) -> Text | None:
    """Return the line naming the step a failed row stopped at, why, and whether P helps, or None elsewhere."""
    if failed_group(item) is None:
        return None
    kind: TaskKind | None = next((kind for kind in TaskKind if kind.value == item.get("failed_step")), None)
    step: str = "" if kind is None else f" w kroku {stage_label(kind)}"
    if item.get("state") == "cancelled":
        return Text(f"Anulowano{step} · P dokończy pracę", style="gray")
    code: object = item.get("failure_code")
    if not isinstance(code, str):
        return Text(f"Błąd{step} · {_UNKNOWN_FAILURE}", style="gray")
    reason, advice = _FAILURE_REASONS.get(code, _UNEXPECTED_FAILURE)
    if item.get("retry_at"):
        advice = f"ponowię sam o {clock_time(str(item['retry_at']))} · P ponowi od razu"
    return Text(f"Błąd{step} · {reason} · {advice}", style="gray")


def deletable_set(item: Mapping[str, object]) -> str | None:
    """Return the set whose files Del recycles on a waiting row, as in the Library, or None elsewhere."""
    set_id: object = item.get("set_id")
    return str(set_id) if item.get("stage") == "waiting" and set_id and not item.get("restoring") else None


def cancel_target(item: Mapping[str, object]) -> tuple[str, str] | None:
    """Return the identity Del cancels on this row, or None when nothing of it is left to cancel."""
    waiting: bool = bool(item.get("retry_at")) and not item.get("set_id")
    if (item.get("stage") == "processing" or item.get("admitted_processing") or waiting) and item.get("run_id"):
        return "run_id", str(item["run_id"])
    held_by_client: bool = item.get("acquisition_state") != "complete" and not item.get("handed_off")
    transfer: bool = item.get("stage") == "download" or (item.get("stage") == "waiting" and held_by_client)
    if transfer and item.get("info_hash") and not item.get("attention"):
        return "info_hash", str(item["info_hash"])
    return None


def removal_id(item: Mapping[str, object]) -> str:
    """Return the identity a Del counts this row under, the same before and after its files reach the workspace."""
    return str(item.get("admission_id") or item.get("material_id") or f"{item.get('run_id')}:{item.get('group_id')}")


def delete_refusal(item: Mapping[str, object]) -> str:
    """Return why Del can take this row neither from the disk nor from its download."""
    if item.get("restoring"):
        return "Trwa przywracanie tej pozycji · usuń ją po jego końcu"
    return "Pliki tej pozycji są jeszcze sprawdzane · spróbuj za chwilę"


def pause_toggle(item: Mapping[str, object]) -> tuple[str, str] | None:
    """Return the transfer action and label of W on a download row, or None elsewhere."""
    target: tuple[str, str] | None = cancel_target(item)
    if target is None or target[0] != "info_hash" or item.get("stage") != "download":
        return None
    return _download_toggle(item)


def cancel_command(target: tuple[str, str], batch: str) -> tuple[str, Mapping[str, object]]:
    """Return the owner command cancelling ``target`` as part of the Del *batch* one Ctrl+Z takes back."""
    if target[0] == "info_hash":
        return "transfer", {"info_hash": target[1], "action": "cancel", DELETION_BATCH: batch}
    return "cancel", {"run_id": target[1], DELETION_BATCH: batch}


def history_actions(*, listed: bool) -> ScreenActions:
    """Return the actions of the History list, opening and retrying only on a listed material."""
    material: tuple[Action, ...] = (("Enter", "otwórz"), ("P", "ponów")) if listed else ()
    return ScreenActions((*material, ("/", "szukaj")), (("H", "zamknij"), *PANEL_ACTIONS))


def processing_actions(item: Mapping[str, object] | None) -> ScreenActions:
    """Return the actions of the highlighted processing row."""
    target: tuple[str, str] | None = None if item is None else cancel_target(item)
    toggle: tuple[str, str] | None = None if item is None else pause_toggle(item)
    retried: bool = item is not None and (failed_group(item) or failed_order(item)) is not None
    footer: tuple[Action, ...] = (
        *((("P", "ponów"),) if retried else ()),
        *((("Del", "usuń"),) if item is not None and (deletable_set(item) is not None or target is not None) else ()),
        *((("W", toggle[1]),) if toggle is not None else ()),
        *((("Space", "zaznacz"),) if item is not None else ()),
        ("H", "historia"),
    )
    more: tuple[Action, ...] = (("A", "wszystkie"),) if item is not None else ()
    return ScreenActions(footer, (*more, ("Ctrl+Z", "cofnij"), *PANEL_ACTIONS))


def history_entry(item: HistoryEvent) -> str:
    """Return the History row of one terminal material."""
    return (
        f"{item.occurred_at[:19].replace('T', ' ')} · {safe_text(item.name)}"
        f" · {_HISTORY_LABELS.get(item.kind, item.kind)}"
        + (" · odtworzony zapis · czas przyjęcia" if item.recovered_from_admission else "")
    )


def retry_entry(proposal: RetryProposal) -> str:
    """Return the only row of a retry proposal."""
    if proposal.action == "resume":
        return f"Dokończ całe zapisane zlecenie · {_materials(len(proposal.group_ids))} · podgląd"
    return _RETRY_LABELS.get(proposal.action, "Nieznana droga ponowienia")


def _episodes(count: int) -> str:
    return plural(count, "odcinek", "odcinki", "odcinków")


def _materials(count: int) -> str:
    return f"{count} {plural(count, 'materiał', 'materiały', 'materiałów')}"


def _unmoving_label(item: Mapping[str, object]) -> str | None:
    """Return the word of a download the client is not known to work on: ordered, unconfirmed, failed or stopped."""
    if item.get("acquisition_state") == "admitted":
        return state_word("ordered")
    if item.get("acquisition_state") == "uncertain":
        return _NOT_SHOWN
    failed: bool = item.get("acquisition_state") == "failed"
    if not failed and not item.get("problem"):
        return None
    word: str = state_word(EpisodeReason.TRANSFER_FAILED if failed else "attention")
    return _DOWNLOAD_PROBLEMS.get(str(item.get("problem")), word)


def _waiting_label(item: Mapping[str, object], snapshot: Mapping[str, object]) -> str:
    reason: str = str(item.get("reason"))
    if reason in STATES:
        return state_word(reason)
    return state_word("paused") if held(snapshot, item) else "Przygotowanie"


def _attention_label(item: Mapping[str, object], snapshot: Mapping[str, object]) -> str:
    if not item.get("retry_at"):
        return _READINESS_LABELS.get(str(item.get("reason")), state_word("attention"))
    return state_word("paused") if snapshot.get("paused") else f"Ponowię o {clock_time(str(item['retry_at']))}"


def _download_toggle(item: Mapping[str, object]) -> tuple[str, str] | None:
    if item.get("acquisition_state") in {"admitted", "pending_send", "uncertain", "failed"} or item.get("state") in {
        "metaDL",
        "forcedMetaDL",
        "error",
        "missingFiles",
    }:
        return None
    if item.get("state") not in _STOPPED_STATES:
        return "stop", "wstrzymaj"
    if _unstarted(item):
        return None
    return ("resume", "wznów") if item.get("action") == "stop" else ("stop", "wstrzymaj")


def _stopped_label(item: Mapping[str, object], snapshot: Mapping[str, object]) -> str:
    if item.get("action") == "stop" or held(snapshot, item):
        return state_word("paused")
    if item.get("state") in {"pausedUP", "stoppedUP"}:
        return state_word("downloaded")
    return "Wybór pliku" if _unstarted(item) else state_word("downloading")


def _unstarted(item: Mapping[str, object]) -> bool:
    return item.get("content_started") is False and item.get("action") != "stop"
