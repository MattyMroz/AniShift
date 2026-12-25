from __future__ import annotations

import itertools
import json
import subprocess
import threading
import wave
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import Mock

import deepl
import httpx
import pytest
from conftest import HANG_GUARD_S, requires_binaries
from fakes import FakeMediaProbe
from loguru import logger as loguru_logger
from pysubs2 import SSAEvent, SSAFile
from test_automation import _await, _owned, _request
from test_composition_handler import FFMPEG, FFPROBE, _Composer
from test_notification import _notifications, _reconcile_automatic

from anishift.application import episode_fonts
from anishift.application.artifacts import Artifact, ArtifactKind, ArtifactLifetime, ArtifactState, SourceGroup
from anishift.application.audio_handler import AudioTaskHandler
from anishift.application.cancellation import CancellationToken, NeverCancelledToken
from anishift.application.composition_handler import CompositionTaskHandler
from anishift.application.control import TEMPORARY_FAILURES, AutomationPolicy, RequestState, WatchState
from anishift.application.control_views import LibrarySet
from anishift.application.events import RunEvent, RunEventKind, WorkerNotification
from anishift.application.extraction_handler import LegacyExtractionAdapter
from anishift.application.handlers import (
    ExecutionHandlers,
    ExtractionTaskHandler,
    PublishTaskHandler,
    SubtitleTaskHandler,
    TranslationTaskHandler,
)
from anishift.application.inspection import InspectedSourceGroup, WorkspaceInspector
from anishift.application.intents import (
    AutoPreset,
    BurnSubtitleProduct,
    GroupIntent,
    MkvTrackProduct,
    Mp4AudioSource,
    ProductIntent,
    ProductKind,
    RequestOrigin,
    RunMode,
)
from anishift.application.planner import plan_auto, plan_manual, replan
from anishift.application.planning import (
    ExecutionPlan,
    GroupPlan,
    PlanTask,
    ProcessingOrderPolicy,
    RunSettingsSnapshot,
    TaskKind,
    TaskState,
)
from anishift.application.ready import ReadyStore
from anishift.application.recovery import CHECKPOINT_VERSION, RunJournal
from anishift.application.results import DISPLAYED_ABSENCE_NOTE, ArtifactSnapshot, GroupStatus, RunResult, TaskResult
from anishift.application.scheduler import GraphCoordinator, GraphScheduler, RunRequest
from anishift.application.scheduler_runtime import ArtifactStore
from anishift.application.service import AppService
from anishift.application.sessions import RunSession
from anishift.application.sign_narration import load_sign_candidates
from anishift.application.task_paths import task_staging_path
from anishift.application.translation_handler import (
    displayed_lines,
    spoken_lines,
    translated_texts,
)
from anishift.application.tts_handler import TtsTaskHandler
from anishift.application.watch_state import WatchStateStore
from anishift.config.presets import AutoPresetFile
from anishift.config.settings import Settings
from anishift.config.user_settings import UserSettings
from anishift.errors import AniShiftError, ErrorCode, ErrorContext, ExecutionError
from anishift.platform.binaries import Binary
from anishift.platform.local_control import ControlResponse
from anishift.services.audio import AudioRenderRequest, AudioRenderResult, AudioRenderStatus
from anishift.services.composition import CompositionConfig, CompositionService
from anishift.services.extraction import (
    ExtractionError,
    ExtractionRequest,
    ExtractionResult,
    LegacyExtractionResult,
    MediaInfo,
    TrackSelection,
)
from anishift.services.fonts import FontIndex
from anishift.services.subtitles import (
    DisplayedLine,
    SpokenLine,
    SubtitleSplit,
    TranslatedLayout,
    layout_translated,
    load_subtitles,
    split_subtitles,
)
from anishift.services.subtitles.text import visible_text, visible_verses
from anishift.services.translation.config import TranslationConfig
from anishift.services.translation.engines.deepl.config import DeeplConfig
from anishift.services.translation.engines.deepl.service import DeeplService
from anishift.services.translation.engines.google.api_backend import MobileTranslateClient
from anishift.services.translation.engines.google.service import GoogleService
from anishift.services.translation.protocols import (
    TranslationCancellation,
    TranslationEngine,
    TranslationInputPolicy,
    TranslationObserver,
    TranslationStream,
)
from anishift.services.translation.service import TranslationService
from anishift.services.translation.types import BatchedLine, FileTranslation, TranslatedLine
from anishift.services.tts import (
    AudioFormat,
    SpeechBatch,
    SpeechBatchResult,
    SpeechBatchStats,
    SpeechBatchStatus,
    SpeechClip,
    SynthesisStatus,
    SynthesizedRequest,
)

if TYPE_CHECKING:
    from loguru import Record


def _ass_split(events: list[SSAEvent]) -> SubtitleSplit:
    subs = SSAFile()
    subs.events.extend(events)
    return split_subtitles(subs, kind="ass", spoken_styles={"Dialog"})


class _ProgressSink:
    def __init__(self) -> None:
        self.notifications: list[WorkerNotification] = []

    def emit(self, notification: WorkerNotification) -> None:
        self.notifications.append(notification)


class _RunEventSink:
    def __init__(self) -> None:
        self.events: list[RunEvent] = []

    def emit(self, event: RunEvent) -> None:
        self.events.append(event)


class _ExtractionService:
    def __init__(self) -> None:
        self.requests: list[ExtractionRequest] = []

    def extract(
        self,
        request: ExtractionRequest,
        *,
        cancel: CancellationToken,
        timeout_s: float,
    ) -> ExtractionResult:
        assert cancel.is_cancelled() is False
        assert timeout_s == 30.0
        self.requests.append(request)
        if request.target_path.suffix == ".srt":
            _write_srt(request.target_path)
        else:
            request.target_path.write_bytes(b"subtitle")
        return ExtractionResult(
            request.media_path,
            request.track_id,
            request.target_format,
            request.target_path,
            request.target_path.stat().st_size,
        )


class _TranslationService:
    def __init__(
        self,
        *,
        emit_provider_events: bool = False,
        transform: Callable[[FileTranslation], FileTranslation] | None = None,
    ) -> None:
        self.spoken: list[SpokenLine] = []
        self.emit_provider_events: bool = emit_provider_events
        self.transform: Callable[[FileTranslation], FileTranslation] | None = transform

    def translate_file(  # noqa: PLR0913 - test fake mirrors the domain facade
        self,
        spoken: list[SpokenLine],
        displayed: list[DisplayedLine],
        *,
        source_lang: str = "auto",
        target_lang: str = "pl",
        cancel: TranslationCancellation | None = None,
        observer: TranslationObserver | None = None,
    ) -> FileTranslation:
        assert displayed == []
        assert source_lang == "auto"
        assert target_lang == "pl"
        assert cancel is not None
        assert cancel.is_set() is False
        if observer is not None and self.emit_provider_events:
            observer.progress("llm", 1, 2)
            observer.retry("deepl", 2, 3)
            observer.fallback("deepl", "google")
        self.spoken = spoken
        translated: tuple[TranslatedLine, ...] = tuple(
            TranslatedLine(
                line.start,
                line.end,
                line.text,
                f"PL {line.text}",
                (f"PL {line.text}",),
                line.style,
            )
            for line in spoken
        )
        result = FileTranslation(
            spoken=translated,
            engine_id="fake",
            target_lang="pl",
            unique_lines=len(translated),
            total_lines=len(translated),
            api_calls=1,
        )
        return self.transform(result) if self.transform is not None else result


def _ready(artifact_id: str, kind: ArtifactKind, path: Path) -> Artifact:
    return Artifact(
        artifact_id,
        "group-1",
        kind,
        path,
        ArtifactState.READY,
        ArtifactLifetime.SOURCE,
        path,
    )


def _output(
    artifact_id: str,
    kind: ArtifactKind,
    *,
    subtitle_format: str | None = None,
    audio_codec: str | None = None,
) -> Artifact:
    return Artifact(
        artifact_id,
        "group-1",
        kind,
        None,
        ArtifactState.MISSING,
        ArtifactLifetime.INTERMEDIATE,
        subtitle_format=subtitle_format,
        audio_codec=audio_codec,
    )


def _task(
    kind: TaskKind,
    requires: tuple[str, ...],
    produces: tuple[str, ...],
    parameters: tuple[tuple[str, str | int | bool], ...] = (),
) -> PlanTask:
    return PlanTask(
        task_id=f"task-{kind.value}",
        group_id="group-1",
        kind=kind,
        requires=requires,
        produces=produces,
        depends_on=(),
        parameters=parameters,
    )


def _write_srt(path: Path, text: str = "Hello") -> None:
    path.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{text}\n", encoding="utf-8")


def _write_ass(path: Path) -> None:
    path.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,"
        "2,10,10,10,1\n"
        "Style: Sign,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,"
        "8,10,10,10,1\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Hello\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Sign,,0,0,0,,{\\p1}m 0 0 l 1 1\n",
        encoding="utf-8",
    )


def _settings() -> RunSettingsSnapshot:
    return RunSettingsSnapshot(
        translation_profile_id="google",
        translation_max_retries=3,
        translation_concurrency=2,
        llm_profile_id="gemini",
        llm_max_concurrency=2,
        tts_profile_id="edge",
        tts_max_retries=3,
        tts_group_jobs=2,
        composition_profile_id="default",
        processing_order_policy=ProcessingOrderPolicy.READY_FIRST,
    )


def test_extraction_handler_builds_one_track_request_in_group_scope(tmp_path: Path) -> None:
    media = tmp_path / "episode.mkv"
    media.write_bytes(b"mkv")
    source = _ready("video", ArtifactKind.VIDEO_MKV, media)
    output = _output("source-subtitles", ArtifactKind.SOURCE_SUBTITLES, subtitle_format="ass")
    task = _task(
        TaskKind.EXTRACT_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("track_id", 2), ("target_format", "ass")),
    )
    service = _ExtractionService()
    progress = _ProgressSink()
    handler = ExtractionTaskHandler(service, run_root=tmp_path / "run", timeout_s=30.0)

    result: TaskResult = handler.execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        progress,
    )

    assert service.requests[0].track_id == 2
    assert result.outputs[0].path.parent == tmp_path / "run" / "group-1"
    assert result.outputs[0].path.suffix == ".ass"
    assert progress.notifications[0].progress_percent == 100


