"""UI-independent facade for discovery, planning, execution, and configuration."""

from __future__ import annotations

import asyncio
import os
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from secrets import token_hex
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Protocol

from anishift.application.cancellation import CancellationToken, EventCancellationToken, NeverCancelledToken
from anishift.application.discovery import DiscoveryIndex, DiscoveryResult
from anishift.application.events import RunEventSink
from anishift.application.inspection import InspectedSourceGroup, InspectedWorkspace, WorkspaceInspector, path_stamp
from anishift.application.intents import (
    AutoPreset,
    ExternalAudioRole,
    GroupIntent,
    ProductIntent,
    RebuildRequest,
    RequestOrigin,
    SubtitleOutputFormat,
    SubtitleSourcePolicy,
    TranslationAction,
)
from anishift.application.planner import plan_auto as build_auto_plan
from anishift.application.planner import plan_manual as build_manual_plan
from anishift.application.planner import replan as build_replan
from anishift.application.planning import (
    ExecutionPlan,
    PlanTask,
    ProcessingOrderPolicy,
    RunSettingsSnapshot,
    TaskKind,
)
from anishift.application.results import RunResult
from anishift.application.scheduler import GraphCoordinator, RunHandle
from anishift.application.scheduler_contracts import RunRequest, TaskHandler
from anishift.application.sessions import RunSession
from anishift.application.workflows import WorkflowTarget
from anishift.config.env_file import edit_env_value, env_path, update_env_value
from anishift.config.field_access import assign_setting_value, setting_is_active, setting_is_persisted
from anishift.config.field_catalog import SettingCatalogContext, SettingSpec, SettingValue, setting_catalog
from anishift.config.model_catalog import ModelCatalog, ProviderEntry, load_model_catalog
from anishift.config.presets import AutoPresetFile, load_presets, save_presets
from anishift.config.settings import API_KEY_LIST_SEPARATOR, Settings
from anishift.config.user_settings import (
    CustomVoiceSetting,
    SettingsStore,
    UserSettings,
    load_user_settings,
    update_user_settings,
)
from anishift.config.workspace import cleanup_orphaned_tmp, run_tmp_dir
from anishift.errors import (
    AniShiftError,
    ConfigError,
    ErrorCode,
    ErrorContext,
    ExecutionError,
    PlanningError,
    RunConflictError,
    ToolsUnavailableError,
)
from anishift.paths import elevenreader_dir, ready_dir
from anishift.services.llm.engines import (
    available_engine_ids as available_llm_engine_ids,
)
from anishift.services.llm.engines import (
    suggested_model_ids,
)
from anishift.services.llm.palantir_token import PALANTIR_TOKEN_COMPAT_ENV_VAR
from anishift.services.subtitles import SubtitleError
from anishift.services.subtitles.restyle import DialogueFont
from anishift.services.translation.engines import available_engine_ids as available_translation_engine_ids
from anishift.services.tts.engines import available_engine_ids as available_tts_engine_ids
from anishift.services.tts.engines import is_document_engine
from anishift.services.tts.engines.edge.constants import MAREK_VOICE_ID, ZOFIA_VOICE_ID
from anishift.services.tts.engines.elevenbytes.constants import DALLIN_VOICE_ID
from anishift.services.tts.engines.elevenreader import VOICES, read_session, sign_in, sign_out
from anishift.setup.doctor import CheckResult, run_doctor
from anishift.setup.installer import ResourceResult, run_setup
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from anishift.application.acquisition import AcquisitionService
    from anishift.application.artifacts import SourceGroup
    from anishift.application.control import RecipePreferences
    from anishift.application.mal_list import MalList
    from anishift.application.recovery import RunJournal
    from anishift.services.llm import LlmConfig
    from anishift.services.media.probe import MediaProbe
    from anishift.services.tts.engines.elevenreader import SessionRecord, SignInOutcome, SignOutOutcome

__all__ = [
    "AppService",
    "AutoPresetDraft",
    "EngineAvailability",
    "EnvironmentSettingStatus",
    "ExecutionHandlerFactory",
    "ModelAvailability",
    "ModelProbeResult",
    "ModelProber",
    "SettingsDraft",
    "TranslationModelOption",
]

logger = get_logger(__name__)

type SettingsDraft = UserSettings
"""Detached mutable settings copy edited by a frontend before explicit save."""

type ModelProber = Callable[[LlmConfig], None]
"""Connection test sending at most one minimal request, raising on failure."""

type WorkspaceFingerprint = tuple[tuple[str, int, int], ...]
"""Path, size and modification time of every discovered file in scan order."""


# ── Constants ────────────────────────────────────────────────────────────────

_PALANTIR_ENGINE_ID: Final[str] = "palantir"
"""LLM engine whose readiness needs an enrollment address and a catalog alias."""

_ENGINE_SECRETS: Final[Mapping[tuple[str, str], str]] = MappingProxyType(
    {
        ("translation", "deepl"): "deepl_api_key",
        ("tts", "elevenlabs"): "elevenlabs_api_key",
        ("llm", "anthropic"): "anthropic_api_keys",
        ("llm", "deepseek"): "deepseek_api_keys",
        ("llm", "gemini"): "gemini_api_keys",
        ("llm", "openai"): "openai_api_keys",
        ("llm", "openrouter"): "openrouter_api_keys",
        ("llm", "palantir"): "palantir_token",
    }
)
"""Environment secret each engine cannot work without, keyed by its domain and engine ID."""

_DISCOVERY_LOCK_POLL_S: Final[float] = 0.1
"""Maximum cancellation delay while another discovery prepares media tools."""

_TTS_GROUP_JOBS: Final[int] = 1
"""File-level limit keeping one episode in synthesis at a time for engines reading line by line."""

_UNRESOLVED_RUN: Final[str] = "The coordinator produced neither a result nor a failure"
"""Failure a run is settled with when its context ended without either outcome."""

_CUSTOM_VOICES_SETTING: Final[str] = "elevenbytes_custom_voices"
"""Preference holding a list the owner edits one voice at a time."""

_DIALOGUE_FONT_SETTING: Final[str] = "dialogue_font_file"
"""Preference naming the owner's dialogue font file, checked before it is saved."""


class ModelAvailability(StrEnum):
    """Session-only availability vocabulary of one catalog model."""

    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ModelProbeResult:
    """Outcome of one explicit connection test, owned by the session alone."""

    alias: str
    availability: ModelAvailability
    checked_at: datetime
    error_class: str = ""


