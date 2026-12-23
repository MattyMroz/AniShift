from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from conftest import requires_binaries

from anishift.application.planning import ProcessingOrderPolicy, RunSettingsSnapshot
from anishift.application.runtime import (
    RunServices,
    _audio_config,
    _LlmCompleter,
    _raise_translation_error,
    _tts_config,
)
from anishift.application.scheduler_contracts import ResourceLimits
from anishift.application.service import _run_settings_snapshot
from anishift.application.tts_handler import TtsTaskHandler
from anishift.config.settings import Settings
from anishift.config.user_settings import CustomVoiceSetting, UserSettings
from anishift.errors import ConfigError, ErrorCode, ErrorContext
from anishift.platform.binaries import Binary
from anishift.services.audio.types import AudioCodecProfile, TimelinePolicy
from anishift.services.llm import (
    LlmAuthError,
    LlmCancelledError,
    LlmConfigError,
    LlmContextLengthError,
    LlmError,
    LlmModelError,
    LlmOutputBlockedError,
    LlmPaymentError,
    LlmProviderUnavailableError,
    LlmQuotaError,
    LlmRateLimitError,
    LlmRequest,
    LlmRequestError,
    LlmResponse,
    LlmRole,
    LlmService,
    LlmTimeoutError,
    LlmUsage,
    TextPart,
)
from anishift.services.translation.errors import (
    TranslationAuthError,
    TranslationContextLengthError,
    TranslationEngineError,
    TranslationError,
    TranslationQuotaError,
    TranslationRateLimitError,
)
from anishift.services.translation.protocols import LlmCompletionRequest
from anishift.services.tts import TtsConfig
from anishift.services.tts.config import DEFAULT_RETRY_BACKOFF_SECONDS


def _snapshot(**overrides: Any) -> RunSettingsSnapshot:
    fields: dict[str, Any] = {
        "translation_profile_id": "llm",
        "translation_max_retries": 3,
        "translation_concurrency": 2,
        "llm_profile_id": "gemini",
        "llm_max_concurrency": 2,
        "tts_profile_id": "elevenbytes",
        "tts_max_retries": 3,
        "tts_group_jobs": 2,
        "composition_profile_id": "default",
        "processing_order_policy": ProcessingOrderPolicy.READY_FIRST,
    }
    fields.update(overrides)
    return RunSettingsSnapshot(**fields)


class _RecordingLlmService:
    def __init__(self) -> None:
        self.request: LlmRequest | None = None

    def complete(
        self,
        request: LlmRequest,
        *,
        cancel: threading.Event,
        on_text: Callable[[str], None] | None = None,
        on_start: Callable[[], None] | None = None,
    ) -> LlmResponse:
        del cancel, on_text, on_start
        self.request = request
        return LlmResponse(
            text="result",
            engine_id="fake",
            provider_model_id="fake-model",
            finish_reason="stop",
            latency_ms=1.0,
            usage=LlmUsage(),
        )


def test_the_run_snapshot_becomes_the_speech_configuration() -> None:
    snapshot: RunSettingsSnapshot = _snapshot(
        tts_model_id="run5",
        tts_voice_id="dallin",
        tts_request_concurrency=100,
        tts_native_rate="+10%",
        tts_native_volume="+0%",
        tts_native_pitch="-5Hz",
        tts_engine_options=(("endpoint", "primary"),),
    )

    config = _tts_config(Settings(_env_file=None, elevenlabs_api_key="unused-by-elevenbytes"), snapshot)

    assert config.engine_id == "elevenbytes"
    assert config.provider_model_id == "run5"
    assert config.voice_id == "dallin"
    assert config.max_concurrency == 100
    assert config.queue_capacity == 200
    assert config.max_retries == 3
    assert config.native_rate == "+10%"
    assert config.native_volume == "+0%"
    assert config.native_pitch == "-5Hz"
    assert config.engine_options == {"endpoint": "primary"}
    assert config.elevenlabs_api_key == "unused-by-elevenbytes"
    assert config.metadata_cache_root is not None
    assert config.metadata_cache_root.name == "config"


@pytest.mark.unit
def test_a_voice_of_another_engine_chosen_after_planning_never_reaches_elevenlabs() -> None:
    preferences: UserSettings = UserSettings(tts_engine="elevenlabs", tts_voice_id="pl-PL-MarekNeural")

    with pytest.raises(ConfigError, match="ElevenLabs"):
        _tts_config(Settings(_env_file=None), _run_settings_snapshot(preferences))