def test_legacy_extraction_adapter_preserves_bulk_operation_contract(tmp_path: Path) -> None:
    media = tmp_path / "episode.mkv"
    media.write_bytes(b"mkv")
    media_info = MediaInfo(media, ())
    cancel = threading.Event()
    observed: list[object] = []

    def identify(path: Path) -> MediaInfo:
        observed.append(path)
        return media_info

    def extract(  # noqa: PLR0913
        info: MediaInfo,
        selection: TrackSelection,
        dest_dir: Path,
        *,
        on_progress: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
        timeout_s: float = 3600.0,
    ) -> LegacyExtractionResult:
        observed.extend((info, selection, dest_dir, cancel, timeout_s))
        if on_progress is not None:
            on_progress(100)
        return LegacyExtractionResult(None, None)

    adapter = LegacyExtractionAdapter(identify, extract)
    selection = TrackSelection(None, None, False)
    progress: list[int] = []

    assert adapter.identify(media) is media_info
    assert adapter.extract(
        media_info, selection, tmp_path, on_progress=progress.append, cancel=cancel, timeout_s=30.0
    ) == (LegacyExtractionResult(None, None))
    assert observed == [media, media_info, selection, tmp_path, cancel, 30.0]
    assert progress == [100]


def test_mkv_bulk_handler_extracts_both_tracks_once_and_forwards_every_percent(tmp_path: Path) -> None:
    media = tmp_path / "episode.mkv"
    media.write_bytes(b"mkv")
    source = _ready("video", ArtifactKind.VIDEO_MKV, media)
    audio = _output("source-audio", ArtifactKind.SOURCE_AUDIO, audio_codec="aac")
    subtitles = _output("source-subtitles", ArtifactKind.SOURCE_SUBTITLES, subtitle_format="ass")
    task = _task(
        TaskKind.EXTRACT_TRACKS,
        (source.artifact_id,),
        (audio.artifact_id, subtitles.artifact_id),
        (
            ("audio_codec", "aac"),
            ("audio_track_id", 1),
            ("subtitle_format", "ass"),
            ("subtitle_track_id", 2),
        ),
    )
    selections: list[TrackSelection] = []

    def extract(  # noqa: PLR0913
        info: MediaInfo,
        selection: TrackSelection,
        dest_dir: Path,
        *,
        on_progress: Callable[[int], None] | None = None,
        cancel: threading.Event | None = None,
        timeout_s: float = 3600.0,
    ) -> LegacyExtractionResult:
        del info
        assert cancel is not None
        assert timeout_s == 30.0
        selections.append(selection)
        audio_path = dest_dir / "episode.aac"
        subtitle_path = dest_dir / "episode.ass"
        audio_path.write_bytes(b"audio")
        _write_ass(subtitle_path)
        if on_progress is not None:
            for percent in (12, 56, 100):
                on_progress(percent)
        return LegacyExtractionResult(audio_path, subtitle_path)

    legacy = LegacyExtractionAdapter(lambda path: MediaInfo(path, ()), extract)
    progress = _ProgressSink()
    handler = ExtractionTaskHandler(
        _ExtractionService(),
        run_root=tmp_path / "run",
        timeout_s=30.0,
        legacy=legacy,
    )

    result: TaskResult = handler.execute(
        task,
        ArtifactSnapshot(
            {source.artifact_id: source},
            {audio.artifact_id: audio, subtitles.artifact_id: subtitles},
        ),
        NeverCancelledToken(),
        progress,
    )

    assert selections == [TrackSelection(1, 2, False)]
    assert tuple(output.path.suffix for output in result.outputs) == (".aac", ".ass")
    assert [notification.progress_percent for notification in progress.notifications] == [12, 56, 100]


def test_subtitle_handler_normalizes_srt_to_ass(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    output = _output("full", ArtifactKind.FULL_PL, subtitle_format="ass")
    task = _task(
        TaskKind.NORMALIZE_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("output_format", "ass"),),
    )

    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    assert result.outputs[0].path.suffix == ".ass"
    assert "[Events]" in result.outputs[0].path.read_text(encoding="utf-8")


def _record_font_layout(monkeypatch: pytest.MonkeyPatch) -> tuple[list[tuple[Path, Path]], list[tuple[Path, ...]]]:
    extracted: list[tuple[Path, Path]] = []
    indexed: list[tuple[Path, ...]] = []

    def extract(container: Path, dest: Path) -> tuple[Path, ...]:
        extracted.append((container, dest))
        return (dest / "Episode.ttf",)

    def build(cls: type[FontIndex], episode: tuple[Path, ...], system: tuple[Path, ...]) -> FontIndex:
        indexed.append(tuple(episode))
        return cls((), {})

    monkeypatch.setattr(episode_fonts, "extract_attachments", extract)
    monkeypatch.setattr(episode_fonts, "system_font_paths", lambda: ())
    monkeypatch.setattr(FontIndex, "build", classmethod(build))
    return extracted, indexed


