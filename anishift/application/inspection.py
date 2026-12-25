"""Workspace inspection through media probing and complete artifact validation."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

from PIL import Image, ImageOps

from anishift.application.artifacts import (
    Artifact,
    ArtifactKind,
    ArtifactLifetime,
    ArtifactState,
    GroupConflict,
    SourceGroup,
    create_artifact_id,
)
from anishift.application.cancellation import CancellationToken
from anishift.application.control_views import encode_view
from anishift.application.discovery import SOURCE_SUBTITLE_FORMATS, DiscoveryResult
from anishift.application.intents import ExternalAudioRole
from anishift.application.selection import audio_misses_video, choose_primary_video
from anishift.errors import (
    AniShiftError,
    ErrorCode,
    ErrorContext,
    ExecutionError,
    MediaProbeError,
    ToolsUnavailableError,
)
from anishift.platform.binaries import Binary, require_binary
from anishift.platform.directory_watch import source_is_available
from anishift.platform.local_control import MAX_FRAME_BYTES
from anishift.services.media._process import (
    ProcessExecutionError,
    ProcessFailureReason,
    ProcessRunner,
    SubprocessRunner,
)
from anishift.services.media.probe import MediaProbe
from anishift.services.media.types import MediaCatalog
from anishift.services.subtitles.errors import SubtitleError
from anishift.services.subtitles.service import load_subtitles

# ── Constants ─────────────────────────────────────────────────────────────────

_DEFAULT_PROBE_TIMEOUT_SECONDS: Final[float] = 120.0
"""Default upper bound for one media or audio inspection subprocess."""

NARRATION_DURATION_TOLERANCE_US: Final[int] = 10_000_000
"""Accepted gap between a narration track and the picture; a truncated render is off by far more."""


_MAX_INSPECTION_WORKERS: Final[int] = 8
"""Upper bound on groups probed at once, because probing waits on subprocesses."""

_SUPPORTED_IMAGE_FORMATS: Final[frozenset[str]] = frozenset({"JPEG", "PNG"})
"""Pillow format names a cover still may really be written in, judged by content rather than by extension."""

_BUSY: Final[str] = "source_busy"
"""Warning code of a file another process still writes."""

_UNREADABLE: Final[str] = "media_invalid"
"""Warning code of a video its probe could not identify."""

_UNSETTLED: Final[frozenset[str]] = frozenset({_BUSY, _UNREADABLE})
"""Warning codes whose group is never reused, because the next look at the same file may succeed."""

_WORKSPACE_PAGE_BYTES: Final[int] = MAX_FRAME_BYTES // 2
"""Encoded groups one workspace page holds at most, leaving the rest of its frame to the envelope."""


@dataclass(frozen=True, slots=True)
class InspectionWarning:
    """One invalid artifact retained for user-visible manual diagnostics."""

    code: str
    message: str
    group_id: str
    artifact_id: str


@dataclass(frozen=True, slots=True)
class InspectedSourceGroup:
    """A discovery group enriched with validated artifacts and media catalogs."""

    source: SourceGroup
    artifacts: tuple[Artifact, ...]
    media_catalogs: Mapping[str, MediaCatalog]
    conflicts: tuple[GroupConflict, ...]

    def __post_init__(self) -> None:
        artifact_ids: tuple[str, ...] = tuple(artifact.artifact_id for artifact in self.artifacts)
        if len(artifact_ids) != len(set(artifact_ids)):
            msg = "Inspected artifact IDs must be unique"
            raise ValueError(msg)
        if any(artifact.group_id != self.source.group_id for artifact in self.artifacts):
            msg = "Inspected artifacts must belong to their source group"
            raise ValueError(msg)
        catalogs: dict[str, MediaCatalog] = dict(self.media_catalogs)
        if any(artifact_id not in artifact_ids for artifact_id in catalogs):
            msg = "Media catalog must reference an inspected artifact"
            raise ValueError(msg)
        object.__setattr__(self, "media_catalogs", MappingProxyType(catalogs))

    @property
    def group_id(self) -> str:
        """Return the stable ID of the underlying source group."""
        return self.source.group_id


@dataclass(frozen=True, slots=True)
class InspectedWorkspace:
    """Immutable validated input passed to the product planner."""

    groups: tuple[InspectedSourceGroup, ...]
    warnings: tuple[InspectionWarning, ...]

    @property
    def pending_paths(self) -> tuple[Path, ...]:
        """Return sources waiting for an active writer to release them."""
        return self._warned_paths(_BUSY)

    @property
    def unread_paths(self) -> tuple[Path, ...]:
        """Return videos whose last probe failed."""
        return self._warned_paths(_UNREADABLE)

    def _warned_paths(self, code: str) -> tuple[Path, ...]:
        warned: set[str] = {warning.artifact_id for warning in self.warnings if warning.code == code}
        return tuple(
            artifact.path
            for group in self.groups
            for artifact in group.artifacts
            if artifact.artifact_id in warned and artifact.path is not None
        )


@dataclass(frozen=True, slots=True)
class WorkspacePage:
    """Consecutive groups of one inspected workspace, small enough for one control frame."""

    groups: tuple[InspectedSourceGroup, ...]
    warnings: tuple[InspectionWarning, ...]
    next_offset: int | None
    revision: str


@dataclass(frozen=True, slots=True)
class EncodedWorkspace:
    """One inspected workspace with the encoded size of every group and the revision of the whole."""

    workspace: InspectedWorkspace
    sizes: tuple[int, ...]
    revision: str


def encode_workspace(workspace: InspectedWorkspace) -> EncodedWorkspace:
    """Encode *workspace* once, measuring each group and naming its revision."""
    document: dict[str, object] = encode_view(workspace)
    return EncodedWorkspace(
        workspace=workspace,
        sizes=tuple(len(_json_bytes(group)) for group in cast("list[object]", document["groups"])),
        revision=sha256(_json_bytes(document)).hexdigest(),
    )


def workspace_page(encoded: EncodedWorkspace, offset: int) -> WorkspacePage:
    """Return the groups from *offset* that fit one page, with their warnings and the workspace revision."""
    sizes: tuple[int, ...] = encoded.sizes
    end: int = offset
    used: int = 0
    while end < len(sizes) and (end == offset or used + sizes[end] <= _WORKSPACE_PAGE_BYTES):
        used += sizes[end]
        end += 1
    groups: tuple[InspectedSourceGroup, ...] = encoded.workspace.groups[offset:end]
    shown: frozenset[str] = frozenset(group.group_id for group in groups)
    return WorkspacePage(
        groups=groups,
        warnings=tuple(warning for warning in encoded.workspace.warnings if warning.group_id in shown),
        next_offset=end if end < len(sizes) else None,
        revision=encoded.revision,
    )


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode()


@dataclass(frozen=True, slots=True)
class _CachedInspection:
    fingerprints: Mapping[str, tuple[str, int, int]]
    group: InspectedSourceGroup
    warnings: tuple[InspectionWarning, ...]


class WorkspaceInspector:
    """Validate discovery results without mutating their source artifacts."""

    def __init__(
        self,
        probe: MediaProbe,
        *,
        runner: ProcessRunner | None = None,
        ffmpeg: Path | None = None,
        timeout_s: float = _DEFAULT_PROBE_TIMEOUT_SECONDS,
        audio_tolerance_us: int = NARRATION_DURATION_TOLERANCE_US,
    ) -> None:
        if timeout_s <= 0 or audio_tolerance_us < 0:
            msg = "Inspection timeout must be positive and audio tolerance non-negative"
            raise ValueError(msg)
        self._probe: MediaProbe = probe
        self._runner: ProcessRunner = runner or SubprocessRunner()
        self._ffmpeg: Path | None = ffmpeg
        self._timeout_s: float = timeout_s
        self._audio_tolerance_us: int = audio_tolerance_us
        self._cache: dict[str, _CachedInspection] = {}

    @property
    def probe(self) -> MediaProbe:
        """Container probe composed for this workspace."""
        return self._probe

    def inspect(
        self,
        discovery: DiscoveryResult,
        *,
        cancel: CancellationToken,
    ) -> InspectedWorkspace:
        """Probe containers and validate local artifact contents group by group."""
        cancel.raise_if_cancelled()
        sources: tuple[SourceGroup, ...] = discovery.groups
        if not sources:
            self._cache.clear()
            return InspectedWorkspace(groups=(), warnings=())
        with ThreadPoolExecutor(
            max_workers=min(len(sources), _MAX_INSPECTION_WORKERS),
            thread_name_prefix="anishift-inspect",
        ) as pool:
            inspected: tuple[_CachedInspection, ...] = tuple(
                pool.map(lambda source: self._inspect_cached(source, cancel=cancel), sources)
            )
        cancel.raise_if_cancelled()
        self._cache = {
            item.group.group_id: self._cache.get(item.group.group_id, item)
            if any(warning.code == _BUSY for warning in item.warnings)
            else item
            for item in inspected
        }
        return InspectedWorkspace(
            groups=tuple(item.group for item in inspected),
            warnings=tuple(warning for item in inspected for warning in item.warnings),
        )

    def _inspect_cached(self, source: SourceGroup, *, cancel: CancellationToken) -> _CachedInspection:
        cancel.raise_if_cancelled()
        fingerprints: dict[str, tuple[str, int, int]] = {
            artifact.artifact_id: path_stamp(artifact.path) for artifact in source.artifacts
        }
        previous: _CachedInspection | None = self._cache.get(source.group_id)
        busy: tuple[Artifact, ...] = tuple(
            artifact
            for artifact in source.artifacts
            if artifact.path is not None and artifact.path.is_file() and not source_is_available(artifact.path)
        )
        if busy:
            return _CachedInspection(
                fingerprints,
                InspectedSourceGroup(
                    source,
                    tuple(replace(artifact, state=ArtifactState.MISSING) for artifact in source.artifacts),
                    {},
                    source.conflicts,
                ),
                tuple(
                    InspectionWarning(
                        _BUSY,
                        "File is still being written or is unavailable",
                        source.group_id,
                        artifact.artifact_id,
                    )
                    for artifact in busy
                ),
            )
        if previous is not None and any(warning.code in _UNSETTLED for warning in previous.warnings):
            previous = None
        if previous is not None and previous.fingerprints == fingerprints and previous.group.source == source:
            return previous
        group: InspectedSourceGroup
        warnings: tuple[InspectionWarning, ...]
        group, warnings = self._inspect_group(source, cancel=cancel, previous=previous, fingerprints=fingerprints)
        return _CachedInspection(fingerprints, group, warnings)

    def register_external_subtitle(
        self,
        group: InspectedSourceGroup,
        path: Path,
        *,
        declared_language: str | None,
        cancel: CancellationToken,
    ) -> InspectedSourceGroup:
        """Validate and register one manual ASS, SSA, or SRT source outside discovery."""
        cancel.raise_if_cancelled()
        subtitle_format: str | None = SOURCE_SUBTITLE_FORMATS.get(path.suffix.casefold())
        if subtitle_format is None:
            msg = "External subtitles must use ASS, SSA, or SRT format"
            raise ExecutionError(msg)
        language: str | None = _declared_language(declared_language)
        self._require_valid_subtitles(path, cancel=cancel)
        artifact: Artifact = Artifact(
            artifact_id=_external_artifact_id(group.group_id, ArtifactKind.SOURCE_SUBTITLES, path),
            group_id=group.group_id,
            kind=ArtifactKind.SOURCE_SUBTITLES,
            path=path,
            state=ArtifactState.READY,
            lifetime=ArtifactLifetime.SOURCE,
            planned_destination=path,
            language=language,
            subtitle_format=subtitle_format,
        )
        return _append_external_artifact(group, artifact)

    def register_external_audio(
        self,
        group: InspectedSourceGroup,
        path: Path,
        *,
        role: ExternalAudioRole,
        cancel: CancellationToken,
    ) -> InspectedSourceGroup:
        """Fully decode and register one manual audio source with duration parity."""
        cancel.raise_if_cancelled()
        duration_us: int = self._decode_audio_duration(path, cancel=cancel)
        video_duration_us: int = _primary_video_duration(group)
        kind: ArtifactKind = (
            ArtifactKind.SOURCE_AUDIO if role is ExternalAudioRole.SOURCE_AUDIO else ArtifactKind.NARRATION_AUDIO
        )
        if audio_misses_video(kind, duration_us, video_duration_us, self._audio_tolerance_us):
            msg = "External audio duration differs from the selected video beyond tolerance"
            raise ExecutionError(msg)
        artifact: Artifact = Artifact(
            artifact_id=_external_artifact_id(group.group_id, kind, path),
            group_id=group.group_id,
            kind=kind,
            path=path,
            state=ArtifactState.READY,
            lifetime=ArtifactLifetime.SOURCE,
            planned_destination=path,
            audio_codec=None,
            duration_us=duration_us,
        )
        return _append_external_artifact(group, artifact)

    def _inspect_group(
        self,
        source: SourceGroup,
        *,
        cancel: CancellationToken,
        previous: _CachedInspection | None,
        fingerprints: Mapping[str, tuple[str, int, int]],
    ) -> tuple[InspectedSourceGroup, tuple[InspectionWarning, ...]]:
        cancel.raise_if_cancelled()
        catalogs: dict[str, MediaCatalog] = {}
        artifacts: list[Artifact] = []
        warnings: list[InspectionWarning] = []
        for artifact in source.artifacts:
            if artifact.kind in {ArtifactKind.VIDEO_MKV, ArtifactKind.VIDEO_MP4}:
                inspected, catalog, warning = self._inspect_changed_video(
                    artifact,
                    cancel=cancel,
                    previous=previous,
                    fingerprint=fingerprints[artifact.artifact_id],
                )
                artifacts.append(inspected)
                if catalog is not None:
                    catalogs[artifact.artifact_id] = catalog
                if warning is not None:
                    warnings.append(warning)
                continue
            artifacts.append(artifact)

        enriched: list[Artifact] = []
        for artifact in artifacts:
            inspected, warning = self._inspect_non_video(
                artifact,
                catalogs=catalogs,
                cancel=cancel,
            )
            enriched.append(inspected)
            if warning is not None:
                warnings.append(warning)
        return (
            InspectedSourceGroup(
                source=source,
                artifacts=tuple(enriched),
                media_catalogs=catalogs,
                conflicts=source.conflicts,
            ),
            tuple(warnings),
        )

    def _inspect_changed_video(
        self,
        artifact: Artifact,
        *,
        cancel: CancellationToken,
        previous: _CachedInspection | None,
        fingerprint: tuple[str, int, int],
    ) -> tuple[Artifact, MediaCatalog | None, InspectionWarning | None]:
        if previous is None or previous.fingerprints.get(artifact.artifact_id) != fingerprint:
            return self._inspect_video(artifact, cancel=cancel)
        known: Artifact = next(item for item in previous.group.artifacts if item.artifact_id == artifact.artifact_id)
        warning: InspectionWarning | None = next(
            (item for item in previous.warnings if item.artifact_id == artifact.artifact_id),
            None,
        )
        return known, previous.group.media_catalogs.get(artifact.artifact_id), warning

    def _inspect_video(
        self,
        artifact: Artifact,
        *,
        cancel: CancellationToken,
    ) -> tuple[Artifact, MediaCatalog | None, InspectionWarning | None]:
        if artifact.path is None:
            return self._invalid(artifact, "media_missing", "Media source has no path")
        try:
            catalog: MediaCatalog = self._probe.identify(
                artifact.path,
                cancel=cancel,
                timeout_s=self._timeout_s,
            )
        except MediaProbeError as error:
            if error.context.code is ErrorCode.CANCELLED:
                raise
            _require_started(error)
            invalid, _, warning = self._invalid(
                artifact,
                _UNREADABLE,
                "Media source could not be identified",
            )
            return invalid, None, warning
        return replace(artifact, state=ArtifactState.READY, duration_us=catalog.duration_us), catalog, None

    def _inspect_non_video(
        self,
        artifact: Artifact,
        *,
        catalogs: Mapping[str, MediaCatalog],
        cancel: CancellationToken,
    ) -> tuple[Artifact, InspectionWarning | None]:
        if artifact.kind in {
            ArtifactKind.SOURCE_SUBTITLES,
            ArtifactKind.FULL_PL,
            ArtifactKind.SPOKEN_PL,
            ArtifactKind.DISPLAYED_PL,
        }:
            return self._inspect_subtitles(artifact, cancel=cancel)
        if artifact.kind in {ArtifactKind.STANDALONE_TEXT, ArtifactKind.TRANSLATED_TEXT}:
            return self._inspect_text(artifact, cancel=cancel)
        if artifact.kind in {ArtifactKind.NARRATION_AUDIO, ArtifactKind.SOURCE_AUDIO}:
            return self._inspect_audio(artifact, catalogs=catalogs, cancel=cancel)
        if artifact.kind is ArtifactKind.SOURCE_IMAGE:
            return self._inspect_image(artifact, cancel=cancel)
        return artifact, None

    def _inspect_image(
        self,
        artifact: Artifact,
        *,
        cancel: CancellationToken,
    ) -> tuple[Artifact, InspectionWarning | None]:
        cancel.raise_if_cancelled()
        path: Path | None = artifact.path
        if path is None or not path.is_file() or path.stat().st_size == 0:
            invalid, _, warning = self._invalid(artifact, "image_invalid", "Image source is missing or empty")
            return invalid, warning
        if _oriented_image_size(path) is None:
            invalid, _, warning = self._invalid(
                artifact,
                "image_undecodable",
                "Image failed full decode or carries no usable dimensions",
            )
            return invalid, warning
        return replace(artifact, state=ArtifactState.READY), None

    def _inspect_subtitles(
        self,
        artifact: Artifact,
        *,
        cancel: CancellationToken,
    ) -> tuple[Artifact, InspectionWarning | None]:
        if artifact.path is None:
            invalid, _, warning = self._invalid(artifact, "subtitle_missing", "Subtitle has no path")
            return invalid, warning
        try:
            self._require_valid_subtitles(artifact.path, cancel=cancel)
        except ExecutionError as error:
            if error.context.code is ErrorCode.CANCELLED:
                raise
            invalid, _, warning = self._invalid(
                artifact,
                "subtitle_invalid",
                "Subtitle file is empty or invalid",
            )
            return invalid, warning
        language: str | None = artifact.language
        if artifact.kind in {ArtifactKind.FULL_PL, ArtifactKind.SPOKEN_PL, ArtifactKind.DISPLAYED_PL}:
            language = "pol"
        return replace(artifact, state=ArtifactState.READY, language=language), None

    def _inspect_text(
        self,
        artifact: Artifact,
        *,
        cancel: CancellationToken,
    ) -> tuple[Artifact, InspectionWarning | None]:
        cancel.raise_if_cancelled()
        try:
            content: str = "" if artifact.path is None else artifact.path.read_text(encoding="utf-8")
        except OSError, UnicodeError:
            content = ""
        if not content.strip():
            invalid, _, warning = self._invalid(artifact, "text_invalid", "TXT source is empty or invalid")
            return invalid, warning
        return replace(artifact, state=ArtifactState.READY), None

    def _inspect_audio(
        self,
        artifact: Artifact,
        *,
        catalogs: Mapping[str, MediaCatalog],
        cancel: CancellationToken,
    ) -> tuple[Artifact, InspectionWarning | None]:
        if artifact.path is None:
            invalid, _, warning = self._invalid(artifact, "audio_missing", "Audio has no path")
            return invalid, warning
        try:
            duration_us: int = self._decode_audio_duration(artifact.path, cancel=cancel)
        except ExecutionError as error:
            if error.context.code is ErrorCode.CANCELLED:
                raise
            _require_started(error)
            invalid, _, warning = self._invalid(
                artifact,
                "audio_invalid",
                "Audio failed full decode or duration validation",
            )
            return invalid, warning
        video_duration_us: int | None = _catalog_video_duration(catalogs)
        if video_duration_us is not None and audio_misses_video(
            artifact.kind, duration_us, video_duration_us, self._audio_tolerance_us
        ):
            invalid, _, warning = self._invalid(
                artifact,
                "audio_duration_mismatch",
                "Audio duration differs from video beyond tolerance",
            )
            return invalid, warning
        return replace(artifact, state=ArtifactState.READY, duration_us=duration_us), None

    def _require_valid_subtitles(self, path: Path, *, cancel: CancellationToken) -> None:
        cancel.raise_if_cancelled()
        try:
            subtitles = load_subtitles(path)
        except SubtitleError as error:
            msg = "Subtitle validation failed"
            raise _inspection_error(msg) from error
        cancel.raise_if_cancelled()
        if not subtitles.events:
            msg = "Subtitle file contains no events"
            raise _inspection_error(msg)

    def _decode_audio_duration(self, path: Path, *, cancel: CancellationToken) -> int:
        if not path.is_file() or path.stat().st_size == 0:
            msg = "Audio input is missing or empty"
            raise _inspection_error(msg, code=ErrorCode.AUDIO_FAILED)
        executable: Path = self._ffmpeg or require_binary(Binary.FFMPEG)
        command: tuple[str, ...] = (
            str(executable),
            "-v",
            "error",
            "-nostdin",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-progress",
            "pipe:1",
            "-nostats",
            "-f",
            "null",
            "-",
        )
        try:
            result = self._runner.run(command, cancel=cancel, timeout_s=self._timeout_s)
        except ProcessExecutionError as error:
            raise _audio_execution_error(error) from error
        return _completed_duration_us(result.stdout)

    def _invalid(
        self,
        artifact: Artifact,
        code: str,
        message: str,
    ) -> tuple[Artifact, None, InspectionWarning]:
        invalid: Artifact = replace(artifact, state=ArtifactState.INVALID)
        return (
            invalid,
            None,
            InspectionWarning(
                code=code,
                message=message,
                group_id=artifact.group_id,
                artifact_id=artifact.artifact_id,
            ),
        )


def path_stamp(path: Path | None) -> tuple[str, int, int]:
    """Return the path, size and modification time of one artifact, with ``-1`` sizes for an unreadable file."""
    if path is None:
        return "", 0, 0
    try:
        status: os.stat_result = path.stat()
    except OSError:
        return path.as_posix(), -1, -1
    return path.as_posix(), status.st_size, status.st_mtime_ns


def _append_external_artifact(group: InspectedSourceGroup, artifact: Artifact) -> InspectedSourceGroup:
    if any(existing.artifact_id == artifact.artifact_id for existing in group.artifacts):
        msg = "External artifact is already registered for this group"
        raise ExecutionError(msg)
    return replace(group, artifacts=(*group.artifacts, artifact))


def _external_artifact_id(group_id: str, kind: ArtifactKind, path: Path) -> str:
    normalized_external_path: str = path.resolve().as_posix().casefold()
    return create_artifact_id(
        group_id,
        kind,
        Path(path.name),
        variant=f"external:{normalized_external_path}",
    )


def _declared_language(language: str | None) -> str | None:
    if language is None:
        return None
    normalized: str = language.strip().casefold()
    if not normalized or normalized == "und":
        msg = "Declared subtitle language cannot be blank or undefined"
        raise ExecutionError(msg)
    return normalized


def _primary_video_duration(group: InspectedSourceGroup) -> int:
    primary: Artifact | None = choose_primary_video(group.artifacts)
    if primary is None:
        msg = "External audio requires a valid video source"
        raise _inspection_error(msg)
    catalog: MediaCatalog | None = group.media_catalogs.get(primary.artifact_id)
    if catalog is None or catalog.duration_us <= 0:
        msg = "External audio requires known video duration"
        raise _inspection_error(msg)
    return catalog.duration_us


def _oriented_image_size(path: Path) -> tuple[int, int] | None:
    """Return the fully decoded size a supported still image really displays at, or ``None`` when unusable."""
    try:
        with Image.open(path) as source:
            if source.format not in _SUPPORTED_IMAGE_FORMATS:
                return None
            oriented: Image.Image = ImageOps.exif_transpose(source) or source
            oriented.load()
            width, height = oriented.size
    except OSError, ValueError, Image.DecompressionBombError:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def _catalog_video_duration(catalogs: Mapping[str, MediaCatalog]) -> int | None:
    durations: tuple[int, ...] = tuple(catalog.duration_us for catalog in catalogs.values() if catalog.duration_us > 0)
    if not durations:
        return None
    return durations[0]


def _completed_duration_us(progress: str) -> int:
    values: dict[str, str] = {}
    for raw_line in progress.splitlines():
        key, separator, value = raw_line.partition("=")
        if separator:
            values[key] = value
    if values.get("progress") != "end":
        msg = "Audio decode did not complete"
        raise _inspection_error(msg, code=ErrorCode.AUDIO_FAILED)
    try:
        duration: Decimal = Decimal(values["out_time_us"])
    except (KeyError, InvalidOperation) as error:
        msg = "Audio decode returned invalid duration"
        raise _inspection_error(msg, code=ErrorCode.AUDIO_FAILED) from error
    if not duration.is_finite() or duration <= 0:
        msg = "Audio decode returned invalid duration"
        raise _inspection_error(msg, code=ErrorCode.AUDIO_FAILED)
    return int(duration)


def _audio_execution_error(error: ProcessExecutionError) -> ExecutionError:
    code_by_reason: dict[ProcessFailureReason, ErrorCode] = {
        ProcessFailureReason.START_FAILED: ErrorCode.IO_ERROR,
        ProcessFailureReason.CANCELLED: ErrorCode.CANCELLED,
        ProcessFailureReason.TIMED_OUT: ErrorCode.TIMEOUT,
        ProcessFailureReason.NONZERO_EXIT: ErrorCode.AUDIO_FAILED,
    }
    return ExecutionError(
        context=ErrorContext(
            code=code_by_reason[error.reason],
            message="External audio failed complete decode validation",
            suggestion="Choose a complete audio file matching the video duration.",
            details={"operation": "external_audio_decode", "reason": error.reason.value},
        )
    )


def _require_started(error: AniShiftError) -> None:
    """Refuse to blame a file for a tool the system did not let start."""
    if error.context.details.get("reason") == ProcessFailureReason.START_FAILED:
        raise ToolsUnavailableError(context=error.context) from error


def _inspection_error(message: str, *, code: ErrorCode = ErrorCode.UNKNOWN) -> ExecutionError:
    return ExecutionError(
        context=ErrorContext(
            code=code,
            message=message,
            suggestion="Choose a complete supported artifact and try again.",
            details={"operation": "workspace_inspection"},
        )
    )