def test_llm_completer_preserves_system_and_separate_user_parts() -> None:
    service = _RecordingLlmService()
    completer = _LlmCompleter(cast("LlmService", service), threading.Event())

    result = completer.complete(
        LlmCompletionRequest(
            system="system",
            user_parts=("translation", "style", '{"subtitles":[]}'),
        )
    )

    assert result.text == "result"
    assert service.request is not None
    assert tuple(message.role for message in service.request.messages) == (
        LlmRole.SYSTEM,
        LlmRole.USER,
    )
    contents: list[tuple[str, ...]] = []
    for message in service.request.messages:
        texts: list[str] = []
        for part in message.parts:
            assert isinstance(part, TextPart)
            texts.append(part.text)
        contents.append(tuple(texts))
    assert contents == [("system",), ("translation", "style", '{"subtitles":[]}')]


def test_the_elevenbytes_profile_keeps_its_own_deadline_and_retry_delays() -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot())

    assert config.request_timeout_s == 45.0
    assert config.retry_backoff_seconds == (5.0, 10.0, 15.0, 30.0)


def test_the_sapi_profile_uses_its_own_short_request_deadline() -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot(tts_profile_id="sapi", tts_model_id="sapi5"))

    assert config.request_timeout_s == 10.0
    assert config.retry_backoff_seconds == DEFAULT_RETRY_BACKOFF_SECONDS


def test_a_neutral_profile_falls_back_to_the_shared_deadline_and_delays() -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot(tts_profile_id="edge"))

    assert config.request_timeout_s == 30.0
    assert config.retry_backoff_seconds == DEFAULT_RETRY_BACKOFF_SECONDS


@pytest.mark.parametrize("vpn_enabled", [True, False])
def test_only_the_elevenbytes_vpn_disables_the_speech_scheduler_deadline(*, vpn_enabled: bool) -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot(tts_vpn_enabled=vpn_enabled))

    assert config.elevenbytes_vpn_enabled is vpn_enabled
    assert config.scheduler_timeout_enabled is not vpn_enabled


@pytest.mark.parametrize("profile_id", ["sapi", "edge"])
def test_another_profile_keeps_the_scheduler_deadline_whatever_the_vpn_preference(profile_id: str) -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot(tts_profile_id=profile_id, tts_vpn_enabled=True))

    assert config.scheduler_timeout_enabled


@pytest.mark.unit
def test_tts_config_elevenreader_records_profile_documents_at_once_without_scheduler_deadline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("ANISHIFT_CONFIG_DIR", str(tmp_path))
    snapshot: RunSettingsSnapshot = _snapshot(
        tts_profile_id="elevenreader",
        tts_model_id="eleven_v4",
        tts_voice_id="fronczewski",
        tts_request_concurrency=2,
    )

    config = _tts_config(Settings(_env_file=None), snapshot)

    assert config.scheduler_timeout_enabled is False
    assert config.request_timeout_s == 3600.0
    assert config.retry_backoff_seconds == (60.0, 120.0, 300.0, 600.0)
    assert (config.max_concurrency, config.queue_capacity) == (2, 4)
    assert config.shutdown_deadline_s == 15.0
    assert config.elevenreader_profile_root == tmp_path / "elevenreader"


@pytest.mark.unit
@pytest.mark.parametrize(("engine", "group_jobs"), [("elevenreader", 4), ("elevenbytes", 1)])
def test_run_snapshot_document_engine_takes_episode_limit_from_voice_profile(engine: str, group_jobs: int) -> None:
    snapshot: RunSettingsSnapshot = _run_settings_snapshot(UserSettings(tts_engine=engine))

    assert snapshot.tts_group_jobs == group_jobs
    assert ResourceLimits.from_settings(snapshot, extraction=1).worker_limit(f"tts:{engine}") == group_jobs


@pytest.mark.integration
@requires_binaries(Binary.FFMPEG, Binary.FFPROBE)
def test_the_narrator_of_a_run_takes_the_sign_speed_up_of_the_preferences(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ANISHIFT_CONFIG_DIR", str(tmp_path / "config"))
    snapshot: RunSettingsSnapshot = _run_settings_snapshot(UserSettings(sign_speed_up_percent=7))

    handler: TtsTaskHandler = RunServices(lambda: Settings(_env_file=None), tmp_path / "run", {}).tts(snapshot)

    assert snapshot.sign_speed_up_percent == 7
    assert handler._sign_speed_up_percent == 7


@pytest.mark.unit
def test_tts_config_elevenbytes_without_vpn_keeps_scheduler_deadline() -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot(tts_vpn_enabled=False))

    assert config.scheduler_timeout_enabled is True


@pytest.mark.unit
def test_run_snapshot_elevenreader_is_a_network_engine() -> None:
    snapshot: RunSettingsSnapshot = _run_settings_snapshot(UserSettings(tts_engine="elevenreader"))

    assert snapshot.tts_is_network


def test_a_single_worker_still_receives_a_usable_queue_capacity() -> None:
    config = _tts_config(Settings(_env_file=None), _snapshot(tts_request_concurrency=1))

    assert config.max_concurrency == 1
    assert config.queue_capacity == 2