@dataclass(frozen=True, slots=True)
class AutoPresetDraft:
    """Unsaved automatic workflow choices accepted by one plan preview."""

    preset_id: str
    name: str
    products: ProductIntent
    subtitle_source_policy: SubtitleSourcePolicy = SubtitleSourcePolicy.AUTO
    translation_action: TranslationAction = TranslationAction.AUTO
    source_subtitle_language: str | None = None
    subtitle_output_format: SubtitleOutputFormat = SubtitleOutputFormat.PRESERVE

    def to_preset(self) -> AutoPreset:
        """Validate and materialize the immutable planner contract."""
        return AutoPreset(
            preset_id=self.preset_id,
            name=self.name,
            products=self.products,
            subtitle_source_policy=self.subtitle_source_policy,
            translation_action=self.translation_action,
            source_subtitle_language=self.source_subtitle_language,
            subtitle_output_format=self.subtitle_output_format,
        )


@dataclass(frozen=True, slots=True)
class EngineAvailability:
    """Cheap configuration-level engine status suitable for frontends."""

    domain: str
    engine_id: str
    is_available: bool
    reason: str


@dataclass(frozen=True, slots=True)
class EnvironmentSettingStatus:
    """Safe configuration status for one environment-backed setting."""

    setting_id: str
    is_configured: bool
    is_system_override: bool


@dataclass(frozen=True, slots=True)
class TranslationModelOption:
    """One configured-provider model that an interface may select."""

    provider_id: str
    model_id: str
    label: str
    group_id: str


class ExecutionHandlerFactory(Protocol):
    """Build run-scoped handlers after the immutable plan is accepted."""

    def __call__(
        self,
        run_root: Path,
        plan: ExecutionPlan,
        source_groups: Mapping[str, InspectedSourceGroup],
    ) -> TaskHandler:
        """Return one dispatcher whose resources belong to this run."""
        ...


