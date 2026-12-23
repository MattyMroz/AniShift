"""The one owner of the automation state, its reservations and its processing requests."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import Enum, StrEnum, auto
from functools import partial
from hashlib import sha256
from pathlib import Path
from queue import Empty, SimpleQueue
from secrets import token_hex
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, cast

from anishift.application.acquisition import (
    AcquisitionService,
    CatalogOrder,
    ListingRead,
    ReleaseChoice,
    SeasonContext,
    SubscriptionSearch,
    target_episode_name,
)
from anishift.application.acquisition_decisions import (
    admission_decision,
    append_decision,
    candidate_proposal,
    selection_view,
)
from anishift.application.acquisition_staging import (
    SetPublication,
    clean_staging,
    copy_staged,
    file_stamp,
    lexical_path,
    publication_path,
    publish_set,
    published_copy,
    staged_file,
    staging_path,
    torrent_relative_path,
)
from anishift.application.artifacts import ArtifactKind, ArtifactLifetime, ArtifactState, create_group_id
from anishift.application.cancellation import EventCancellationToken, NeverCancelledToken
from anishift.application.catalog_outage import RECHECK_AFTER, CatalogOutage
from anishift.application.control import (
    ASSIGNMENT_STOPS,
    DELETION_BATCH,
    REMOVED_FROM_CLIENT,
    TEMPORARY_FAILURES,
    VERIFICATION_REJECT,
    VERIFICATION_SKIPPED,
    AcquisitionConfirmation,
    AcquisitionState,
    AdmissionConflict,
    AdmissionSource,
    CommandReceipt,
    DeletionOutcome,
    DeletionRestore,
    DeletionStatus,
    EpisodeAssignment,
    EpisodeChoice,
    EpisodePublication,
    LegacyScope,
    ManualHandledMarker,
    PendingDeletion,
    PreflightFinding,
    ProcessingRequest,
    ProductConfirmation,
    ProviderLock,
    PublishedFile,
    ReadyGroup,
    RecipePreferences,
    RefusalReason,
    RequestState,
    Reservation,
    RestoreOutcome,
    SourceSelection,
    TorrentioReference,
    WatchState,
    WorkRetry,
    auto_admissible,
    choice_traits,
    compact_acquisition,
    deletion_batches,
    episode_conflict,
    interruptions,
    legacy_conflict,
    legacy_number,
    mark_manual_handled,
    planned_retry,
    preflight,
    record_command,
    record_request,
    release,
    reserve,
    restorable_deletions,
    restore_gone,
    retain_deletions,
    with_interruptions,
    with_planned_retry,
)
from anishift.application.control_payloads import decode_intent
from anishift.application.control_views import (
    DeletionPreview,
    LibraryFileIdentity,
    LibrarySet,
    RetryProposal,
    RunProgressSnapshot,
    decode_view,
    encode_view,
    preview_plan,
)
from anishift.application.deletions import (
    DELETION_WORKERS,
    HELD_RETRY_DELAYS_S,
    RECYCLE_WORKERS,
    DeletionStop,
    changed_files,
    deletion_problem,
    left_after_cancel,
    left_after_deletion,
    left_notice,
    recycle_staging,
)
from anishift.application.discovery import (
    SOURCE_SUBTITLE_FORMATS,
    VIDEO_SOURCE_SUFFIXES,
    ArtifactName,
    classify_artifact,
    is_derived_product,
)
from anishift.application.download_verification import (
    NO_DIALOGUE_SUBTITLES,
    NO_VIDEO_STREAM,
    ExpectedEpisode,
    MeasuredMedia,
    Verification,
    expected_episode,
    measured_media,
    verify,
)
from anishift.application.episode_commands import (
    EpisodeBatch,
    EpisodeFile,
    EpisodeFiles,
    EpisodeOfferView,
    EpisodeReason,
    EpisodeResult,
    EpisodeStatus,
    TargetNotice,
    notice_text,
    validate_episode_keys,
)
from anishift.application.episode_identity import IdentityVerdict
from anishift.application.episode_search import SourceSwitches
from anishift.application.episode_selection import (
    EpisodeKey,
    EpisodeName,
    EpisodeOffer,
    RankedCandidate,
    StreamCandidate,
    entry_title,
    numbering_gap,
    rank_offer,
    suggestion,
)
from anishift.application.events import RunEventKind, failure_code, sanitize_event_message
from anishift.application.history import HistoryEvent, HistoryJournal, HistoryKind
from anishift.application.inspection import (
    EncodedWorkspace,
    InspectedWorkspace,
    encode_workspace,
    path_stamp,
    workspace_page,
)
from anishift.application.intents import (
    AutoPreset,
    ExternalAudioRole,
    GroupIntent,
    RebuildRequest,
    RequestOrigin,
    RunMode,
    SubtitleOutputFormat,
)
from anishift.application.library import (
    DownloadedEpisode,
    LibrarySeries,
    assigned_files,
    downloaded_episodes,
    episode_entry,
    episode_file_stem,
    file_identity,
    hand_titles,
    library_entries,
    library_series,
    name_series,
    ordered_episode,
    project_library,
    recognize,
    unrecorded_group,
    unrecorded_set,
    unrecorded_set_id,
)
from anishift.application.mal_list import LIST_PREFIX, ListCommands, MalList, local_entries
from anishift.application.owner_actions import (
    FAILED_BEFORE,
    UNDONE_BATCH,
    OwnerAction,
    action_place,
    cancelled_transfers,
    deletion_place,
    latest_action,
    of_processing,
)
from anishift.application.planner import auto_group_products
from anishift.application.planning import SERVICE_PROBLEMS, ExecutionPlan, PlanTask, TaskKind, TaskState
from anishift.application.products import AUDIO_PRODUCT_PROFILES, main_product, product_suffix
from anishift.application.ready import ReadyMove, ReadyStore, in_ready
from anishift.application.recovery import CHECKPOINT_VERSION, RunJournal, read_checkpoint, without_groups
from anishift.application.release_quality import ResolutionClass, resolution, resolution_class
from anishift.application.results import DISPLAYED_ABSENCE_NOTE, GroupResult, GroupStatus, ProducedArtifact, RunResult
from anishift.application.scheduler_runtime import TERMINAL_TASK_STATES
from anishift.application.selection import ReadinessReason, ready_group_ids, resolve_readiness
from anishift.application.subscription_choice import (
    NO_POLISH_AFTER_WAIT,
    SOURCES_DOWN_NOTICE_H,
    Blocker,
    ChoiceCandidate,
    ChoiceDecision,
    ChoiceState,
    ProtectedFile,
    choice_candidate,
    decide,
    decision_deadline,
    polish_admitted,
    polish_history,
    protected_file,
    protected_files,
    release_hash,
    wait_until,
)
from anishift.application.subscription_targets import (
    AIRING_STATUSES,
    ATTEMPT_ACTIVE,
    ATTEMPT_SATISFIED,
    LEGACY_ORDERED,
    MAX_ATTEMPTS,
    MAX_SUBSCRIPTIONS,
    OWNER_CANCELLED,
    PauseReason,
    PolishObservation,
    PolishSkip,
    PolishState,
    SubscriptionCheck,
    SubscriptionProblem,
    SubscriptionRecord,
    SubscriptionRow,
    SubscriptionTarget,
    TargetFacts,
    TargetState,
    anilist_date,
    cut_point,
    display_order,
    excluded,
    late,
    merge_listing,
    next_check_at,
    renumbered,
    search_targets,
    settle_target,
    skip_active,
    subscription_row,
)
from anishift.application.subscription_targets import completed as season_completed
from anishift.application.transfers import (
    CLIENT_SILENT_CODES,
    INSPECTION_FAILED,
    MetadataCheck,
    StepRetries,
    TransferInspector,
    client_unreachable,
    episode_files,
    file_map_revision,
    flat_layout,
    flat_names,
    metadata_check,
    ordinal_free,
    reserved_stem,
    video_sidecars,
)
from anishift.application.watch import (
    SCAN_INTERVAL_S,
    WatchLedger,
    misses_product,
    snapshot_sources,
    source_fingerprint,
)
from anishift.application.watch_state import load_recognized, save_recognized
from anishift.application.workflows import WorkflowRoute, WorkflowTarget, resolve_route
from anishift.config.workspace import cleanup_orphaned_tmp, run_tmp_dir
from anishift.errors import (
    AniShiftError,
    ErrorCode,
    ExecutionError,
    MediaProbeError,
    ToolsUnavailableError,
    UnsupportedMediaError,
)
from anishift.paths import READY_DIRECTORY, RESTORE_STAGING_PREFIX, TMP_DIRECTORY
from anishift.platform.binaries import BinaryNotFoundError
from anishift.platform.directory_watch import DirectoryChange, source_is_available
from anishift.platform.local_control import ControlErrorCode, ControlRequest, ControlResponse
from anishift.platform.recycle import RecycleStep, RestoreRequest, RestoreStep
from anishift.platform.recycle_worker import RECYCLE_HELD, RecycleResult
from anishift.services.catalog import BroadcastSeason, TitleCandidate
from anishift.services.torrents.query import EpisodeRange
from anishift.text.plural import plural
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
    from contextlib import AbstractContextManager

    from anishift.application.acquisition import AcquisitionService, ListingRead, ReleaseChoice
    from anishift.application.artifacts import Artifact, SourceGroup
    from anishift.application.control import (
        CommandOutcome,
        FileReservation,
        FileStamp,
        LegacyOrder,
        NotificationKey,
        SourceFingerprint,
    )
    from anishift.application.episode_selection import (
        AniZipMapping,
        Franchise,
        FranchiseEntry,
        LibraryGraph,
        ListedEpisode,
    )
    from anishift.application.events import RunEvent
    from anishift.application.inspection import InspectedSourceGroup
    from anishift.application.intents import ProductKind
    from anishift.application.planning import ExecutionPlan, RunSettingsSnapshot
    from anishift.application.scheduler import RunHandle
    from anishift.application.service import AppService
    from anishift.application.watch_state import WatchStateStore
    from anishift.config.user_settings import UserSettings
    from anishift.services.http_requests import RequestControl
    from anishift.services.media.probe import MediaProbe
    from anishift.services.media.types import MediaCatalog
    from anishift.services.torrents import TorrentFile, TorrentInfo

__all__ = ["AutomationOwner"]

logger = get_logger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_ACQUISITION_STATE_LIMIT: Final[int] = 1000
"""Maximum release hashes in a bounded legacy catalogue status read."""

OWNER_THREAD_NAME: Final[str] = "anishift-owner"
"""Name of the one thread every command of the resident is performed on."""

IO_THREAD_PREFIX: Final[str] = "anishift-owner-io"
"""Name prefix of the pool the slow input and output of a command runs on."""

IO_WORKERS: Final[int] = 2
"""Slow commands performed beside each other while the owner keeps answering."""

_RECOGNITION_THREAD: Final[str] = "anishift-owner-recognition"
"""Thread searching hand-added Library titles, kept off the I/O pool that deletion and Ctrl+Z wait on."""

RECOGNITION_RETRY_S: Final[float] = 60.0
"""Wait after each search of hand-added titles before the next one, so it spends one AniList minute at most."""

_RECOGNITION_COOLDOWN_POLL_S: Final[float] = 0.5
"""Interval at which a waiting hand-added search checks whether the AniList cooldown ended."""

_RECOGNITION_ATTEMPTS: Final[int] = 3
"""Searches of the same hand-added titles while AniList answers with a cooldown."""

TRANSFER_CHECK_INTERVAL_S: Final[float] = 10.0
"""Delay between shared client reads while accepted transfers need completion proof."""

PANEL_TRANSFER_CHECK_INTERVAL_S: Final[float] = 1.0
"""Transfer measurement interval while at least one panel is connected."""

TRANSFER_BACKOFF_CEILING_S: Final[float] = 300.0
"""Longest delay between shared client reads while reconciliation keeps failing."""

_TRANSFER_BACKOFF_FACTOR: Final[float] = 2.0
"""Multiplier applied to the poll delay after one more failed reconciliation."""

_MAX_CHANGED_PATHS: Final[int] = 4096
"""Pending changed paths retained before falling back to one full reconciliation."""

_FINISHED_PROGRESS_LIMIT: Final[int] = 12
"""Recent completed runs kept in memory for reconnecting progress panels."""

_PANEL_START_GRACE_S: Final[float] = 5.0
"""Time allowed for a launched panel to connect before another tray launch."""

COMMAND_TIMEOUT_S: Final[float] = 300.0
"""Wait for one command before the connection is answered with an internal fault."""

_HELD_RETRY_S: Final[float] = 60.0
"""Wait before a due repeat of failed work looks again at a group someone still holds."""

_SOURCE_VERSION_LENGTH: Final[int] = 16
"""Digits of the source fingerprint digest naming one version of a group in a notification key."""

_ID_BYTES: Final[int] = 8
"""Random bytes making one generated run, preview or command identifier unique."""

_NOTIFICATION_LIMIT: Final[int] = 128
"""Maximum exact result references retained by this owner, never restored from history."""

_UNAVAILABLE_NOTIFICATION: Final[str] = "Wynik powiadomienia jest niedostępny lub zmieniony w Bibliotece"
"""Visible refusal for an expired reference or a changed result revision."""

_UNKNOWN_COMMAND: Final[str] = "The resident does not know this command"
"""Reason returned for a command kind outside the documented set."""

_STALE_INSTANCE: Final[str] = "The resident restarted; refresh the state and try again"
"""Reason returned when a command names an instance that no longer owns the state."""

_STALE_PREVIEW: Final[str] = "The sources changed since the preview; ask for a new one"
"""Reason returned when a preview no longer describes the current sources."""

_RESHAPED_PREVIEW: Final[str] = "The settings that shape the plan changed since the preview; ask for a new one"
"""Reason returned when the audio profile or a language priority changed after the preview."""

_UNKNOWN_PREVIEW: Final[str] = "The resident holds no such preview"
"""Reason returned for a preview identifier this instance never issued."""

_REFUSALS: Final[Mapping[RefusalReason, tuple[ControlErrorCode, str]]] = MappingProxyType(
    {
        RefusalReason.GROUP_RESERVED: (
            ControlErrorCode.CONFLICT,
            "Another client holds one of the requested groups",
        ),
        RefusalReason.GROUP_PROCESSING: (
            ControlErrorCode.ALREADY_PROCESSING,
            "The requested group is already being processed",
        ),
        RefusalReason.GROUP_RELOCATING: (
            ControlErrorCode.CONFLICT,
            "The finished group is being moved to the ready folder",
        ),
        RefusalReason.SESSION_CLOSED: (
            ControlErrorCode.REFUSED,
            "The session that sent this command was already closed",
        ),
        RefusalReason.CLIENT_BOUND: (
            ControlErrorCode.CONFLICT,
            "This client identity already belongs to another session",
        ),
        RefusalReason.NOT_RESERVED: (
            ControlErrorCode.REFUSED,
            "Only a client holding the group may register a file for it",
        ),
        RefusalReason.FOREIGN_PREVIEW: (
            ControlErrorCode.CONFLICT,
            "This preview belongs to another client",
        ),
        RefusalReason.NOT_RESUMABLE: (
            ControlErrorCode.REFUSED,
            "The run cannot be resumed; it is unknown, finished or still active",
        ),
        RefusalReason.PAUSED: (
            ControlErrorCode.REFUSED,
            "AniShift is paused; choose Resume before starting new work",
        ),
        RefusalReason.SHUTTING_DOWN: (
            ControlErrorCode.REFUSED,
            "The resident is shutting down and admits no new work",
        ),
        RefusalReason.TRANSFER_METADATA_PENDING: (
            ControlErrorCode.REFUSED,
            "A selective transfer cannot be stopped before its file selection is confirmed",
        ),
    }
)
"""Protocol code and English message of every cause this owner refuses a command for."""

_STATE_NOT_SAVED: Final[str] = "The automation state could not be saved, so nothing changed"
"""Reason returned when the command was abandoned instead of applied unrecorded."""

_ADMISSION_REFUSALS: Final[Mapping[AdmissionConflict, str]] = MappingProxyType(
    {
        AdmissionConflict.ADMITTED: "This episode was already ordered",
        AdmissionConflict.POSSIBLY_ADMITTED: "An older order may already cover this episode",
        AdmissionConflict.TRANSFER_RECORDED: "This release already has a recorded download",
    }
)
"""Reason returned for each duplicate a new episode admission would create."""

_EPISODE_ADMITTED: Final[str] = "This episode was already admitted"
"""Reason a legacy download refuses an episode already admitted through its catalogue key."""

_COMMAND_REUSED: Final[str] = "This command identifier already admitted another episode"
"""Reason returned when one command identifier arrives again for a different episode."""

_TRANSFER_ENDED: Final[str] = "This download has already ended, so there is nothing to cancel"
"""Public refusal of a cancellation that names only complete or already cancelled transfers."""

_TRANSFER_NOT_STARTED: Final[str] = "This episode is admitted but its transfer has not started yet"
"""Reason returned when a client action targets an admission that has no transfer lifecycle."""

_MATERIAL_PROBLEM_REASONS: Final[frozenset[str]] = frozenset(
    {
        EpisodeReason.TRANSFER_FAILED,
        EpisodeReason.PUBLICATION_FAILED,
        EpisodeReason.PUBLICATION_MISSING,
        EpisodeReason.FINALIZATION_FAILED,
        EpisodeReason.EPISODE_FILE_UNRESOLVED,
    }
)
"""Episode reasons that describe a material error rather than ordinary waiting or preparation."""

_UNREADABLE_DESTINATION: Final[str] = "The download destination could not be read, so no name was reserved"
"""Problem recorded against one release when its destination cannot be listed before a reservation."""

_OCCUPIED_DESTINATION: Final[str] = "Something took a name reserved for this download; clear that name and retry"
"""Problem recorded against one release when a reserved name stopped being free before its content started."""

_NO_ANSWER: Final[str] = "The resident did not finish the command in time"
"""Reason returned when the owner thread was still busy when the budget ran out."""

_COMMAND_FAILURE_REASON: Final[str] = "command_failed"
"""Fallback reason when a command failure has no domain code."""

_COMMAND_FAILED: Final[str] = "The resident could not complete the command"
"""Reason returned when performing one command raised instead of answering."""


_PAUSE_ACTION: Final[str] = "pause"
"""Action id prefix proving a recorded stop came from the global pause and not from the user."""

_ACTION_ATTEMPTS: Final[int] = 3
"""Attempts one refused transfer action gets before the pause reports it instead of a done stop."""

_FINALIZE_ATTEMPTS: Final[int] = 3
"""Real failures allowed per owner session while releasing, cleaning or relocating completed work."""

_STOPPED_TRANSFER_STATES: Final[frozenset[str]] = frozenset(
    {"stoppedDL", "pausedDL", "stoppedUP", "pausedUP", "error", "missingFiles"}
)
"""Client states proving a transfer is not working, whoever or whatever stopped it."""

_SELECTABLE_STATES: Final[frozenset[str]] = frozenset({"stoppedDL", "pausedDL", "stoppedUP", "pausedUP"})
"""Client states in which file priorities of a selective transfer may be changed and verified."""

_RACED_START_STATES: Final[frozenset[str]] = frozenset({"stoppedDL", "pausedDL"})
"""Client states in which a transfer the owner has just started came back from a start the client lost."""

START_SETTLE_S: Final[float] = 2.0
"""Time a client gets to report an owner start before a stopped reading counts as a lost start."""

START_RACE_WINDOW_S: Final[float] = 120.0
"""Time after an owner start in which a stopped reading is that start lost, not a stop by a person."""

_WANTED_RESTORES: Final[int] = 3
"""Times a selection the client keeps finishing with nothing wanted is applied again before it is reported."""

_SETTLING_SELECTION_STATES: Final[frozenset[str]] = frozenset(
    {"metaDL", "forcedMetaDL", "checkingResumeData", "checkingDL", "checkingUP", "queuedForChecking", "allocating"}
)
"""Transient client states a selection change waits out, never read as a missing stop; a lost selection stops."""

METADATA_TIMEOUT_S: Final[float] = 600.0
"""Working time a selective transfer may spend without its file list before it is reported (D-02)."""

_REMOTE_INTERRUPTED: Final[str] = (
    "A remote operation was interrupted without confirmation; saved products remain and an explicit resume is required"
)
"""Problem of a run whose remote step may already have been performed, so repeating it is the owner's decision."""

_RECOVERY_EXHAUSTED: Final[str] = "Automatic recovery attempts are exhausted; select the files and explicitly resume"
"""Problem of a run that was interrupted more often than the retry budget allows."""

_RECOVERY_SOURCES_CHANGED: Final[str] = "The sources changed or are missing; inspect the files before resuming"
"""Problem of an interrupted run whose source files are no longer the ones it accepted."""

_RECOVERY_BLOCKED: Final[str] = "The current settings or files no longer allow this run; its finished steps are kept"
"""Problem of an interrupted run whose new plan is refused, so an explicit resume can still take its finished steps."""

_RECOVERY_STOPS: Final[Mapping[str, str]] = MappingProxyType(
    {
        _RECOVERY_BLOCKED: "ustawienia albo pliki nie pozwalają dokończyć pracy, popraw je i naciśnij P",
        _REMOTE_INTERRUPTED: "przerwany razem z AniShift w trakcie pracy usługi, P dokończy pracę",
        _RECOVERY_EXHAUSTED: "przerywany za każdym razem, P dokończy pracę",
        _RECOVERY_SOURCES_CHANGED: "pliki zmieniły się albo zniknęły w trakcie pracy",
    }
)
"""Polish cause of each interrupted run that is not resumed on its own, keyed by its problem."""

_RECOVERY_REFUSED: Final[str] = "przerwanego zlecenia nie da się wznowić, uruchom je w Ręcznym"
"""Polish cause of an interrupted run whose saved plan can no longer be read, planned or admitted."""

_NO_FILE_LIST: Final[str] = "No file list was received for this download; resume it to keep waiting"
"""Problem recorded when a selective transfer did not deliver its metadata in time."""

_FILE_MAP_CHANGED: Final[str] = "The file list of this download changed after its episodes were bound to it"
"""Problem recorded when the client lists other files than the ones the saved episodes name."""

_SELECTION_MISMATCH: Final[str] = "This download no longer matches its saved file selection or folder"
"""Problem recorded when the client location, file map or priorities differ from the applied selection."""

_SELECTION_FAILED: Final[str] = "The client kept refusing the files of this download; resume it to try again"
"""Problem recorded when the bounded retries of a file selection or of its start are spent."""

_PUBLICATION_FAILED: Final[str] = "The downloaded episode could not be saved in the library; it is tried again later"
"""Problem of a publication this computer keeps refusing, which another release would meet too."""

_DISK_FULL: Final[str] = "The disk is too full for the downloaded episode; it is tried again later"
"""Problem of a publication that keeps running out of disk space."""

_UNPUBLISHABLE: Final[str] = "The downloaded files cannot be published as an episode"
"""Problem of a publication refused for the downloaded files themselves after its bounded retries."""

_PUBLICATION_WAITS: Final[Mapping[str, str]] = MappingProxyType(
    {_PUBLICATION_FAILED: "publication_failed", _DISK_FULL: "disk_full"}
)
"""Publication problems of this computer, which keep the attempt and its files, keyed to the notice reason."""

_PUBLICATION_STOPS: Final[Mapping[str, str]] = MappingProxyType({_UNPUBLISHABLE: "unpublishable"})
"""Publication problems of the release that end a subscription attempt, keyed to the reason the attempt records."""

PUBLICATION_RETRY_S: Final[float] = 1800.0
"""Wait between further tries of a publication this computer keeps refusing."""

_CLIENT_SILENT: Final[str] = "client_silent"
"""Reason of a selection step the client keeps leaving without an answer."""

_COMPUTER_FAULT: Final[str] = "computer_fault"
"""Reason of a selection step the files of this computer keep refusing."""

_SEND_UNCONFIRMED: Final[str] = "The client does not show this download; resume it to check again"
"""Problem recorded when the client kept not listing a transfer whose submission was not confirmed."""

_SEND_CHECKS: Final[int] = 5
"""Fewest client reads a submitted selective transfer must miss before it is closed as never received."""

SEND_ABSENCE_S: Final[float] = 300.0
"""Time a submitted selective transfer must stay missing from an answering client before it is closed."""

LATE_SEND_WINDOW_S: Final[float] = 3600.0
"""Time after a send was closed as never received in which its torrent is still looked for in the client."""

LATE_SEND_CHECK_S: Final[float] = 60.0
"""Delay between client reads that only look for the torrent of a closed send."""

UNCONFIRMED_NOTICE_S: Final[float] = 1800.0
"""Age at which a transfer the client still cannot settle is reported once, while its checks go on."""

UNCONFIRMED_WINDOW_S: Final[float] = 7 * 24 * 3600.0
"""Age after which an unconfirmed transfer is history that no check, notice or new attempt touches."""

_METADATA_STOPPED: Final[str] = "This download was stopped before its file list arrived and cannot resume safely"
"""Problem recorded when resuming a transfer without metadata would let the client fetch every file."""

_CLEANUP_FAILED: Final[str] = "Download finalization failed; bounded retries and restart can retry it"
"""Problem recorded on a released selective transfer whose own staging is still left."""

_DEAD_PROBLEMS: Final[Mapping[str, str]] = MappingProxyType(
    {
        _NO_FILE_LIST: "metadata_timeout",
        _METADATA_STOPPED: "metadata_stopped",
        _FILE_MAP_CHANGED: "file_map_changed",
        _SELECTION_MISMATCH: "selection_mismatch",
        _SELECTION_FAILED: "selection_failed",
        INSPECTION_FAILED: "inspection_failed",
    }
)
"""Transfer problems that end a subscription attempt, keyed to the reason the attempt records."""

_DEAD_FACTS: Final[frozenset[str]] = frozenset({"stalled", "metadata_timeout"})
"""Attempt endings without downloaded bytes for the stall time, the only ones that raise the target threshold."""

_REPLACED: Final[str] = "replaced"
"""Closing reason of an attempt an explicit order replaced, which is no failure."""

_NEVER_RECEIVED: Final[str] = "never_received"
"""Closing reason of an attempt whose transfer an answering client proved it does not hold."""

_LATE_SEND: Final[str] = "late_send"
"""Reason of a torrent that appeared in the client after another release took its episode."""

_ATTENTION_TITLE: Final[str] = "Materiał do sprawdzenia"
"""Title of a notification about material that stopped and may need the owner."""

_UNREADABLE_VIDEO: Final[str] = "video_unreadable"
"""Reason of a video whose bounded probe retries are spent."""

_START_FAILED: Final[str] = "start_failed"
"""Reason of a source whose automatic start failed before any request was recorded."""

_SOURCE_STOPS: Final[Mapping[str, str]] = MappingProxyType(
    {
        _START_FAILED: "Auto nie mogło zacząć pracy, szczegóły w logu",
        _UNREADABLE_VIDEO: "nie da się odczytać pliku wideo",
        "audio_source_missing": "brak ścieżki audio, więc nie ma czego zmiksować z lektorem",
    }
)
"""Polish cause of each source Auto cannot take, keyed by its reason or its blocking plan problem."""

_SOURCE_REFUSED: Final[str] = "Auto nie może ułożyć planu, sprawdź go w Ręcznym"
"""Polish cause of a source whose blocking plan problem has no phrase of its own."""

SUBTITLE_NOTICE_S: Final[float] = 60.0
"""Time without another video lacking subtitles after which all of them are reported in one notice."""

_TOOL_LOST: Final[str] = "brakuje FFmpeg albo MKVToolNix, uruchom „anishift setup” i naciśnij P"
"""Polish cause of work that every automatic repeat found without its media tool."""

_NO_SUBTITLES: Final[str] = "subtitle_source_missing"
"""Reason of a video that waits because no text subtitles come with it."""

NAME_NOTICE_S: Final[float] = 1800.0
"""Time a downloaded episode may wait for its catalogue title before the owner is told."""

_NAME_WAITING: Final[str] = "name_waiting"
"""Reason of a downloaded episode whose wait for a title one notice about the silent catalogue already covers."""

_NAME_UNUSABLE: Final[str] = "name_unusable"
"""Notice reason of a downloaded episode whose title leaves nothing a file name accepts."""

_NAMES_OUTAGE: Final[NotificationKey] = ("catalogue", "titles_silent", "")
"""Notification key of a catalogue that keeps leaving downloaded episodes without a title, held until it answers."""

_TOOLS_OUTAGE: Final[NotificationKey] = ("tools", "unavailable", "")
"""Notification key of media tools that keep being missing or refused, held until one whole library read succeeds."""

_TOOLLESS_KINDS: Final[frozenset[TaskKind]] = frozenset(
    {TaskKind.NORMALIZE_SUBTITLES, TaskKind.SPLIT_SUBTITLES, TaskKind.TRANSLATE_SUBTITLES}
)
"""Steps an outage of the media tools does not stop."""

_SERVICE_OUTAGES: Final[Mapping[str, NotificationKey]] = MappingProxyType(
    {problem: ("settings", problem, "") for problem in SERVICE_PROBLEMS}
)
"""Notification key of each missing service key or voice, held until the settings no longer need or lack it."""

_LIBRARY_OUTAGE: Final[NotificationKey] = ("library", "unreadable", "")
"""Notification key of a library that keeps refusing its reads, held until one read succeeds."""

_LIBRARY_OUTAGE_READS: Final[int] = 3
"""Failed library reads in a row after which the owner is told."""

_CLIENT_OUTAGE: Final[NotificationKey] = ("downloads", "client_silent", "")
"""Notification key of a client that keeps failing its reads under accepted downloads, held until one succeeds."""

CLIENT_OUTAGE_NOTICE_S: Final[float] = 1800.0
"""Time the client must keep failing every read under accepted downloads before the owner is told."""

_CLIENT_OUTAGE_GAP_S: Final[float] = 900.0
"""Longest wait between two failed client reads that still belong to one outage."""

_OUTAGES: Final[Mapping[NotificationKey, str]] = MappingProxyType(
    {
        _LIBRARY_OUTAGE: "Biblioteka: nie da się odczytać plików, próbuję dalej co 5 min",
        _CLIENT_OUTAGE: "Pobieranie stoi: qBittorrent nie odpowiada od 30 min, próbuję dalej co 5 min",
        _NAMES_OUTAGE: "Pobrane odcinki czekają na nazwę: AniList od 30 min nie podaje tytułu, próbuję dalej",
        _TOOLS_OUTAGE: "Praca stoi: nie da się uruchomić FFmpeg albo MKVToolNix, próbuję dalej co 5 min",
        _SERVICE_OUTAGES["translation_key_missing"]: (
            "Praca stoi: brak klucza usługi tłumaczenia, dodaj go w Ustawienia → Połączenia"
        ),
        _SERVICE_OUTAGES["tts_key_missing"]: "Praca stoi: brak klucza ElevenLabs, dodaj go w Ustawienia → Połączenia",
        _SERVICE_OUTAGES["tts_voice_missing"]: (
            "Praca stoi: nie wybrano głosu ElevenLabs, wybierz go w Ustawienia → Lektor → Głos"
        ),
    }
)
"""Polish message of each outage that holds every episode at once, reported once until it ends."""

_CHECK_NOTICES: Final[frozenset[str]] = frozenset({"no_admissible", "threshold", "pending", "sources_down"})
"""Notice reasons a subscription check publishes itself, with the counts only it knows."""

_FAILURE_BLOCKERS: Final[frozenset[Blocker]] = frozenset({Blocker.NO_ADMISSIBLE, Blocker.THRESHOLD, Blocker.PENDING})
"""Blockers a due target keeps and reports once its decision deadline passes."""

_SUBSCRIPTION_KINDS: Final[frozenset[str]] = frozenset(
    {
        "subscriptions_list",
        "subscription_get",
        "subscription_pause",
        "subscription_resume",
        "subscription_remove",
        "subscription_restore",
        "subscription_add",
        "subscription_check",
    }
)
"""Subscription commands this owner performs; every other subscription kind is unknown."""

_CHECK_TIMEOUT_S: Final[float] = 30.0
"""Longest identification of one downloaded subscription episode and the wait before its single retry."""

_CHECK_UNAVAILABLE: Final[str] = "probe_unavailable"
"""Reason of a download check skipped because no media probe can identify files."""

_LOOKUP_REFUSALS: Final[frozenset[str]] = frozenset(
    {
        EpisodeReason.NO_SUGGESTION,
        EpisodeReason.EPISODE_NOT_AIRED,
        EpisodeReason.SOURCE_FAILED,
        EpisodeReason.ACQUISITION_UNAVAILABLE,
        ErrorCode.TORRENT_SOURCE_FAILED,
    }
)
"""Batch refusals that describe only one past release lookup, so episode states never show them."""

_ADMISSION_RESULTS: Final[frozenset[str]] = frozenset({EpisodeReason.ADMITTED, AdmissionConflict.ADMITTED})
"""Batch results naming an admission, which only the episode's own retained admission record may still state."""

_SUBSCRIPTION_PROVIDERS: Final[tuple[str, ...]] = ("anilist", "anizip", "torrentio")
"""Providers whose cooldown postpones a subscription check instead of counting as a source failure."""

_SUBSCRIPTION_REFUSALS: Final[Mapping[str, str]] = {
    "subscription_exists": "This season is already subscribed",
    "subscription_limit": "The subscription limit is reached",
    "subscription_not_airing": "This entry has no future episodes",
    "subscription_cut_unknown": "The episodes aired so far are unknown",
    "subscription_catalog_saved": "AniList does not answer and its saved data cannot start a subscription",
    "source_failed": "The catalogue could not be read",
    "acquisition_unavailable": "No acquisition service is configured",
    "target_not_waiting": "This episode no longer waits for Polish subtitles",
}
"""Messages of subscription refusals, keyed by the reason clients translate."""

_NOT_PLANNABLE: Final[str] = "The sources cannot be planned into an executable run"
"""Reason returned when planning fails or the plan carries a blocking problem."""

_MUTATING_KINDS: Final[frozenset[str]] = frozenset(
    {
        "deletion_undo",
        "deletion_start",
        "deletion_retry",
        "set_auto",
        "recipe_update",
        "set_directory_auto",
        "reserve",
        "release",
        "start",
        "cancel",
        "shutdown",
        "subscription_pause",
        "subscription_resume",
        "subscription_remove",
        "subscription_restore",
        "subscription_add",
        "subscription_check",
        "download",
        "reacquire",
        "transfer",
        "episode_file_choose",
    }
)
"""Commands whose outcome is recorded, so repeating an identifier repeats no effect."""

_SLOW_KINDS: Final[frozenset[str]] = frozenset(
    {
        "episode_files",
        "episode_file_choose",
        "deletion_undo",
        "library_file_open",
        "discover",
        "register_external",
        "preview",
        "resume_preview",
        "acquisition",
        "download",
        "reacquire",
        "retry_prepare",
        "library_refresh",
        "library_open",
        "deletion_preview",
        "deletion_validate",
        "deletion_start",
        "deletion_retry",
        "subscription_add",
    }
)
"""Commands performed on the pool, because they scan the library or reach the network."""

_INSTANCE_CHECKED_KINDS: Final[frozenset[str]] = frozenset({"start", "reserve", "release", "cancel"})
"""Commands a client may only send to the instance it last read the state from."""

_EPISODE_READS: Final[frozenset[str]] = frozenset({"franchise", "episodes", "offer"})
"""Acquisition reads budgeted to the AniList schedule pagination instead of the release search limit."""

_ACTIVE_STATES: Final[frozenset[RequestState]] = frozenset(
    {RequestState.ACCEPTED, RequestState.RUNNING, RequestState.PAUSED}
)
"""Request states that still own their groups."""

_RESULT_STATES: Final[Mapping[GroupStatus, RequestState]] = {
    GroupStatus.SUCCEEDED: RequestState.SUCCEEDED,
    GroupStatus.PARTIAL: RequestState.PARTIAL,
    GroupStatus.FAILED: RequestState.FAILED,
    GroupStatus.CANCELLED: RequestState.CANCELLED,
}
"""Terminal group outcome mapped onto the state one request is recorded with."""

_WORST_FIRST: Final[tuple[RequestState, ...]] = (
    RequestState.CANCELLED,
    RequestState.FAILED,
    RequestState.PARTIAL,
)
"""Order deciding the state of a request whose groups ended differently."""

type Clock = Callable[[], datetime]
"""Source of the moment a command or a record was accepted."""

type Broadcast = Callable[[Mapping[str, object], bool], None]
"""Hands one event and its terminality to every subscriber of the control channel."""


class _ShutdownReason(StrEnum):
    """Source of the request that ends the resident, named in its shutdown log entry."""

    CONTROL = "control"
    TRAY = "tray"
    SIGNAL = "signal"
    INTERRUPT = "interrupt"


class _ActionRecord(Enum):
    """Outcome of the write that must precede handing one transfer action to the client."""

    SENT = auto()
    SUPERSEDED = auto()
    UNSAVED = auto()


@dataclass(slots=True)
class _OfferSession:
    """Retain every selectable revision until this catalogue interaction closes."""

    offer_id: str
    key: EpisodeKey
    previous: str | None
    conflict: tuple[str, ...]
    revisions: dict[int, EpisodeOfferView] = field(default_factory=dict)
    target: Mapping[str, object] = field(default_factory=dict)
    final: bool = False
    failed: str | None = None
    closed: bool = False


@dataclass(frozen=True, slots=True)
class _Preview:
    """One planned answer a client may turn into a request while its sources hold."""

    preview_id: str
    client_id: str
    plan: ExecutionPlan
    groups: tuple[InspectedSourceGroup, ...]
    fingerprints: Mapping[str, SourceFingerprint]
    products: frozenset[ProductKind]
    origin: RequestOrigin
    source_selection: SourceSelection
    session_id: str | None
    rebuild: RebuildRequest | None
    shape: tuple[object, ...]
    """Settings that shaped the graph, read before it was planned."""
    automatic: bool = False
    file_version: int = 0
    resume_run_id: str | None = None
    recovering: bool = False
    retry: bool = True
    recipe: RecipePreferences = field(default_factory=RecipePreferences)
    fresh: ExecutionPlan | None = None
    """Plan of a resumed run under the current settings, rebased onto its checkpoint again at admission."""
    interruptions: int = 0
    idle: frozenset[str] = frozenset()
    """Finished groups of a resumed run that stay in its request but not in the plan handed to the coordinator."""


@dataclass(frozen=True, slots=True)
class _ResumeScope:
    """How the groups of one stopped run divide before it continues."""

    groups: tuple[InspectedSourceGroup, ...]
    unfinished: frozenset[str]
    idle: frozenset[str]
    """Finished groups that are gone, busy or taken over by a newer request."""
    left: frozenset[str]
    """Unfinished groups that are gone, changed or taken over by a newer request."""
    changed: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Silence:
    """First and last failed client read of one unbroken outage."""

    since: datetime
    seen: datetime


type _Planned = tuple[ExecutionPlan, tuple[InspectedSourceGroup, ...], RebuildRequest | None, ExecutionPlan | None]
"""Previewed plan, its groups, its rebuild and, for a resumed run, the fresh plan it was rebased from."""


@dataclass(slots=True)
class _Command:
    """One command waiting for the owner thread, and the answer it will carry back."""

    request: ControlRequest
    done: threading.Event
    response: ControlResponse | None = None

    def answer(self, response: ControlResponse) -> None:
        """Publish the outcome to the connection thread that is waiting for it."""
        self.response = response
        self.done.set()


@dataclass(frozen=True, slots=True)
class _Completion:
    """One finished request the owner thread has to record."""

    request_id: str
    result: RunResult | None


@dataclass(frozen=True, slots=True)
class _Disconnected:
    session_id: str


@dataclass(frozen=True, slots=True)
class _ShutdownRequested:
    reason: _ShutdownReason


@dataclass(frozen=True, slots=True)
class _FilesChanged:
    pass


@dataclass(frozen=True, slots=True)
class _Inspected:
    workspace: InspectedWorkspace | None
    journals: tuple[tuple[ProcessingRequest, RunJournal], ...] = ()
    outage: NotificationKey = _LIBRARY_OUTAGE


@dataclass(frozen=True, slots=True)
class _SubscriptionRead:
    checked_at: datetime
    read: ListingRead | None
    offers: tuple[tuple[int, SubscriptionSearch], ...] = ()
    failure: tuple[str, datetime | None] | None = None
    failed_number: int | None = None
    errored: tuple[int, ...] = ()
    searched: tuple[tuple[int, PolishSkip | None], ...] = ()
    tried: tuple[tuple[int, PolishSkip | None], ...] = ()


@dataclass(frozen=True, slots=True)
class _Decided:
    decision: ChoiceDecision
    offer: EpisodeOffer
    polish_buffer_min: int | None = None


@dataclass(frozen=True, slots=True)
class _Escalation:
    number: int
    key: NotificationKey
    message: str


@dataclass(frozen=True, slots=True)
class _EpisodeIndex:
    episodes: Mapping[tuple[int, int], tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...]]
    admissions: Mapping[str, tuple[AcquisitionConfirmation, EpisodeAssignment]]
    complete: frozenset[str]
    legacy: Mapping[int, tuple[LegacyOrder, ...]]
    cancelled: frozenset[tuple[int, int]]


@dataclass(frozen=True, slots=True)
class _DiskInventory:
    ready: frozenset[str]


class _Resumability(Enum):
    """What the saved checkpoint of one finished request proves about resuming it."""

    RESUMABLE = auto()
    DEAD = auto()
    UNKNOWN = auto()


@dataclass(frozen=True, slots=True)
class _NotificationTarget:
    set_id: str
    product: ProductConfirmation
    identity: LibraryFileIdentity
    attempt: tuple[str, int]


class AutomationOwner:
    """Owns the watch state, admits requests and answers every control command."""

    def __init__(  # noqa: PLR0913,PLR0915 - explicit owner state and composition dependencies
        self,
        service: AppService,
        store: WatchStateStore,
        *,
        instance_id: str,
        clock: Clock = lambda: datetime.now(UTC),
        broadcast: Broadcast | None = None,
        open_panel: Callable[[], None] | None = None,
        open_result: Callable[[Path], None] | None = None,
        ready_store: ReadyStore | None = None,
        scan_interval_s: float = SCAN_INTERVAL_S,
        recycler: Callable[[], AbstractContextManager[RecycleStep]] | None = None,
        restorer: Callable[[], AbstractContextManager[RestoreStep]] | None = None,
        subscription_shadow: bool = False,
        media_probe: MediaProbe | None = None,
        cover_directory: Path | None = None,
        mal_list: MalList | None = None,
    ) -> None:
        """Load the persisted state and prepare the owner thread and its pool."""
        self._service: AppService = service
        self._mal_list: MalList | None = mal_list
        self._list_commands: ListCommands | None = None if mal_list is None else ListCommands(mal_list)
        self._cover_directory: Path | None = cover_directory
        self._admits: bool = not subscription_shadow
        self._media_probe: MediaProbe | None = media_probe
        self._check_retries: dict[str, float] = {}
        self._checking: set[str] = set()
        self._unnamed: dict[str, float] = {}
        self._batches: tuple[tuple[CommandReceipt, ...], Mapping[EpisodeKey, str]] | None = None
        self._subscriptions_at: float | None = None
        self._subscription_checks: set[str] = set()
        self._subscription_requests: set[str] = set()
        self._subscription_retries: dict[str, tuple[int, datetime]] = {}
        self._subscriptions_revision: int = 0
        self._store: WatchStateStore = store
        self._instance_id: str = instance_id
        self._clock: Clock = clock
        self._scan_interval_s: float = scan_interval_s
        self._broadcast: Broadcast | None = broadcast
        self._open_panel: Callable[[], None] | None = open_panel
        self._open_result: Callable[[Path], None] | None = open_result
        self._notification_targets: dict[str, _NotificationTarget | None] = {}
        self._notification_problem: str | None = None
        self._pending_panel_open: dict[str, object] | None = None
        self._pending_notification_target: _NotificationTarget | None = None
        self._panels: set[str] = set()
        self._panel_opening_at: float = 0.0
        loaded: WatchState = store.load()
        self._started_at: datetime = clock()
        last: tuple[OwnerAction | None, ...] = tuple(
            latest_action(loaded, processing=processing, since=datetime.min.replace(tzinfo=UTC), kept=None)
            for processing in (False, True)
        )
        self._kept_batch: str | None = None if last[1] is None else last[1].batch
        self._adopted_deletions: set[str] = {
            item.operation_id for action in last if action is not None for item in action.deletions
        }
        self._state: WatchState = retain_deletions(loaded, instance_id, frozenset(self._adopted_deletions))
        self._restart_requests: tuple[ProcessingRequest, ...] = self._state.requests
        self._run_groups: dict[str, tuple[InspectedSourceGroup, ...]] = {}
        self._ready_store: ReadyStore | None = ready_store
        self._recycler: Callable[[], AbstractContextManager[RecycleStep]] | None = recycler
        self._restorer: Callable[[], AbstractContextManager[RestoreStep]] | None = restorer
        self._restoring: set[str] = set()
        self._deleting: dict[str, str] = {}
        self._deletion_retries: dict[str, int] = {}
        self._deletion_scopes: dict[str, frozenset[Path]] = {}
        self._deletion_dirty: dict[str, set[Path]] = {}
        self._deletion_stops: dict[str, DeletionStop] = {}
        self._recycling: set[str] = set()
        self._left_files: list[str] = []
        self._ready_moves: dict[str, ReadyMove] = {
            move.group_id: move for move in (() if ready_store is None else ready_store.pending())
        }
        self._ready_inflight: set[str] = set()
        self._ready_problems: dict[str, str] = {}
        self._ready_attempts: dict[str, int] = {}
        self._ready_exhausted: dict[str, float] = {}
        self._ready_retry_at: float | None = None
        self._ready_parked: set[str] = set()
        self._completion_parked: set[str] = set()
        self._recovery_started: bool = False
        self._recovering: bool = False
        relocating: frozenset[str] = frozenset(
            group for move in self._ready_moves.values() for group in (move.group_id, move.destination_group_id)
        )
        retained: tuple[str, ...] = tuple(
            item.request_id
            for item in self._state.requests
            if item.state in _ACTIVE_STATES
            or relocating.intersection(item.group_ids)
            or self._resumable_run(item) is not _Resumability.DEAD
        )
        service.retain_runs(retained)
        try:
            removed: tuple[Path, ...] = cleanup_orphaned_tmp(service.workspace_root, active_run_ids=retained)
        except OSError as problem:
            logger.warning("Abandoned run staging cleanup failed", error_class=type(problem).__name__)
        else:
            logger.info("Abandoned run staging cleaned", removed=len(removed), retained=len(retained))
        self._queue: SimpleQueue[
            _Command
            | _Completion
            | _Disconnected
            | _ShutdownRequested
            | _FilesChanged
            | _Inspected
            | Callable[[], None]
        ] = SimpleQueue()
        self._pool: ThreadPoolExecutor = ThreadPoolExecutor(
            max_workers=IO_WORKERS,
            thread_name_prefix=IO_THREAD_PREFIX,
        )
        self._deletion_pool: ThreadPoolExecutor = ThreadPoolExecutor(
            max_workers=DELETION_WORKERS,
            thread_name_prefix=IO_THREAD_PREFIX,
        )
        self._recycle_pool: ThreadPoolExecutor = ThreadPoolExecutor(
            max_workers=RECYCLE_WORKERS,
            thread_name_prefix=IO_THREAD_PREFIX,
        )
        self._previews: dict[str, _Preview] = {}
        self._previews_lock: threading.Lock = threading.Lock()
        self._source_checks: dict[str, EventCancellationToken] = {}
        self._catalog_reads: dict[str, EventCancellationToken] = {}
        self._episode_offers: dict[str, _OfferSession] = {}
        self._closed_sessions: set[str] = set()
        self._sessions: set[str] = set()
        self._client_sessions: dict[str, str] = {}
        self._pending: dict[str, frozenset[ProductKind]] = {}
        self._run_results: dict[str, RunResult] = {}
        self._inspected_journals: dict[str, tuple[ProcessingRequest, RunJournal]] = {}
        self._completed_groups: dict[tuple[str, int, int, RequestState], frozenset[str]] = {}
        self._stopped_tasks: dict[tuple[str, int, int, RequestState], Mapping[str, PlanTask]] = {}
        self._progress_lock: threading.Lock = threading.Lock()
        self._run_views: dict[str, RunProgressSnapshot] = {}
        self._run_events: dict[str, dict[tuple[str, str | None, str | None], RunEvent]] = {}
        self._failure_codes: dict[str, dict[str, str]] = {}
        self._run_products: dict[str, dict[str, Artifact]] = {}
        self._shutting_down: bool = False
        self._serving: bool = False
        self._active_io: int = 0
        self._recognizing: int = 0
        self._transfers: TransferInspector | None = (
            TransferInspector(service.acquisition, service.workspace_root) if service.acquisition is not None else None
        )
        self._transfers_at: float | None = None
        self._send_misses: dict[str, tuple[int, float]] = {}
        self._step_retries: StepRetries = StepRetries()
        self._own_starts: dict[str, float] = {}
        self._wanted_restores: dict[str, tuple[int, int]] = {}
        self._unverified: frozenset[str] = frozenset()
        self._transfers_inspecting: bool = False
        self._transfer_release_lock: threading.Lock = threading.Lock()
        self._completion_attempts: dict[str, int] = {}
        self._completion_done: set[str] = {
            item.operation_id
            for item in self._state.acquisitions
            if item.state is AcquisitionState.COMPLETE and (not item.selective or item.cleaned)
        }
        self._completion_inflight: bool = False
        self._action_attempts: dict[str, tuple[str, int]] = {}
        self._transfers_problem: str | None = None
        self._transfers_failure: tuple[str, str] | None = None
        self._client_silence: _Silence | None = None
        self._transfers_delay: float = TRANSFER_CHECK_INTERVAL_S
        self._subscriptions_problem: str | None = None
        self._catalog_outage: CatalogOutage = CatalogOutage()
        self._files_lock: threading.Lock = threading.Lock()
        self._changed_paths: set[Path] = set()
        self._reconcile: bool = False
        self._files_queued: bool = False
        self._inspecting: bool = False
        self._inspection_at: float | None = None
        self._inspection_failures: int = 0
        self._library: InspectedWorkspace | None = None
        self._discovered: tuple[InspectedWorkspace, dict[str, WorkflowTarget], EncodedWorkspace] | None = None
        self._subtitles_missing: frozenset[str] = frozenset()
        self._unsubtitled: Mapping[NotificationKey, str] = {}
        self._unsubtitled_at: float | None = None
        self._held_runs: set[str] = set()
        self._work_retry_at: float | None = None
        self._probe_retries: StepRetries = StepRetries()
        self._probes_due: dict[Path, float] = {}
        self._probes_spent: set[str] = set()
        self._ready_library: tuple[LibrarySet, ...] = ()
        self._ready_groups: tuple[SourceGroup, ...] = ()
        self._series: dict[int, LibrarySeries] = {}
        self._series_requested: set[int] = set()
        self._series_retry_at: float | None = None
        self._recognized: dict[tuple[str, int], int | None] = load_recognized(store.recognition_path())
        self._recognition_requested: set[tuple[str, int]] = set(self._recognized)
        self._recognition_retry_s: float = RECOGNITION_RETRY_S
        self._recognition_retry_at: float | None = None
        self._unsaved: dict[str, Callable[[], object]] = {}
        self._unsaved_at: float | None = None
        self._unsaved_rounds: int = 0
        self._stopping: threading.Event = threading.Event()
        self._covers: set[int] = set()
        self._covers_requested: set[int] = set()
        self._cover_urls: dict[int, str] = {}
        self._covers_pruned: bool = False
        self._pruning_covers: bool = False
        self._deletion_previews: dict[str, tuple[DeletionPreview, str | None, int]] = {}
        self._ledger: WatchLedger = WatchLedger()
        self._settle_at: float | None = None
        self._watch_mode: str = "inactive"
        self._fresh_sources: set[Path] = set()
        self._file_version: int = 0
        self._group_versions: dict[str, int] = {}
        self._reconciled_version: int = 0
        self._replaced_version: int = 0
        self._history: HistoryJournal = HistoryJournal(store.history_path())
        if self._state.reservations:
            self._state = replace(self._state, reservations=())
            self._save(self._state)

    def files_changed(self, change: DirectoryChange) -> None:
        """Coalesce filesystem changes into one bounded owner notification."""
        if change.reason == "resume" and self._transfers is not None:
            self._transfers.reset_clock()
        paths: set[Path] = {path for path in change.paths if self._watched_path(path)}
        paths.difference_update(
            set(change.modified_paths) & {self._service.workspace_root, self._service.workspace_root / READY_DIRECTORY}
        )
        if not paths and not change.reconcile:
            return
        self._invalidate_changed_inputs(paths, frozenset(change.modified_paths), reconcile=change.reconcile)
        with self._files_lock:
            if change.reason not in {"transfer_complete", "resume"}:
                self._watch_mode = "polling" if change.reason == "polling_fallback" else "native"
            self._changed_paths.update(paths)
            self._fresh_sources.update(path for path in paths if not is_derived_product(path))
            self._reconcile |= change.reconcile or len(self._changed_paths) > _MAX_CHANGED_PATHS
            if self._reconcile:
                self._changed_paths.clear()
        self._queue_inspection()

    def _queue_inspection(self) -> None:
        with self._files_lock:
            if self._files_queued or (not self._changed_paths and not self._reconcile):
                return
            self._files_queued = True
        self._queue.put(_FilesChanged())

    def _invalidate_changed_inputs(self, paths: set[Path], modified: frozenset[Path], *, reconcile: bool) -> None:
        with self._previews_lock:
            self._file_version += 1
            for operation_id, scope in self._deletion_scopes.items():
                self._deletion_dirty[operation_id].update(changed_files(scope, paths, modified))
            if paths.intersection({self._service.workspace_root, self._service.workspace_root / READY_DIRECTORY}):
                self._replaced_version = self._file_version
            if reconcile or self._replaced_version == self._file_version:
                self._reconciled_version = self._file_version
            for path in paths:
                relative: Path = path.parent.relative_to(self._service.workspace_root)
                candidate: ArtifactName | None = classify_artifact(path, resolve_route(relative))
                if candidate is not None:
                    self._group_versions[create_group_id(relative, candidate.stem)] = self._file_version
                    continue
                if path in modified:
                    continue
                affected: set[str] = {
                    group.group_id
                    for preview in self._previews.values()
                    for group in preview.groups
                    if group.source.directory.is_relative_to(path)
                }
                self._group_versions.update(dict.fromkeys(affected, self._file_version))

    def _acquisition_groups(self, acquisition: AcquisitionConfirmation) -> list[str]:
        groups: set[str] = {row.group_id for row in acquisition.assignments if row.group_id is not None}
        for name in sorted(assigned_files(acquisition)):
            relative: Path = (Path(acquisition.directory) / name).parent
            candidate: ArtifactName | None = classify_artifact(Path(name), resolve_route(relative))
            if candidate is not None:
                groups.add(create_group_id(relative, candidate.stem))
        return sorted(groups)

    def _watched_path(self, path: Path) -> bool:
        if not path.is_relative_to(self._service.workspace_root):
            return False
        parts: tuple[str, ...] = path.relative_to(self._service.workspace_root).parts
        return not any(part.startswith(".") for part in parts) and (not parts or parts[0].casefold() != TMP_DIRECTORY)

    @property
    def instance_id(self) -> str:
        """Identity every client must name on a command that owns a group."""
        return self._instance_id

    @property
    def state(self) -> WatchState:
        """The automation state as it was last persisted."""
        return self._state

    def attach_broadcast(self, broadcast: Broadcast) -> None:
        """Publish run events and state changes through *broadcast*."""
        self._broadcast = broadcast

    def handle(self, request: ControlRequest) -> ControlResponse:
        """Queue one command for the owner thread and wait for its answer; the MAL list answers its own commands."""
        if self._list_commands is not None and request.kind.startswith(LIST_PREFIX):
            return self._list_commands.handle(request)
        command = _Command(request=request, done=threading.Event())
        self._queue.put(command)
        if not command.done.wait(COMMAND_TIMEOUT_S):
            logger.warning("A control command was not answered in time", command_kind=request.kind)
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _NO_ANSWER)
        answered: ControlResponse | None = command.response
        return answered if answered is not None else ControlResponse.refused(ControlErrorCode.INTERNAL, _NO_ANSWER)

    def request_shutdown(self) -> None:
        """Stop admitting work on a termination signal and end once the interrupted requests are paused."""
        self._queue.put(_ShutdownRequested(_ShutdownReason.SIGNAL))

    def disconnect(self, session_id: str) -> None:
        """Release the editing state owned by a closed control connection."""
        self._queue.put(_Disconnected(session_id))

    def tray_action(self, action: str) -> None:
        """Queue a desktop action without blocking the Windows message thread."""
        self._queue.put(lambda: self._tray_action(action))

    def _tray_action(self, action: str) -> None:
        if action.startswith("notification:"):
            self._open_notification(action.removeprefix("notification:"))
            return
        if action == "open":
            self._pending_notification_target = None
            if self._notification_problem is not None:
                self._notification_problem = None
                self._publish_state()
            self._show_panel()
            return
        if action not in {"pause", "resume", "shutdown"}:
            return
        command_id: str = f"tray-{token_hex(_ID_BYTES)}"
        if action == "shutdown":
            self._shutdown(ControlRequest(command_id=command_id, kind="shutdown", payload={}), _ShutdownReason.TRAY)
            return
        self._perform(ControlRequest(command_id=command_id, kind="set_auto", payload={"enabled": action == "resume"}))

    def _show_panel(self, navigation: dict[str, object] | None = None) -> None:
        payload: dict[str, object] = navigation or {}
        if self._panels:
            self._publish({"event": "panel_open", "payload": payload}, terminal=False)
            return
        self._pending_panel_open = payload
        if self._open_panel is not None and time.monotonic() - self._panel_opening_at > _PANEL_START_GRACE_S:
            self._panel_opening_at = time.monotonic()
            self._open_panel()

    def _take_panel_navigation(self) -> dict[str, object] | None:
        navigation: dict[str, object] | None = self._pending_panel_open
        target: _NotificationTarget | None = self._pending_notification_target
        self._pending_panel_open = None
        self._pending_notification_target = None
        if navigation is not None and target is not None and not self._notification_current(target):
            return {"tab": "library", "notification_problem": _UNAVAILABLE_NOTIFICATION}
        return navigation

    def serve(self) -> None:
        """Run the owner loop until a shutdown drains every active request."""
        threading.current_thread().name = OWNER_THREAD_NAME
        self._serving = True
        self._history.events(self._clock())
        self._record_history(WatchState(), recovering=True)
        self._restore_provider_locks()
        self._finish_pending_commands()
        self._schedule_subscriptions()
        self._report_preflight()
        self._service.set_background_admission(self._state.policy.auto_enabled)
        self._recheck_selections()
        self._prepare_transfers()
        self._schedule_transfers()
        self._retry_ready()
        self._request_covers(listing=True)
        self._start_mal_list()
        try:
            self._loop()
        finally:
            self._serving = False
            if self._mal_list is not None:
                self._mal_list.close()
            for pool in (self._pool, self._deletion_pool, self._recycle_pool):
                pool.shutdown(wait=True)

    def _start_mal_list(self) -> None:
        if self._mal_list is None:
            return
        self._mal_list.follow(local_entries(self._state, self._series))
        self._mal_list.start(
            publish=lambda revision: self._publish(
                {"event": "list_changed", "payload": {"revision": revision}}, terminal=False
            ),
            notify=lambda title, message: self._queue.put(partial(self._publish_notification, title, message, None)),
        )

    def _report_preflight(self) -> None:
        findings: tuple[PreflightFinding, ...] = preflight(self._state)
        if not findings:
            return
        logger.info(
            "Automation preflight",
            findings=tuple(sorted({finding.kind.value for finding in findings})),
        )

    def _prepare_transfers(self) -> None:
        if self._service.acquisition is None:
            return
        self._active_io += 1
        self._pool.submit(self._prepare_client)

    def _prepare_client(self) -> None:
        problem: str | None = None
        try:
            acquisition: AcquisitionService | None = self._service.acquisition
            if acquisition is not None:
                acquisition.prepare_client()
                self._recover_acquisition_confirmations(acquisition)
        except (AniShiftError, OSError, ValueError) as error:
            problem = sanitize_event_message(str(error))
            logger.warning("The private torrent client was not prepared", error_class=type(error).__name__)
        finally:
            self._queue.put(lambda: self._prepared_client(problem))

    def _recover_acquisition_confirmations(self, acquisition: AcquisitionService) -> None:
        scope: frozenset[str] = self._on_owner(
            lambda: frozenset(
                item.operation_id
                for item in self._state.acquisitions
                if item.state in {AcquisitionState.PENDING_SEND, AcquisitionState.UNCERTAIN} and self._working(item)
            )
        )
        if not scope:
            return
        with acquisition.requests("recovery"):
            present: frozenset[str] = acquisition.queued_hashes()
            missing: frozenset[str] = self._on_owner(
                lambda: frozenset(
                    item.info_hash
                    for item in self._state.acquisitions
                    if item.operation_id in scope
                    and item.state is AcquisitionState.UNCERTAIN
                    and item.selective
                    and item.client_confirmed
                    and item.info_hash not in present
                )
            )
            removed: frozenset[str] = acquisition.finalizable_hashes(missing) - acquisition.released_hashes(missing)
        self._on_owner(lambda: self._reconcile_acquisitions(present, removed=removed, scope=scope))

    def _prepared_client(self, problem: str | None) -> None:
        self._active_io -= 1
        if problem is not None:
            self._transfers_problem = problem
        if problem is None:
            self._finalize_transfers()
        self._publish_state()

    def _loop(self) -> None:
        while True:
            try:
                deadlines: tuple[float, ...] = tuple(
                    deadline
                    for deadline in (
                        self._settle_at,
                        self._transfers_at,
                        self._inspection_at,
                        self._subscriptions_at,
                        self._ready_retry_at,
                        self._recognition_retry_at,
                        self._series_retry_at,
                        self._unsaved_at,
                        self._work_retry_at,
                        self._unsubtitled_at,
                        min(self._probes_due.values(), default=None),
                    )
                    if deadline is not None
                )
                timeout: float | None = max(0.0, min(deadlines) - time.monotonic()) if deadlines else None
                item = self._queue.get(timeout=timeout)
            except Empty:
                self._inspect_changes()
                self._refresh_automatic()
                self._poll_transfers()
                self._poll_subscriptions()
                self._poll_ready()
                self._poll_recognition()
                self._poll_series()
                self._poll_unsaved()
                self._poll_probes()
                self._poll_unsubtitled()
                self._poll_work_retries()
                continue
            except KeyboardInterrupt:
                item = _ShutdownRequested(_ShutdownReason.INTERRUPT)
            if isinstance(item, _ShutdownRequested):
                self._begin_shutdown(item.reason)
            elif isinstance(item, _Completion):
                self._record_completion(item)
                self._refresh_automatic()
            elif isinstance(item, _Disconnected):
                self._release_session(item.session_id)
                self._refresh_automatic()
            elif isinstance(item, _FilesChanged):
                self._inspection_at = None
                self._inspect_changes()
            elif callable(item):
                item()
            elif isinstance(item, _Inspected):
                self._record_inspection(item.workspace, item.journals, item.outage)
            else:
                self._dispatch(item)
            self._poll_transfers()
            self._poll_subscriptions()
            self._poll_ready()
            self._poll_recognition()
            self._poll_series()
            self._poll_unsaved()
            self._poll_probes()
            self._poll_unsubtitled()
            self._poll_work_retries()
            if self._drained():
                return

    def _drained(self) -> bool:
        if not self._shutting_down:
            return False
        return (
            not self._pending
            and not self._service.active_run_ids()
            and not self._inspecting
            and not self._active_io
            and not self._recognizing
        )

    def _record_inspection(
        self,
        workspace: InspectedWorkspace | None,
        journals: tuple[tuple[ProcessingRequest, RunJournal], ...] = (),
        outage: NotificationKey = _LIBRARY_OUTAGE,
    ) -> None:
        self._inspecting = False
        self._inspected_journals = {
            request.request_id: (request, journal) for request, journal in journals if request in self._state.requests
        }
        if workspace is None:
            self._retry_inspection(outage)
        else:
            self._settle_inspection()
        if workspace is not None:
            self._library = workspace
            self._report_missing_subtitles(workspace)
            self._retry_unread(workspace)
            self._project_ready(tuple(group.source for group in workspace.groups))
            with self._files_lock:
                self._fresh_sources.intersection_update(
                    artifact.path for group in workspace.groups for artifact in group.artifacts
                )
                self._changed_paths.update(workspace.pending_paths)
            if not self._recovery_started:
                self._recovery_started = True
                self._recovering = True
                self._active_io += 1
                self._pool.submit(self._restore_runs, self._restart_requests)
            self._restore_paused()
            self._refresh_automatic()
            self._publish_state()
            if workspace.pending_paths and (
                self._state.policy.auto_enabled or any(item.manual for item in self._state.acquisitions)
            ):
                self._inspection_at = time.monotonic() + self._scan_interval_s
        elif self._library is not None:
            self._retry_unread(self._library)
        self._inspect_changes()

    def _report_missing_subtitles(self, workspace: InspectedWorkspace) -> None:
        """Log once each video group that waits because it has no subtitles at all."""
        missing: frozenset[str] = frozenset(
            group.group_id
            for group in workspace.groups
            if resolve_readiness(group).reason
            in {ReadinessReason.SUBTITLE_SOURCE_MISSING, ReadinessReason.SIDECAR_MISSING}
        )
        for group_id in sorted(missing - self._subtitles_missing):
            logger.warning(
                "A video has no subtitles and waits; add an .ass or .srt file with the same name beside it",
                group_id=group_id,
            )
        self._subtitles_missing = missing

    def _await_subtitles(self, eligible: Sequence[InspectedSourceGroup], preset: AutoPreset) -> None:
        """Give every new video that still misses a product time to get its subtitles before the owner is told."""
        present: frozenset[ArtifactState] = frozenset({ArtifactState.READY, ArtifactState.CANDIDATE})
        found: dict[NotificationKey, str] = {
            _source_key(group, _NO_SUBTITLES): _source_name(group)
            for group in eligible
            if group.group_id in self._subtitles_missing and misses_product(group, preset, self._state.recipes, present)
        }
        waiting: dict[NotificationKey, str] = {
            key: name for key, name in found.items() if key not in self._state.notified
        }
        if waiting.keys() - self._unsubtitled.keys():
            self._unsubtitled_at = time.monotonic() + SUBTITLE_NOTICE_S
        self._unsubtitled = waiting

    def _poll_unsubtitled(self) -> None:
        """Tell the owner once about all the videos that got no subtitles in time."""
        if self._shutting_down:
            self._unsubtitled_at = None
        if self._unsubtitled_at is None or self._unsubtitled_at > time.monotonic():
            return
        if self._library is not None and self._library.pending_paths:
            self._unsubtitled_at = time.monotonic() + SUBTITLE_NOTICE_S
            return
        self._unsubtitled_at = None
        found: Mapping[NotificationKey, str] = self._unsubtitled
        if not found:
            return
        if not self._save(replace(self._state, notified=self._state.notified | found.keys())):
            self._unsubtitled_at = time.monotonic() + SUBTITLE_NOTICE_S
            return
        self._unsubtitled = {}
        logger.warning("Videos without subtitles were reported", videos=len(found))
        message: str = (
            f"{next(iter(found.values()))}: brak napisów tekstowych, dołóż plik .ass albo .srt o tej samej nazwie"
            if len(found) == 1
            else f"{len(found)} {plural(len(found), 'film', 'filmy', 'filmów')} bez napisów tekstowych, "
            "dołóż do każdego plik .ass albo .srt o tej samej nazwie"
        )
        self._publish_notification(_ATTENTION_TITLE, sanitize_event_message(message) or "Materiał", None)

    def _retry_unread(self, workspace: InspectedWorkspace) -> None:
        """Probe each unreadable video outside ``ready`` again after a growing wait, then report it once."""
        unread: frozenset[Path] = frozenset(workspace.unread_paths)
        found: dict[Path, InspectedSourceGroup] = {
            artifact.path: group
            for group in workspace.groups
            if not in_ready(group.source.directory, self._service.workspace_root)
            for artifact in group.artifacts
            if artifact.path in unread
        }
        keys: dict[Path, str] = {path: str(path_stamp(path)) for path in found}
        self._probe_retries.retain(keys.values())
        self._probes_spent.intersection_update(keys.values())
        self._probes_due = {path: due for path, due in self._probes_due.items() if path in found}
        for path, key in keys.items():
            if key in self._probes_spent or self._probe_retries.waiting(key):
                continue
            wait: float | None = self._probe_retries.again(key, self._step_delays())
            logger.warning("A video could not be read", group_id=found[path].group_id, retry_in_s=wait)
            if wait is not None:
                self._probes_due[path] = time.monotonic() + wait
                continue
            self._probes_spent.add(key)
            self._report_source(found[path], _UNREADABLE_VIDEO)

    def _poll_probes(self) -> None:
        if self._shutting_down:
            self._probes_due.clear()
        now: float = time.monotonic()
        due: frozenset[Path] = frozenset(path for path, moment in self._probes_due.items() if moment <= now)
        if not due:
            return
        for path in due:
            del self._probes_due[path]
        with self._files_lock:
            self._changed_paths.update(due)
        self._queue_inspection()

    def _report_source(self, group: InspectedSourceGroup, reason: str) -> None:
        """Tell the owner once per source version why Auto cannot take one group."""
        key: NotificationKey = _source_key(group, reason)
        if key in self._state.notified or not self._save(replace(self._state, notified=self._state.notified | {key})):
            return
        logger.warning("Auto cannot take a source", group_id=group.group_id, reason=reason)
        message: str = f"{_source_name(group)}: {_SOURCE_STOPS.get(reason, _SOURCE_REFUSED)}"
        self._publish_notification(_ATTENTION_TITLE, sanitize_event_message(message) or "Materiał", None)

    def _on_owner[T](self, action: Callable[[], T]) -> T:
        future: Future[T] = Future()

        def invoke() -> None:
            try:
                future.set_result(action())
            except Exception as problem:  # noqa: BLE001
                future.set_exception(problem)

        self._queue.put(invoke)
        return future.result()

    def _inspect_changes(self) -> None:
        if self._inspecting or self._shutting_down:
            return
        if not self._state.policy.auto_enabled and not self._files_queued and self._inspection_at is None:
            return
        if self._inspection_at is not None and time.monotonic() < self._inspection_at:
            return
        self._inspection_at = None
        held: frozenset[Path] = self._operation_files()
        with self._files_lock:
            self._files_queued = False
            if not self._changed_paths and not self._reconcile:
                return
            if not self._reconcile and self._changed_paths <= held:
                return
            paths: tuple[Path, ...] | None = None if self._reconcile else tuple(self._changed_paths)
            self._changed_paths.clear()
            self._reconcile = False
        self._inspecting = True
        previous: dict[str, tuple[ProcessingRequest, RunJournal]] = dict(self._inspected_journals)
        self._pool.submit(self._inspect_library, paths, self._state.requests, previous)

    def _operation_files(self) -> frozenset[Path]:
        """Return the files of every set being recycled or restored, whose changes its settlement reports again."""
        return frozenset(
            self._service.workspace_root / name
            for item in self._state.pending_deletions
            if item.operation_id in self._deleting
            for name, _size, _stamp in item.files
        )

    def _inspect_library(
        self,
        paths: tuple[Path, ...] | None,
        requests: tuple[ProcessingRequest, ...],
        previous: Mapping[str, tuple[ProcessingRequest, RunJournal]],
    ) -> None:
        if (
            paths
            and all(
                path.relative_to(self._service.workspace_root).parts[0].casefold() == READY_DIRECTORY
                for path in paths
                if path != self._service.workspace_root
            )
            and self._service.workspace_root not in paths
        ):
            self._inspect_ready_changes(paths)
            return
        workspace: InspectedWorkspace | None = None
        outage: NotificationKey = _LIBRARY_OUTAGE
        journals: list[tuple[ProcessingRequest, RunJournal]] = []
        try:
            found: InspectedWorkspace = self._service.discover(changed_paths=paths)
            latest: dict[str, ProcessingRequest] = {
                group: request for request in requests for group in request.group_ids
            }
            for request in requests:
                if request.state not in {RequestState.SUCCEEDED, RequestState.PARTIAL, RequestState.FAILED}:
                    continue
                if not any(latest[group] == request for group in request.group_ids):
                    continue
                journal: RunJournal | None = self._inspect_journal(request, previous.get(request.request_id))
                if journal is not None:
                    journals.append((request, journal))
            workspace = found
        except Exception as problem:  # noqa: BLE001 - a lost inspection must return its files whatever stopped it
            logger.warning("Library reconciliation failed", error_class=type(problem).__name__)
            if isinstance(problem, (ToolsUnavailableError, BinaryNotFoundError)):
                outage = _TOOLS_OUTAGE
            self._return_changes(paths)
        finally:
            self._queue.put(_Inspected(workspace, tuple(journals), outage))

    def _return_changes(self, paths: tuple[Path, ...] | None) -> None:
        """Keep the files of a failed inspection waiting for the next one."""
        with self._files_lock:
            if paths is None:
                self._reconcile = True
            else:
                self._changed_paths.update(paths)

    def _retry_inspection(self, outage: NotificationKey = _LIBRARY_OUTAGE) -> None:
        """Look at the returned files again after a wait that grows with every failure in a row."""
        delays: tuple[float, ...] = (self._scan_interval_s, *self._step_delays())
        self._inspection_at = time.monotonic() + delays[min(self._inspection_failures, len(delays) - 1)]
        self._inspection_failures += 1
        if self._inspection_failures >= _LIBRARY_OUTAGE_READS:
            self._report_outage(outage)

    def _settle_inspection(self) -> None:
        self._inspection_failures = 0
        self._settle_outage(_LIBRARY_OUTAGE)
        self._settle_outage(_TOOLS_OUTAGE)

    def _look_for_tools(self) -> None:
        """Read the whole library again, because that read installs a missing tool or reports its outage."""
        with self._files_lock:
            self._reconcile = True
        self._queue_inspection()

    def _settle_services(self) -> None:
        """End the outage of every service key and voice the current settings no longer lack."""
        reported: tuple[str, ...] = tuple(code for code, key in _SERVICE_OUTAGES.items() if key in self._state.notified)
        if not reported:
            return
        missing: frozenset[str] = self._service.run_settings().service_problems
        for code in reported:
            if code not in missing:
                self._settle_outage(_SERVICE_OUTAGES[code])

    def _report_outage(self, outage: NotificationKey, covered: frozenset[NotificationKey] = frozenset()) -> None:
        """Tell the owner once about one outage, recording the *covered* episodes its notice speaks for."""
        known: bool = outage in self._state.notified
        keys: frozenset[NotificationKey] = covered | {outage}
        if keys <= self._state.notified:
            return
        if not self._save(replace(self._state, notified=self._state.notified | keys)) or known:
            return
        logger.warning("A lasting outage was reported", outage=outage[0])
        self._publish_notification(_ATTENTION_TITLE, _OUTAGES[outage], None)

    def _settle_outage(self, outage: NotificationKey) -> None:
        """Let the next outage of the same kind be reported again."""
        if outage in self._state.notified:
            self._save(replace(self._state, notified=self._state.notified - {outage}))

    def _inspect_journal(
        self, request: ProcessingRequest, previous: tuple[ProcessingRequest, RunJournal] | None
    ) -> RunJournal | None:
        try:
            if previous is not None and previous[0] == request and previous[1].is_current():
                previous[1].validate_inputs()
                previous[1].validate_outputs()
                return previous[1]
            return RunJournal.load(self._store.run_path(request.request_id))
        except AniShiftError, OSError, ValueError:
            return None

    def _resumable_run(self, request: ProcessingRequest) -> _Resumability:
        if request.state not in {RequestState.FAILED, RequestState.PARTIAL, RequestState.PAUSED}:
            return _Resumability.DEAD
        verdict: _Resumability = self._checkpoint_verdict(request)
        return self._checkpoint_verdict(request) if verdict is _Resumability.DEAD else verdict

    def _checkpoint_verdict(self, request: ProcessingRequest) -> _Resumability:
        path: Path = self._store.run_path(request.request_id)
        try:
            RunJournal.load(path)
        except FileNotFoundError as problem:
            missing: Path = Path(str(problem.filename))
            if missing == path or missing.is_relative_to(self._service.workspace_root):
                return _Resumability.DEAD
            logger.warning("A run checkpoint input is unreachable", request_id=request.request_id)
            return _Resumability.UNKNOWN
        except ExecutionError, ValueError:
            return _Resumability.DEAD
        except (AniShiftError, OSError) as problem:
            logger.warning(
                "A run checkpoint could not be checked",
                request_id=request.request_id,
                error_class=type(problem).__name__,
            )
            return _Resumability.UNKNOWN
        return _Resumability.RESUMABLE

    def _inspect_ready_changes(self, paths: tuple[Path, ...]) -> None:
        groups: tuple[SourceGroup, ...] | None = None
        try:
            groups = self._service.library_inventory(paths)
        except Exception as problem:  # noqa: BLE001 - a lost inspection must return its files whatever stopped it
            logger.warning("Ready inventory reconciliation failed", error_class=type(problem).__name__)
            self._return_changes(paths)
        finally:
            self._queue.put(lambda: self._record_ready_inventory(groups))

    def _record_ready_inventory(self, groups: tuple[SourceGroup, ...] | None) -> None:
        self._inspecting = False
        if groups is None:
            self._retry_inspection()
        else:
            if self._inspection_failures:
                self._inspection_failures = 0
                self._settle_outage(_LIBRARY_OUTAGE)
            self._project_ready(groups)
            self._publish_state()
        self._inspect_changes()

    def _refresh_automatic(self) -> None:
        self._settle_at = None
        if self._recovering or self._inspecting:
            return
        if any(receipt.pending is not None for receipt in self._state.command_receipts):
            return
        workspace: InspectedWorkspace | None = self._library
        if self._shutting_down or workspace is None:
            return
        try:
            self._settle_services()
            if workspace.groups:
                self._admit_library(workspace)
            else:
                self._unsubtitled = {}
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("Automatic library admission failed", error_class=type(problem).__name__)

    def _eligible_groups(self, workspace: InspectedWorkspace, preset: AutoPreset) -> tuple[InspectedSourceGroup, ...]:
        """Return the groups Auto may take by its policy and history, whether or not their sources are complete."""
        succeeded_groups: dict[str, frozenset[str]] = {
            request.request_id: self._succeeded_groups(request)
            for request in self._state.requests
            if request.state in {RequestState.FAILED, RequestState.PARTIAL}
        }
        return tuple(
            group
            for group in workspace.groups
            if group.group_id not in self._relocating_groups() | self._deleting_groups()
            and auto_admissible(
                self._state,
                self._state.policy,
                group.group_id,
                ""
                if group.source.directory == self._service.workspace_root
                else group.source.directory.relative_to(self._service.workspace_root).as_posix(),
                _group_fingerprint(group),
                self._automatic_products(group, preset),
                succeeded_groups=succeeded_groups,
                explicit=self._file_origin(group, downloaded=True) is RequestOrigin.USER,
            )
            and not self._confirmed_absence_completes(group, preset)
        )

    def _admit_library(self, workspace: InspectedWorkspace) -> None:
        preset: AutoPreset = self._service.get_preset(self._service.default_preset_id())
        eligible: tuple[InspectedSourceGroup, ...] = self._eligible_groups(workspace, preset)
        self._await_subtitles(eligible, preset)
        ready: tuple[str, ...] = self._ledger.candidates(
            InspectedWorkspace(eligible, ()),
            preset,
            time.monotonic(),
            recipes=self._state.recipes,
        )
        self._settle_at = self._ledger.next_check_at
        for group in eligible:
            if group.group_id not in ready:
                continue
            known: tuple[ProcessingRequest, ...] = self._state.requests
            try:
                self._start_automatic(group, preset)
            except Exception as problem:  # noqa: BLE001 - one broken group must not stop the owner or the others
                logger.warning(
                    "The automatic start of one group failed",
                    group_id=group.group_id,
                    error_class=type(problem).__name__,
                )
                if self._state.requests == known:
                    self._report_source(group, _START_FAILED)

    def _automatic_products(self, group: InspectedSourceGroup, preset: AutoPreset) -> frozenset[ProductKind]:
        return auto_group_products(group, preset.products, self._state.recipes).requested_products

    def _confirmed_absence_completes(self, group: InspectedSourceGroup, preset: AutoPreset) -> bool:
        request: ProcessingRequest | None = next(
            (item for item in reversed(self._state.requests) if group.group_id in item.group_ids), None
        )
        if request is None or not _accepted_sources(group, request):
            return False
        if request.state not in {RequestState.SUCCEEDED, RequestState.PARTIAL, RequestState.FAILED}:
            return False
        intent: GroupIntent | None = next((item for item in request.intents if item.group_id == group.group_id), None)
        if intent is None or not self._automatic_products(group, preset).issubset(intent.products.requested_products):
            return False
        known: tuple[ProcessingRequest, RunJournal] | None = self._inspected_journals.get(request.request_id)
        if known is None or known[0] != request or not known[1].is_current():
            return False
        journal: RunJournal = known[1]
        verified: frozenset[tuple[ArtifactKind, Path]] = frozenset(
            (artifact.kind, artifact.path)
            for artifact in journal.plan.artifacts
            if artifact.state is ArtifactState.READY and artifact.path is not None
        )
        ready: frozenset[str] = frozenset(
            artifact.kind.value.removeprefix("final_")
            for artifact in group.artifacts
            if artifact.state is ArtifactState.READY
            or (artifact.state is ArtifactState.CANDIDATE and (artifact.kind, artifact.path) in verified)
        )
        missing: frozenset[str] = self._automatic_products(group, preset) - ready
        if missing != {ArtifactKind.DISPLAYED_PL.value} or journal.uncertain_remote_work:
            return False
        return any(
            item.group_id == group.group_id and not item.task_ids and not any(p.is_blocking for p in item.problems)
            for item in journal.plan.groups
        ) and any(
            artifact.group_id == group.group_id and artifact.state is ArtifactState.ABSENT
            for artifact in journal.plan.artifacts
        )

    def _start_automatic(self, group: InspectedSourceGroup, preset: AutoPreset) -> None:
        origin: RequestOrigin | None = self._file_origin(group)
        if origin is None:
            return
        shape: tuple[object, ...] = _graph_shape(self._service.run_settings())
        plan: ExecutionPlan = self._service.plan_auto((group.group_id,), preset, recipes=self._state.recipes)
        if not plan.can_execute:
            self._report_refusal(group, plan)
            return
        if not plan.tasks:
            return
        preview: _Preview = _Preview(
            preview_id=f"preview-{token_hex(_ID_BYTES)}",
            client_id=self._instance_id,
            plan=plan,
            groups=(group,),
            fingerprints={group.group_id: _group_fingerprint(group)},
            products=self._automatic_products(group, preset),
            origin=origin,
            source_selection=SourceSelection.AUTO,
            session_id=None,
            rebuild=None,
            shape=shape,
            automatic=self._file_origin(group, downloaded=True) is not RequestOrigin.USER,
            recipe=self._state.recipes,
        )
        command: ControlRequest = ControlRequest(command_id=f"auto-{token_hex(_ID_BYTES)}", kind="start", payload={})
        response: ControlResponse = self._admit(command, preview, (group.group_id,), self._instance_id)
        if response.ok:
            self._ledger.mark_started((group.group_id,))
            with self._files_lock:
                self._fresh_sources.difference_update(artifact.path for artifact in group.artifacts)

    def _report_refusal(self, group: InspectedSourceGroup, plan: ExecutionPlan) -> None:
        """Report what stops *group* itself, or the missing service keys and voice that stop every group alike."""
        codes: tuple[str, ...] = _blocking_codes(plan)
        own: tuple[str, ...] = tuple(code for code in codes if code not in _SERVICE_OUTAGES)
        if own:
            self._report_source(group, own[0])
            return
        for code in codes:
            self._report_outage(_SERVICE_OUTAGES[code])

    def _file_origin(self, group: InspectedSourceGroup, *, downloaded: bool = False) -> RequestOrigin | None:
        paths: set[Path | None] = {artifact.path for artifact in group.artifacts}
        for acquisition in reversed(self._state.acquisitions):
            for assignment in acquisition.assignments:
                if assignment.group_id is not None and assignment.group_id == group.group_id:
                    return RequestOrigin.USER if acquisition.manual else RequestOrigin.BACKGROUND
                if _ended_by_cancel(acquisition) and not assignment.handed_off and not self._left_copies(acquisition):
                    continue
                publication: EpisodePublication | None = assignment.publication
                if publication is not None and any(
                    self._service.workspace_root / item.name in paths for item in publication.files
                ):
                    complete: bool = publication.handed_off and all(
                        self._service.workspace_root / item.name in paths for item in publication.files
                    )
                    if not complete:
                        return None
                    return RequestOrigin.USER if acquisition.manual else RequestOrigin.BACKGROUND
        for acquisition in reversed(self._state.acquisitions):
            directory: Path = self._service.workspace_root / acquisition.directory
            owned: frozenset[str] = frozenset(name for name in assigned_files(acquisition) if directory / name in paths)
            if not owned:
                continue
            if not owned <= frozenset(acquisition.complete_files):
                return None
            return RequestOrigin.USER if acquisition.manual else RequestOrigin.BACKGROUND
        with self._files_lock:
            return (
                RequestOrigin.USER
                if not downloaded and self._fresh_sources.intersection(paths)
                else RequestOrigin.BACKGROUND
            )

    def _dispatch(self, command: _Command) -> None:  # noqa: PLR0911
        request: ControlRequest = command.request
        if request.kind not in {"status", "shutdown"} and not self._finish_pending_commands():
            command.answer(ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED))
            return
        unbound: ControlResponse | None = self._bind_session(request)
        if unbound is not None:
            command.answer(unbound)
            return
        if request.kind in {"episode_download", "episode_choose"}:
            self._answer(command)
            return
        receipt: CommandReceipt | None = self._receipt(request)
        if receipt is not None:
            if request.kind == "episode_file_choose" and receipt.outcome.get("selection") != _episode_command_signature(
                request
            ):
                command.answer(
                    ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
                )
                return
            if request.kind == "shutdown":
                self._begin_shutdown(_ShutdownReason.CONTROL, request.command_id)
            command.answer(ControlResponse.succeeded(dict(receipt.outcome)))
            return
        if request.kind in _INSTANCE_CHECKED_KINDS and request.instance_id not in {None, self._instance_id}:
            command.answer(ControlResponse.refused(ControlErrorCode.STALE_INSTANCE, _STALE_INSTANCE))
            return
        if request.kind in _SLOW_KINDS:
            if self._shutting_down:
                command.answer(_refuse(RefusalReason.SHUTTING_DOWN))
                return
            self._active_io += 1
            pool: ThreadPoolExecutor = self._deletion_pool if request.kind.startswith("deletion_") else self._pool
            pool.submit(self._answer_slow, command)
            return
        self._answer(command)

    def _answer_slow(self, command: _Command) -> None:
        try:
            self._answer(command)
        finally:
            self._queue.put(self._finish_io)

    def _finish_io(self) -> None:
        self._active_io -= 1

    def _bind_session(self, request: ControlRequest) -> ControlResponse | None:
        if request.session_id is None:
            return None
        client_id: str | None = _text(request.payload, "client_id")
        with self._previews_lock:
            if request.session_id in self._closed_sessions:
                return _refuse(RefusalReason.SESSION_CLOSED)
            self._sessions.add(request.session_id)
            if client_id is None:
                return None
            if self._client_sessions.get(client_id) not in {None, request.session_id}:
                return _refuse(RefusalReason.CLIENT_BOUND)
            self._client_sessions[client_id] = request.session_id
        return None

    def _release_session(self, session_id: str) -> None:
        self._episode_offers.pop(session_id, None)
        had_panels: bool = bool(self._panels)
        self._panels.discard(session_id)
        if had_panels and not self._panels:
            self._refresh_transfer_cadence()
        self._deletion_previews = {
            key: value for key, value in self._deletion_previews.items() if value[1] != session_id
        }
        with self._previews_lock:
            self._sessions.discard(session_id)
            self._closed_sessions.add(session_id)
            for tokens in (self._source_checks, self._catalog_reads):
                token: EventCancellationToken | None = tokens.pop(session_id, None)
                if token is not None:
                    token.cancel()
            client_ids: set[str] = {
                client for client, session in self._client_sessions.items() if session == session_id
            }
            for client_id in client_ids:
                self._client_sessions.pop(client_id)
            self._previews = {
                key: preview for key, preview in self._previews.items() if preview.session_id != session_id
            }
        reservations: tuple[Reservation, ...] = tuple(
            item for item in self._state.reservations if item.client_id not in client_ids
        )
        if reservations != self._state.reservations:
            self._save(replace(self._state, reservations=reservations))

    def _answer(self, command: _Command) -> None:
        try:
            response: ControlResponse = self._perform(command.request)
            if response.code is ControlErrorCode.INVALID_PAYLOAD:
                logger.warning(
                    "A control command was refused as invalid",
                    command_kind=command.request.kind,
                    command_id=command.request.command_id,
                    message=response.message,
                )
            command.answer(response)
        except Exception as problem:  # noqa: BLE001 - the owner must survive any single faulty command
            reason: str = failure_code(problem) or _COMMAND_FAILURE_REASON
            logger.warning(
                "A control command failed",
                command_kind=command.request.kind,
                command_id=command.request.command_id,
                error_class=type(problem).__name__,
                cause_class=type(problem.__cause__).__name__ if problem.__cause__ is not None else None,
                reason=reason,
            )
            receipt: CommandReceipt | None = self._receipt(command.request)
            if command.request.kind == "start" and receipt is not None:
                command.answer(ControlResponse.succeeded(dict(receipt.outcome)))
            else:
                command.answer(ControlResponse.refused(ControlErrorCode.INTERNAL, _COMMAND_FAILED, reason))

    def _perform(self, request: ControlRequest) -> ControlResponse:  # noqa: C901, PLR0911, PLR0912, PLR0915
        match request.kind:
            case "history":
                query: object = request.payload.get("query", "")
                if not isinstance(query, str):
                    return _invalid("History search requires text")
                items: tuple[HistoryEvent, ...] = self._history.materials(self._clock(), query)
                if self._history.problem is not None:
                    return ControlResponse.refused(
                        ControlErrorCode.REFUSED, "Operational history is unavailable", self._history.problem
                    )
                return ControlResponse.succeeded({"items": [encode_view(item) for item in items]})
            case "retry_prepare":
                inventory: tuple[SourceGroup, ...] = self._service.library_inventory()
                return self._on_owner(lambda: self._history_action(request, inventory))
            case "reacquire":
                return self._reacquire_command(request)
            case "status":
                return ControlResponse.succeeded(self._status())
            case "acquisition_states":
                hashes: tuple[str, ...] | None = _identifiers(request.payload, "hashes")
                if hashes is None or len(hashes) > _ACQUISITION_STATE_LIMIT:
                    return _invalid("Acquisition states require at most 1000 hashes")
                selected: frozenset[str] = frozenset(value.casefold() for value in hashes)
                recorded: dict[str, str] = {
                    item.info_hash: item.state.value for item in self._state.acquisitions if item.info_hash in selected
                }
                return ControlResponse.succeeded(
                    {"items": [{"info_hash": info_hash, "state": state} for info_hash, state in recorded.items()]}
                )
            case "panel_attach":
                if request.session_id is None:
                    return _invalid("A panel requires a connected session")
                had_panels: bool = bool(self._panels)
                self._panels.add(request.session_id)
                if not had_panels:
                    self._refresh_transfer_cadence()
                return ControlResponse.succeeded({"attached": True, "navigation": self._take_panel_navigation()})
            case "ready_retry":
                self._ready_attempts.clear()
                self._ready_parked.clear()
                self._completion_parked.clear()
                self._finalize_transfers()
                for request_id, result in tuple(self._run_results.items()):
                    self._prepare_ready(result, None, self._accepted_recipe(request_id))
                self._retry_ready()
                return ControlResponse.succeeded({"pending": len(self._ready_moves)})
            case "set_auto":
                return self._set_auto(request)
            case "set_directory_auto":
                return self._set_directory_auto(request)
            case "reserve":
                return self._reserve(request)
            case "release":
                return self._release(request)
            case "discover":
                return self._discover_page(request)
            case (
                "library_refresh"
                | "library_open"
                | "library_file_open"
                | "deletion_undo"
                | "deletion_preview"
                | "deletion_validate"
                | "deletion_start"
                | "deletion_retry"
            ):
                inspected: ControlResponse = self._inspect_library_command(request)
                if not inspected.ok and request.kind.startswith("deletion_"):
                    logger.info("A deletion command was refused", command_kind=request.kind, reason=inspected.reason)
                return inspected
            case "library_details":
                return self._library_details(request)
            case "deletion_get":
                operation: PendingDeletion | None = self._deletion_by_id(_text(request.payload, "operation_id"))
                return (
                    self._library_refusal("library_scope_changed")
                    if operation is None
                    else ControlResponse.succeeded(encode_view(operation))
                )
            case "register_external":
                return self._register_external(request)
            case "preview":
                return self._preview(request)
            case "resume_preview":
                return self._resume_preview(request)
            case "run_result":
                return self._run_result(request)
            case "run_progress":
                run_id: str = str(request.payload.get("run_id", ""))
                with self._progress_lock:
                    view: RunProgressSnapshot | None = self._run_views.get(run_id)
                    if view is None:
                        return _invalid("The run progress is no longer available")
                    events: tuple[RunEvent, ...] = tuple(
                        sorted(
                            self._run_events[run_id].values(),
                            key=lambda event: event.sequence,
                        )
                    )
                    return ControlResponse.succeeded(encode_view(replace(view, events=events)))
            case "start":
                return self._start(request)
            case "cancel":
                return self._cancel(request)
            case "reload_settings":
                return self._reload_settings()
            case "recipes_get":
                return ControlResponse.succeeded(encode_view(self._state.recipes))
            case "recipe_update":
                return self._update_recipe(request)
            case "shutdown":
                return self._shutdown(request, _ShutdownReason.CONTROL)
            case "acquisition":
                return self._acquisition_command(request)
            case "download":
                return self._download_command(request)
            case "episode_download":
                return self._episode_download(request)
            case "episode_offer_start":
                return self._episode_offer(request)
            case "episode_offer_get":
                return self._episode_offer_get(request)
            case "episode_choose":
                return self._episode_choose(request)
            case "episode_states":
                return self._episode_states(request)
            case "episode_files" | "episode_file_choose":
                return self._episode_files_command(request)
            case "transfer":
                return self._transfer_command(request)
            case "episode_reorder":
                return self._reorder_episode(request)
            case kind if kind.startswith("subscription"):
                return self._subscription_command(request)
            case _:
                return ControlResponse.refused(ControlErrorCode.UNKNOWN_COMMAND, _UNKNOWN_COMMAND)

    # ── Policy ────────────────────────────────────────────────────────────────

    def _status(self) -> dict[str, object]:
        policy = self._state.policy
        acquisition: AcquisitionService | None = self._service.acquisition
        pausing: bool = self._pausing()
        incomplete: bool = not pausing and self._pause_incomplete()
        materials: list[dict[str, object]] = self._processing_materials()
        library: tuple[LibrarySet, ...] = self._named(self._ready_library)
        batches: dict[str, str] = deletion_batches(self._state)
        undoable: OwnerAction | None = self._latest_action(processing=True)
        return {
            "instance_id": self._instance_id,
            "notification_problem": self._notification_problem,
            "pid": os.getpid(),
            "run_progress": self._progress_views(),
            "materials": materials,
            "material_counts": {
                "downloading": sum(
                    item.get("stage") == "download" and item.get("active") is True for item in materials
                ),
                "processing": sum(
                    item.get("stage") == "processing" and item.get("state") == RequestState.RUNNING.value
                    for item in materials
                ),
                "waiting": sum(
                    (item.get("stage") == "waiting" and (not item.get("attention") or "retry_at" in item))
                    or (item.get("stage") == "processing" and item.get("state") in {"accepted", "paused"})
                    for item in materials
                ),
                "attention": sum(item.get("attention") is True and "retry_at" not in item for item in materials),
            },
            "recovery_problems": [
                {"run_id": request.request_id, "group_ids": list(request.group_ids), "problem": request.problem}
                for request in self._state.requests
                if request.problem is not None and planned_retry(request) is None and not interruptions(request)
            ],
            "auto_enabled": policy.auto_enabled,
            "paused": not policy.auto_enabled and not pausing and not incomplete,
            "pausing": pausing,
            "pause_incomplete": incomplete,
            "pending_commands": [
                {"command_id": receipt.command_id, "kind": receipt.pending}
                for receipt in self._state.command_receipts
                if receipt.pending is not None
            ],
            "watch_mode": self._watch_mode,
            "library_groups": 0 if self._library is None else len(self._library.groups),
            "library_loading": self._library is None,
            "directory_exceptions": dict(policy.directory_exceptions),
            "requests": [
                {
                    "request_id": request.request_id,
                    "origin": request.origin.value,
                    "source_selection": request.source_selection.value,
                    "state": request.state.value,
                    "group_ids": list(request.group_ids),
                }
                for request in self._state.requests
                if request.state in _ACTIVE_STATES
            ],
            "reservations": [
                {"group_id": item.group_id, "client_id": item.client_id} for item in self._state.reservations
            ],
            "subscriptions": {
                "enabled": sum(not item.paused for item in self._state.subscriptions),
                "disabled": sum(item.paused for item in self._state.subscriptions),
            },
            "subscriptions_problem": self._subscriptions_problem,
            "subscriptions_revision": self._subscriptions_revision,
            "http_requests": (
                acquisition.request_control.counts()
                if acquisition is not None and acquisition.request_control is not None
                else []
            ),
            "provider_locks": [
                {"provider": item.provider, "until": item.until, "reason": item.reason}
                for item in self._state.provider_locks
                if datetime.fromisoformat(item.until) > self._clock()
            ],
            "acquisitions": [
                {
                    "operation_id": item.operation_id,
                    "info_hash": item.info_hash,
                    "directory": item.directory,
                    "action": item.requested_action,
                    "action_pending": item.action_pending,
                    "problem": item.problem,
                    "subscription_id": item.subscription_id,
                    "episode": item.episode,
                    "state": item.state.value,
                    "name": item.release_title or "Materiał",
                    "stalled": self._transfers is not None and item.info_hash in self._transfers.stalled,
                    "group_ids": self._acquisition_groups(item),
                }
                for item in self._state.acquisitions
                if item.state is not AcquisitionState.COMPLETE or item.problem is not None or item.action_pending
            ],
            "transfers": [
                {"info_hash": item.info_hash, "name": item.name, "progress": item.progress, "state": item.state}
                for item in (() if self._transfers is None else self._transfers.snapshot())
            ],
            "transfers_problem": self._transfers_problem,
            "relocations": [
                {
                    "group_id": group_id,
                    "name": self._relocation_name(group_id),
                    "problem": self._ready_problems.get(group_id),
                }
                for group_id in sorted(self._ready_moves.keys() | self._ready_problems.keys())
            ],
            "library": [
                {
                    "group_id": group.group_id,
                    "set_id": group.set_id,
                    "name": group.name,
                    "main_result": group.main_result,
                    "target": None if group.target is None else group.target.value,
                    "series": group.series,
                    "season": group.season,
                    "episode": group.episode,
                    "entry_episode": group.entry_episode,
                    "anilist_id": group.anilist_id,
                    "entry_title": group.entry_title,
                    "title_source": group.title_source.value,
                }
                for group in library
                if group.available
            ],
            "library_problems": [encode_view(group) for group in library if not group.available and _shown(group)],
            "covers": sorted(self._covers),
            "cancelled_batch": undoable.batch if undoable is not None and undoable.cancels else None,
            "deletions": [
                {
                    "operation_id": item.operation_id,
                    "batch": batches.get(item.operation_id, item.operation_id),
                    "set_id": item.set_id,
                    "name": next(
                        (group.stem for group in self._state.ready_groups if group.set_id == item.set_id),
                        Path(item.files[0][0]).stem,
                    ),
                    "remaining": len(item.files) - len(item.recycled),
                    "can_confirm": (item.restore is None or (not item.restore.completed and not item.restore.unsettled))
                    and any(
                        file.identity is not None
                        for group in self._ready_library
                        if group.set_id == item.set_id
                        for file in group.files
                    ),
                    "active": item.operation_id in self._deleting,
                    "problem": None
                    if item.operation_id in self._deleting
                    else deletion_problem(item, self._deletion_stops),
                    "recycled": len(item.recycled),
                    "total": len(item.files),
                    "uncertain": any(
                        result.status is DeletionStatus.UNCERTAIN
                        or (result.status is DeletionStatus.INFLIGHT and item.operation_id not in self._deleting)
                        for result in item.outcomes
                    ),
                    "retryable": self._deletion_retry_current(item),
                    "restoring": item.operation_id in self._restoring,
                    "unrecorded": unrecorded_group(item.set_id) is not None,
                    "returned": any(
                        file.identity is not None
                        and (file.path, file.identity.size, file.identity.modified_ns) not in item.files
                        for group in self._ready_library
                        if group.set_id == item.set_id
                        for file in group.files
                    ),
                    "restored": item.restore is not None and item.restore.completed,
                    "gone": restore_gone(item),
                    "restore_problem": next(
                        (
                            result.reason
                            for result in (() if item.restore is None else item.restore.outcomes)
                            if result.status in {"refused", "uncertain", "inflight"}
                        ),
                        None,
                    ),
                }
                for item in self._state.pending_deletions
            ],
            "shutting_down": self._shutting_down,
            "updated_at": self._now(),
        }

    def _processing_materials(self) -> list[dict[str, object]]:
        materials: dict[str, dict[str, object]] = {}
        for acquisition in self._state.acquisitions:
            materials.update(self._download_materials(acquisition))
        requests: dict[str, ProcessingRequest] = {
            group_id: request for request in self._state.requests for group_id in request.group_ids
        }
        materials = {
            group_id: row
            for group_id, row in materials.items()
            if row.get("episode_state") != "ready"
            and (
                group_id in requests
                or row.get("admission_id")
                or not row.get("downloaded")
                or row.get("source_present")
            )
        }
        completed: dict[str, frozenset[str]] = {}
        failed: frozenset[str] = self._failed_sources()
        episodes: dict[str, DownloadedEpisode] = downloaded_episodes(self._state)
        ready: dict[str, DownloadedEpisode] = {
            record.group_id: episodes[record.set_id] for record in self._state.ready_groups if record.set_id in episodes
        }
        for group_id, request in requests.items():
            if request.request_id not in completed:
                completed[request.request_id] = self._succeeded_groups(request)
            row: dict[str, object] = materials.get(group_id, {"material_id": group_id, "group_id": group_id})
            if group_id in completed[request.request_id]:
                materials.pop(group_id, None)
                continue
            row.update(
                name=row.get("name") or self._processing_name(request, group_id),
                stage="processing",
                state=request.state.value,
                run_id=request.request_id,
                group_ids=list(request.group_ids),
                active=request.state in _ACTIVE_STATES,
                problem=None if interruptions(request) else request.problem,
                automatic=request.automatic,
            )
            if "anilist_id" not in row and group_id in ready:
                row.update(self._entry_fields(ready[group_id], str(row["name"])))
            if group_id in failed:
                retry: WorkRetry | None = planned_retry(request)
                row.update(stage="waiting", reason="processing_failed", attention=True)
                row.update(self._failure_fields(request, group_id))
                if retry is not None:
                    row.update(failure_code=retry.code, retry_at=retry.due.isoformat(), problem=None)
            materials[group_id] = row
        cancelled: frozenset[str] = self._cancelled_names()
        for group in () if self._library is None else self._library.groups:
            if group.group_id in requests or group.group_id in materials or group.source.route.target is None:
                continue
            readiness = resolve_readiness(group)
            left: bool = any(
                artifact.path is not None
                and artifact.path.parent == self._service.workspace_root
                and artifact.path.name in cancelled
                for artifact in group.artifacts
            )
            if readiness.ready and not left:
                continue
            reason: str | None = None if readiness.reason is None else readiness.reason.value
            materials[group.group_id] = {
                "material_id": group.group_id,
                "group_id": group.group_id,
                "name": next(
                    (artifact.path.name for artifact in group.artifacts if artifact.path is not None), group.source.stem
                ),
                "stage": "waiting",
                "reason": EpisodeReason.CANCELLED_LEFT if left else reason,
                "active": False,
                "automatic": True,
                "attention": True,
            }
        deletable: frozenset[str] = self._deletable_groups()
        for row in materials.values():
            if row.get("group_id") in deletable and row["stage"] == "waiting":
                row["set_id"] = unrecorded_set_id(str(row["group_id"]))
        return list(materials.values())

    def _cancelled_names(self) -> frozenset[str]:
        """Return the workspace names that hold our copies of the sets a cancellation ended half published."""
        return frozenset(
            name
            for item in self._state.acquisitions
            if _ended_by_cancel(item) and item.operation_id not in self._recycling
            for name in self._left_copies(item)
        )

    def _left_copies(self, item: AcquisitionConfirmation) -> frozenset[str]:
        """Return the names of an unfinished publication that still hold its copy, not a file put there since."""
        return frozenset(
            name
            for name, stamp in _half_published(item).items()
            if file_stamp(self._service.workspace_root / name) == stamp
        )

    def _deletable_groups(self) -> frozenset[str]:
        """Return the workspace groups outside the Library no unfinished run holds, whose files Del may recycle."""
        held: frozenset[str] = frozenset(
            group_id
            for request in self._state.requests
            if request.state in _ACTIVE_STATES
            for group_id in request.group_ids
        )
        held |= {item.group_id for item in self._ready_library}
        return frozenset(
            group.group_id
            for group in (() if self._library is None else self._library.groups)
            if group.group_id not in held
        )

    def _failed_sources(self) -> frozenset[str]:
        """Return the groups whose latest run failed or was cancelled while their video still waits on disk."""
        if self._library is None:
            return frozenset()
        latest: dict[str, ProcessingRequest] = {
            group_id: request for request in self._state.requests for group_id in request.group_ids
        }
        return frozenset(
            group.group_id
            for group in self._library.groups
            if (request := latest.get(group.group_id)) is not None
            and request.state in {RequestState.FAILED, RequestState.PARTIAL, RequestState.CANCELLED}
            and group.group_id not in self._succeeded_groups(request)
            and self._local_primary(group.source)
        )

    def _group_succeeded(self, request: ProcessingRequest, group_id: str) -> bool:
        return group_id in self._succeeded_groups(request)

    def _succeeded_groups(self, request: ProcessingRequest) -> frozenset[str]:
        if request.state is RequestState.SUCCEEDED:
            return frozenset(request.group_ids)
        if request.state is RequestState.PAUSED:
            return self._journal_completed_groups(request) or frozenset()
        if request.state in _ACTIVE_STATES:
            with self._progress_lock:
                finished: frozenset[str] = frozenset(
                    event.group_id
                    for event in self._run_events.get(request.request_id, {}).values()
                    if event.kind is RunEventKind.GROUP_FINISHED
                    and event.group_id is not None
                    and event.state is TaskState.SUCCEEDED
                )
            return finished & (self._journal_completed_groups(request) or frozenset()) if finished else frozenset()
        key: tuple[str, int, int, RequestState] = (
            request.request_id,
            request.generation,
            request.attempts,
            request.state,
        )
        if key not in self._completed_groups:
            completed: frozenset[str] | None = self._journal_completed_groups(request)
            if completed is None:
                return frozenset()
            self._completed_groups[key] = completed
        return self._completed_groups[key]

    def _journal_completed_groups(self, request: ProcessingRequest) -> frozenset[str] | None:
        try:
            plan: ExecutionPlan = _journal_plan(self._store.run_path(request.request_id))
        except AniShiftError, OSError, ValueError, TypeError:
            return None
        return frozenset(
            group.group_id
            for group in plan.groups
            if group.intent in request.intents
            and not group.task_ids
            and not any(problem.is_blocking for problem in group.problems)
        )

    def _failure_fields(self, request: ProcessingRequest, group_id: str) -> dict[str, object]:
        task: PlanTask | None = self._stopped_tasks_of(request).get(group_id)
        if task is None:
            return {}
        with self._progress_lock:
            code: str | None = self._failure_codes.get(request.request_id, {}).get(task.task_id)
        return {"failed_step": task.kind.value, "failure_code": code}

    def _stopped_tasks_of(self, request: ProcessingRequest) -> Mapping[str, PlanTask]:
        key: tuple[str, int, int, RequestState] = (
            request.request_id,
            request.generation,
            request.attempts,
            request.state,
        )
        if key not in self._stopped_tasks:
            try:
                plan: ExecutionPlan = _journal_plan(self._store.run_path(request.request_id))
            except AniShiftError, OSError, ValueError, TypeError:
                return {}
            with self._progress_lock:
                codes: Mapping[str, str] = dict(self._failure_codes.get(request.request_id, {}))
            self._stopped_tasks[key] = _stopped_tasks(plan, codes)
        return self._stopped_tasks[key]

    def _relocation_name(self, group_id: str) -> str | None:
        move: ReadyMove | None = self._ready_moves.get(group_id)
        if move is not None and move.files:
            return Path(move.files[0].source).name
        request: ProcessingRequest | None = next(
            (item for item in reversed(self._state.requests) if group_id in item.group_ids), None
        )
        name: str | None = None if request is None else self._processing_name(request, group_id)
        return None if name == group_id else name

    def _processing_name(self, request: ProcessingRequest, group_id: str) -> str:
        with self._progress_lock:
            view: RunProgressSnapshot | None = self._run_views.get(request.request_id)
            if view is not None and group_id in view.labels:
                return view.labels[group_id]
        names: tuple[str, ...] = tuple(item[0] for item in request.fingerprints.get(group_id, ()))
        intent: GroupIntent | None = next((item for item in request.intents if item.group_id == group_id), None)
        route: WorkflowRoute = WorkflowRoute(resolve_route(Path()).place, None if intent is None else intent.target)
        primary: str | None = next(
            (
                name
                for name in names
                if (candidate := classify_artifact(Path(name), route)) is not None and candidate.is_primary
            ),
            None,
        )
        return Path(primary or names[0]).name if names else group_id

    def _download_materials(self, acquisition: AcquisitionConfirmation) -> dict[str, dict[str, object]]:
        transfer: TorrentInfo | None = next(
            (
                item
                for item in (() if self._transfers is None else self._transfers.snapshot())
                if item.info_hash == acquisition.info_hash
            ),
            None,
        )
        files: tuple[TorrentFile, ...] = (
            () if self._transfers is None else self._transfers.declared(acquisition.info_hash)
        )
        measured: dict[str, float] = {
            item.name.replace("\\", "/"): item.progress for item in files if item.priority > 0
        }
        active: bool = transfer is not None and transfer.state in {
            "downloading",
            "forcedDL",
            "stalledDL",
            "metaDL",
            "forcedMetaDL",
        }
        release: str = (
            (transfer.name if transfer is not None and transfer.name != acquisition.info_hash else None)
            or acquisition.release_title
            or "Materiał"
        )
        common: dict[str, object] = {
            "info_hash": acquisition.info_hash,
            "acquisition_id": acquisition.operation_id,
            "acquisition_state": acquisition.state.value,
            "content_started": _content_started(acquisition),
            "action": acquisition.requested_action,
            "stage": "download",
            "state": None if transfer is None else transfer.state,
            "active": active and acquisition.state is AcquisitionState.ACCEPTED and not acquisition.problem,
            "problem": acquisition.problem,
            "automatic": not acquisition.manual,
            **self._scope_fields(acquisition.legacy_scope, release),
        }
        if acquisition.selective and acquisition.assignments:
            return self._selective_materials(acquisition, common, measured, release)
        rows: dict[str, dict[str, object]] = {}
        for index, name, _size in acquisition.file_layout:
            relative: Path = (Path(acquisition.directory) / name).parent
            candidate: ArtifactName | None = classify_artifact(Path(name), resolve_route(relative))
            if candidate is None:
                continue
            group_id: str = create_group_id(relative, candidate.stem)
            ready: ReadyGroup | None = next(
                (
                    item
                    for item in self._state.ready_groups
                    if (Path(acquisition.directory) / name).as_posix() in (*item.sources, *item.pending_sources)
                ),
                None,
            )
            if ready is not None:
                group_id = ready.group_id
            fraction: float | None = measured.get(name)
            if name in acquisition.complete_files:
                fraction = 1.0
            previous: dict[str, object] | None = rows.get(group_id)
            if previous is not None:
                previous["progress"] = (
                    min(float(str(previous["progress"])), fraction)
                    if previous["progress"] is not None and fraction is not None
                    else None
                )
                if candidate.is_primary:
                    previous.update(material_id=f"{acquisition.info_hash}:{index}", name=Path(name).name)
                previous["downloaded"] = bool(previous["downloaded"]) and name in acquisition.complete_files
                previous["source_present"] = (
                    bool(previous["source_present"])
                    or (self._service.workspace_root / acquisition.directory / name).is_file()
                )
                continue
            rows[group_id] = {
                **common,
                "material_id": f"{acquisition.info_hash}:{index}",
                "group_id": group_id,
                "name": Path(name).name,
                "progress": fraction,
                "downloaded": name in acquisition.complete_files,
                "source_present": (self._service.workspace_root / acquisition.directory / name).is_file(),
            }
        for row in rows.values():
            state: str
            reason: str | None
            _set_id: str | None
            state, reason, _set_id = self._lifecycle_status(
                acquisition, str(row["group_id"]), downloaded=bool(row["downloaded"])
            )
            row["episode_state"] = state
            if state == "downloaded":
                row.update(stage="waiting", reason=reason or "preparing", active=False)
            if reason is not None:
                row["problem"] = reason
        if rows or acquisition.file_layout:
            return rows
        if acquisition.state is AcquisitionState.COMPLETE:
            return {}
        return {
            acquisition.operation_id: {
                **common,
                "material_id": acquisition.operation_id,
                "name": release,
                "progress": None if transfer is None else transfer.progress,
            }
        }

    def _selective_materials(
        self, transfer: AcquisitionConfirmation, common: dict[str, object], measured: dict[str, float], release: str
    ) -> dict[str, dict[str, object]]:
        rows: dict[str, dict[str, object]] = {}
        for assignment in transfer.active_assignments:
            if transfer.cleaned and not assignment.handed_off:
                continue
            if transfer.state is AcquisitionState.FAILED and not self._failed_order(assignment):
                continue
            status: EpisodeStatus = self._assignment_status(transfer, assignment)
            if status.state == "ready":
                continue
            publication: EpisodePublication | None = assignment.publication
            group_id: str | None = assignment.group_id or _published_group(
                frozenset(() if publication is None else (file.name for file in publication.files))
            )
            identity: str = group_id or assignment.admission_id
            fractions: tuple[float | None, ...] = tuple(measured.get(path) for _index, path, _size in assignment.files)
            downloaded: bool = assignment.handed_off or status.state in {"downloaded", "processing"}
            progress: float | None = None
            if downloaded:
                progress = 1.0
            elif all(value is not None for value in fractions):
                progress = min((value for value in fractions if value is not None), default=None)
            video: str | None = (
                assignment.video_path
                or next((path for _index, path, _size in assignment.files if _is_video(path)), None)
                or assignment.choice.reference.file_name
            )
            name: str = Path(video).name if video else (assignment.choice.reference.release or release)
            rows[identity] = {
                **common,
                **self._entry_fields(ordered_episode(assignment.choice), name),
                "material_id": identity,
                "group_id": group_id,
                "admission_id": assignment.admission_id,
                "name": name,
                "progress": progress,
                "downloaded": downloaded,
                "handed_off": assignment.handed_off,
                "stage": "waiting" if downloaded else "download",
                "reason": status.reason or ("preparing" if downloaded else None),
                "acquisition_state": "complete" if downloaded else transfer.state.value,
                "active": common["active"] if status.state == "downloading" else False,
                "problem": transfer.problem or (status.reason if status.reason in _MATERIAL_PROBLEM_REASONS else None),
            }
        return rows

    def _failed_order(self, assignment: EpisodeAssignment) -> bool:
        """Whether a failed transfer still answers for the episode the owner ordered, which waits for P or Del."""
        return (assignment.handed_off or assignment.source is not AdmissionSource.SUBSCRIPTION) and self._newer_order(
            assignment
        ) is None

    def _entry_fields(self, episode: DownloadedEpisode, name: str) -> dict[str, object]:
        record: SubscriptionRecord | None = next(
            (item for item in self._state.subscriptions if item.anilist_id == episode.anilist_id), None
        )
        return asdict(episode_entry(episode, self._series, record, name))

    def _scope_fields(self, scope: LegacyScope | None, name: str) -> dict[str, object]:
        return {} if scope is None else self._entry_fields(DownloadedEpisode(scope.anilist_id, scope.number), name)

    def _library_details(self, request: ControlRequest) -> ControlResponse:
        identifier: str | None = _text(request.payload, "set_id")
        group: LibrarySet | None = next((item for item in self._ready_library if item.set_id == identifier), None)
        if group is None:
            return self._library_refusal("library_set_missing")
        return ControlResponse.succeeded(encode_view(self._named((group,))[0]))

    def _inspect_library_command(self, request: ControlRequest) -> ControlResponse:
        groups: tuple[SourceGroup, ...] = self._service.library_inventory()
        acquisitions: tuple[AcquisitionConfirmation, ...] = self._on_owner(lambda: self._state.acquisitions)
        try:
            released: frozenset[str] = (
                self._read_released(acquisitions) if request.kind.startswith("deletion_") else frozenset()
            )
        except AniShiftError, OSError, ValueError:
            return self._library_refusal("library_release_unavailable")
        return self._on_owner(lambda: self._library_command(request, groups, released))

    def _library_command(  # noqa: PLR0911 - each library command has a distinct validated response
        self,
        request: ControlRequest,
        groups: tuple[SourceGroup, ...],
        released: frozenset[str] = frozenset(),
    ) -> ControlResponse:
        identifier: str | None = _text(request.payload, "set_id")
        loose: str | None = unrecorded_group(identifier)
        if request.kind in {"deletion_preview", "deletion_validate", "deletion_start"} and loose is None:
            scoped: LibrarySet | None = None if identifier is None else self._projected_set(identifier, groups)
            if scoped is None:
                return self._library_refusal("library_set_missing")
            return self._deletion_preview(request, scoped, released)
        self._project_ready(groups)
        self._publish_state()
        if request.kind == "deletion_undo":
            return self._undo_last(request, released)
        if request.kind == "library_refresh":
            named: tuple[LibrarySet, ...] = self._named(self._ready_library)
            return ControlResponse.succeeded({"sets": [encode_view(item) for item in named]})
        if request.kind == "deletion_retry":
            return self._retry_deletion(request, released)
        group: LibrarySet | None = (
            next((item for item in self._ready_library if item.set_id == identifier), None)
            if loose is None
            else self._workspace_set(loose)
            if request.kind.startswith("deletion_")
            else None
        )
        if group is None:
            return self._library_refusal("library_set_missing")
        if request.kind == "library_open":
            playback: bool | None = _flag(request.payload, "playback") if "playback" in request.payload else True
            if playback is None:
                return _invalid("Library playback must be a boolean")
            return self._library_open(group, playback=playback)
        if request.kind == "library_file_open":
            expected: LibraryFileIdentity = decode_view(LibraryFileIdentity, request.payload.get("file"))
            if not any(item.path == expected.path and item.identity == expected for item in group.files):
                return self._library_refusal("library_scope_changed")
            if file_identity(self._service.workspace_root, expected.path) != expected:
                return self._library_refusal("library_source_missing")
            return ControlResponse.succeeded({"path": expected.path})
        return self._deletion_preview(request, group, released)

    def _library_open(self, group: LibrarySet, *, playback: bool) -> ControlResponse:
        if not group.available or group.main_result is None:
            return self._library_refusal(group.problem or "library_result_missing")
        if (
            not playback
            or group.target not in {WorkflowTarget.VIDEO, None}
            or Path(group.main_result).suffix.casefold() in {".mkv", ".mp4"}
        ):
            return ControlResponse.succeeded({"path": group.main_result})
        sources: set[str] = {
            item.path
            for item in group.files
            if item.role in {"source", "pending_source"} and Path(item.path).suffix.casefold() in {".mkv", ".mp4"}
        }
        if not sources:
            return ControlResponse.succeeded({"path": group.main_result})
        sources = {name for name in sources if Path(name).suffix.casefold() == ".mkv"} or sources
        if len(sources) != 1:
            return self._library_refusal("library_scope_changed")
        source: str = next(iter(sources))
        if not any(item.path == source and item.identity is not None for item in group.files):
            return self._library_refusal("library_source_missing")
        return ControlResponse.succeeded({"path": source})

    def _deletion_preview(
        self, request: ControlRequest, group: LibrarySet, released: frozenset[str] = frozenset()
    ) -> ControlResponse:
        refusal: ControlResponse | None = self._deletion_conflict(group, released)
        if refusal is not None:
            return refusal
        files: tuple[LibraryFileIdentity, ...] = tuple(
            item.identity for item in group.files if item.identity is not None
        )
        if not files or any(not source_is_available(self._service.workspace_root / item.path) for item in files):
            return self._library_refusal("library_source_busy" if files else "library_set_missing")
        if request.kind in {"deletion_validate", "deletion_start"}:
            validated: ControlResponse = self._validate_deletion(request, group, files)
            if not validated.ok or request.kind == "deletion_validate":
                return validated
            return self._start_deletion(request, group, files)
        if request.session_id in self._closed_sessions:
            return _refuse(RefusalReason.SESSION_CLOSED)
        preview: DeletionPreview = DeletionPreview(
            f"delete-{token_hex(_ID_BYTES)}", self._instance_id, group.set_id, group.name, files
        )
        self._deletion_previews = {
            key: value for key, value in self._deletion_previews.items() if value[1] != request.session_id
        }
        with self._previews_lock:
            self._deletion_previews[preview.preview_id] = (preview, request.session_id, self._file_version)
        return ControlResponse.succeeded(encode_view(preview))

    def _deletion_conflict(self, group: LibrarySet, released: frozenset[str] = frozenset()) -> ControlResponse | None:
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        problem: str | None = self._ownership_problem(group, released)
        if problem is not None:
            return self._library_refusal(problem)
        refusal: ControlResponse | None = self._conflict((group.group_id, group.set_id), "")
        if refusal is not None:
            return refusal
        if any(
            item.identity is None
            and (
                (self._service.workspace_root / item.path).exists()
                or (self._service.workspace_root / item.path).is_symlink()
            )
            for item in group.files
        ):
            return self._library_refusal("library_scope_changed")
        return None

    def _ownership_problem(self, group: LibrarySet, released: frozenset[str]) -> str | None:
        record: ReadyGroup | None = next(
            (item for item in self._state.ready_groups if item.set_id == group.set_id), None
        )
        if (record is not None and record.pending_sources) or self._torrent_owns_set(group, released):
            return "library_source_held"
        return None

    def _outside_library(self, group_id: str) -> bool:
        return not any(item.group_id == group_id for item in self._ready_library)

    def _workspace_set(self, group_id: str) -> LibrarySet | None:
        """Return the workspace group outside the Library that Del in Processing recycles."""
        groups: tuple[InspectedSourceGroup, ...] = () if self._library is None else self._library.groups
        group: SourceGroup | None = next((item.source for item in groups if item.group_id == group_id), None)
        if group is None or not self._outside_library(group_id):
            return None
        root: Path = self._service.workspace_root
        paths: tuple[str, ...] = tuple(
            artifact.path.relative_to(root).as_posix()
            for artifact in group.artifacts
            if artifact.path is not None and artifact.path.is_relative_to(root)
        )
        return unrecorded_set(group.group_id, group.stem, paths, root)

    def _deletion_set(self, operation: PendingDeletion) -> LibrarySet | None:
        """Return the recorded Library set a deletion names, or project its set without a record from its files."""
        group_id: str | None = unrecorded_group(operation.set_id)
        if group_id is None and any(item.set_id == operation.set_id for item in self._state.ready_groups):
            return next((item for item in self._ready_library if item.set_id == operation.set_id), None)
        projected: LibrarySet = unrecorded_set(
            group_id or operation.set_id,
            Path(operation.files[0][0]).stem,
            (name for name, _size, _stamp in operation.files),
            self._service.workspace_root,
        )
        return projected if group_id is not None else replace(projected, set_id=operation.set_id)

    def _projected_set(self, set_id: str, groups: tuple[SourceGroup, ...]) -> LibrarySet | None:
        """Project from *groups* only the Library set *set_id*, exactly as the whole Library would show it."""
        group_id: str = next((item.group_id for item in self._state.ready_groups if item.set_id == set_id), set_id)
        shown: set[str] = {group_id, *(item.group_id for item in self._ready_library if item.set_id == set_id)}
        state: WatchState = replace(
            self._state, ready_groups=tuple(item for item in self._state.ready_groups if item.group_id == group_id)
        )
        projected: tuple[LibrarySet, ...] = project_library(
            state, self._service.workspace_root, tuple(group for group in groups if group.group_id in shown)
        )
        return next((item for item in projected if item.set_id == set_id), None)

    def _read_released(self, acquisitions: tuple[AcquisitionConfirmation, ...]) -> frozenset[str]:
        service: AcquisitionService | None = self._service.acquisition
        if service is None:
            return frozenset()
        hashes: frozenset[str] = frozenset(
            item.info_hash for item in acquisitions if item.state is AcquisitionState.COMPLETE
        )
        return service.released_hashes(hashes)

    def _torrent_owns_set(self, group: LibrarySet, released: frozenset[str] = frozenset()) -> bool:
        paths: set[str] = {item.path for item in group.files}
        return any(
            paths.intersection((Path(item.directory) / name).as_posix() for name in assigned_files(item))
            for item in self._state.acquisitions
            if item.state is not AcquisitionState.COMPLETE or item.info_hash not in released
        )

    def _start_deletion(
        self, request: ControlRequest, group: LibrarySet, files: tuple[LibraryFileIdentity, ...]
    ) -> ControlResponse:
        if self._recycler is None:
            return self._library_refusal("recycle_unsupported")
        batch: str | None = _text(request.payload, DELETION_BATCH)
        if DELETION_BATCH in request.payload and batch is None:
            return _invalid("A deletion batch must be a non-empty text")
        operation: PendingDeletion = PendingDeletion(
            f"recycle-{token_hex(_ID_BYTES)}",
            group.set_id,
            self._now(),
            tuple((item.path, item.size, item.modified_ns) for item in files),
            identities=tuple((item.path, item.device, item.inode) for item in files),
            instance_id=self._instance_id,
        )
        outcome: CommandOutcome = {"operation_id": operation.operation_id} | (
            {} if batch is None else {DELETION_BATCH: batch}
        )
        refusal: ControlResponse | None = self._commit(
            request, replace(self._state, pending_deletions=(*self._state.pending_deletions, operation)), outcome
        )
        if refusal is not None:
            return refusal
        self._deletion_previews.pop(str(request.payload.get("preview_id", "")), None)
        with self._previews_lock:
            for previous in self._state.pending_deletions:
                if previous.set_id == group.set_id and previous.operation_id != operation.operation_id:
                    self._deletion_retries.pop(previous.operation_id, None)
                    self._deletion_scopes.pop(previous.operation_id, None)
                    self._deletion_dirty.pop(previous.operation_id, None)
                    self._deletion_stops.pop(previous.operation_id, None)
        self._launch_deletion(operation)
        return ControlResponse.succeeded(outcome)

    def _deletion_by_id(self, operation_id: str | None) -> PendingDeletion | None:
        return next((item for item in self._state.pending_deletions if item.operation_id == operation_id), None)

    def _latest_action(self, *, processing: bool) -> OwnerAction | None:
        return latest_action(self._state, processing=processing, since=self._started_at, kept=self._kept_batch)

    def _undo_last(self, request: ControlRequest, released: frozenset[str]) -> ControlResponse:
        """Take back the newest Del of one tab: restore its files and order its cancelled work again."""
        receipt: CommandReceipt | None = self._receipt(request)
        if receipt is not None:
            return ControlResponse.succeeded(dict(receipt.outcome))
        processing: bool = request.payload.get("processing") is True
        action: OwnerAction | None = self._latest_action(processing=processing)
        refusal: ControlResponse | None = self._undo_refusal(action, processing, released)
        if refusal is None and request.session_id in self._closed_sessions:
            refusal = _refuse(RefusalReason.SESSION_CLOSED)
        if action is None or refusal is not None:
            return refusal or self._library_refusal("undo_nothing" if processing else "restore_nothing")
        outcome: dict[str, str | int | bool | None] = {
            "operation_id": action.deletions[-1].operation_id if action.deletions else None
        }
        problem: str = ""
        if action.cancels:
            groups: list[str] = self._cancelled_groups(action)
            ordered, problem = self._reorder_cancelled(request, action)
            if not problem and not groups and any("run_id" in item.outcome for item in action.cancels):
                problem = "retry_source_missing"
            outcome |= {
                UNDONE_BATCH: action.batch,
                "ordered": ordered,
                "problem": problem,
                "retry_groups": json.dumps(groups),
            }
        refusal = self._restore_deletions(request, action.deletions, outcome)
        if refusal is not None:
            return refusal
        logger.info(
            "The last owner action was taken back",
            deletions=len(action.deletions),
            cancels=len(action.cancels),
            problem=problem,
        )
        self._schedule_transfers()
        self._publish_state()
        return ControlResponse.succeeded(outcome)

    def _undo_refusal(
        self, action: OwnerAction | None, processing: bool, released: frozenset[str]
    ) -> ControlResponse | None:
        """Refuse a Ctrl+Z that would skip a newer removal still running, or that finds nothing it may take back."""
        place: tuple[int, int] = (-1, -1) if action is None else action_place(self._state, action)
        if any(
            item.operation_id in self._deleting
            and of_processing(item) is processing
            and deletion_place(self._state, item) >= place
            for item in self._state.pending_deletions
        ):
            return self._library_refusal("library_deleting")
        if action is None:
            return None
        if any(self._cancel_unfinished(item) for item in action.cancels):
            return self._library_refusal("undo_cancelling")
        if action.deletions and self._restorer is None:
            return self._library_refusal("recycle_unsupported")
        conflicts: Iterator[ControlResponse | None] = (
            self._restore_conflict(operation, released) for operation in action.deletions
        )
        return next((item for item in conflicts if item is not None), None)

    def _cancel_unfinished(self, receipt: CommandReceipt) -> bool:
        return str(receipt.outcome.get("run_id")) in self._service.active_run_ids() or any(
            item.action_id == receipt.command_id and item.action_pending for item in self._state.acquisitions
        )

    def _reorder_cancelled(self, request: ControlRequest, action: OwnerAction) -> tuple[int, str]:
        """Admit again every episode the cancellation ended, counting them and naming the first refusal."""
        commands: frozenset[str] = frozenset(item.command_id for item in action.cancels)
        failed: frozenset[str] = frozenset(
            operation_id
            for item in action.cancels
            for operation_id in json.loads(str(item.outcome.get(FAILED_BEFORE, "[]")))
        )
        ended: tuple[AcquisitionConfirmation, ...] = tuple(
            item for item in self._state.acquisitions if item.action_id in commands
        )
        transfers: tuple[AcquisitionConfirmation, ...] = tuple(
            item for item in ended if item.operation_id not in failed
        )
        responses: list[ControlResponse] = [
            self._admit_episode(f"{request.command_id}:{row.admission_id}", row.choice)
            for item in transfers
            for row in item.assignments
            if not row.replaced and not row.handed_off
        ]
        if any(not item.selective for item in transfers):
            responses.append(self._retry_refusal("retry_reference_missing"))
        if ended and not responses:
            ready: bool = any(row.handed_off for item in transfers for row in item.assignments)
            return 0, "episode_ready" if ready else "order_failed_before"
        return sum(item.ok for item in responses), next((item.reason for item in responses if not item.ok), "")

    def _cancelled_groups(self, action: OwnerAction) -> list[str]:
        """Return the groups of the cancelled runs that still wait for an explicit retry."""
        runs: frozenset[str] = frozenset(str(item.outcome.get("run_id")) for item in action.cancels)
        failed: frozenset[str] = self._failed_sources()
        return [
            group_id
            for request in self._state.requests
            if request.request_id in runs
            for group_id in request.group_ids
            if group_id in failed
        ]

    def _restore_deletions(
        self, request: ControlRequest, operations: tuple[PendingDeletion, ...], outcome: CommandOutcome
    ) -> ControlResponse | None:
        updated: dict[str, PendingDeletion] = {
            operation.operation_id: replace(operation, restore=operation.restore or _restore_intent(operation))
            for operation in operations
        }
        self._adopted_deletions.update(updated)
        candidate: WatchState = replace(
            self._state,
            pending_deletions=tuple(updated.get(item.operation_id, item) for item in self._state.pending_deletions),
        )
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        if refusal is not None:
            return refusal
        for operation in updated.values():
            self._deletion_retries.pop(operation.operation_id, None)
            self._deleting[operation.operation_id] = operation.set_id
            self._restoring.add(operation.operation_id)
            self._active_io += 1
            self._recycle_pool.submit(self._restore_set, operation)
        return None

    def _restore_conflict(self, operation: PendingDeletion, released: frozenset[str]) -> ControlResponse | None:
        group: LibrarySet | None = self._deletion_set(operation)
        if group is None or not operation.identities:
            return self._library_refusal("library_ownership_unknown")
        if self._shutting_down:
            return self._library_refusal("library_ownership_unknown")
        problem: str | None = self._ownership_problem(group, released)
        if problem is not None:
            return self._library_refusal(problem)
        return self._conflict((group.group_id, group.set_id), "", restoring=operation.operation_id)

    def _replace_deletion(self, operation: PendingDeletion) -> WatchState:
        return replace(
            self._state,
            pending_deletions=tuple(
                operation if item.operation_id == operation.operation_id else item
                for item in self._state.pending_deletions
            ),
        )

    def _restore_request(self, operation: PendingDeletion, outcome: RestoreOutcome) -> RestoreRequest:
        size, stamp = next((size, stamp) for name, size, stamp in operation.files if name == outcome.path)
        device, inode = next((device, inode) for name, device, inode in operation.identities if name == outcome.path)
        receipt: str | None = next((item.receipt for item in operation.outcomes if item.path == outcome.path), None)
        return RestoreRequest(
            self._service.workspace_root,
            outcome.path,
            outcome.staging,
            (size, stamp, device, inode),
            receipt,
            outcome.started,
        )

    def _restore_set(self, operation: PendingDeletion) -> None:
        groups: tuple[SourceGroup, ...] | None = None
        try:
            if self._restorer is not None:
                with self._restorer() as restore:
                    self._restore_files(operation, restore)
            groups = self._service.library_inventory()
        except AniShiftError, OSError, ValueError:
            logger.warning("Set restoration interrupted; persisted intent retained")
        finally:
            self._queue.put(partial(self._settle_restore, operation.operation_id, groups))

    def _restore_files(self, operation: PendingDeletion, restore: RestoreStep) -> None:
        if operation.restore is None:
            return
        for outcome in operation.restore.outcomes:
            result: RecycleResult = restore(self._restore_request(operation, outcome), True)
            if result.outcome == "restored" or result.reason == "restore_ready_bin":
                reconciled: RestoreOutcome = replace(
                    outcome,
                    status="restored" if result.outcome == "restored" else "prepared",
                    reason=result.reason,
                    started=result.outcome == "restored",
                )
                if reconciled != replace(outcome, reason=result.reason) and not self._on_owner(
                    partial(self._save_restore_outcome, operation.operation_id, reconciled)
                ):
                    return
            if result.outcome not in {"ready", "restored"}:
                self._on_owner(partial(self._finish_restore_file, operation.operation_id, outcome, result))
                return
        restored: tuple[RestoreOutcome, RecycleResult] | None = None
        try:
            for outcome in operation.restore.outcomes:
                admitted: bool = self._on_owner(
                    partial(self._begin_restore_file, operation.operation_id, outcome, restored)
                )
                restored = None
                if not admitted:
                    return
                result = restore(self._restore_request(operation, outcome), False)
                if result.outcome != "restored":
                    self._on_owner(partial(self._finish_restore_file, operation.operation_id, outcome, result))
                    return
                restored = (outcome, result)
        finally:
            if restored is not None:
                self._on_owner(partial(self._finish_restore_file, operation.operation_id, *restored))

    def _begin_restore_file(
        self, operation_id: str, outcome: RestoreOutcome, restored: tuple[RestoreOutcome, RecycleResult] | None
    ) -> bool:
        """Save the last restored result together with the next file in flight, before the next native effect."""
        if restored is None and self._shutting_down:
            return False
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        if operation is None or operation.restore is None:
            return False
        if restored is not None:
            operation = _with_restore_result(operation, *restored)
        admitted: bool = not self._shutting_down
        if admitted:
            operation = _with_restore_outcome(
                operation, replace(outcome, status="inflight", reason="restore_inflight", started=True)
            )
        saved: bool = self._save(self._replace_deletion(operation))
        if restored is not None:
            self._publish_state()
        return saved and admitted

    def _finish_restore_file(self, operation_id: str, outcome: RestoreOutcome, result: RecycleResult) -> bool:
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        saved: bool = (
            operation is not None
            and operation.restore is not None
            and self._save(self._replace_deletion(_with_restore_result(operation, outcome, result)))
        )
        self._publish_state()
        return saved

    def _save_restore_outcome(self, operation_id: str, outcome: RestoreOutcome) -> bool:
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        if operation is None or operation.restore is None:
            return False
        return self._save(self._replace_deletion(_with_restore_outcome(operation, outcome)))

    def _settle_restore(self, operation_id: str, groups: tuple[SourceGroup, ...] | None) -> None:
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        if groups is not None:
            self._project_ready(groups)
        if operation is not None and operation.restore is not None:
            complete: bool = all(item.status == "restored" for item in operation.restore.outcomes)
            self._save(
                self._replace_deletion(replace(operation, restore=replace(operation.restore, completed=complete)))
            )
            self.files_changed(
                DirectoryChange(
                    paths=tuple(self._service.workspace_root / name for name, _size, _stamp in operation.files),
                    reason="restore_completed",
                )
            )
        self._restoring.discard(operation_id)
        self._deleting.pop(operation_id, None)
        self._queue_inspection()
        self._active_io -= 1
        self._publish_state()

    def _retry_deletion(self, request: ControlRequest, released: frozenset[str] = frozenset()) -> ControlResponse:
        operation: PendingDeletion | None = self._deletion_by_id(_text(request.payload, "operation_id"))
        if operation is None or not self._deletion_retry_current(operation):
            return self._library_refusal("library_scope_changed")
        group: LibrarySet | None = self._deletion_set(operation)
        if group is None or operation.instance_id != self._instance_id:
            return self._library_refusal("library_scope_changed")
        refusal: ControlResponse | None = self._deletion_conflict(group, released)
        if refusal is not None:
            return refusal
        if not self._deletion_scope_matches(operation, group):
            return self._library_refusal("library_scope_changed")
        outcome: CommandOutcome = {"operation_id": operation.operation_id}
        refusal = self._commit(request, self._state, outcome)
        if refusal is not None:
            return refusal
        self._launch_deletion(operation)
        return ControlResponse.succeeded(outcome)

    def _deletion_retry_current(self, operation: PendingDeletion) -> bool:
        if operation.restore is not None and (
            operation.restore.unsettled or any(item.started for item in operation.restore.outcomes)
        ):
            return False
        with self._previews_lock:
            version: int | None = self._deletion_retries.get(operation.operation_id)
        if version is None or operation.instance_id != self._instance_id:
            return False
        group: LibrarySet | None = self._deletion_set(operation)
        if group is None:
            return False
        with self._previews_lock:
            if max(self._reconciled_version, self._group_versions.get(group.group_id, 0)) > version:
                return False
        return self._deletion_scope_matches(operation, group, verify_files=False)

    def _launch_deletion(self, operation: PendingDeletion) -> None:
        self._deletion_retries.pop(operation.operation_id, None)
        self._deletion_stops.pop(operation.operation_id, None)
        self._deleting[operation.operation_id] = operation.set_id
        with self._previews_lock:
            self._deletion_scopes.setdefault(
                operation.operation_id,
                frozenset(self._service.workspace_root / name for name, _size, _stamp in operation.files),
            )
            self._deletion_dirty.setdefault(operation.operation_id, set())
        self._active_io += 1
        self._recycle_pool.submit(self._recycle_set, operation.operation_id)
        logger.info("Confirmed set recycling admitted", files=len(operation.files))
        self._publish_state()

    def _recycle_set(self, operation_id: str) -> None:
        groups: tuple[SourceGroup, ...] | None = None
        try:
            if self._recycler is not None:
                with self._recycler() as recycle:
                    self._recycle_files(operation_id, recycle)
            groups = self._service.library_inventory()
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning(
                "Set recycling interrupted; durable in-flight evidence retained", error_class=type(problem).__name__
            )
        finally:
            self._queue.put(partial(self._settle_deletion, operation_id, groups))

    def _recycle_files(self, operation_id: str, recycle: RecycleStep) -> None:
        recycled: tuple[str, RecycleResult] | None = None
        waits: Iterator[float] = iter(HELD_RETRY_DELAYS_S)
        try:
            while True:
                groups: tuple[SourceGroup, ...] = self._service.library_inventory()
                acquisitions: tuple[AcquisitionConfirmation, ...] = self._on_owner(lambda: self._state.acquisitions)
                released: frozenset[str] = self._read_released(acquisitions)
                following: tuple[LibraryFileIdentity, bool] | DeletionStop = self._on_owner(
                    partial(self._begin_deletion_file, operation_id, groups, released, recycled)
                )
                recycled = None
                if isinstance(following, DeletionStop):
                    if following is DeletionStop.BUSY and self._waits_for_file(waits):
                        continue
                    return
                item, last = following
                result: RecycleResult = recycle(
                    self._service.workspace_root / item.path, (item.size, item.modified_ns, item.device, item.inode)
                )
                if result.outcome == "recycled" and not last:
                    recycled = (item.path, result)
                    waits = iter(HELD_RETRY_DELAYS_S)
                    continue
                self._on_owner(partial(self._finish_deletion_file, operation_id, item.path, result))
                if result.outcome != "refused" or result.reason != RECYCLE_HELD or not self._waits_for_file(waits):
                    return
        finally:
            if recycled is not None:
                self._on_owner(partial(self._finish_deletion_file, operation_id, *recycled))

    def _waits_for_file(self, waits: Iterator[float]) -> bool:
        """Wait before the next look at a file another program holds, or answer that the waiting is over."""
        delay: float | None = next(waits, None)
        return delay is not None and not self._stopping.wait(delay)

    def _deletion_scope_matches(
        self, operation: PendingDeletion, group: LibrarySet, *, verify_files: bool = True
    ) -> bool:
        if not operation.identities or any(
            item.status in {DeletionStatus.INFLIGHT, DeletionStatus.UNCERTAIN} for item in operation.outcomes
        ):
            return False
        identities: dict[str, tuple[int, int]] = {name: (device, inode) for name, device, inode in operation.identities}
        expected: dict[str, LibraryFileIdentity] = {
            name: LibraryFileIdentity(name, size, stamp, *identities[name])
            for name, size, stamp in operation.files
            if name not in operation.recycled
        }
        with self._previews_lock:
            dirty: set[Path] = self._deletion_dirty.get(operation.operation_id, set())
            if any(self._service.workspace_root / name in dirty for name in expected):
                return False
        current: dict[str, LibraryFileIdentity] = {
            item.path: item.identity for item in group.files if item.identity is not None
        }
        return current == expected and (
            not verify_files
            or all(file_identity(self._service.workspace_root, name) == identity for name, identity in expected.items())
        )

    def _begin_deletion_file(
        self,
        operation_id: str,
        groups: tuple[SourceGroup, ...],
        released: frozenset[str],
        recycled: tuple[str, RecycleResult] | None,
    ) -> tuple[LibraryFileIdentity, bool] | DeletionStop:
        """Save the last recycled result with the next file in flight, telling whether that file is the last one."""
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        if operation is None:
            return DeletionStop.MISSING
        if recycled is not None:
            operation = self._recorded_deletion(operation, *recycled)
        following: tuple[LibraryFileIdentity, bool] | DeletionStop = self._next_deletion_file(
            operation, groups, released
        )
        if isinstance(following, DeletionStop):
            self._deletion_stops[operation_id] = following
            if recycled is None:
                return following
        else:
            self._deletion_stops.pop(operation_id, None)
            operation = _with_deletion_outcome(
                operation, DeletionOutcome(following[0].path, DeletionStatus.INFLIGHT, "recycle_inflight")
            )
        saved: bool = self._save(self._replace_deletion(operation))
        if recycled is not None:
            logger.info("Native recycle file result recorded", outcome=recycled[1].outcome, saved=saved)
            self._publish_state()
        if not saved:
            self._deletion_stops[operation_id] = DeletionStop.UNSAVED
            return DeletionStop.UNSAVED
        return following

    def _next_deletion_file(
        self,
        operation: PendingDeletion,
        groups: tuple[SourceGroup, ...],
        released: frozenset[str],
    ) -> tuple[LibraryFileIdentity, bool] | DeletionStop:
        if self._shutting_down:
            return DeletionStop.SHUTTING_DOWN
        group: LibrarySet | None = (
            self._deletion_set(operation)
            if unrecorded_group(operation.set_id) is not None
            else self._projected_set(operation.set_id, groups)
        )
        files: tuple[LibraryFileIdentity, ...] = tuple(
            item.identity for item in (() if group is None else group.files) if item.identity is not None
        )
        if group is None or not files:
            return DeletionStop.MISSING
        if not self._deletion_scope_matches(operation, group):
            return DeletionStop.CHANGED
        if self._ownership_problem(group, released) is not None:
            return DeletionStop.HELD
        if any(not source_is_available(self._service.workspace_root / item.path) for item in files):
            return DeletionStop.BUSY
        return files[0], len(files) == 1

    def _recorded_deletion(self, operation: PendingDeletion, path: str, result: RecycleResult) -> PendingDeletion:
        with self._previews_lock:
            if result.outcome == "refused" and self._service.workspace_root / path in self._deletion_dirty.get(
                operation.operation_id, set()
            ):
                result = RecycleResult("uncertain", "library_scope_changed", result.receipt)
        return _with_deletion_outcome(
            operation, DeletionOutcome(path, DeletionStatus(result.outcome), result.reason, result.receipt)
        )

    def _finish_deletion_file(self, operation_id: str, path: str, result: RecycleResult) -> bool:
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        if operation is None:
            return False
        saved: bool = self._save(self._replace_deletion(self._recorded_deletion(operation, path, result)))
        if not saved:
            self._deletion_stops[operation_id] = DeletionStop.UNSAVED
        logger.info("Native recycle file result recorded", outcome=result.outcome, saved=saved)
        self._publish_state()
        return saved

    def _settle_deletion(self, operation_id: str, groups: tuple[SourceGroup, ...] | None) -> None:
        if groups is not None:
            self._project_ready(groups)
        self._deleting.pop(operation_id, None)
        self._active_io -= 1
        operation: PendingDeletion | None = self._deletion_by_id(operation_id)
        if operation is not None:
            self._record_deletion_history(operation)
            self._report_deletion_stop(operation)
            self._forget_deleted(operation)
        self._tell_left_files()
        paths: tuple[Path, ...] = tuple(
            self._service.workspace_root / item.path
            for item in (() if operation is None else operation.outcomes)
            if item.status is not DeletionStatus.REFUSED
        )
        if paths:
            self.files_changed(DirectoryChange(paths=paths, reason="recycle_completed"))
        self._queue_inspection()
        if (
            operation is not None
            and len(operation.recycled) != len(operation.files)
            and not any(
                item.status in {DeletionStatus.INFLIGHT, DeletionStatus.UNCERTAIN} for item in operation.outcomes
            )
        ):
            with self._previews_lock:
                self._deletion_retries[operation_id] = self._file_version
        if operation_id in self._deletion_retries:
            with self._previews_lock:
                if operation is not None and any(
                    self._service.workspace_root / name in self._deletion_dirty.get(operation_id, set())
                    for name, _size, _stamp in operation.files
                    if name not in operation.recycled
                ):
                    self._deletion_retries.pop(operation_id, None)
        if operation_id not in self._deletion_retries:
            with self._previews_lock:
                self._deletion_scopes.pop(operation_id, None)
                self._deletion_dirty.pop(operation_id, None)
        self._publish_state()

    def _forget_deleted(self, operation: PendingDeletion) -> None:
        """Drop a wholly recycled group before the next inspection, so nothing shows or repeats its work meanwhile."""
        group_id: str | None = unrecorded_group(operation.set_id)
        if self._library is not None and group_id is not None and len(operation.recycled) == len(operation.files):
            self._library = replace(
                self._library, groups=tuple(item for item in self._library.groups if item.group_id != group_id)
            )

    def _report_deletion_stop(self, operation: PendingDeletion) -> None:
        reason: str | None = deletion_problem(operation, self._deletion_stops)
        if reason is None:
            return
        left: int = len(operation.files) - len(operation.recycled)
        logger.warning("Set recycling stopped", reason=reason, left=left, files=len(operation.files))
        if not self._panels:
            name: str = _published_stem(operation.files[0][0])
            self._left_files.append(left_after_deletion(name, left, len(operation.files)))

    def _tell_left_files(self) -> None:
        """Send one notification about everything that stayed on disk, once the last running removal has ended."""
        if self._left_files and not self._deleting and not self._recycling:
            message: str = left_notice(self._left_files)
            self._left_files.clear()
            self._publish_notification(_ATTENTION_TITLE, sanitize_event_message(message) or "Materiał", None)

    def _validate_deletion(
        self, request: ControlRequest, group: LibrarySet, files: tuple[LibraryFileIdentity, ...]
    ) -> ControlResponse:
        stored: tuple[DeletionPreview, str | None, int] | None = self._deletion_previews.get(
            str(request.payload.get("preview_id", ""))
        )
        if stored is None or stored[1] != request.session_id or request.instance_id != self._instance_id:
            return self._library_refusal("library_scope_changed")
        preview: DeletionPreview = stored[0]
        with self._previews_lock:
            changed: bool = max(self._replaced_version, self._group_versions.get(group.group_id, 0)) > stored[2]
        if (
            changed
            or preview.set_id != group.set_id
            or preview.files != files
            or any(file_identity(self._service.workspace_root, item.path) != item for item in files)
        ):
            return self._library_refusal("library_scope_changed")
        return ControlResponse.succeeded(encode_view(preview))

    @staticmethod
    def _library_refusal(reason: str) -> ControlResponse:
        return ControlResponse.refused(ControlErrorCode.REFUSED, "The library operation is unavailable", reason=reason)

    def _pausing(self) -> bool:
        if self._state.policy.auto_enabled:
            return False
        if not any(
            item.manual and (self._observed_transfer(item) or _transfer_action(item))
            for item in self._state.acquisitions
        ):
            return self._settling() or self._transfers_at is not None
        active: frozenset[str] = frozenset(self._service.active_run_ids())
        return (
            any(item.automatic and item.request_id in active for item in self._state.requests)
            or any(_transfer_action(item) for item in self._state.acquisitions if not item.manual)
            or (self._completion_inflight and any(not item.manual for item in self._pending_completion()))
        )

    def _pause_incomplete(self) -> bool:
        """Answer whether this pause reached its boundary leaving a transfer it could not stop."""
        return not self._state.policy.auto_enabled and any(_unstopped_pause(item) for item in self._state.acquisitions)

    def _settling(self) -> bool:
        """Answer whether any started work, accounting or owned I/O has still not reached its boundary."""
        return bool(
            self._pending
            or self._service.active_run_ids()
            or self._inspecting
            or self._active_io
            or self._ready_inflight
            or any(_transfer_action(item) for item in self._state.acquisitions)
        )

    def _set_auto(self, request: ControlRequest) -> ControlResponse:
        enabled: bool | None = _flag(request.payload, "enabled")
        if enabled is None:
            return _invalid("A switch command needs an `enabled` flag")
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        changed: bool = enabled != self._state.policy.auto_enabled
        policy = replace(self._state.policy, auto_enabled=enabled)
        candidate: WatchState = replace(self._state, policy=policy)
        if changed:
            candidate = self._resumed_transfers(candidate) if enabled else self._stopped_transfers(candidate)
        outcome: dict[str, str | int | bool | None] = {"auto_enabled": enabled}
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        if refusal is not None:
            return refusal
        self._service.set_background_admission(enabled)
        if changed and not enabled:
            self._pause_work()
        elif changed:
            self._resume_work()
        self._refresh_automatic()
        self._schedule_subscriptions()
        self._publish_state()
        return ControlResponse.succeeded(outcome)

    def _pause_work(self) -> None:
        """Hold automation while explicit user orders keep their admission and transfer lifecycle."""
        self._settle_at = None
        self._inspection_at = None
        self._schedule_transfers()
        logger.info("Automation paused", transfers=len(self._state.pause_owned_transfers))

    def _resume_work(self) -> None:
        """Take up exactly the work this pause stopped, without reviving separately disabled entries."""
        self._step_retries.retain(())
        if self._transfers is not None:
            self._transfers.reset_clock()
        self._prepare_transfers()
        self._schedule_transfers()
        if self._library is None:
            self.files_changed(DirectoryChange(reconcile=True, reason="resume"))
        elif self._library.pending_paths:
            self._inspect_changes()
        else:
            self._restore_paused()
        logger.info("Automation resumed")

    def _stopped_transfers(self, state: WatchState) -> WatchState:
        """Record the stop of every own transfer the client last showed working and this pause did not stop yet."""
        owned: frozenset[str] = frozenset(state.pause_owned_transfers)
        paused: tuple[str, ...] = tuple(item for item in self._working_transfers(state) if item not in owned)
        if not paused:
            return state
        stopped: frozenset[str] = frozenset(paused)
        acquisitions: list[AcquisitionConfirmation] = []
        for item in state.acquisitions:
            if item.manual:
                acquisitions.append(item)
                continue
            updated: AcquisitionConfirmation = item
            terminal: bool = item.state in {AcquisitionState.COMPLETE, AcquisitionState.FAILED}
            unsent_resume: bool = item.requested_action == "resume" and item.action_pending and not item.action_sent
            if terminal and unsent_resume:
                updated = replace(item, requested_action=None, action_id=None, action_pending=False, action_sent=False)
            elif not terminal and item.info_hash in stopped:
                updated = replace(
                    item,
                    requested_action="stop",
                    action_id=f"{_PAUSE_ACTION}-{token_hex(_ID_BYTES)}",
                    action_pending=True,
                    action_sent=unsent_resume,
                )
            acquisitions.append(updated)
        return replace(
            state, acquisitions=tuple(acquisitions), pause_owned_transfers=(*state.pause_owned_transfers, *paused)
        )

    def _pause_ownership(self, state: WatchState) -> WatchState:
        """Stop each automatic transfer working in a pause and take up each pause-stopped one that became manual."""
        stopped: WatchState = self._stopped_transfers(state)
        paused: frozenset[str] = frozenset(stopped.pause_owned_transfers)
        manual: frozenset[str] = frozenset(
            item.operation_id
            for item in stopped.acquisitions
            if item.manual and _resumable(item, paused, frozenset({item.subscription_id or ""}))
        )
        if not manual:
            return stopped
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            replace(
                item,
                requested_action="resume",
                action_id=f"resume-{token_hex(_ID_BYTES)}",
                action_pending=True,
                action_sent=False,
            )
            if item.operation_id in manual
            else item
            for item in stopped.acquisitions
        )
        resumed: frozenset[str] = frozenset(item.info_hash for item in acquisitions if item.operation_id in manual)
        owned: tuple[str, ...] = tuple(item for item in stopped.pause_owned_transfers if item not in resumed)
        return replace(stopped, acquisitions=acquisitions, pause_owned_transfers=owned)

    def _resumed_transfers(self, state: WatchState) -> WatchState:
        """Take up only the transfers this pause stopped that still carry an active order."""
        paused: frozenset[str] = frozenset(state.pause_owned_transfers)
        if not paused:
            return state
        enabled: frozenset[str] = frozenset(
            identity
            for record in state.subscriptions
            if not record.paused
            for identity in (record.subscription_id, *record.merged_from)
        )
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            replace(
                item,
                requested_action="resume",
                action_id=f"resume-{token_hex(_ID_BYTES)}",
                action_pending=True,
                action_sent=False,
            )
            if _resumable(item, paused, enabled)
            else item
            for item in state.acquisitions
        )
        return replace(state, acquisitions=acquisitions, pause_owned_transfers=_unfinished_pause_stops(state))

    def _finish_pause_restore(self) -> None:
        """Take up a transfer whose pause stop only reached the client after the resume had been recorded."""
        if not self._state.pause_owned_transfers or not self._state.policy.auto_enabled:
            return
        candidate: WatchState = self._resumed_transfers(self._state)
        if candidate != self._state:
            self._save(candidate)

    def _working_transfers(self, state: WatchState) -> tuple[str, ...]:
        return tuple(
            item.info_hash
            for item in state.acquisitions
            if (
                item.state is AcquisitionState.ACCEPTED
                or (_transfer_action(item) and item.requested_action == "resume")
            )
            and item.requested_action not in {"stop", "cancel"}
            and (not item.selective or item.applied_revision > 0)
            and not item.manual
        )

    def _restore_paused(self) -> None:
        if self._shutting_down or self._library is None:
            return
        active: frozenset[str] = frozenset(self._service.active_run_ids())
        paused: tuple[ProcessingRequest, ...] = tuple(
            item
            for item in self._state.requests
            if item.state is RequestState.PAUSED
            and item.request_id not in active
            and item.request_id not in self._held_runs
            and (self._state.policy.auto_enabled or not item.automatic)
        )
        if not paused or self._recovering:
            return
        self._recovering = True
        self._active_io += 1
        self._pool.submit(self._restore_runs, paused)

    def _set_directory_auto(self, request: ControlRequest) -> ControlResponse:
        directory: str | None = _text(request.payload, "directory", allow_empty=True)
        exception: object = request.payload.get("enabled")
        if directory is None or (exception is not None and not isinstance(exception, bool)):
            return _invalid("A directory exception needs a `directory` and a boolean or null `enabled`")
        exceptions: dict[str, bool] = dict(self._state.policy.directory_exceptions)
        if exception is None:
            exceptions.pop(directory, None)
        else:
            exceptions[directory] = exception
        policy = replace(self._state.policy, directory_exceptions=exceptions)
        outcome: dict[str, str | int | bool | None] = {"directory": directory, "enabled": exception}
        refusal: ControlResponse | None = self._commit(request, replace(self._state, policy=policy), outcome)
        if refusal is not None:
            return refusal
        self._refresh_automatic()
        self._publish_state()
        return ControlResponse.succeeded(outcome)

    # ── Reservations ──────────────────────────────────────────────────────────

    def _reserve(self, request: ControlRequest) -> ControlResponse:
        client_id: str | None = _text(request.payload, "client_id")
        group_ids: tuple[str, ...] | None = _identifiers(request.payload, "group_ids")
        if client_id is None or group_ids is None:
            return _invalid("A reservation needs a `client_id` and `group_ids`")
        if self._deleting_groups().intersection(group_ids):
            return self._library_refusal("library_deleting")
        moment: str = self._now()
        candidate: WatchState = self._state
        resumable: frozenset[str] = frozenset(
            item.request_id
            for item in candidate.requests
            if item.state is RequestState.PAUSED
            and set(item.group_ids) == set(group_ids)
            and item.request_id not in self._service.active_run_ids()
        )
        for group_id in group_ids:
            held: WatchState | None = reserve(
                replace(
                    candidate, requests=tuple(item for item in candidate.requests if item.request_id not in resumable)
                ),
                Reservation(
                    group_id=group_id,
                    fingerprint=self._previewed_fingerprint(group_id),
                    client_id=client_id,
                    reserved_at=moment,
                ),
            )
            if held is None:
                return _reservation_refusal(candidate, group_id, client_id)
            candidate = replace(held, requests=candidate.requests)
        outcome: dict[str, str | int | bool | None] = {"reserved": len(group_ids)}
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        return refusal if refusal is not None else ControlResponse.succeeded(outcome)

    def _release(self, request: ControlRequest) -> ControlResponse:
        client_id: str | None = _text(request.payload, "client_id")
        group_ids: tuple[str, ...] | None = _identifiers(request.payload, "group_ids")
        if client_id is None or group_ids is None:
            return _invalid("A release needs a `client_id` and `group_ids`")
        candidate: WatchState = self._state
        for group_id in group_ids:
            candidate = release(candidate, group_id, client_id)
        with self._previews_lock:
            self._previews = {
                key: preview
                for key, preview in self._previews.items()
                if preview.client_id != client_id or not set(group_ids).intersection(preview.fingerprints)
            }
        outcome: dict[str, str | int | bool | None] = {"released": len(group_ids)}
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        if refusal is None:
            self._refresh_automatic()
        return refusal if refusal is not None else ControlResponse.succeeded(outcome)

    # ── Preview and start ─────────────────────────────────────────────────────

    def _resume_preview(self, request: ControlRequest) -> ControlResponse:
        group_ids: tuple[str, ...] | None = _identifiers(request.payload, "group_ids")
        if not group_ids:
            return _invalid("A resume preview needs selected groups")
        saved: ProcessingRequest | None = self._on_owner(
            lambda: next(
                (
                    item
                    for item in reversed(self._state.requests)
                    if set(item.group_ids) == set(group_ids)
                    and item.state in {RequestState.PARTIAL, RequestState.FAILED, RequestState.PAUSED}
                    and item.request_id not in self._service.active_run_ids()
                ),
                None,
            )
        )
        if saved is None:
            return _invalid("No unfinished run matches the selected scope")
        return self._preview(
            replace(
                request,
                payload={
                    **request.payload,
                    "resume_run_id": saved.request_id,
                    "source_selection": saved.source_selection.value,
                    "rebuild": encode_view(saved.rebuild) if saved.rebuild is not None else None,
                },
            )
        )

    def _register_external(self, request: ControlRequest) -> ControlResponse:
        client_id: str | None = _text(request.payload, "client_id")
        group_id: str | None = _text(request.payload, "group_id")
        path: str | None = _text(request.payload, "path")
        if client_id is None or group_id is None or path is None:
            return _invalid("External registration needs a client, a group and a path")
        if not self._on_owner(
            lambda: any(item.group_id == group_id and item.client_id == client_id for item in self._state.reservations)
        ):
            return _refuse(RefusalReason.NOT_RESERVED)
        token: EventCancellationToken = EventCancellationToken()
        identity: str = request.session_id or client_id
        with self._previews_lock:
            if identity in self._closed_sessions:
                return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
            self._source_checks[identity] = token
        try:
            return self._register_source(request, group_id, Path(path), token)
        finally:
            with self._previews_lock:
                self._source_checks.pop(identity, None)

    def _register_source(
        self, request: ControlRequest, group_id: str, path: Path, token: EventCancellationToken
    ) -> ControlResponse:
        updated: InspectedSourceGroup
        if request.payload.get("kind") == "subtitle":
            language: str | None = _text(request.payload, "language")
            updated = self._service.register_external_subtitle(group_id, path, language, cancel=token)
        elif request.payload.get("kind") == "audio":
            role: ExternalAudioRole = ExternalAudioRole(str(request.payload.get("role")))
            updated = self._service.register_external_audio(group_id, path, role, cancel=token)
        else:
            return _invalid("External registration needs a subtitle or audio kind")
        with self._previews_lock:
            self._previews = {
                key: preview for key, preview in self._previews.items() if group_id not in preview.fingerprints
            }
        return ControlResponse.succeeded(encode_view(updated))

    def _preview(self, request: ControlRequest) -> ControlResponse:
        with self._previews_lock:
            version: int = self._file_version
        client_id: str | None = _text(request.payload, "client_id")
        origin: RequestOrigin | None = _origin(request.payload)
        selection: SourceSelection | None = _selection(request.payload)
        if client_id is None or origin is None or selection is None:
            return _invalid("A preview needs a `client_id`, a known `origin` and `source_selection`")
        recipes: RecipePreferences = self._state.recipes
        shape: tuple[object, ...] = _graph_shape(self._service.run_settings())
        planned: _Planned | None = self._plan(request, selection, recipes)
        if planned is None:
            return ControlResponse.refused(ControlErrorCode.INVALID_PAYLOAD, _NOT_PLANNABLE)
        plan, groups, rebuild, fresh = planned
        preview = _Preview(
            preview_id=f"preview-{token_hex(_ID_BYTES)}",
            client_id=client_id,
            plan=plan,
            groups=groups,
            fingerprints={group.group_id: _group_fingerprint(group) for group in groups},
            products=frozenset(
                product for group in plan.groups for product in group.intent.products.requested_products
            ),
            origin=origin,
            source_selection=selection,
            session_id=request.session_id,
            rebuild=rebuild,
            shape=shape,
            file_version=version,
            resume_run_id=_text(request.payload, "resume_run_id"),
            recipe=recipes,
            fresh=fresh,
        )
        with self._previews_lock:
            if request.session_id is not None and request.session_id not in self._sessions:
                return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
            if self._preview_changed(preview):
                return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
            self._previews = {key: value for key, value in self._previews.items() if value.client_id != client_id}
            self._previews[preview.preview_id] = preview
        return ControlResponse.succeeded(
            {
                "preview_id": preview.preview_id,
                "instance_id": self._instance_id,
                "can_execute": plan.can_execute,
                "groups": _product_projection(plan),
                "preview": encode_view(preview_plan(plan, preview.preview_id, self._instance_id)),
            }
        )

    def _plan(
        self,
        request: ControlRequest,
        selection: SourceSelection,
        recipes: RecipePreferences,
    ) -> _Planned | None:
        try:
            payload: Mapping[str, object] = request.payload
            workspace: InspectedWorkspace = self._service.discover()
            resume_id: str | None = _text(payload, "resume_run_id")
            if resume_id is not None:
                if self._on_owner(lambda: resume_id in self._service.active_run_ids()):
                    return None
                journal: RunJournal = RunJournal.load(self._store.run_path(resume_id))
                selected: dict[str, InspectedSourceGroup] = {group.group_id: group for group in workspace.groups}
                if set(_identifiers(payload, "group_ids") or ()) != {group.group_id for group in journal.plan.groups}:
                    return None
                rebuild: RebuildRequest | None = (
                    decode_intent(RebuildRequest, payload["rebuild"]) if payload.get("rebuild") is not None else None
                )
                resumed: tuple[InspectedSourceGroup, ...] = tuple(
                    selected[group.group_id] for group in journal.plan.groups
                )
                fresh: ExecutionPlan = self._service.replan(
                    resumed, journal.plan, done=journal.done, rebuild=rebuild, published=self._published_products()
                )
                journal.rebase(fresh)
                return journal.plan, resumed, rebuild, fresh
            registrations: tuple[dict[str, object], ...] = _external_sources(payload)
            for entry in registrations:
                registered: ControlResponse = self._register_external(
                    replace(request, payload={**entry, "client_id": payload.get("client_id")})
                )
                if not registered.ok:
                    return None
            if registrations:
                workspace = self._service.discover()
            groups: tuple[InspectedSourceGroup, ...] = _requested_groups(workspace, payload)
            rebuild = decode_intent(RebuildRequest, payload["rebuild"]) if payload.get("rebuild") is not None else None
            plan: ExecutionPlan = self._plan_selection(payload, groups, selection, rebuild, recipes)
        except (AniShiftError, OSError, KeyError, TypeError, ValueError) as problem:
            logger.warning("A preview could not be planned", error_class=type(problem).__name__)
            return None
        return plan, groups, rebuild, None

    def _plan_selection(
        self,
        payload: Mapping[str, object],
        groups: tuple[InspectedSourceGroup, ...],
        selection: SourceSelection,
        rebuild: RebuildRequest | None,
        recipes: RecipePreferences,
    ) -> ExecutionPlan:
        if selection is SourceSelection.MANUAL:
            entries: object = payload.get("intents")
            if not isinstance(entries, list) or rebuild is not None:
                msg = "Manual selection requires group intents and cannot carry Auto rebuilds"
                raise ValueError(msg)
            intents: tuple[GroupIntent, ...] = tuple(decode_intent(GroupIntent, item) for item in entries)
            if {intent.group_id for intent in intents} != {group.group_id for group in groups} or any(
                intent.mode is not RunMode.MANUAL for intent in intents
            ):
                msg = "Manual intents must match the selected groups"
                raise ValueError(msg)
            return self._service.plan_manual(
                self._recovered_intents(intents),
                published=self._published_products(),
            )
        if "intents" in payload:
            msg = "Automatic selection cannot carry manual intents"
            raise ValueError(msg)
        preset_id: str | None = _text(payload, "preset_id")
        preset: AutoPreset = (
            decode_intent(AutoPreset, payload["preset"])
            if "preset" in payload
            else self._service.get_preset(preset_id or self._service.default_preset_id())
        )
        return self._service.plan_auto(
            tuple(group.group_id for group in groups),
            preset,
            rebuild=rebuild,
            recipes=recipes,
            targets=self._recorded_targets(),
            published=self._published_products(),
        )

    def _accepted_recipe(self, request_id: str) -> RecipePreferences | None:
        """Return the recipe one accepted order was planned with, never the preferences of a later moment."""
        return next(
            (item.recipe for item in self._state.requests if item.request_id == request_id),
            None,
        )

    def _published_products(self) -> frozenset[Path]:
        """Return the files this program is proven to have published and which still hold the bytes it wrote."""
        root: Path = self._service.workspace_root
        proven: set[Path] = set()
        for item in self._state.products:
            path: Path = root / item.path
            if item.size >= 0 and (item.size, item.modified_ns) == _file_identity(path):
                proven.add(path)
        return frozenset(proven)

    def _recorded_targets(self) -> dict[str, WorkflowTarget]:
        """Return the target every finished set was accepted for, because ``ready`` names no target of its own."""
        return {item.group_id: item.target for item in self._state.ready_groups}

    def _recorded_library(self, workspace: InspectedWorkspace) -> InspectedWorkspace:
        """Return the library where every finished set names the target it was accepted for, not its new folder."""
        recorded: dict[str, WorkflowTarget] = self._recorded_targets()
        if not recorded:
            return workspace
        return replace(
            workspace,
            groups=tuple(_group_with_target(group, recorded.get(group.group_id)) for group in workspace.groups),
        )

    def _discover_page(self, request: ControlRequest) -> ControlResponse:
        offset: object = request.payload.get("offset")
        if type(offset) is not int or offset < 0:
            return _invalid("A discovery page needs a non-negative integer `offset`")
        inspected: InspectedWorkspace = self._service.discover()
        recorded: dict[str, WorkflowTarget] = self._recorded_targets()
        cached: tuple[InspectedWorkspace, dict[str, WorkflowTarget], EncodedWorkspace] | None = self._discovered
        if cached is None or cached[0] is not inspected or cached[1] != recorded:
            cached = (inspected, recorded, encode_workspace(self._recorded_library(inspected)))
            self._discovered = cached
        return ControlResponse.succeeded(encode_view(workspace_page(cached[2], offset)))

    def _recovered_intents(self, intents: tuple[GroupIntent, ...]) -> tuple[GroupIntent, ...]:
        """Restore the target of a finished set from its record, because ``ready`` names no target of its own."""
        recorded: dict[str, WorkflowTarget] = self._recorded_targets()
        return tuple(
            intent
            if intent.target is not None or intent.group_id not in recorded
            else replace(intent, target=recorded[intent.group_id])
            for intent in intents
        )

    def _start(self, request: ControlRequest) -> ControlResponse:
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        client_id: str | None = _text(request.payload, "client_id")
        preview_id: str | None = _text(request.payload, "preview_id")
        if client_id is None or preview_id is None:
            return _invalid("A start needs a `client_id` and a `preview_id`")
        with self._previews_lock:
            preview: _Preview | None = self._previews.get(preview_id)
        if preview is not None and preview.session_id != request.session_id:
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
        refusal: ControlResponse | None = self._unstartable(preview, client_id)
        if refusal is not None or preview is None:
            return refusal if refusal is not None else _invalid(_UNKNOWN_PREVIEW)
        return self._admit(request, preview, tuple(group.group_id for group in preview.groups), client_id)

    def _unstartable(self, preview: _Preview | None, client_id: str) -> ControlResponse | None:
        if preview is None:
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _UNKNOWN_PREVIEW)
        if preview.client_id != client_id:
            return _refuse(RefusalReason.FOREIGN_PREVIEW)
        with self._previews_lock:
            changed: bool = self._preview_changed(preview)
        if not preview.plan.can_execute:
            return ControlResponse.refused(ControlErrorCode.INVALID_PAYLOAD, _NOT_PLANNABLE)
        if changed or any(
            _group_fingerprint(group) != preview.fingerprints[group.group_id] for group in preview.groups
        ):
            with self._previews_lock:
                self._previews.pop(preview.preview_id, None)
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
        return self._conflict(
            tuple(group.group_id for group in preview.groups), client_id, excluding=preview.resume_run_id
        )

    def _preview_changed(self, preview: _Preview) -> bool:
        return self._reconciled_version > preview.file_version or any(
            self._group_versions.get(group.group_id, 0) > preview.file_version for group in preview.groups
        )

    def _admit(
        self,
        request: ControlRequest,
        preview: _Preview,
        group_ids: tuple[str, ...],
        client_id: str,
    ) -> ControlResponse:
        if _graph_shape(self._service.run_settings()) != preview.shape:
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _RESHAPED_PREVIEW)
        run_id: str = preview.resume_run_id or f"run-{token_hex(_ID_BYTES)}"
        previous: ProcessingRequest | None = next(
            (item for item in self._state.requests if item.request_id == run_id), None
        )
        if preview.resume_run_id is not None and (
            previous is None or previous.state is RequestState.SUCCEEDED or run_id in self._service.active_run_ids()
        ):
            return _refuse(RefusalReason.NOT_RESUMABLE)
        finished: frozenset[str] = frozenset() if previous is None else self._succeeded_groups(previous)
        journal: RunJournal
        if previous is None:
            journal = RunJournal.create(
                self._store.run_path(run_id), preview.plan, run_tmp_dir(self._service.workspace_root, run_id)
            )
        else:
            journal = RunJournal.load(self._store.run_path(run_id))
            if preview.fresh is None:
                return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
            journal.rebase(preview.fresh)
            if journal.plan.tasks != preview.plan.tasks:
                return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _STALE_PREVIEW)
            journal.persist()
        generation: int = (
            1 if previous is None else previous.generation if preview.recovering else previous.generation + 1
        )
        accepted = ProcessingRequest(
            request_id=run_id,
            generation=generation,
            group_ids=group_ids,
            fingerprints=dict(preview.fingerprints),
            origin=preview.origin,
            source_selection=preview.source_selection,
            rebuild=preview.rebuild,
            state=RequestState.ACCEPTED,
            attempts=previous.attempts + (1 if preview.retry else 0)
            if previous is not None and preview.recovering
            else generation,
            accepted_at=self._now(),
            intents=tuple(group.intent for group in journal.plan.groups),
            automatic=preview.automatic,
            recipe=previous.recipe if previous is not None else preview.recipe,
        )
        accepted = with_interruptions(accepted, preview.interruptions)
        candidate: WatchState = record_request(self._state, accepted, finished=finished)
        for group_id in group_ids:
            candidate = release(candidate, group_id, client_id)
        outcome: dict[str, str | int | bool | None] = {"run_id": run_id, "groups": len(group_ids)}
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        if refusal is not None:
            return refusal
        with self._previews_lock:
            self._previews.pop(preview.preview_id, None)
        self._pending[run_id] = preview.products
        self._run_groups[run_id] = preview.groups
        self._run_results.pop(run_id, None)
        self._inspected_journals.pop(run_id, None)
        self._run_products[run_id] = {artifact.artifact_id: artifact for artifact in preview.plan.artifacts}
        with self._progress_lock:
            self._run_views[run_id] = RunProgressSnapshot(
                run_id,
                preview_plan(preview.plan, preview.preview_id, self._instance_id),
                {
                    group.group_id: next(
                        (
                            artifact.path.name
                            for artifact in preview.plan.artifacts
                            if artifact.group_id == group.group_id
                            and artifact.path is not None
                            and artifact.lifetime is ArtifactLifetime.SOURCE
                            and (source_name := classify_artifact(artifact.path, group.source.route)) is not None
                            and source_name.is_primary
                        ),
                        group.source.stem,
                    )
                    for group in preview.groups
                },
            )
            self._run_events[run_id] = {}
            self._failure_codes[run_id] = {}
        submitted: bool = False
        try:
            handle: RunHandle = self._service.submit_plan(
                without_groups(journal.plan, preview.idle),
                _OwnerSink(self._publish_event),
                origin=preview.origin,
                run_id=run_id,
                automatic=preview.automatic,
                journal=journal,
                resume=previous is not None and run_tmp_dir(self._service.workspace_root, run_id).exists(),
            )
            submitted = True
        finally:
            if not submitted:
                self._pending.pop(run_id, None)
                self._run_groups.pop(run_id, None)
                unstarted: ProcessingRequest = replace(
                    accepted,
                    state=RequestState.FAILED,
                    problem="The accepted plan could not start; review its inputs and settings",
                )
                self._notify_failure(unstarted, group_ids, TaskState.FAILED, cause="nie udało się uruchomić zlecenia")
        self._watch_run(run_id, handle)
        self._publish_state()
        return ControlResponse.succeeded(outcome)

    def _cancel(self, request: ControlRequest) -> ControlResponse:
        run_id: str | None = _text(request.payload, "run_id")
        if run_id is None:
            return _invalid("A cancellation needs a `run_id`")
        cancelled: bool = run_id in self._service.active_run_ids() or any(
            item.request_id == run_id for item, _due, _groups in self._work_retries()
        )
        outcome: CommandOutcome = {"run_id": run_id, "cancelled": cancelled, **_removal_batch(request)}
        return self._accept_local_command(request, outcome)

    def _watch_run(self, run_id: str, handle: RunHandle) -> None:

        def wait() -> None:
            try:
                result: RunResult | None = handle.result()
            except BaseException as problem:  # noqa: BLE001 - RunHandle forwards every coordinator failure
                logger.warning("A request ended in a terminal fault", error_class=type(problem).__name__)
                result = None
            self._queue.put(_Completion(request_id=run_id, result=result))

        threading.Thread(target=wait, daemon=True).start()

    def _retry_save(self, key: str, action: Callable[[], object]) -> bool:
        """Repeat *action* later because its state write was refused, unless the resident is ending."""
        if self._shutting_down:
            return False
        if not self._unsaved:
            delays: tuple[int, ...] = self._state.policy.retry_delays_s
            self._unsaved_at = time.monotonic() + delays[min(self._unsaved_rounds, len(delays) - 1)]
            self._unsaved_rounds += 1
        self._unsaved[key] = action
        return True

    def _poll_unsaved(self) -> None:
        if self._unsaved_at is None or (self._unsaved_at > time.monotonic() and not self._shutting_down):
            return
        actions: tuple[Callable[[], object], ...] = tuple(self._unsaved.values())
        self._unsaved = {}
        self._unsaved_at = None
        for action in actions:
            action()
        if not self._unsaved:
            self._unsaved_rounds = 0
            self._refresh_automatic()

    def _record_completion(self, completion: _Completion) -> None:
        self._inspected_journals.pop(completion.request_id, None)
        if completion.result is not None:
            self._run_results[completion.request_id] = completion.result
        products: frozenset[ProductKind] = self._pending.get(completion.request_id, frozenset())
        recorded: ProcessingRequest | None = next(
            (item for item in self._state.requests if item.request_id == completion.request_id),
            None,
        )
        if recorded is None:
            self._pending.pop(completion.request_id, None)
            return
        finished: ProcessingRequest = replace(recorded, state=_request_state(completion.result))
        if finished.state is not RequestState.PAUSED:
            finished = with_interruptions(finished, 0)
        failed: bool = finished.state in {RequestState.FAILED, RequestState.PARTIAL}
        code: str | None = self._temporary_failure(completion.request_id)
        if failed and code is not None:
            finished = with_planned_retry(finished, code, self._clock())
        retry: WorkRetry | None = planned_retry(finished)
        candidate: WatchState = record_request(self._state, finished)
        artifacts: dict[str, Artifact] = self._run_products.get(completion.request_id, {})
        if completion.result is not None:
            confirmations: tuple[ProductConfirmation, ...] = tuple(
                ProductConfirmation(
                    group.group_id,
                    artifacts[product.artifact_id].kind.value,
                    product.path.relative_to(self._service.workspace_root).as_posix(),
                    finished.generation,
                    finished.request_id,
                    finished.origin,
                    *_file_identity(product.path),
                )
                for group in completion.result.groups
                for product in group.products
                if product.artifact_id in artifacts and product.path.is_relative_to(self._service.workspace_root)
            )
            paths: frozenset[str] = frozenset(item.path for item in confirmations)
            candidate = replace(
                candidate, products=(*(item for item in candidate.products if item.path not in paths), *confirmations)
            )
            candidate = self._updated_ready_results(candidate, completion.result, finished, tuple(artifacts.values()))
        if finished.origin is RequestOrigin.USER and finished.state is not RequestState.PAUSED and products:
            candidate = _marked(candidate, finished, products, self._now())
        saved: bool = self._save(candidate)
        if not saved and self._retry_save(completion.request_id, partial(self._record_completion, completion)):
            logger.warning("A finished run waits for its state write", request_id=completion.request_id)
            return
        self._pending.pop(completion.request_id, None)
        self._run_products.pop(completion.request_id, None)
        if saved:
            self._project_ready(self._ready_groups)
        self._ledger.mark_finished(recorded.group_ids)
        groups: tuple[InspectedSourceGroup, ...] = self._run_groups.pop(completion.request_id, ())
        if saved and completion.result is not None:
            self._prepare_ready(completion.result, groups, finished.recipe, tuple(artifacts.values()))
            self._notify_ready_results(finished.group_ids, finished.request_id)
        if retry is not None:
            self._await_repeat(finished, retry)
        elif failed:
            lost: str | None = _TOOL_LOST if code == ErrorCode.BINARY_NOT_FOUND else None
            self._notify_failure(finished, _failed_groups(finished, completion.result), TaskState.FAILED, cause=lost)
        self._publish_state()
        self._publish(
            {"event": "run_finished", "payload": {"run_id": completion.request_id}},
            terminal=True,
        )
        if finished.state is RequestState.PAUSED:
            self._restore_paused()

    def _await_repeat(self, request: ProcessingRequest, retry: WorkRetry) -> None:
        logger.info(
            "Temporarily failed work waits for its automatic repeat",
            request_id=request.request_id,
            error_code=retry.code,
            due=retry.due.isoformat(),
            repeats=request.attempts - request.generation,
        )
        if retry.code == ErrorCode.BINARY_NOT_FOUND:
            self._look_for_tools()

    def _temporary_failure(self, run_id: str) -> str | None:
        """Return the code of a run whose every failed task may pass on its own while Auto works, or nothing."""
        if not self._state.policy.auto_enabled:
            return None
        with self._progress_lock:
            codes: frozenset[str] = frozenset(self._failure_codes.get(run_id, {}).values())
        return min(codes) if codes and codes <= TEMPORARY_FAILURES else None

    def _work_retries(self) -> tuple[tuple[ProcessingRequest, datetime, tuple[str, ...]], ...]:
        """Return each request waiting for its repeat, its due time and the unfinished groups still waiting for it."""
        waiting: tuple[tuple[ProcessingRequest, WorkRetry], ...] = tuple(
            (item, retry) for item in self._state.requests if (retry := planned_retry(item)) is not None
        )
        if not waiting:
            return ()
        latest: Mapping[str, str] = self._latest_requests()
        found: list[tuple[ProcessingRequest, datetime, tuple[str, ...]]] = []
        for item, retry in waiting:
            succeeded: frozenset[str] = self._succeeded_groups(item)
            owed: tuple[str, ...] = tuple(
                group_id
                for group_id in item.group_ids
                if latest[group_id] == item.request_id and group_id not in succeeded
            )
            found.append((item, retry.due, owed))
        return tuple(found)

    def _latest_requests(self) -> Mapping[str, str]:
        return {group_id: item.request_id for item in self._state.requests for group_id in item.group_ids}

    def _schedule_work_retries(self) -> None:
        self._work_retry_at = None
        if self._shutting_down or not self._state.policy.auto_enabled:
            return
        now: datetime = self._clock()
        waits: tuple[float, ...] = tuple(
            max((due - now).total_seconds(), _HELD_RETRY_S if self._blocked(groups, self._instance_id) else 0.0)
            if groups
            else 0.0
            for item, due, groups in self._work_retries()
            if not self._stands(item)
        )
        if waits:
            self._work_retry_at = time.monotonic() + max(0.0, min(waits))

    def _poll_work_retries(self) -> None:
        if self._work_retry_at is None or self._work_retry_at > time.monotonic():
            return
        self._work_retry_at = None
        if self._shutting_down or self._recovering or self._library is None:
            return
        now: datetime = self._clock()
        due: tuple[ProcessingRequest, ...] = tuple(
            item
            for item, moment, groups in self._work_retries()
            if not self._stands(item)
            and (not groups or (moment <= now and not self._blocked(groups, self._instance_id)))
        )
        if not due:
            self._schedule_work_retries()
            return
        self._recovering = True
        self._active_io += 1
        self._pool.submit(self._repeat_runs, due)

    def _stands(self, request: ProcessingRequest) -> bool:
        """Whether a repeat of *request* would only meet the missing key, voice or tool that stopped it."""
        if request.request_id in self._held_runs:
            return True
        return _TOOLS_OUTAGE in self._state.notified and any(
            task.kind not in _TOOLLESS_KINDS for task in self._stopped_tasks_of(request).values()
        )

    def _resume_scope(self, request: ProcessingRequest, plan: ExecutionPlan) -> _ResumeScope:
        """Divide the groups of *request* by what its saved *plan* still owes them and what the library holds."""
        library: dict[str, InspectedSourceGroup] = {
            group.group_id: group for group in (() if self._library is None else self._library.groups)
        }
        latest: Mapping[str, str] = self._latest_requests()
        finished: frozenset[str] = frozenset(group.group_id for group in plan.groups if not group.task_ids)
        kept: dict[str, InspectedSourceGroup] = {
            group_id: library[group_id]
            for group_id in request.group_ids
            if latest.get(group_id) == request.request_id
            and group_id in library
            and _accepted_sources(library[group_id], request)
            and not (
                group_id in finished and self._blocked((group_id,), self._instance_id, excluding=request.request_id)
            )
        }
        lost: tuple[str, ...] = tuple(group_id for group_id in request.group_ids if group_id not in kept)
        return _ResumeScope(
            groups=tuple(kept.values()),
            unfinished=frozenset(kept) - finished,
            idle=frozenset(lost) & finished,
            left=frozenset(lost) - finished,
            changed=tuple(
                group_id
                for group_id in lost
                if group_id not in finished and group_id in library and latest.get(group_id) == request.request_id
            ),
        )

    def _continues(self, request: ProcessingRequest, scope: _ResumeScope) -> bool:
        """Report the groups a repeat has to leave behind and answer whether any other group still needs it."""
        if planned_retry(request) is None:
            return True
        if not self._can_restore(request):
            return False
        cause: str = _RECOVERY_STOPS[_RECOVERY_SOURCES_CHANGED]
        if scope.unfinished:
            self._notify_failure(request, scope.changed, TaskState.FAILED, cause=cause)
            return True
        logger.info("An automatic repeat was dropped", request_id=request.request_id, changed=len(scope.changed))
        if not self._notify_failure(replace(request, problem=None), scope.changed, TaskState.FAILED, cause=cause):
            self._retry_save(request.request_id, partial(self._continues, request, scope))
        self._publish_state()
        return False

    def _repeat_runs(self, requests: tuple[ProcessingRequest, ...]) -> None:
        try:
            for request in requests:
                self._restore_run(request)
        finally:
            self._queue.put(self._repeated_runs)

    def _repeated_runs(self) -> None:
        self._restored_runs()
        if self._work_retry_at is not None:
            self._work_retry_at = max(self._work_retry_at, time.monotonic() + _HELD_RETRY_S)

    def _updated_ready_results(
        self, state: WatchState, result: RunResult, request: ProcessingRequest, artifacts: tuple[Artifact, ...]
    ) -> WatchState:
        completed: frozenset[str] = frozenset(
            group.group_id for group in result.groups if group.status is GroupStatus.SUCCEEDED
        )
        records: list[ReadyGroup] = []
        for record in state.ready_groups:
            intent: GroupIntent | None = next(
                (item for item in request.intents if item.group_id == record.group_id), None
            )
            if record.group_id not in completed or intent is None:
                records.append(record)
                continue
            requested: frozenset[Path] = _requested_product_paths(artifacts, intent)
            selected: tuple[str, ...] = tuple(
                item.path
                for item in state.products
                if item.group_id == record.group_id
                and self._service.workspace_root / item.path in requested
                and (item.size, item.modified_ns) == _file_identity(self._service.workspace_root / item.path)
            )
            headline: str | None = main_product([Path(name).name for name in selected])
            if headline is None:
                records.append(record)
                continue
            records.append(
                replace(
                    record,
                    products=tuple(sorted(set(record.products) | set(selected))),
                    main_result=next((name for name in selected if Path(name).name == headline), None),
                    target=intent.target or record.target,
                )
            )
        return replace(state, ready_groups=tuple(records))

    def _run_result(self, request: ControlRequest) -> ControlResponse:
        run_id: str | None = _text(request.payload, "run_id")
        recorded: ProcessingRequest | None = next(
            (item for item in self._state.requests if item.request_id == run_id), None
        )
        if recorded is None:
            return _invalid("The resident holds no such run")
        result: RunResult | None = self._run_results.get(recorded.request_id)
        if result is None and recorded.state not in {*_ACTIVE_STATES, RequestState.PAUSED}:
            result = self._completed_result(recorded)
        relocating: bool = any(
            group in recorded.group_ids
            for group_id in self._ready_inflight
            for group in (group_id, self._ready_moves[group_id].destination_group_id)
        )
        return ControlResponse.succeeded(
            {
                "state": RequestState.RUNNING.value if relocating else recorded.state.value,
                "result": encode_view(result) if result is not None and not relocating else None,
            }
        )

    def _completed_result(self, request: ProcessingRequest) -> RunResult:
        groups: tuple[GroupResult, ...] = tuple(
            GroupResult(
                group_id,
                GroupStatus.SUCCEEDED,
                products=tuple(
                    ProducedArtifact(item.path, self._service.workspace_root / item.path, {})
                    for item in self._state.products
                    if item.group_id == group_id
                    and item.request_id == request.request_id
                    and item.generation == request.generation
                    and (self._service.workspace_root / item.path).is_file()
                ),
            )
            for group_id in request.group_ids
        )

        completed: frozenset[str] = self._succeeded_groups(request)
        return RunResult(
            request.request_id,
            tuple(
                group
                if group.group_id in completed
                else replace(
                    group,
                    status=GroupStatus.CANCELLED
                    if request.state is RequestState.CANCELLED
                    else (GroupStatus.PARTIAL if group.products else GroupStatus.FAILED),
                    error_messages=(request.problem or "The previous attempt did not complete this group",),
                )
                for group in groups
            ),
            warnings=(DISPLAYED_ABSENCE_NOTE,) if self._recovered_absence(request) else (),
        )

    def _recovered_absence(self, request: ProcessingRequest) -> bool:
        known: tuple[ProcessingRequest, RunJournal] | None = self._inspected_journals.get(request.request_id)
        if known is None or known[0] != request or not known[1].is_current():
            return False
        return any(artifact.state is ArtifactState.ABSENT for artifact in known[1].plan.artifacts)

    # ── Settings, subscriptions and shutdown ──────────────────────────────────

    def _update_recipe(self, request: ControlRequest) -> ControlResponse:
        from anishift.config.field_access import recipe_with_value  # noqa: PLC0415
        from anishift.config.field_catalog import SettingSpec, recipe_setting_specs  # noqa: PLC0415

        setting_id: str | None = _text(request.payload, "setting_id")
        scope: str | None = _text(request.payload, "reset")
        specs: tuple[SettingSpec, ...] = recipe_setting_specs()
        recipes: RecipePreferences = self._state.recipes
        keys: set[str] = set(request.payload) - {"client_id"}
        if scope in {"translate", "audiobook", "all"} and keys == {"reset"}:
            for spec in specs:
                if scope == "all" or spec.setting_id.startswith(scope + "."):
                    recipes = recipe_with_value(recipes, spec, spec.default)
        elif setting_id is not None and keys == {"setting_id", "value"}:
            selected: SettingSpec | None = next((spec for spec in specs if spec.setting_id == setting_id), None)
            value: str | None = _text(request.payload, "value")
            if selected is None or value is None:
                return _invalid("Unknown recipe setting or value")
            recipes = recipe_with_value(recipes, selected, value)
        else:
            return _invalid("Choose one recipe setting or reset scope")
        outcome: dict[str, str | int | bool | None] = {"updated": recipes != self._state.recipes}
        refusal: ControlResponse | None = self._commit(request, replace(self._state, recipes=recipes), outcome)
        if refusal is not None:
            return refusal
        logger.info("Recipe preferences updated", setting_id=setting_id, reset_scope=scope)
        self._publish_state()
        return ControlResponse.succeeded(outcome)

    def _reload_settings(self) -> ControlResponse:
        try:
            before: tuple[object, ...] = _graph_shape(self._service.run_settings())
            self._service.reload_preferences()
            after: tuple[object, ...] = _graph_shape(self._service.run_settings())
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("Preferences could not be reloaded", error_class=type(problem).__name__)
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED)
        if after != before:
            active: tuple[str, ...] = self._service.active_run_ids()
            for run_id in active:
                self._service.pause_run(run_id)
            logger.info("Active runs pause to be planned again under the changed settings", runs=len(active))
        self._held_runs.clear()
        self._schedule_work_retries()
        self._queue.put(self._restore_paused)
        self._queue.put(self._refresh_automatic)
        return ControlResponse.succeeded({"reloaded": True})

    def _shutdown(self, request: ControlRequest, reason: _ShutdownReason) -> ControlResponse:
        outcome: dict[str, str | int | bool | None] = {"shutting_down": True}
        refusal: ControlResponse | None = self._commit(request, self._state, outcome)
        if refusal is not None:
            return refusal
        self._begin_shutdown(reason, request.command_id)
        return ControlResponse.succeeded(outcome)

    def _begin_shutdown(self, reason: _ShutdownReason, command_id: str | None = None) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        self._stopping.set()
        self._settle_at = None
        self._transfers_at = None
        self._inspection_at = None
        self._subscriptions_at = None
        self._service.set_background_admission(False)
        self._service.drain()
        if self._mal_list is not None:
            self._mal_list.stop()
        logger.info(
            "The resident is shutting down: {reason}",
            reason=reason,
            command_id=command_id,
            active_runs=len(self._service.active_run_ids()),
        )
        self._publish_state()

    def _subscription_command(self, request: ControlRequest) -> ControlResponse:
        if request.kind not in _SUBSCRIPTION_KINDS:
            return ControlResponse.refused(ControlErrorCode.UNKNOWN_COMMAND, _UNKNOWN_COMMAND)
        if request.kind == "subscription_add":
            return self._add_subscription(request)
        if request.kind == "subscriptions_list":
            index: _EpisodeIndex = _episode_index(
                self._state, frozenset(item.anilist_id for item in self._state.subscriptions)
            )
            disk: _DiskInventory = self._disk_inventory()
            as_of: datetime | None = self._catalog_outage.oldest(self._state.subscriptions)
            return ControlResponse.succeeded(
                {
                    "subscriptions": [
                        encode_view(
                            replace(
                                self._disk_row(item, index, disk),
                                checking_number=self._checking_target(item, index),
                            )
                        )
                        for item in display_order(self._state.subscriptions)
                    ],
                    "shadow": not self._admits,
                    "problem": self._subscriptions_problem,
                    "catalog_as_of": None if as_of is None else as_of.isoformat(),
                }
            )
        if request.kind == "subscription_restore":
            return self._restore_subscription(request)
        identifier: str | None = _text(request.payload, "subscription_id")
        record: SubscriptionRecord | None = next(
            (item for item in self._state.subscriptions if item.subscription_id == identifier), None
        )
        if record is None:
            return ControlResponse.refused(
                ControlErrorCode.REFUSED, "The subscription no longer exists", "subscription_missing"
            )
        return self._change_subscription(request, record)

    def _change_subscription(self, request: ControlRequest, record: SubscriptionRecord) -> ControlResponse:
        if request.kind == "subscription_get":
            index: _EpisodeIndex = _episode_index(self._state, frozenset({record.anilist_id}))
            return ControlResponse.succeeded(
                _subscription_details(record, self._disk_row(record, index, self._disk_inventory()))
            )
        if request.kind == "subscription_check":
            return self._request_subscription_check(request, record)
        if request.kind == "subscription_remove":
            return self._commit_subscriptions(
                request,
                tuple(item for item in self._state.subscriptions if item is not record),
                record,
                {"subscription_id": record.subscription_id, "removed": True},
            )
        updated: SubscriptionRecord = (
            (record if record.paused else replace(record, paused=True, pause_reason=PauseReason.USER))
            if request.kind == "subscription_pause"
            else replace(record, paused=False, pause_reason=None)
        )
        return self._commit_subscriptions(
            request,
            tuple(updated if item is record else item for item in self._state.subscriptions),
            self._state.removed_subscription,
            {"subscription_id": record.subscription_id, "paused": updated.paused},
        )

    def _restore_subscription(self, request: ControlRequest) -> ControlResponse:
        removed: SubscriptionRecord | None = self._state.removed_subscription
        if removed is None:
            return ControlResponse.refused(
                ControlErrorCode.REFUSED, "No removed subscription to restore", "nothing_to_restore"
            )
        if any(
            item.subscription_id == removed.subscription_id
            or (removed.anilist_id is not None and item.anilist_id == removed.anilist_id)
            for item in self._state.subscriptions
        ):
            return _subscription_refused("subscription_exists")
        if len(self._state.subscriptions) >= MAX_SUBSCRIPTIONS:
            return _subscription_refused("subscription_limit")
        return self._commit_subscriptions(
            request,
            (*self._state.subscriptions, removed),
            None,
            {"subscription_id": removed.subscription_id, "restored": True},
        )

    def _commit_subscriptions(
        self,
        request: ControlRequest,
        subscriptions: tuple[SubscriptionRecord, ...],
        removed: SubscriptionRecord | None,
        outcome: CommandOutcome,
    ) -> ControlResponse:
        candidate: WatchState = replace(self._state, subscriptions=subscriptions, removed_subscription=removed)
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        if refusal is not None:
            return refusal
        logger.info("Subscription changed", command_kind=request.kind, subscriptions=len(subscriptions))
        self._schedule_subscriptions()
        self._publish_state()
        return ControlResponse.succeeded(dict(outcome))

    def _add_subscription(self, request: ControlRequest) -> ControlResponse:
        acquisition: AcquisitionService | None = self._service.acquisition
        anilist_id: object = request.payload.get("anilist_id")
        if acquisition is None or type(anilist_id) is not int or anilist_id < 1:
            return _invalid("A subscription requires an acquisition service and a positive AniList ID")
        refusal: ControlResponse | None = self._on_owner(partial(self._subscription_refusal, request, anilist_id))
        if refusal is not None:
            return refusal
        now: datetime = self._clock()
        try:
            with acquisition.episode_requests():
                read: ListingRead = acquisition.read_listing(anilist_id)
                franchise: Franchise = acquisition.franchise(anilist_id)
        except (AniShiftError, OSError, ValueError) as error:
            logger.warning("Subscription source read failed", error_class=type(error).__name__)
            return _subscription_refused(EpisodeReason.SOURCE_FAILED)
        if read.listing.catalog_as_of is not None or franchise.as_of is not None:
            return _subscription_refused("subscription_catalog_saved")
        entry: FranchiseEntry | None = next((item for item in franchise.entries if item.anilist_id == anilist_id), None)
        draft: SubscriptionRecord | str = _subscription_draft(read, entry, now)
        if isinstance(draft, str):
            return _subscription_refused(draft)
        return self._on_owner(partial(self._commit_new_subscription, request, draft))

    def _subscription_refusal(self, request: ControlRequest, anilist_id: int) -> ControlResponse | None:
        receipt: CommandReceipt | None = self._receipt(request)
        if receipt is not None:
            return ControlResponse.succeeded(dict(receipt.outcome))
        if self._shutting_down or not self._finish_pending_commands():
            return _refuse(RefusalReason.SHUTTING_DOWN)
        if any(item.anilist_id == anilist_id for item in self._state.subscriptions):
            return _subscription_refused("subscription_exists")
        if len(self._state.subscriptions) >= MAX_SUBSCRIPTIONS:
            return _subscription_refused("subscription_limit")
        return None

    def _commit_new_subscription(self, request: ControlRequest, record: SubscriptionRecord) -> ControlResponse:
        refusal: ControlResponse | None = self._subscription_refusal(request, record.anilist_id or 0)
        if refusal is not None:
            return refusal
        response: ControlResponse = self._commit_subscriptions(
            request,
            (*self._state.subscriptions, record),
            self._state.removed_subscription,
            {"subscription_id": record.subscription_id},
        )
        if response.ok:
            self._log_next_search(record)
        return response

    def _request_subscription_check(self, request: ControlRequest, record: SubscriptionRecord) -> ControlResponse:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None or record.anilist_id is None:
            return _subscription_refused(EpisodeReason.ACQUISITION_UNAVAILABLE)
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        checking: bool = record.subscription_id in self._subscription_checks
        outcome: CommandOutcome = {"subscription_id": record.subscription_id, "checking": True}
        number: object = request.payload.get("number")
        candidate: WatchState = self._state
        skipped: SubscriptionTarget | None = None
        if number is not None:
            now: datetime = self._clock()
            target: SubscriptionTarget | None = next(
                (item for item in record.targets if type(number) is int and item.number == number), None
            )
            if target is None or target.due_at is None or self._polish_waiting(record, target, now) is None:
                return _subscription_refused("target_not_waiting")
            skipped = replace(target, polish_skip=PolishSkip(target.due_at, now.astimezone(UTC).isoformat()))
            candidate = _with_target(self._state, record.subscription_id, skipped)
            outcome = {**outcome, "number": target.number}
        refusal: ControlResponse | None = self._commit(request, candidate, outcome)
        if refusal is not None:
            return refusal
        if skipped is not None:
            logger.info(
                "Subscription Polish wait skipped", subscription_id=record.subscription_id, number=skipped.number
            )
            append_decision(
                self._store.history_path().with_name("decisions.jsonl"),
                "skip_polish_wait",
                {**_subscription_key(record, skipped.number), "due_at": skipped.due_at},
                entry="subscription" if self._admits else "shadow",
            )
            self._publish_state()
        self._subscription_requests.add(record.subscription_id)
        if not checking:
            self._start_subscription_checks((record.subscription_id,), manual=True)
        return ControlResponse.succeeded(dict(outcome))

    def _schedule_subscriptions(self) -> None:
        if self._shutting_down or self._service.acquisition is None or not self._state.policy.auto_enabled:
            self._subscriptions_at = None
            return
        now: datetime = self._clock()
        moments: list[datetime] = [
            moment
            for item in self._state.subscriptions
            if item.subscription_id not in self._subscription_checks
            and (moment := self._subscription_due(item, now)) is not None
        ]
        self._subscriptions_at = time.monotonic() + max(0.0, (min(moments) - now).total_seconds()) if moments else None

    def _subscription_due(self, record: SubscriptionRecord, now: datetime) -> datetime | None:
        moment: datetime | None = self._catalog_outage.next_check(record, next_check_at(record, now))
        retry: tuple[int, datetime] | None = self._subscription_retries.get(record.subscription_id)
        return moment if moment is None or retry is None else max(moment, retry[1])

    def _log_next_search(self, record: SubscriptionRecord, *, finished: bool = False) -> None:
        moment: datetime | None = None if finished else self._subscription_due(record, self._clock())
        logger.info(
            "Subscription next search",
            subscription_id=record.subscription_id,
            anilist_id=record.anilist_id,
            number=None if finished else subscription_row(record).due_number,
            at=None if moment is None else moment.astimezone(UTC).isoformat(),
        )

    def _poll_subscriptions(self) -> None:
        if self._subscriptions_at is None or time.monotonic() < self._subscriptions_at:
            return
        self._subscriptions_at = None
        if self._shutting_down or self._service.acquisition is None or not self._state.policy.auto_enabled:
            return
        now: datetime = self._clock()
        due: tuple[str, ...] = tuple(
            item.subscription_id
            for item in self._state.subscriptions
            if item.subscription_id not in self._subscription_checks
            and (moment := self._subscription_due(item, now)) is not None
            and moment <= now
        )
        if due:
            self._start_subscription_checks(due, manual=False)
            return
        self._schedule_subscriptions()

    def _start_subscription_checks(self, identifiers: tuple[str, ...], *, manual: bool) -> None:
        self._subscription_checks.update(identifiers)
        self._active_io += 1
        self._pool.submit(partial(self._check_subscriptions, identifiers, manual=manual))

    def _check_subscriptions(self, identifiers: tuple[str, ...], *, manual: bool) -> None:
        try:
            for identifier in identifiers:
                result: _SubscriptionRead | None = None
                try:
                    result = self._read_subscription(identifier, manual=manual)
                except Exception as problem:  # noqa: BLE001 - one faulty subscription never stops the others (S-12)
                    logger.warning(
                        "Subscription check failed", subscription_id=identifier, error_class=type(problem).__name__
                    )
                try:
                    self._on_owner(partial(self._finish_subscription_check, identifier, result))
                except Exception as problem:  # noqa: BLE001 - one faulty subscription never stops the others (S-12)
                    logger.warning(
                        "Subscription check not recorded",
                        subscription_id=identifier,
                        error_class=type(problem).__name__,
                    )
        finally:
            self._queue.put(partial(self._subscriptions_checked, identifiers))

    def _subscriptions_checked(self, identifiers: tuple[str, ...]) -> None:
        self._active_io -= 1
        self._subscription_checks.difference_update(identifiers)
        self._catalog_outage.report(identifiers)
        self._schedule_subscriptions()

    def _subscription_snapshot(
        self, identifier: str
    ) -> tuple[SubscriptionRecord, int, tuple[LegacyScope, ...], bool] | None:
        record: SubscriptionRecord | None = self._subscription(identifier)
        if record is None or record.anilist_id is None:
            return None
        scopes: tuple[LegacyScope, ...] = tuple(item.scope for item in self._state.legacy_orders)
        return record, record.anilist_id, scopes, self._state.policy.auto_enabled

    def _subscription(self, identifier: str) -> SubscriptionRecord | None:
        return next((item for item in self._state.subscriptions if item.subscription_id == identifier), None)

    def _read_subscription(self, identifier: str, *, manual: bool) -> _SubscriptionRead | None:
        acquisition: AcquisitionService | None = self._service.acquisition
        snapshot: tuple[SubscriptionRecord, int, tuple[LegacyScope, ...], bool] | None = self._on_owner(
            partial(self._subscription_snapshot, identifier)
        )
        if acquisition is None or snapshot is None:
            return None
        record, anilist_id, scopes, automatic = snapshot
        now: datetime = self._clock()
        try:
            with acquisition.episode_requests():
                read: ListingRead = acquisition.read_listing(
                    anilist_id,
                    saved=record.mapping,
                    targets=tuple(target.number for target in search_targets(record, now, manual=manual)),
                )
        except (AniShiftError, OSError, ValueError) as error:
            return _SubscriptionRead(now, None, (), self._subscription_failure(acquisition, type(error).__name__, now))
        preview: SubscriptionRecord = merge_listing(record, read, now, scopes)
        if not automatic or not _searchable(preview):
            return _SubscriptionRead(now, read)
        switches: SourceSwitches = self._source_switches()
        wait_h: int = self._service.settings_snapshot().subscription_polish_wait_h
        offers: list[tuple[int, SubscriptionSearch]] = []
        searched: list[tuple[int, PolishSkip | None]] = []
        tried: list[tuple[int, PolishSkip | None]] = []
        errored: list[int] = []
        failure: tuple[str, datetime | None] | None = None
        for target in search_targets(preview, now, manual=manual):
            try:
                with acquisition.episode_requests():
                    search: SubscriptionSearch = acquisition.subscription_check(
                        EpisodeKey(anilist_id, target.number),
                        read,
                        switches,
                        failures=target.failures,
                        excluded=_excluded_hashes(target),
                        tsukihime_id=preview.tsukihime_id,
                        history_at=now if _polish_matters(target, wait_h, now) else None,
                    )
            except (AniShiftError, OSError, ValueError) as error:
                problem: tuple[str, datetime | None] = self._subscription_failure(
                    acquisition, type(error).__name__, now
                )
                failure = failure or problem
                errored.append(target.number)
                tried.append((target.number, target.polish_skip))
                continue
            offers.append((target.number, search))
            (tried if search.unavailable else searched).append((target.number, target.polish_skip))
        if failure is not None:
            return _SubscriptionRead(
                now,
                read,
                tuple(offers),
                failure,
                errored[0],
                tuple(errored),
                searched=tuple(searched),
                tried=tuple(tried),
            )
        unavailable: tuple[int, ...] = tuple(number for number, search in offers if search.unavailable)
        if offers and len(unavailable) == len(offers):
            failure = self._subscription_failure(acquisition, "SourcesUnavailable", now)
            return _SubscriptionRead(
                now, read, tuple(offers), failure, unavailable[0], searched=tuple(searched), tried=tuple(tried)
            )
        return _SubscriptionRead(now, read, tuple(offers), searched=tuple(searched), tried=tuple(tried))

    def _subscription_failure(
        self, acquisition: AcquisitionService, error_class: str, now: datetime
    ) -> tuple[str, datetime | None]:
        until: float = acquisition.blocked_until(_SUBSCRIPTION_PROVIDERS)
        limited: bool = until > now.timestamp()
        logger.warning("Subscription source failed", error_class=error_class, rate_limited=limited)
        return ("rate_limited", datetime.fromtimestamp(until, UTC)) if limited else ("source_failed", None)

    def _finish_subscription_check(self, identifier: str, result: _SubscriptionRead | None) -> None:
        requested: bool = identifier in self._subscription_requests
        self._subscription_requests.discard(identifier)
        current: SubscriptionRecord | None = self._subscription(identifier)
        if current is None:
            logger.info("Subscription check dropped", subscription_id=identifier)
            return
        self._catalog_outage.record(identifier, None if result is None else result.read)
        now: datetime = self._clock() if result is None else result.checked_at
        evidence: list[tuple[str, dict[str, object]]] = []
        chosen: list[tuple[int, RankedCandidate, dict[str, object]]] = []
        decided: dict[int, _Decided] = {}
        updated: SubscriptionRecord = current
        mapping_check: dict[str, object] | None = None
        if result is not None and result.read is not None:
            updated = merge_listing(current, result.read, now, (item.scope for item in self._state.legacy_orders))
            kept: frozenset[int] = frozenset(item.number for item in updated.targets)
            for number in sorted({item.number for item in current.targets} - kept):
                logger.info("Subscription target withdrawn", subscription_id=identifier, number=number)
            mapping_check = _mapping_check(current, result.read)
            evidence.append(("check", mapping_check))
            updated = _searched(updated, result.offers, now, errored=result.errored)
            updated = _settled_skips(updated, result.searched, result.tried)
        check: SubscriptionCheck = self._subscription_outcome(updated, result, now, evidence, chosen, decided)
        updated = replace(updated, last_check=check, targets=_with_decisions(updated.targets, decided))
        succeeded: bool = _check_succeeded(current, result)
        if succeeded:
            updated = replace(updated, checked_at=now.astimezone(UTC).isoformat())
        self._retry_subscription(updated, result, now, succeeded=succeeded)
        overdue: frozenset[int] = frozenset(item.number for item in updated.targets if late(item, now))
        updated = replace(
            updated,
            targets=tuple(
                replace(item, notified_late=True) if item.number in overdue else item for item in updated.targets
            ),
        )
        escalations: tuple[_Escalation, ...] = self._escalations(updated, decided, now)
        saved: bool = self._save(
            replace(
                self._state,
                subscriptions=tuple(updated if item is current else item for item in self._state.subscriptions),
                notified=self._state.notified
                | {(f"subscription:{identifier}:{number}", "late", "") for number in overdue}
                | {item.key for item in escalations},
            )
        )
        if not saved:
            self._subscriptions_problem = _STATE_NOT_SAVED
            self._retry_subscription(updated, None, now)
        elif self._subscriptions_problem == _STATE_NOT_SAVED:
            self._subscriptions_problem = None
        journal: Path = self._store.history_path().with_name("decisions.jsonl")
        if (
            saved
            and mapping_check is not None
            and result is not None
            and result.read is not None
            and updated.mapping != current.mapping
            and renumbered(current, result.read)
        ):
            mapping_check["renumbered"] = True
        for kind, payload in evidence:
            append_decision(journal, kind, payload, entry="subscription" if self._admits else "shadow")
        if saved:
            for escalation in escalations:
                self._escalate(updated, escalation, journal)
            for number, candidate, identity in chosen:
                self._admit_attempt(identifier, number, candidate, identity)
        checked: SubscriptionRecord | None = self._subscription(identifier)
        self._log_next_search(checked or updated, finished=checked is None)
        if requested:
            self._publish(
                {
                    "event": "subscription_checked",
                    "payload": {"subscription_id": identifier, "last_check": encode_view(check)},
                },
                terminal=False,
            )
        self._publish_state()

    def _subscription_outcome(  # noqa: PLR0913, PLR0917 - one check result fills its evidence, choices and decisions
        self,
        record: SubscriptionRecord,
        result: _SubscriptionRead | None,
        now: datetime,
        evidence: list[tuple[str, dict[str, object]]],
        chosen: list[tuple[int, RankedCandidate, dict[str, object]]],
        decided: dict[int, _Decided],
    ) -> SubscriptionCheck:
        if result is None:
            return _failed_check(record, now, None, "source_failed")
        searchable: bool = self._state.policy.auto_enabled and _searchable(record)
        first: SubscriptionCheck | None = None
        for number, search in result.offers:
            offer: EpisodeOffer = search.offer
            identity: dict[str, object] = search.target
            target: SubscriptionTarget | None = next((item for item in record.targets if item.number == number), None)
            choice: RankedCandidate | None = None
            polish: dict[str, object] | None = None
            decision: ChoiceDecision | None = None
            if searchable and target is not None and target.state is TargetState.DUE and not search.unavailable:
                decision, choice, polish = self._subscription_choice(record, target, search, chosen, now)
                decided[number] = _Decided(decision, offer, self._polish_buffer(record, target, decision))
            counts: dict[str, int] = offer.counts
            outcome: str = "proposed" if choice is not None else "no_match" if offer.candidates else "no_candidates"
            logger.info(
                "Subscription checked",
                subscription_id=record.subscription_id,
                number=number,
                match=counts.get(IdentityVerdict.MATCH.value, 0),
                uncertain=counts.get(IdentityVerdict.INSUFFICIENT.value, 0),
                mismatch=counts.get(IdentityVerdict.MISMATCH.value, 0),
                decision=outcome,
            )
            if result.read is not None:
                evidence.append(("check", _offer_check(record, search, target, choice, result.read, decision)))
            if polish is not None:
                evidence.append(("polish", polish))
            if choice is not None and target is not None and self._admits:
                chosen.append((number, choice, identity))
            elif choice is not None and target is not None:
                proposal: dict[str, object] = candidate_proposal(choice, identity)
                evidence.append(
                    ("proposal", {**proposal, **_subscription_key(record, number), "due_at": target.due_at})
                )
            first = first or SubscriptionCheck(
                now.astimezone(UTC).isoformat(),
                number,
                counts.get(IdentityVerdict.MATCH.value, 0),
                counts.get(IdentityVerdict.INSUFFICIENT.value, 0),
                counts.get(IdentityVerdict.MISMATCH.value, 0),
                outcome,
            )
        if result.failure is not None:
            evidence.append(
                (
                    "check",
                    {
                        **_subscription_key(record, result.failed_number),
                        "source": "ani.zip" if result.read is None else "torrentio",
                        "result": "429" if result.failure[0] == "rate_limited" else "error",
                    },
                )
            )
            return _failed_check(record, now, result.failed_number, result.failure[0])
        return first or SubscriptionCheck(
            now.astimezone(UTC).isoformat(), None, 0, 0, 0, "nothing_due" if searchable else "refreshed"
        )

    def _subscription_choice(
        self,
        record: SubscriptionRecord,
        target: SubscriptionTarget,
        search: SubscriptionSearch,
        chosen: Sequence[tuple[int, RankedCandidate, dict[str, object]]],
        now: datetime,
    ) -> tuple[ChoiceDecision, RankedCandidate | None, dict[str, object]]:
        protected: frozenset[ProtectedFile] = protected_files(
            self._state.acquisitions, (record.anilist_id, target.number)
        ) | {protected_file(row.stream.info_hash, row.stream.path) for _number, row, _identity in chosen}
        rows: tuple[tuple[RankedCandidate, ChoiceCandidate], ...] = tuple(
            (row, choice_candidate(row, protected)) for row in search.offer.candidates
        )
        decision: ChoiceDecision = decide(
            tuple(item for _row, item in rows),
            ChoiceState(
                excluded=_excluded_hashes(target),
                threshold=target.threshold,
                failures=target.failures,
                tsukihime=search.tsukihime,
                wait_until=self._polish_deadline(record, target) or now,
                skip_wait=skip_active(target),
            ),
            now,
        )
        local: bool = record.anilist_id is not None and polish_admitted(
            self._state.acquisitions, record.anilist_id, target.number - 1
        )
        polish: dict[str, object] = {
            **_subscription_key(record, target.number),
            "result": polish_history(target.polish, local=local).value,
            "source": "local" if local else None if target.polish is None else "tsukihime",
            "reason": decision.reason or decision.blocker.value,
            "due_at": target.due_at,
        }
        if decision.blocker is Blocker.WAITING_POLISH:
            logger.info(
                "Subscription target waits for Polish subtitles",
                subscription_id=record.subscription_id,
                number=target.number,
            )
        return decision, next((row for row, item in rows if item is decision.candidate), None), polish

    def _polish_deadline(self, record: SubscriptionRecord, target: SubscriptionTarget) -> datetime | None:
        """Return when *target* stops waiting for Polish subtitles under the current wait setting."""
        if target.due_at is None:
            return None
        return wait_until(
            datetime.fromisoformat(target.due_at),
            self._polish_history(record, target),
            self._service.settings_snapshot().subscription_polish_wait_h,
        )

    def _polish_buffer(
        self, record: SubscriptionRecord, target: SubscriptionTarget, decision: ChoiceDecision
    ) -> int | None:
        """Return the minutes *target* actually waited for Polish before a choice took a release without it."""
        deadline: datetime | None = self._polish_deadline(record, target)
        if decision.reason != NO_POLISH_AFTER_WAIT or deadline is None or target.due_at is None:
            return None
        waited: int = int((deadline - datetime.fromisoformat(target.due_at)) / timedelta(minutes=1))
        return waited if waited > 0 else None

    def _polish_history(self, record: SubscriptionRecord, target: SubscriptionTarget) -> PolishState:
        local: bool = record.anilist_id is not None and polish_admitted(
            self._state.acquisitions, record.anilist_id, target.number - 1
        )
        return polish_history(target.polish, local=local)

    def _polish_waiting(self, record: SubscriptionRecord, target: SubscriptionTarget, now: datetime) -> datetime | None:
        """Return the end of the Polish wait of a due *target* that still waits for it, without a user skip."""
        if target.state is not TargetState.DUE or target.reason == OWNER_CANCELLED or skip_active(target):
            return None
        deadline: datetime | None = self._polish_deadline(record, target)
        return deadline if deadline is not None and deadline > now else None

    def _retry_subscription(
        self, record: SubscriptionRecord, result: _SubscriptionRead | None, now: datetime, *, succeeded: bool = True
    ) -> None:
        identifier: str = record.subscription_id
        failure: tuple[str, datetime | None] | None = ("source_failed", None) if result is None else result.failure
        pending: bool = record.review_pending or record.problem is SubscriptionProblem.CATALOG_CONFLICT
        if failure is None and succeeded and not pending:
            self._subscription_retries.pop(identifier, None)
            return
        attempts: int = self._subscription_retries.get(identifier, (0, now))[0] + 1
        delays: tuple[int, ...] = self._state.policy.retry_delays_s
        retry_at: datetime = now + timedelta(seconds=delays[min(attempts, len(delays)) - 1])
        schedule_retry: datetime | None = (
            None if result is None or result.read is None else result.read.listing.schedule_retry_at
        )
        for moment in (failure[1] if failure is not None else None, schedule_retry if pending else None):
            if moment is not None:
                retry_at = max(retry_at, moment)
        self._subscription_retries[identifier] = (attempts, retry_at)

    def _admit_attempt(
        self, identifier: str, number: int, candidate: RankedCandidate, identity: Mapping[str, object]
    ) -> None:
        record: SubscriptionRecord | None = self._subscription(identifier)
        target: SubscriptionTarget | None = (
            None if record is None else next((item for item in record.targets if item.number == number), None)
        )
        if (
            record is None
            or record.anilist_id is None
            or target is None
            or target.state is not TargetState.DUE
            or not self._state.policy.auto_enabled
            or not _searchable(record)
        ):
            return
        key: EpisodeKey = EpisodeKey(record.anilist_id, number)
        ready, previous = self._attempt_previous(identifier, key)
        if not ready:
            logger.info(
                "Subscription attempt waits for its previous transfer", subscription_id=identifier, number=number
            )
            return
        tried: str = release_hash(candidate.stream.info_hash)
        attempt: SubscriptionTarget = replace(
            target, attempts=target.attempts + 1, started=target.started + 1, tried=(*target.tried, tried)
        )
        response: ControlResponse = self._admit_episode(
            f"sub:{identifier}:{number}:{attempt.started}",
            _episode_choice(key, candidate, identity, confirmed=False),
            previous=previous,
            attempt=(identifier, attempt),
        )
        if response.ok:
            return
        logger.info("Subscription attempt refused", subscription_id=identifier, number=number, reason=response.reason)
        refused: SubscriptionTarget | None = None
        if response.reason == AdmissionConflict.TRANSFER_RECORDED.value:
            refused = replace(target, tried=(*target.tried, tried))
        elif response.reason == AdmissionConflict.POSSIBLY_ADMITTED.value:
            refused = replace(target, state=TargetState.MANUAL, reason=LEGACY_ORDERED)
        if refused is not None:
            self._save(_with_target(self._state, identifier, refused))

    def _disk_inventory(self) -> _DiskInventory:
        """Return the available ready sets the last library inventory proved."""
        return _DiskInventory(
            ready=frozenset(
                identifier
                for item in self._ready_library
                if item.available
                or (
                    item.main_result is None
                    and any(_is_video(file.path) and file.identity is not None for file in item.files)
                )
                for identifier in (item.set_id, item.group_id)
            ),
        )

    def _disk_row(self, record: SubscriptionRecord, index: _EpisodeIndex, disk: _DiskInventory) -> SubscriptionRow:
        """Project *record* with the episodes its inventory proves ready and the state its due episode shows."""
        row: SubscriptionRow = subscription_row(record)
        if record.anilist_id is None:
            return row
        if row.due_number is not None:
            key: EpisodeKey = EpisodeKey(record.anilist_id, row.due_number)
            due: EpisodeStatus = self._episode_status(key, batches=self._status_batches())
            row = replace(row, due_state=due.state, due_reason=due.reason)
        ready: set[int] = set()
        indexed: set[int] = set()
        for (entry, number), matches in index.episodes.items():
            if entry != record.anilist_id:
                continue
            indexed.add(number)
            transfer, assignment = sorted(matches, key=lambda item: not item[1].replaced)[-1]
            if _closed_by_subscription(transfer, assignment):
                continue
            publication: EpisodePublication | None = assignment.publication
            group: str | None = assignment.group_id or (
                None if publication is None else _published_group(frozenset(item.name for item in publication.files))
            )
            if group in disk.ready:
                ready.add(number)
        for number, paths in self._legacy_paths(record.anilist_id, index):
            if number in indexed:
                continue
            if any(
                {*group.sources, *group.pending_sources} & paths and group.set_id in disk.ready
                for group in self._state.ready_groups
            ):
                ready.add(number)
        return replace(row, ready=len(ready))

    def _legacy_paths(self, anilist_id: int, index: _EpisodeIndex) -> Iterator[tuple[int, frozenset[str]]]:
        operations: frozenset[str] = frozenset(
            item.operation_id for item in index.legacy.get(anilist_id, ()) if item.operation_id is not None
        )
        for transfer in self._state.acquisitions:
            scope: LegacyScope | None = transfer.legacy_scope
            if (scope.anilist_id != anilist_id) if scope is not None else transfer.operation_id not in operations:
                continue
            number: int | None = (
                scope.number if scope is not None and scope.number is not None else legacy_number(transfer.episode)
            )
            if number is not None:
                yield (
                    number,
                    frozenset((Path(transfer.directory) / name).as_posix() for _i, name, _s in transfer.file_layout),
                )

    def _checking_target(self, record: SubscriptionRecord, index: _EpisodeIndex) -> int | None:
        return next(
            (
                item.number
                for item in record.targets
                if item.state is TargetState.ATTEMPTING
                and (found := index.admissions.get(item.admission_id or "")) is not None
                and self._assignment_status(*found).reason == EpisodeReason.SUBSCRIPTION_CHECKING
            ),
            None,
        )

    def _stalled_attempt(self) -> bool:
        """Whether a transfer stall, known only in memory, ends a target order no durable change will settle."""
        stalled: frozenset[str] = self._transfers.stalled if self._transfers is not None else frozenset()
        if not stalled or not self._state.policy.auto_enabled:
            return False
        records: tuple[SubscriptionRecord, ...] = (
            *self._state.subscriptions,
            *_optional(self._state.removed_subscription),
        )
        attempts: frozenset[str] = frozenset(
            target.admission_id
            for record in records
            for target in record.targets
            if target.state is TargetState.ATTEMPTING and target.admission_id is not None
        )
        known: frozenset[str] = frozenset(record.subscription_id for record in records)
        manual: frozenset[tuple[int | None, int]] = frozenset(
            (record.anilist_id, target.number)
            for record in records
            for target in record.targets
            if target.state is TargetState.MANUAL and target.reason != LEGACY_ORDERED
        )
        return any(
            row.admission_id in attempts
            or (row.source is AdmissionSource.SUBSCRIPTION and row.subscription_id not in known)
            or (_manual_order(row) and (row.choice.anilist_id, row.choice.number) in manual)
            for item in self._state.acquisitions
            if item.info_hash in stalled and item.requested_action != "cancel"
            for row in item.active_assignments
        )

    def _attempt_previous(self, identifier: str, key: EpisodeKey) -> tuple[bool, str | None]:
        """Whether the next attempt may start now and which closed attempt it replaces (D-12)."""
        matches: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = self._episode_assignments(key)
        for transfer, assignment in matches:
            closed: bool = (
                assignment.subscription_id == identifier and _closed_by_subscription(transfer, assignment)
            ) or (assignment.source is not AdmissionSource.SUBSCRIPTION and assignment.replaced)
            if not closed or (transfer.requested_action == "cancel" and transfer.state is not AcquisitionState.FAILED):
                return False, None
        return True, matches[-1][1].admission_id if matches else None

    def _settled_targets(self, state: WatchState) -> tuple[WatchState, tuple[SubscriptionRecord, ...]]:
        """Settle each subscription target on its episode transfers, closing ended attempts and finished seasons."""
        removed: SubscriptionRecord | None = state.removed_subscription
        records: tuple[SubscriptionRecord, ...] = (*state.subscriptions, *_optional(removed))
        closing: bool = state.policy.auto_enabled
        stalled: frozenset[str] = self._transfers.stalled if closing and self._transfers is not None else frozenset()
        closed: set[str] = (
            _orphan_attempts(state, frozenset(item.subscription_id for item in records), stalled) if closing else set()
        )
        if not closed and not any(item.targets for item in records):
            return state, ()
        index: _EpisodeIndex = _episode_index(state, frozenset(item.anilist_id for item in records))
        now: datetime = self._clock()
        orphans: bool = bool(closed)
        notices: set[NotificationKey] = set()
        settled: dict[str, SubscriptionRecord] = {}
        for record in records:
            targets: tuple[SubscriptionTarget, ...] = tuple(
                self._settled_target(record, item, index, now, stalled if closing else None, closed)
                for item in record.targets
            )
            if targets != record.targets:
                settled[record.subscription_id] = replace(record, targets=targets)
            notices.update(
                (f"subscription:{record.subscription_id}:{item.number}", "exhausted", "")
                for item in targets
                if item.state is TargetState.EXHAUSTED and item.reason != OWNER_CANCELLED
            )
            notices.update(
                key
                for before, after in zip(record.targets, targets, strict=True)
                if (key := _closing_key(record, before, after)) is not None
            )
        subscriptions: tuple[SubscriptionRecord, ...] = tuple(
            settled.get(item.subscription_id, item) for item in state.subscriptions
        )
        finished: tuple[SubscriptionRecord, ...] = tuple(item for item in subscriptions if season_completed(item))
        if not settled and not finished and not orphans:
            return state, ()
        return replace(
            state,
            subscriptions=tuple(item for item in subscriptions if item not in finished),
            removed_subscription=None if removed is None else settled.get(removed.subscription_id, removed),
            acquisitions=(
                tuple(_closed_attempt(item, frozenset(closed), self._now()) for item in state.acquisitions)
                if closed
                else state.acquisitions
            ),
            notified=state.notified | notices,
        ), finished

    def _settled_target(  # noqa: PLR0913, PLR0917 - one target settles on the record, index, clock and closing evidence
        self,
        record: SubscriptionRecord,
        target: SubscriptionTarget,
        index: _EpisodeIndex,
        now: datetime,
        stalled: frozenset[str] | None,
        closed: set[str],
    ) -> SubscriptionTarget:
        if target.state is TargetState.SATISFIED or record.anilist_id is None:
            return target
        rows: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = index.episodes.get(
            (record.anilist_id, target.number), ()
        )
        attempt: tuple[AcquisitionConfirmation, EpisodeAssignment] | None = (
            None if target.admission_id is None else index.admissions.get(target.admission_id)
        )
        fact: str | None = (
            _attempt_fact(attempt, stalled) if target.state is TargetState.ATTEMPTING and stalled is not None else None
        )
        cancelled: bool = (record.anilist_id, target.number) in index.cancelled
        if cancelled and fact not in {None, ATTEMPT_ACTIVE, ATTEMPT_SATISFIED}:
            fact = OWNER_CANCELLED
        facts: TargetFacts = TargetFacts(
            attempt=ATTEMPT_ACTIVE if target.state is TargetState.ATTEMPTING and fact is None else fact,
            manual=_manual_fact(rows, stalled),
            legacy_complete=target.reason == LEGACY_ORDERED
            and any(
                item.number in {None, target.number} and (item.complete or item.operation_id in index.complete)
                for item in index.legacy.get(record.anilist_id, ())
            ),
            check_skipped=attempt is not None and attempt[1].verification == VERIFICATION_SKIPPED,
            refunded=fact in ASSIGNMENT_STOPS,
            dead=_dead_resolution(attempt[1].choice) if attempt is not None and fact in _DEAD_FACTS else None,
            cancelled=cancelled,
        )
        result: SubscriptionTarget = settle_target(target, facts, now)
        if (
            target.admission_id is not None
            and target.state is TargetState.ATTEMPTING
            and result.state not in {TargetState.ATTEMPTING, TargetState.SATISFIED}
        ):
            closed.add(target.admission_id)
        if target.state is TargetState.MANUAL and facts.manual is None and stalled is not None:
            closed.update(assignment.admission_id for _transfer, assignment in rows if _manual_order(assignment))
        return result

    def _observe_subscriptions(self, previous: WatchState, finished: tuple[SubscriptionRecord, ...]) -> None:
        """Report what one durable write changed in the subscriptions: closed attempts, notices and finished seasons."""
        if (
            previous.subscriptions is self._state.subscriptions
            and previous.removed_subscription is self._state.removed_subscription
            and previous.notified is self._state.notified
        ):
            return
        journal: Path = self._store.history_path().with_name("decisions.jsonl")
        current: dict[str, SubscriptionRecord] = {
            item.subscription_id: item
            for item in (*self._state.subscriptions, *_optional(self._state.removed_subscription), *finished)
        }
        for before in (*previous.subscriptions, *_optional(previous.removed_subscription)):
            after: SubscriptionRecord | None = current.get(before.subscription_id)
            if after is not None and after is not before:
                self._observe_targets(before, after, journal)
        for record in finished:
            self._finish_subscription(record)
        for key in self._state.notified - previous.notified:
            self._notify_subscription(key, current, journal)

    def _observe_targets(self, before: SubscriptionRecord, after: SubscriptionRecord, journal: Path) -> None:
        old: dict[int, SubscriptionTarget] = {item.number: item for item in before.targets}
        for target in after.targets:
            was: SubscriptionTarget | None = old.get(target.number)
            if was is None or was == target:
                continue
            if was.state is TargetState.ATTEMPTING and target.state is not TargetState.ATTEMPTING:
                result: str = _attempt_result(target)
                logger.info(
                    "Subscription attempt closed",
                    subscription_id=after.subscription_id,
                    number=target.number,
                    attempt=was.attempts,
                    result=result,
                    reason=target.reason,
                )
                append_decision(
                    journal,
                    "attempt",
                    {
                        **_subscription_key(after, target.number),
                        "attempt": was.attempts,
                        "attempt_result": result,
                        "reason": target.reason,
                    },
                    entry="subscription",
                )
            if target.check_skipped and not was.check_skipped:
                append_decision(
                    journal,
                    "escalation",
                    {**_subscription_key(after, target.number), "reason": "check_skipped"},
                    entry="subscription",
                )

    def _finish_subscription(self, record: SubscriptionRecord) -> None:
        logger.info("Subscription finished", subscription_id=record.subscription_id, targets=len(record.targets))
        try:
            self._history.append(
                HistoryEvent.create(
                    record.subscription_id,
                    record.subscription_id,
                    self._now(),
                    HistoryKind.SUBSCRIPTION_FINISHED,
                    sanitize_event_message(record.title) or record.subscription_id,
                ),
                self._clock(),
            )
        except AniShiftError, OSError, ValueError, TypeError:
            logger.warning("Operational history observation failed")

    def _notify_subscription(
        self, key: NotificationKey, records: Mapping[str, SubscriptionRecord], journal: Path
    ) -> None:
        prefix, _separator, number = key[0].rpartition(":")
        if not prefix.startswith("subscription:") or not number.isdecimal() or key[1] in _CHECK_NOTICES:
            return
        record: SubscriptionRecord | None = records.get(prefix.removeprefix("subscription:"))
        if record is None:
            return
        title: str = _subscription_title(record)
        target: SubscriptionTarget | None = next((item for item in record.targets if item.number == int(number)), None)
        failed: TargetNotice | None = None if target is None else self._attempt_notice(target)
        message: str = f"{title} E{number}: Próby wyczerpane ({MAX_ATTEMPTS} z {MAX_ATTEMPTS})"
        if key[1] == "late":
            message = f"Nie znaleziono {title} E{number} od 7 dni"
        elif key[1] != "exhausted":
            message = f"{title} E{number}: {notice_text(failed or TargetNotice(key[1]), searching=True)}"
        elif failed is not None:
            message = f"{message}, ostatnio {notice_text(failed)}"
        self._escalate(record, _Escalation(int(number), key, message), journal)

    def _escalate(self, record: SubscriptionRecord, escalation: _Escalation, journal: Path) -> None:
        key: NotificationKey = escalation.key
        payload: dict[str, object] = {**_subscription_key(record, escalation.number), "reason": key[1]}
        if key[2].isdecimal():
            payload["attempt"] = int(key[2])
        append_decision(journal, "escalation", payload, entry="subscription")
        logger.info(
            "Subscription notice", subscription_id=record.subscription_id, number=escalation.number, reason=key[1]
        )
        self._publish_notification(
            "Subskrypcja", sanitize_event_message(escalation.message) or _subscription_title(record), None
        )

    def _escalations(
        self, record: SubscriptionRecord, decided: Mapping[int, _Decided], now: datetime
    ) -> tuple[_Escalation, ...]:
        """Return the escalation notices one check owes for the due targets of *record*, each reason at most once."""
        found: list[_Escalation] = []
        for target in record.targets:
            if target.state is not TargetState.DUE:
                continue
            made: _Decided | None = decided.get(target.number)
            escalation: _Escalation | None = (
                None if made is None else self._decided_escalation(record, target, made, now)
            )
            if escalation is not None:
                found.append(escalation)
            down: _Escalation | None = self._sources_escalation(record, target, now)
            if down is not None:
                found.append(down)
        return tuple(found)

    def _decided_escalation(
        self, record: SubscriptionRecord, target: SubscriptionTarget, made: _Decided, now: datetime
    ) -> _Escalation | None:
        key: NotificationKey = (
            f"subscription:{record.subscription_id}:{target.number}",
            made.decision.blocker.value,
            "",
        )
        if key in self._state.notified or not self._decision_due(record, target, made.decision, now):
            return None
        message: str = f"{_subscription_title(record)} E{target.number}: {notice_text(_blocker_notice(target, made))}"
        return _Escalation(target.number, key, message)

    def _decision_due(
        self, record: SubscriptionRecord, target: SubscriptionTarget, decision: ChoiceDecision, now: datetime
    ) -> bool:
        """Whether a blocked target has reached its decision deadline, its Polish wait but at least two hours."""
        polish: datetime | None = self._polish_deadline(record, target)
        if decision.blocker not in _FAILURE_BLOCKERS or polish is None or target.due_at is None:
            return False
        return now >= decision_deadline(datetime.fromisoformat(target.due_at), polish)

    def _sources_escalation(
        self, record: SubscriptionRecord, target: SubscriptionTarget, now: datetime
    ) -> _Escalation | None:
        key: NotificationKey = (f"subscription:{record.subscription_id}:{target.number}", "sources_down", "")
        notice: TargetNotice | None = _sources_notice(target, now)
        if notice is None or notice.cause is None or key in self._state.notified:
            return None
        return _Escalation(target.number, key, f"{_subscription_title(record)} E{target.number}: {notice_text(notice)}")

    def _attempt_notice(self, target: SubscriptionTarget) -> TargetNotice | None:
        """Return why the last automatic attempt of *target* failed, with the check rejection that ended it."""
        reason: str | None = target.reason
        if target.started < 1 or reason is None:
            return None
        if reason != "rejected":
            return TargetNotice(reason)
        verification: str = next(
            (
                assignment.verification or ""
                for transfer in self._state.acquisitions
                for assignment in transfer.assignments
                if assignment.admission_id == target.admission_id
            ),
            "",
        )
        return TargetNotice(reason, verification.removeprefix(VERIFICATION_REJECT) or None)

    def _subscription_source_present(self, acquisition: AcquisitionConfirmation) -> bool:
        targets: dict[str, WorkflowTarget] = self._recorded_targets()
        names: tuple[str, ...] = (
            acquisition.required_files if acquisition.state is AcquisitionState.COMPLETE else acquisition.complete_files
        )
        for name in names:
            relative: Path = Path(acquisition.directory) / name
            route: WorkflowRoute = resolve_route(relative.parent)
            artifact: ArtifactName | None = classify_artifact(relative, route)
            if artifact is not None:
                target: WorkflowTarget | None = targets.get(create_group_id(relative.parent, artifact.stem))
                artifact = classify_artifact(relative, replace(route, target=target or route.target))
            if artifact is not None and artifact.is_primary and (self._service.workspace_root / relative).is_file():
                return True
        return False

    def _acquisition_command(self, request: ControlRequest) -> ControlResponse:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None:
            return _invalid("No acquisition service is configured")
        payload: Mapping[str, object] = request.payload
        budget: AbstractContextManager[None] = (
            acquisition.episode_requests()
            if payload.get("operation") in _EPISODE_READS
            else acquisition.requests("user")
        )
        with budget, acquisition.observe_decisions(partial(self._record_decision, command_id=request.command_id)):
            if payload.get("operation") == "titles":
                return self._titles_read(acquisition, str(payload.get("query", "")))
            read: ControlResponse | None = (
                self._franchise_read(request, acquisition)
                if payload.get("operation") == "franchise"
                else _catalog_read(
                    acquisition,
                    payload,
                    self._source_switches() if payload.get("operation") == "offer" else SourceSwitches(),
                )
            )
            if read is not None:
                return read
            candidate: TitleCandidate = decode_view(TitleCandidate, payload.get("candidate"))
            if payload.get("operation") == "season":
                return ControlResponse.succeeded(encode_view(acquisition.season_context(candidate)))
            if payload.get("operation") != "releases":
                return _invalid("Unknown acquisition operation")
            episodes: EpisodeRange | None = (
                decode_view(EpisodeRange, payload["episodes"]) if payload.get("episodes") is not None else None
            )
            context: SeasonContext | None = (
                decode_view(SeasonContext, payload["context"]) if payload.get("context") is not None else None
            )
            return ControlResponse.succeeded(
                encode_view(
                    acquisition.search_title(
                        candidate,
                        episodes=episodes,
                        context=context,
                        order=CatalogOrder(str(payload.get("order", "newest"))),
                    )
                )
            )

    def _titles_read(self, acquisition: AcquisitionService, query: str) -> ControlResponse:
        found: tuple[TitleCandidate, ...] = acquisition.find_titles(query)
        urls: dict[int, str] = {item.anilist_id: item.cover_url for item in found if item.cover_url is not None}
        if urls:
            self._queue.put(lambda: self._want_covers(urls))
        return ControlResponse.succeeded({"items": [encode_view(item) for item in found]})

    def _want_covers(self, urls: Mapping[int, str]) -> None:
        self._cover_urls.update(urls)
        self._request_covers()

    def _franchise_read(self, request: ControlRequest, acquisition: AcquisitionService) -> ControlResponse:
        token: EventCancellationToken = EventCancellationToken()
        session: str | None = request.session_id
        if session is not None:
            with self._previews_lock:
                if session in self._closed_sessions:
                    return _refuse(RefusalReason.SESSION_CLOSED)
                self._catalog_reads[session] = token
        try:
            anilist_id: int = decode_view(int, request.payload.get("anilist_id"))
            return ControlResponse.succeeded(encode_view(acquisition.franchise(anilist_id, cancel=token)))
        finally:
            if session is not None:
                with self._previews_lock:
                    self._catalog_reads.pop(session, None)

    def _download_command(self, request: ControlRequest) -> ControlResponse:
        acquisition: AcquisitionService | None = self._service.acquisition
        raw: object = request.payload.get("choices")
        if acquisition is None or not isinstance(raw, list) or not raw:
            return _invalid("A download requires selected releases")
        anilist_id: object = request.payload.get("anilist_id")
        offset: object = request.payload.get("episode_offset")
        if (anilist_id is not None and (type(anilist_id) is not int or anilist_id < 1)) or (
            offset is not None and (type(offset) is not int or offset < 0)
        ):
            return _invalid("A download context requires a positive AniList ID and a non-negative episode offset")
        choices: tuple[ReleaseChoice, ...] = tuple(decode_view(ReleaseChoice, item) for item in raw)
        entry: int | None = anilist_id if isinstance(anilist_id, int) else None
        shift: int | None = offset if isinstance(offset, int) else None
        scopes: dict[str, LegacyScope | None] = {
            choice.release.info_hash.casefold(): None
            if entry is None
            else LegacyScope(entry, _choice_number(choice, shift))
            for choice in choices
        }
        chosen: tuple[ReleaseChoice, ...]
        response: ControlResponse
        chosen, response = self._on_owner(lambda: self._accept_download(request, choices, scopes))
        if not response.ok or not chosen:
            return response
        try:
            with acquisition.requests("user_download"):
                for choice in chosen:
                    acquisition.download((choice,))
                self._confirm_download(acquisition, frozenset(choice.release.info_hash.casefold() for choice in chosen))
        finally:
            self._on_owner(lambda: self._reconcile_acquisitions(frozenset()))
        return self._on_owner(lambda: self._download_summary(choices, chosen, response))

    def _confirm_download(self, acquisition: AcquisitionService, hashes: frozenset[str]) -> None:
        observed: Callable[[], bool] = partial(self._observed, hashes)
        for present in acquisition.observe_added(hashes, may_observe=lambda: self._on_owner(observed)):
            self._on_owner(partial(self._reconcile_acquisitions, present))

    def _observed(self, hashes: frozenset[str]) -> bool:
        return any(self._working(item) for item in self._state.acquisitions if item.info_hash in hashes)

    def _download_summary(
        self,
        choices: tuple[ReleaseChoice, ...],
        sent: tuple[ReleaseChoice, ...],
        response: ControlResponse,
    ) -> ControlResponse:
        sent_hashes: set[str] = {item.release.info_hash.casefold() for item in sent}
        remaining: set[str] = {item.release.info_hash.casefold() for item in choices} - sent_hashes
        if not remaining:
            return response
        accepted: set[str] = {
            item.info_hash
            for item in self._state.acquisitions
            if item.info_hash in remaining and item.state in {AcquisitionState.ACCEPTED, AcquisitionState.COMPLETE}
        }
        if remaining <= accepted:
            return response
        return ControlResponse.refused(
            ControlErrorCode.REFUSED,
            "Some selected releases already have a recorded download intent",
            "download_recorded",
            details={"sent": len(sent_hashes), "accepted": len(accepted), "uncertain": len(remaining - accepted)},
        )

    def _accept_download(
        self,
        request: ControlRequest,
        choices: tuple[ReleaseChoice, ...],
        scopes: Mapping[str, LegacyScope | None],
    ) -> tuple[tuple[ReleaseChoice, ...], ControlResponse]:
        receipt: CommandReceipt | None = self._receipt(request)
        if receipt is not None:
            return (), ControlResponse.succeeded(dict(receipt.outcome))
        if self._shutting_down or not self._finish_pending_commands():
            return (), _refuse(RefusalReason.SHUTTING_DOWN)
        existing: set[str] = {item.info_hash for item in self._state.acquisitions}
        unique: dict[str, ReleaseChoice] = {choice.release.info_hash.casefold(): choice for choice in choices}
        if all(self._admitted_elsewhere(scopes.get(key)) for key in unique):
            return (), ControlResponse.refused(ControlErrorCode.REFUSED, _EPISODE_ADMITTED, "episode_admitted")
        chosen: tuple[ReleaseChoice, ...] = tuple(
            choice
            for key, choice in unique.items()
            if key not in existing and not self._admitted_elsewhere(scopes.get(key))
        )
        confirmations: list[AcquisitionConfirmation] = [
            AcquisitionConfirmation(
                token_hex(_ID_BYTES),
                choice.release.info_hash,
                "",
                (),
                AcquisitionState.PENDING_SEND,
                RequestOrigin.USER,
                None,
                str(choice.episode) if choice.episode is not None else None,
                self._now(),
                nyaa_release_id=AcquisitionService.retained_reference(choice)[0],
                release_title=AcquisitionService.retained_reference(choice)[1],
                legacy_scope=scopes.get(choice.release.info_hash.casefold()),
            )
            for choice in chosen
        ]
        outcome: CommandOutcome = {"count": len(chosen), "directory": str(self._service.workspace_root)}
        failure: ControlResponse | None = self._commit(
            request,
            replace(
                self._state,
                acquisitions=(*self._state.acquisitions, *confirmations),
            ),
            outcome,
        )
        response: ControlResponse = failure or ControlResponse.succeeded(dict(outcome))
        if failure is not None or chosen:
            return chosen, response
        return (), self._download_summary(choices, (), response)

    def _restore_provider_locks(self) -> None:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None or acquisition.request_control is None:
            return
        acquisition.request_control.restore(
            {item.provider: datetime.fromisoformat(item.until).timestamp() for item in self._state.provider_locks},
            lambda provider, until: self._queue.put(partial(self._persist_provider_lock, provider, until)),
        )

    def _persist_provider_lock(self, provider: str, until: float) -> None:
        try:
            self._save_provider_lock(provider, until)
        except OSError:
            logger.warning("Provider cooldown could not be persisted", provider=provider)

    def _save_provider_lock(self, provider: str, until: float) -> None:
        deadline: ProviderLock = ProviderLock(provider, datetime.fromtimestamp(until, UTC).isoformat(), "rate_limit")
        locks: tuple[ProviderLock, ...] = tuple(
            item for item in self._state.provider_locks if item.provider != provider
        )
        if not self._save(replace(self._state, provider_locks=(*locks, deadline))):
            self._subscriptions_problem = _STATE_NOT_SAVED
            raise OSError(_STATE_NOT_SAVED)
        self._publish_state()

    def _admitted_elsewhere(self, scope: LegacyScope | None) -> bool:
        return scope is not None and legacy_conflict(self._state, scope)

    def admit_episode(self, command_id: str, choice: EpisodeChoice) -> ControlResponse:
        """Record one prepared catalogue episode and its receipt in one save, before any client effect."""
        return self._on_owner(lambda: self._admit_episode(command_id, choice))

    def _episode_states(self, request: ControlRequest) -> ControlResponse:
        try:
            entry: int = decode_view(int, request.payload.get("anilist_id"))
            numbers: tuple[int, ...] = decode_view(tuple[int, ...], request.payload.get("numbers"))
            keys: tuple[EpisodeKey, ...] = tuple(EpisodeKey(entry, number) for number in numbers)
            validate_episode_keys(keys)
        except ValueError, TypeError:
            return _invalid("Episode states require 1-100 unique positive numbers of one entry")
        batches: Mapping[EpisodeKey, str] = self._status_batches()
        return ControlResponse.succeeded(
            {"items": [encode_view(self._episode_status(key, batches=batches)) for key in keys]}
        )

    def _status_batches(self) -> dict[EpisodeKey, str]:
        """Return the batch results an episode state shows, without past lookups and admissions."""
        return {
            key: reason
            for key, reason in self._batch_reasons().items()
            if reason not in _LOOKUP_REFUSALS and reason not in _ADMISSION_RESULTS
        }

    def _episode_files_command(self, request: ControlRequest) -> ControlResponse:  # noqa: PLR0911
        receipt: CommandReceipt | None = self._on_owner(lambda: self._receipt(request))
        if receipt is not None:
            if receipt.outcome.get("selection") != _episode_command_signature(request):
                return ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
            return ControlResponse.succeeded(dict(receipt.outcome))
        admission: str | None = _text(request.payload, "admission_id")
        acquisition: AcquisitionService | None = self._service.acquisition
        if admission is None or acquisition is None:
            return _invalid("An episode file command requires an admission and an acquisition service")
        selected: EpisodeFile | None = None
        if request.kind == "episode_file_choose":
            try:
                selected = decode_view(EpisodeFile, request.payload.get("file"))
            except ValueError, TypeError:
                return _invalid("A file choice requires an index, relative path and size")
        current: tuple[AcquisitionConfirmation, EpisodeAssignment] | None = self._on_owner(
            lambda: self._unresolved_episode(admission)
        )
        if current is None:
            return ControlResponse.refused(
                ControlErrorCode.STALE_PREVIEW, "The episode admission changed", EpisodeReason.EPISODE_CHANGED
            )
        transfer, assignment = current
        files: tuple[TorrentFile, ...] = acquisition.transfer_files(transfer.info_hash)
        revision: str = file_map_revision(files)
        if selected is None:
            view: EpisodeFiles = EpisodeFiles(
                assignment.admission_id,
                revision,
                tuple(
                    EpisodeFile(item.index, torrent_relative_path(item.name).as_posix(), item.size)
                    for item in files
                    if torrent_relative_path(item.name).suffix.casefold() in VIDEO_SOURCE_SUFFIXES
                ),
            )
            return ControlResponse.succeeded(encode_view(view))
        return self._on_owner(
            partial(self._choose_episode_file, request, transfer, assignment, files, revision, selected)
        )

    def _unresolved_episode(self, admission: str | None) -> tuple[AcquisitionConfirmation, EpisodeAssignment] | None:
        return next(
            (
                (transfer, assignment)
                for transfer in self._state.acquisitions
                for assignment in transfer.active_assignments
                if assignment.admission_id == admission and _awaits_file(transfer, assignment)
            ),
            None,
        )

    def _choose_episode_file(  # noqa: PLR0911, PLR0913, PLR0917
        self,
        request: ControlRequest,
        transfer: AcquisitionConfirmation,
        assignment: EpisodeAssignment,
        files: tuple[TorrentFile, ...],
        revision: str,
        selected: EpisodeFile,
    ) -> ControlResponse:
        receipt: CommandReceipt | None = self._receipt(request)
        if receipt is not None:
            if receipt.outcome.get("selection") != _episode_command_signature(request):
                return ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
            return ControlResponse.succeeded(dict(receipt.outcome))
        if not self._working(transfer):
            return _refuse(RefusalReason.PAUSED)
        current: AcquisitionConfirmation | None = self._confirmation(transfer.operation_id)
        if (
            current is None
            or current.selection_revision != transfer.selection_revision
            or assignment not in current.active_assignments
            or current.state is not AcquisitionState.ACCEPTED
            or request.payload.get("revision") != revision
        ):
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, _FILE_MAP_CHANGED, "file_map_changed")
        transfer = current
        video: TorrentFile | None = next(
            (
                item
                for item in files
                if (item.index, torrent_relative_path(item.name).as_posix(), item.size)
                == (selected.index, selected.path, selected.size)
            ),
            None,
        )
        if video is None or torrent_relative_path(video.name).suffix.casefold() not in VIDEO_SOURCE_SUFFIXES:
            return _invalid("The selected video is not in the shown file map")
        reserved: tuple[FileReservation, ...] = tuple(
            (item.index, torrent_relative_path(item.name).as_posix(), item.size)
            for item in video_sidecars(files, video)
        )
        if any(
            selected.path == path
            for other in transfer.assignments
            if _holds_files(other, assignment)
            for _index, path, _size in other.files
        ):
            return ControlResponse.refused(
                ControlErrorCode.CONFLICT, "This video was already assigned", "episode_file_taken"
            )
        updated: AcquisitionConfirmation = replace(
            transfer,
            assignments=tuple(
                replace(item, files=reserved, file_map=revision)
                if item.admission_id == assignment.admission_id
                else item
                for item in transfer.assignments
            ),
            selection_revision=transfer.selection_revision + 1,
            problem=None,
            updated_at=self._now(),
        )
        outcome: CommandOutcome = {
            "admission_id": assignment.admission_id,
            "operation_id": transfer.operation_id,
            "selection": _episode_command_signature(request),
        }
        state: WatchState = replace(
            self._state, acquisitions=tuple(updated if item is transfer else item for item in self._state.acquisitions)
        )
        if not self._save(record_command(state, CommandReceipt(request.command_id, self._now(), outcome))):
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED)
        self._transfers_forget(transfer.info_hash)
        self._schedule_transfers()
        self._publish_state()
        return ControlResponse.succeeded(dict(outcome))

    def _episode_status(
        self,
        key: EpisodeKey,
        *,
        matches: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] | None = None,
        batches: Mapping[EpisodeKey, str] | None = None,
    ) -> EpisodeStatus:
        """Project one episode; callers projecting many pass its sorted assignments and ``_batch_reasons`` once."""
        if matches is None:
            matches = self._episode_assignments(key)
        if matches and _closed_by_subscription(*matches[-1]):
            return self._target_status(EpisodeStatus(key, "not_ordered"))
        status: EpisodeStatus = (
            self._assignment_status(*matches[-1]) if matches else self._legacy_episode_status(key, batches)
        )
        if status.state == "not_ordered" and status.reason is None and not status.uncertain:
            return self._target_status(status)
        if matches:
            status = replace(status, notices=self._polish_notices(matches[-1][1]))
        if not self._ready_result_missing(status):
            return status
        return EpisodeStatus(
            key, "not_ordered", EpisodeReason.RESULT_MISSING, status.admission_id, status.operation_id, status.uncertain
        )

    def _target_status(self, status: EpisodeStatus) -> EpisodeStatus:
        """Show an unordered episode in the phase of the subscription target that follows it."""
        found: tuple[SubscriptionRecord, SubscriptionTarget] | None = next(
            (
                (record, item)
                for record in self._state.subscriptions
                if record.anilist_id == status.key.anilist_id
                for item in record.targets
                if item.number == status.key.number
            ),
            None,
        )
        if found is None:
            return status
        record, target = found
        now: datetime = self._clock()
        reason: EpisodeReason | None = self._target_phase(record, target, now)
        if reason is None or reason is EpisodeReason.SUBSCRIPTION_PAUSED:
            return status if reason is None else replace(status, reason=reason)
        notices: tuple[TargetNotice, ...] = self._target_notices(record, target, now)
        if target.state is not TargetState.DUE:
            return replace(status, reason=reason, notices=notices)
        waiting: datetime | None = self._polish_waiting(record, target, now)
        return replace(
            status,
            reason=reason,
            polish=self._polish_history(record, target).value,
            polish_wait_until=None if waiting is None else waiting.astimezone(UTC).isoformat(),
            polish_skipped=skip_active(target),
            notices=notices,
        )

    def _target_phase(  # noqa: PLR0911
        self, record: SubscriptionRecord, target: SubscriptionTarget, now: datetime
    ) -> EpisodeReason | None:
        """Return the phase every view shows for *target*, or nothing while its transfers speak for it."""
        if target.reason == OWNER_CANCELLED:
            return EpisodeReason.SUBSCRIPTION_CANCELLED
        if target.state is TargetState.EXHAUSTED:
            return EpisodeReason.SUBSCRIPTION_EXHAUSTED
        if target.state is TargetState.ATTEMPTING:
            return EpisodeReason.ADMITTED
        if target.state not in {TargetState.AWAITING_AIRING, TargetState.DUE}:
            return None
        if record.paused or not self._state.policy.auto_enabled:
            return EpisodeReason.SUBSCRIPTION_PAUSED
        if target.state is TargetState.AWAITING_AIRING:
            return EpisodeReason.SUBSCRIPTION_AWAITING_AIRING
        if self._polish_waiting(record, target, now) is not None:
            return EpisodeReason.SUBSCRIPTION_AWAITING_POLISH
        if target.blocker in {Blocker.NO_ADMISSIBLE, Blocker.THRESHOLD}:
            return EpisodeReason.SUBSCRIPTION_NO_CERTAIN_RELEASE
        return EpisodeReason.SUBSCRIPTION_AWAITING_RELEASE

    def _target_notices(
        self, record: SubscriptionRecord, target: SubscriptionTarget, now: datetime
    ) -> tuple[TargetNotice, ...]:
        """Return why *target* has no download yet: its failed attempt, the blocker it kept and its sources."""
        if target.reason == OWNER_CANCELLED:
            return ()
        failed: TargetNotice | None = self._attempt_notice(target)
        notices: list[TargetNotice] = [] if failed is None else [failed]
        if target.state is not TargetState.DUE:
            return tuple(notices)
        if target.blocker is not None:
            notices.append(_kept_notice(target, target.blocker))
        down: TargetNotice | None = _sources_notice(target, now)
        if down is not None:
            notices.append(down)
        return tuple(notices)

    def _polish_notices(self, assignment: EpisodeAssignment) -> tuple[TargetNotice, ...]:
        """Return how long the choice of an automatic attempt waited before it took a release without Polish."""
        if assignment.source is not AdmissionSource.SUBSCRIPTION:
            return ()
        target: SubscriptionTarget | None = next(
            (
                item
                for record in self._state.subscriptions
                if record.subscription_id == assignment.subscription_id
                for item in record.targets
                if item.number == assignment.choice.number
            ),
            None,
        )
        if target is None or target.polish_buffer_min is None:
            return ()
        return (TargetNotice(NO_POLISH_AFTER_WAIT, str(target.polish_buffer_min)),)

    def _ready_result_missing(self, status: EpisodeStatus) -> bool:
        """Whether a ready episode's recorded main result, or its source video without one, is gone from disk."""
        if status.state != "ready":
            return False
        ready: ReadyGroup | None = next(
            (item for item in self._state.ready_groups if item.set_id == status.set_id), None
        )
        if ready is None:
            return False
        names: tuple[str, ...] = (
            (ready.main_result,)
            if ready.main_result is not None
            else tuple(name for name in ready.sources if Path(name).suffix.casefold() in VIDEO_SOURCE_SUFFIXES)
        )
        return bool(names) and all(file_identity(self._service.workspace_root, name) is None for name in names)

    def _assignment_status(self, transfer: AcquisitionConfirmation, assignment: EpisodeAssignment) -> EpisodeStatus:
        key: EpisodeKey = EpisodeKey(assignment.choice.anilist_id, assignment.choice.number)
        uncertain: bool = assignment.choice.verdict is not IdentityVerdict.MATCH
        if assignment.handed_off:
            return self._handed_off_status(key, transfer, assignment, uncertain=uncertain)
        reason: str | None = EpisodeReason.TRANSFER_FAILED if transfer.problem is not None else None
        complete: frozenset[str] = frozenset(transfer.complete_files)
        downloaded: bool = assignment.admission_id in self._checking or (
            bool(assignment.files) and all(path in complete for _index, path, _size in assignment.files)
        )
        if downloaded:
            if assignment.publication is not None and assignment.publication.problem is not None:
                reason = EpisodeReason.PUBLICATION_FAILED
            elif assignment.publication is None and assignment.admission_id in self._unnamed:
                reason = EpisodeReason.EPISODE_NAME_WAITING
            elif assignment.source is AdmissionSource.SUBSCRIPTION and assignment.publication is None:
                reason = EpisodeReason.SUBSCRIPTION_CHECKING
        elif not self._replacement_ready(transfer):
            reason = EpisodeReason.WAITING_PREVIOUS_TRANSFER
        if _awaits_file(transfer, assignment):
            reason = EpisodeReason.EPISODE_FILE_UNRESOLVED
        state, reason, _set_id = self._lifecycle_status(transfer, None, downloaded=downloaded, reason=reason)
        return EpisodeStatus(
            key,
            state,
            reason,
            assignment.admission_id,
            transfer.operation_id,
            uncertain,
            attempt=assignment.source is AdmissionSource.SUBSCRIPTION,
        )

    def _handed_off_status(
        self, key: EpisodeKey, transfer: AcquisitionConfirmation, assignment: EpisodeAssignment, *, uncertain: bool
    ) -> EpisodeStatus:
        """Project a handed-off episode through its processing request and ready result, never a guess."""
        publication: EpisodePublication | None = assignment.publication
        names: frozenset[str] = frozenset(() if publication is None else (item.name for item in publication.files))
        group_id: str | None = assignment.group_id or _published_group(names)
        state: str
        reason: str | None
        set_id: str | None
        state, reason, set_id = self._lifecycle_status(transfer, group_id, downloaded=True, handed_off=True)
        if (
            state == "downloaded"
            and publication is not None
            and any(file_stamp(self._service.workspace_root / item.name) != item.stamp for item in publication.files)
        ):
            reason = EpisodeReason.PUBLICATION_MISSING
        if reason is None and state != "ready" and assignment.verification == VERIFICATION_SKIPPED:
            reason = EpisodeReason.SUBSCRIPTION_CHECK_SKIPPED
        return EpisodeStatus(
            key,
            state,
            reason,
            assignment.admission_id,
            transfer.operation_id,
            uncertain,
            set_id,
            retry_group=self._retry_group(state, group_id),
        )

    def _retry_group(self, state: str, group_id: str | None) -> str | None:
        """Return the group a retry of this failed episode resumes, when its source is still on disk."""
        return group_id if state == "processing_failed" and group_id in self._failed_sources() else None

    def _lifecycle_status(
        self,
        transfer: AcquisitionConfirmation,
        group_id: str | None,
        *,
        downloaded: bool = False,
        handed_off: bool = False,
        reason: str | None = None,
    ) -> tuple[str, str | None, str | None]:
        ready: ReadyGroup | None = self._ready_record(group_id)
        if ready is not None:
            return "ready", None, ready.set_id
        request: ProcessingRequest | None = next(
            (item for item in reversed(self._state.requests) if group_id in item.group_ids), None
        )
        if (transfer.state is AcquisitionState.COMPLETE and transfer.problem) or group_id in self._ready_problems:
            reason = EpisodeReason.FINALIZATION_FAILED
        if request is not None:
            failed: bool = request.state in {RequestState.FAILED, RequestState.PARTIAL, RequestState.CANCELLED}
            done: str | None = group_id if group_id in self._succeeded_groups(request) else None
            if done is None and failed and group_id is not None:
                done = self._ready_elsewhere(request, group_id)
            if done is not None:
                return "ready", reason, done
            return "processing_failed" if failed else "processing", reason, None
        if not (handed_off and _ended_by_cancel(transfer)) and (
            transfer.state in {AcquisitionState.FAILED, AcquisitionState.UNCERTAIN}
            or (transfer.problem and transfer.state is not AcquisitionState.COMPLETE)
        ):
            return "processing_failed", reason or EpisodeReason.TRANSFER_FAILED, None
        if downloaded or transfer.state is AcquisitionState.COMPLETE:
            return "downloaded", reason, None
        return "downloading" if _content_started(transfer) else "ordered", reason, None

    def _ready_elsewhere(self, request: ProcessingRequest, group_id: str) -> str | None:
        video: tuple[int, int] | None = _video_stamp(request.fingerprints.get(group_id, ()))
        if video is None:
            return None
        other: str | None = next(
            (
                identifier
                for item in reversed(self._state.requests)
                for identifier, fingerprint in item.fingerprints.items()
                if identifier != group_id
                and _video_stamp(fingerprint) == video
                and identifier in self._succeeded_groups(item)
            ),
            None,
        )
        if other is None:
            return None
        ready: ReadyGroup | None = self._ready_record(other)
        return other if ready is None else ready.set_id

    def _ready_record(self, group_id: str | None) -> ReadyGroup | None:
        return next((item for item in self._state.ready_groups if group_id in {item.set_id, item.group_id}), None)

    def _legacy_episode_status(self, key: EpisodeKey, batches: Mapping[EpisodeKey, str] | None) -> EpisodeStatus:
        records: tuple[AcquisitionConfirmation, ...] = self._legacy_episode_records(key)
        exact: tuple[AcquisitionConfirmation, ...] = tuple(
            item
            for item in records
            if (item.legacy_scope.number if item.legacy_scope is not None else legacy_number(item.episode))
            == key.number
        )
        if len(exact) == len(records) == 1:
            transfer: AcquisitionConfirmation = exact[0]
            rows: dict[str, dict[str, object]] = self._download_materials(transfer)
            groups: tuple[str, ...] = tuple(identifier for identifier, row in rows.items() if row.get("group_id"))
            state: str
            reason: str | None
            set_id: str | None
            group_id: str | None = groups[0] if len(groups) == 1 else None
            state, reason, set_id = self._lifecycle_status(transfer, group_id)
            return EpisodeStatus(
                key,
                state,
                reason,
                operation_id=transfer.operation_id,
                set_id=set_id,
                retry_group=self._retry_group(state, group_id),
            )
        conflict: AdmissionConflict | None = episode_conflict(self._state, key.anilist_id, key.number)
        if conflict is not None:
            return EpisodeStatus(key, "possibly_admitted", conflict.value)
        for stored in self._episode_offers.values():
            if stored.closed or stored.failed or not stored.revisions:
                continue
            view: EpisodeOfferView = stored.revisions[len(stored.revisions)]
            if view.offer.key != key or view.offer.suggestion is None:
                continue
            candidate: RankedCandidate = view.offer.candidates[view.offer.suggestion]
            if self._transfer_conflict(candidate.stream.info_hash):
                return EpisodeStatus(key, "processing_failed", AdmissionConflict.TRANSFER_RECORDED.value)
        batched: str | None = (self._batch_reasons() if batches is None else batches).get(key)
        if batched is None:
            return EpisodeStatus(key, "not_ordered")
        return EpisodeStatus(
            key, "processing_failed" if batched == AdmissionConflict.TRANSFER_RECORDED else "not_ordered", batched
        )

    def _batch_reasons(self) -> Mapping[EpisodeKey, str]:
        """Return the reason of every episode's latest recorded batch result, decoding the receipts once per change."""
        receipts: tuple[CommandReceipt, ...] = self._state.command_receipts
        if self._batches is not None and self._batches[0] is receipts:
            return self._batches[1]
        reasons: dict[EpisodeKey, str] = {}
        for receipt in receipts:
            if receipt.outcome.get("kind") != "episode_download":
                continue
            batch: EpisodeBatch = decode_view(EpisodeBatch, json.loads(str(receipt.outcome["batch"])))
            reasons.update((item.key, item.reason) for item in batch.results)
        self._batches = (receipts, MappingProxyType(reasons))
        return self._batches[1]

    def _legacy_episode_records(self, key: EpisodeKey) -> tuple[AcquisitionConfirmation, ...]:
        operations: frozenset[str] = frozenset(
            item.operation_id for item in self._legacy_orders(key) if item.operation_id is not None
        )
        return tuple(
            item
            for item in self._state.acquisitions
            if (item.legacy_scope is not None and item.legacy_scope.covers(key.anilist_id, key.number))
            or (item.legacy_scope is None and item.operation_id in operations)
        )

    def _episode_assignments(self, key: EpisodeKey) -> tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...]:
        return _latest_last(
            (transfer, assignment)
            for transfer in self._state.acquisitions
            for assignment in transfer.protected_assignments
            if (assignment.choice.anilist_id, assignment.choice.number) == (key.anilist_id, key.number)
        )

    def _episode_conflicts(self, key: EpisodeKey) -> tuple[str, ...]:
        records: tuple[AcquisitionConfirmation, ...] = self._legacy_episode_records(key)
        current: frozenset[str] = frozenset(item.operation_id for item in records)
        references: set[str] = {_legacy_reference(item) for item in records}
        references.update(item.reference for item in self._legacy_orders(key) if item.operation_id not in current)
        return tuple(sorted(references))

    def _episode_offer(self, request: ControlRequest) -> ControlResponse:
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None or request.session_id is None:
            return _invalid("An episode offer requires an acquisition service and a connected session")
        generation: str = token_hex(_ID_BYTES)
        try:
            key: EpisodeKey = decode_view(EpisodeKey, request.payload.get("key"))
            validate_episode_keys((key,))
            prepared: ControlResponse | tuple[str | None, tuple[str, ...]] = self._begin_episode_offer(request, key)
        except ValueError, TypeError:
            return _invalid("An episode offer requires a valid key and readable conflict")
        if isinstance(prepared, ControlResponse):
            return prepared
        previous, conflict = prepared
        self._episode_offers[str(request.session_id)] = _OfferSession(generation, key, previous, conflict)
        switches: SourceSwitches = self._source_switches()
        self._active_io += 1
        self._pool.submit(self._run_episode_offer, request, generation, key, switches)
        return ControlResponse.succeeded({"offer_id": generation, "instance_id": self._instance_id})

    def _run_episode_offer(
        self, request: ControlRequest, generation: str, key: EpisodeKey, switches: SourceSwitches
    ) -> None:
        try:
            self._search_episode_offer(request, generation, key, switches)
        except (AniShiftError, OSError, ValueError) as problem:
            reason: str = failure_code(problem) or _COMMAND_FAILURE_REASON
            logger.warning(
                "Episode offer failed",
                error_class=type(problem).__name__,
                reason=reason,
                command_kind="episode_offer_start",
                command_id=request.command_id,
            )
            self._on_owner(partial(self._fail_episode_offer, request, generation, reason))
        except Exception as problem:  # noqa: BLE001
            self._on_owner(partial(self._fail_episode_offer, request, generation, _COMMAND_FAILURE_REASON))
            logger.warning("Episode offer interrupted by an unexpected failure", error_class=type(problem).__name__)
        finally:
            self._queue.put(self._finish_io)

    def _search_episode_offer(
        self, request: ControlRequest, generation: str, key: EpisodeKey, switches: SourceSwitches
    ) -> None:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None:
            return

        def publish(offer: EpisodeOffer, target: dict[str, object]) -> None:
            self._on_owner(partial(self._store_partial_offer, request, generation, offer, target))

        with (
            acquisition.episode_requests(),
            acquisition.observe_decisions(partial(self._record_decision, command_id=generation)),
        ):
            read: ListingRead = acquisition.read_listing(key.anilist_id)
            if not any(item.number == key.number and item.aired for item in read.listing.episodes):
                self._on_owner(partial(self._fail_episode_offer, request, generation, EpisodeReason.EPISODE_NOT_AIRED))
                return
            exclude: Callable[[StreamCandidate], bool] | None = (
                self._on_owner(partial(self._pair_exclusion, key))
                if request.payload.get("repeat") or request.payload.get("previous_admission_id")
                else None
            )
            offer: EpisodeOffer
            target: dict[str, object]
            offer, target = acquisition.search_episode(key, switches, read=read, on_partial=publish, exclude=exclude)
        self._on_owner(partial(self._store_final_offer, request, generation, offer, target))

    def _begin_episode_offer(
        self,
        request: ControlRequest,
        key: EpisodeKey,
    ) -> ControlResponse | tuple[str | None, tuple[str, ...]]:
        if request.session_id in self._closed_sessions:
            return _refuse(RefusalReason.SESSION_CLOSED)
        previous: str | None = _text(request.payload, "previous_admission_id")
        repeating: bool = decode_view(bool, request.payload.get("repeat", False)) or previous is not None
        matches: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = self._episode_assignments(key)
        conflict: tuple[str, ...] = self._episode_conflicts(key) if repeating else ()
        if repeating and matches:
            latest: EpisodeAssignment = matches[-1][1]
            if previous is not None and previous != latest.admission_id:
                return ControlResponse.refused(
                    ControlErrorCode.STALE_PREVIEW, "The previous admission changed", EpisodeReason.EPISODE_CHANGED
                )
            previous = latest.admission_id
        if repeating and not matches and not conflict:
            return _invalid("Repeat requires a previous admission or a possible legacy conflict")
        return previous, conflict

    def _store_partial_offer(
        self,
        request: ControlRequest,
        generation: str,
        offer: EpisodeOffer,
        target: Mapping[str, object],
        *,
        final: bool = False,
    ) -> None:
        stored: _OfferSession | None = self._open_episode_offer(request, generation)
        if stored is None or stored.final or stored.failed:
            return
        filtered: EpisodeOffer = self._repeat_episode_offer(offer) if stored.previous or stored.conflict else offer
        unknown: bool = bool(stored.conflict) or any(
            not assignment.files and assignment.video_path is None
            for _item, assignment in self._episode_assignments(offer.key)
        )
        revision: int = len(stored.revisions) + 1
        stored.revisions[revision] = EpisodeOfferView(
            generation, self._instance_id, filtered, stored.previous, stored.conflict, unknown, revision
        )
        stored.target = target
        stored.final = final
        self._publish_offer(generation)

    def _store_final_offer(
        self, request: ControlRequest, generation: str, offer: EpisodeOffer, target: Mapping[str, object]
    ) -> None:
        self._store_partial_offer(request, generation, replace(offer, pending=()), target, final=True)

    def _open_episode_offer(self, request: ControlRequest, offer_id: object) -> _OfferSession | None:
        stored: _OfferSession | None = self._episode_offers.get(str(request.session_id))
        return stored if stored is not None and stored.offer_id == offer_id and not stored.closed else None

    def _publish_offer(self, offer_id: str) -> None:
        self._publish({"event": "episode_offer_partial", "payload": {"offer_id": offer_id}}, terminal=False)

    def _fail_episode_offer(self, request: ControlRequest, generation: str, reason: str) -> None:
        stored: _OfferSession | None = self._open_episode_offer(request, generation)
        if stored is not None:
            stored.failed = reason
            self._publish_offer(generation)

    def _episode_offer_get(self, request: ControlRequest) -> ControlResponse:
        stored: _OfferSession | None = self._open_episode_offer(request, request.payload.get("offer_id"))
        if stored is None:
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, "The episode offer expired", "offer_expired")
        if stored.failed is not None:
            return ControlResponse.succeeded({"state": "failed", "message": stored.failed})
        if not stored.revisions:
            return ControlResponse.succeeded({"state": "searching"})
        revision: int = len(stored.revisions)
        return ControlResponse.succeeded(
            {
                "state": "ready",
                "revision": revision,
                "final": stored.final,
                "view": encode_view(stored.revisions[revision]),
            }
        )

    def _repeat_episode_offer(self, offer: EpisodeOffer) -> EpisodeOffer:
        candidates: tuple[RankedCandidate, ...] = tuple(
            item for item in offer.candidates if not self._excluded_episode_pair(offer.key, item.stream)
        )
        chosen: int | None = suggestion(candidates, numbering=offer.numbering, match_only=offer.derived_numbering)[0]
        return replace(offer, candidates=candidates, suggestion=chosen)

    def _source_switches(self) -> SourceSwitches:
        settings: UserSettings = self._service.settings_snapshot()
        return SourceSwitches(
            settings.source_tsukihime,
            settings.source_torrentio,
            settings.source_nyaa,
            settings.source_knaben,
            settings.source_nekobt,
        )

    def _excluded_episode_pair(self, key: EpisodeKey, stream: StreamCandidate) -> bool:
        return _excluded_pair(self._state.acquisitions, key, stream)

    def _pair_exclusion(self, key: EpisodeKey) -> Callable[[StreamCandidate], bool]:
        return partial(_excluded_pair, self._state.acquisitions, key)

    def _repeats_download(self, key: EpisodeKey, status: EpisodeStatus) -> bool:
        matches: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = self._episode_assignments(key)
        previous: str | None = matches[-1][1].admission_id if matches else None
        repeated: bool = bool(previous or self._episode_conflicts(key))
        return repeated and status.reason != EpisodeReason.RESULT_MISSING and not status.attempt

    def _download_exclusion(self, key: EpisodeKey) -> Callable[[StreamCandidate], bool] | None:
        return self._pair_exclusion(key) if self._repeats_download(key, self._episode_status(key)) else None

    def _episode_choose(self, request: ControlRequest) -> ControlResponse:  # noqa: PLR0911, PLR0912
        receipt: CommandReceipt | None = next(
            (item for item in self._state.command_receipts if item.command_id == request.command_id), None
        )
        signature: str = _episode_command_signature(request)
        if receipt is not None:
            if receipt.outcome.get("selection") != signature:
                return ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
            return ControlResponse.succeeded(dict(receipt.outcome))
        if request.instance_id not in {None, self._instance_id}:
            return ControlResponse.refused(ControlErrorCode.STALE_INSTANCE, _STALE_INSTANCE)
        stored: _OfferSession | None = self._open_episode_offer(request, request.payload.get("offer_id"))
        if stored is None or stored.failed is not None:
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, "The episode offer expired", "offer_expired")
        try:
            revision: int = decode_view(int, request.payload.get("revision"))
            info_hash: str = decode_view(str, request.payload.get("info_hash"))
            path: str | None = (
                decode_view(str, request.payload["path"]) if request.payload.get("path") is not None else None
            )
            confirmed: bool = decode_view(bool, request.payload.get("deviation_confirmed", False))
            conflict_confirmed: bool = decode_view(bool, request.payload.get("conflict_confirmed", False))
        except ValueError, TypeError:
            return _invalid("An episode choice requires valid identifiers and confirmations")
        view: EpisodeOfferView | None = stored.revisions.get(revision)
        if view is None:
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, "The episode offer expired", "offer_expired")
        try:
            conflict: tuple[str, ...] = (
                self._episode_conflicts(view.offer.key) if view.previous_admission_id or view.conflict else ()
            )
        except ValueError, TypeError:
            return _invalid("An episode choice requires a valid candidate, confirmations and readable conflict")
        candidate: RankedCandidate | None = next(
            (item for item in view.offer.candidates if item.stream.info_hash == info_hash and item.stream.path == path),
            None,
        )
        if candidate is None or candidate.supported is False:
            return _invalid("The candidate is not available in this offer")
        latest: EpisodeOfferView = stored.revisions[len(stored.revisions)]
        current: RankedCandidate | None = next(
            (item for item in latest.offer.candidates if item.stream.info_hash == info_hash), None
        )
        if current is None or (
            candidate.stream.path,
            candidate.stream.file_name,
            candidate.identity,
            candidate.conflict,
            candidate.supported,
            view.conflict,
            view.unknown_previous,
        ) != (
            current.stream.path,
            current.stream.file_name,
            current.identity,
            current.conflict,
            current.supported,
            latest.conflict,
            latest.unknown_previous,
        ):
            return ControlResponse.refused(ControlErrorCode.STALE_PREVIEW, "The episode offer changed", "offer_changed")
        if candidate.identity.verdict is not IdentityVerdict.MATCH and not confirmed:
            return ControlResponse.refused(
                ControlErrorCode.REFUSED, "Confirm this exact identity deviation", "deviation_unconfirmed"
            )
        if view.conflict and not conflict_confirmed:
            return ControlResponse.refused(
                ControlErrorCode.REFUSED, "Confirm the shown legacy conflict", "conflict_unconfirmed"
            )
        if (view.previous_admission_id or view.conflict) and conflict != view.conflict:
            return ControlResponse.refused(
                ControlErrorCode.STALE_PREVIEW, "The episode conflict changed", EpisodeReason.EPISODE_CHANGED
            )
        response: ControlResponse = self._admit_episode(
            request.command_id,
            _episode_choice(view.offer.key, candidate, stored.target, confirmed=confirmed),
            previous=view.previous_admission_id,
            conflict=view.conflict,
            selection=signature,
        )
        if response.ok:
            stored.closed = True
        return response

    def _episode_download(self, request: ControlRequest) -> ControlResponse:  # noqa: PLR0911
        batch: EpisodeBatch
        try:
            keys: tuple[EpisodeKey, ...] = decode_view(tuple[EpisodeKey, ...], request.payload.get("keys"))
            validate_episode_keys(keys)
            bluray: bool = decode_view(bool, request.payload.get("bluray", False))
        except ValueError, TypeError:
            return _invalid("A batch requires 1-100 unique positive episode keys of one entry")
        receipt: CommandReceipt | None = next(
            (item for item in self._state.command_receipts if item.command_id == request.command_id), None
        )
        if receipt is not None:
            if receipt.outcome.get("kind") != "episode_download":
                return ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
            batch = decode_view(EpisodeBatch, json.loads(str(receipt.outcome["batch"])))
            if (batch.keys, batch.bluray) != (keys, bluray):
                return ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
            if batch.state == "accepted" and batch.instance_id != self._instance_id:
                batch = replace(batch, state="interrupted")
            batch = self._recover_episode_results(batch)
            return ControlResponse.succeeded(encode_view(batch))
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        if self._service.acquisition is None:
            return _invalid("No acquisition service is configured")
        batch = EpisodeBatch(request.command_id, self._instance_id, keys, "accepted", bluray=bluray)
        if not self._save_batch(batch):
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED)
        self._active_io += 1
        self._pool.submit(self._run_episode_batch, batch)
        logger.info("Episode batch accepted", command_id=request.command_id, episodes=len(keys), bluray=bluray)
        return ControlResponse.succeeded(encode_view(batch))

    def _save_batch(self, batch: EpisodeBatch) -> bool:
        receipt: CommandReceipt = CommandReceipt(
            batch.command_id, self._now(), {"kind": "episode_download", "batch": json.dumps(encode_view(batch))}
        )
        remaining: tuple[CommandReceipt, ...] = tuple(
            item for item in self._state.command_receipts if item.command_id != batch.command_id
        )
        return self._save(replace(self._state, command_receipts=(*remaining, receipt)))

    def _recover_episode_results(self, batch: EpisodeBatch) -> EpisodeBatch:
        known: dict[EpisodeKey, EpisodeResult] = {item.key: item for item in batch.results}
        receipts: dict[str, CommandReceipt] = {item.command_id: item for item in self._state.command_receipts}
        for key in batch.keys:
            receipt: CommandReceipt | None = receipts.get(f"{batch.command_id}:episode:{key.number}")
            if key in known or receipt is None:
                continue
            known[key] = (
                EpisodeResult(
                    key,
                    EpisodeReason.ADMITTED,
                    str(receipt.outcome["admission_id"]),
                    str(receipt.outcome["operation_id"]),
                )
                if _admits(receipt, key)
                else EpisodeResult(key, EpisodeReason.COMMAND_REUSED)
            )
        return replace(batch, results=tuple(known[key] for key in batch.keys if key in known))

    def _run_episode_batch(self, batch: EpisodeBatch) -> None:
        """Isolate unexpected worker failures and durably terminate the admitted batch without replaying its tail."""
        try:
            self._advance_episode_batch(batch)
        except Exception as problem:  # noqa: BLE001
            logger.warning("Episode batch interrupted by an unexpected failure", error_class=type(problem).__name__)
            recovered: EpisodeBatch = self._on_owner(partial(self._interrupted_episode_batch, batch))
            self._finish_episode_batch(replace(recovered, state="interrupted"))
        finally:
            self._queue.put(self._finish_io)

    def _advance_episode_batch(self, batch: EpisodeBatch) -> None:
        for key in batch.keys:
            if self._on_owner(lambda: self._shutting_down):
                break
            self._publish(
                {"event": "episode_searching", "payload": {"command_id": batch.command_id, "key": encode_view(key)}},
                terminal=False,
            )
            result: EpisodeResult = self._download_episode(batch.command_id, key, bluray=batch.bluray)
            batch = replace(batch, results=(*batch.results, result))
            if not self._on_owner(partial(self._save_batch, batch)):
                break
            self._publish(
                {"event": "episode_result", "payload": {"command_id": batch.command_id, **encode_view(result)}},
                terminal=True,
            )
        self._finish_episode_batch(
            replace(batch, state="completed" if len(batch.results) == len(batch.keys) else "interrupted")
        )

    def _finish_episode_batch(self, batch: EpisodeBatch) -> None:
        self._on_owner(partial(self._save_batch, batch))
        self._publish({"event": "episode_batch", "payload": encode_view(batch)}, terminal=True)

    def _interrupted_episode_batch(self, batch: EpisodeBatch) -> EpisodeBatch:
        receipt: CommandReceipt | None = next(
            (item for item in self._state.command_receipts if item.command_id == batch.command_id), None
        )
        saved: EpisodeBatch = (
            decode_view(EpisodeBatch, json.loads(str(receipt.outcome["batch"]))) if receipt is not None else batch
        )
        return self._recover_episode_results(saved)

    def _download_episode(self, command_id: str, key: EpisodeKey, *, bluray: bool) -> EpisodeResult:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None:
            return EpisodeResult(key, EpisodeReason.ACQUISITION_UNAVAILABLE)
        switches: SourceSwitches = self._source_switches()
        try:
            with (
                acquisition.episode_requests(),
                acquisition.observe_decisions(
                    partial(self._record_decision, command_id=f"{command_id}:episode:{key.number}")
                ),
            ):
                read: ListingRead = acquisition.read_listing(key.anilist_id)
                if not any(item.number == key.number and item.aired for item in read.listing.episodes):
                    return EpisodeResult(key, EpisodeReason.EPISODE_NOT_AIRED)
                exclude: Callable[[StreamCandidate], bool] | None = self._on_owner(
                    partial(self._download_exclusion, key)
                )
                offer: EpisodeOffer
                target: dict[str, object]
                offer, target = acquisition.search_episode(key, switches, read=read, exclude=exclude)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("Episode batch lookup failed", error_class=type(problem).__name__)
            return EpisodeResult(key, failure_code(problem) or EpisodeReason.SOURCE_FAILED)
        try:
            ranked: EpisodeOffer = rank_offer(offer, bluray=True) if bluray else offer
            return self._on_owner(partial(self._admit_download_offer, command_id, ranked, target))
        except (AniShiftError, OSError) as problem:
            logger.warning("Episode batch admission failed", error_class=type(problem).__name__)
            return EpisodeResult(key, failure_code(problem) or EpisodeReason.SOURCE_FAILED)

    def _admit_download_offer(
        self, command_id: str, offer: EpisodeOffer, target: Mapping[str, object]
    ) -> EpisodeResult:
        key: EpisodeKey = offer.key
        status: EpisodeStatus = self._episode_status(key)
        if status.active and not status.attempt:
            return EpisodeResult(key, EpisodeReason.EPISODE_IN_PROGRESS)
        matches: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = self._episode_assignments(key)
        previous: str | None = matches[-1][1].admission_id if matches else None
        conflict: tuple[str, ...] = self._episode_conflicts(key)
        if self._repeats_download(key, status):
            offer = self._repeat_episode_offer(offer)
        candidate: RankedCandidate | None = None if offer.suggestion is None else offer.candidates[offer.suggestion]
        if candidate is None or candidate.identity.verdict is IdentityVerdict.MISMATCH or candidate.supported is False:
            return EpisodeResult(key, EpisodeReason.NO_SUGGESTION)
        choice: EpisodeChoice = _episode_choice(key, candidate, target, confirmed=False)
        if status.reason == EpisodeReason.RESULT_MISSING and any(
            item.info_hash == choice.reference.info_hash
            and item.state not in {AcquisitionState.COMPLETE, AcquisitionState.FAILED}
            and any(assignment.admission_id == previous for assignment in item.assignments)
            for item in self._state.acquisitions
        ):
            return EpisodeResult(key, EpisodeReason.PACK_IN_PROGRESS)
        response: ControlResponse = self._admit_episode(
            f"{command_id}:episode:{key.number}", choice, previous=previous, conflict=conflict
        )
        return EpisodeResult(
            key,
            EpisodeReason.ADMITTED if response.ok else response.reason or EpisodeReason.ADMISSION_FAILED,
            str(response.result["admission_id"]) if response.ok else None,
            str(response.result["operation_id"]) if response.ok else None,
        )

    def _admit_episode(  # noqa: PLR0913 - one admission gate for manual orders and subscription attempts
        self,
        command_id: str,
        choice: EpisodeChoice,
        *,
        previous: str | None = None,
        conflict: tuple[str, ...] = (),
        selection: str | None = None,
        attempt: tuple[str, SubscriptionTarget] | None = None,
    ) -> ControlResponse:
        """Admit *choice* durably; with *attempt*, as the next try of that subscription target."""
        receipt: CommandReceipt | None = next(
            (item for item in self._state.command_receipts if item.command_id == command_id), None
        )
        if receipt is not None:
            if not _admits(receipt, EpisodeKey(choice.anilist_id, choice.number)):
                return ControlResponse.refused(ControlErrorCode.REFUSED, _COMMAND_REUSED, EpisodeReason.COMMAND_REUSED)
            return ControlResponse.succeeded(dict(receipt.outcome))
        refusal: ControlResponse | None = self._admission_refusal(choice, previous=previous, conflict=conflict)
        if refusal is not None:
            return refusal
        now: str = self._now()
        assignment: EpisodeAssignment = EpisodeAssignment(
            token_hex(_ID_BYTES),
            now,
            AdmissionSource.MANUAL if attempt is None else AdmissionSource.SUBSCRIPTION,
            choice,
            previous_admission_id=previous,
            conflict=conflict,
            subscription_id=None if attempt is None else attempt[0],
            attempt=None if attempt is None else attempt[1].attempts,
        )
        shared: AcquisitionConfirmation | None = next(
            (
                item
                for item in self._state.acquisitions
                if item.info_hash == choice.reference.info_hash
                and item.state not in {AcquisitionState.COMPLETE, AcquisitionState.FAILED}
            ),
            None,
        )
        confirmation: AcquisitionConfirmation = (
            AcquisitionConfirmation(
                operation_id=token_hex(_ID_BYTES),
                info_hash=choice.reference.info_hash,
                directory="",
                required_files=(),
                state=AcquisitionState.ADMITTED,
                origin=RequestOrigin.USER if attempt is None else RequestOrigin.BACKGROUND,
                subscription_id=None,
                episode=str(choice.number),
                updated_at=now,
                assignments=(assignment,),
            )
            if shared is None
            else replace(shared, assignments=(*shared.assignments, assignment), updated_at=now)
        )
        outcome: CommandOutcome = {
            "operation_id": confirmation.operation_id,
            "admission_id": assignment.admission_id,
            "anilist_id": choice.anilist_id,
            "number": choice.number,
            "selection": selection,
        }
        acquisitions: tuple[AcquisitionConfirmation, ...] = (
            (*self._state.acquisitions, confirmation)
            if shared is None
            else tuple(confirmation if item is shared else item for item in self._state.acquisitions)
        )
        if previous is not None:
            acquisitions = tuple(_replace_episode_scope(item, previous, now) for item in acquisitions)
        candidate: WatchState = replace(self._state, acquisitions=acquisitions)
        if attempt is not None:
            candidate = _with_target(
                candidate,
                attempt[0],
                replace(attempt[1], state=TargetState.ATTEMPTING, admission_id=assignment.admission_id, reason=None),
            )
        if not self._save(record_command(candidate, CommandReceipt(command_id, now, outcome))):
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED)
        logger.info(
            "Episode admitted",
            anilist_id=choice.anilist_id,
            number=choice.number,
            shared=shared is not None,
            attempt=assignment.attempt,
        )
        evidence: dict[str, object] = {
            "command_id": command_id,
            **admission_decision(assignment, confirmation.operation_id),
        }
        if attempt is not None:
            evidence.update(subscription_id=attempt[0], attempt=assignment.attempt)
        append_decision(
            self._store.history_path().with_name("decisions.jsonl"),
            "selection",
            evidence,
            entry="manual" if attempt is None else "subscription",
        )
        if previous is not None or conflict:
            append_decision(
                self._store.history_path().with_name("decisions.jsonl"),
                "correction",
                {**evidence, "reason": "legacy_conflict_override" if conflict else "replacement"},
            )
        self._schedule_transfers()
        self._publish_state()
        return ControlResponse.succeeded(dict(outcome))

    def _record_decision(self, payload: dict[str, object], *, command_id: str) -> None:
        self._on_owner(
            partial(
                append_decision,
                self._store.history_path().with_name("decisions.jsonl"),
                "check",
                {"command_id": command_id, **payload},
            )
        )

    def _admission_refusal(
        self,
        choice: EpisodeChoice,
        *,
        previous: str | None = None,
        conflict: tuple[str, ...] = (),
    ) -> ControlResponse | None:
        if self._shutting_down or not self._finish_pending_commands():
            return _refuse(RefusalReason.SHUTTING_DOWN)
        key: EpisodeKey = EpisodeKey(choice.anilist_id, choice.number)
        matches: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = self._episode_assignments(key)
        if previous is not None and (not matches or matches[-1][1].admission_id != previous):
            return ControlResponse.refused(
                ControlErrorCode.STALE_PREVIEW, "The episode admission changed", EpisodeReason.EPISODE_CHANGED
            )
        duplicate: AdmissionConflict | None = episode_conflict(self._state, choice.anilist_id, choice.number)
        if previous is not None or (conflict and not matches):
            duplicate = None
        if duplicate is None and self._transfer_conflict(choice.reference.info_hash):
            duplicate = AdmissionConflict.TRANSFER_RECORDED
        if duplicate is None:
            return None
        logger.info("Episode admission refused", reason=duplicate.value)
        return ControlResponse.refused(ControlErrorCode.REFUSED, _ADMISSION_REFUSALS[duplicate], duplicate.value)

    def _transfer_conflict(self, info_hash: str) -> bool:
        recorded: tuple[AcquisitionConfirmation, ...] = tuple(
            item for item in self._state.acquisitions if item.info_hash == info_hash.casefold()
        )
        return bool(recorded) and not _joinable(recorded)

    def _legacy_orders(self, key: EpisodeKey) -> tuple[LegacyOrder, ...]:
        return tuple(item for item in self._state.legacy_orders if item.scope.covers(key.anilist_id, key.number))

    def _reconcile_acquisitions(
        self,
        present: frozenset[str],
        *,
        removed: frozenset[str] = frozenset(),
        scope: frozenset[str] | None = None,
    ) -> None:
        acquisitions: list[AcquisitionConfirmation] = []
        for item in self._state.acquisitions:
            if scope is not None and item.operation_id not in scope:
                acquisitions.append(item)
                continue
            if (
                item.info_hash in removed
                and item.state is AcquisitionState.UNCERTAIN
                and item.selective
                and item.client_confirmed
            ):
                acquisitions.append(replace(item, state=AcquisitionState.FAILED, problem=REMOVED_FROM_CLIENT))
                logger.info("Recovered a previously confirmed transfer removed from its managed client")
                continue
            state: AcquisitionState = item.state
            if item.info_hash in present and state in {AcquisitionState.PENDING_SEND, AcquisitionState.UNCERTAIN}:
                state = AcquisitionState.ACCEPTED
            elif state is AcquisitionState.PENDING_SEND:
                state = AcquisitionState.UNCERTAIN
            acquisitions.append(replace(item, state=state, updated_at=self._now()) if state is not item.state else item)
        if tuple(acquisitions) == self._state.acquisitions:
            return
        if not self._save(replace(self._state, acquisitions=tuple(acquisitions))):
            raise OSError(_STATE_NOT_SAVED)
        self._schedule_transfers()
        self._publish_state()

    def _refresh_transfer_cadence(self) -> None:
        if self._transfers_failure is not None:
            return
        previous: float = self._transfers_delay
        self._transfers_delay = PANEL_TRANSFER_CHECK_INTERVAL_S if self._panels else TRANSFER_CHECK_INTERVAL_S
        if (
            self._transfers_at is not None
            and self._slow_transfers() is None
            and any(self._working(item) for item in self._state.acquisitions)
            and not any(_transfer_action(item) for item in self._state.acquisitions)
        ):
            self._transfers_at = max(time.monotonic(), self._transfers_at + self._transfers_delay - previous)

    def _schedule_transfers(self, delay: float = 0.0) -> None:
        if self._shutting_down or self._transfers_inspecting:
            return
        active: bool = self._transfers is not None and (
            bool(self._unverified)
            or any(
                (self._observed_transfer(item) and self._working(item)) or _transfer_action(item)
                for item in self._state.acquisitions
            )
        )
        pending: bool = bool(self._pending_completion()) or any(
            self._ready_attempts.get(group_id, 0) < _FINALIZE_ATTEMPTS for group_id in self._ready_waiting()
        )
        self._transfers_at = time.monotonic() + delay if active or pending else None
        self._ready_retry_at = self._next_ready_retry()

    def _ready_waiting(self) -> tuple[str, ...]:
        working: bool = self._state.policy.auto_enabled
        return tuple(
            group_id
            for group_id, move in self._ready_moves.items()
            if group_id not in self._ready_inflight
            and group_id not in self._ready_parked
            and (working or not move.deferred)
        )

    def _next_ready_retry(self) -> float | None:
        if self._shutting_down:
            return None
        deleting: set[str] = self._deleting_groups()
        return min(
            (
                self._ready_exhausted[group_id] + TRANSFER_BACKOFF_CEILING_S
                for group_id in self._ready_waiting()
                if group_id in self._ready_exhausted
                and not {group_id, self._ready_moves[group_id].destination_group_id} & deleting
            ),
            default=None,
        )

    def _poll_ready(self) -> None:
        if self._ready_retry_at is None or self._ready_retry_at > time.monotonic():
            return
        self._retry_ready()
        self._ready_retry_at = self._next_ready_retry()

    def _selective_client(self) -> bool:
        return self._service.acquisition is not None and self._service.acquisition.selective

    def _poll_transfers(self) -> None:
        if self._transfers_at is None or self._transfers_at > time.monotonic():
            return
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            item
            for item in (() if self._transfers is None else self._state.acquisitions)
            if (self._observed_transfer(item) and self._working(item)) or _transfer_action(item)
        )
        checks: tuple[AcquisitionConfirmation, ...] = self._selection_checks()
        self._transfers_at = None
        if not acquisitions:
            self._finalize_transfers()
            self._retry_ready()
            if not checks:
                return
        held: frozenset[str] = frozenset(
            item.info_hash
            for item in self._state.acquisitions
            if not self._shutting_down and self._observed_transfer(item) and not self._working(item)
        )
        self._transfers_inspecting = True
        self._active_io += 1
        self._pool.submit(self._inspect_transfers, acquisitions, self._reserved_names(), held, checks)

    def _recheck_selections(self) -> None:
        """Require a fresh client proof of every confirmed selection, which a new client process may have lost."""
        if not self._selective_client():
            return
        self._unverified = frozenset(item.operation_id for item in self._state.acquisitions if _restorable(item))
        if self._unverified:
            logger.info("Confirmed selections await a client check", transfers=len(self._unverified))

    def _selection_checks(self) -> tuple[AcquisitionConfirmation, ...]:
        eligible: tuple[AcquisitionConfirmation, ...] = tuple(
            item for item in self._state.acquisitions if item.operation_id in self._unverified and _restorable(item)
        )
        self._unverified = frozenset(item.operation_id for item in eligible)
        return () if self._shutting_down else tuple(item for item in eligible if not item.action_pending)

    def _selection_checked(self, operation_id: str) -> None:
        self._unverified -= {operation_id}

    def _reserved_names(self) -> frozenset[str] | None:
        root: Path = self._service.workspace_root
        try:
            names: set[str] = set(_present_stems(root))
            if (root / READY_DIRECTORY).is_dir():
                names.update(_present_stems(root / READY_DIRECTORY))
        except OSError:
            logger.warning("The download destination could not be read before reserving names")
            return None
        for item in self._state.acquisitions:
            names.update(_reserved_stems(item))
        for group in self._state.ready_groups:
            names.update((group.stem.casefold(), group.source_stem.casefold()))
            names.update(reserved_stem(name) for name in group.pending_sources)
        for deletion in self._state.pending_deletions:
            names.update(reserved_stem(name) for name, _size, _stamp in deletion.files)
        return frozenset(names)

    def _may_settle(self, item: AcquisitionConfirmation) -> bool:
        """Ask the owner, after the slow client read, whether this effect may still be admitted."""
        if not self._serving:
            return self._may_start_content(item)
        return self._on_owner(lambda: self._may_start_content(item))

    def _may_start_content(self, item: AcquisitionConfirmation) -> bool:
        return (
            self._working(item)
            and not self._protected_acquisition(item)
            and any(
                row.operation_id == item.operation_id
                and row.action_id == item.action_id
                and (not item.selective or _selection_basis(row) == _selection_basis(item))
                for row in self._state.acquisitions
            )
        )

    def _protected_acquisition(self, acquisition: AcquisitionConfirmation) -> bool:
        paths: set[str] = {
            name
            for operation in self._state.pending_deletions
            if operation.operation_id in self._deleting
            or (operation.restore is not None and operation.restore.unsettled)
            for name, _size, _stamp in operation.files
        }
        return bool(
            paths.intersection((Path(acquisition.directory) / name).as_posix() for name in assigned_files(acquisition))
        )

    def _working(self, acquisition: AcquisitionConfirmation | None = None) -> bool:
        return not self._shutting_down and (
            self._state.policy.auto_enabled or (acquisition is not None and acquisition.manual)
        )

    def _inspect_transfers(
        self,
        acquisitions: tuple[AcquisitionConfirmation, ...],
        reserved: frozenset[str] | None,
        held: frozenset[str] = frozenset(),
        checks: tuple[AcquisitionConfirmation, ...] = (),
    ) -> None:
        """Isolate poll-worker failures, report their cause and always return settlement to the owner."""
        basis: tuple[AcquisitionConfirmation, ...] = acquisitions
        results: tuple[AcquisitionConfirmation, ...] = ()
        failure: str | None = None
        nature: tuple[str, str] | None = None
        try:
            acquisition: AcquisitionService | None = self._service.acquisition
            if self._transfers is None or acquisition is None:
                return
            with acquisition.requests("transfer"):
                acquisitions = self._advance_transfer_actions(acquisition, acquisitions)
                restored: dict[str, AcquisitionConfirmation] = self._restore_selections(acquisition, checks)
                acquisitions = tuple(restored.get(item.operation_id, item) for item in acquisitions)
                basis = tuple(item for item in basis if item.operation_id not in restored)
                results = acquisitions
                results = self._transfers.inspect(
                    acquisitions,
                    stall_after_s=self._state.policy.transfer_stall_s,
                    held=held,
                    retry_delays=self._step_delays(),
                )
                results = tuple(
                    _unfinished_selection(self._unseen_send(before, after))
                    for before, after in zip(acquisitions, results, strict=True)
                )
                checking: frozenset[str] = frozenset(
                    item.operation_id for item in checks if item.operation_id not in restored
                )
                results = self._settle_layouts(acquisition, results, reserved, checking)
                self._look_for_late_sends(results)
            self._publish_episodes(results)
        except Exception as problem:  # noqa: BLE001
            failure = sanitize_event_message(str(problem))
            nature = (type(problem).__name__, failure_code(problem))
            if self._transfers is not None:
                self._transfers.reset_clock()
        finally:
            self._queue.put(lambda: self._record_transfers(results, failure, nature, basis))

    def _advance_transfer_actions(
        self, service: AcquisitionService, acquisitions: tuple[AcquisitionConfirmation, ...]
    ) -> tuple[AcquisitionConfirmation, ...]:
        updated: tuple[AcquisitionConfirmation, ...] = self._apply_transfer_actions(service, acquisitions)
        for item in updated:
            if item.state is AcquisitionState.ADMITTED:
                self._send_selective(service, item)
        return tuple(item for item in updated if item.state is not AcquisitionState.ADMITTED)

    def _unseen_send(self, before: AcquisitionConfirmation, after: AcquisitionConfirmation) -> AcquisitionConfirmation:
        """Keep checking a submitted transfer an answering client does not list, then close it as never received."""
        if (
            not before.selective
            or before.client_confirmed
            or before.state not in {AcquisitionState.PENDING_SEND, AcquisitionState.UNCERTAIN}
        ):
            return after
        if self._listed(before.info_hash) or after.state is not AcquisitionState.UNCERTAIN:
            self._send_misses.pop(before.operation_id, None)
            return after
        now: float = time.monotonic()
        previous, since = self._send_misses.get(before.operation_id, (0, now))
        misses: int = previous + 1
        if misses < _SEND_CHECKS or now - since < SEND_ABSENCE_S:
            self._send_misses[before.operation_id] = (misses, since)
            return before
        self._send_misses.pop(before.operation_id, None)
        logger.warning("A submitted selective transfer stayed missing from the client", checks=misses)
        return replace(after, state=AcquisitionState.FAILED, problem=_SEND_UNCONFIRMED, updated_at=self._now())

    def _listed(self, info_hash: str) -> bool:
        return self._transfers is not None and any(
            entry.info_hash.casefold() == info_hash for entry in self._transfers.snapshot()
        )

    def _look_for_late_sends(self, results: tuple[AcquisitionConfirmation, ...]) -> None:
        now: datetime = self._clock()
        for item in results:
            if _closed_send(item, now) and self._listed(item.info_hash):
                self._owned(partial(self._settle_late_send, item.operation_id))

    def _settle_late_send(self, operation_id: str) -> None:
        """Take a torrent that appeared after its closed send, or report it once when another order has its episode."""
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if current is None or not self._observed_transfer(current):
            return
        if current.active_assignments and all(self._still_wanted(row) for row in current.active_assignments):
            taken: AcquisitionConfirmation = replace(
                current, state=AcquisitionState.ACCEPTED, problem=None, updated_at=self._now()
            )
            admissions: frozenset[str] = frozenset(row.admission_id for row in current.active_assignments)
            subscriptions: tuple[SubscriptionRecord, ...] = tuple(
                replace(record, targets=tuple(_reopened_target(item, admissions) for item in record.targets))
                for record in self._state.subscriptions
            )
            acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
                taken if row is current else row for row in self._state.acquisitions
            )
            if self._save(replace(self._state, acquisitions=acquisitions, subscriptions=subscriptions)):
                logger.info("A torrent that appeared after its closed send is taken over")
                self._publish_state()
            return
        if not self._save(replace(self._state, notified=self._state.notified | {_late_send_key(current)})):
            return
        replaced: EpisodeAssignment | None = next(
            (
                row
                for row in current.assignments
                if (newer := self._newer_order(row)) is not None and newer.state is not AcquisitionState.FAILED
            ),
            None,
        )
        if replaced is None:
            logger.info("A torrent that appeared after its closed send is left alone, because nothing waits for it")
            return
        self._notify_stop(replaced, _LATE_SEND)

    def _newer_order(self, assignment: EpisodeAssignment) -> AcquisitionConfirmation | None:
        """Return the transfer of the newest order for the episode of *assignment* when it is another order."""
        key: EpisodeKey = EpisodeKey(assignment.choice.anilist_id, assignment.choice.number)
        orders: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...] = self._episode_assignments(key)
        return orders[-1][0] if orders and orders[-1][1].admission_id != assignment.admission_id else None

    def _still_wanted(self, assignment: EpisodeAssignment) -> bool:
        """Whether the episode of a send that was given up has no newer order and no closed or paused target."""
        if self._newer_order(assignment) is not None:
            return False
        return assignment.source is not AdmissionSource.SUBSCRIPTION or any(
            item.admission_id == assignment.admission_id
            and item.state in {TargetState.DUE, TargetState.AWAITING_AIRING, TargetState.EXHAUSTED}
            for record in self._state.subscriptions
            if record.subscription_id == assignment.subscription_id and not record.paused
            for item in record.targets
        )

    def _settle_layouts(
        self,
        service: AcquisitionService,
        results: tuple[AcquisitionConfirmation, ...],
        reserved: frozenset[str] | None,
        checking: frozenset[str] = frozenset(),
    ) -> tuple[AcquisitionConfirmation, ...]:
        taken: set[str] | None = None if reserved is None else set(reserved)
        settled: list[AcquisitionConfirmation] = []
        observed: dict[str, TorrentInfo] = {
            entry.info_hash.casefold(): entry
            for entry in (() if self._transfers is None else self._transfers.snapshot())
        }
        now: float = time.monotonic()
        self._own_starts = {key: at for key, at in self._own_starts.items() if now - at < START_RACE_WINDOW_S}
        for item in results:
            transfer: TorrentInfo | None = observed.get(item.info_hash)
            if transfer is None or item.operation_id in checking or self._waits_for_step(item):
                settled.append(item)
                continue
            if self._lost_start(item, transfer, now):
                settled.append(self._restart_lost_start(service, item, transfer.state))
                continue
            if self._wants_nothing(item, transfer, now):
                settled.append(self._restore_wanted(service, item, transfer.state))
                continue
            if item.selective:
                settled.append(self._settle_selection(service, item))
                continue
            outcome: AcquisitionConfirmation = self._settle_layout(
                service, item, None if taken is None else frozenset(taken)
            )
            if taken is not None:
                taken.update(_reserved_stems(outcome))
            settled.append(outcome)
        return tuple(settled)

    def _step_delays(self) -> tuple[float, ...]:
        """Return the waits before each repeat of one failed download step under the retry policy."""
        delays: tuple[int, ...] = self._state.policy.retry_delays_s
        retries: int = self._state.policy.external_retry_budget - 1
        return tuple(float(delays[min(index, len(delays) - 1)]) for index in range(retries))

    def _refused_selection(
        self, item: AcquisitionConfirmation, problem: AniShiftError | OSError | ValueError
    ) -> AcquisitionConfirmation:
        """Leave a refused selection step for a later round, or stop its transfer for a cause no repeat can pass."""
        if not item.selective:
            return replace(item, problem=sanitize_event_message(str(problem)))
        if str(problem) in _DEAD_PROBLEMS:
            self._settle_step(item)
            return replace(item, problem=str(problem))
        wait: float | None
        silent: bool = client_unreachable(problem)
        if silent or isinstance(problem, OSError):
            wait = self._step_retries.again(
                _client_step(item), self._step_delays(), then_every_s=TRANSFER_BACKOFF_CEILING_S
            )
            if wait is None:
                reason: str = _CLIENT_SILENT if silent else _COMPUTER_FAULT
                self._owned(partial(self._report_waiting_step, item.operation_id, reason))
                wait = TRANSFER_BACKOFF_CEILING_S
        else:
            wait = self._step_retries.again(item.operation_id, self._step_delays())
        if wait is None:
            return replace(item, problem=_SELECTION_FAILED)
        if item.content_started:
            self._own_starts[item.operation_id] = time.monotonic() + wait
        return item

    def _waits_for_step(self, item: AcquisitionConfirmation) -> bool:
        return self._step_retries.waiting(item.operation_id) or self._step_retries.waiting(_client_step(item))

    def _settle_step(self, item: AcquisitionConfirmation) -> None:
        self._step_retries.settle(item.operation_id)
        self._step_retries.settle(_client_step(item))

    def _report_waiting_step(self, operation_id: str, reason: str) -> None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        key: NotificationKey = (operation_id, reason, "")
        if current is None or not current.active_assignments or key in self._state.notified:
            return
        if self._save(replace(self._state, notified=self._state.notified | {key})):
            self._notify_stop(current.active_assignments[0], reason)

    def _settle_layout(
        self,
        service: AcquisitionService,
        item: AcquisitionConfirmation,
        reserved: frozenset[str] | None,
    ) -> AcquisitionConfirmation:
        if (
            self._transfers is None
            or item.state is not AcquisitionState.ACCEPTED
            or item.problem is not None
            or item.content_started
            or not self._may_settle(item)
        ):
            return item
        if reserved is None:
            return replace(item, problem=_UNREADABLE_DESTINATION)
        if item.file_layout and _occupied(self._service.workspace_root, item.file_layout):
            return replace(item, problem=_OCCUPIED_DESTINATION)
        if item.file_layout:
            return self._start_content(service, item)
        declared: tuple[TorrentFile, ...] = self._transfers.declared(item.info_hash)
        layout: tuple[FileReservation, ...] = flat_layout(declared, reserved)
        if not layout:
            return item
        return self._reserve_names(service, item, declared, layout)

    def _reserve_names(
        self,
        service: AcquisitionService,
        item: AcquisitionConfirmation,
        declared: Sequence[TorrentFile],
        layout: tuple[FileReservation, ...],
    ) -> AcquisitionConfirmation:
        renamed: int = 0
        try:
            for index, path, _size in layout:
                current: str = next(entry.name for entry in declared if entry.index == index)
                if current.replace("\\", "/") != path:
                    service.rename_transfer_file(item.info_hash, current, path)
                    renamed += 1
        except (AniShiftError, OSError, ValueError) as problem:
            return replace(item, problem=sanitize_event_message(str(problem)))
        if renamed and self._transfers is not None:
            self._transfers.forget(item.info_hash)
        logger.info("Transfer destination names reserved", files=len(layout), renamed=renamed)
        return replace(item, file_layout=layout, problem=None)

    def _start_content(self, service: AcquisitionService, item: AcquisitionConfirmation) -> AcquisitionConfirmation:
        """Let a reserved transfer write content unless the user asked for the opposite."""
        if item.content_started or item.requested_action == "stop":
            return item
        try:
            service.start_transfer(item.info_hash)
        except (AniShiftError, OSError, ValueError) as problem:
            return replace(item, problem=sanitize_event_message(str(problem)))
        self._own_starts[item.operation_id] = time.monotonic()
        logger.info("Transfer content started after its names were reserved")
        return replace(item, content_started=True, problem=None)

    def _lost_start(self, item: AcquisitionConfirmation, transfer: TorrentInfo, now: float) -> bool:
        """Answer whether the client stopped a transfer this owner session started moments ago."""
        started_at: float | None = self._own_starts.get(item.operation_id)
        return (
            started_at is not None
            and now - started_at >= START_SETTLE_S
            and transfer.state in _RACED_START_STATES
            and item.state is AcquisitionState.ACCEPTED
            and item.problem is None
            and not item.action_pending
            and _content_started(item)
        )

    def _restart_lost_start(
        self, service: AcquisitionService, item: AcquisitionConfirmation, state: str
    ) -> AcquisitionConfirmation:
        """Start once more a transfer whose fresh start the client lost, unless the user stopped it since."""
        self._own_starts.pop(item.operation_id, None)
        if not self._owned(partial(self._may_start_selection, item)):
            return item
        try:
            restored: bool | None = self._restart_stopped(service, item, state)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A lost transfer start could not be repeated", error_class=type(problem).__name__)
            return self._refused_selection(item, problem)
        self._own_starts.pop(item.operation_id, None)
        self._settle_step(item)
        if restored is not None:
            logger.info("A transfer start the client lost was repeated", state=state, selection_restored=restored)
        return item

    def _restart_stopped(self, service: AcquisitionService, item: AcquisitionConfirmation, state: str) -> bool | None:
        """Start a stopped transfer after a fresh proof of its selection, answering whether it was applied again."""
        if not item.selective or not self._mismatched(service, item):
            if not self._owned(partial(self._may_start_selection, item)):
                return None
            service.start_transfer(item.info_hash)
            return False
        restored: AcquisitionConfirmation | None = self._apply_selection(
            service, item, service.transfer_files(item.info_hash), state, restoring=True
        )
        if restored is None:
            return None
        if self._start_selection(service, restored):
            raise ValueError(_SELECTION_MISMATCH)
        return True

    def _wants_nothing(self, item: AcquisitionConfirmation, transfer: TorrentInfo, now: float) -> bool:
        """Answer whether the client finished a started selection while it still has wanted files to download."""
        if transfer.amount_left != 0 or transfer.progress >= 1:
            self._wanted_restores.pop(item.operation_id, None)
            return False
        started_at: float | None = self._own_starts.get(item.operation_id)
        return (
            item.selective
            and item.state is AcquisitionState.ACCEPTED
            and item.problem is None
            and not item.action_pending
            and bool(item.wanted_files)
            and _content_started(item)
            and transfer.state not in _SETTLING_SELECTION_STATES
            and (started_at is None or now - started_at >= START_SETTLE_S)
        )

    def _restore_wanted(
        self, service: AcquisitionService, item: AcquisitionConfirmation, state: str
    ) -> AcquisitionConfirmation:
        """Apply again and restart a selection the client finished with nothing wanted, then report a repeated one."""
        revision, restores = self._wanted_restores.get(item.operation_id, (item.applied_revision, 0))
        if revision == item.applied_revision and restores >= _WANTED_RESTORES:
            logger.warning("The client keeps finishing a selection with nothing wanted", restores=restores)
            return self._owned(partial(self._lost_selection, item)) or item
        if revision != item.applied_revision:
            restores = 0
        try:
            restored: AcquisitionConfirmation | None = self._apply_selection(
                service, item, service.transfer_files(item.info_hash), state, restoring=True
            )
            if restored is None:
                return item
            self._wanted_restores[item.operation_id] = (item.applied_revision, restores + 1)
            if self._start_selection(service, restored):
                return replace(item, problem=_SELECTION_MISMATCH)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning(
                "A selection the client finished early could not be applied again", error_class=type(problem).__name__
            )
            return self._refused_selection(item, problem)
        self._settle_step(item)
        logger.info("A selection the client finished with nothing wanted was applied again", restores=restores + 1)
        return item

    def _owned[T](self, action: Callable[[], T]) -> T:
        return self._on_owner(action) if self._serving else action()

    def _confirmation(self, operation_id: str) -> AcquisitionConfirmation | None:
        return next((row for row in self._state.acquisitions if row.operation_id == operation_id), None)

    def _replace_acquisition(self, updated: AcquisitionConfirmation) -> bool:
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            updated if row.operation_id == updated.operation_id else row for row in self._state.acquisitions
        )
        if not self._save(replace(self._state, acquisitions=acquisitions)):
            return False
        self._publish_state()
        return True

    def _send_selective(self, service: AcquisitionService, item: AcquisitionConfirmation) -> None:
        with self._transfer_release_lock:
            self._send_selective_locked(service, item)

    def _send_selective_locked(self, service: AcquisitionService, item: AcquisitionConfirmation) -> None:
        """Record the send intent of one admitted transfer, then ask the client for its metadata only."""
        try:
            if not self._release_previous_transfer(service, item):
                return
            directory: Path = staging_path(self._service.workspace_root, item.operation_id)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("The staging directory of an admission is unusable", error_class=type(problem).__name__)
            return
        sent: AcquisitionConfirmation | None = self._owned(partial(self._begin_send, item.operation_id, directory))
        if sent is None:
            return
        state: AcquisitionState = AcquisitionState.ACCEPTED
        try:
            service.add_metadata(sent.info_hash, sent.assignments[0].choice.reference.trackers, directory)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A selective transfer was not confirmed by the client", error_class=type(problem).__name__)
            state = AcquisitionState.UNCERTAIN
        self._owned(partial(self._finish_send, item.operation_id, state))

    def _release_previous_transfer(self, service: AcquisitionService, item: AcquisitionConfirmation) -> bool:
        previous: tuple[AcquisitionConfirmation, ...] = self._owned(
            lambda: tuple(
                old
                for old in self._state.acquisitions
                if old.info_hash == item.info_hash and old.operation_id != item.operation_id
            )
        )
        if not previous:
            return True
        transfer: TorrentInfo | None = next(
            (entry for entry in service.transfers() if entry.info_hash.casefold() == item.info_hash), None
        )
        if transfer is None:
            self._transfers_forget(item.info_hash)
            return True
        predecessor: AcquisitionConfirmation = previous[-1]
        if Path(transfer.save_path) != staging_path(self._service.workspace_root, predecessor.operation_id):
            return False
        if predecessor.state is AcquisitionState.COMPLETE:
            released: frozenset[str] = service.release_completed(frozenset({item.info_hash}))
            if not predecessor.cleaned:
                cleaned: dict[str, tuple[str | None, bool]] = self._clean_released((predecessor,), released)
                self._owned(partial(self._record_cleanup, cleaned))
        elif predecessor.state is AcquisitionState.FAILED:
            service.control_transfer(item.info_hash, "cancel")
        else:
            return False
        self._transfers_forget(item.info_hash)
        return not any(entry.info_hash.casefold() == item.info_hash for entry in service.transfers())

    def _begin_send(self, operation_id: str, directory: Path) -> AcquisitionConfirmation | None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if (
            current is None
            or current.state is not AcquisitionState.ADMITTED
            or not current.active_assignments
            or not self._working(current)
        ):
            return None
        sent: AcquisitionConfirmation = replace(
            current,
            state=AcquisitionState.PENDING_SEND,
            directory=directory.relative_to(self._service.workspace_root.absolute()).as_posix(),
            updated_at=self._now(),
        )
        return sent if self._replace_acquisition(sent) else None

    def _finish_send(self, operation_id: str, state: AcquisitionState) -> None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if current is None or current.state is not AcquisitionState.PENDING_SEND:
            return
        if self._replace_acquisition(replace(current, state=state, updated_at=self._now())):
            logger.info("Selective transfer sent", state=state.value)
            self._schedule_transfers()

    def _settle_selection(self, service: AcquisitionService, item: AcquisitionConfirmation) -> AcquisitionConfirmation:
        """Advance one selective transfer: bind its episodes, verify their file union, then start its content."""
        if (
            self._transfers is None
            or item.state is not AcquisitionState.ACCEPTED
            or item.problem is not None
            or item.action_pending
            or not self._may_settle(item)
        ):
            return item
        files: tuple[TorrentFile, ...] = self._transfers.declared(item.info_hash)
        if not files:
            if self._transfers.idle_s(item.info_hash) < METADATA_TIMEOUT_S:
                return item
            logger.warning("A selective transfer received no file list in time", timeout_s=METADATA_TIMEOUT_S)
            return replace(item, problem=_NO_FILE_LIST)
        observed: str | None = next(
            (entry.state for entry in self._transfers.snapshot() if entry.info_hash.casefold() == item.info_hash),
            None,
        )
        stopped: bool = observed in _SELECTABLE_STATES
        try:
            current: AcquisitionConfirmation | None = item
            if not item.manifest or not all(assignment.mapped for assignment in item.active_assignments):
                current = self._owned(
                    partial(
                        self._record_mapping,
                        item,
                        file_map_revision(files),
                        files,
                        tuple(torrent_relative_path(entry.name).as_posix() for entry in files),
                    )
                )
            if current is not None and current.applied_revision < current.selection_revision:
                current = self._apply_selection(service, current, files, observed)
                stopped = current is not None
            if current is not None and stopped and self._start_selection(service, current):
                return replace(item, problem=_SELECTION_MISMATCH)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A selective transfer could not advance", error_class=type(problem).__name__)
            return self._refused_selection(item, problem)
        self._settle_step(item)
        return item

    def _mismatched(self, service: AcquisitionService, item: AcquisitionConfirmation) -> bool:
        """Read the client now and answer whether its staging, file map or priorities differ from the selection."""
        transfer: TorrentInfo | None = next(
            (entry for entry in service.transfers() if entry.info_hash.casefold() == item.info_hash), None
        )
        if transfer is None:
            return True
        files: tuple[TorrentFile, ...] = service.transfer_files(item.info_hash)
        if not _selection_mismatch(
            item, files, transfer.save_path, staging_path(self._service.workspace_root, item.operation_id)
        ):
            return False
        logger.warning("A selective transfer no longer matches its applied selection")
        return True

    def _restore_selections(
        self, service: AcquisitionService, checks: tuple[AcquisitionConfirmation, ...]
    ) -> dict[str, AcquisitionConfirmation]:
        """Prove each confirmed selection on the client and apply a lost one again, returning the changed records."""
        changed: dict[str, AcquisitionConfirmation] = {}
        for item in checks:
            restored: AcquisitionConfirmation | None = self._restore_selection(service, item)
            if restored is not None:
                changed[item.operation_id] = restored
        return changed

    def _restore_selection(
        self, service: AcquisitionService, item: AcquisitionConfirmation
    ) -> AcquisitionConfirmation | None:
        try:
            if not self._mismatched(service, item):
                self._owned(partial(self._selection_checked, item.operation_id))
                return None
            observed: str | None = next(
                (entry.state for entry in service.transfers() if entry.info_hash.casefold() == item.info_hash), None
            )
            files: tuple[TorrentFile, ...] = () if observed is None else service.transfer_files(item.info_hash)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A confirmed selection could not be checked", error_class=type(problem).__name__)
            return None
        if observed is None:
            self._owned(partial(self._selection_checked, item.operation_id))
            return None
        try:
            restored: AcquisitionConfirmation | None = self._apply_selection(
                service, item, files, observed, restoring=True
            )
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("A lost selection could not be applied again", error_class=type(problem).__name__)
            return self._owned(partial(self._lost_selection, item))
        if restored is not None:
            self._owned(partial(self._selection_checked, item.operation_id))
            logger.info("A selection the client lost was applied again", revision=restored.applied_revision)
        return restored

    def _lost_selection(self, item: AcquisitionConfirmation) -> AcquisitionConfirmation | None:
        current: AcquisitionConfirmation | None = self._confirmation(item.operation_id)
        if current is None or not self._selection_current(item):
            return None
        updated: AcquisitionConfirmation = replace(current, problem=_SELECTION_MISMATCH, updated_at=self._now())
        if not self._replace_acquisition(updated):
            return None
        self._selection_checked(item.operation_id)
        return updated

    def _selection_current(self, item: AcquisitionConfirmation) -> bool:
        current: AcquisitionConfirmation | None = self._confirmation(item.operation_id)
        return (
            not self._shutting_down
            and current is not None
            and current.action_id == item.action_id
            and current.problem is None
            and _selection_basis(current) == _selection_basis(item)
        )

    def _record_mapping(
        self,
        item: AcquisitionConfirmation,
        revision: str,
        files: tuple[TorrentFile, ...],
        manifest: tuple[str, ...],
    ) -> AcquisitionConfirmation | None:
        current: AcquisitionConfirmation | None = self._confirmation(item.operation_id)
        if (
            current is None
            or current.state is not AcquisitionState.ACCEPTED
            or _selection_basis(current) != _selection_basis(item)
        ):
            return None
        others: tuple[AcquisitionConfirmation, ...] = tuple(
            row for row in self._state.acquisitions if row.operation_id != current.operation_id
        )
        bindings: dict[str, tuple[tuple[FileReservation, ...], str | None]] = _episode_bindings(current, files, others)
        assignments: tuple[EpisodeAssignment, ...] = tuple(
            replace(
                assignment,
                file_map=revision,
                files=bindings[assignment.admission_id][0],
                stopped=bindings[assignment.admission_id][1],
            )
            if not assignment.mapped and assignment.admission_id in bindings
            else assignment
            for assignment in current.assignments
        )
        if assignments == current.assignments and current.manifest:
            return None
        updated: AcquisitionConfirmation = replace(
            current,
            assignments=assignments,
            selection_revision=current.selection_revision + int(assignments != current.assignments),
            manifest=current.manifest or manifest,
            updated_at=self._now(),
        )
        if not self._replace_acquisition(updated):
            return None
        logger.info(
            "Selective transfer episodes bound",
            episodes=len(bindings),
            unresolved=sum(1 for chosen, stopped in bindings.values() if not chosen and stopped is None),
            stopped=sum(1 for _chosen, stopped in bindings.values() if stopped is not None),
            revision=updated.selection_revision,
        )
        return updated

    def _apply_selection(
        self,
        service: AcquisitionService,
        item: AcquisitionConfirmation,
        files: tuple[TorrentFile, ...],
        observed: str | None,
        *,
        restoring: bool = False,
    ) -> AcquisitionConfirmation | None:
        if observed not in _SELECTABLE_STATES:
            if observed is None or (observed in _SETTLING_SELECTION_STATES and not restoring):
                return None
            if item.applied_revision > 0:
                service.control_transfer(item.info_hash, "stop")
                logger.info("A selective transfer is stopped to change its file selection")
                return None
        revision: str = file_map_revision(files)
        if any(assignment.file_map != revision for assignment in item.active_assignments):
            raise ValueError(_FILE_MAP_CHANGED)
        allowed: bool = self._owned(partial(self._selection_current, item)) if restoring else self._may_settle(item)
        if not allowed:
            return None
        service.select_files(
            item.info_hash, files, item.wanted_files, staging_path(self._service.workspace_root, item.operation_id)
        )
        self._transfers_forget(item.info_hash)
        return self._owned(partial(self._confirm_selection, item.operation_id, item.selection_revision))

    def _transfers_forget(self, info_hash: str) -> None:
        if self._transfers is not None:
            self._transfers.forget(info_hash)

    def _confirm_selection(self, operation_id: str, revision: int) -> AcquisitionConfirmation | None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if current is None or current.selection_revision != revision:
            logger.info("A stale selective transfer selection was not recorded", revision=revision)
            return None
        updated: AcquisitionConfirmation = replace(
            current, applied_revision=revision, content_started=False, updated_at=self._now()
        )
        if not self._replace_acquisition(updated):
            return None
        logger.info("Selective transfer selection verified", revision=revision, files=len(updated.wanted_files))
        return updated

    def _start_selection(self, service: AcquisitionService, item: AcquisitionConfirmation) -> bool:
        """Start a verified selection after a fresh client read, answering whether that read refused it."""
        if (
            not _selection_confirmed(item)
            or not item.wanted_files
            or item.content_started
            or not self._owned(partial(self._may_start_selection, item))
        ):
            return False
        if self._mismatched(service, item):
            return True
        if not self._owned(partial(self._may_start_selection, item)):
            return False
        service.start_transfer(item.info_hash)
        self._own_starts[item.operation_id] = time.monotonic()
        self._owned(partial(self._started_selection, item.operation_id, item.applied_revision))
        return False

    def _may_start_selection(self, item: AcquisitionConfirmation) -> bool:
        current: AcquisitionConfirmation | None = self._confirmation(item.operation_id)
        return (
            current is not None
            and self._may_start_content(item)
            and _selection_basis(current) == _selection_basis(item)
            and current.requested_action not in {"stop", "cancel"}
            and self._replacement_ready(current)
        )

    def _replacement_ready(self, item: AcquisitionConfirmation) -> bool:
        previous: set[str] = {
            assignment.previous_admission_id
            for assignment in item.active_assignments
            if assignment.previous_admission_id is not None
        }
        return all(
            old.operation_id == item.operation_id
            or old.state in {AcquisitionState.ADMITTED, AcquisitionState.COMPLETE, AcquisitionState.FAILED}
            or (old.state is AcquisitionState.UNCERTAIN and old.info_hash != item.info_hash)
            or (
                old.state is AcquisitionState.ACCEPTED
                and old.problem is None
                and old.applied_revision == old.selection_revision
            )
            for old in self._state.acquisitions
            if any(assignment.admission_id in previous for assignment in old.assignments)
        )

    def _publish_episodes(self, results: tuple[AcquisitionConfirmation, ...]) -> None:
        """Publish every episode whose whole set the client and the staging just proved finished."""
        for item in results:
            complete: frozenset[str] = frozenset(item.complete_files)
            for assignment in item.active_assignments:
                if assignment.files and all(path in complete for _index, path, _size in assignment.files):
                    self._publish_episode(item, assignment.admission_id)

    def _publish_episode(self, item: AcquisitionConfirmation, admission_id: str) -> None:
        if self._step_retries.waiting(admission_id) or not self._may_settle(item):
            return
        root: Path = self._service.workspace_root
        self._owned(partial(self._reopen_publication, item.operation_id, admission_id))
        passed, check = self._passed_check(item, admission_id)
        if not passed:
            return
        core: str | None = self._episode_core(item, admission_id)
        reserved: tuple[EpisodePublication, FileStamp | None] | None = self._owned(
            partial(self._reserve_publication, item.operation_id, admission_id, core, check)
        )
        if reserved is None:
            return
        publication: EpisodePublication = reserved[0]
        try:
            private: Path = publication_path(root, item.operation_id)
            if not publication.copied:
                data: Path = staging_path(root, item.operation_id)
                copied: EpisodePublication = replace(
                    publication,
                    files=tuple(
                        _copied(data, private, file, reserved[1] if _is_video(file.source) else None)
                        for file in publication.files
                    ),
                )
                if (
                    self._owned(partial(self._update_publication, item.operation_id, admission_id, publication, copied))
                    is None
                ):
                    return
                publication = copied
            if not self._may_settle(item):
                return
            outcome: SetPublication = publish_set(root, private, publication.files)
        except (AniShiftError, OSError, ValueError) as problem:
            code: int | None = problem.errno if isinstance(problem, OSError) else None
            # Only the system fills errno, so an OSError without it names a staged file that changed.
            wait: float | None = self._step_retries.again(
                admission_id, self._step_delays(), then_every_s=None if code is None else PUBLICATION_RETRY_S
            )
            logger.warning(
                "An episode set could not be published",
                error_class=type(problem).__name__,
                errno=code,
                retry_in_s=wait,
            )
            if wait is None:
                cause: str = _UNPUBLISHABLE if code is None else _PUBLICATION_FAILED
                failed: EpisodePublication = replace(publication, problem=_DISK_FULL if code == errno.ENOSPC else cause)
                self._owned(partial(self._update_publication, item.operation_id, admission_id, publication, failed))
            return
        self._step_retries.settle(admission_id)
        self._owned(partial(self._settle_publication, item.operation_id, admission_id, publication, outcome))

    def _reopen_publication(self, operation_id: str, admission_id: str) -> None:
        """Let a publication this computer refused before be tried again."""
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        assignments: tuple[EpisodeAssignment, ...] = () if current is None else current.assignments
        reopened: tuple[EpisodeAssignment, ...] = tuple(
            replace(row, publication=replace(row.publication, problem=None))
            if row.admission_id == admission_id
            and row.publication is not None
            and row.publication.problem in _PUBLICATION_WAITS
            else row
            for row in assignments
        )
        if current is not None and reopened != assignments:
            self._replace_acquisition(replace(current, assignments=reopened, updated_at=self._now()))

    def _episode_core(self, item: AcquisitionConfirmation, admission_id: str) -> str | None:
        """Return the catalogue stem of an unnamed episode set, or ``None`` when named or the series is unknown."""
        assignment: EpisodeAssignment | None = next(
            (row for row in item.active_assignments if row.admission_id == admission_id), None
        )
        if assignment is None or assignment.publication is not None:
            return None
        name, failure = self._catalogue_name(assignment)
        if failure is None:
            self._owned(partial(self._settle_outage, _NAMES_OUTAGE))
        core: str | None = None
        if name is not None:
            try:
                core = episode_file_stem(name)
            except ValueError:
                failure = "unusable_series_title"
        if self._owned(partial(self._mark_unnamed, admission_id, waiting=core is None)):
            logger.warning("Episode name waits for the catalogue", provider="anilist", error_class=failure)
        if core is None:
            self._owned(partial(self._report_unnamed, assignment, usable=name is None))
        return core

    def _catalogue_name(self, assignment: EpisodeAssignment) -> tuple[EpisodeName | None, str | None]:
        """Return the name facts of one episode set and why the catalogue could not give them, if it could not."""
        choice: EpisodeChoice = assignment.choice
        acquisition: AcquisitionService | None = self._service.acquisition
        failure: str = "no_catalogue"
        if acquisition is not None:
            try:
                with acquisition.episode_requests():
                    name: EpisodeName = acquisition.episode_name(choice.anilist_id, choice.number)
            except (AniShiftError, OSError, ValueError) as error:
                failure = type(error).__name__
            else:
                if name.episode.season is not None and name.episode.episode is not None:
                    return name, None
                target: ListedEpisode = target_episode_name(name.title, choice.number, choice.target).episode
                return replace(name, episode=replace(name.episode, season=target.season, episode=target.episode)), None
        title: str | None = self._owned(partial(self._followed_title, assignment))
        if title is None:
            return None, failure
        logger.warning("Episode named without the catalogue", provider="anilist", error_class=failure)
        return target_episode_name(title, choice.number, choice.target), failure

    def _mark_unnamed(self, admission_id: str, *, waiting: bool) -> bool:
        """Record whether one episode set waits for its name, answering whether it has just started waiting."""
        if waiting == (admission_id in self._unnamed):
            return False
        if waiting:
            self._unnamed[admission_id] = time.monotonic()
        else:
            del self._unnamed[admission_id]
        self._publish_state()
        return waiting

    def _report_unnamed(self, assignment: EpisodeAssignment, *, usable: bool) -> None:
        """Tell the owner once about an episode no name can be made for, or whose title stays unknown for too long."""
        since: float = self._unnamed.get(assignment.admission_id, time.monotonic())
        if usable and time.monotonic() - since < NAME_NOTICE_S:
            return
        key: NotificationKey = (assignment.admission_id, _NAME_WAITING if usable else _NAME_UNUSABLE, "")
        if key in self._state.notified:
            return
        if usable:
            waiting: frozenset[NotificationKey] = frozenset((item, _NAME_WAITING, "") for item in self._unnamed)
            self._report_outage(_NAMES_OUTAGE, waiting | {key})
        elif self._save(replace(self._state, notified=self._state.notified | {key})):
            self._notify_stop(assignment, _NAME_UNUSABLE)

    def _followed_title(self, assignment: EpisodeAssignment) -> str | None:
        records: tuple[SubscriptionRecord, ...] = (
            *self._state.subscriptions,
            *_optional(self._state.removed_subscription),
        )
        record: SubscriptionRecord | None = next(
            (item for item in records if item.subscription_id == assignment.subscription_id), None
        ) or next((item for item in records if item.anilist_id == assignment.choice.anilist_id), None)
        return None if record is None else record.title

    def _reserve_publication(
        self,
        operation_id: str,
        admission_id: str,
        core: str | None,
        check: tuple[str, FileStamp | None] | None = None,
    ) -> tuple[EpisodePublication, FileStamp | None] | None:
        """Reserve the flat names of one episode set under *core* with its download check, returning the video stamp."""
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        assignment: EpisodeAssignment | None = (
            None
            if current is None
            else next((row for row in current.active_assignments if row.admission_id == admission_id), None)
        )
        if assignment is None or not assignment.files or assignment.rejected:
            return None
        if assignment.publication is not None:
            kept: EpisodePublication | None = self._update_publication(
                operation_id, admission_id, assignment.publication, assignment.publication
            )
            return None if kept is None else (kept, assignment.verified_stamp)
        if core is None or (assignment.source is AdmissionSource.SUBSCRIPTION and check is None):
            return None
        reserved: frozenset[str] | None = self._reserved_names()
        if reserved is None:
            return None
        publication: EpisodePublication = EpisodePublication(_published_files(assignment.files, reserved, core))
        updated: EpisodePublication | None = self._update_publication(
            operation_id, admission_id, None, publication, check=check
        )
        if updated is None:
            return None
        logger.info("Episode set names reserved", files=len(publication.files))
        return updated, None if check is None else check[1]

    def _check_basis(self, operation_id: str, admission_id: str) -> tuple[str, ExpectedEpisode, bool] | None:
        """Return the staged video, catalogue runtime and companion subtitles a subscription attempt is checked with."""
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        assignment: EpisodeAssignment | None = (
            None
            if current is None
            else next((row for row in current.active_assignments if row.admission_id == admission_id), None)
        )
        if (
            assignment is None
            or assignment.source is not AdmissionSource.SUBSCRIPTION
            or assignment.publication is not None
            or assignment.rejected
        ):
            return None
        video: str = next((path for _index, path, _size in assignment.files if _is_video(path)), "")
        record: SubscriptionRecord | None = next(
            (
                item
                for item in (*self._state.subscriptions, *_optional(self._state.removed_subscription))
                if item.subscription_id == assignment.subscription_id
            ),
            None,
        )
        mapping: AniZipMapping | None = None if record is None else record.mapping
        expected: ExpectedEpisode = (
            ExpectedEpisode(None)
            if mapping is None
            else expected_episode(mapping.raw_episodes, str(assignment.choice.number))
        )
        companion: bool = any(
            Path(path).suffix.casefold() in SOURCE_SUBTITLE_FORMATS for _index, path, _size in assignment.files
        )
        return video, expected, companion

    def _passed_check(
        self, item: AcquisitionConfirmation, admission_id: str
    ) -> tuple[bool, tuple[str, FileStamp | None] | None]:
        """Whether an episode set may be named now, with the download check result a subscription attempt needs."""
        basis: tuple[str, ExpectedEpisode, bool] | None = self._owned(
            partial(self._check_basis, item.operation_id, admission_id)
        )
        if basis is None:
            return True, None
        video, expected, companion = basis
        check: tuple[str, FileStamp | None] | None = self._check_episode(
            item.operation_id, admission_id, video, expected, companion=companion
        )
        if check is None or not self._may_settle(item):
            return False, None
        if check[0].startswith(VERIFICATION_REJECT):
            self._owned(partial(self._reject_attempt, item.operation_id, admission_id, check[0]))
            return False, None
        return True, check

    def _check_episode(
        self, operation_id: str, admission_id: str, video: str, expected: ExpectedEpisode, *, companion: bool
    ) -> tuple[str, FileStamp | None] | None:
        """Check the staged video of one attempt, or answer nothing when the check has to wait for a later round."""
        deadline: float | None = self._check_retries.get(admission_id)
        if deadline is not None and time.monotonic() < deadline:
            return None
        if not video:
            return f"{VERIFICATION_REJECT}{NO_VIDEO_STREAM}", None
        path: Path = staged_file(staging_path(self._service.workspace_root, operation_id), video)
        before: FileStamp | None = file_stamp(path)
        self._owned(partial(self._mark_checking, admission_id, checking=True))
        try:
            measured: MeasuredMedia | tuple[str, FileStamp | None] | None = self._identify(
                path, admission_id, retried=deadline is not None, companion=companion
            )
        finally:
            self._owned(partial(self._mark_checking, admission_id, checking=False))
        if not isinstance(measured, MeasuredMedia):
            return measured
        if before is None or file_stamp(path) != before:
            logger.info("A checked episode file changed during its check")
            return None
        self._check_retries.pop(admission_id, None)
        result: Verification = verify(expected, measured, mode="record_only")
        if result.verdict != "reject" and measured.subtitles == "none":
            result = replace(result, verdict="reject", reason=NO_DIALOGUE_SUBTITLES)
        logger.info(
            "Download checked",
            verdict=result.verdict,
            reason=result.reason,
            subtitles=measured.subtitles,
            subtitles_uncertain=measured.subtitles_uncertain,
        )
        self._owned(partial(self._record_check, admission_id, result, measured))
        rejected: bool = result.verdict == "reject"
        return (f"{VERIFICATION_REJECT}{result.reason}", None) if rejected else (result.verdict, before)

    def _mark_checking(self, admission_id: str, *, checking: bool) -> None:
        if checking:
            self._checking.add(admission_id)
        else:
            self._checking.discard(admission_id)
        self._publish_state()

    def _identify(
        self, path: Path, admission_id: str, *, retried: bool, companion: bool
    ) -> MeasuredMedia | tuple[str, FileStamp | None] | None:
        if self._media_probe is None:
            return self._skipped_check(admission_id, _CHECK_UNAVAILABLE)
        try:
            catalog: MediaCatalog = self._media_probe.identify(
                path, cancel=NeverCancelledToken(), timeout_s=_CHECK_TIMEOUT_S
            )
        except UnsupportedMediaError:
            return self._skipped_check(admission_id, "unsupported_container")
        except BinaryNotFoundError:
            return self._skipped_check(admission_id, "binary_missing")
        except MediaProbeError as problem:
            if retried:
                return self._skipped_check(admission_id, problem.context.code.value)
            logger.warning("Download check failed and is retried once", error_code=problem.context.code.value)
            self._check_retries[admission_id] = time.monotonic() + _CHECK_TIMEOUT_S
            return None
        return measured_media(catalog, companion=companion)

    def _skipped_check(self, admission_id: str, reason: str) -> tuple[str, FileStamp | None]:
        self._check_retries.pop(admission_id, None)
        logger.warning("Download check skipped", reason=reason)
        self._owned(partial(self._record_check, admission_id, Verification("inconclusive", reason)))
        return VERIFICATION_SKIPPED, None

    def _record_check(self, admission_id: str, result: Verification, measured: MeasuredMedia | None = None) -> None:
        assignment: EpisodeAssignment | None = next(
            (row for item in self._state.acquisitions for row in item.assignments if row.admission_id == admission_id),
            None,
        )
        if assignment is None or assignment.subscription_id is None:
            return
        append_decision(
            self._store.history_path().with_name("decisions.jsonl"),
            "check",
            {
                "source": "h2",
                "subscription_id": assignment.subscription_id,
                "key": {"anilist_id": assignment.choice.anilist_id, "number": assignment.choice.number},
                "attempt": assignment.attempt,
                "verdict": result.verdict,
                "reason": result.reason,
                "measured_s": result.measured_seconds,
                "expected_s": result.expected_seconds,
                "duration_source": result.duration_source,
                "subtitles": None if measured is None else measured.subtitles,
                "subtitles_uncertain": None if measured is None else measured.subtitles_uncertain,
            },
            entry="subscription",
        )

    def _reject_attempt(self, operation_id: str, admission_id: str, verification: str) -> None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if current is None or not any(
            row.admission_id == admission_id and row.publication is None for row in current.active_assignments
        ):
            return
        assignments: tuple[EpisodeAssignment, ...] = tuple(
            replace(row, verification=verification) if row.admission_id == admission_id else row
            for row in current.assignments
        )
        if self._replace_acquisition(replace(current, assignments=assignments, updated_at=self._now())):
            logger.info("A subscription attempt was rejected by its download check", reason=verification)

    def _update_publication(
        self,
        operation_id: str,
        admission_id: str,
        expected: EpisodePublication | None,
        publication: EpisodePublication,
        *,
        check: tuple[str, FileStamp | None] | None = None,
    ) -> EpisodePublication | None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if (
            current is None
            or current.state is not AcquisitionState.ACCEPTED
            or current.problem is not None
            or not _selection_confirmed(current)
            or current.action_pending
            or current.requested_action in {"stop", "cancel"}
            or not self._working(current)
        ):
            return None
        assignment: EpisodeAssignment | None = next(
            (row for row in current.active_assignments if row.admission_id == admission_id), None
        )
        if (
            assignment is None
            or assignment.publication != expected
            or (expected is not None and (expected.handed_off or expected.problem is not None))
        ):
            return None
        if publication == expected:
            return publication
        checked: EpisodeAssignment = (
            replace(assignment, publication=publication)
            if check is None
            else replace(assignment, publication=publication, verification=check[0], verified_stamp=check[1])
        )
        assignments: tuple[EpisodeAssignment, ...] = tuple(
            checked if row is assignment else row for row in current.assignments
        )
        if not self._replace_acquisition(replace(current, assignments=assignments, updated_at=self._now())):
            return None
        return publication

    def _settle_publication(
        self, operation_id: str, admission_id: str, publication: EpisodePublication, outcome: SetPublication
    ) -> None:
        if outcome.complete:
            self._hand_off(operation_id, admission_id, publication)
            return
        if outcome.occupied:
            reserved: frozenset[str] | None = self._reserved_names()
            if reserved is None:
                return
            stamps: dict[int, PublishedFile] = {item.index: item for item in publication.files}
            renamed: tuple[PublishedFile, ...] = tuple(
                replace(stamps[item.index], name=item.name)
                for item in _published_files(
                    tuple((item.index, item.source, item.size) for item in publication.files),
                    reserved,
                    ordinal_free(Path(publication.files[0].name).stem),
                )
            )
            logger.info("A taken episode name was reserved again", files=len(outcome.occupied))
            self._update_publication(operation_id, admission_id, publication, replace(publication, files=renamed))
            return
        lost: frozenset[int] = frozenset(outcome.lost)
        logger.info("Lost episode copies are made again", files=len(lost))
        self._update_publication(
            operation_id,
            admission_id,
            publication,
            replace(
                publication,
                files=tuple(
                    replace(item, digest=None, stamp=None) if item.index in lost else item for item in publication.files
                ),
            ),
        )

    def _hand_off(self, operation_id: str, admission_id: str, publication: EpisodePublication) -> None:
        """Record a set that stands whole in the workspace, a fact no stop or cancellation sent meanwhile undoes."""
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        row: EpisodeAssignment | None = next(
            (
                item
                for item in (() if current is None else current.assignments)
                if item.admission_id == admission_id and item.publication == publication and not item.replaced
            ),
            None,
        )
        if current is None or row is None:
            return
        ready: EpisodeAssignment = replace(row, publication=replace(publication, handed_off=True))
        assignments: tuple[EpisodeAssignment, ...] = tuple(
            ready if item is row else item for item in current.assignments
        )
        if not self._replace_acquisition(replace(current, assignments=assignments, updated_at=self._now())):
            return
        logger.info("Episode set published and handed to Auto", files=len(publication.files))
        self.files_changed(
            DirectoryChange(
                paths=tuple(self._service.workspace_root / item.name for item in publication.files),
                reason="transfer_complete",
            )
        )
        if current.requested_action == "cancel":
            logger.info("A cancelled episode was already published", files=len(publication.files))
            if not self._panels:
                message: str = f"{self._episode_label(row)}: był już gotowy, więc anulowanie go nie usunęło"
                self._publish_notification(_ATTENTION_TITLE, sanitize_event_message(message) or "Materiał", None)

    def _started_selection(self, operation_id: str, revision: int) -> None:
        current: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if current is None or current.applied_revision != revision:
            return
        if self._replace_acquisition(replace(current, content_started=True, updated_at=self._now())):
            logger.info("Selective transfer content started", revision=revision)

    def _record_transfers(
        self,
        results: tuple[AcquisitionConfirmation, ...],
        failure: str | None = None,
        nature: tuple[str, str] | None = None,
        basis: tuple[AcquisitionConfirmation, ...] = (),
    ) -> None:
        self._note_transfers(failure, nature)
        self._transfers_problem = failure
        updated: dict[str, AcquisitionConfirmation] = {item.operation_id: item for item in results}
        read: dict[str, tuple[object, ...]] = {item.operation_id: _selection_basis(item) for item in basis}
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            replace(updated.get(item.operation_id, item), assignments=item.assignments, manifest=item.manifest)
            if updated.get(item.operation_id, item).action_id == item.action_id
            and (not item.selective or read.get(item.operation_id) == _selection_basis(item))
            else item
            for item in self._state.acquisitions
        )
        if acquisitions != self._state.acquisitions and self._save(replace(self._state, acquisitions=acquisitions)):
            commanded: frozenset[str] = cancelled_transfers(self._state)
            self._recycle_cancelled(
                tuple(
                    item
                    for item in basis
                    if item.state is not AcquisitionState.FAILED and item.operation_id in commanded
                )
            )
            self._publish_state()
            paths: tuple[Path, ...] = tuple(
                self._service.workspace_root / item.directory / name
                for item in results
                if item.state is AcquisitionState.COMPLETE
                for name in item.required_files
            )
            if paths:
                self.files_changed(DirectoryChange(paths=paths, reason="transfer_complete"))
            else:
                self._refresh_automatic()
        if self._stalled_attempt() and self._save(self._state):
            self._publish_state()
        self._watch_client(nature)
        if self._client_silence is None:
            self._report_unconfirmed()
        self._finish_pause_restore()
        pending: dict[str, str | None] = {
            item.info_hash: item.action_id for item in self._state.acquisitions if item.action_pending
        }
        self._action_attempts = {
            key: value for key, value in self._action_attempts.items() if pending.get(key) == value[0]
        }
        if any(
            before.state is not AcquisitionState.COMPLETE and after.state is AcquisitionState.COMPLETE
            for before in basis
            for after in results
            if before.operation_id == after.operation_id
        ):
            self._ready_attempts.clear()
        self._ready_parked.clear()
        self._completion_parked.clear()
        self._retry_ready()
        if failure is None:
            self._finalize_transfers()
        self._active_io -= 1
        self._transfers_inspecting = False
        slow: float | None = self._slow_transfers()
        self._schedule_transfers(self._transfers_delay if slow is None else max(slow, self._transfers_delay))
        self._publish_state()

    def _watch_client(self, nature: tuple[str, str] | None) -> None:
        """Report one outage once the client failed every read under accepted downloads for too long."""
        if nature is None:
            self._client_silence = None
            self._settle_outage(_CLIENT_OUTAGE)
            return
        if not any(
            item.state is AcquisitionState.ACCEPTED and item.problem is None and self._working(item)
            for item in self._state.acquisitions
        ):
            self._client_silence = None
            return
        if nature[1] not in CLIENT_SILENT_CODES:
            return
        now: datetime = self._clock()
        known: _Silence | None = self._client_silence
        lasting: bool = known is not None and (now - known.seen).total_seconds() <= _CLIENT_OUTAGE_GAP_S
        since: datetime = known.since if known is not None and lasting else now
        self._client_silence = _Silence(since, now)
        if (now - since).total_seconds() >= CLIENT_OUTAGE_NOTICE_S:
            self._report_outage(_CLIENT_OUTAGE)

    def _report_unconfirmed(self) -> None:
        """Tell the owner once about each transfer the client leaves unconfirmed for too long, still checking it."""
        now: datetime = self._clock()
        overdue: dict[NotificationKey, EpisodeAssignment] = {
            _unconfirmed_key(item): item.active_assignments[0]
            for item in self._state.acquisitions
            if _unconfirmed(item, now, UNCONFIRMED_WINDOW_S)
            and not _unconfirmed(item, now, UNCONFIRMED_NOTICE_S)
            and item.active_assignments
            and self._working(item)
            and _unconfirmed_key(item) not in self._state.notified
        }
        if not overdue or not self._save(replace(self._state, notified=self._state.notified | overdue.keys())):
            return
        for key, assignment in overdue.items():
            self._notify_stop(assignment, key[1])

    def _observed_transfer(self, item: AcquisitionConfirmation) -> bool:
        """Whether the client still has to be asked about *item*, a closed send with a late torrent included."""
        now: datetime = self._clock()
        return _polled(item, selective=self._selective_client(), now=now) or (
            _closed_send(item, now) and _late_send_key(item) not in self._state.notified
        )

    def _slow_transfers(self) -> float | None:
        """Return the longer delay that suffices once only reported or closed sends are observed."""
        now: datetime = self._clock()
        waiting: tuple[AcquisitionConfirmation, ...] = tuple(
            item for item in self._state.acquisitions if self._working(item) and self._observed_transfer(item)
        )
        delays: tuple[float | None, ...] = tuple(
            LATE_SEND_CHECK_S
            if _closed_send(item, now)
            else TRANSFER_BACKOFF_CEILING_S
            if item.state is AcquisitionState.UNCERTAIN and _unconfirmed_key(item) in self._state.notified
            else None
            for item in waiting
        )
        known: tuple[float, ...] = tuple(delay for delay in delays if delay is not None)
        return min(known) if known and len(known) == len(delays) else None

    def _note_transfers(self, failure: str | None, nature: tuple[str, str] | None) -> None:
        previous: tuple[str, str] | None = self._transfers_failure
        self._transfers_failure = nature
        if nature is not None:
            self._send_misses.clear()
        if nature is None:
            self._transfers_delay = PANEL_TRANSFER_CHECK_INTERVAL_S if self._panels else TRANSFER_CHECK_INTERVAL_S
            if previous is not None:
                logger.info("Transfer reconciliation recovered")
                self._recheck_selections()
            return
        self._transfers_delay = min(
            max(self._transfers_delay, TRANSFER_CHECK_INTERVAL_S) * _TRANSFER_BACKOFF_FACTOR,
            TRANSFER_BACKOFF_CEILING_S,
        )
        if previous == nature:
            return
        logger.warning(
            "Transfer reconciliation failed",
            error_class=nature[0],
            error_code=nature[1],
            reason=failure,
        )

    def _pending_completion(self) -> tuple[AcquisitionConfirmation, ...]:
        return tuple(
            item
            for item in self._state.acquisitions
            if item.state is AcquisitionState.COMPLETE
            and item.operation_id not in self._completion_done
            and item.operation_id not in self._completion_parked
            and self._completion_attempts.get(item.operation_id, 0) < _FINALIZE_ATTEMPTS
        )

    def _finalize_transfers(self) -> None:
        if self._shutting_down or self._completion_inflight:
            return
        pending: tuple[AcquisitionConfirmation, ...] = self._pending_completion()
        if not pending:
            return
        self._completion_inflight = True
        self._active_io += 1
        self._pool.submit(self._release_completed, frozenset(item.info_hash for item in pending), pending)

    def _release_completed(self, hashes: frozenset[str], uncleaned: tuple[AcquisitionConfirmation, ...] = ()) -> None:
        with self._transfer_release_lock:
            self._release_completed_locked(hashes, uncleaned)

    def _release_completed_locked(self, hashes: frozenset[str], uncleaned: tuple[AcquisitionConfirmation, ...]) -> None:
        problem: str | None = None
        cleaned: dict[str, tuple[str | None, bool]] = {}
        released: frozenset[str] = frozenset()
        parked: frozenset[str] = frozenset()
        try:
            acquisition: AcquisitionService | None = self._service.acquisition
            if acquisition is None:
                return
            hashes = self._owned(
                lambda: (
                    hashes
                    - frozenset(
                        item.info_hash
                        for item in self._state.acquisitions
                        if item.state
                        not in {AcquisitionState.COMPLETE, AcquisitionState.FAILED, AcquisitionState.ADMITTED}
                    )
                )
            )
            with acquisition.requests("completed_download"):
                released = acquisition.release_completed(hashes)
            cleaned = self._clean_released(
                tuple(item for item in uncleaned if item.selective and not item.cleaned), released
            )
            try:
                acquisition.finish_transfers()
            except (AniShiftError, OSError, ValueError) as error:
                logger.warning("Completed client shutdown failed", error_class=type(error).__name__)
            parked = hashes - released - acquisition.finalizable_hashes(hashes)
        except (AniShiftError, OSError, ValueError) as error:
            problem = sanitize_event_message(str(error))
        finally:
            self._queue.put(lambda: self._released_completed(problem, cleaned, uncleaned, released, parked))

    def _clean_released(
        self, uncleaned: tuple[AcquisitionConfirmation, ...], released: frozenset[str]
    ) -> dict[str, tuple[str | None, bool]]:
        outcome: dict[str, tuple[str | None, bool]] = {}
        for item in uncleaned:
            if item.info_hash not in released:
                continue
            exported: tuple[PublishedFile, ...] = tuple(
                file
                for assignment in item.assignments
                if assignment.publication is not None and assignment.publication.handed_off
                for file in assignment.publication.files
                if self._export_is_present(file, assignment.publication)
            )
            kept: frozenset[str] = frozenset(
                path for assignment in item.assignments for _index, path, _size in assignment.files
            ) - frozenset(file.source for file in exported)
            try:
                removed: bool = clean_staging(
                    self._service.workspace_root,
                    item.operation_id,
                    item.info_hash,
                    item.manifest,
                    kept,
                    frozenset(file.index for file in exported),
                )
            except (OSError, ValueError) as error:
                logger.warning("Download staging cleanup failed", error_class=type(error).__name__)
                outcome[item.operation_id] = (_CLEANUP_FAILED, False)
                continue
            logger.info("Download staging cleaned", kept=len(kept))
            outcome[item.operation_id] = (None, removed)
        return outcome

    def _export_is_present(self, file: PublishedFile, publication: EpisodePublication) -> bool:
        root: Path = self._service.workspace_root
        group_id: str | None = _published_group(frozenset(item.name for item in publication.files))
        names: tuple[str, ...] = self._owned(
            lambda: (
                file.name,
                *(name for group in self._state.ready_groups if group.set_id == group_id for name in group.sources),
            )
        )
        return any(published_copy(staged_file(root, name), file) for name in names)

    def _released_completed(
        self,
        problem: str | None,
        cleaned: Mapping[str, tuple[str | None, bool]] | None = None,
        attempted: tuple[AcquisitionConfirmation, ...] = (),
        released: frozenset[str] = frozenset(),
        parked: frozenset[str] = frozenset(),
    ) -> None:
        self._active_io -= 1
        self._completion_inflight = False
        if problem is not None:
            self._transfers_problem = problem
        settled: Mapping[str, tuple[str | None, bool]] = cleaned or {}
        self._record_cleanup(settled)
        if parked:
            logger.info("Download finalization parked until a client or explicit retry event", transfers=len(parked))
        for item in attempted:
            if item.info_hash in parked:
                self._completion_parked.add(item.operation_id)
            current: AcquisitionConfirmation | None = self._confirmation(item.operation_id)
            if current is None:
                continue
            if current.cleaned or (item.info_hash in released and not current.selective):
                self._completion_done.add(item.operation_id)
                continue
            if problem is not None or settled.get(item.operation_id, (None, False))[0] is not None:
                self._completion_attempts[item.operation_id] = self._completion_attempts.get(item.operation_id, 0) + 1
            if (
                current.selective
                and not current.cleaned
                and self._completion_attempts.get(item.operation_id, 0) >= _FINALIZE_ATTEMPTS
            ):
                self._replace_acquisition(replace(current, problem=current.problem or _CLEANUP_FAILED))
                logger.warning("Completed transfer finalization exhausted its retry budget")
        self._schedule_transfers(self._transfers_delay)
        self._publish_state()

    def _record_cleanup(self, settled: Mapping[str, tuple[str | None, bool]]) -> None:
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            _cleaned_acquisition(item, *settled[item.operation_id])
            if item.operation_id in settled and item.state is AcquisitionState.COMPLETE and not item.cleaned
            else item
            for item in self._state.acquisitions
        )
        if acquisitions != self._state.acquisitions:
            self._save(replace(self._state, acquisitions=acquisitions))

        self._completion_done.update(item.operation_id for item in self._state.acquisitions if item.cleaned)

    def _restore_runs(self, requests: tuple[ProcessingRequest, ...]) -> None:
        try:
            for request in requests:
                if request.state in {
                    RequestState.SUCCEEDED,
                    RequestState.FAILED,
                    RequestState.CANCELLED,
                    RequestState.PARTIAL,
                }:
                    self._on_owner(partial(self._restore_ready, request))
                    continue
                if request.state not in {RequestState.ACCEPTED, RequestState.RUNNING, RequestState.PAUSED}:
                    continue
                self._restore_run(request)
        finally:
            self._queue.put(self._restored_runs)

    def _restore_run(self, request: ProcessingRequest) -> None:
        if not self._on_owner(partial(self._can_restore, request)):
            return
        path: Path = self._store.run_path(request.request_id)
        try:
            scope: _ResumeScope = self._on_owner(partial(self._resume_scope, request, _journal_plan(path)))
            if not self._on_owner(partial(self._continues, request, scope)):
                return
            left: frozenset[str] = scope.left if planned_retry(request) is not None else frozenset()
            journal: RunJournal = RunJournal.load(path, idle=scope.idle, left=left)
            self._on_owner(partial(self._resume_restored, request, journal, scope))
        except Exception as error:  # noqa: BLE001 - one broken run must not leave the next ones unfinished
            problem: str = sanitize_event_message(str(error)) or "The interrupted run needs manual recovery"
            self._on_owner(partial(self._failed_recovery, request, problem))

    def _resume_restored(self, request: ProcessingRequest, journal: RunJournal, scope: _ResumeScope) -> None:
        if self._shutting_down or self._library is None or not self._can_restore(request):
            return
        repeating: bool = planned_retry(request) is not None
        if journal.uncertain_remote_work and not repeating:
            self._failed_recovery(request, _REMOTE_INTERRUPTED)
            return
        paused: bool = request.state is RequestState.PAUSED
        if (
            journal.plan.tasks
            and not paused
            and not repeating
            and interruptions(request) + 1 >= self._state.policy.external_retry_budget
        ):
            self._failed_recovery(request, _RECOVERY_EXHAUSTED)
            return
        if scope.left and not repeating:
            self._failed_recovery(request, _RECOVERY_SOURCES_CHANGED)
            return
        groups: tuple[InspectedSourceGroup, ...] = scope.groups
        remaining: tuple[str, ...] = tuple(item for item in request.group_ids if item not in scope.left)
        shape: tuple[object, ...] = _graph_shape(self._service.run_settings())
        try:
            fresh: ExecutionPlan = self._service.replan(
                groups,
                journal.plan,
                done=journal.done,
                rebuild=request.rebuild,
                published=self._published_products(),
            )
        except AniShiftError, ValueError:
            self._failed_recovery(request, "The saved run cannot be planned again; explicitly resume it from Manual")
            return
        if not fresh.can_execute:
            self._refuse_recovery(request, _blocking_codes(fresh))
            return
        journal.rebase(fresh)
        if scope.idle or scope.left:
            journal.persist()
        preview: _Preview = _Preview(
            preview_id=f"recovery-{request.request_id}",
            client_id=self._instance_id,
            plan=without_groups(journal.plan, scope.idle),
            groups=groups,
            fingerprints={item: request.fingerprints[item] for item in remaining},
            products=frozenset(
                product for group in journal.plan.groups for product in group.intent.products.requested_products
            ),
            origin=request.origin,
            source_selection=request.source_selection,
            session_id=None,
            rebuild=request.rebuild,
            shape=shape,
            automatic=request.automatic,
            resume_run_id=request.request_id,
            recovering=True,
            retry=repeating,
            recipe=request.recipe,
            fresh=fresh,
            interruptions=0 if repeating else interruptions(request) + (0 if paused else 1),
            idle=scope.idle,
        )
        response: ControlResponse = self._admit(
            ControlRequest(command_id=f"recovery-{request.request_id}-{request.attempts}", kind="start", payload={}),
            preview,
            remaining,
            self._instance_id,
        )
        if not response.ok:
            self._failed_recovery(request, "The saved run could not be admitted; explicitly resume it from Manual")

    def _refuse_recovery(self, request: ProcessingRequest, codes: tuple[str, ...]) -> None:
        """Leave the saved steps of a refused run alone, waiting for its service or reporting any other cause."""
        logger.warning("The new plan of an unfinished run is refused", request_id=request.request_id, reasons=codes)
        if not _SERVICE_OUTAGES.keys() >= set(codes):
            self._failed_recovery(request, _RECOVERY_BLOCKED)
            return
        self._held_runs.add(request.request_id)
        for code in codes:
            self._report_outage(_SERVICE_OUTAGES[code])
        if planned_retry(request) is not None or request.state is RequestState.PAUSED:
            return
        paused: ProcessingRequest = replace(request, state=RequestState.PAUSED)
        if not self._save(record_request(self._state, paused)):
            self._retry_save(request.request_id, partial(self._refuse_recovery, request, codes))
        self._publish_state()

    def _failed_recovery(self, request: ProcessingRequest, problem: str) -> None:
        if not self._can_restore(request):
            return
        recorded: frozenset[str] | None = self._journal_completed_groups(request)
        done: frozenset[str] = (
            frozenset(item.group_id for item in self._state.ready_groups) if recorded is None else recorded
        )
        stopped: tuple[str, ...] = tuple(item for item in request.group_ids if item not in done)
        if planned_retry(request) is not None:
            latest: Mapping[str, str] = self._latest_requests()
            present: frozenset[str] = frozenset(
                group.group_id for group in (() if self._library is None else self._library.groups)
            )
            stopped = tuple(item for item in stopped if latest[item] == request.request_id and item in present)
        logger.warning(
            "An interrupted run was not resumed",
            request_id=request.request_id,
            groups=len(stopped),
            attempts=request.attempts,
            reason=problem,
        )
        failed: ProcessingRequest = replace(request, state=RequestState.FAILED, problem=problem)
        cause: str = _RECOVERY_STOPS.get(problem, _RECOVERY_REFUSED)
        if not self._notify_failure(failed, stopped, TaskState.FAILED, cause=cause):
            self._retry_save(request.request_id, partial(self._failed_recovery, request, problem))
        self._publish_state()

    def _can_restore(self, request: ProcessingRequest) -> bool:
        return request.request_id not in self._service.active_run_ids() and any(
            item == request for item in self._state.requests
        )

    def _restored_runs(self) -> None:
        self._active_io -= 1
        self._recovering = False
        self._schedule_work_retries()
        self._restore_paused()
        self._refresh_automatic()
        self._publish_state()

    def _restore_ready(self, request: ProcessingRequest) -> None:
        if self._library is None or not self._can_restore(request):
            return
        sources: tuple[InspectedSourceGroup, ...] = tuple(
            group
            for group in self._library.groups
            if group.group_id in request.group_ids and not self._blocked((group.group_id,), self._instance_id)
        )
        result: RunResult = self._completed_result(request)
        self._run_results[request.request_id] = result
        known: tuple[ProcessingRequest, RunJournal] | None = self._inspected_journals.get(request.request_id)
        artifacts: tuple[Artifact, ...] = known[1].plan.artifacts if known is not None and known[0] == request else ()
        self._prepare_ready(result, sources, request.recipe, artifacts)
        self._notify_ready_results(request.group_ids, request.request_id)

    def _prepare_ready(
        self,
        result: RunResult,
        sources: Sequence[InspectedSourceGroup] | None = None,
        recipe: RecipePreferences | None = None,
        artifacts: tuple[Artifact, ...] = (),
    ) -> None:
        if self._ready_store is None:
            return
        if sources is None:
            sources = () if self._library is None else self._library.groups
        groups: dict[str, InspectedSourceGroup] = {group.group_id: group for group in sources}
        for completed in result.groups:
            group: InspectedSourceGroup | None = groups.get(completed.group_id)
            if (
                group is None
                or completed.status is not GroupStatus.SUCCEEDED
                or completed.group_id in self._deleting_groups()
            ):
                continue
            try:
                if in_ready(group.source.directory, self._service.workspace_root):
                    self._ready_problems.pop(group.group_id, None)
                    continue
                request: ProcessingRequest | None = next(
                    (item for item in self._state.requests if item.request_id == result.run_id), None
                )
                if request is not None and not _accepted_sources(group, request):
                    continue
                if not artifacts and request is not None and self._store.run_path(request.request_id).is_file():
                    artifacts = _journal_plan(self._store.run_path(request.request_id)).artifacts
                intent: GroupIntent | None = next(
                    (
                        item
                        for item in (() if request is None else request.intents)
                        if item.group_id == completed.group_id
                    ),
                    None,
                )
                requested: frozenset[Path] = (
                    _requested_product_paths(artifacts, intent)
                    if intent is not None and request is not None
                    else frozenset()
                )
                reused: tuple[Path, ...] = tuple(
                    self._service.workspace_root / item.path
                    for item in self._state.products
                    if item.group_id == completed.group_id
                    and self._service.workspace_root / item.path in requested
                    and (item.size, item.modified_ns) == _file_identity(self._service.workspace_root / item.path)
                )
                products: tuple[Path, ...] = tuple({*(product.path for product in completed.products), *reused})
                absent: bool = any(item.absent_outputs for item in completed.task_results) or any(
                    artifact.group_id == completed.group_id and artifact.state is ArtifactState.ABSENT
                    for artifact in artifacts
                )
                if not products and absent:
                    continue
                move: ReadyMove | None = self._ready_store.prepare(group.source, products, recipe)
                if move is not None:
                    self._ready_moves[move.group_id] = move
            except (AniShiftError, OSError, ValueError) as error:
                self._ready_problems[group.group_id] = (
                    sanitize_event_message(str(error)) or "Relocation could not be prepared"
                )
        self._retry_ready()

    def _relocated_state(self, move: ReadyMove) -> WatchState:
        """Return the state where one set is renamed and remembered as finished, written in one durable save."""
        completed: set[str] = set()
        for request in self._state.requests:
            if not {move.group_id, move.destination_group_id}.intersection(request.group_ids):
                continue
            path: Path = self._store.run_path(request.request_id)
            if path.is_file() and RunJournal.relocate(path, move, self._service.workspace_root):
                completed.add(request.request_id)
        moved: WatchState = move.apply(self._state, frozenset(completed))
        self._completed_groups.clear()
        self._stopped_tasks.clear()
        self._inspected_journals.clear()
        group: ReadyGroup | None = self._ready_group(move)
        if group is None:
            return moved
        kept: tuple[ReadyGroup, ...] = tuple(item for item in moved.ready_groups if item.set_id != group.set_id)
        return replace(moved, ready_groups=(*kept, group))

    def _ready_group(self, move: ReadyMove) -> ReadyGroup | None:
        """Build the durable record of one relocated set, so its target survives without reading its new folder."""
        if move.target is None or not move.destination_stem:
            return None
        produced: frozenset[str] = frozenset(move.product_sources)
        sources: tuple[str, ...] = tuple(item.destination for item in move.moved if item.source not in produced)
        products: tuple[str, ...] = tuple(item.destination for item in move.moved if item.source in produced)
        headline: str | None = main_product([Path(name).name for name in products])
        return ReadyGroup(
            set_id=move.group_id,
            group_id=move.destination_group_id,
            stem=move.destination_stem,
            source_directory=move.source_directory,
            source_stem=move.source_stem,
            target=move.target,
            sources=sources,
            products=products,
            main_result=next((name for name in products if Path(name).name == headline), None),
            recipe=move.recipe,
            pending_sources=move.deferred,
        )

    def _relocating_groups(self) -> set[str]:
        return self._ready_problems.keys() | {
            group for move in self._ready_moves.values() for group in (move.group_id, move.destination_group_id)
        }

    def _retry_ready(self) -> None:
        if self._shutting_down:
            return
        for group_id, move in self._ready_moves.items():
            if group_id in self._ready_parked:
                continue
            if move.deferred and not self._working():
                continue
            if group_id in self._ready_inflight or {move.group_id, move.destination_group_id}.intersection(
                self._deleting_groups()
            ):
                continue
            exhausted: float | None = self._ready_exhausted.get(group_id)
            if exhausted is not None and time.monotonic() - exhausted >= TRANSFER_BACKOFF_CEILING_S:
                del self._ready_exhausted[group_id]
                self._ready_attempts.pop(group_id, None)
            if self._ready_attempts.get(group_id, 0) >= _FINALIZE_ATTEMPTS:
                continue
            self._ready_inflight.add(group_id)
            self._active_io += 1
            self._pool.submit(self._move_ready, move, self._state.acquisitions)

    def _move_ready(self, move: ReadyMove, acquisitions: tuple[AcquisitionConfirmation, ...]) -> None:
        problem: str | None = None
        parked: bool = False
        staged: ReadyMove = move
        try:
            owners: dict[str, AcquisitionConfirmation] = _file_owners(move, acquisitions)
            complete: frozenset[str] = frozenset(
                item.info_hash for item in owners.values() if item.state is AcquisitionState.COMPLETE
            )
            acquisition: AcquisitionService | None = self._service.acquisition
            released: frozenset[str] = (
                acquisition.release_completed(complete) if complete and acquisition is not None else frozenset()
            )
            held: tuple[str, ...] = tuple(source for source, owner in owners.items() if owner.info_hash not in released)
            if self._ready_store is not None:
                staged = self._ready_store.defer(move, held)
                self._ready_store.execute(staged)
            held_hashes: frozenset[str] = frozenset(
                owner.info_hash for source, owner in owners.items() if source in staged.deferred
            )
            parked = bool(staged.deferred) and (acquisition is None or not acquisition.finalizable_hashes(held_hashes))
        except (AniShiftError, OSError, ValueError) as error:
            problem = sanitize_event_message(str(error)) or "Relocation could not finish"
        finally:
            self._queue.put(lambda: self._record_ready(staged, problem, parked=parked))

    def _record_ready(self, move: ReadyMove, problem: str | None, *, parked: bool = False) -> None:
        self._active_io -= 1
        self._ready_inflight.discard(move.group_id)
        if parked:
            self._ready_parked.add(move.group_id)
            logger.info("Deferred relocation parked until a client or explicit retry event")
        if problem is None:
            try:
                if not self._save(self._relocated_state(move)):
                    problem = "Moved files await a successful state save; retry relocation"
            except (AniShiftError, OSError, ValueError) as error:
                problem = sanitize_event_message(str(error)) or "Relocated checkpoint needs retry"
        if problem is not None:
            self._ready_problems[move.group_id] = problem
            self._failed_ready_attempt(move.group_id)
            logger.warning("Ready relocation failed", attempts=self._ready_attempts[move.group_id])
            self._publish_ready(move)
            return
        self._ready_exhausted.pop(move.group_id, None)
        self._run_results = {
            run_id: self._relocated_result(move, result) for run_id, result in self._run_results.items()
        }
        self._notify_ready_results((move.destination_group_id,))
        if move.deferred:
            self._ready_moves[move.group_id] = move
            self._ready_problems.pop(move.group_id, None)
            self._publish_ready(move)
            return
        try:
            if self._ready_store is not None:
                self._ready_store.acknowledge(move)
        except OSError:
            self._ready_problems[move.group_id] = "Files and state are saved; relocation acknowledgement needs retry"
            self._failed_ready_attempt(move.group_id)
            self._publish_ready(move)
            return
        self._ready_moves.pop(move.group_id, None)
        self._ready_problems.pop(move.group_id, None)
        self.files_changed(
            DirectoryChange(
                paths=tuple(
                    self._service.workspace_root / name
                    for item in move.files
                    for name in (item.source, item.destination)
                ),
                reason="relocation",
            )
        )
        self._publish_ready(move)

    def _relocated_result(self, move: ReadyMove, result: RunResult) -> RunResult:
        if not any(group.group_id in {move.group_id, move.destination_group_id} for group in result.groups):
            return result
        updated: RunResult = move.apply_result(result, self._service.workspace_root)
        request: ProcessingRequest | None = next(
            (item for item in self._state.requests if item.request_id == result.run_id), None
        )
        if request is None or move.destination_group_id not in self._succeeded_groups(request):
            return updated
        recovered: GroupResult = next(
            group for group in self._completed_result(request).groups if group.group_id == move.destination_group_id
        )
        return replace(
            updated,
            groups=tuple(
                replace(
                    group,
                    status=GroupStatus.SUCCEEDED,
                    error_messages=(),
                    products=group.products or recovered.products,
                )
                if group.group_id == move.destination_group_id
                else group
                for group in updated.groups
            ),
        )

    def _failed_ready_attempt(self, group_id: str) -> None:
        self._ready_attempts[group_id] = self._ready_attempts.get(group_id, 0) + 1
        if self._ready_attempts[group_id] >= _FINALIZE_ATTEMPTS:
            self._ready_exhausted[group_id] = time.monotonic()

    def _publish_ready(self, move: ReadyMove) -> None:
        self._schedule_transfers(self._transfers_delay)
        self._publish_state()
        for request in self._state.requests:
            if {move.group_id, move.destination_group_id}.intersection(request.group_ids):
                self._publish({"event": "run_finished", "payload": {"run_id": request.request_id}}, terminal=True)

    def _transfer_command(self, request: ControlRequest) -> ControlResponse:
        info_hash: str = str(request.payload.get("info_hash", "")).casefold()
        action: str = str(request.payload.get("action", ""))
        if action not in {"stop", "resume", "cancel"} or not any(
            item.info_hash == info_hash for item in self._state.acquisitions
        ):
            return _invalid("A transfer command needs a known hash and stop, resume or cancel")
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        if action == "cancel":
            return self._cancel_transfer(request, info_hash)
        return self._switch_transfer(request, info_hash, action)

    def _switch_transfer(self, request: ControlRequest, info_hash: str, action: str) -> ControlResponse:
        """Stop or resume the newest transfer of one hash."""
        if any(
            item.info_hash == info_hash and item.state is AcquisitionState.ADMITTED for item in self._state.acquisitions
        ):
            return ControlResponse.refused(ControlErrorCode.REFUSED, _TRANSFER_NOT_STARTED, "transfer_not_started")
        current: AcquisitionConfirmation = next(
            item for item in reversed(self._state.acquisitions) if item.info_hash == info_hash
        )
        if action == "resume" and not self._working(current):
            return _refuse(RefusalReason.PAUSED)
        if action == "stop" and current.selective and current.applied_revision == 0:
            return _refuse(RefusalReason.TRANSFER_METADATA_PENDING)
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            replace(
                item,
                requested_action=action,
                action_id=request.command_id,
                action_pending=True,
                action_sent=False,
                problem=None,
                assignments=_cleared_publications(item.assignments) if action == "resume" else item.assignments,
                selection_revision=item.selection_revision
                + int(action == "resume" and item.selective and item.problem == _SELECTION_MISMATCH),
                content_started=False
                if action == "resume" and item.selective and item.problem == _SELECTION_MISMATCH
                else item.content_started,
            )
            if item.info_hash == info_hash
            and (
                not item.selective
                or item is next(row for row in reversed(self._state.acquisitions) if row.info_hash == info_hash)
            )
            else item
            for item in self._state.acquisitions
        )
        return self._commit_transfer_action(
            request, acquisitions, (current,), {"info_hash": info_hash, "action": action}
        )

    def _cancel_transfer(self, request: ControlRequest, info_hash: str) -> ControlResponse:
        """End every unfinished or failed transfer of one hash, at once when the client holds nothing of it."""
        ended: tuple[AcquisitionConfirmation, ...] = tuple(
            item
            for item in self._state.acquisitions
            if item.info_hash == info_hash
            and item.state is not AcquisitionState.COMPLETE
            and not (item.state is AcquisitionState.FAILED and item.requested_action == "cancel")
        )
        if not ended:
            return ControlResponse.refused(ControlErrorCode.REFUSED, _TRANSFER_ENDED, "transfer_ended")
        unheld: frozenset[AcquisitionState] = frozenset({AcquisitionState.ADMITTED, AcquisitionState.FAILED})
        cancelled: dict[str, AcquisitionConfirmation] = {
            item.operation_id: replace(
                item,
                state=AcquisitionState.FAILED if item.state in unheld else item.state,
                requested_action="cancel",
                action_id=request.command_id,
                action_pending=item.state not in unheld,
                action_sent=False,
                problem=item.problem if item.state in unheld else None,
                updated_at=item.updated_at if item.state in unheld else self._now(),
            )
            for item in ended
        }
        failed: list[str] = [item.operation_id for item in ended if item.state is AcquisitionState.FAILED]
        outcome: dict[str, str | int | bool | None] = {
            "info_hash": info_hash,
            "action": "cancel",
            **_removal_batch(request),
        }
        if failed:
            outcome[FAILED_BEFORE] = json.dumps(failed)
        response: ControlResponse = self._commit_transfer_action(
            request,
            tuple(cancelled.get(item.operation_id, item) for item in self._state.acquisitions),
            ended,
            outcome,
        )
        if response.ok:
            self._recycle_cancelled(tuple(item for item in ended if item.state is AcquisitionState.FAILED))
        return response

    def _commit_transfer_action(
        self,
        request: ControlRequest,
        acquisitions: tuple[AcquisitionConfirmation, ...],
        changed: tuple[AcquisitionConfirmation, ...],
        outcome: CommandOutcome,
    ) -> ControlResponse:
        accepted: CommandOutcome = {**outcome, "accepted": True}
        owned: tuple[str, ...] = self._state.pause_owned_transfers
        if outcome["action"] in {"stop", "cancel"}:
            owned = tuple(item for item in owned if item != outcome["info_hash"])
        refusal: ControlResponse | None = self._commit(
            request, replace(self._state, acquisitions=acquisitions, pause_owned_transfers=owned), accepted
        )
        if refusal is not None:
            return refusal
        for item in changed:
            self._settle_step(item)
            for row in item.assignments:
                self._step_retries.settle(row.admission_id)
        self._schedule_transfers()
        self._publish_state()
        return ControlResponse.succeeded(accepted)

    def _recycle_cancelled(self, ended: tuple[AcquisitionConfirmation, ...]) -> None:
        """Send what a cancelled transfer left in its staging and half published to the Recycle Bin, on its pool."""
        for basis in ended:
            item: AcquisitionConfirmation | None = self._confirmation(basis.operation_id)
            if item is not None and item.selective and self._recycler is not None:
                self._active_io += 1
                self._recycling.add(item.operation_id)
                self._recycle_pool.submit(self._recycle_staging, item.operation_id, _half_published(item))

    def _recycle_staging(self, operation_id: str, published: Mapping[str, FileStamp]) -> None:
        whole: bool = False
        try:
            if self._recycler is not None:
                left: int = recycle_staging(
                    self._service.workspace_root, operation_id, published, self._recycler, self._stopping.wait
                )
                whole = left == 0
                if left:
                    logger.warning("Files of a cancelled download stay on disk", files=left)
        except (AniShiftError, OSError, ValueError) as problem:
            logger.warning("Files of a cancelled download were not recycled", error_class=type(problem).__name__)
        finally:
            self._queue.put(partial(self._finish_recycling, operation_id, tuple(published), whole=whole))

    def _finish_recycling(self, operation_id: str, published: tuple[str, ...], *, whole: bool) -> None:
        self._finish_io()
        self._recycling.discard(operation_id)
        item: AcquisitionConfirmation | None = self._confirmation(operation_id)
        if not whole and item is not None:
            self._left_files.append(left_after_cancel(self._episode_label(item.assignments[0])))
        self._tell_left_files()
        if published:
            root: Path = self._service.workspace_root
            self.files_changed(
                DirectoryChange(paths=tuple(root / name for name in published), reason="recycle_completed")
            )
        self._publish_state()

    def _reorder_episode(self, request: ControlRequest) -> ControlResponse:
        """Order the same release again for one episode whose transfer failed."""
        admission: str | None = _text(request.payload, "admission_id")
        failed: EpisodeAssignment | None = next(
            (
                row
                for item in self._state.acquisitions
                if item.state is AcquisitionState.FAILED
                for row in item.active_assignments
                if row.admission_id == admission and not row.handed_off
            ),
            None,
        )
        if failed is None:
            return self._retry_refusal("retry_reference_missing")
        return self._admit_episode(request.command_id, failed.choice, previous=failed.admission_id)

    def _apply_transfer_actions(
        self, service: AcquisitionService, acquisitions: tuple[AcquisitionConfirmation, ...]
    ) -> tuple[AcquisitionConfirmation, ...]:
        try:
            reported: Mapping[str, str] = _fresh_transfer_states(service, acquisitions)
        except (AniShiftError, OSError, ValueError) as problem:
            return tuple(
                self._refused_action(item, problem) if item.action_pending and _pause_stop(item) else item
                for item in acquisitions
            )
        return tuple(self._apply_transfer_action(service, item, reported) for item in acquisitions)

    def _apply_transfer_action(
        self, service: AcquisitionService, item: AcquisitionConfirmation, reported: Mapping[str, str]
    ) -> AcquisitionConfirmation:
        if not item.action_pending or item.state is AcquisitionState.ADMITTED:
            return item
        if item.requested_action == "resume" and item.selective:
            return self._resume_selection(service, item)
        if item.requested_action == "resume" and not item.file_layout and not item.selective:
            return item
        if _pause_stop(item) and reported.get(item.info_hash) in _STOPPED_TRANSFER_STATES:
            return self._settled_stop(item)
        return self._perform_action(service, item)

    def _perform_action(self, service: AcquisitionService, item: AcquisitionConfirmation) -> AcquisitionConfirmation:
        """Hand one still-current action to the client, only after the write that proves it was recorded."""
        record: _ActionRecord = self._record_sent(item)
        if record is _ActionRecord.SUPERSEDED:
            return item
        if record is _ActionRecord.UNSAVED:
            return replace(item, action_pending=False, problem=_STATE_NOT_SAVED)
        sent: AcquisitionConfirmation = replace(item, action_sent=True)
        try:
            service.control_transfer(sent.info_hash, str(sent.requested_action))
        except (AniShiftError, OSError, ValueError) as problem:
            return self._refused_action(sent, problem)
        self._action_attempts.pop(sent.info_hash, None)
        state: AcquisitionState = sent.state
        if sent.requested_action == "cancel":
            state = AcquisitionState.FAILED
        elif sent.requested_action == "resume":
            state = AcquisitionState.ACCEPTED
        return replace(
            sent,
            action_pending=False,
            problem=None,
            state=state,
        )

    def _resume_selection(self, service: AcquisitionService, item: AcquisitionConfirmation) -> AcquisitionConfirmation:
        """Resume selective content only after a fresh client read proves its saved selection, else keep it waiting."""
        confirmed: bool = _selection_confirmed(item)
        try:
            reported: str | None = next(
                (entry.state for entry in service.transfers() if entry.info_hash.casefold() == item.info_hash), None
            )
            listed: bool = reported is not None and (
                any(assignment.mapped for assignment in item.assignments)
                or bool(service.transfer_files(item.info_hash))
            )
            mismatched: bool = reported is not None and confirmed and self._mismatched(service, item)
        except (AniShiftError, OSError, ValueError) as problem:
            return self._refused_action(item, problem)
        if reported is None:
            logger.warning("A selective transfer is still not shown by the client")
            return replace(item, action_pending=False, problem=_SEND_UNCONFIRMED)
        if mismatched:
            return replace(item, action_pending=False, problem=_SELECTION_MISMATCH)
        if confirmed and item.wanted_files and self._owned(partial(self._replacement_ready, item)):
            return self._perform_action(service, item)
        if not listed and reported in _SELECTABLE_STATES:
            logger.warning("A selective transfer stopped before its metadata cannot resume safely")
            return replace(item, action_pending=False, problem=_METADATA_STOPPED)
        if self._transfers is not None:
            self._transfers.restart_idle(item.info_hash)
        logger.info("A resume of a selective transfer waits for its verified file selection")
        return replace(item, state=AcquisitionState.ACCEPTED, action_pending=False, problem=None)

    def _settled_stop(self, item: AcquisitionConfirmation) -> AcquisitionConfirmation:
        """Settle a stop the client already shows done, keeping the pause ownership of one we sent ourselves."""
        self._action_attempts.pop(item.info_hash, None)
        if item.action_sent:
            return replace(item, action_pending=False, problem=None)
        return replace(item, requested_action=None, action_pending=False)

    def _refused_action(
        self, item: AcquisitionConfirmation, problem: AniShiftError | OSError | ValueError
    ) -> AcquisitionConfirmation:
        """Hold a refused action in flight for a bounded number of attempts, then report it instead of a done pause."""
        recorded: tuple[str, int] = self._action_attempts.get(item.info_hash, ("", 0))
        attempts: int = recorded[1] + 1 if recorded[0] == item.action_id else 1
        self._action_attempts[item.info_hash] = (str(item.action_id), attempts)
        reason: str | None = sanitize_event_message(str(problem))
        if attempts < _ACTION_ATTEMPTS:
            logger.warning(
                "A transfer action was refused",
                action=str(item.requested_action),
                attempt=attempts,
                attempts=_ACTION_ATTEMPTS,
                error_class=type(problem).__name__,
            )
            return replace(item, problem=reason)
        logger.error(
            "A transfer action stayed unperformed",
            action=str(item.requested_action),
            attempts=attempts,
            error_class=type(problem).__name__,
        )
        return replace(item, action_pending=False, problem=reason)

    def _record_sent(self, item: AcquisitionConfirmation) -> _ActionRecord:
        """Persist on the owner thread that this action is being handed to the client, so a crash cannot lose it."""
        if not self._serving:
            return self._mark_sent(item)
        return self._on_owner(lambda: self._mark_sent(item))

    def _mark_sent(self, item: AcquisitionConfirmation) -> _ActionRecord:
        if item.selective and item.requested_action == "resume" and not self._may_start_content(item):
            return _ActionRecord.SUPERSEDED
        current: AcquisitionConfirmation | None = next(
            (
                row
                for row in self._state.acquisitions
                if row.operation_id == item.operation_id and row.action_id == item.action_id
            ),
            None,
        )
        if current is None:
            logger.info("A superseded transfer action was dropped", action=str(item.requested_action))
            return _ActionRecord.SUPERSEDED
        if current.action_sent:
            return _ActionRecord.SENT
        acquisitions: tuple[AcquisitionConfirmation, ...] = tuple(
            replace(row, action_sent=True) if row is current else row for row in self._state.acquisitions
        )
        if self._save(replace(self._state, acquisitions=acquisitions)):
            return _ActionRecord.SENT
        return _ActionRecord.UNSAVED

    def _accept_local_command(self, request: ControlRequest, outcome: CommandOutcome) -> ControlResponse:
        receipt: CommandReceipt = CommandReceipt(request.command_id, self._now(), outcome, pending=request.kind)
        if not self._save(record_command(self._state, receipt)) or not self._finish_pending_commands():
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED)
        return ControlResponse.succeeded(dict(outcome))

    def _finish_pending_commands(self) -> bool:
        for receipt in self._state.command_receipts:
            if receipt.pending is not None and not self._finish_local_command(receipt):
                return False
        return True

    def _finish_local_command(self, receipt: CommandReceipt) -> bool:
        candidate: WatchState = self._state
        try:
            if receipt.pending == "cancel":
                run_id: str = str(receipt.outcome["run_id"])
                self._service.cancel(run_id)
                candidate = replace(
                    candidate,
                    requests=tuple(
                        replace(item, state=RequestState.CANCELLED, problem=None)
                        if item.request_id == run_id
                        and (item.state in _ACTIVE_STATES or planned_retry(item) is not None)
                        else item
                        for item in candidate.requests
                    ),
                )
        except (AniShiftError, OSError) as problem:
            logger.warning("An accepted local command remains pending", error_class=type(problem).__name__)
            return False
        candidate = replace(
            candidate,
            command_receipts=tuple(
                replace(item, pending=None) if item.command_id == receipt.command_id else item
                for item in candidate.command_receipts
            ),
        )
        saved: bool = self._save(candidate)
        if saved:
            self._publish_state()
        return saved

    # ── Persistence and events ────────────────────────────────────────────────

    def _commit(
        self,
        request: ControlRequest,
        candidate: WatchState,
        outcome: CommandOutcome,
    ) -> ControlResponse | None:
        if request.kind not in _MUTATING_KINDS:
            self._state = candidate
            return None
        receipt = CommandReceipt(command_id=request.command_id, accepted_at=self._now(), outcome=outcome)
        if not self._save(record_command(candidate, receipt)):
            return ControlResponse.refused(ControlErrorCode.INTERNAL, _STATE_NOT_SAVED)
        return None

    def _save(self, candidate: WatchState) -> bool:
        with self._previews_lock:
            kept: frozenset[str] = frozenset(
                {*self._deletion_retries, *self._deleting, *self._restoring, *self._adopted_deletions}
            )
        candidate = retain_deletions(candidate, self._instance_id, kept)
        requested: tuple[AcquisitionConfirmation, ...] = candidate.acquisitions
        finished: tuple[SubscriptionRecord, ...]
        candidate, finished = self._settled_targets(candidate)
        if not candidate.policy.auto_enabled:
            candidate = self._pause_ownership(candidate)
        stops: dict[NotificationKey, tuple[EpisodeAssignment, str]] = self._stop_notices(candidate)
        if stops:
            candidate = replace(candidate, notified=candidate.notified | stops.keys())
        acted: bool = candidate.acquisitions != requested
        try:
            self._store.save(candidate)
        except (AniShiftError, OSError) as problem:
            logger.warning("The automation state could not be saved", error_class=type(problem).__name__)
            return False
        previous: WatchState = self._state
        self._state = candidate
        if candidate.subscriptions != previous.subscriptions:
            self._subscriptions_revision += 1
        self._record_history(previous)
        self._observe_subscriptions(previous, finished)
        for assignment, reason in stops.values():
            self._notify_stop(assignment, reason)
        if acted:
            self._schedule_transfers()
        self._schedule_work_retries()
        return True

    def _history_material(self, group_id: str) -> str:
        return next((item.set_id for item in self._state.ready_groups if item.group_id == group_id), group_id)

    def _record_history(self, previous: WatchState, *, recovering: bool = False) -> None:
        try:
            self._append_history(previous, recovering=recovering)
        except AniShiftError, OSError, ValueError, TypeError:
            logger.warning("Operational history observation failed")

    def _append_history(self, previous: WatchState, *, recovering: bool) -> None:
        old_requests: dict[str, ProcessingRequest] = {item.request_id: item for item in previous.requests}
        for request in self._state.requests:
            old: ProcessingRequest | None = old_requests.get(request.request_id)
            if old != request:
                self._record_request_history(request, old, recovering=recovering)
        old_acquisitions: dict[str, AcquisitionConfirmation] = {
            item.operation_id: item for item in previous.acquisitions
        }
        for acquisition in self._state.acquisitions:
            before: AcquisitionConfirmation | None = old_acquisitions.get(acquisition.operation_id)
            if before is None or before.state is not acquisition.state:
                self._record_acquisition_history(acquisition, before)
        for operation in self._state.pending_deletions:
            if not recovering or not operation.outcomes:
                continue
            self._record_deletion_history(operation, recovering=True)

    def _record_request_history(
        self, request: ProcessingRequest, old: ProcessingRequest | None, *, recovering: bool
    ) -> None:
        admitted: bool = old is None or (old.generation, old.attempts) != (request.generation, request.attempts)
        finished: bool = request.state not in {RequestState.ACCEPTED, RequestState.RUNNING}
        if not admitted and (not finished or (old is not None and old.state is request.state)):
            return
        succeeded: frozenset[str] = self._succeeded_groups(request) if finished else frozenset()
        for group_id in request.group_ids:
            material_id: str = self._history_material(group_id)
            name: str = self._processing_name(request, group_id)
            if admitted:
                kind: HistoryKind = HistoryKind.REGENERATION if request.rebuild is not None else HistoryKind.ORDER
                self._history.append(
                    HistoryEvent.create(
                        material_id,
                        request.request_id,
                        request.accepted_at,
                        kind,
                        name,
                        generation=request.generation,
                        attempt=request.attempts,
                    ),
                    self._clock(),
                )
            if not finished:
                continue
            kind = (
                HistoryKind.SUCCESS
                if group_id in succeeded
                else (
                    HistoryKind.INTERRUPTED
                    if request.state in {RequestState.CANCELLED, RequestState.PAUSED}
                    else HistoryKind.ERROR
                )
            )
            self._history.append(
                HistoryEvent.create(
                    material_id,
                    request.request_id,
                    request.accepted_at if recovering else self._now(),
                    kind,
                    name,
                    generation=request.generation,
                    attempt=request.attempts,
                    outcome=request.state.value,
                    recovered_from_admission=recovering,
                ),
                self._clock(),
            )

    def _record_acquisition_history(
        self, item: AcquisitionConfirmation, previous: AcquisitionConfirmation | None
    ) -> None:
        name: str = item.release_title or next((Path(path).name for path in item.required_files), item.info_hash)
        if previous is None:
            self._history.append(
                HistoryEvent.create(
                    item.operation_id,
                    item.operation_id,
                    item.updated_at,
                    HistoryKind.ORDER,
                    name,
                ),
                self._clock(),
            )
        if item.state is AcquisitionState.COMPLETE:
            self._history.append(
                HistoryEvent.create(
                    item.operation_id,
                    item.operation_id,
                    item.updated_at,
                    HistoryKind.DOWNLOAD,
                    name,
                ),
                self._clock(),
            )

    def _record_deletion_history(self, operation: PendingDeletion, *, recovering: bool = False) -> None:
        group: ReadyGroup | None = next(
            (item for item in self._state.ready_groups if item.set_id == operation.set_id), None
        )
        complete: bool = len(operation.recycled) == len(operation.files)
        attempt: int = sum(
            receipt.outcome.get("operation_id") == operation.operation_id for receipt in self._state.command_receipts
        )
        self._history.append(
            HistoryEvent.create(
                operation.set_id,
                operation.operation_id,
                operation.requested_at if recovering else self._now(),
                HistoryKind.DELETE,
                group.stem if group is not None else Path(operation.files[0][0]).name,
                attempt=max(attempt, 1),
                outcome="complete" if complete else "incomplete",
                recovered_from_admission=recovering,
            ),
            self._clock(),
        )

    def _history_action(self, request: ControlRequest, inventory: tuple[SourceGroup, ...]) -> ControlResponse:
        identifier: str | None = _text(request.payload, "material_id")
        if identifier is None:
            return _invalid("Select one material")
        return self._retry_proposal(identifier, inventory)

    def _retry_proposal(self, identifier: str, inventory: tuple[SourceGroup, ...]) -> ControlResponse:
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        group_id: str = next(
            (item.group_id for item in self._state.ready_groups if item.set_id == identifier), identifier
        )
        current: ProcessingRequest | None = next(
            (item for item in reversed(self._state.requests) if group_id in item.group_ids), None
        )
        group: SourceGroup | None = next((item for item in inventory if item.group_id == group_id), None)
        if current is not None and current.request_id in self._service.active_run_ids():
            return _refuse(RefusalReason.GROUP_PROCESSING)
        conflict: ControlResponse | None = self._conflict(
            (identifier, group_id),
            "",
            excluding=None if current is None else current.request_id,
        )
        if conflict is not None:
            return conflict
        if current is not None and self._resumable_run(current) is _Resumability.RESUMABLE:
            return ControlResponse.succeeded(
                encode_view(
                    RetryProposal(
                        identifier,
                        "resume",
                        current.group_ids,
                        current.intents,
                        current.request_id,
                    )
                )
            )
        if group is not None and self._local_primary(group):
            intents: tuple[GroupIntent, ...] = (
                ()
                if current is None
                else tuple(replace(item, mode=RunMode.MANUAL) for item in current.intents if item.group_id == group_id)
            )
            return ControlResponse.succeeded(encode_view(RetryProposal(identifier, "manual", (group_id,), intents)))
        return self._missing_source_retry(identifier, group_id)

    def _missing_source_retry(self, identifier: str, group_id: str) -> ControlResponse:
        acquisition: AcquisitionConfirmation | None = next(
            (
                item
                for item in reversed(self._state.acquisitions)
                if item.operation_id == identifier or group_id in self._acquisition_groups(item)
            ),
            None,
        )
        if acquisition is None:
            return self._retry_refusal("retry_source_missing")
        if acquisition.subscription_id is not None:
            return self._retry_refusal("legacy_subscription_retry")
        if acquisition.nyaa_release_id is None:
            return self._retry_refusal("retry_reference_missing")
        return ControlResponse.succeeded(
            encode_view(
                RetryProposal(
                    identifier,
                    "reacquire",
                    operation_id=acquisition.operation_id,
                )
            )
        )

    def _local_primary(self, group: SourceGroup) -> bool:
        target: WorkflowTarget | None = self._recorded_targets().get(group.group_id, group.route.target)
        route: WorkflowRoute = replace(group.route, target=target)
        return any(
            artifact.path is not None
            and artifact.lifetime is ArtifactLifetime.SOURCE
            and (candidate := classify_artifact(artifact.path, route)) is not None
            and candidate.is_primary
            and artifact.path.is_file()
            for artifact in group.artifacts
        )

    @staticmethod
    def _retry_refusal(reason: str) -> ControlResponse:
        return ControlResponse.refused(ControlErrorCode.REFUSED, reason, reason)

    def _reacquire_command(self, request: ControlRequest) -> ControlResponse:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None:
            return self._retry_refusal("retry_reference_missing")
        inventory: tuple[SourceGroup, ...] = self._service.library_inventory()
        accepted: tuple[AcquisitionConfirmation | None, ControlResponse] = self._on_owner(
            lambda: self._accept_reacquire(request, inventory)
        )
        item, response = accepted
        if item is None:
            return response
        try:
            with acquisition.requests("user_download"):
                acquisition.reacquire(
                    cast("int", item.nyaa_release_id), cast("str", item.release_title), item.info_hash, item.episode
                )
                self._confirm_download(acquisition, frozenset({item.info_hash.casefold()}))
        finally:
            self._on_owner(lambda: self._reconcile_acquisitions(frozenset()))
        return response

    def _accept_reacquire(
        self, request: ControlRequest, inventory: tuple[SourceGroup, ...]
    ) -> tuple[AcquisitionConfirmation | None, ControlResponse]:
        receipt: CommandReceipt | None = self._receipt(request)
        if receipt is not None:
            return None, ControlResponse.succeeded(dict(receipt.outcome))
        identifier: str | None = _text(request.payload, "operation_id")
        previous: AcquisitionConfirmation | None = next(
            (item for item in self._state.acquisitions if item.operation_id == identifier), None
        )
        if previous is None:
            return None, self._retry_refusal("retry_reference_missing")
        refusal: ControlResponse | None = self._reacquire_refusal(previous, inventory)
        if refusal is not None:
            return None, refusal
        item: AcquisitionConfirmation = replace(
            previous,
            operation_id=f"repeat-{request.command_id}",
            directory="",
            required_files=(),
            complete_files=(),
            file_layout=(),
            content_started=False,
            state=AcquisitionState.PENDING_SEND,
            origin=RequestOrigin.USER,
            requested_action=None,
            action_id=None,
            action_pending=False,
            action_sent=False,
            problem=None,
            updated_at=self._now(),
            repeat_id=request.command_id,
            previous_operation_id=previous.operation_id,
        )
        outcome: CommandOutcome = {"operation_id": item.operation_id}
        refusal = self._commit(
            request,
            replace(
                self._state,
                acquisitions=(*self._state.acquisitions, item),
            ),
            outcome,
        )
        return (None, refusal) if refusal is not None else (item, ControlResponse.succeeded(dict(outcome)))

    def _reacquire_refusal(  # noqa: PLR0911 - explicit refusal reasons preserve admission evidence
        self, previous: AcquisitionConfirmation, inventory: tuple[SourceGroup, ...]
    ) -> ControlResponse | None:
        if self._shutting_down:
            return _refuse(RefusalReason.SHUTTING_DOWN)
        if self._protected_acquisition(previous):
            return self._library_refusal("library_deleting")
        if previous.subscription_id is not None:
            return self._retry_refusal("legacy_subscription_retry")
        if previous.nyaa_release_id is None:
            return self._retry_refusal("retry_reference_missing")
        groups: set[str] = set(self._acquisition_groups(previous))
        if self._subscription_source_present(previous) or any(
            group.group_id in groups and self._local_primary(group) for group in inventory
        ):
            return self._retry_refusal("retry_source_available")
        conflict: ControlResponse | None = self._conflict(tuple(groups), "")
        if conflict is not None:
            return conflict
        if any(
            item.info_hash == previous.info_hash
            and item.state not in {AcquisitionState.COMPLETE, AcquisitionState.FAILED}
            for item in self._state.acquisitions
        ):
            return self._retry_refusal("retry_acquisition_pending")
        return None

    def _receipt(self, request: ControlRequest) -> CommandReceipt | None:
        if request.kind not in _MUTATING_KINDS:
            return None
        return next((item for item in self._state.command_receipts if item.command_id == request.command_id), None)

    def _publish_event(self, event: RunEvent) -> None:
        with self._progress_lock:
            events: dict[tuple[str, str | None, str | None], RunEvent] | None = self._run_events.get(event.run_id)
            if events is not None:
                events[event.kind.value, event.group_id, event.task_id] = event
            if event.state is TaskState.FAILED and event.task_id is not None and event.error_code is not None:
                self._failure_codes.setdefault(event.run_id, {})[event.task_id] = event.error_code
        if event.kind is RunEventKind.GROUP_FINISHED:
            self._queue.put(lambda: self._notify_group(event))
        self._publish(
            {
                "event": "run_event",
                "payload": {
                    "run_id": event.run_id,
                    "sequence": event.sequence,
                    "kind": event.kind.value,
                    "group_id": event.group_id,
                    "task_id": event.task_id,
                    "state": event.state.value if event.state is not None else None,
                    "progress_percent": event.progress_percent,
                    "message": event.message,
                },
            },
            terminal=event.state in TERMINAL_TASK_STATES,
        )

    def _publish_state(self) -> None:
        self._request_recognition()
        self._request_series()
        self._request_covers()
        self._prune_covers()
        if self._mal_list is not None:
            self._mal_list.follow(local_entries(self._state, self._series))
        self._publish({"event": "state_changed", "payload": self._status()}, terminal=False)

    def _project_ready(self, groups: tuple[SourceGroup, ...]) -> None:
        self._ready_groups = groups
        self._ready_library = project_library(self._state, self._service.workspace_root, groups)

    def _named(self, sets: tuple[LibrarySet, ...]) -> tuple[LibrarySet, ...]:
        return name_series(sets, self._state, self._series, self._recognized)

    def _request_recognition(self) -> None:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None or self._shutting_down or self._recognizing or self._recognition_retry_at is not None:
            return
        titles: dict[tuple[str, int], tuple[str, int | None]] = hand_titles(self._ready_library, self._state)
        wanted: dict[tuple[str, int], tuple[str, int | None]] = {
            key: title for key, title in titles.items() if key not in self._recognition_requested
        }
        if not wanted:
            return
        self._recognition_requested.update(wanted)
        self._recognizing += 1
        threading.Thread(
            target=self._read_recognition, args=(acquisition, wanted), name=_RECOGNITION_THREAD, daemon=True
        ).start()

    def _poll_recognition(self) -> None:
        if self._recognition_retry_at is None or time.monotonic() < self._recognition_retry_at:
            return
        self._recognition_retry_at = None
        self._request_recognition()

    def _read_recognition(
        self, acquisition: AcquisitionService, wanted: dict[tuple[str, int], tuple[str, int | None]]
    ) -> None:
        found: dict[tuple[str, int], int | None] = {}
        failures: dict[str, int] = {}
        try:
            with acquisition.episode_requests():
                candidates: dict[str, tuple[TitleCandidate, ...]] | None = self._search_hand_titles(
                    acquisition, tuple(title for title, _highest in wanted.values()), failures
                )
            if candidates is not None:
                found = {
                    key: recognize(candidates[title], key[0], key[1], highest)
                    for key, (title, highest) in wanted.items()
                    if title in candidates
                }
        finally:
            logger.info(
                "Hand-added Library titles searched",
                provider="anilist",
                requested=len(wanted),
                searched=len(found),
                recognized=sum(value is not None for value in found.values()),
                failed=sum(failures.values()),
                error_classes=sorted(failures),
            )
            self._queue.put(lambda: self._record_recognition(tuple(wanted), found))

    def _search_hand_titles(
        self, acquisition: AcquisitionService, texts: tuple[str, ...], failures: dict[str, int]
    ) -> dict[str, tuple[TitleCandidate, ...]] | None:
        for _attempt in range(_RECOGNITION_ATTEMPTS):
            if not self._anilist_free(acquisition):
                return None
            try:
                return acquisition.find_many_titles(texts)
            except (AniShiftError, OSError, ValueError) as error:
                failures[type(error).__name__] = failures.get(type(error).__name__, 0) + 1
                if not _cooling(acquisition):
                    return None
        return None

    def _anilist_free(self, acquisition: AcquisitionService) -> bool:
        waited: bool = False
        while _cooling(acquisition):
            if not waited:
                logger.info("Hand-added Library search waits for the AniList cooldown", provider="anilist")
                waited = True
            if self._stopping.wait(_RECOGNITION_COOLDOWN_POLL_S):
                return False
        return not self._shutting_down

    def _record_recognition(
        self, wanted: tuple[tuple[str, int], ...], found: dict[tuple[str, int], int | None]
    ) -> None:
        self._recognizing -= 1
        self._recognition_requested -= set(wanted) - found.keys()
        self._recognition_retry_at = time.monotonic() + self._recognition_retry_s
        if not found:
            return
        self._recognized.update(found)
        try:
            save_recognized(self._store.recognition_path(), self._recognized)
        except OSError as problem:
            logger.warning("The hand-added Library title cache was not saved", error_class=type(problem).__name__)
        if any(value is not None for value in found.values()):
            self._publish_state()

    def _known_entries(self) -> frozenset[int]:
        return library_entries(self._state) | {value for value in self._recognized.values() if value is not None}

    def _cover_entries(self) -> frozenset[int]:
        """Return the entries of panel rows: Library sets shown or restorable, processing, subscriptions, search."""
        restorable: frozenset[str] = frozenset(item.set_id for item in restorable_deletions(self._state))
        library: set[int] = {
            item.anilist_id
            for item in self._named(self._ready_library)
            if item.anilist_id is not None and (_shown(item) or item.set_id in restorable)
        }
        processing: set[int] = {
            entry for row in self._processing_materials() if isinstance(entry := row.get("anilist_id"), int)
        }
        followed: set[int] = {item.anilist_id for item in self._state.subscriptions if item.anilist_id is not None}
        return frozenset(library | processing | followed | self._cover_urls.keys())

    def _request_covers(self, *, listing: bool = False) -> None:
        acquisition: AcquisitionService | None = self._service.acquisition
        directory: Path | None = self._cover_directory
        if acquisition is None or directory is None or self._shutting_down:
            return
        wanted: frozenset[int] = self._cover_entries() - self._covers - self._covers_requested
        if not wanted and not listing:
            return
        self._covers_requested.update(wanted)
        self._active_io += 1
        known: dict[int, str] = {item: self._cover_urls[item] for item in wanted if item in self._cover_urls}
        self._pool.submit(self._read_covers, acquisition, directory, tuple(sorted(wanted)), known)

    def _read_covers(
        self, acquisition: AcquisitionService, directory: Path, anilist_ids: tuple[int, ...], known: dict[int, str]
    ) -> None:
        stored: set[int] = set()
        failures: dict[str, int] = {}
        skipped: int = 0
        try:
            cached: frozenset[int] = acquisition.stored_covers(directory)
            stored |= cached & set(anilist_ids)
            self._queue.put(lambda: self._add_covers(cached))
            missing: list[int] = [anilist_id for anilist_id in anilist_ids if anilist_id not in stored]
            urls: dict[int, str] = {item: known[item] for item in missing if item in known}
            unknown: list[int] = [item for item in missing if item not in urls]
            if unknown and not self._shutting_down:
                with acquisition.episode_requests():
                    urls |= acquisition.cover_urls(unknown)
            for anilist_id in missing:
                if self._shutting_down:
                    break
                url: str | None = urls.get(anilist_id)
                skipped += url is None
                if url is not None and self._save_cover(acquisition, directory, anilist_id, url, failures):
                    stored.add(anilist_id)
        except (AniShiftError, OSError, ValueError) as error:
            failures[type(error).__name__] = failures.get(type(error).__name__, 0) + 1
        finally:
            logger.info(
                "Library covers read",
                provider="anilist",
                requested=len(anilist_ids),
                stored=len(stored),
                skipped=skipped,
                failed=sum(failures.values()),
                error_classes=sorted(failures),
            )
            self._queue.put(lambda: self._record_covers(stored))

    @staticmethod
    def _save_cover(
        acquisition: AcquisitionService, directory: Path, anilist_id: int, url: str, failures: dict[str, int]
    ) -> bool:
        try:
            acquisition.save_cover(anilist_id, url, directory)
        except (AniShiftError, OSError, ValueError) as error:
            failures[type(error).__name__] = failures.get(type(error).__name__, 0) + 1
            return False
        return True

    def _record_covers(self, stored: set[int]) -> None:
        self._active_io -= 1
        self._add_covers(frozenset(stored))

    def _add_covers(self, stored: frozenset[int]) -> None:
        shown: frozenset[int] = stored if self._library is None else stored & self._cover_entries()
        if shown != stored:
            self._covers_pruned = False
            self._prune_covers()
        if shown - self._covers:
            self._covers |= shown
            self._publish_state()

    def _prune_covers(self) -> None:
        acquisition: AcquisitionService | None = self._service.acquisition
        directory: Path | None = self._cover_directory
        if acquisition is None or directory is None or self._shutting_down or self._pruning_covers:
            return
        if self._library is None:
            return
        entries: frozenset[int] = self._cover_entries()
        if self._covers_pruned and self._covers <= entries:
            return
        self._pruning_covers = True
        self._active_io += 1
        stale: frozenset[int] = frozenset(self._covers - entries)
        self._pool.submit(self._remove_covers, acquisition, directory, entries, stale)

    def _remove_covers(
        self, acquisition: AcquisitionService, directory: Path, entries: frozenset[int], stale: frozenset[int]
    ) -> None:
        removed: frozenset[int] = frozenset()
        failed: int = 0
        try:
            removed, failed = acquisition.prune_covers(directory, entries)
        except OSError as error:
            failed = 1
            logger.warning("Library covers were not pruned", error_class=type(error).__name__)
        finally:
            logger.info("Library covers pruned", kept=len(entries), removed=len(removed), failed=failed)
            self._queue.put(lambda: self._record_pruned(entries, stale, removed, failed))

    def _record_pruned(
        self, entries: frozenset[int], stale: frozenset[int], removed: frozenset[int], failed: int
    ) -> None:
        self._active_io -= 1
        self._pruning_covers = False
        self._covers_pruned = not failed
        gone: frozenset[int] = removed if failed else removed | stale
        self._covers_requested -= gone
        if removed or gone & self._covers:
            self._covers -= gone
            self._publish_state()
        elif not failed and self._cover_entries() != entries:
            self._prune_covers()

    def _poll_series(self) -> None:
        if self._series_retry_at is None or time.monotonic() < self._series_retry_at:
            return
        self._series_retry_at = None
        self._request_series(self._catalog_outage.series & self._known_entries())

    def _request_series(self, again: frozenset[int] = frozenset()) -> None:
        acquisition: AcquisitionService | None = self._service.acquisition
        if acquisition is None or self._shutting_down:
            return
        wanted: frozenset[int] = again | (self._known_entries() - self._series.keys() - self._series_requested)
        if not wanted:
            return
        self._series_requested.update(wanted)
        self._active_io += 1
        self._pool.submit(self._read_series, acquisition, tuple(sorted(wanted)))

    def _read_series(self, acquisition: AcquisitionService, anilist_ids: tuple[int, ...]) -> None:
        found: dict[int, LibrarySeries] = {}
        graph: LibraryGraph | None = None
        try:
            with acquisition.episode_requests():
                graph = acquisition.library_graph(anilist_ids)
            found = library_series(graph, anilist_ids)
        except (AniShiftError, OSError, ValueError) as error:
            logger.warning(
                "Library series unavailable",
                provider="anilist",
                entries=len(anilist_ids),
                error_class=type(error).__name__,
            )
        finally:
            self._queue.put(lambda: self._record_series(anilist_ids, graph, found))

    def _record_series(
        self, anilist_ids: tuple[int, ...], graph: LibraryGraph | None, found: dict[int, LibrarySeries]
    ) -> None:
        self._active_io -= 1
        self._catalog_outage.record_series(anilist_ids, graph)
        if self._catalog_outage.series and self._series_retry_at is None:
            self._series_retry_at = time.monotonic() + RECHECK_AFTER.total_seconds()
        self._series.update(found)
        if found:
            self._publish_state()

    def _progress_views(self) -> list[dict[str, object]]:
        with self._progress_lock:
            active: set[str] = {item.request_id for item in self._state.requests if item.state in _ACTIVE_STATES}
            finished: list[str] = [run_id for run_id in self._run_views if run_id not in active]
            for run_id in finished[:-_FINISHED_PROGRESS_LIMIT]:
                self._run_views.pop(run_id, None)
                self._run_events.pop(run_id, None)
            return [
                {"run_id": run_id, "preview_id": view.preview.preview_id} for run_id, view in self._run_views.items()
            ]

    def _notify_group(self, event: RunEvent) -> None:
        if event.state is TaskState.SUCCEEDED:
            return
        request: ProcessingRequest | None = next(
            (item for item in self._state.requests if item.request_id == event.run_id),
            None,
        )
        if request is None or event.group_id is None or event.state is None:
            return
        if event.state is TaskState.FAILED and self._temporary_failure(event.run_id) is not None:
            return
        self._notify_failure(request, (event.group_id,), event.state)

    def _notify_failure(
        self, request: ProcessingRequest, group_ids: Sequence[str], state: TaskState, *, cause: str | None = None
    ) -> bool:
        """Record *request* and tell the owner once per attempt about each named group, answering whether it saved."""
        keys: dict[str, NotificationKey] = {
            group_id: (group_id, f"{request.request_id}:{request.generation}", str(state)) for group_id in group_ids
        }
        fresh: tuple[str, ...] = tuple(group_id for group_id, key in keys.items() if key not in self._state.notified)
        recorded: bool = request in self._state.requests
        if not fresh and recorded:
            return True
        notified: frozenset[NotificationKey] = self._state.notified | {keys[group_id] for group_id in fresh}
        candidate: WatchState = self._state if recorded else record_request(self._state, request)
        if not self._save(replace(candidate, notified=notified)):
            return False
        for group_id in fresh:
            name: str = self._processing_name(request, group_id)
            message: str = name if cause is None else f"{name}: {cause}"
            self._publish_notification(_ATTENTION_TITLE, sanitize_event_message(message) or "Materiał", None)
        return True

    def _stop_notices(self, candidate: WatchState) -> dict[NotificationKey, tuple[EpisodeAssignment, str]]:
        """Return the episodes *candidate* newly stops for a reason no subscription target reports."""
        known: dict[str, AcquisitionConfirmation] = {item.operation_id: item for item in self._state.acquisitions}
        found: dict[NotificationKey, tuple[EpisodeAssignment, str]] = {}
        for item in candidate.acquisitions:
            before: AcquisitionConfirmation | None = known.get(item.operation_id)
            if before is None or before is item:
                continue
            stopped: frozenset[str] = frozenset(
                row.admission_id for row in before.active_assignments if _stop_reason(before, row) is not None
            )
            for row in item.active_assignments:
                reason: str | None = _stop_reason(item, row)
                key: NotificationKey = (row.admission_id, reason or "", item.action_id or "")
                if reason is not None and row.admission_id not in stopped and key not in candidate.notified:
                    found[key] = (row, reason)
        return found

    def _notify_stop(self, assignment: EpisodeAssignment, reason: str) -> None:
        logger.warning(
            "An episode download stopped",
            anilist_id=assignment.choice.anilist_id,
            number=assignment.choice.number,
            reason=reason,
        )
        message: str = f"{self._episode_label(assignment)}: {notice_text(TargetNotice(reason))}"
        self._publish_notification(_ATTENTION_TITLE, sanitize_event_message(message) or "Materiał", None)

    def _episode_label(self, assignment: EpisodeAssignment) -> str:
        choice: EpisodeChoice = assignment.choice
        title: str | None = (
            self._followed_title(assignment)
            or episode_entry(ordered_episode(choice), self._series, None, choice.reference.release).entry_title
        )
        if title:
            return f"{title} E{choice.number}"
        return Path(choice.reference.file_name or "").stem or choice.reference.release or "Materiał"

    def _notify_ready_results(self, group_ids: Sequence[str], request_id: str | None = None) -> None:
        recorded: set[str] = {item.group_id for item in self._state.ready_groups}
        paths: tuple[Path, ...] = tuple(
            self._service.workspace_root / item.path
            for item in self._state.products
            if item.group_id in group_ids
            and item.group_id not in recorded
            and Path(item.path).parts[0].casefold() == READY_DIRECTORY
        )
        if paths:
            self._active_io += 1
            self._pool.submit(self._refresh_notification_inventory, tuple(group_ids), request_id, paths)
            return
        self._offer_ready_results(group_ids, request_id)

    def _refresh_notification_inventory(
        self, group_ids: tuple[str, ...], request_id: str | None, paths: tuple[Path, ...]
    ) -> None:
        groups: tuple[SourceGroup, ...] | None = None
        try:
            groups = self._service.library_inventory(paths)
        except AniShiftError, OSError:
            logger.warning("The notification result inventory is unavailable")
        finally:
            self._queue.put(lambda: self._record_notification_inventory(groups, group_ids, request_id))

    def _record_notification_inventory(
        self, groups: tuple[SourceGroup, ...] | None, group_ids: tuple[str, ...], request_id: str | None
    ) -> None:
        self._active_io -= 1
        if groups is None:
            return
        self._project_ready(groups)
        self._offer_ready_results(group_ids, request_id)

    def _offer_ready_results(self, group_ids: Sequence[str], request_id: str | None) -> None:
        for record in self._notification_sets(group_ids):
            if record.main_result is None or not record.available:
                continue
            product: ProductConfirmation | None = next(
                (
                    item
                    for item in self._state.products
                    if item.group_id == record.group_id and item.path == record.main_result
                ),
                None,
            )
            request: ProcessingRequest | None = self._notification_request(record, request_id)
            if product is not None and request is not None:
                self._notify_ready_result(record, product, request)

    def _notification_sets(self, group_ids: Sequence[str]) -> tuple[LibrarySet, ...]:
        state: WatchState = replace(
            self._state, ready_groups=tuple(item for item in self._state.ready_groups if item.group_id in group_ids)
        )
        recorded: set[str] = {item.group_id for item in state.ready_groups}
        legacy: tuple[LibrarySet, ...] = tuple(
            item for item in self._ready_library if item.group_id in group_ids and item.group_id not in recorded
        )
        return (*project_library(state, self._service.workspace_root, ()), *legacy)

    def _notification_request(self, record: LibrarySet, request_id: str | None) -> ProcessingRequest | None:
        products: set[str] = {item.path for item in record.files if item.role == "product"}
        attempts: set[tuple[str, int]] = {
            (item.request_id, item.generation)
            for item in self._state.products
            if item.group_id == record.group_id and item.path in products
        }
        return next(
            (
                item
                for item in reversed(self._state.requests)
                if (request_id is None or item.request_id == request_id)
                and (item.request_id, item.generation) in attempts
                and {record.group_id, record.set_id}.intersection(item.group_ids)
            ),
            None,
        )

    def _notify_ready_result(
        self, record: LibrarySet, product: ProductConfirmation, request: ProcessingRequest
    ) -> None:
        if request.state in _ACTIVE_STATES:
            return
        key: tuple[str, str, str] = (
            record.group_id,
            f"{request.request_id}:{request.generation}",
            str(TaskState.SUCCEEDED),
        )
        if key in self._state.notified or not self._notification_succeeded(request, record):
            return
        identity: LibraryFileIdentity | None = next(
            (item.identity for item in record.files if item.path == record.main_result), None
        )
        if (
            identity is None
            or (identity.size, identity.modified_ns) != (product.size, product.modified_ns)
            or file_identity(self._service.workspace_root, product.path) != identity
        ):
            return
        if not self._save(replace(self._state, notified=self._state.notified | {key})):
            return
        self._publish_notification(
            "Gotowy materiał",
            sanitize_event_message(record.name) or "Materiał",
            _NotificationTarget(record.set_id, product, identity, (request.request_id, request.generation)),
        )

    def _notification_succeeded(self, request: ProcessingRequest, record: LibrarySet) -> bool:
        identifiers: set[str] = {record.set_id, record.group_id}
        result: RunResult | None = self._run_results.get(request.request_id)
        succeeded: bool = (
            any(group.group_id in identifiers and group.status is GroupStatus.SUCCEEDED for group in result.groups)
            if result is not None
            else bool(identifiers.intersection(self._succeeded_groups(request)))
        )
        if not succeeded:
            return False
        with self._progress_lock:
            view: RunProgressSnapshot | None = self._run_views.get(request.request_id)
        if view is not None:
            return any(task.group_id in identifiers for task in view.preview.tasks)
        try:
            journal: RunJournal = RunJournal.load(self._store.run_path(request.request_id))
        except AniShiftError, OSError, ValueError:
            return False
        return any(journal.products(identifier) for identifier in identifiers)

    def _publish_notification(self, title: str, message: str, target: _NotificationTarget | None) -> None:
        identifier: str = token_hex(_ID_BYTES)
        self._notification_targets[identifier] = target
        if len(self._notification_targets) > _NOTIFICATION_LIMIT:
            self._notification_targets.pop(next(iter(self._notification_targets)))
        self._publish(
            {
                "event": "notification",
                "payload": {
                    "title": title,
                    "message": message,
                    "notification_id": identifier,
                },
            },
            terminal=True,
        )

    def _open_notification(self, identifier: str) -> None:
        known: bool = identifier in self._notification_targets
        target: _NotificationTarget | None = self._notification_targets.pop(identifier, None)
        navigation: dict[str, object] = {"tab": "library"}
        self._notification_problem = None
        self._pending_notification_target = None
        if target is not None and self._notification_current(target):
            navigation["set_id"] = target.set_id
            if not self._panels:
                self._pending_notification_target = target
        elif identifier and (not known or target is not None):
            self._notification_problem = _UNAVAILABLE_NOTIFICATION
            navigation["notification_problem"] = self._notification_problem
        self._publish_state()
        self._show_panel(navigation)

    def _notification_current(self, target: _NotificationTarget) -> bool:
        record: LibrarySet | None = next(
            (item for item in self._notification_sets((target.product.group_id,)) if item.set_id == target.set_id), None
        )
        if record is None or not record.available or record.main_result != target.product.path:
            return False
        if target.product not in self._state.products or record.group_id in self._deleting_groups():
            return False
        request: ProcessingRequest | None = self._notification_request(record, None)
        if request is None or (request.request_id, request.generation) != target.attempt:
            return False
        if any(
            item.state in _ACTIVE_STATES and {record.set_id, record.group_id}.intersection(item.group_ids)
            for item in self._state.requests
        ):
            return False
        return file_identity(self._service.workspace_root, target.product.path) == target.identity

    def _publish(self, frame: Mapping[str, object], *, terminal: bool) -> None:
        broadcast: Broadcast | None = self._broadcast
        if broadcast is not None:
            broadcast(frame, terminal)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _blocked(self, group_ids: Sequence[str], client_id: str, *, excluding: str | None = None) -> bool:
        return self._conflict(group_ids, client_id, excluding=excluding) is not None

    def _conflict(
        self, group_ids: Sequence[str], client_id: str, *, excluding: str | None = None, restoring: str | None = None
    ) -> ControlResponse | None:
        if self._deleting_groups(restoring=restoring).intersection(group_ids):
            return self._library_refusal("library_deleting")
        if self._relocating_groups().intersection(group_ids):
            return _refuse(RefusalReason.GROUP_RELOCATING)
        held: Mapping[str, str] = {item.group_id: item.client_id for item in self._state.reservations}
        if any(held.get(group_id, client_id) != client_id for group_id in group_ids):
            return _refuse(RefusalReason.GROUP_RESERVED)
        active: frozenset[str] = frozenset(
            group_id
            for request in self._state.requests
            if request.state in _ACTIVE_STATES and request.request_id != excluding
            for group_id in request.group_ids
        )
        if active.intersection(group_ids):
            return _refuse(RefusalReason.GROUP_PROCESSING)
        return None

    def _deleting_groups(self, *, restoring: str | None = None) -> set[str]:
        protected: set[str] = set(self._deleting.values()) | {
            item.set_id
            for item in self._state.pending_deletions
            if item.restore is not None and item.restore.unsettled and item.operation_id != restoring
        }
        groups: set[str] = {item.group_id for item in self._state.ready_groups if item.set_id in protected}
        groups.update(item.group_id for item in self._ready_library if item.set_id in protected)
        groups.update(group for set_id in protected if (group := unrecorded_group(set_id)) is not None)
        return protected | groups

    def _previewed_fingerprint(self, group_id: str) -> SourceFingerprint:
        with self._previews_lock:
            previews: tuple[_Preview, ...] = tuple(self._previews.values())
        for preview in previews:
            known: SourceFingerprint | None = preview.fingerprints.get(group_id)
            if known is not None:
                return known
        return ()

    def _now(self) -> str:
        return self._clock().astimezone(UTC).isoformat()


class _OwnerSink:
    """Forwards every run event of the resident to the subscribers of the channel."""

    def __init__(self, publish: Callable[[RunEvent], None]) -> None:
        """Bind one publisher shared by every request this resident admitted."""
        self._publish: Callable[[RunEvent], None] = publish

    def emit(self, event: RunEvent) -> None:
        """Publish one event without owning any workflow state."""
        self._publish(event)


def _shown(group: LibrarySet) -> bool:
    """Whether the panel shows *group*: an available set or an unavailable one with a file still on disk."""
    return group.available or any(item.identity is not None for item in group.files)


def _marked(
    state: WatchState,
    request: ProcessingRequest,
    products: frozenset[ProductKind],
    moment: str,
) -> WatchState:
    marked: WatchState = state
    selected: dict[str, frozenset[ProductKind]] = {
        intent.group_id: intent.products.requested_products for intent in request.intents
    }
    for group_id in request.group_ids:
        fingerprint: SourceFingerprint | None = request.fingerprints.get(group_id)
        if fingerprint is None:
            continue
        marked = mark_manual_handled(
            marked,
            ManualHandledMarker(
                group_id=group_id,
                fingerprint=fingerprint,
                products=selected.get(group_id, products),
                request_id=request.request_id,
                recorded_at=moment,
            ),
        )
    return marked


def _episode_choice(
    key: EpisodeKey, candidate: RankedCandidate, target: Mapping[str, object], *, confirmed: bool
) -> EpisodeChoice:
    stream: StreamCandidate = candidate.stream
    return EpisodeChoice(
        key.anilist_id,
        key.number,
        TorrentioReference(stream.info_hash, stream.file_index, stream.file_name, stream.release, stream.trackers),
        target,
        candidate.identity.verdict,
        candidate.identity.reason,
        confirmed,
        choice_traits(candidate.traits),
    )


def _excluded_pair(acquisitions: Sequence[AcquisitionConfirmation], key: EpisodeKey, stream: StreamCandidate) -> bool:
    """Tell whether *stream* is a file already admitted for *key* or covered by a legacy order."""
    info_hash: str = stream.info_hash.casefold()
    for transfer in acquisitions:
        for assignment in transfer.protected_assignments:
            if (assignment.choice.anilist_id, assignment.choice.number) != (key.anilist_id, key.number):
                continue
            if assignment.choice.reference.info_hash == info_hash and _same_file(assignment, stream):
                return True
    return any(
        item.info_hash == info_hash
        and item.legacy_scope is not None
        and item.legacy_scope.covers(key.anilist_id, key.number)
        for item in acquisitions
    )


def _same_file(assignment: EpisodeAssignment, stream: StreamCandidate) -> bool:
    reference: TorrentioReference = assignment.choice.reference
    if assignment.video_path is not None and stream.path is not None:
        return assignment.video_path.replace("\\", "/") == stream.path.replace("\\", "/")
    if not assignment.files:
        return (
            reference.file_name == stream.file_name
            if reference.file_name is not None
            else (reference.release == stream.release)
        )
    return any(
        path.replace("\\", "/") == stream.path.replace("\\", "/")
        if stream.path is not None
        else Path(path).name == stream.file_name
        for _index, path, _size in assignment.files
    )


def _episode_command_signature(request: ControlRequest) -> str:
    encoded: str = json.dumps(
        {key: value for key, value in request.payload.items() if key != "client_id"},
        sort_keys=True,
    )
    return sha256(encoded.encode("utf-8")).hexdigest()


def _replace_episode_scope(item: AcquisitionConfirmation, previous: str, now: str) -> AcquisitionConfirmation:
    if not any(assignment.admission_id == previous and not assignment.replaced for assignment in item.assignments):
        return item
    assignments: tuple[EpisodeAssignment, ...] = tuple(
        replace(assignment, replaced=True) if assignment.admission_id == previous else assignment
        for assignment in item.assignments
    )
    return replace(item, assignments=assignments, selection_revision=item.selection_revision + 1, updated_at=now)


def _episode_index(state: WatchState, anilist_ids: frozenset[int | None]) -> _EpisodeIndex:
    episodes: dict[tuple[int, int], list[tuple[AcquisitionConfirmation, EpisodeAssignment]]] = {}
    protected: Iterator[tuple[AcquisitionConfirmation, EpisodeAssignment]] = (
        (transfer, assignment) for transfer in state.acquisitions for assignment in transfer.protected_assignments
    )
    for transfer, assignment in protected:
        if assignment.choice.anilist_id in anilist_ids:
            episodes.setdefault((assignment.choice.anilist_id, assignment.choice.number), []).append(
                (transfer, assignment)
            )
    legacy: dict[int, list[LegacyOrder]] = {}
    for order in state.legacy_orders:
        if order.anilist_id in anilist_ids:
            legacy.setdefault(order.anilist_id, []).append(order)
    return _EpisodeIndex(
        episodes={key: tuple(value) for key, value in episodes.items()},
        admissions={
            assignment.admission_id: (transfer, assignment)
            for transfer in state.acquisitions
            for assignment in transfer.assignments
            if assignment.source is AdmissionSource.SUBSCRIPTION
        },
        complete=frozenset(item.operation_id for item in state.acquisitions if item.state is AcquisitionState.COMPLETE),
        legacy={key: tuple(value) for key, value in legacy.items()},
        cancelled=_cancelled_episodes(state, anilist_ids),
    )


def _cancelled_episodes(state: WatchState, anilist_ids: frozenset[int | None]) -> frozenset[tuple[int, int]]:
    """Return the episodes whose newest order the owner cancelled before its files reached the workspace."""
    cancelled: frozenset[str] = cancelled_transfers(state)
    newest: dict[tuple[int, int], tuple[str, bool]] = {}
    for transfer in state.acquisitions if cancelled else ():
        for row in transfer.assignments:
            key: tuple[int, int] = (row.choice.anilist_id, row.choice.number)
            if key[0] in anilist_ids and row.admitted_at >= newest.get(key, ("", False))[0]:
                newest[key] = (row.admitted_at, transfer.operation_id in cancelled and not row.handed_off)
    return frozenset(key for key, (_moment, ended) in newest.items() if ended)


def _removal_batch(request: ControlRequest) -> CommandOutcome:
    batch: str | None = _text(request.payload, DELETION_BATCH)
    return {} if batch is None else {DELETION_BATCH: batch}


def _attempt_fact(found: tuple[AcquisitionConfirmation, EpisodeAssignment] | None, stalled: frozenset[str]) -> str:
    if found is None:
        return "missing"
    transfer, assignment = found
    publication_stop: str | None = (
        None if assignment.publication is None else _PUBLICATION_STOPS.get(assignment.publication.problem or "")
    )
    checks: tuple[tuple[bool, str], ...] = (
        (assignment.handed_off, ATTEMPT_SATISFIED),
        (assignment.replaced, "replaced"),
        (assignment.rejected, "rejected"),
        (assignment.stopped is not None, assignment.stopped or ""),
        (publication_stop is not None, publication_stop or ""),
        (
            transfer.state is AcquisitionState.FAILED,
            _NEVER_RECEIVED if transfer.problem == _SEND_UNCONFIRMED else "failed",
        ),
        (transfer.info_hash in stalled, "stalled"),
    )
    return next((reason for hit, reason in checks if hit), _DEAD_PROBLEMS.get(transfer.problem or "", ATTEMPT_ACTIVE))


def _stop_reason(transfer: AcquisitionConfirmation, assignment: EpisodeAssignment) -> str | None:
    """Return why an ordered episode stands still when no subscription target closes and reports it."""
    if transfer.action_pending:
        return None
    waiting: str | None = (
        None if assignment.publication is None else _PUBLICATION_WAITS.get(assignment.publication.problem or "")
    )
    if waiting is not None:
        return waiting
    fact: str = _attempt_fact((transfer, assignment), frozenset())
    if fact == ATTEMPT_ACTIVE:
        return None if transfer.problem is None else "failed"
    if fact in {ATTEMPT_SATISFIED, _REPLACED} or assignment.source is AdmissionSource.SUBSCRIPTION:
        return None
    return fact


def _unconfirmed(item: AcquisitionConfirmation, now: datetime, within_s: float) -> bool:
    """Whether the client has left a selective transfer unconfirmed for less than *within_s*."""
    return (
        item.selective
        and item.state is AcquisitionState.UNCERTAIN
        and item.problem is None
        and (now - datetime.fromisoformat(item.updated_at)).total_seconds() < within_s
    )


def _client_step(item: AcquisitionConfirmation) -> str:
    return f"client:{item.operation_id}"


def _unconfirmed_key(item: AcquisitionConfirmation) -> NotificationKey:
    return item.operation_id, "unconfirmed", item.updated_at


def _closed_send(item: AcquisitionConfirmation, now: datetime) -> bool:
    """Whether a send was closed as never received so recently that its torrent may still appear."""
    return (
        item.selective
        and item.state is AcquisitionState.FAILED
        and item.problem == _SEND_UNCONFIRMED
        and (now - datetime.fromisoformat(item.updated_at)).total_seconds() < LATE_SEND_WINDOW_S
    )


def _late_send_key(item: AcquisitionConfirmation) -> NotificationKey:
    return item.operation_id, _LATE_SEND, ""


def _reopened_target(target: SubscriptionTarget, admissions: frozenset[str]) -> SubscriptionTarget:
    if target.admission_id not in admissions:
        return target
    return replace(target, state=TargetState.ATTEMPTING, reason=None)


def _dead_resolution(choice: EpisodeChoice) -> ResolutionClass:
    if choice.traits is not None:
        return choice.traits.resolution
    return resolution_class(resolution((choice.reference.release,)) if choice.reference.release else None)[0]


def _orphan_attempts(state: WatchState, known: frozenset[str], stalled: frozenset[str]) -> set[str]:
    return {
        assignment.admission_id
        for transfer in state.acquisitions
        if transfer.requested_action != "cancel"
        and transfer.state not in {AcquisitionState.ADMITTED, AcquisitionState.COMPLETE, AcquisitionState.FAILED}
        for assignment in transfer.active_assignments
        if assignment.source is AdmissionSource.SUBSCRIPTION
        and assignment.subscription_id not in known
        and _attempt_fact((transfer, assignment), stalled) not in {ATTEMPT_ACTIVE, ATTEMPT_SATISFIED}
    }


def _manual_fact(
    rows: tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...], stalled: frozenset[str] | None
) -> str | None:
    if any(assignment.handed_off for _transfer, assignment in rows):
        return ATTEMPT_SATISFIED
    if any(
        _manual_order(assignment) and (stalled is None or not _dead_transfer(transfer, stalled))
        for transfer, assignment in rows
    ):
        return ATTEMPT_ACTIVE
    return None


def _manual_order(assignment: EpisodeAssignment) -> bool:
    return assignment.source is not AdmissionSource.SUBSCRIPTION and not assignment.replaced


def _dead_transfer(transfer: AcquisitionConfirmation, stalled: frozenset[str]) -> bool:
    return (
        transfer.state is AcquisitionState.FAILED
        or transfer.info_hash in stalled
        or (transfer.problem or "") in _DEAD_PROBLEMS
    )


def _closed_attempt(item: AcquisitionConfirmation, closed: frozenset[str], now: str) -> AcquisitionConfirmation:
    """Cancel the own transfer of closed target orders, or withdraw them from a transfer other episodes still use."""
    mine: frozenset[str] = frozenset(assignment.admission_id for assignment in item.assignments) & closed
    if not mine:
        return item
    active: frozenset[str] = frozenset(assignment.admission_id for assignment in item.active_assignments)
    if not active <= closed:
        for admission_id in mine & active:
            item = _replace_episode_scope(item, admission_id, now)
        return item
    if item.state in {AcquisitionState.ADMITTED, AcquisitionState.COMPLETE, AcquisitionState.FAILED}:
        return item
    if item.requested_action == "cancel":
        return item
    logger.info("A closed subscription target order cancels its own transfer")
    return replace(
        item,
        requested_action="cancel",
        action_id=f"cancel-{token_hex(_ID_BYTES)}",
        action_pending=True,
        action_sent=False,
        problem=None,
        updated_at=now,
    )


def _with_target(state: WatchState, identifier: str, target: SubscriptionTarget) -> WatchState:
    return replace(
        state,
        subscriptions=tuple(
            replace(item, targets=tuple(target if row.number == target.number else row for row in item.targets))
            if item.subscription_id == identifier
            else item
            for item in state.subscriptions
        ),
    )


def _closed_by_subscription(transfer: AcquisitionConfirmation, assignment: EpisodeAssignment) -> bool:
    return assignment.source is AdmissionSource.SUBSCRIPTION and (
        assignment.replaced
        or assignment.rejected
        or assignment.stopped is not None
        or (transfer.state is AcquisitionState.FAILED and not assignment.handed_off)
    )


def _ended_by_cancel(transfer: AcquisitionConfirmation) -> bool:
    return transfer.state is AcquisitionState.FAILED and transfer.requested_action == "cancel"


def _awaits_file(transfer: AcquisitionConfirmation, assignment: EpisodeAssignment) -> bool:
    """Whether the user can choose the video of *assignment* now: its accepted transfer mapped no file to it."""
    return (
        not assignment.replaced
        and assignment.mapped
        and not assignment.files
        and transfer.state is AcquisitionState.ACCEPTED
    )


def _optional(record: SubscriptionRecord | None) -> tuple[SubscriptionRecord, ...]:
    return () if record is None else (record,)


def _attempt_result(target: SubscriptionTarget) -> str:
    if target.state is TargetState.SATISFIED:
        return "accepted"
    if target.state is TargetState.MANUAL or target.reason == "replaced":
        return "replaced"
    if target.reason in ASSIGNMENT_STOPS:
        return "stopped"
    return "rejected" if target.reason == "rejected" else "dead"


def _transfer_action(item: AcquisitionConfirmation) -> bool:
    """Answer whether a pending client action belongs to a transfer that has a client lifecycle."""
    return item.action_pending and item.state is not AcquisitionState.ADMITTED


def _polled(item: AcquisitionConfirmation, *, selective: bool, now: datetime) -> bool:
    """Answer whether a working owner still has to observe, reconcile or, with a selective client, send it."""
    return (
        item.state is AcquisitionState.ACCEPTED
        or (item.selective and item.state is AcquisitionState.PENDING_SEND)
        or _unconfirmed(item, now, UNCONFIRMED_WINDOW_S)
        or (
            selective
            and item.state is AcquisitionState.ADMITTED
            and item.problem is None
            and bool(item.active_assignments)
        )
    )


def _joinable(recorded: Sequence[AcquisitionConfirmation]) -> bool:
    """Allow selective history with at most one unfinished transfer to accept a new episode key."""
    return (
        all(item.selective for item in recorded)
        and sum(item.state not in {AcquisitionState.COMPLETE, AcquisitionState.FAILED} for item in recorded) <= 1
    )


def _selection_confirmed(item: AcquisitionConfirmation) -> bool:
    """Answer whether the client verified the file union every active episode of this transfer recorded."""
    return (
        item.selection_revision > 0
        and item.applied_revision == item.selection_revision
        and all(assignment.mapped for assignment in item.active_assignments)
    )


def _content_started(item: AcquisitionConfirmation) -> bool:
    """Answer whether the owner started this transfer's content for its current file selection."""
    return item.content_started and (not item.selective or _selection_confirmed(item))


def _restorable(item: AcquisitionConfirmation) -> bool:
    """Answer whether a client must still prove this unfinished transfer holds its confirmed selection."""
    return (
        item.selective
        and item.state is AcquisitionState.ACCEPTED
        and item.problem is None
        and _selection_confirmed(item)
    )


def _unfinished_selection(item: AcquisitionConfirmation) -> AcquisitionConfirmation:
    """Keep a selective transfer accepted until every admitted episode has files and the client finished them."""
    if (
        item.selective
        and not item.cleaned
        and item.state is AcquisitionState.COMPLETE
        and (not _selection_confirmed(item) or not all(assignment.handed_off for assignment in item.active_assignments))
    ):
        return replace(item, state=AcquisitionState.ACCEPTED)
    return item


def _half_published(item: AcquisitionConfirmation) -> dict[str, FileStamp]:
    """Return the workspace names an unfinished publication may have taken, each with the copy that proves it."""
    return {
        file.name: file.stamp
        for row in item.assignments
        if row.publication is not None and not row.handed_off
        for file in row.publication.files
        if file.stamp is not None
    }


def _published_stem(name: str) -> str:
    candidate: ArtifactName | None = classify_artifact(Path(name), resolve_route(Path(name).parent))
    return Path(name).stem if candidate is None else candidate.stem


def _published_group(names: frozenset[str]) -> str | None:
    route: WorkflowRoute = resolve_route(Path())
    for name in sorted(names):
        candidate: ArtifactName | None = classify_artifact(Path(name), route)
        if candidate is not None and candidate.is_primary:
            return create_group_id(Path(), candidate.stem)
    return None


def _cleared_publications(assignments: tuple[EpisodeAssignment, ...]) -> tuple[EpisodeAssignment, ...]:
    return tuple(
        replace(row, publication=replace(row.publication, problem=None))
        if row.publication is not None and row.publication.problem is not None and not row.publication.handed_off
        else row
        for row in assignments
    )


def _retained_episode(assignment: EpisodeAssignment) -> EpisodeAssignment:
    publication: EpisodePublication | None = assignment.publication
    if publication is None or not publication.handed_off:
        return assignment
    video: PublishedFile | None = next(
        (file for file in publication.files if Path(file.source).suffix.casefold() in VIDEO_SOURCE_SUFFIXES), None
    )
    return replace(
        assignment,
        group_id=_published_group(frozenset(file.name for file in publication.files)),
        video_path=None if video is None else video.source,
    )


def _cleaned_acquisition(item: AcquisitionConfirmation, problem: str | None, removed: bool) -> AcquisitionConfirmation:
    updated: AcquisitionConfirmation = replace(
        item,
        cleaned=problem is None,
        problem=problem,
        assignments=tuple(_retained_episode(row) for row in item.assignments) if problem is None else item.assignments,
    )
    return compact_acquisition(updated) if removed else updated


def _published_files(
    files: Sequence[FileReservation], reserved: frozenset[str], core: str
) -> tuple[PublishedFile, ...]:
    ordered: list[FileReservation] = sorted(files)
    named: tuple[FileReservation, ...] = tuple(
        (index, f"{core}{Path(source).suffix}", size) for index, source, size in ordered
    )
    return tuple(
        PublishedFile(index, source, name, size)
        for (index, name, size), (_index, source, _size) in zip(flat_names(named, reserved), ordered, strict=True)
    )


def _copied(data: Path, private: Path, file: PublishedFile, expected: FileStamp | None = None) -> PublishedFile:
    if file.stamp is not None:
        return file
    digest, stamp = copy_staged(staged_file(data, file.source), private / str(file.index), file.size, expected=expected)
    return replace(file, digest=digest, stamp=stamp)


def _is_video(path: str) -> bool:
    return Path(path).suffix.casefold() in VIDEO_SOURCE_SUFFIXES


def _video_stamp(fingerprint: SourceFingerprint) -> tuple[int, int] | None:
    stamps: tuple[tuple[int, int], ...] = tuple(
        (size, modified) for name, size, modified in fingerprint if _is_video(name)
    )
    return stamps[0] if len(stamps) == 1 else None


def _selection_mismatch(
    item: AcquisitionConfirmation, files: Sequence[TorrentFile], save_path: str | None, staging: Path
) -> bool:
    """Answer whether the client location, file map or priorities differ from the applied selection."""
    revision: str = file_map_revision(files)
    return (
        save_path is None
        or lexical_path(save_path) != lexical_path(staging)
        or any(assignment.file_map != revision for assignment in item.active_assignments)
        or frozenset(entry.index for entry in files if entry.priority > 0) != item.wanted_files
    )


def _episode_bindings(
    item: AcquisitionConfirmation, files: Sequence[TorrentFile], others: Sequence[AcquisitionConfirmation]
) -> dict[str, tuple[tuple[FileReservation, ...], str | None]]:
    """Bind every unbound episode to its files; a subscription attempt that may not start names its stop reason."""
    bound: set[int] = set()
    bindings: dict[str, tuple[tuple[FileReservation, ...], str | None]] = {}
    for assignment in item.active_assignments:
        if assignment.mapped:
            continue
        choice: EpisodeChoice = assignment.choice
        check: MetadataCheck = (
            metadata_check(files, choice, protected_files(others, (choice.anilist_id, choice.number)))
            if assignment.source is AdmissionSource.SUBSCRIPTION
            else MetadataCheck(episode_files(files, choice.reference, choice.target, choice.reference.release))
        )
        chosen: tuple[FileReservation, ...] = tuple(
            (entry.index, torrent_relative_path(entry.name).as_posix(), entry.size) for entry in check.files
        )
        held: set[int] = {
            index
            for other in item.assignments
            if _holds_files(other, assignment)
            for index, _path, _size in other.files
        }
        stopped: str | None = check.stopped
        if any(index in bound | held for index, _path, _size in chosen):
            chosen = ()
            stopped = "taken" if assignment.source is AdmissionSource.SUBSCRIPTION else None
        bound.update(index for index, _path, _size in chosen)
        bindings[assignment.admission_id] = (chosen, stopped)
    return bindings


def _holds_files(other: EpisodeAssignment, assignment: EpisodeAssignment) -> bool:
    """Whether *other* keeps its files from *assignment*; a manual order takes over those of the attempt it replaced."""
    return other.admission_id != assignment.admission_id and not (
        assignment.source is AdmissionSource.MANUAL
        and other.source is AdmissionSource.SUBSCRIPTION
        and other.admission_id == assignment.previous_admission_id
        and not other.rejected
    )


def _selection_basis(item: AcquisitionConfirmation) -> tuple[object, ...]:
    """Return the lifecycle facts a worker read, so a result taken on older ones is dropped."""
    assignments: tuple[EpisodeAssignment, ...] = tuple(replace(row, publication=None) for row in item.assignments)
    return (item.state, assignments, item.selection_revision, item.applied_revision, item.content_started)


def _resumable(item: AcquisitionConfirmation, paused: frozenset[str], enabled: frozenset[str]) -> bool:
    """Answer whether a globally paused transfer still has an active order to take up again."""
    return (
        item.info_hash in paused
        and item.state is AcquisitionState.ACCEPTED
        and _pause_stop(item)
        and item.action_sent
        and not item.action_pending
        and item.problem is None
        and (item.subscription_id is None or item.subscription_id in enabled)
    )


def _unfinished_pause_stops(state: WatchState) -> tuple[str, ...]:
    """Keep ownership until a pending or failed pause stop has been reconciled."""
    unfinished: frozenset[str] = frozenset(
        item.info_hash
        for item in state.acquisitions
        if _pause_stop(item) and (item.action_pending or item.problem is not None)
    )
    return tuple(item for item in state.pause_owned_transfers if item in unfinished)


def _pause_stop(item: AcquisitionConfirmation) -> bool:
    """Answer whether this recorded stop carries the action id the global pause gives its own stops."""
    return item.requested_action == "stop" and (item.action_id or "").startswith(f"{_PAUSE_ACTION}-")


def _unstopped_pause(item: AcquisitionConfirmation) -> bool:
    """Keep a failed stop visible even when an explicit transfer command replaced the global pause action."""
    return (
        not item.manual
        and item.requested_action in {"stop", "cancel"}
        and not item.action_pending
        and item.problem is not None
    )


def _fresh_transfer_states(
    service: AcquisitionService, acquisitions: tuple[AcquisitionConfirmation, ...]
) -> Mapping[str, str]:
    """Read the client now, only for a pause that has stops to apply, so no decision rests on an old snapshot."""
    if not any(item.action_pending and _pause_stop(item) for item in acquisitions):
        return {}
    return {item.info_hash.casefold(): item.state for item in service.transfers()}


def _failed_groups(request: ProcessingRequest, result: RunResult | None) -> tuple[str, ...]:
    if result is None:
        return request.group_ids
    return tuple(group.group_id for group in result.groups if group.status in {GroupStatus.FAILED, GroupStatus.PARTIAL})


def _request_state(result: RunResult | None) -> RequestState:
    if result is None:
        return RequestState.FAILED
    if result.paused:
        return RequestState.PAUSED
    states: frozenset[RequestState] = frozenset(
        _RESULT_STATES.get(group.status, RequestState.FAILED) for group in result.groups
    )
    return next((candidate for candidate in _WORST_FIRST if candidate in states), RequestState.SUCCEEDED)


def _product_projection(plan: ExecutionPlan) -> list[dict[str, object]]:
    preserved: dict[str, set[str]] = {group.group_id: set() for group in plan.groups}
    planned: dict[str, set[str]] = {group.group_id: set() for group in plan.groups}
    for artifact in plan.artifacts:
        if artifact.lifetime is not ArtifactLifetime.DURABLE or artifact.group_id not in preserved:
            continue
        bucket: dict[str, set[str]] = preserved if artifact.state is ArtifactState.READY else planned
        bucket[artifact.group_id].add(artifact.kind.value)
    return [
        {
            "group_id": group.group_id,
            "preserved_products": sorted(preserved[group.group_id]),
            "planned_products": sorted(planned[group.group_id]),
            "problems": [
                {
                    "code": problem.code,
                    "message": sanitize_event_message(problem.message),
                    "is_blocking": problem.is_blocking,
                }
                for problem in group.problems
            ],
        }
        for group in plan.groups
    ]


def _graph_shape(settings: RunSettingsSnapshot) -> tuple[object, ...]:
    return settings.audio_output_profile, settings.subtitle_language_priority, settings.audio_language_priority


def _legacy_reference(item: AcquisitionConfirmation) -> str:
    identity: str = json.dumps(
        [item.info_hash, item.episode, item.release_title, item.required_files, encode_view(item.legacy_scope)],
        sort_keys=True,
    )
    return f"acquisition:{item.operation_id}:{sha256(identity.encode('utf-8')).hexdigest()}"


def _requested_product_paths(artifacts: tuple[Artifact, ...], intent: GroupIntent) -> frozenset[Path]:
    narration_suffixes: frozenset[str] = frozenset(
        product_suffix(ArtifactKind.NARRATION_AUDIO, audio_profile=artifact.audio_codec)
        for artifact in artifacts
        if artifact.group_id == intent.group_id
        and artifact.kind is ArtifactKind.NARRATION_AUDIO
        and artifact.lifetime is ArtifactLifetime.INTERMEDIATE
        and artifact.audio_codec in AUDIO_PRODUCT_PROFILES
    )
    return frozenset(
        artifact.planned_destination
        for artifact in artifacts
        if artifact.group_id == intent.group_id
        and artifact.lifetime is ArtifactLifetime.DURABLE
        and artifact.kind.value.removeprefix("final_") in intent.products.requested_products
        and artifact.planned_destination is not None
        and (
            artifact.kind is not ArtifactKind.NARRATION_AUDIO
            or not narration_suffixes
            or artifact.planned_destination.suffix.casefold() in narration_suffixes
        )
        and (
            artifact.subtitle_format is None
            or intent.subtitle_output_format is SubtitleOutputFormat.PRESERVE
            or artifact.subtitle_format == intent.subtitle_output_format.value
        )
    )


def _file_owners(
    move: ReadyMove, acquisitions: Sequence[AcquisitionConfirmation]
) -> dict[str, AcquisitionConfirmation]:
    """Return which transfer owns each relocated source, so only its own files wait for its release."""
    owners: dict[str, AcquisitionConfirmation] = {}
    for item in move.files:
        for acquisition in acquisitions:
            directory: Path = Path(acquisition.directory)
            if any((directory / name).as_posix() == item.source for name in assigned_files(acquisition)):
                owners[item.source] = acquisition
                break
    return owners


def _reserved_stems(acquisition: AcquisitionConfirmation) -> frozenset[str]:
    """Return the cores one transfer already reserved, because a name it has not chosen yet holds nothing."""
    published: frozenset[str] = frozenset(
        reserved_stem(item.name)
        for assignment in acquisition.assignments
        if assignment.publication is not None
        for item in assignment.publication.files
    )
    return published | frozenset(reserved_stem(path) for _index, path, _size in acquisition.file_layout)


def _present_stems(root: Path) -> frozenset[str]:
    """Return the cores of every entry but a subfolder in the flat destination, so no transfer writes over one."""
    return frozenset(reserved_stem(entry.name) for entry in root.iterdir() if not entry.is_dir())


def _occupied(root: Path, layout: Sequence[FileReservation]) -> bool:
    """Return whether any name a layout reserved already holds something, counting a name it cannot read as held."""
    return any(_taken_name(root / path) for _index, path, _size in layout)


def _taken_name(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _latest_last(
    matches: Iterable[tuple[AcquisitionConfirmation, EpisodeAssignment]],
) -> tuple[tuple[AcquisitionConfirmation, EpisodeAssignment], ...]:
    """Order one episode's assignments so the one not replaced comes last."""
    return tuple(sorted(matches, key=lambda item: not item[1].replaced))


def _admits(receipt: CommandReceipt, key: EpisodeKey) -> bool:
    """Whether a receipt under an episode command identifier records the admission of that episode."""
    return (receipt.outcome.get("anilist_id"), receipt.outcome.get("number")) == (key.anilist_id, key.number)


def _with_deletion_outcome(operation: PendingDeletion, outcome: DeletionOutcome) -> PendingDeletion:
    """Return *operation* with *outcome* replacing the outcome of its file."""
    return replace(
        operation,
        outcomes=(*(item for item in operation.outcomes if item.path != outcome.path), outcome),
        recycled=(*(path for path in operation.recycled if path != outcome.path), outcome.path)
        if outcome.status is DeletionStatus.RECYCLED
        else operation.recycled,
    )


def _restore_intent(operation: PendingDeletion) -> DeletionRestore:
    return DeletionRestore(
        f"restore-{token_hex(_ID_BYTES)}",
        tuple(
            RestoreOutcome(name, f"{RESTORE_STAGING_PREFIX}{token_hex(_ID_BYTES)}/{index}")
            for index, (name, _size, _stamp) in enumerate(operation.files)
        ),
    )


def _with_restore_outcome(operation: PendingDeletion, outcome: RestoreOutcome) -> PendingDeletion:
    """Return *operation* with *outcome* replacing the restore outcome of its file."""
    if operation.restore is None:
        return operation
    return replace(
        operation,
        restore=replace(
            operation.restore,
            outcomes=tuple(outcome if item.path == outcome.path else item for item in operation.restore.outcomes),
        ),
    )


def _with_restore_result(operation: PendingDeletion, outcome: RestoreOutcome, result: RecycleResult) -> PendingDeletion:
    """Return *operation* with the native restore *result* recorded on the current outcome of its file."""
    status: str = result.outcome if result.outcome in {"restored", "refused"} else "uncertain"
    outcomes: tuple[RestoreOutcome, ...] = () if operation.restore is None else operation.restore.outcomes
    current: RestoreOutcome = next((item for item in outcomes if item.path == outcome.path), outcome)
    return _with_restore_outcome(operation, replace(current, status=status, reason=result.reason))


def _file_identity(path: Path) -> tuple[int, int]:
    """Return the size and modification time proving which bytes were published, or a pair no file can match."""
    try:
        status: os.stat_result = path.stat()
    except OSError:
        return -1, -1
    return status.st_size, status.st_mtime_ns


def _group_with_target(group: InspectedSourceGroup, target: WorkflowTarget | None) -> InspectedSourceGroup:
    """Return one group whose route names its recorded target, leaving a place that names its own untouched."""
    if target is None or group.source.route.target is not None:
        return group
    route: WorkflowRoute = replace(group.source.route, target=target)
    return replace(group, source=replace(group.source, route=route))


def _group_fingerprint(group: InspectedSourceGroup) -> SourceFingerprint:
    return source_fingerprint(snapshot_sources(group, {}, 0.0))


def _source_key(group: InspectedSourceGroup, reason: str) -> NotificationKey:
    """Return the notification key of one version of *group* that *reason* stops."""
    version: str = hashlib.sha256(repr(_group_fingerprint(group)).encode()).hexdigest()[:_SOURCE_VERSION_LENGTH]
    return group.group_id, version, reason


def _source_name(group: InspectedSourceGroup) -> str:
    return next((artifact.path.name for artifact in group.artifacts if artifact.path is not None), group.source.stem)


def _blocking_codes(plan: ExecutionPlan) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item.code for item in plan.problems if item.is_blocking))


def _accepted_sources(group: InspectedSourceGroup, request: ProcessingRequest) -> bool:
    """Whether the group's source files still match the ones its request accepted."""
    return _group_fingerprint(group) == request.fingerprints.get(group.group_id)


def _journal_plan(path: Path) -> ExecutionPlan:
    """Read the saved graph of one run without validating the files it names."""
    document: object = json.loads(read_checkpoint(path))
    if not isinstance(document, dict) or document.get("version") != CHECKPOINT_VERSION:
        msg: str = "The saved run checkpoint has an unsupported version"
        raise ExecutionError(msg)
    return decode_view(ExecutionPlan, document.get("plan"))


def _stopped_tasks(plan: ExecutionPlan, codes: Mapping[str, str]) -> dict[str, PlanTask]:
    """Return, per group, the first remaining task that waits on no other, preferring one with a failure code."""
    stopped: dict[str, PlanTask] = {}
    for task in plan.tasks:
        if task.depends_on:
            continue
        current: PlanTask | None = stopped.get(task.group_id)
        if current is None or (task.task_id in codes and current.task_id not in codes):
            stopped[task.group_id] = task
    return stopped


def _requested_groups(workspace: InspectedWorkspace, payload: Mapping[str, object]) -> tuple[InspectedSourceGroup, ...]:
    requested: tuple[str, ...] | None = _identifiers(payload, "group_ids")
    if "group_ids" in payload and (requested is None or not requested or len(set(requested)) != len(requested)):
        msg = "Selected group IDs must be a nonempty unique list"
        raise ValueError(msg)
    by_id: Mapping[str, InspectedSourceGroup] = {group.group_id: group for group in workspace.groups}
    selected: tuple[str, ...] = requested if requested is not None else ready_group_ids(workspace.groups)
    return tuple(by_id[group_id] for group_id in selected)


def _subscription_details(record: SubscriptionRecord, row: SubscriptionRow) -> dict[str, object]:
    numbers: tuple[int, ...] = tuple(item.number for item in record.targets)
    problem: SubscriptionTarget | None = next((item for item in record.targets if item.reason is not None), None)
    return {
        "row": encode_view(row),
        "subscribed_at": record.subscribed_at,
        "migrated_at": record.migrated_at,
        "catalog_status": record.catalog_status,
        "episode_count": row.episode_count,
        "counts": {state.value: sum(item.state is state for item in record.targets) for state in TargetState},
        "first_target": min(numbers, default=None),
        "last_target": max(numbers, default=None),
        "problem_target": None if problem is None else encode_view(problem),
        "last_check": None if record.last_check is None else encode_view(record.last_check),
        "specials": [] if record.mapping is None else [encode_view(item) for item in record.mapping.specials],
    }


def _cooling(acquisition: AcquisitionService) -> bool:
    control: RequestControl | None = acquisition.request_control
    return control is not None and control.cooling("anilist")


def _subscription_draft(read: ListingRead, entry: FranchiseEntry | None, now: datetime) -> SubscriptionRecord | str:
    if read.listing.status not in AIRING_STATUSES:
        return "subscription_not_airing"
    cut: int | None = cut_point(read.listing, now)
    if cut is None:
        return "subscription_cut_unknown"
    if not read.live or entry is None:
        return EpisodeReason.SOURCE_FAILED
    record: SubscriptionRecord = SubscriptionRecord(
        token_hex(_ID_BYTES),
        entry.anilist_id,
        entry_title(entry.english, entry.romaji),
        now.astimezone(UTC).isoformat(),
        cut,
    )
    return merge_listing(record, read, now)


def _searchable(record: SubscriptionRecord) -> bool:
    return not record.paused and not record.review_pending and record.problem is None


def _check_succeeded(record: SubscriptionRecord, result: _SubscriptionRead | None) -> bool:
    if result is None or result.failure is not None or result.read is None:
        return False
    return (
        result.read.answered or record.mapping is not None or any(search.queried for _number, search in result.offers)
    )


def _excluded_hashes(target: SubscriptionTarget) -> frozenset[str]:
    return frozenset(release_hash(item) for item in excluded(target))


def _searched(
    record: SubscriptionRecord,
    searches: Sequence[tuple[int, SubscriptionSearch]],
    now: datetime,
    *,
    errored: Collection[int] = (),
) -> SubscriptionRecord:
    found: dict[int, SubscriptionSearch] = dict(searches)
    moment: str = now.astimezone(UTC).isoformat()
    targets: list[SubscriptionTarget] = []
    for target in record.targets:
        if target.number in errored and target.state is TargetState.DUE:
            targets.append(replace(target, sources_down_since=target.sources_down_since or moment))
            continue
        search: SubscriptionSearch | None = found.get(target.number)
        if search is None or target.state is not TargetState.DUE:
            targets.append(target)
            continue
        since: str | None = (target.sources_down_since or moment) if search.unavailable else None
        polish: PolishObservation | None = (
            target.polish if search.polish is None else PolishObservation(search.polish, moment)
        )
        targets.append(replace(target, failures=search.failures, sources_down_since=since, polish=polish))
    title: int | None = record.tsukihime_id or next(
        (item.tsukihime_id for item in found.values() if item.tsukihime_id is not None), None
    )
    return replace(record, targets=tuple(targets), tsukihime_id=title)


def _settled_skips(
    record: SubscriptionRecord,
    searched: Sequence[tuple[int, PolishSkip | None]],
    tried: Sequence[tuple[int, PolishSkip | None]],
) -> SubscriptionRecord:
    return replace(record, targets=tuple(_settled_skip(item, searched, tried) for item in record.targets))


def _settled_skip(
    target: SubscriptionTarget,
    searched: Sequence[tuple[int, PolishSkip | None]],
    tried: Sequence[tuple[int, PolishSkip | None]],
) -> SubscriptionTarget:
    skip: PolishSkip | None = target.polish_skip
    if skip is None:
        return target
    if (target.number, skip) in searched:
        return replace(target, polish_skip=replace(skip, settled=True))
    if (target.number, skip) in tried:
        return replace(target, polish_skip=replace(skip, tried=True))
    return target


def _polish_matters(target: SubscriptionTarget, wait_h: int, now: datetime) -> bool:
    if wait_h <= 0 or target.due_at is None or skip_active(target):
        return False
    return now < datetime.fromisoformat(target.due_at) + timedelta(hours=wait_h)


def _subscription_refused(reason: str) -> ControlResponse:
    return ControlResponse.refused(ControlErrorCode.REFUSED, _SUBSCRIPTION_REFUSALS.get(reason, reason), reason)


def _subscription_key(record: SubscriptionRecord, number: int | None) -> dict[str, object]:
    return {"subscription_id": record.subscription_id, "key": {"anilist_id": record.anilist_id, "number": number}}


def _subscription_title(record: SubscriptionRecord) -> str:
    return sanitize_event_message(record.title) or "Subskrypcja"


def _with_decisions(
    targets: tuple[SubscriptionTarget, ...], decided: Mapping[int, _Decided]
) -> tuple[SubscriptionTarget, ...]:
    return tuple(
        item
        if (made := decided.get(item.number)) is None
        else replace(
            item,
            blocker=made.decision.blocker if made.decision.blocker in _FAILURE_BLOCKERS else None,
            polish_buffer_min=made.polish_buffer_min,
        )
        for item in targets
    )


def _closing_key(
    record: SubscriptionRecord, before: SubscriptionTarget, after: SubscriptionTarget
) -> NotificationKey | None:
    if before.state is not TargetState.ATTEMPTING or after.state not in {TargetState.DUE, TargetState.AWAITING_AIRING}:
        return None
    if after.reason in {None, _REPLACED, OWNER_CANCELLED}:
        return None
    return f"subscription:{record.subscription_id}:{after.number}", str(after.reason), str(after.started)


def _blocker_notice(target: SubscriptionTarget, made: _Decided) -> TargetNotice:
    decision: ChoiceDecision = made.decision
    height: int | None = None if decision.blocked is None else decision.blocked.traits.resolution
    shown: str = "" if height is None else str(height)
    if decision.blocker is Blocker.THRESHOLD and target.threshold is not None:
        return TargetNotice(Blocker.THRESHOLD.value, f"{int(target.threshold)}/{shown}")
    if decision.blocker is Blocker.PENDING:
        return TargetNotice(Blocker.PENDING.value, shown)
    tried: frozenset[str] = _excluded_hashes(target)
    matching: list[bool] = [
        release_hash(item.stream.info_hash) in tried
        for item in made.offer.candidates
        if item.identity.verdict is IdentityVerdict.MATCH
    ]
    fresh: int = matching.count(False)
    return TargetNotice(Blocker.NO_ADMISSIBLE.value, f"{len(made.offer.candidates)}/{fresh}/{len(matching) - fresh}")


def _kept_notice(target: SubscriptionTarget, blocker: Blocker) -> TargetNotice:
    if blocker is Blocker.THRESHOLD and target.threshold is not None:
        return TargetNotice(blocker.value, str(int(target.threshold)))
    return TargetNotice(blocker.value)


def _sources_notice(target: SubscriptionTarget, now: datetime) -> TargetNotice | None:
    if target.sources_down_since is None:
        return None
    hours: int = int((now - datetime.fromisoformat(target.sources_down_since)) / timedelta(hours=1))
    return TargetNotice("sources_down", str(hours) if hours >= SOURCES_DOWN_NOTICE_H else None)


def _failed_check(record: SubscriptionRecord, now: datetime, number: int | None, outcome: str) -> SubscriptionCheck:
    logger.info("Subscription checked", subscription_id=record.subscription_id, number=number, decision=outcome)
    return SubscriptionCheck(now.astimezone(UTC).isoformat(), number, 0, 0, 0, outcome)


def _mapping_check(record: SubscriptionRecord, read: ListingRead) -> dict[str, object]:
    measured: bool = any(row.get("length") is not None for row in read.mapping.raw_episodes.values())
    return {
        **_subscription_key(record, None),
        "source": "ani.zip",
        "result": ("length" if measured else "no_length") if read.live else "error",
        "mapping_source": "live" if read.live else "snapshot",
    }


def _offer_check(  # noqa: PLR0913, PLR0917 - one register row joins the search, its target, choice, list and decision
    record: SubscriptionRecord,
    search: SubscriptionSearch,
    target: SubscriptionTarget | None,
    chosen: RankedCandidate | None,
    read: ListingRead,
    decision: ChoiceDecision | None,
) -> dict[str, object]:
    offer: EpisodeOffer = search.offer
    number: int = offer.key.number
    aired: datetime | None = next((anilist_date(item) for item in read.listing.episodes if item.number == number), None)
    return {
        **_subscription_key(record, number),
        "source": "torrentio",
        "due_at": None if target is None else target.due_at,
        "aired_at": None if aired is None else aired.isoformat(),
        "result": "match" if chosen is not None else "candidates" if offer.candidates else "none",
        "excluded": 0 if target is None else len(target.tried),
        "sources": [{"source": name, "result": state} for name, state in search.sources],
        "candidates": [selection_view(item) for item in offer.candidates],
        "blocker": None if decision is None else decision.blocker.value,
        "numbering": numbering_gap(read.mapping, number, read.tvdb_season, movie=read.movie) or read.numbering_source,
    }


def _invalid(message: str) -> ControlResponse:
    return ControlResponse.refused(ControlErrorCode.INVALID_PAYLOAD, message)


def _refuse(reason: RefusalReason) -> ControlResponse:
    code, message = _REFUSALS[reason]
    return ControlResponse.refused(code, message, reason.value)


def _reservation_refusal(state: WatchState, group_id: str, client_id: str) -> ControlResponse:
    if any(item.group_id == group_id and item.client_id != client_id for item in state.reservations):
        return _refuse(RefusalReason.GROUP_RESERVED)
    return _refuse(RefusalReason.GROUP_PROCESSING)


def _external_sources(payload: Mapping[str, object]) -> tuple[dict[str, object], ...]:
    registrations: object = payload.get("external_sources", [])
    if not isinstance(registrations, list) or not all(isinstance(entry, dict) for entry in registrations):
        msg = "External registrations must be a list of objects"
        raise TypeError(msg)
    return tuple(cast("dict[str, object]", entry) for entry in registrations)


def _catalog_read(
    acquisition: AcquisitionService, payload: Mapping[str, object], switches: SourceSwitches
) -> ControlResponse | None:
    operation: object = payload.get("operation")
    if operation == "search":
        return ControlResponse.succeeded(encode_view(acquisition.search(str(payload.get("query", "")))))
    if operation == "season_titles":
        season: BroadcastSeason = decode_view(BroadcastSeason, payload.get("season"))
        refresh: bool = payload.get("refresh") is True
        return ControlResponse.succeeded(
            {"items": [encode_view(item) for item in acquisition.season_titles(season, refresh=refresh)]}
        )
    if operation == "episodes":
        return ControlResponse.succeeded(encode_view(acquisition.episodes(decode_view(int, payload.get("anilist_id")))))
    if operation != "offer":
        return None
    key: EpisodeKey = decode_view(
        EpisodeKey, {"anilist_id": payload.get("anilist_id"), "number": payload.get("number")}
    )
    return ControlResponse.succeeded(encode_view(acquisition.offer(key, switches)))


def _flag(payload: Mapping[str, object], key: str) -> bool | None:
    value: object = payload.get(key)
    return value if isinstance(value, bool) else None


def _text(payload: Mapping[str, object], key: str, *, allow_empty: bool = False) -> str | None:
    value: object = payload.get(key)
    if not isinstance(value, str) or (not value and not allow_empty):
        return None
    return value


def _identifiers(payload: Mapping[str, object], key: str) -> tuple[str, ...] | None:
    value: object = payload.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        return None
    return tuple(str(item) for item in value)


def _choice_number(choice: ReleaseChoice, offset: int | None) -> int | None:
    """Return the local episode of one G release in known numbering, subtracting *offset* only from an unread number."""
    if choice.other_season or choice.episode is None or offset is None:
        return None
    if choice.reading is not None:
        return legacy_number(choice.episode)
    return legacy_number(choice.episode - offset)


def _origin(payload: Mapping[str, object]) -> RequestOrigin | None:
    named: object = payload.get("origin", RequestOrigin.USER.value)
    if not isinstance(named, str):
        return None
    try:
        return RequestOrigin(named)
    except ValueError:
        return None


def _selection(payload: Mapping[str, object]) -> SourceSelection | None:
    named: object = payload.get("source_selection", SourceSelection.AUTO.value)
    if not isinstance(named, str):
        return None
    try:
        return SourceSelection(named)
    except ValueError:
        return None