@pytest.mark.integration
def test_translation_handler_lays_out_with_the_fonts_of_its_optional_source_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extracted, indexed = _record_font_layout(monkeypatch)
    source_path: Path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source: Artifact = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    video: Artifact = _ready("video", ArtifactKind.VIDEO_MKV, tmp_path / "episode.mkv")
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task: PlanTask = _task(TaskKind.TRANSLATE_SUBTITLES, ("source", "video"), ("full",), (("output_format", "srt"),))

    result: TaskResult = TranslationTaskHandler(_TranslationService(), run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({"source": source, "video": video}, {"full": output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    staging: Path = task_staging_path(tmp_path / "run", task, output, ".fonts")
    assert extracted == [(video.path, staging)]
    assert indexed == [(staging / "Episode.ttf",)]
    assert "PL Hello" in result.outputs[0].path.read_text(encoding="utf-8")


class _RefusingDeepl:
    def __init__(self, failure: Exception) -> None:
        self.failure: Exception = failure

    def translate_text(self, texts: list[str], *, target_lang: str, source_lang: str | None) -> list[object]:
        del texts, target_lang, source_lang
        raise self.failure


def _refusing_engine(failure: int | Exception) -> TranslationEngine:
    if isinstance(failure, deepl.DeepLException):
        engine: DeeplService = DeeplService(DeeplConfig(api_key="key", max_retries=0))
        engine._client = _RefusingDeepl(failure)
        return engine

    def answer(request: httpx.Request) -> httpx.Response:
        if isinstance(failure, int):
            return httpx.Response(failure, text="Sorry")
        failure.request = request  # type: ignore[attr-defined]
        raise failure

    google: GoogleService = GoogleService(TranslationConfig(engine="google", max_retries=0))
    google._client = MobileTranslateClient()
    google._client._client = httpx.Client(transport=httpx.MockTransport(answer))
    return google


@pytest.mark.integration
@pytest.mark.parametrize(
    ("failure", "code", "temporary"),
    [
        (429, "TRANSLATION_RATE_LIMITED", True),
        (502, "NETWORK_ERROR", True),
        (httpx.ConnectError("down"), "NETWORK_ERROR", True),
        (httpx.ReadTimeout("slow"), "TIMEOUT", True),
        (200, "TRANSLATION_FAILED", False),
        (deepl.TooManyRequestsException("busy"), "TRANSLATION_RATE_LIMITED", True),
        (deepl.ConnectionException("down"), "NETWORK_ERROR", True),
        (deepl.DeepLException("busy", http_status_code=503), "NETWORK_ERROR", True),
        (deepl.DeepLException("bad", http_status_code=400), "TRANSLATION_ENGINE_ERROR", False),
        (deepl.QuotaExceededException("month"), "TRANSLATION_QUOTA_EXHAUSTED", False),
        (deepl.AuthorizationException("key"), "TRANSLATION_AUTH_FAILED", False),
    ],
)
def test_a_refused_translation_reaches_the_owner_with_the_code_of_its_cause(
    tmp_path: Path, failure: int | Exception, code: str, *, temporary: bool
) -> None:
    source_path: Path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source: Artifact = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    service: TranslationService = TranslationService(
        TranslationConfig(engine="any"), engine_factory=lambda _engine, _config: _refusing_engine(failure)
    )

    with pytest.raises(AniShiftError) as raised:
        TranslationTaskHandler(service, run_root=tmp_path / "run").execute(
            _task(TaskKind.TRANSLATE_SUBTITLES, ("source",), ("full",), (("output_format", "srt"),)),
            ArtifactSnapshot({"source": source}, {"full": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )

    assert raised.value.context.code.value == code
    assert (code in TEMPORARY_FAILURES) is temporary


@pytest.mark.integration
def test_layout_tasks_keep_working_when_the_container_fonts_cannot_be_extracted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(container: Path, dest: Path) -> tuple[Path, ...]:
        raise ExtractionError(context=ErrorContext(code=ErrorCode.EXTRACTION_FAILED, message="broken"))

    monkeypatch.setattr(episode_fonts, "extract_attachments", fail)
    source_path: Path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source: Artifact = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    video: Artifact = _ready("video", ArtifactKind.VIDEO_MKV, tmp_path / "episode.mkv")
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="ass")
    task: PlanTask = _task(TaskKind.NORMALIZE_SUBTITLES, ("source", "video"), ("full",), (("output_format", "ass"),))

    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({"source": source, "video": video}, {"full": output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    assert "Hello" in result.outputs[0].path.read_text(encoding="utf-8")


@pytest.mark.unit
@pytest.mark.parametrize("kind", [TaskKind.TRANSLATE_SUBTITLES, TaskKind.NORMALIZE_SUBTITLES])
def test_layout_tasks_reject_a_second_input_that_is_not_an_mkv_or_a_third_input(tmp_path: Path, kind: TaskKind) -> None:
    source_path: Path = tmp_path / "episode.srt"
    _write_srt(source_path)
    inputs: dict[str, Artifact] = {
        "source": _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path),
        "audio": _ready("audio", ArtifactKind.SOURCE_AUDIO, tmp_path / "episode.flac"),
        "video": _ready("video", ArtifactKind.VIDEO_MKV, tmp_path / "episode.mkv"),
    }
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    handler: TranslationTaskHandler | SubtitleTaskHandler = (
        TranslationTaskHandler(_TranslationService(), run_root=tmp_path / "run")
        if kind is TaskKind.TRANSLATE_SUBTITLES
        else SubtitleTaskHandler(run_root=tmp_path / "run")
    )

    for requires in (("source", "audio"), ("source", "video", "audio")):
        task: PlanTask = _task(kind, requires, ("full",), (("output_format", "srt"),))
        with pytest.raises(ExecutionError):
            handler.execute(task, ArtifactSnapshot(inputs, {"full": output}), NeverCancelledToken(), _ProgressSink())


@pytest.mark.integration
def test_polish_source_normalization_reflows_dialogue_but_preserves_signs(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.ass"
    dialogue: str = r"{\i1}Pierwsza część zdania{\i0}\Njest krótka, ale druga powinna być dłuższa."
    sign: str = r"{\pos(10,20)}Bardzo długi napis ekranowy\Npozostaje dokładnie taki jak w źródle."
    subtitles: SSAFile = _ass_split(
        [
            SSAEvent(start=0, end=3000, style="Dialog", text=dialogue),
            SSAEvent(start=0, end=3000, style="Sign", text=sign),
        ]
    ).subs
    subtitles.fonts_opaque = {"sample.ttf": ["!!!!"]}
    subtitles.graphics_opaque = {"sample.bmp": ["!!!!"]}
    subtitles.aegisub_project = {"Last Style Storage": "Default"}
    subtitles.save(str(source_path))
    source: Artifact = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="ass")
    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        _task(TaskKind.NORMALIZE_SUBTITLES, ("source",), ("full",), (("output_format", "ass"),)),
        ArtifactSnapshot({"source": source}, {"full": output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )
    written: SSAFile = load_subtitles(result.outputs[0].path)
    assert written.events[0].text != dialogue
    assert max(map(len, visible_verses(written.events[0].text))) <= 42
    assert r"{\i1}Pierwsza część zdania{\i0}" in written.events[0].text
    assert written.events[1].text == sign
    assert [(event.start, event.end) for event in written] == [(0, 3000), (0, 3000)]
    assert written.fonts_opaque == subtitles.fonts_opaque
    assert written.graphics_opaque == subtitles.graphics_opaque
    assert written.aegisub_project == subtitles.aegisub_project
    assert load_subtitles(source_path).events[0].text == dialogue


@pytest.mark.integration
def test_polish_split_reflows_spoken_and_preserves_displayed_text_and_times(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.ass"
    dialogue: str = r"{\i1}-Idziesz ze mną?{\i0} -Tak."
    sign: str = r"{\pos(10,20)}Bardzo długi napis ekranowy\Npozostaje dokładnie taki jak w źródle."
    subtitles: SSAFile = _ass_split(
        [
            SSAEvent(start=1230, end=4560, style="Dialog", text=dialogue),
            SSAEvent(start=2340, end=5670, style="Sign", text=sign),
        ]
    ).subs
    subtitles.save(str(source_path))
    source: Artifact = _ready("full", ArtifactKind.FULL_PL, source_path)
    spoken: Artifact = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="ass")
    displayed: Artifact = _output("displayed", ArtifactKind.DISPLAYED_PL, subtitle_format="ass")
    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        _task(TaskKind.SPLIT_SUBTITLES, ("full",), ("spoken", "displayed")),
        ArtifactSnapshot({"full": source}, {"spoken": spoken, "displayed": displayed}),
        NeverCancelledToken(),
        _ProgressSink(),
    )
    spoken_event: SSAEvent = load_subtitles(result.outputs[0].path).events[0]
    displayed_event: SSAEvent = load_subtitles(result.outputs[1].path).events[0]
    assert spoken_event.text == r"{\i1}-Idziesz ze mną?{\i0}\N-Tak."
    assert (spoken_event.start, spoken_event.end) == (1230, 4560)
    assert displayed_event.text == sign
    assert (displayed_event.start, displayed_event.end) == (2340, 5670)


def _decided_pair(tmp_path: Path, polish_end: int = 4000) -> tuple[Artifact, Artifact]:
    source: SSAFile = SSAFile()
    source.info.update({"PlayResX": "1280", "PlayResY": "720"})
    source.events.extend(
        [
            SSAEvent(start=0, end=2000, style="Default", text="Hello there."),
            SSAEvent(start=2000, end=4000, style="Default", text=r"{\an7}IRRITATED"),
        ]
    )
    source.save(str(tmp_path / "episode.en.ass"))
    polish: SSAFile = SSAFile()
    polish.info.update(source.info)
    polish.events.extend(
        [
            SSAEvent(start=0, end=2000, style="Default", text="Cześć."),
            SSAEvent(start=2000, end=polish_end, style="Default", text=r"{\an7}Wkurzony"),
        ]
    )
    polish.save(str(tmp_path / "episode.pl.ass"))
    return (
        _ready("source", ArtifactKind.SOURCE_SUBTITLES, tmp_path / "episode.en.ass"),
        _ready("full", ArtifactKind.FULL_PL, tmp_path / "episode.pl.ass"),
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("inputs", "polish_end", "spoken", "reason"),
    [
        (("full", "source"), 4000, ["Cześć."], None),
        (("full",), 4000, ["Cześć.", "Wkurzony"], "no_source"),
        (("full", "source"), 4500, ["Cześć.", "Wkurzony"], "source_mismatch"),
    ],
)
def test_polish_split_reads_what_its_source_reads_and_classifies_itself_only_without_a_matching_source(
    tmp_path: Path, inputs: tuple[str, ...], polish_end: int, spoken: list[str], reason: str | None
) -> None:
    source, full = _decided_pair(tmp_path, polish_end)
    output: Artifact = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="ass")
    records: list[Record] = []
    handler: int = loguru_logger.add(lambda message: records.append(message.record), level="WARNING")
    try:
        result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
            _task(TaskKind.SPLIT_SUBTITLES, inputs, ("spoken",)),
            ArtifactSnapshot({"full": full, "source": source}, {"spoken": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )
    finally:
        loguru_logger.remove(handler)

    assert [visible_text(event.text) for event in load_subtitles(result.outputs[0].path)] == spoken
    assert [record["extra"].get("reason") for record in records] == ([] if reason is None else [reason])


@pytest.mark.unit
def test_polish_split_rejects_a_second_input_that_is_not_the_source_subtitles(tmp_path: Path) -> None:
    _source, full = _decided_pair(tmp_path)
    video: Artifact = _ready("video", ArtifactKind.VIDEO_MKV, tmp_path / "episode.mkv")
    output: Artifact = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="ass")

    with pytest.raises(ExecutionError, match="source subtitles"):
        SubtitleTaskHandler(run_root=tmp_path / "run").execute(
            _task(TaskKind.SPLIT_SUBTITLES, ("full", "video"), ("spoken",)),
            ArtifactSnapshot({"full": full, "video": video}, {"spoken": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )


@pytest.mark.integration
@pytest.mark.parametrize("task_kind", [TaskKind.NORMALIZE_SUBTITLES, TaskKind.SPLIT_SUBTITLES])
def test_polish_srt_handler_reflows_without_changing_timing(tmp_path: Path, task_kind: TaskKind) -> None:
    source_path: Path = tmp_path / "episode.srt"
    source_path.write_text("1\n00:00:01,234 --> 00:00:04,567\n-Idziesz ze mną? -Tak.\n", encoding="utf-8")
    source: Artifact = _ready("source", ArtifactKind.FULL_PL, source_path)
    output: Artifact = _output(
        "output",
        ArtifactKind.FULL_PL if task_kind is TaskKind.NORMALIZE_SUBTITLES else ArtifactKind.SPOKEN_PL,
        subtitle_format="srt",
    )
    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        _task(
            task_kind,
            ("source",),
            ("output",),
            (("output_format", "srt"),) if task_kind is TaskKind.NORMALIZE_SUBTITLES else (),
        ),
        ArtifactSnapshot({"source": source}, {"output": output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )
    event: SSAEvent = load_subtitles(result.outputs[0].path).events[0]
    assert visible_verses(event.text) == ("-Idziesz ze mną?", "-Tak.")
    assert (event.start, event.end) == (1234, 4567)


def test_subtitle_handler_splits_spoken_and_displayed_outputs(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.ass"
    _write_ass(source_path)
    source = _ready("full", ArtifactKind.FULL_PL, source_path)
    spoken = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="ass")
    displayed = _output("displayed", ArtifactKind.DISPLAYED_PL, subtitle_format="ass")
    task = _task(
        TaskKind.SPLIT_SUBTITLES,
        (source.artifact_id,),
        (spoken.artifact_id, displayed.artifact_id),
    )

    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot(
            {source.artifact_id: source},
            {spoken.artifact_id: spoken, displayed.artifact_id: displayed},
        ),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    assert tuple(output.artifact_id for output in result.outputs) == ("spoken", "displayed")
    assert all(output.path.is_file() for output in result.outputs)


@pytest.mark.parametrize("polish_format", ["srt", "ass"])
def test_split_of_a_translated_srt_keeps_captions_out_of_speech_even_in_small_letters(
    tmp_path: Path, polish_format: str
) -> None:
    captions: tuple[str, ...] = ("Stary młyn", "Pora obiadu", "Zamknięte", "Trzy lata temu")
    english: tuple[str, ...] = (*("Hello.",) * 20, "OLD MILL", "LUNCH TIME", "CLOSED", "THREE YEARS AGO")
    polish: tuple[str, ...] = (*("Cześć.",) * 20, *captions)
    for name, texts in (("source.srt", english), (f"full.{polish_format}", polish)):
        subs: SSAFile = SSAFile()
        subs.events = [SSAEvent(start=n * 3007, end=n * 3007 + 2003, text=text) for n, text in enumerate(texts)]
        subs.save(str(tmp_path / name))
    inputs: dict[str, Artifact] = {
        "full": _ready("full", ArtifactKind.FULL_PL, tmp_path / f"full.{polish_format}"),
        "source": _ready("source", ArtifactKind.SOURCE_SUBTITLES, tmp_path / "source.srt"),
    }
    outputs: dict[str, Artifact] = {
        "spoken": _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format=polish_format),
        "displayed": _output("displayed", ArtifactKind.DISPLAYED_PL, subtitle_format=polish_format),
        "signs": _output("signs", ArtifactKind.SIGN_CANDIDATES),
    }

    written: dict[str, Path] = {}
    for produces in (("spoken", "signs"), ("displayed",)):
        result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
            _task(TaskKind.SPLIT_SUBTITLES, ("full", "source"), produces),
            ArtifactSnapshot(inputs, outputs),
            NeverCancelledToken(),
            _ProgressSink(),
        )
        written.update({output.artifact_id: output.path for output in result.outputs})

    assert [visible_text(event.text) for event in load_subtitles(written["spoken"]).events] == ["Cześć."] * 20
    assert tuple(visible_text(event.text) for event in load_subtitles(written["displayed"]).events) == captions
    assert tuple(candidate.text for candidate in load_sign_candidates(written["signs"])) == captions


def test_split_of_a_translated_srt_lays_polish_dialogue_out_as_srt(tmp_path: Path) -> None:
    _write_srt(tmp_path / "source.srt", "I do not know, but we have to try.")
    _write_srt(tmp_path / "full.srt", "Nie wiem, czy zdążymy na ostatni pociąg, ale musimy spróbować jeszcze raz.")
    inputs: dict[str, Artifact] = {
        "full": _ready("full", ArtifactKind.FULL_PL, tmp_path / "full.srt"),
        "source": _ready("source", ArtifactKind.SOURCE_SUBTITLES, tmp_path / "source.srt"),
    }
    spoken: Artifact = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="srt")

    result: TaskResult = SubtitleTaskHandler(run_root=tmp_path / "run").execute(
        _task(TaskKind.SPLIT_SUBTITLES, ("full", "source"), ("spoken",)),
        ArtifactSnapshot(inputs, {"spoken": spoken}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    assert load_subtitles(result.outputs[0].path).events[0].text == (
        "Nie wiem, czy zdążymy na ostatni pociąg,\\Nale musimy spróbować jeszcze raz."
    )


def test_saved_joint_split_executes_with_confirmed_absence_without_rewriting_before_execution(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.pl.srt"
    _write_srt(source_path, "Cześć")
    source: Artifact = _ready("full", ArtifactKind.FULL_PL, source_path)
    spoken: Artifact = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="srt")
    displayed: Artifact = _output("displayed", ArtifactKind.DISPLAYED_PL, subtitle_format="srt")
    split: PlanTask = _task(TaskKind.SPLIT_SUBTITLES, ("full",), ("spoken", "displayed"))
    intent: GroupIntent = GroupIntent(
        "group-1", RunMode.AUTO, ProductIntent(frozenset({ProductKind.SPOKEN_PL, ProductKind.DISPLAYED_PL}))
    )
    plan: ExecutionPlan = ExecutionPlan(
        (GroupPlan("group-1", intent, ("full", "spoken", "displayed"), (split.task_id,)),),
        (source, spoken, displayed),
        (split,),
        (),
    )
    run_root: Path = tmp_path / "tmp" / "legacy-run"
    journal_path: Path = tmp_path / "legacy-run.json"
    RunJournal.create(journal_path, plan, run_root)
    saved: bytes = journal_path.read_bytes()
    restored: RunJournal = RunJournal.load(journal_path)

    assert restored.plan == plan
    assert journal_path.read_bytes() == saved
    result: TaskResult = SubtitleTaskHandler(run_root=run_root).execute(
        restored.plan.tasks[0],
        ArtifactSnapshot({"full": source}, {"spoken": spoken, "displayed": displayed}),
        NeverCancelledToken(),
        _ProgressSink(),
    )
    assert result.absent_outputs == ("displayed",)
    assert tuple(item.artifact_id for item in result.outputs) == ("spoken",)
    assert "Cześć" in result.outputs[0].path.read_text(encoding="utf-8")
    restored.committed(result)
    reloaded: RunJournal = RunJournal.load(journal_path)
    assert reloaded.plan.tasks == ()
    assert reloaded.plan.artifacts[-1].state is ArtifactState.ABSENT
    assert reloaded.plan.artifacts[-1].path is None
    assert reloaded.products("group-1") == ()


def test_split_streams_keep_the_font_their_polish_subtitles_were_laid_out_with(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.pl.srt"
    _write_srt(source_path, "Cześć")
    font: Path = tmp_path / "dialogue.ttf"
    source: Artifact = replace(_ready("full", ArtifactKind.FULL_PL, source_path), font_files=(font,))
    spoken: Artifact = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="srt")
    split: PlanTask = _task(TaskKind.SPLIT_SUBTITLES, ("full",), ("spoken",))
    run_root: Path = tmp_path / "run"
    store: ArtifactStore = ArtifactStore((source, spoken), {"group-1": run_root / "group-1"})

    def commit(action: Callable[[], None]) -> bool:
        action()
        return True

    result: TaskResult = SubtitleTaskHandler(run_root=run_root).execute(
        split, store.snapshot(split), NeverCancelledToken(), _ProgressSink()
    )
    store.register(split, result, commit)

    assert result.outputs[0].font_files == (font,)
    assert store.artifact("spoken").font_files == (font,)


@pytest.mark.parametrize("kind", [ArtifactKind.SPOKEN_PL, ArtifactKind.FULL_PL, ArtifactKind.NARRATION_AUDIO])
def test_store_rejects_absence_for_required_product_kinds(tmp_path: Path, kind: ArtifactKind) -> None:
    output: Artifact = _output("output", kind)
    store: ArtifactStore = ArtifactStore((output,), {"group-1": tmp_path})
    task: PlanTask = _task(TaskKind.SPLIT_SUBTITLES, (), ("output",))
    with pytest.raises(ExecutionError, match="displayed subtitles"):
        store.register(task, TaskResult(task.task_id, (), ("output",)), lambda action: True)
    assert store.artifact("output") == output


@pytest.mark.parametrize("current", [False, True])
def test_absence_registration_obeys_commit_gate_and_preserves_former_product(tmp_path: Path, *, current: bool) -> None:
    destination: Path = tmp_path / "episode.displayed.pl.ass"
    destination.write_bytes(b"previous good product")
    output: Artifact = replace(
        _output("displayed", ArtifactKind.DISPLAYED_PL),
        lifetime=ArtifactLifetime.DURABLE,
        planned_destination=destination,
        preserved_path=destination,
    )
    store: ArtifactStore = ArtifactStore((output,), {"group-1": tmp_path / "run"})
    task: PlanTask = _task(TaskKind.PUBLISH_ARTIFACT, (), ("displayed",))

    def commit(action: Callable[[], None]) -> bool:
        if current:
            action()
        return current

    result: TaskResult = TaskResult(task.task_id, (), ("displayed",))
    if current:
        assert store.register(task, result, commit) == result
        assert store.artifact("displayed").state is ArtifactState.ABSENT
        assert store.artifact("displayed").preserved_path == destination
    else:
        with pytest.raises(ExecutionError, match="cancelled"):
            store.register(task, result, commit)
        assert store.artifact("displayed") == output
    assert destination.read_bytes() == b"previous good product"


def test_displayed_format_conversion_propagates_only_confirmed_absence(tmp_path: Path) -> None:
    source: Artifact = replace(_output("source", ArtifactKind.DISPLAYED_PL), state=ArtifactState.ABSENT)
    output: Artifact = _output("output", ArtifactKind.DISPLAYED_PL, subtitle_format="srt")
    task: PlanTask = _task(TaskKind.NORMALIZE_SUBTITLES, ("source",), ("output",), (("output_format", "srt"),))
    handler: SubtitleTaskHandler = SubtitleTaskHandler(run_root=tmp_path / "run")
    result: TaskResult = handler.execute(
        task, ArtifactSnapshot({"source": source}, {"output": output}), NeverCancelledToken(), _ProgressSink()
    )
    assert result.outputs == ()
    assert result.absent_outputs == ("output",)
    with pytest.raises(ExecutionError, match="not ready"):
        handler.execute(
            task,
            ArtifactSnapshot({"source": replace(source, state=ArtifactState.MISSING)}, {"output": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )


def test_displayed_writer_cannot_claim_absence_when_classification_contains_signs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path: Path = tmp_path / "full.ass"
    _write_ass(path)
    source: Artifact = _ready("full", ArtifactKind.FULL_PL, path)
    output: Artifact = _output("displayed", ArtifactKind.DISPLAYED_PL, subtitle_format="ass")
    monkeypatch.setattr("anishift.application.subtitle_handler.write_displayed", lambda split, destination: None)
    with pytest.raises(ExecutionError, match="Requested subtitle stream is empty"):
        SubtitleTaskHandler(run_root=tmp_path / "run").execute(
            _task(TaskKind.SPLIT_SUBTITLES, ("full",), ("displayed",)),
            ArtifactSnapshot({"full": source}, {"displayed": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )


@pytest.mark.parametrize("failure", ["read", "write", "parse"])
def test_subtitle_absence_does_not_mask_real_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    source_path: Path = tmp_path / "episode.pl.srt"
    _write_srt(source_path)
    kind: ArtifactKind = ArtifactKind.DISPLAYED_PL
    output: Artifact = _output("output", kind, subtitle_format="srt")
    source: Artifact = _ready("full", ArtifactKind.FULL_PL, source_path)
    if failure == "read":
        source_path.unlink()
    elif failure == "write":
        monkeypatch.setattr(
            "anishift.application.subtitle_handler.write_displayed", Mock(side_effect=OSError("write failed"))
        )
    else:
        source_path.write_text("", encoding="utf-8")
    with pytest.raises((OSError, AniShiftError, ValueError)):
        SubtitleTaskHandler(run_root=tmp_path / "run").execute(
            _task(TaskKind.SPLIT_SUBTITLES, ("full",), ("output",)),
            ArtifactSnapshot({"full": source}, {"output": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )


def test_displayed_lines_keep_their_source_file_order() -> None:
    events = [
        SSAEvent(start=0, end=1000, style="Dialog", text="Spoken line"),
        SSAEvent(start=1000, end=2000, style="Sign", text="{\\pos(1,2)}On screen"),
    ]

    lines = displayed_lines(_ass_split(events))

    assert [line.text for line in lines] == ["On screen"]
    assert [line.order for line in lines] == [1]


def test_displayed_lines_never_send_a_vector_drawing_to_the_translator() -> None:
    events = [
        SSAEvent(start=0, end=1000, style="Sign", text=r"{\p1}m 0 0 l 10 10"),
        SSAEvent(start=1000, end=2000, style="Sign", text="Translate me"),
        SSAEvent(start=2000, end=3000, style="Dialog", text="Spoken"),
    ]

    assert [line.text for line in displayed_lines(_ass_split(events))] == ["Translate me"]


def test_displayed_lines_mark_a_mid_line_style_range_for_the_translator() -> None:
    events: list[SSAEvent] = [
        SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(1,2)}The {\c&H0000FF&}Red{\c&HFFFFFF&} Sword")
    ]

    assert [line.text for line in displayed_lines(_ass_split(events))] == ["The <s1>Red</s1> Sword"]


def test_displayed_lines_send_every_part_of_a_sign_and_translated_texts_join_them() -> None:
    split: SubtitleSplit = _ass_split(
        [
            SSAEvent(start=0, end=1000, style="Sign", text=r"{\pos(1,2)\fs20}Night Owl\N{\fs12}I {\i1}did{\i0} knock."),
            SSAEvent(start=1000, end=2000, style="Sign", text=r"{\pos(1,2)}One\Nsign"),
        ]
    )
    answers: tuple[str, ...] = ("Nocna Sowa", "<s1>Naprawdę</s1>\n pukałem.", "Jeden szyld")

    lines = displayed_lines(split)

    assert [(line.order, line.text) for line in lines] == [
        (0, "Night Owl"),
        (0, "I <s1>did</s1> knock."),
        (1, "One sign"),
    ]
    assert translated_texts(split, FileTranslation(displayed=answers)) == {
        0: "Nocna Sowa\n<s1>Naprawdę</s1> pukałem.",
        1: "Jeden szyld",
    }


def test_a_part_shared_by_two_signs_is_sent_with_each_and_a_repeated_sign_once() -> None:
    sent: list[str] = []

    class _Engine:
        engine_id: str = "fake"
        is_available: bool = True

        def input_policy(self, stream: TranslationStream) -> TranslationInputPolicy:
            del stream
            return "deduplicate"

        def close(self) -> None: ...

        def translate_batch(self, texts: list[str], **_: object) -> list[BatchedLine]:
            sent.extend(texts)
            return [BatchedLine(f"{number} {text}") for number, text in enumerate(texts)]

    first, second = r"{\fs12}Gardener\N{\fs20}Aldo", r"{\fs12}Gardener\N{\fs20}Mira"
    split: SubtitleSplit = _ass_split(
        [
            SSAEvent(start=number * 1000, end=number * 1000 + 900, style="Sign", text=r"{\pos(1,2)}" + text)
            for number, text in enumerate((first, second, first, "Gate", "Gate"))
        ]
    )
    service = TranslationService(TranslationConfig(engine="google"), engine_factory=lambda _id, _config: _Engine())

    result = service.translate_file([], list(displayed_lines(split)))

    assert sent == ["Gardener", "Aldo", "Gardener", "Mira", "Gate"]
    assert translated_texts(split, result) == {
        0: "0 Gardener\n1 Aldo",
        1: "2 Gardener\n3 Mira",
        2: "0 Gardener\n1 Aldo",
        3: "4 Gate",
        4: "4 Gate",
    }


def test_spoken_lines_mark_a_mid_line_style_range_without_changing_the_split() -> None:
    split: SubtitleSplit = _ass_split([SSAEvent(start=0, end=1000, style="Dialog", text=r"I {\i1}did{\i0} knock.")])

    assert [line.text for line in spoken_lines(split)] == ["I <s1>did</s1> knock."]
    assert [line.text for line in split.spoken] == ["I did knock."]


def test_translated_text_keeps_span_markers_that_place_the_tags_across_new_line_breaks() -> None:
    split: SubtitleSplit = _ass_split(
        [SSAEvent(start=0, end=1000, style="Dialog", text=r"Why are you after {\i1}me{\i0}?!")]
    )
    translated: str = "Czemu uwziąłeś się akurat na <s1>mnie</s1>, skoro nigdy nic złego ci nie zrobiłem?!"
    result: FileTranslation = FileTranslation(
        spoken=(TranslatedLine(0, 1000, "Why are you after <s1>me</s1>?!", translated, (translated,), "Dialog"),),
    )

    texts: dict[int, str] = translated_texts(split, result)
    laid_out: TranslatedLayout = layout_translated(split, texts, fonts=None, dialogue_font=None)

    assert texts == {0: translated}
    assert laid_out.subs.events[0].text.split("\\N") == [
        r"Czemu uwziąłeś się akurat na {\i1}mnie{\i0},",
        "skoro nigdy nic złego ci nie zrobiłem?!",
    ]


def test_translation_handler_keeps_italics_on_the_word_the_translator_marked(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.srt"
    _write_srt(source_path, "I <i>did</i> knock.")
    source: Artifact = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task: PlanTask = _task(
        TaskKind.TRANSLATE_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("output_format", "srt"),),
    )

    result: TaskResult = TranslationTaskHandler(_TranslationService(), run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    assert "PL I <i>did</i> knock." in result.outputs[0].path.read_text(encoding="utf-8")


def test_translated_texts_drop_markers_the_source_line_never_had() -> None:
    split: SubtitleSplit = _ass_split([SSAEvent(start=0, end=1000, style="Dialog", text="Plain line")])
    translated: str = "Zwykła <s1>linia</s1>"
    result: FileTranslation = FileTranslation(
        spoken=(TranslatedLine(0, 1000, "Plain line", translated, (translated,), "Dialog"),),
    )

    assert translated_texts(split, result) == {0: "Zwykła linia"}


def test_translation_handler_never_writes_span_markers_into_text_srt(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.txt"
    source_path.write_text("First sentence.", encoding="utf-8")
    source: Artifact = _ready("source", ArtifactKind.STANDALONE_TEXT, source_path)
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task: PlanTask = _task(
        TaskKind.TRANSLATE_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("source_kind", "txt"), ("output_format", "srt")),
    )

    def hallucinate(translation: FileTranslation) -> FileTranslation:
        marked: tuple[TranslatedLine, ...] = tuple(
            replace(line, text=f"<s1>{line.text}</s1>") for line in translation.spoken
        )
        return replace(translation, spoken=marked)

    result: TaskResult = TranslationTaskHandler(
        _TranslationService(transform=hallucinate), run_root=tmp_path / "run"
    ).execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    written: str = result.outputs[0].path.read_text(encoding="utf-8")
    assert "PL First sentence." in written
    assert "<s1>" not in written


def test_translation_handler_writes_complete_polish_staging(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    output = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task = _task(
        TaskKind.TRANSLATE_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("output_format", "srt"),),
    )
    service = _TranslationService()

    result: TaskResult = TranslationTaskHandler(service, run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    assert service.spoken[0].text == "Hello"
    assert "PL Hello" in result.outputs[0].path.read_text(encoding="utf-8")
    assert result.outputs[0].metadata["engine_id"] == "fake"


def test_translation_handler_translates_standalone_text_to_srt(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.txt"
    source_path.write_text("First sentence. Second sentence.", encoding="utf-8")
    source = _ready("source", ArtifactKind.STANDALONE_TEXT, source_path)
    output = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task = _task(
        TaskKind.TRANSLATE_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("source_kind", "txt"), ("output_format", "srt")),
    )

    result: TaskResult = TranslationTaskHandler(_TranslationService(), run_root=tmp_path / "run").execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        _ProgressSink(),
    )

    translated: str = result.outputs[0].path.read_text(encoding="utf-8")
    assert "PL First sentence. Second sentence." in translated


@pytest.mark.parametrize("source_kind", ["srt", "txt"])
@pytest.mark.parametrize("failure", ["flag", "count", "blank", "missing", "position"])
def test_translation_handler_preserves_existing_output_on_incomplete_translation(
    tmp_path: Path,
    source_kind: str,
    failure: str,
) -> None:
    source_path: Path = tmp_path / f"episode.{source_kind}"
    if source_kind == "srt":
        _write_srt(source_path)
    else:
        source_path.write_text("Hello", encoding="utf-8")
    kind: ArtifactKind = ArtifactKind.STANDALONE_TEXT if source_kind == "txt" else ArtifactKind.SOURCE_SUBTITLES
    source: Artifact = _ready("source", kind, source_path)
    output: Artifact = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task: PlanTask = _task(
        TaskKind.TRANSLATE_SUBTITLES,
        ("source",),
        ("full",),
        (("source_kind", source_kind), ("output_format", "srt")),
    )
    run_root: Path = tmp_path / "run"
    destination: Path = task_staging_path(run_root, task, output, ".srt")
    destination.write_text("existing product", encoding="utf-8")

    def incomplete(result: FileTranslation) -> FileTranslation:
        line: TranslatedLine = result.spoken[0]
        if failure == "count":
            return replace(result, failed_lines=1)
        if failure == "missing":
            return replace(result, spoken=())
        if failure == "flag":
            line = replace(line, ok=False)
        elif failure == "blank":
            line = replace(line, text=" \n\t ")
        else:
            line = replace(line, source_text="different source")
        return replace(result, spoken=(line,))

    with pytest.raises(ExecutionError, match="incomplete"):
        TranslationTaskHandler(_TranslationService(transform=incomplete), run_root=run_root).execute(
            task,
            ArtifactSnapshot({"source": source}, {"full": output}),
            NeverCancelledToken(),
            _ProgressSink(),
        )

    assert destination.read_text(encoding="utf-8") == "existing product"


def test_translation_handler_maps_provider_events_to_worker_notifications(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source = _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path)
    output = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    task = _task(
        TaskKind.TRANSLATE_SUBTITLES,
        (source.artifact_id,),
        (output.artifact_id,),
        (("output_format", "srt"),),
    )
    progress = _ProgressSink()

    TranslationTaskHandler(
        _TranslationService(emit_provider_events=True),
        run_root=tmp_path / "run",
    ).execute(
        task,
        ArtifactSnapshot({source.artifact_id: source}, {output.artifact_id: output}),
        NeverCancelledToken(),
        progress,
    )

    assert tuple(notification.kind.value for notification in progress.notifications) == (
        "progress",
        "retry",
        "fallback",
        "progress",
    )
    assert [notification.progress_percent for notification in progress.notifications] == [50, None, None, 100]


def test_execution_handlers_rejects_family_not_available_in_increment_10a(tmp_path: Path) -> None:
    extraction = ExtractionTaskHandler(_ExtractionService(), run_root=tmp_path / "run", timeout_s=30.0)
    handlers = ExecutionHandlers(
        extraction,
        lambda _: SubtitleTaskHandler(run_root=tmp_path / "run"),
        lambda _: TranslationTaskHandler(_TranslationService(), run_root=tmp_path / "run"),
    )
    task = _task(
        TaskKind.SYNTHESIZE_SPEECH,
        ("spoken",),
        ("manifest",),
        (("narration_timeline", "source_times"), ("script_kind", "spoken_pl")),
    )

    with pytest.raises(ExecutionError, match="unavailable"):
        handlers.execute(task, ArtifactSnapshot({}), _settings(), NeverCancelledToken(), _ProgressSink())


@pytest.mark.parametrize("unsafe_id", ["..", "nested/group", r"nested\group", "C:escape"])
def test_task_staging_path_rejects_unsafe_identifiers(tmp_path: Path, unsafe_id: str) -> None:
    output = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="srt")
    task = _task(TaskKind.SPLIT_SUBTITLES, ("full",), (output.artifact_id,))
    object.__setattr__(task, "group_id", unsafe_id)

    with pytest.raises(ExecutionError, match="safe staging path"):
        task_staging_path(tmp_path, task, output, ".srt")


def test_scheduler_executes_real_increment_10a_handlers(tmp_path: Path) -> None:
    media_path = tmp_path / "episode.mkv"
    media_path.write_bytes(b"mkv")
    video = _ready("video", ArtifactKind.VIDEO_MKV, media_path)
    source = _output("source", ArtifactKind.SOURCE_SUBTITLES, subtitle_format="srt")
    full = _output("full", ArtifactKind.FULL_PL, subtitle_format="srt")
    spoken = _output("spoken", ArtifactKind.SPOKEN_PL, subtitle_format="srt")
    extract = PlanTask(
        "extract",
        "group-1",
        TaskKind.EXTRACT_SUBTITLES,
        (video.artifact_id,),
        (source.artifact_id,),
        (),
        (("track_id", 2), ("target_format", "srt")),
    )
    translate = PlanTask(
        "translate",
        "group-1",
        TaskKind.TRANSLATE_SUBTITLES,
        (source.artifact_id,),
        (full.artifact_id,),
        (extract.task_id,),
        (("output_format", "srt"),),
    )
    split = PlanTask(
        "split",
        "group-1",
        TaskKind.SPLIT_SUBTITLES,
        (full.artifact_id,),
        (spoken.artifact_id,),
        (translate.task_id,),
    )
    intent = GroupIntent(
        "group-1",
        RunMode.AUTO,
        ProductIntent(requested_products=frozenset({ProductKind.SPOKEN_PL})),
    )
    group = GroupPlan(
        "group-1",
        intent,
        tuple(artifact.artifact_id for artifact in (video, source, full, spoken)),
        (extract.task_id, translate.task_id, split.task_id),
    )
    settings: RunSettingsSnapshot = _settings()
    plan = ExecutionPlan((group,), (video, source, full, spoken), (extract, translate, split), ())
    run_root = tmp_path / "tmp" / "run-1"
    sink = _RunEventSink()

    with RunSession(run_root) as session:
        handlers = ExecutionHandlers(
            ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
            lambda _: SubtitleTaskHandler(run_root=run_root),
            lambda _: TranslationTaskHandler(_TranslationService(), run_root=run_root),
        )
        scheduler = GraphScheduler(
            handlers,
            settings=settings,
            run_id="run-1",
            session=session,
        )
        result = scheduler.run(plan, cancel=NeverCancelledToken(), events=sink)
        final_path: Path = result.groups[0].task_results[-1].outputs[0].path
        assert "PL Hello" in final_path.read_text(encoding="utf-8")

    assert result.groups[0].status is GroupStatus.SUCCEEDED
    assert run_root.exists() is False


def test_planner_to_scheduler_executes_standalone_text_plan(tmp_path: Path) -> None:
    source_path = tmp_path / "episode.txt"
    source_path.write_text("Hello from a standalone file.", encoding="utf-8")
    source = _ready("text-source", ArtifactKind.STANDALONE_TEXT, source_path)
    source_group = SourceGroup("group-1", "episode", tmp_path, (source,))
    inspected = InspectedSourceGroup(source_group, (source,), {}, ())
    products = ProductIntent(frozenset({ProductKind.FULL_PL}))
    plan: ExecutionPlan = plan_auto(
        (inspected,),
        AutoPreset("default", "Default", products),
        _settings(),
    )
    run_root = tmp_path / "tmp" / "run-txt"
    published = tmp_path / "episode.pl.srt"

    with RunSession(run_root) as session:
        handlers = ExecutionHandlers(
            ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
            lambda _: SubtitleTaskHandler(run_root=run_root),
            lambda _: TranslationTaskHandler(_TranslationService(), run_root=run_root),
            publish=PublishTaskHandler(run_root=run_root, source_groups={source_group.group_id: source_group}),
        )
        result = GraphScheduler(
            handlers,
            settings=_settings(),
            run_id="run-txt",
            session=session,
        ).run(plan, cancel=NeverCancelledToken(), events=_RunEventSink())

    assert result.groups[0].status is GroupStatus.SUCCEEDED
    assert "PL Hello from a standalone file." in published.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "streams",
    [
        pytest.param("spoken", marks=requires_binaries(Binary.FFMPEG, Binary.FFPROBE)),
        "displayed",
        pytest.param("both", marks=requires_binaries(Binary.FFMPEG, Binary.FFPROBE)),
    ],
)
def test_planner_scheduler_completes_independent_subtitle_branches(tmp_path: Path, streams: str) -> None:
    inspected: InspectedSourceGroup = _subtitle_branch_group(tmp_path, streams)
    source_group: SourceGroup = inspected.source
    products: ProductIntent = ProductIntent(
        frozenset(
            {
                ProductKind.FULL_PL,
                ProductKind.SPOKEN_PL,
                ProductKind.DISPLAYED_PL,
                ProductKind.NARRATION_AUDIO,
                ProductKind.MKV,
                ProductKind.MP4,
            }
        ),
        burn_subtitle_product=BurnSubtitleProduct.DISPLAYED_PL,
        mkv_tracks=frozenset({MkvTrackProduct.NARRATION_AUDIO, MkvTrackProduct.DISPLAYED_PL_SUBTITLES}),
        mp4_audio_source=Mp4AudioSource.NARRATION,
    )
    intent: GroupIntent = GroupIntent("group-1", RunMode.MANUAL, products, selected_audio_artifact_id="audio")
    plan: ExecutionPlan = plan_manual(
        (inspected,), {"group-1": intent}, replace(_settings(), audio_output_profile="wav")
    )
    assert plan.can_execute
    translation: Mock = Mock(wraps=_TranslationService())
    tts: Mock = Mock()
    tts.synthesize.side_effect = lambda batch, **kwargs: _synthesize_pcm_batch(batch, tmp_path)
    mixer: Mock = Mock()
    mixer.render.side_effect = lambda request, **kwargs: _render_pcm_clip(request)
    run_root: Path = tmp_path / "tmp" / "run-branches"
    sink: _RunEventSink = _RunEventSink()
    composer: _Composer = _Composer()

    with RunSession(run_root) as session:
        handlers: ExecutionHandlers = ExecutionHandlers(
            ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
            lambda _: SubtitleTaskHandler(run_root=run_root),
            lambda _: TranslationTaskHandler(translation, run_root=run_root),
            tts=lambda _: TtsTaskHandler(tts, run_root=run_root, group_ranks={"group-1": 0}),
            audio=lambda _: AudioTaskHandler(mixer, Mock(), run_root=run_root),
            composition=lambda _: CompositionTaskHandler(composer, run_root=run_root),
            publish=PublishTaskHandler(run_root=run_root, source_groups={"group-1": source_group}),
        )
        result: RunResult = GraphScheduler(handlers, settings=_settings(), run_id="run-branches", session=session).run(
            plan, cancel=NeverCancelledToken(), events=sink
        )

    translation.translate_file.assert_called_once()
    assert result.groups[0].status is (GroupStatus.PARTIAL if streams == "displayed" else GroupStatus.SUCCEEDED)
    assert result.groups[0].error_messages == (
        ("Subtitle file contains no lines to read aloud",) if streams == "displayed" else ()
    )
    expected: set[str] = {"episode.pl.ass"}
    if streams != "displayed":
        expected.update({"episode.spoken.pl.ass", "episode.wav", "episode.pl.mkv", "episode.pl.mp4"})
        assert len(composer.requests) == 2
        if streams == "spoken":
            assert all(
                request.burn_subtitle is None and not request.attached_subtitles for request in composer.requests
            )
        assert all(request.narration_audio is not None for request in composer.requests)
        tts.synthesize.assert_called_once()
        batch: SpeechBatch = tts.synthesize.call_args.args[0]
        assert [request.text for request in batch.requests] == ["PL Hello"]
        assert [event.text for event in load_subtitles(tmp_path / "episode.spoken.pl.ass")] == ["PL Hello"]
        with wave.open(str(tmp_path / "episode.wav"), "rb") as recording:
            assert recording.getnframes() == 12_000
            assert recording.readframes(12_000) == b"\x01\x00" * 12_000
    else:
        tts.synthesize.assert_not_called()
        mixer.render.assert_not_called()
        assert not (tmp_path / "episode.spoken.pl.ass").exists()
        assert not (tmp_path / "episode.wav").exists()
    if streams != "spoken":
        expected.add("episode.displayed.pl.ass")
        assert [event.text for event in load_subtitles(tmp_path / "episode.displayed.pl.ass")] == [r"{\p1}m 0 0 l 1 1"]
    else:
        assert not (tmp_path / "episode.displayed.pl.ass").exists()
    assert {product.path.name for product in result.groups[0].products} == expected
    assert all(product.metadata["published"] is True for product in result.groups[0].products)
    finished: list[str | None] = [event.task_id for event in sink.events if event.kind is RunEventKind.TASK_FINISHED]
    assert len(finished) == len(set(finished)) == len(plan.tasks)
    assert all(
        event.state is not TaskState.RUNNING for event in sink.events if event.kind is RunEventKind.TASK_FINISHED
    )


def test_plain_srt_containers_report_the_omitted_displayed_layer_without_translation(tmp_path: Path) -> None:
    source_path: Path = tmp_path / "episode.srt"
    _write_srt(source_path)
    source: Artifact = replace(
        _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path), subtitle_format="srt", language="eng"
    )
    video_path: Path = tmp_path / "episode.mkv"
    video_path.write_bytes(b"video source")
    video: Artifact = replace(_ready("video", ArtifactKind.VIDEO_MKV, video_path), duration_us=10_000_000)
    source_group: SourceGroup = SourceGroup("group-1", "episode", tmp_path, (source, video))
    inspected: InspectedSourceGroup = InspectedSourceGroup(
        source_group,
        source_group.artifacts,
        {video.artifact_id: FakeMediaProbe().identify(video_path, cancel=NeverCancelledToken(), timeout_s=30.0)},
        (),
    )
    products: ProductIntent = ProductIntent(
        frozenset({ProductKind.MKV, ProductKind.MP4}),
        burn_subtitle_product=BurnSubtitleProduct.DISPLAYED_PL,
        mkv_tracks=frozenset({MkvTrackProduct.DISPLAYED_PL_SUBTITLES}),
    )
    plan: ExecutionPlan = plan_auto((inspected,), AutoPreset("signless", "Signless", products), _settings())
    translation: Mock = Mock(wraps=_TranslationService())
    composer: _Composer = _Composer()
    run_root: Path = tmp_path / "tmp" / "run-srt"

    with RunSession(run_root) as session:
        handlers: ExecutionHandlers = ExecutionHandlers(
            ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
            lambda _: SubtitleTaskHandler(run_root=run_root),
            lambda _: TranslationTaskHandler(translation, run_root=run_root),
            composition=lambda _: CompositionTaskHandler(composer, run_root=run_root),
            publish=PublishTaskHandler(run_root=run_root, source_groups={"group-1": source_group}),
        )
        result: RunResult = GraphScheduler(handlers, settings=_settings(), run_id="run-srt", session=session).run(
            plan, cancel=NeverCancelledToken(), events=_RunEventSink()
        )

    translation.translate_file.assert_not_called()
    assert result.succeeded
    assert result.warnings == (DISPLAYED_ABSENCE_NOTE,)
    assert {product.path.name for product in result.groups[0].products} == {"episode.pl.mkv", "episode.pl.mp4"}
    assert len(composer.requests) == 2
    assert all(request.burn_subtitle is None and not request.attached_subtitles for request in composer.requests)


def _subtitle_branch_group(tmp_path: Path, streams: str) -> InspectedSourceGroup:
    source_path: Path = tmp_path / "episode.ass"
    _write_ass(source_path)
    subtitles: SSAFile = load_subtitles(source_path)
    if streams != "both":
        subtitles.events = [subtitles.events[0 if streams == "spoken" else 1]]
    subtitles.save(str(source_path))
    source: Artifact = replace(
        _ready("source", ArtifactKind.SOURCE_SUBTITLES, source_path), subtitle_format="ass", language="eng"
    )
    audio_path: Path = tmp_path / "original.wav"
    _write_pcm_clip(audio_path)
    audio: Artifact = replace(_ready("audio", ArtifactKind.SOURCE_AUDIO, audio_path), duration_us=10_000_000)
    video_path: Path = tmp_path / "episode.mkv"
    video_path.write_bytes(b"video source")
    video: Artifact = replace(_ready("video", ArtifactKind.VIDEO_MKV, video_path), duration_us=10_000_000)
    source_group: SourceGroup = SourceGroup("group-1", "episode", tmp_path, (source, audio, video))
    return InspectedSourceGroup(
        source_group,
        source_group.artifacts,
        {video.artifact_id: FakeMediaProbe().identify(video_path, cancel=NeverCancelledToken(), timeout_s=30.0)},
        (),
    )


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
@pytest.mark.parametrize("target", [ProductKind.MKV, ProductKind.MP4])
def test_confirmed_absence_restarts_before_real_composition_without_retranslation(
    tmp_path: Path, target: ProductKind
) -> None:
    inspected: InspectedSourceGroup = _subtitle_branch_group(tmp_path, "spoken")
    video: Path = tmp_path / "episode.mkv"
    _write_synthetic_video(video)
    products: ProductIntent = ProductIntent(
        frozenset({ProductKind.DISPLAYED_PL, target}),
        burn_subtitle_product=BurnSubtitleProduct.DISPLAYED_PL
        if target is ProductKind.MP4
        else BurnSubtitleProduct.NONE,
        mkv_tracks=frozenset({MkvTrackProduct.DISPLAYED_PL_SUBTITLES}) if target is ProductKind.MKV else frozenset(),
    )
    plan: ExecutionPlan = plan_auto((inspected,), AutoPreset("signless", "Signless", products), _settings())
    run_root: Path = tmp_path / "tmp" / "restart"
    journal_path: Path = tmp_path / "restart.json"
    journal: RunJournal = RunJournal.create(journal_path, plan, run_root)
    with RunSession(run_root) as initial_session:
        initial_session.preserve()
    translation: Mock = Mock(wraps=_TranslationService())
    handlers: ExecutionHandlers = ExecutionHandlers(
        ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
        lambda _: SubtitleTaskHandler(run_root=run_root),
        lambda _: TranslationTaskHandler(translation, run_root=run_root),
        composition=lambda _: CompositionTaskHandler(
            CompositionService(CompositionConfig(), ffmpeg=FFMPEG, ffprobe=FFPROBE), run_root=run_root
        ),
        publish=PublishTaskHandler(run_root=run_root, source_groups={"group-1": inspected.source}),
    )
    store: ArtifactStore = ArtifactStore(plan.artifacts, {"group-1": run_root / "group-1"})

    def commit(action: Callable[[], None]) -> bool:
        action()
        return True

    for task in plan.tasks:
        if task.kind in {TaskKind.COMPOSE_MKV, TaskKind.COMPOSE_MP4}:
            continue
        output: TaskResult = handlers.execute(
            task, store.snapshot(task), _settings(), NeverCancelledToken(), _ProgressSink()
        )
        journal.prepare(task, output)
        journal.committed(store.register(task, output, commit))
    document: dict[str, object] = json.loads(journal_path.read_bytes())
    assert document["version"] == CHECKPOINT_VERSION
    assert document["outputs"]
    restored: RunJournal = RunJournal.load(journal_path)
    assert len(restored.plan.tasks) == 1
    assert all(task.kind in {TaskKind.COMPOSE_MKV, TaskKind.COMPOSE_MP4} for task in restored.plan.tasks)
    absent: tuple[Artifact, ...] = tuple(item for item in restored.plan.artifacts if item.state is ArtifactState.ABSENT)
    assert len(absent) == 2
    assert all(item.path is None for item in absent)
    assert all(
        item["artifact_id"] not in {artifact.artifact_id for artifact in absent}
        for item in json.loads(journal_path.read_bytes())["outputs"]
    )
    with RunSession(run_root, resume=True) as session:
        coordinator: GraphCoordinator = GraphCoordinator(_settings)
        try:
            result: RunResult = coordinator.submit(
                RunRequest(
                    "restart",
                    restored.plan,
                    session,
                    handlers,
                    NeverCancelledToken(),
                    _RunEventSink(),
                    journal=restored,
                )
            ).result(timeout=HANG_GUARD_S)
        finally:
            coordinator.close()
    assert result.succeeded
    translation.translate_file.assert_called_once()
    produced: Path = result.groups[0].products[0].path
    assert produced != video
    assert produced.stat().st_size > 0
    probe: subprocess.CompletedProcess[str] = subprocess.run(  # noqa: S603
        [str(FFPROBE), "-v", "error", "-of", "json", "-show_streams", str(produced)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert {stream["codec_type"] for stream in json.loads(probe.stdout)["streams"]} == {"video"}
    assert not (tmp_path / "episode.displayed.pl.ass").exists()
    assert not RunJournal.load(journal_path).plan.tasks


def _without_speed_up(manifest: Path) -> None:
    payload: dict[str, list[dict[str, object]]] = json.loads(manifest.read_bytes())
    for clip in payload["clips"]:
        del clip["speed_up_percent"]
    manifest.write_text(json.dumps(payload), encoding="utf-8")


def _cut_short(manifest: Path) -> None:
    manifest.write_bytes(manifest.read_bytes()[:40])


def _left_alone(manifest: Path) -> None:
    assert manifest.is_file()


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
@pytest.mark.parametrize(("change", "recordings"), [(_without_speed_up, 2), (_cut_short, 2), (_left_alone, 1)])
def test_a_run_stopped_before_the_mix_records_again_only_when_its_manifest_cannot_be_read(
    tmp_path: Path, change: Callable[[Path], None], recordings: int
) -> None:
    inspected: InspectedSourceGroup = _subtitle_branch_group(tmp_path, "spoken")
    settings: RunSettingsSnapshot = replace(_settings(), audio_output_profile="wav")
    preset: AutoPreset = AutoPreset("voice", "Voice", ProductIntent(frozenset({ProductKind.NARRATION_AUDIO})))
    plan: ExecutionPlan = plan_auto((inspected,), preset, settings)
    run_root: Path = tmp_path / "tmp" / "stopped"
    journal_path: Path = tmp_path / "stopped.json"
    journal: RunJournal = RunJournal.create(journal_path, plan, run_root)
    with RunSession(run_root) as initial_session:
        initial_session.preserve()
    tts: Mock = Mock()
    tts.synthesize.side_effect = lambda batch, **kwargs: _synthesize_pcm_batch(batch, tmp_path)
    mixer: Mock = Mock()
    mixer.render.side_effect = lambda request, **kwargs: _render_pcm_clip(request)
    handlers: ExecutionHandlers = ExecutionHandlers(
        ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
        lambda _: SubtitleTaskHandler(run_root=run_root),
        lambda _: TranslationTaskHandler(_TranslationService(), run_root=run_root),
        tts=lambda _: TtsTaskHandler(tts, run_root=run_root, group_ranks={"group-1": 0}),
        audio=lambda _: AudioTaskHandler(mixer, Mock(), run_root=run_root),
        publish=PublishTaskHandler(run_root=run_root, source_groups={"group-1": inspected.source}),
    )
    store: ArtifactStore = ArtifactStore(plan.artifacts, {"group-1": run_root / "group-1"})

    def commit(action: Callable[[], None]) -> bool:
        action()
        return True

    for task in itertools.takewhile(lambda item: item.kind is not TaskKind.MIX_NARRATION, plan.tasks):
        output: TaskResult = handlers.execute(
            task, store.snapshot(task), settings, NeverCancelledToken(), _ProgressSink()
        )
        if task.kind is TaskKind.SYNTHESIZE_SPEECH:
            change(output.outputs[0].path)
        journal.prepare(task, output)
        journal.committed(store.register(task, output, commit))
    warnings: list[Record] = []
    sink: int = loguru_logger.add(lambda message: warnings.append(message.record), level="WARNING")
    try:
        restored: RunJournal = RunJournal.load(journal_path)
        restored.rebase(replan((inspected,), restored.plan, settings))
        restored.persist()
    finally:
        loguru_logger.remove(sink)
    with RunSession(run_root, resume=True) as session:
        coordinator: GraphCoordinator = GraphCoordinator(lambda: settings)
        try:
            result: RunResult = coordinator.submit(
                RunRequest(
                    "stopped",
                    restored.plan,
                    session,
                    handlers,
                    NeverCancelledToken(),
                    _RunEventSink(),
                    journal=restored,
                )
            ).result(timeout=HANG_GUARD_S)
        finally:
            coordinator.close()

    assert result.succeeded
    assert (tmp_path / "episode.wav").stat().st_size > 0
    assert tts.synthesize.call_count == recordings
    mixer.render.assert_called_once()
    assert not RunJournal.load(journal_path).plan.tasks
    assert [record["extra"]["group_id"] for record in warnings if "unreadable manifest" in record["message"]] == [
        "group-1"
    ] * (recordings - 1)


def _write_pcm_clip(path: Path) -> None:
    with wave.open(str(path), "wb") as recording:
        recording.setnchannels(1)
        recording.setsampwidth(2)
        recording.setframerate(24_000)
        recording.writeframes(b"\x01\x00" * 12_000)


@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
@pytest.mark.parametrize("boundary", ["no_store", "ready", "held", "halted", "deleted"])
def test_signless_narration_and_video_reach_library_and_do_not_restart(  # noqa: PLR0915
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    ready: bool = boundary not in {"no_store", "deleted"}
    if boundary == "halted":
        monkeypatch.setattr(ReadyStore, "execute", Mock(side_effect=OSError("Relocation interrupted")))
    monkeypatch.setattr("anishift.application.watch.QUIET_S", 0.0)
    _subtitle_branch_group(tmp_path, "spoken")
    _write_synthetic_video(tmp_path / "episode.mkv")
    (tmp_path / "original.wav").unlink()
    (tmp_path / "episode.pl.ass").write_bytes((tmp_path / "episode.ass").read_bytes())
    _write_pcm_clip(tmp_path / "episode.wav")
    products: ProductIntent = ProductIntent(
        frozenset({ProductKind.NARRATION_AUDIO, ProductKind.MKV, ProductKind.DISPLAYED_PL}),
        mkv_tracks=frozenset({MkvTrackProduct.NARRATION_AUDIO, MkvTrackProduct.DISPLAYED_PL_SUBTITLES}),
    )
    preset: AutoPreset = AutoPreset("signless", "Signless", products)
    store: WatchStateStore = WatchStateStore(tmp_path / ".control" / "state.json")
    store.save(
        WatchState(
            policy=AutomationPolicy(auto_enabled=True),
            acquisitions=(
                _owned(
                    ("episode.mkv", "later.mkv"),
                    ("episode.mkv",),
                    RequestOrigin.USER,
                    (tmp_path / "episode.mkv").stat().st_size,
                    directory="",
                ),
            )
            if boundary == "held"
            else (),
        )
    )
    translation: Mock = Mock(wraps=_TranslationService())
    composer: Mock = Mock(wraps=CompositionService(CompositionConfig(), ffmpeg=FFMPEG, ffprobe=FFPROBE))

    def handlers(
        run_root: Path, plan: ExecutionPlan, source_groups: Mapping[str, InspectedSourceGroup]
    ) -> ExecutionHandlers:
        del plan
        return ExecutionHandlers(
            ExtractionTaskHandler(_ExtractionService(), run_root=run_root, timeout_s=30.0),
            lambda _: SubtitleTaskHandler(run_root=run_root),
            lambda _: TranslationTaskHandler(translation, run_root=run_root),
            composition=lambda _: CompositionTaskHandler(composer, run_root=run_root),
            publish=PublishTaskHandler(
                run_root=run_root, source_groups={key: value.source for key, value in source_groups.items()}
            ),
        )

    def service() -> AppService:
        return AppService(
            workspace_root=tmp_path,
            settings=Settings(_env_file=None),
            user_settings=UserSettings(tts_output_profile="wav"),
            inspector=WorkspaceInspector(FakeMediaProbe()),
            handler_factory=handlers,
            preset_loader=lambda: AutoPresetFile(1, (preset,), preset.preset_id),
        )

    first: AppService = service()
    first.discover()
    initial_plan: ExecutionPlan = first.plan_auto(tuple(group.group_id for group in first.discover().groups), preset)
    assert initial_plan.can_execute, initial_plan.problems
    with _notifications(first, store, ready=ready) as (owner, frames, _opened):
        _reconcile_automatic(owner)
        assert _await(lambda: bool(owner.state.requests) and owner.state.requests[0].state is RequestState.SUCCEEDED)
        if ready and boundary != "halted":
            assert _await(lambda: bool(frames))
            assert owner.handle(_request("library_refresh")).ok
            library: tuple[LibrarySet, ...] = owner._on_owner(lambda: owner._ready_library)
            assert len(library) == 1
            assert library[0].available
            assert library[0].main_result is not None
            assert (tmp_path / library[0].main_result).stat().st_size > 0
            if boundary == "held":
                assert owner.state.ready_groups[0].pending_sources == ("episode.mkv",)
                assert (tmp_path / "episode.mkv").is_file()
        run_id: str = owner.state.requests[0].request_id
        if boundary != "halted":
            response: ControlResponse = owner.handle(_request("run_result", {"run_id": run_id}))
            assert response.result["result"]["warnings"] == [DISPLAYED_ABSENCE_NOTE]  # type: ignore[index]
        if boundary == "halted":
            assert _await(lambda: bool(owner._on_owner(lambda: owner._ready_problems)))
            assert (tmp_path / "episode.mkv").is_file()
    if boundary == "deleted":
        (tmp_path / "episode.pl.mkv").unlink()
    if boundary == "no_store":
        assert RunJournal.load(store.run_path(run_id)).plan.tasks == ()
    with _notifications(service(), store, ready=ready) as (owner, _frames, _opened):
        _reconcile_automatic(owner)
        if boundary == "deleted":
            assert _await(lambda: len(owner.state.requests) == 2)
            assert _await(lambda: owner.state.requests[-1].state is RequestState.SUCCEEDED)
            assert (tmp_path / "episode.pl.mkv").stat().st_size > 0
            assert composer.compose_container.call_count == 2
            return
        assert [item.request_id for item in owner.state.requests] == [run_id]
        if boundary == "no_store":
            response = owner.handle(_request("run_result", {"run_id": run_id}))
            assert response.result["result"]["warnings"] == [DISPLAYED_ABSENCE_NOTE]  # type: ignore[index]
            inspected: InspectedSourceGroup = owner._on_owner(lambda: owner._library.groups[0])  # type: ignore[union-attr]
            missing_audio: InspectedSourceGroup = replace(
                inspected, artifacts=tuple(a for a in inspected.artifacts if a.kind is not ArtifactKind.NARRATION_AUDIO)
            )
            assert owner._on_owner(lambda: owner._confirmed_absence_completes(inspected, preset))
            assert not owner._on_owner(lambda: owner._confirmed_absence_completes(missing_audio, preset))
        composer.compose_container.assert_called_once()
        assert not composer.compose_container.call_args.args[0].attached_subtitles
        assert composer.compose_container.call_args.args[0].narration_audio is not None
        assert translation.translate_file.call_count == 0


def _write_synthetic_video(path: Path) -> None:
    subprocess.run(  # noqa: S603
        [
            str(FFMPEG),
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x120:rate=10:duration=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def _synthesize_pcm_batch(batch: SpeechBatch, root: Path) -> SpeechBatchResult:
    executions: list[SynthesizedRequest] = []
    for request in batch.requests:
        path: Path = root / f"{request.request_id}.wav"
        _write_pcm_clip(path)
        clip: SpeechClip = SpeechClip(
            request.request_id, path, AudioFormat.WAV, 24_000, 1, 500, "edge", "edge-default", "voice", 1, 10.0, False
        )
        executions.append(SynthesizedRequest(request, SynthesisStatus.SYNTHESIZED, clip, "", 0))
    count: int = len(executions)
    stats: SpeechBatchStats = SpeechBatchStats(count, count, 0, 0, 0, count, 0, 10.0, "edge", "edge-default", "voice")
    return SpeechBatchResult(batch.scope_id, SpeechBatchStatus.COMPLETED, tuple(executions), stats, None)


def _render_pcm_clip(request: AudioRenderRequest) -> AudioRenderResult:
    assert len(request.clips) == 1
    assert request.clips[0].start_ms == 0
    assert request.clips[0].end_ms == 1000
    assert request.source_audio_path is not None
    request.destination.write_bytes(request.clips[0].clip_path.read_bytes())
    return AudioRenderResult(
        request.scope_id, AudioRenderStatus.COMPLETED, None, request.destination, None, (), (), "n", "m"
    )