class AppService:
    """Single synchronous application boundary shared by TUI, CLI, and tests."""

    def __init__(  # noqa: PLR0913 - explicit composition-boundary dependencies
        self,
        *,
        workspace_root: Path,
        settings: Settings,
        user_settings: UserSettings,
        inspector: WorkspaceInspector,
        handler_factory: ExecutionHandlerFactory,
        preset_loader: Callable[[], AutoPresetFile] = load_presets,
        preset_saver: Callable[[AutoPresetFile], None] = save_presets,
        settings_store: SettingsStore = update_user_settings,
        doctor_runner: Callable[[Settings | None], Sequence[CheckResult]] = run_doctor,
        setup_runner: Callable[..., Sequence[ResourceResult]] = run_setup,
        catalog_loader: Callable[[], ModelCatalog] = load_model_catalog,
        model_prober: ModelProber | None = None,
        env_file: Path | None = None,
        prepare_workspace: Callable[[DiscoveryResult, CancellationToken], None] | None = None,
        acquisition: AcquisitionService | None = None,
        mal_list: MalList | None = None,
    ) -> None:
        self._workspace_root: Path = workspace_root
        self._settings: Settings = settings
        self._user_settings: UserSettings = deepcopy(user_settings)
        self._inspector: WorkspaceInspector = inspector
        self._handler_factory: ExecutionHandlerFactory = handler_factory
        self._preset_loader: Callable[[], AutoPresetFile] = preset_loader
        self._preset_saver: Callable[[AutoPresetFile], None] = preset_saver
        self._settings_store: SettingsStore = settings_store
        self._doctor_runner: Callable[[Settings | None], Sequence[CheckResult]] = doctor_runner
        self._setup_runner: Callable[..., Sequence[ResourceResult]] = setup_runner
        self._catalog_loader: Callable[[], ModelCatalog] = catalog_loader
        self._model_prober: ModelProber | None = model_prober
        self._env_file: Path = env_file if env_file is not None else env_path()
        self._workspace: InspectedWorkspace | None = None
        self._discovery: DiscoveryIndex = DiscoveryIndex(workspace_root)
        self._workspace_fingerprint: WorkspaceFingerprint | None = None
        self._active_runs: dict[str, EventCancellationToken] = {}
        self._active_groups: dict[str, str] = {}
        self._coordinator: GraphCoordinator | None = None
        self._run_lock: threading.Lock = threading.Lock()
        self._discover_lock: threading.Lock = threading.Lock()
        self._prepare_workspace: Callable[[DiscoveryResult, CancellationToken], None] | None = prepare_workspace
        self._acquisition: AcquisitionService | None = acquisition
        self._mal_list: MalList | None = mal_list
        self._retained_runs: set[str] = set()

    @property
    def acquisition(self) -> AcquisitionService | None:
        """Release search and download hand-off, absent when no torrent client was composed."""
        return self._acquisition

    @property
    def mal_list(self) -> MalList | None:
        """The owner's MyAnimeList list, which only the resident starts."""
        return self._mal_list

    @property
    def media_probe(self) -> MediaProbe:
        """Container probe composed for workspace inspection, shared by the download check."""
        return self._inspector.probe

    @property
    def workspace_root(self) -> Path:
        """The directory every discovered group and planned product lives under."""
        return self._workspace_root

    def discover(
        self,
        *,
        cancel: CancellationToken | None = None,
        changed_paths: Sequence[Path] | None = None,
    ) -> InspectedWorkspace:
        """Inspect the workspace once, reusing unchanged files except a changed path whose probe failed."""
        token: CancellationToken = cancel or NeverCancelledToken()
        while not self._discover_lock.acquire(timeout=_DISCOVERY_LOCK_POLL_S):
            token.raise_if_cancelled()
        try:
            token.raise_if_cancelled()
            discovery: DiscoveryResult = self._discovery.discover(changed_paths)
            self._prepare_tools(discovery, token)
            token.raise_if_cancelled()
            fingerprint: WorkspaceFingerprint = _workspace_fingerprint(discovery)
            unchanged: InspectedWorkspace | None = self._unchanged_workspace(fingerprint, changed_paths or ())
            if unchanged is not None:
                token.raise_if_cancelled()
                return unchanged
            inspected: InspectedWorkspace = self._inspector.inspect(discovery, cancel=token)
            _commit_if_active(token, lambda: self._cache_workspace(inspected, fingerprint))
            return inspected
        finally:
            self._discover_lock.release()

    def _prepare_tools(self, discovery: DiscoveryResult, cancel: CancellationToken) -> None:
        if self._prepare_workspace is None:
            return
        try:
            self._prepare_workspace(discovery, cancel)
        except ExecutionError as error:
            cancel.raise_if_cancelled()
            raise ToolsUnavailableError(context=error.context) from error

    def library_inventory(self, changed_paths: Sequence[Path] | None = None) -> tuple[SourceGroup, ...]:
        """Reconcile ready filenames through the shared index without probing or admitting work."""
        with self._discover_lock:
            return self._discovery.discover(
                changed_paths if changed_paths is not None else (ready_dir(self._workspace_root),)
            ).groups

    def register_external_subtitle(
        self,
        group_id: str,
        path: Path,
        declared_language: str | None,
        *,
        cancel: CancellationToken | None = None,
    ) -> InspectedSourceGroup:
        """Validate one external subtitle and update the cached inspected group."""
        token: CancellationToken = cancel or NeverCancelledToken()
        group: InspectedSourceGroup = self._require_group(group_id)
        updated: InspectedSourceGroup = self._inspector.register_external_subtitle(
            group,
            path,
            declared_language=declared_language,
            cancel=token,
        )
        _commit_if_active(token, lambda: self._replace_group(updated))
        return updated

    def register_external_audio(
        self,
        group_id: str,
        path: Path,
        role: ExternalAudioRole,
        *,
        cancel: CancellationToken | None = None,
    ) -> InspectedSourceGroup:
        """Validate one external audio source and update the cached group."""
        token: CancellationToken = cancel or NeverCancelledToken()
        group: InspectedSourceGroup = self._require_group(group_id)
        updated: InspectedSourceGroup = self._inspector.register_external_audio(
            group,
            path,
            role=role,
            cancel=token,
        )
        _commit_if_active(token, lambda: self._replace_group(updated))
        return updated

    def list_presets(self) -> tuple[AutoPreset, ...]:
        """Return all stored automatic presets without mutating persistence."""
        return self._preset_loader().presets

    def default_preset_id(self) -> str:
        """Return the stable ID of the preset a run applies when none is named."""
        return self._preset_loader().default_preset_id

    def get_preset(self, preset_id: str) -> AutoPreset:
        """Return one stored preset by stable ID."""
        for preset in self.list_presets():
            if preset.preset_id == preset_id:
                return preset
        msg = f"Unknown automatic preset: {preset_id}"
        raise PlanningError(msg)

    def save_preset(self, draft: AutoPresetDraft) -> AutoPreset:
        """Persist one validated draft by replacing the preset with the same ID."""
        preset: AutoPreset = draft.to_preset()
        current: AutoPresetFile = self._preset_loader()
        presets: list[AutoPreset] = list(current.presets)
        for index, existing in enumerate(presets):
            if existing.preset_id == preset.preset_id:
                presets[index] = preset
                break
        else:
            presets.append(preset)
        updated = AutoPresetFile(current.schema_version, tuple(presets), current.default_preset_id)
        self._preset_saver(updated)
        return preset

    def plan_auto(  # noqa: PLR0913 - the recovered target of a finished set stays an explicit planning input
        self,
        group_ids: Sequence[str],
        preset: AutoPreset | AutoPresetDraft,
        *,
        rebuild: RebuildRequest | None = None,
        recipes: RecipePreferences | None = None,
        targets: Mapping[str, WorkflowTarget] | None = None,
        published: frozenset[Path] | None = None,
    ) -> ExecutionPlan:
        """Plan selected groups from a stored or one-shot automatic preset and the persisted target recipes."""
        resolved: AutoPreset = preset.to_preset() if isinstance(preset, AutoPresetDraft) else preset
        settings: RunSettingsSnapshot = self.run_settings()
        return build_auto_plan(
            self._selected_groups(group_ids),
            resolved,
            settings,
            rebuild=rebuild,
            recipes=recipes,
            targets=targets,
            published=published,
            dialogue_font_unusable=_dialogue_font_error(settings.dialogue_font_file) is not None,
        )

    def plan_manual(
        self,
        intents: Sequence[GroupIntent],
        *,
        published: frozenset[Path] | None = None,
    ) -> ExecutionPlan:
        """Plan one independent explicit intent for every selected group."""
        intent_by_group: dict[str, GroupIntent] = {intent.group_id: intent for intent in intents}
        if len(intent_by_group) != len(intents):
            msg = "Manual intent group IDs must be unique"
            raise PlanningError(msg)
        groups: tuple[InspectedSourceGroup, ...] = self._selected_groups(tuple(intent_by_group))
        settings: RunSettingsSnapshot = self.run_settings()
        return build_manual_plan(
            groups,
            intent_by_group,
            settings,
            published=published,
            dialogue_font_unusable=_dialogue_font_error(settings.dialogue_font_file) is not None,
        )

    def replan(
        self,
        groups: Sequence[InspectedSourceGroup],
        saved: ExecutionPlan,
        *,
        done: tuple[PlanTask, ...] = (),
        rebuild: RebuildRequest | None = None,
        published: frozenset[Path] | None = None,
    ) -> ExecutionPlan:
        """Plan the saved intents of an unfinished run again under the current settings, knowing its *done* steps."""
        settings: RunSettingsSnapshot = self.run_settings()
        return build_replan(
            groups,
            saved,
            settings,
            done=done,
            rebuild=rebuild,
            published=published,
            dialogue_font_unusable=_dialogue_font_error(settings.dialogue_font_file) is not None,
        )

    def execute(self, plan: ExecutionPlan, sink: RunEventSink) -> RunResult:
        """Execute one accepted immutable plan and wait for its complete result."""
        handle: RunHandle = self.submit_plan(plan, sink, origin=RequestOrigin.USER)
        try:
            return handle.result()
        except BaseException:
            handle.cancel()
            with suppress(Exception):
                handle.result()
            raise

    def submit_plan(  # noqa: PLR0913
        self,
        plan: ExecutionPlan,
        sink: RunEventSink,
        *,
        origin: RequestOrigin,
        run_id: str | None = None,
        automatic: bool = False,
        journal: RunJournal | None = None,
        resume: bool = False,
    ) -> RunHandle:
        """Hand one accepted plan to the shared coordinator without waiting for it."""
        if not plan.can_execute:
            msg = "A plan with blocking problems cannot be executed"
            raise ExecutionError(msg)
        if resume and journal is None:
            msg = "Resuming a run requires its verified checkpoint"
            raise ExecutionError(msg)
        identity: str = run_id if run_id is not None else f"run-{token_hex(8)}"
        cancel = EventCancellationToken()
        group_ids: tuple[str, ...] = tuple(item.group_id for item in plan.groups)
        self._claim_run(identity, cancel, group_ids)
        try:
            return self._start_run(
                plan, sink, identity, cancel, origin, automatic=automatic, journal=journal, resume=resume
            )
        except BaseException:
            self._release_run(identity)
            raise

    def cancel(self, run_id: str) -> bool:
        """Request cancellation only when *run_id* is one of the active local runs."""
        with self._run_lock:
            cancel: EventCancellationToken | None = self._active_runs.get(run_id)
        if cancel is None:
            return False
        cancel.cancel()
        return True

    def active_run_ids(self) -> tuple[str, ...]:
        """Return every run this service still owns a tmp directory for."""
        with self._run_lock:
            return tuple(self._active_runs)

    def set_background_admission(self, enabled: bool) -> None:
        """Allow or hold back admission of tasks belonging to background requests."""
        self._graph_coordinator().set_background_admission(enabled)

    def close(self) -> None:
        """Cancel unfinished runs and release the coordinator's worker threads."""
        with self._run_lock:
            coordinator: GraphCoordinator | None = self._coordinator
            self._coordinator = None
        if coordinator is not None:
            coordinator.close()

    def drain(self) -> None:
        """Interrupt active tasks and retain unfinished runs for recovery."""
        self._graph_coordinator().drain()

    def pause_runs(self) -> None:
        """Finish active tasks and hold the remaining graphs so a resume can restore them."""
        self._graph_coordinator().pause()

    def resume_runs(self) -> None:
        """Admit graph tasks again after a pause."""
        self._graph_coordinator().resume()

    def pause_run(self, run_id: str) -> None:
        """Let the active tasks of one run finish and end it paused, so it resumes under a new plan."""
        self._graph_coordinator().pause_run(run_id)

    def retain_runs(self, run_ids: Sequence[str]) -> None:
        """Protect durable unfinished requests from orphaned-tmp cleanup."""
        with self._run_lock:
            self._retained_runs.update(run_ids)

    def _start_run(  # noqa: PLR0913
        self,
        plan: ExecutionPlan,
        sink: RunEventSink,
        run_id: str,
        cancel: EventCancellationToken,
        origin: RequestOrigin,
        *,
        automatic: bool,
        journal: RunJournal | None = None,
        resume: bool = False,
    ) -> RunHandle:
        with self._run_lock:
            protected: tuple[str, ...] = (*self._active_runs, *self._retained_runs)
        cleanup_orphaned_tmp(self._workspace_root, active_run_ids=protected)
        source_groups: dict[str, InspectedSourceGroup] = {
            group.group_id: group for group in self._selected_groups(tuple(item.group_id for item in plan.groups))
        }
        run_root: Path = run_tmp_dir(self._workspace_root, run_id)
        session = RunSession(run_root, resume=resume)
        session.__enter__()
        try:
            handler: TaskHandler = self._handler_factory(run_root, plan, source_groups)
        except BaseException:
            session.__exit__(None, None, None)
            raise
        try:
            submitted: RunHandle = self._graph_coordinator().submit(
                RunRequest(
                    run_id=run_id,
                    plan=plan,
                    session=session,
                    handler=handler,
                    cancel=cancel,
                    events=sink,
                    origin=origin,
                    automatic=automatic,
                    journal=journal,
                )
            )
        except BaseException:
            _close_handler(handler)
            session.__exit__(None, None, None)
            raise
        handle = RunHandle(run_id, submitted.cancel)
        threading.Thread(
            target=self._finish_run,
            args=(submitted, handle, session, handler, journal),
            daemon=True,
        ).start()
        return handle

    def _finish_run(
        self,
        submitted: RunHandle,
        handle: RunHandle,
        session: RunSession,
        handler: TaskHandler,
        journal: RunJournal | None = None,
    ) -> None:
        result: RunResult | None = None
        failure: BaseException | None = None
        try:
            result = submitted.result()
        except BaseException as error:  # noqa: BLE001 - one boundary forwarding any coordinator fault
            failure = error
        try:
            _close_handler(handler)
            if (result is not None and result.paused) or (
                journal is not None and (result is None or not result.succeeded)
            ):
                session.preserve()
                self.retain_runs((handle.run_id,))
            _close_session(session, failure)
            if result is not None and session.cleanup_warnings:
                result = replace(result, warnings=(*result.warnings, *session.cleanup_warnings))
        finally:
            self._release_run(handle.run_id)
            _settle(handle, result, failure)

    def _graph_coordinator(self) -> GraphCoordinator:
        with self._run_lock:
            if self._coordinator is None:
                self._coordinator = GraphCoordinator(self.run_settings)
            return self._coordinator

    def settings_catalog(self, draft: SettingsDraft | None = None) -> tuple[SettingSpec, ...]:
        """Return fields active for saved or explicitly supplied draft selections."""
        preferences: UserSettings = deepcopy(draft) if draft is not None else self.settings_snapshot()
        return setting_catalog(SettingCatalogContext.from_user_settings(preferences))

    def current_settings(self) -> Settings:
        """Return the environment settings that the next run must use."""
        with self._run_lock:
            return self._settings

    def environment_statuses(self) -> Mapping[str, bool]:
        """Return environment-only availability without exposing configured values."""
        return {
            spec.setting_id: bool(getattr(self._settings, spec.setting_id, ""))
            for spec in self.settings_catalog()
            if spec.is_secret or not hasattr(self._user_settings, spec.setting_id)
        }

    def environment_setting_statuses(self) -> tuple[EnvironmentSettingStatus, ...]:
        """Return safe source-aware statuses for environment-backed settings."""
        statuses: Mapping[str, bool] = self.environment_statuses()
        return tuple(
            EnvironmentSettingStatus(
                setting_id=setting_id,
                is_configured=is_configured,
                is_system_override=_has_system_override(setting_id),
            )
            for setting_id, is_configured in statuses.items()
        )

    def engine_availability(self, *, require_selected_model: bool = True) -> tuple[EngineAvailability, ...]:
        """Describe configured engine readiness without creating provider clients."""
        engines: tuple[tuple[str, str], ...] = (
            *(("translation", engine_id) for engine_id in available_translation_engine_ids()),
            *(("tts", engine_id) for engine_id in available_tts_engine_ids()),
            *(("llm", engine_id) for engine_id in available_llm_engine_ids()),
        )
        statuses: list[EngineAvailability] = []
        for domain, engine_id in engines:
            secret_id: str | None = _ENGINE_SECRETS.get((domain, engine_id))
            available: bool = secret_id is None or bool(getattr(self._settings, secret_id, ""))
            reason: str = "ready" if available else f"missing {secret_id}; configure environment or open Tools"
            if domain == "llm" and engine_id == "openai_compatible":
                available = bool(self._settings.openai_compatible_base_url.strip())
                reason = (
                    "ready" if available else "missing openai_compatible_base_url; configure environment or open Tools"
                )
            if available and domain == "llm" and engine_id == _PALANTIR_ENGINE_ID:
                available, reason = self._palantir_readiness(require_selected_model=require_selected_model)
            statuses.append(EngineAvailability(domain, engine_id, available, reason))
        return tuple(statuses)

    def translation_model_options(self) -> tuple[TranslationModelOption, ...]:
        """Return exact model choices grouped by configured LLM provider."""
        available: frozenset[str] = frozenset(
            status.engine_id
            for status in self.engine_availability(require_selected_model=False)
            if status.domain == "llm" and status.is_available
        )
        preferences: UserSettings = self.settings_snapshot()
        options: list[TranslationModelOption] = []
        for provider_id in available_llm_engine_ids():
            if provider_id not in available or provider_id == _PALANTIR_ENGINE_ID:
                continue
            model_ids: tuple[str, ...] = suggested_model_ids(provider_id)
            if preferences.llm_provider == provider_id:
                current: str = preferences.llm_provider_model_id.strip()
                if self._valid_custom_model_id(current) and current not in model_ids:
                    model_ids = (*model_ids, current)
            options.extend(
                TranslationModelOption(
                    provider_id=provider_id,
                    model_id=model_id,
                    label=model_id,
                    group_id=provider_id,
                )
                for model_id in model_ids
            )
        if _PALANTIR_ENGINE_ID in available:
            options.extend(self._palantir_model_options())
        return tuple(options)

    def model_catalog(self) -> ModelCatalog:
        """Return the built-in list of Palantir providers and models."""
        return self._catalog_loader()

    def probe_model(self, alias: str) -> ModelProbeResult:
        """Run one explicit connection test for one catalog alias."""
        try:
            config: LlmConfig = self._palantir_config(alias)
            self._prober()(config)
        except AniShiftError as error:
            error_class: str = type(error).__name__
            logger.warning(
                "Model probe failed",
                alias=alias,
                error_class=error_class,
                error_code=error.context.code.value,
            )
            return ModelProbeResult(
                alias=alias,
                availability=ModelAvailability.ERROR,
                checked_at=datetime.now(UTC),
                error_class=error_class,
            )
        logger.info("Model probe verified", alias=alias)
        return ModelProbeResult(
            alias=alias,
            availability=ModelAvailability.VERIFIED,
            checked_at=datetime.now(UTC),
        )

    def elevenreader_session(self) -> SessionRecord | None:
        """Return the last saved ElevenReader session check, or None when none was saved."""
        return read_session(elevenreader_dir())

    def elevenreader_sign_in(self) -> SignInOutcome:
        """Open a plain Chrome window on the ElevenReader library for the owner to sign in, without waiting for it."""
        return sign_in(elevenreader_dir())

    def elevenreader_sign_out(self) -> SignOutOutcome:
        """Delete only the ElevenReader cookies and site data unless a browser uses the profile."""
        return asyncio.run(sign_out(elevenreader_dir()))

    def settings_snapshot(self) -> SettingsDraft:
        """Return a detached mutable copy that cannot affect an active plan."""
        with self._run_lock:
            return deepcopy(self._user_settings)

    def run_settings(self) -> RunSettingsSnapshot:
        """Return the validated settings that the next plan and every task starting now use."""
        with self._run_lock:
            preferences: UserSettings = deepcopy(self._user_settings)
            settings: Settings = self._settings
        return replace(_run_settings_snapshot(preferences), missing_keys=_missing_keys(preferences, settings))

    def save_settings(self, draft: SettingsDraft) -> UserSettings:
        """Validate and persist an explicit detached settings draft."""
        validated: UserSettings = deepcopy(draft)
        validated.__post_init__()
        return self._store_preferences(lambda stored: _overwrite_preferences(stored, validated))

    def update_setting(self, setting_id: str, value: SettingValue) -> UserSettings:
        """Change one active preference in the stored file as a single all-or-nothing transaction."""
        shown: UserSettings = self.settings_snapshot()
        spec: SettingSpec = self._editable_spec(setting_id, shown)
        spec.validate_value(value)
        font_error: SubtitleError | None = (
            _dialogue_font_error(value) if setting_id == _DIALOGUE_FONT_SETTING and isinstance(value, str) else None
        )
        if font_error is not None:
            msg = "Dialogue font file is unusable"
            raise ValueError(msg) from font_error
        return self._store_preferences(lambda stored: self._apply_edit(stored, shown, setting_id, value))

    def _apply_edit(self, stored: UserSettings, shown: UserSettings, setting_id: str, value: SettingValue) -> None:
        chosen: tuple[str, str, str] = (stored.tts_engine, stored.tts_provider_model_id, stored.tts_voice_id)
        in_profile: bool = setting_id.startswith("tts_profile.")
        if in_profile:
            stored.tts_engine, stored.tts_provider_model_id = shown.tts_engine, shown.tts_provider_model_id
            stored.tts_voice_id = shown.tts_voice_id
        spec: SettingSpec = self._editable_spec(setting_id, stored)
        spec.validate_value(value)
        if setting_id == _CUSTOM_VOICES_SETTING:
            value = _merged_voices(shown.elevenbytes_custom_voices, value, stored.elevenbytes_custom_voices)
        assign_setting_value(stored, spec, value)
        if in_profile:
            stored.tts_engine, stored.tts_provider_model_id, stored.tts_voice_id = chosen

    def _store_preferences(self, change: Callable[[UserSettings], None]) -> UserSettings:
        read: list[UserSettings] = []

        def apply(stored: UserSettings) -> None:
            read.append(deepcopy(stored))
            change(stored)

        try:
            saved: UserSettings = self._settings_store(self.settings_snapshot(), apply)
        except ConfigError, TypeError, ValueError:
            if read:
                self._use_preferences(read[0])
            raise
        self._use_preferences(saved)
        return deepcopy(saved)

    def select_translation_model(self, provider_id: str, model_id: str) -> UserSettings:
        """Select a configured provider and a catalog alias or explicit model ID atomically."""
        model_id = model_id.strip()
        available: frozenset[str] = frozenset(
            status.engine_id
            for status in self.engine_availability(require_selected_model=False)
            if status.domain == "llm" and status.is_available
        )
        allowed: bool = provider_id in available and self._valid_custom_model_id(model_id)
        if provider_id == _PALANTIR_ENGINE_ID:
            allowed = provider_id in available and model_id in {
                option.model_id for option in self._palantir_model_options()
            }
        if not allowed:
            context = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message="Unavailable translation provider or invalid model identifier",
                suggestion="Configure the provider and select a listed model or enter its model ID",
            )
            raise ConfigError(context=context)

        def choose(stored: UserSettings) -> None:
            stored.llm_provider = provider_id
            stored.llm_provider_model_id = model_id

        return self._store_preferences(choose)

    def _valid_custom_model_id(self, model_id: str) -> bool:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]*(?:/[A-Za-z0-9][A-Za-z0-9._:-]*)*", model_id) is None:
            return False
        if re.match(r"[A-Za-z]:", model_id) or any(part in {".", ".."} for part in model_id.split("/")):
            return False
        settings: Settings = self.current_settings()
        secrets: set[str] = set()
        for name in Settings.model_fields:
            if name.endswith("_api_keys"):
                secrets.update(getattr(settings, name))
            elif name.endswith("_api_key") or (name.startswith("palantir_") and "token" in name):
                secrets.add(getattr(settings, name))
        return model_id not in secrets

    def reset_settings(self) -> UserSettings:
        """Restore persisted panel preferences without touching secrets or presets."""

        def restore(stored: UserSettings) -> None:
            defaults: UserSettings = UserSettings()
            defaults.palantir_enrollment_base_url = stored.palantir_enrollment_base_url
            defaults.palantir_fallback_enrollment_base_url = stored.palantir_fallback_enrollment_base_url
            _overwrite_preferences(stored, defaults)

        return self._store_preferences(restore)

    def update_secret(self, setting_id: str, value: str | None) -> None:
        """Store, clear, or remove one environment secret in the ``.env`` file."""
        spec: SettingSpec = self._secret_spec(setting_id)
        update_env_value(_env_variable(spec.setting_id), value, path=self._env_file)
        self._reload_settings()

    def api_key_count(self, setting_id: str) -> int:
        """Return how many keys one LLM provider has, without exposing them."""
        return len(self._api_keys(setting_id))

    def add_api_key(self, setting_id: str, key: str) -> None:
        """Append one key to the end of an LLM provider's ordered key list in ``.env``."""
        keys: tuple[str, ...] = self._api_keys(setting_id)
        candidate: str = key.strip()
        if not candidate or API_KEY_LIST_SEPARATOR in candidate:
            context = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"API key for {setting_id} is empty or contains a comma",
                suggestion="Paste exactly one key",
            )
            raise ConfigError(context=context)
        if candidate in keys:
            return
        self._edit_api_keys(setting_id, lambda stored: stored if candidate in stored else (*stored, candidate))

    def remove_api_key(self, setting_id: str, index: int) -> None:
        """Remove the key at *index* from an LLM provider's ordered key list in ``.env``."""
        keys: tuple[str, ...] = self._api_keys(setting_id)
        if not 0 <= index < len(keys):
            context = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"API key {index + 1} of {setting_id} does not exist",
                suggestion="Pick one of the listed keys",
            )
            raise ConfigError(context=context)
        removed: str = keys[index]
        self._edit_api_keys(setting_id, lambda stored: tuple(key for key in stored if key != removed))

    def update_environment_setting(self, setting_id: str, value: str | None) -> None:
        """Persist one non-secret environment-backed setting atomically."""
        spec: SettingSpec = self._environment_setting_spec(setting_id)
        if value is not None:
            spec.validate_value(value)
        update_env_value(_env_variable(spec.setting_id), value, path=self._env_file)
        self._reload_settings()

    def reload_preferences(self) -> None:
        """Re-read the panel preferences and the environment file, keeping what an unreadable file cannot give."""
        preferences: UserSettings = load_user_settings(self.settings_snapshot())
        reloaded: Settings = Settings(_env_file=self._env_file)
        with self._run_lock:
            self._settings = reloaded
        self._use_preferences(preferences)

    def _use_preferences(self, preferences: UserSettings) -> None:
        with self._run_lock:
            self._user_settings = deepcopy(preferences)
            coordinator: GraphCoordinator | None = self._coordinator
        if coordinator is not None:
            coordinator.refresh()

    def reload_environment(self) -> Mapping[str, bool]:
        """Re-read the environment file and report which env settings are configured."""
        self._reload_settings()
        return self.environment_statuses()

    def doctor(self) -> tuple[CheckResult, ...]:
        """Return every technical diagnostic through the shared setup API."""
        return tuple(self._doctor_runner(self._settings))

    def setup(self, *, force: bool = False) -> tuple[ResourceResult, ...]:
        """Install configured external resources without exposing setup internals."""
        return tuple(self._setup_runner(force=force, show_progress=False))

    def _editable_spec(self, setting_id: str, candidate: UserSettings) -> SettingSpec:
        spec: SettingSpec | None = next(
            (item for item in self.settings_catalog(candidate) if item.setting_id == setting_id),
            None,
        )
        if spec is None or spec.is_secret or not setting_is_persisted(spec):
            unknown = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"Unknown editable setting: {setting_id}",
                suggestion="Pick one of the settings the catalog reports for the current selections",
            )
            raise ConfigError(context=unknown)
        if not setting_is_active(spec, candidate):
            inactive = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"Setting is not active for the current selections: {setting_id}",
                suggestion="Change the engine or provider this setting depends on first",
            )
            raise ConfigError(context=inactive)
        return spec

    def _secret_spec(self, setting_id: str) -> SettingSpec:
        spec: SettingSpec | None = next(
            (item for item in self.settings_catalog() if item.setting_id == setting_id and item.is_secret),
            None,
        )
        if spec is None or setting_id not in Settings.model_fields:
            unknown = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"Unknown environment secret: {setting_id}",
                suggestion="Pick one of the secret settings the catalog reports",
            )
            raise ConfigError(context=unknown)
        return spec

    def _api_keys(self, setting_id: str) -> tuple[str, ...]:
        self._secret_spec(setting_id)
        keys: object = getattr(self._settings, setting_id)
        if not isinstance(keys, tuple):
            context = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"Environment secret holds a single key: {setting_id}",
                suggestion="Use the key editor of this connection",
            )
            raise ConfigError(context=context)
        return tuple(str(key) for key in keys)

    def _edit_api_keys(self, setting_id: str, change: Callable[[tuple[str, ...]], tuple[str, ...]]) -> None:
        def value() -> str | None:
            self._reload_settings()
            keys: tuple[str, ...] = change(self._api_keys(setting_id))
            return API_KEY_LIST_SEPARATOR.join(keys) if keys else None

        edit_env_value(_env_variable(setting_id), value, path=self._env_file)
        self._reload_settings()

    def _environment_setting_spec(self, setting_id: str) -> SettingSpec:
        spec: SettingSpec | None = next(
            (
                item
                for item in self.settings_catalog()
                if item.setting_id == setting_id
                and not item.is_secret
                and not setting_is_persisted(item)
                and item.setting_id in Settings.model_fields
            ),
            None,
        )
        if spec is None:
            context = ErrorContext(
                code=ErrorCode.CONFIG_INVALID,
                message=f"Unknown environment setting: {setting_id}",
                suggestion="Pick one of the environment settings reported by the catalog",
            )
            raise ConfigError(context=context)
        return spec

    def _reload_settings(self) -> None:
        reloaded: Settings = Settings(_env_file=self._env_file)
        with self._run_lock:
            self._settings = reloaded

    def _selected_groups(self, group_ids: Sequence[str]) -> tuple[InspectedSourceGroup, ...]:
        requested: tuple[str, ...] = tuple(group_ids)
        if not requested or len(requested) != len(set(requested)):
            msg = "Selected group IDs must be non-empty and unique"
            raise PlanningError(msg)
        workspace: InspectedWorkspace = self._require_workspace()
        by_id: dict[str, InspectedSourceGroup] = {group.group_id: group for group in workspace.groups}
        try:
            return tuple(by_id[group_id] for group_id in requested)
        except KeyError as error:
            msg = f"Unknown inspected source group: {error.args[0]}"
            raise PlanningError(msg) from error

    def _require_group(self, group_id: str) -> InspectedSourceGroup:
        return self._selected_groups((group_id,))[0]

    def _require_workspace(self) -> InspectedWorkspace:
        with self._run_lock:
            workspace: InspectedWorkspace | None = self._workspace
        if workspace is None:
            msg = "Discover the workspace before planning or registering external files"
            raise PlanningError(msg)
        return workspace

    def _replace_group(self, updated: InspectedSourceGroup) -> None:
        workspace: InspectedWorkspace = self._require_workspace()
        groups: tuple[InspectedSourceGroup, ...] = tuple(
            updated if group.group_id == updated.group_id else group for group in workspace.groups
        )
        with self._run_lock:
            self._workspace = replace(workspace, groups=groups)

    def _cache_workspace(self, inspected: InspectedWorkspace, fingerprint: WorkspaceFingerprint) -> None:
        with self._run_lock:
            self._workspace = inspected
            self._workspace_fingerprint = fingerprint

    def _unchanged_workspace(
        self, fingerprint: WorkspaceFingerprint, changed_paths: Sequence[Path]
    ) -> InspectedWorkspace | None:
        with self._run_lock:
            known: InspectedWorkspace | None = self._workspace
            if self._workspace_fingerprint != fingerprint or (
                known is not None and (known.pending_paths or set(known.unread_paths) & set(changed_paths))
            ):
                return None
            return known

    def _palantir_readiness(self, *, require_selected_model: bool = True) -> tuple[bool, str]:
        preferences: UserSettings = self.settings_snapshot()
        if not preferences.palantir_enrollment_base_url.strip():
            return False, "missing palantir_enrollment_base_url; set the enrollment address in Tools"
        catalog: ModelCatalog = self.model_catalog()
        alias: str = preferences.llm_provider_model_id.strip()
        if require_selected_model and preferences.llm_provider == _PALANTIR_ENGINE_ID and alias not in catalog.models:
            return False, "translation model alias is absent from the catalog; select one again"
        return True, "ready"

    def _palantir_model_options(self) -> tuple[TranslationModelOption, ...]:
        catalog: ModelCatalog = self.model_catalog()
        options: list[TranslationModelOption] = []
        for entry in catalog.models.values():
            provider: ProviderEntry = catalog.providers[entry.provider_id]
            options.append(
                TranslationModelOption(
                    provider_id=_PALANTIR_ENGINE_ID,
                    model_id=entry.alias,
                    label=f"{entry.label} · {entry.model_id}",
                    group_id=f"palantir:{provider.protocol.value}",
                ),
            )
        return tuple(options)

    def _palantir_config(self, alias: str) -> LlmConfig:
        from anishift.application.runtime import palantir_llm_config  # noqa: PLC0415 - avoids an import cycle

        preferences: UserSettings = self.settings_snapshot()
        return palantir_llm_config(
            self.model_catalog(),
            alias,
            enrollment_base_url=preferences.palantir_enrollment_base_url,
            token=self.current_settings().palantir_token,
            fallback_enrollment_base_url=preferences.palantir_fallback_enrollment_base_url,
            fallback_token=self.current_settings().palantir_secondary_token,
        )

    def _prober(self) -> ModelProber:
        if self._model_prober is not None:
            return self._model_prober
        from anishift.application.runtime import probe_palantir_model  # noqa: PLC0415 - avoids an import cycle

        return probe_palantir_model

    def _claim_run(self, run_id: str, cancel: EventCancellationToken, group_ids: tuple[str, ...]) -> None:
        with self._run_lock:
            busy: bool = run_id in self._active_runs or any(group_id in self._active_groups for group_id in group_ids)
            if busy:
                context = ErrorContext(
                    code=ErrorCode.IO_ERROR,
                    message="Another AniShift workflow is already active",
                )
                raise RunConflictError(context=context)
            self._active_runs[run_id] = cancel
            self._active_groups.update(dict.fromkeys(group_ids, run_id))

    def _release_run(self, run_id: str) -> None:
        with self._run_lock:
            self._active_runs.pop(run_id, None)
            for group_id in tuple(self._active_groups):
                if self._active_groups[group_id] == run_id:
                    del self._active_groups[group_id]