def test_the_run_snapshot_becomes_the_audio_configuration() -> None:
    snapshot: RunSettingsSnapshot = _snapshot(
        audio_output_profile="aac",
        audio_bitrate="192k",
        narrator_over_source_lu=6.5,
        voice_mix_offset_db=-2.0,
        original_gain_db=-1.5,
    )

    config = _audio_config(snapshot)

    assert config.codec_profile is AudioCodecProfile.AAC
    assert config.bitrate == "192k"
    assert config.narrator_over_source_lu == 6.5
    assert config.voice_mix_offset_db == -2.0
    assert config.original_gain_db == -1.5
    assert config.timeline_policy is TimelinePolicy.SERIALIZE


@pytest.mark.parametrize(
    ("llm_error", "expected"),
    [
        (LlmCancelledError("cancelled"), TranslationError),
        (LlmContextLengthError("context"), TranslationContextLengthError),
        (LlmAuthError("auth"), TranslationAuthError),
        (LlmRateLimitError("rate"), TranslationRateLimitError),
        (LlmQuotaError("quota"), TranslationQuotaError),
        (LlmPaymentError("payment"), TranslationQuotaError),
        (LlmTimeoutError("timeout"), TranslationEngineError),
        (LlmProviderUnavailableError("unavailable"), TranslationEngineError),
        (LlmConfigError("config"), TranslationEngineError),
        (LlmModelError("model"), TranslationEngineError),
        (LlmOutputBlockedError("blocked"), TranslationEngineError),
        (LlmRequestError("request"), TranslationEngineError),
    ],
)
def test_a_provider_failure_becomes_its_translation_equivalent(
    llm_error: LlmError,
    expected: type[Exception],
) -> None:
    with pytest.raises(expected):
        _raise_translation_error(llm_error)


def test_a_rate_limit_is_never_reported_as_an_exhausted_quota() -> None:
    with pytest.raises(TranslationRateLimitError) as raised:
        _raise_translation_error(LlmRateLimitError("rate"))

    assert not isinstance(raised.value, TranslationQuotaError)


def test_the_translation_failure_keeps_the_structured_provider_context() -> None:
    context = ErrorContext(code=ErrorCode.LLM_AUTH_FAILED, message="safe")

    with pytest.raises(TranslationAuthError) as raised:
        _raise_translation_error(LlmAuthError(context=context))

    assert raised.value.context is context
    assert isinstance(raised.value.__cause__, LlmAuthError)


@pytest.mark.parametrize(
    ("engine", "expected"),
    [
        ("edge", ("pl-PL-MarekNeural", "pl-PL-ZofiaNeural")),
        ("elevenbytes", ("alFofuDn3cOwyoz1i44T",)),
        ("elevenlabs", ()),
        ("elevenreader", ("T5l58N8RNz5DKoClpKIJ", "hIssydxXZ1WuDorjx6Ic")),
        ("sapi", ()),
    ],
)
def test_the_run_snapshot_records_the_voices_the_chosen_engine_really_offers(
    engine: str,
    expected: tuple[str, ...],
) -> None:
    preferences = UserSettings(tts_engine=engine)

    snapshot: RunSettingsSnapshot = _run_settings_snapshot(preferences)

    assert snapshot.tts_allowed_voice_ids == expected


def test_a_custom_elevenbytes_voice_is_one_of_the_voices_its_engine_offers() -> None:
    preferences = UserSettings(
        tts_engine="elevenbytes",
        elevenbytes_custom_voices=[CustomVoiceSetting(alias="lektor", label="Lektor", voice_id="own-voice-id")],
    )

    snapshot: RunSettingsSnapshot = _run_settings_snapshot(preferences)

    assert snapshot.tts_allowed_voice_ids == ("alFofuDn3cOwyoz1i44T", "own-voice-id")


class _ClosingTts:
    def __init__(self) -> None:
        self.closed: int = 0

    def cancel(self) -> None:
        pass

    def close(self) -> None:
        self.closed += 1


def test_two_tts_tasks_with_one_configuration_share_one_service_closed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[_ClosingTts] = []

    def build(services: RunServices, config: TtsConfig) -> _ClosingTts:
        del services, config
        built.append(_ClosingTts())
        return built[-1]

    monkeypatch.setattr(RunServices, "_tts_service", build)
    monkeypatch.setattr(RunServices, "_audio_service", lambda services, settings: object())
    services: RunServices = RunServices(lambda: Settings(_env_file=None), tmp_path, {"group-1": 0, "group-2": 1})

    first: TtsTaskHandler = services.tts(_snapshot(tts_profile_id="edge"))
    second: TtsTaskHandler = services.tts(_snapshot(tts_profile_id="edge"))
    other: TtsTaskHandler = services.tts(_snapshot(tts_profile_id="edge", tts_voice_id="pl-PL-ZofiaNeural"))
    services.close()

    assert first._service is second._service
    assert other._service is not first._service
    assert [service.closed for service in built] == [1, 1]