def _env_variable(setting_id: str) -> str:
    prefix: str = Settings.model_config.get("env_prefix", "")
    return f"{prefix}{setting_id}".upper()


def _has_system_override(setting_id: str) -> bool:
    if _env_variable(setting_id) in os.environ:
        return True
    return setting_id == "palantir_token" and PALANTIR_TOKEN_COMPAT_ENV_VAR in os.environ


def _tts_allowed_voice_ids(preferences: UserSettings) -> tuple[str, ...]:
    """Return the voices the chosen engine really offers, empty where only the provider knows them."""
    if preferences.tts_engine == "edge":
        return (MAREK_VOICE_ID, ZOFIA_VOICE_ID)
    if preferences.tts_engine == "elevenbytes":
        custom: tuple[str, ...] = tuple(voice.voice_id for voice in preferences.elevenbytes_custom_voices)
        return (DALLIN_VOICE_ID, *dict.fromkeys(item for item in custom if item != DALLIN_VOICE_ID))
    if preferences.tts_engine == "elevenreader":
        return tuple(voice.voice_id for voice in VOICES.values())
    return ()


def _overwrite_preferences(target: UserSettings, source: UserSettings) -> None:
    for item in fields(UserSettings):
        setattr(target, item.name, deepcopy(getattr(source, item.name)))


def _merged_voices(
    shown: Sequence[CustomVoiceSetting], edited: SettingValue, stored: Sequence[CustomVoiceSetting]
) -> SettingValue:
    """Apply what the window added, changed and removed to the stored voices, keeping the voices it never showed."""
    if list(shown) == list(stored) or not isinstance(edited, tuple):
        return edited
    wanted: tuple[CustomVoiceSetting, ...] = tuple(item for item in edited if isinstance(item, CustomVoiceSetting))
    before: dict[str, CustomVoiceSetting] = {item.alias.casefold(): item for item in shown}
    changed: dict[str, CustomVoiceSetting] = {
        item.alias.casefold(): item for item in wanted if before.get(item.alias.casefold()) != item
    }
    removed: set[str] = set(before) - {item.alias.casefold() for item in wanted}
    merged: list[CustomVoiceSetting] = [
        changed.pop(item.alias.casefold(), item) for item in stored if item.alias.casefold() not in removed
    ]
    return (*merged, *changed.values())


def _dialogue_font_error(font_file: str) -> SubtitleError | None:
    """Return why a configured dialogue font file cannot be used, or None when it can or none is configured."""
    if not font_file:
        return None
    try:
        DialogueFont.from_file(Path(font_file))
    except SubtitleError as error:
        return error
    return None


def _missing_keys(preferences: UserSettings, settings: Settings) -> frozenset[TaskKind]:
    """Return the task kinds whose chosen engine needs a secret that *settings* do not hold."""
    translator: tuple[str, str] = (
        ("llm", preferences.llm_provider)
        if preferences.translation_engine == "llm"
        else ("translation", preferences.translation_engine)
    )
    engines: dict[TaskKind, tuple[str, str]] = {
        TaskKind.TRANSLATE_SUBTITLES: translator,
        TaskKind.SYNTHESIZE_SPEECH: ("tts", preferences.tts_engine),
    }
    return frozenset(
        kind
        for kind, engine in engines.items()
        if engine in _ENGINE_SECRETS and not getattr(settings, _ENGINE_SECRETS[engine])
    )


def _run_settings_snapshot(preferences: UserSettings) -> RunSettingsSnapshot:
    profile = preferences.active_tts_profile
    request_concurrency: int = profile.concurrency or 1
    return RunSettingsSnapshot(
        translation_profile_id=preferences.translation_engine,
        translation_max_retries=preferences.translation_max_retries,
        translation_concurrency=preferences.translation_concurrency,
        llm_profile_id=preferences.llm_provider,
        llm_max_concurrency=preferences.llm_max_concurrency,
        tts_profile_id=preferences.tts_engine,
        tts_max_retries=preferences.tts_max_retries,
        tts_group_jobs=request_concurrency if is_document_engine(preferences.tts_engine) else _TTS_GROUP_JOBS,
        tts_request_concurrency=request_concurrency,
        composition_profile_id=preferences.composition_quality_preset,
        processing_order_policy=ProcessingOrderPolicy(preferences.processing_order_policy),
        audio_output_profile=preferences.tts_output_profile,
        subtitle_language_priority=preferences.subtitle_language_priority,
        audio_language_priority=preferences.audio_language_priority,
        tts_is_network=preferences.tts_engine != "sapi",
        dialogue_font_file=preferences.dialogue_font_file,
        sign_narration=preferences.sign_narration,
        sign_speed_up_percent=preferences.sign_speed_up_percent,
        llm_credential_mode=preferences.api_key_mode,
        palantir_enrollment_base_url=preferences.palantir_enrollment_base_url,
        palantir_fallback_enrollment_base_url=preferences.palantir_fallback_enrollment_base_url,
        translation_chunk_chars=preferences.translation_chunk_chars,
        translation_batch_size=preferences.translation_batch_size,
        llm_model_id=preferences.llm_provider_model_id,
        llm_temperature=preferences.llm_temperature,
        llm_top_p=preferences.llm_top_p,
        llm_max_output_tokens=preferences.llm_max_output_tokens,
        llm_translation_style=preferences.llm_translation_style,
        tts_model_id=preferences.tts_provider_model_id,
        tts_voice_id=preferences.resolved_tts_voice_id,
        tts_voice_missing=preferences.tts_voice_missing,
        tts_allowed_voice_ids=_tts_allowed_voice_ids(preferences),
        tts_native_rate=profile.native_rate,
        tts_native_volume=profile.native_volume,
        tts_native_pitch=profile.native_pitch,
        tts_engine_options=tuple(sorted(profile.engine_options.items())),
        tts_vpn_enabled=preferences.elevenbytes_vpn_enabled,
        tts_postprocess_tempo=profile.postprocess_tempo,
        audio_bitrate=preferences.tts_output_bitrate,
        narrator_over_source_lu=preferences.narrator_over_source_lu,
        voice_mix_offset_db=profile.voice_mix_offset_db,
        original_gain_db=preferences.original_gain_db,
    )


def _close_handler(handler: TaskHandler) -> None:
    close: object = getattr(handler, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception:  # noqa: BLE001 - a handler that cannot close must not strand the run
        logger.warning("A task handler failed to close", handler_type=type(handler).__name__)


def _close_session(session: RunSession, failure: BaseException | None) -> None:
    try:
        if failure is None:
            session.__exit__(None, None, None)
        else:
            session.__exit__(type(failure), failure, failure.__traceback__)
    except Exception:  # noqa: BLE001 - a session that cannot close must not strand the run
        logger.warning("A run session failed to close")


def _settle(handle: RunHandle, result: RunResult | None, failure: BaseException | None) -> None:
    if failure is not None:
        handle.fail(failure)
        return
    if result is not None:
        handle.resolve(result)
        return
    handle.fail(ExecutionError(_UNRESOLVED_RUN))


def _workspace_fingerprint(discovery: DiscoveryResult) -> WorkspaceFingerprint:
    return tuple(path_stamp(artifact.path) for group in discovery.groups for artifact in group.artifacts)


def _commit_if_active(token: CancellationToken, action: Callable[[], None]) -> None:
    if isinstance(token, EventCancellationToken):
        if token.commit_if_active(action):
            return
        token.raise_if_cancelled()
    token.raise_if_cancelled()
    action()
