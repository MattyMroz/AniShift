from __future__ import annotations

import json
from pathlib import Path

import pytest

from anishift.config import user_settings
from anishift.config.user_settings import (
    CustomVoiceSetting,
    SettingsSchemaWarning,
    TtsVoiceProfileSettings,
    UserSettings,
    default_tts_voice_profiles,
    load_user_settings,
    save_user_settings,
    tts_profile_key,
    update_user_settings,
)
from anishift.services.translation.errors import TranslationConfigError
from anishift.services.tts.engines.elevenbytes.constants import DALLIN_VOICE_ID
from anishift.services.tts.engines.elevenreader.constants import VOICES
from anishift.services.tts.engines.sapi.constants import SAPI_PROFILES


@pytest.fixture
def config_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    target = tmp_path / "settings.json"
    monkeypatch.setattr(user_settings, "config_path", lambda: target)
    return target


@pytest.mark.usefixtures("config_file")
def test_load_missing_file_returns_defaults() -> None:
    settings = load_user_settings()
    assert settings == UserSettings()
    assert settings.mode == "auto"
    assert settings.processing_order_policy == "ready_first"
    assert settings.output_variant == "players"
    assert settings.composition_quality_preset == "balanced"


def test_sources_default_all_enabled(config_file: Path) -> None:
    config_file.write_text('{"schema_version": 3}', encoding="utf-8")
    settings: UserSettings = load_user_settings()
    assert all(
        getattr(settings, f"source_{source}") for source in ("tsukihime", "torrentio", "nyaa", "knaben", "nekobt")
    )
    assert settings.subscription_polish_wait_h == 2


@pytest.mark.parametrize("value", [0, 2, 48, -1, 49, True, "2"])
def test_polish_wait_range(config_file: Path, value: object) -> None:
    config_file.write_text(json.dumps({"schema_version": 3, "subscription_polish_wait_h": value}), encoding="utf-8")
    expected: int = value if type(value) is int and 0 <= value <= 48 else 2
    assert load_user_settings().subscription_polish_wait_h == expected


@pytest.mark.usefixtures("config_file")
def test_save_then_load_roundtrip() -> None:
    save_user_settings(UserSettings(mode="manual", composition_quality_preset="compact"))
    loaded = load_user_settings()
    assert loaded.mode == "manual"
    assert loaded.composition_quality_preset == "compact"


def test_save_creates_parent_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    nested = tmp_path / "deep" / "config" / "settings.json"
    monkeypatch.setattr(user_settings, "config_path", lambda: nested)
    save_user_settings(UserSettings())
    assert nested.is_file()


def test_load_ignores_unknown_keys(config_file: Path) -> None:
    config_file.write_text(json.dumps({"mode": "manual", "bogus": 123}), encoding="utf-8")
    loaded = load_user_settings()
    assert loaded.mode == "manual"
    assert not hasattr(loaded, "bogus")


def test_load_invalid_mode_falls_back_to_default(config_file: Path) -> None:
    config_file.write_text(json.dumps({"mode": "nonsense"}), encoding="utf-8")
    assert load_user_settings().mode == "auto"


@pytest.mark.parametrize(
    "key",
    [
        "mode",
        "processing_order_policy",
        "output_variant",
        "translation_engine",
        "llm_provider",
        "tts_engine",
        "tts_output_profile",
        "composition_quality_preset",
    ],
)
@pytest.mark.parametrize("value", [[], {}, True, 1, None])
def test_load_rejects_non_string_choices(key: str, value: object, config_file: Path) -> None:
    config_file.write_text(json.dumps({key: value, "primary_model_alias": "kept"}), encoding="utf-8")

    loaded: UserSettings = load_user_settings()

    assert getattr(loaded, key) == getattr(UserSettings(), key)
    assert loaded.primary_model_alias == "kept"


@pytest.mark.parametrize(
    ("key", "fraction"),
    [
        ("translation_chunk_chars", 300.5),
        ("translation_batch_size", 1.5),
        ("translation_concurrency", 1.5),
        ("translation_max_retries", 1.5),
        ("llm_max_output_tokens", 100.5),
        ("llm_max_concurrency", 1.5),
        ("tts_max_retries", 1.5),
        ("sign_speed_up_percent", 1.5),
    ],
)
@pytest.mark.parametrize("kind", ["fraction", "float", "bool", "string"])
def test_load_rejects_non_integer_counts(key: str, fraction: float, kind: str, config_file: Path) -> None:
    values: dict[str, object] = {"fraction": fraction, "float": float(int(fraction)), "bool": True, "string": "2"}
    config_file.write_text(json.dumps({key: values[kind], "primary_model_alias": "kept"}), encoding="utf-8")

    loaded: UserSettings = load_user_settings()

    assert getattr(loaded, key) == getattr(UserSettings(), key)
    assert type(getattr(loaded, key)) is int
    assert loaded.primary_model_alias == "kept"


@pytest.mark.parametrize(("stored", "loaded"), [(None, 20), (0, 0), (15, 15), (20, 20), (21, 20), (-1, 20)])
def test_sign_speed_up_defaults_to_20_and_never_loads_over_20(
    stored: int | None, loaded: int, config_file: Path
) -> None:
    config_file.write_text(json.dumps({} if stored is None else {"sign_speed_up_percent": stored}), encoding="utf-8")

    assert load_user_settings().sign_speed_up_percent == loaded


def test_load_invalid_processing_order_falls_back_to_default(config_file: Path) -> None:
    config_file.write_text(
        json.dumps({"processing_order_policy": "random"}),
        encoding="utf-8",
    )

    assert load_user_settings().processing_order_policy == "ready_first"


def test_processing_order_roundtrip_preserves_strict_policy(config_file: Path) -> None:
    del config_file
    save_user_settings(UserSettings(processing_order_policy="strict_natural"))

    assert load_user_settings().processing_order_policy == "strict_natural"


def test_covers_switch_defaults_on_and_saves_off(config_file: Path) -> None:
    del config_file
    assert load_user_settings().show_covers is True

    save_user_settings(UserSettings(show_covers=False))

    assert load_user_settings().show_covers is False


def test_columns_survive_a_restart_in_the_chosen_order_and_an_empty_choice_too(config_file: Path) -> None:
    del config_file
    save_user_settings(UserSettings(mal_anime_columns=("studio", "progress"), season_columns=()))

    loaded: UserSettings = load_user_settings()
    assert loaded.mal_anime_columns == ("studio", "progress")
    assert loaded.season_columns == ()
    assert loaded.mal_manga_columns == UserSettings().mal_manga_columns


@pytest.mark.parametrize(
    ("stored", "loaded"),
    [
        (["studio", 5, None, "", "progress", "studio"], ("studio", "progress")),
        ("studio", UserSettings().mal_anime_columns),
        (None, UserSettings().mal_anime_columns),
    ],
)
def test_damaged_columns_are_left_out_and_the_rest_stays(
    config_file: Path, stored: object, loaded: tuple[str, ...]
) -> None:
    config_file.write_text(json.dumps({"mal_anime_columns": stored}), encoding="utf-8")

    assert load_user_settings().mal_anime_columns == loaded


def test_a_change_from_another_window_does_not_drop_the_columns(config_file: Path) -> None:
    del config_file
    other_window: UserSettings = load_user_settings()
    save_user_settings(UserSettings(mal_anime_columns=("studio",)))

    update_user_settings(other_window, lambda stored: setattr(stored, "show_covers", False))

    assert load_user_settings().mal_anime_columns == ("studio",)
    assert load_user_settings().show_covers is False


def test_load_corrupt_json_returns_defaults(config_file: Path) -> None:
    config_file.write_text("{ not valid json ", encoding="utf-8")
    assert load_user_settings() == UserSettings()


def test_load_non_object_json_returns_defaults(config_file: Path) -> None:
    config_file.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert load_user_settings() == UserSettings()


def test_load_non_utf8_file_returns_defaults(config_file: Path) -> None:
    config_file.write_bytes(b"\xff\xfe not utf-8 \x80\x81")
    assert load_user_settings() == UserSettings()


@pytest.mark.usefixtures("config_file")
def test_defaults_include_all_panel_fields() -> None:
    s = UserSettings()
    assert s.translation_engine == "google"
    assert s.schema_version == 3
    assert s.tts_engine == "elevenbytes"
    assert s.tts_provider_model_id == "run5"
    assert s.tts_voice_id == "dallin"
    assert s.tts_max_retries == 3
    assert not s.elevenbytes_vpn_enabled
    assert s.tts_output_profile == "eac3"
    assert s.tts_output_bitrate is None
    assert s.narrator_over_source_lu == 7.5
    assert s.original_gain_db == 0.0
    assert s.output_variant == "players"
    assert s.composition_quality_preset == "balanced"
    assert s.audio_language_priority == ("jpn", "eng", "zho")
    assert s.subtitle_language_priority == ("pol", "eng")
    assert s.llm_provider == "gemini"
    assert s.llm_provider_model_id == "gemini-3.5-flash-lite"
    assert s.llm_translation_style == "neutral"
    assert s.llm_max_concurrency == 4


@pytest.mark.usefixtures("config_file")
def test_full_roundtrip_preserves_every_field() -> None:
    profiles = default_tts_voice_profiles()
    profiles["elevenlabs:custom-voice-id"] = TtsVoiceProfileSettings(
        postprocess_tempo=1.1,
        voice_mix_offset_db=1.5,
        concurrency=4,
        native_rate=0.9,
        engine_options={"stability": 0.5, "speaker_boost": True},
    )
    original = UserSettings(
        mode="manual",
        translation_engine="deepl",
        tts_engine="elevenlabs",
        tts_provider_model_id="eleven_multilingual_v2",
        tts_voice_id="custom-voice-id",
        tts_max_retries=5,
        elevenbytes_vpn_enabled=False,
        tts_output_profile="opus",
        tts_output_bitrate="192k",
        narrator_over_source_lu=6.0,
        original_gain_db=-1.5,
        tts_voice_profiles=profiles,
        elevenbytes_custom_voices=[
            CustomVoiceSetting(
                alias="narrator",
                label="Narrator",
                voice_id="provider-voice-id",
            )
        ],
        output_variant="burn",
        composition_quality_preset="high",
        audio_language_priority=("eng", "jpn"),
        subtitle_language_priority=("eng", "pol"),
        llm_provider="openrouter",
        llm_provider_model_id="vendor/custom-model",
        llm_temperature=0.2,
        llm_top_p=0.9,
        llm_max_output_tokens=4096,
        llm_translation_style="neutral",
        llm_max_concurrency=3,
    )
    save_user_settings(original)
    assert load_user_settings() == original


def test_load_stale_style_selection_falls_back_to_default(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {
                "llm_translation_style": "missing_style",
            }
        ),
        encoding="utf-8",
    )

    loaded = load_user_settings()

    assert loaded.llm_translation_style == UserSettings().llm_translation_style


def test_load_stale_style_uses_first_packaged_style_without_neutral(
    monkeypatch: pytest.MonkeyPatch,
    config_file: Path,
) -> None:
    monkeypatch.setattr(user_settings, "available_style_names", lambda: ("dramatic", "horror"))
    config_file.write_text(
        json.dumps({"schema_version": 3, "llm_translation_style": "missing"}),
        encoding="utf-8",
    )

    assert load_user_settings().llm_translation_style == "dramatic"


def test_load_does_not_hide_missing_packaged_styles(
    monkeypatch: pytest.MonkeyPatch,
    config_file: Path,
) -> None:
    def fail_styles() -> tuple[str, ...]:
        raise TranslationConfigError("broken package")

    monkeypatch.setattr(user_settings, "available_style_names", fail_styles)
    config_file.write_text(json.dumps({"schema_version": 3}), encoding="utf-8")

    with pytest.raises(TranslationConfigError, match="broken package"):
        load_user_settings()


def test_load_schema_v2_removes_legacy_prompt_selection(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "llm_prompt_id": "anime_translation_v1",
                "llm_style_id": "natural_polish_v1",
                "llm_module_ids": ["names"],
            }
        ),
        encoding="utf-8",
    )

    loaded = load_user_settings()

    assert loaded.schema_version == 3
    assert loaded.llm_translation_style == "neutral"
    assert not hasattr(loaded, "llm_prompt_id")
    assert not hasattr(loaded, "llm_style_id")
    assert not hasattr(loaded, "llm_module_ids")

    save_user_settings(loaded)
    saved = json.loads(config_file.read_text(encoding="utf-8"))
    assert saved["schema_version"] == 3
    assert saved["llm_translation_style"] == "neutral"
    assert {"llm_prompt_id", "llm_style_id", "llm_module_ids"}.isdisjoint(saved)


def test_load_does_not_migrate_legacy_tempo(config_file: Path) -> None:
    config_file.write_text(json.dumps({"tempo": 1.85}), encoding="utf-8")
    profile = load_user_settings().tts_voice_profiles[f"elevenbytes:{DALLIN_VOICE_ID}"]
    assert profile.postprocess_tempo == 1.25


def test_load_does_not_migrate_legacy_volume_to_narrator_loudness(config_file: Path) -> None:
    config_file.write_text(json.dumps({"volume": 60}), encoding="utf-8")
    loaded = load_user_settings()
    assert loaded.narrator_over_source_lu == 7.5
    assert loaded.original_gain_db == 0.0


def test_load_invalid_output_variant_falls_back_to_default(config_file: Path) -> None:
    config_file.write_text(json.dumps({"output_variant": "bogus"}), encoding="utf-8")
    assert load_user_settings().output_variant == "players"


def test_load_migrates_legacy_voice_without_tempo_or_volume(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tts_engine": "edge",
                "voice": "pl-PL-ZofiaNeural",
                "tempo": 1.85,
                "volume": 60,
            }
        ),
        encoding="utf-8",
    )

    loaded = load_user_settings()

    assert loaded.schema_version == 3
    assert loaded.tts_engine == "edge"
    assert loaded.tts_voice_id == "pl-PL-ZofiaNeural"
    assert loaded.tempo == 1.0
    assert loaded.volume == 100


def test_load_migrates_legacy_llm_model(config_file: Path) -> None:
    config_file.write_text(json.dumps({"llm_model": " legacy/model "}), encoding="utf-8")
    loaded = load_user_settings()
    assert loaded.llm_provider_model_id == "legacy/model"


def test_load_prefers_new_llm_model_field(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {
                "llm_model": "legacy/model",
                "llm_provider_model_id": "new/model",
            }
        ),
        encoding="utf-8",
    )
    loaded = load_user_settings()
    assert loaded.llm_provider_model_id == "new/model"


def test_load_optional_llm_values_accept_none(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {
                "llm_temperature": None,
                "llm_top_p": None,
                "llm_max_output_tokens": None,
            }
        ),
        encoding="utf-8",
    )
    loaded = load_user_settings()
    assert loaded.llm_temperature is None
    assert loaded.llm_top_p is None
    assert loaded.llm_max_output_tokens is None


@pytest.mark.parametrize("value", [0, 17, "4", True])
def test_load_invalid_llm_concurrency_uses_default(value: object, config_file: Path) -> None:
    config_file.write_text(json.dumps({"llm_max_concurrency": value}), encoding="utf-8")
    assert load_user_settings().llm_max_concurrency == 4


@pytest.mark.parametrize("raw", ["balanced", "bogus", 1, None])
def test_load_invalid_quality_preset_falls_back_to_default(raw: object, config_file: Path) -> None:
    config_file.write_text(json.dumps({"composition_quality_preset": raw}), encoding="utf-8")
    expected = raw if raw == "balanced" else "balanced"
    assert load_user_settings().composition_quality_preset == expected


@pytest.mark.parametrize("raw", ["jpn", [""], [1], None])
def test_load_invalid_language_priority_falls_back_to_default(raw: object, config_file: Path) -> None:
    config_file.write_text(json.dumps({"audio_language_priority": raw}), encoding="utf-8")
    assert load_user_settings().audio_language_priority == ("jpn", "eng", "zho")


def test_load_language_priority_normalizes_case_and_duplicates(config_file: Path) -> None:
    config_file.write_text(json.dumps({"audio_language_priority": [" ENG ", "jpn", "eng"]}), encoding="utf-8")
    assert load_user_settings().audio_language_priority == ("eng", "jpn")


def test_dropped_legacy_output_switch_is_ignored(config_file: Path) -> None:
    config_file.write_text(json.dumps({"move_results_to_output": True}), encoding="utf-8")
    assert not hasattr(load_user_settings(), "move_results_to_output")


def test_removed_subtitle_line_limits_load_without_error_and_are_not_saved_again(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {"subtitle_max_chars_per_line": 60, "subtitle_max_lines_per_event": 3, "primary_model_alias": "kept"}
        ),
        encoding="utf-8",
    )

    loaded: UserSettings = load_user_settings()
    save_user_settings(loaded)

    payload: dict[str, object] = json.loads(config_file.read_text(encoding="utf-8"))
    assert loaded.primary_model_alias == "kept"
    assert "subtitle_max_chars_per_line" not in payload
    assert "subtitle_max_lines_per_event" not in payload


def test_save_writes_schema_v3_without_legacy_placeholders(config_file: Path) -> None:
    settings = UserSettings()
    settings.tempo = 1.4
    settings.volume = 50

    save_user_settings(settings)

    payload = json.loads(config_file.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 3
    assert payload["tts_voice_id"] == "dallin"
    assert "voice" not in payload
    assert "tempo" not in payload
    assert "volume" not in payload
    assert "llm_prompt_id" not in payload
    assert "llm_style_id" not in payload
    assert "llm_module_ids" not in payload


@pytest.mark.parametrize("schema_version", [4, 999, "2", None])
def test_unknown_schema_returns_safe_defaults_with_warning(
    config_file: Path,
    schema_version: object,
) -> None:
    config_file.write_text(
        json.dumps({"schema_version": schema_version, "mode": "manual"}),
        encoding="utf-8",
    )

    with pytest.warns(SettingsSchemaWarning):
        loaded = load_user_settings()

    assert loaded == UserSettings()


def test_default_voice_profiles_match_stage_six_decisions() -> None:
    profiles = default_tts_voice_profiles()
    dallin = profiles[f"elevenbytes:{DALLIN_VOICE_ID}"]
    agnieszka = profiles[f"sapi:{SAPI_PROFILES['agnieszka'].resolved_voice_id}"]
    zosia = profiles[f"sapi:{SAPI_PROFILES['zosia'].resolved_voice_id}"]
    marek = profiles["edge:pl-PL-MarekNeural"]
    zofia = profiles["edge:pl-PL-ZofiaNeural"]

    assert (dallin.postprocess_tempo, dallin.voice_mix_offset_db, dallin.concurrency) == (1.25, 0.0, 85)
    assert (agnieszka.native_rate, agnieszka.native_volume, agnieszka.voice_mix_offset_db) == (5, 65, 2.0)
    assert (zosia.native_rate, zosia.native_volume, zosia.voice_mix_offset_db) == (200, 0.7, 0.0)
    assert (marek.native_rate, marek.native_volume, marek.voice_mix_offset_db) == ("+40%", "+0%", 0.0)
    assert (zofia.native_rate, zofia.native_volume, zofia.voice_mix_offset_db) == ("+40%", "+0%", 0.0)
    assert marek.concurrency == 16
    assert zofia.concurrency == 16


def test_partial_builtin_profile_override_preserves_other_defaults(config_file: Path) -> None:
    key = f"sapi:{SAPI_PROFILES['agnieszka'].resolved_voice_id}"
    config_file.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "tts_voice_profiles": {
                    key: {
                        "postprocess_tempo": 1.2,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    profile = load_user_settings().tts_voice_profiles[key]

    assert profile.postprocess_tempo == 1.2
    assert profile.native_rate == 5
    assert profile.native_volume == 65
    assert profile.concurrency == 1


def test_profile_map_roundtrip_restores_each_voice_independently(config_file: Path) -> None:
    marek_key = tts_profile_key("edge", "pl-PL-MarekNeural")
    zofia_key = tts_profile_key("edge", "pl-PL-ZofiaNeural")
    settings = UserSettings()
    settings.tts_voice_profiles[marek_key] = TtsVoiceProfileSettings(postprocess_tempo=1.1)
    settings.tts_voice_profiles[zofia_key] = TtsVoiceProfileSettings(postprocess_tempo=1.3)

    save_user_settings(settings)
    loaded = load_user_settings()

    assert loaded.tts_voice_profiles[marek_key].postprocess_tempo == 1.1
    assert loaded.tts_voice_profiles[zofia_key].postprocess_tempo == 1.3


def test_custom_voice_loader_rejects_reserved_and_duplicate_aliases(config_file: Path) -> None:
    config_file.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "elevenbytes_custom_voices": [
                    {"alias": "DALLIN", "label": "Override", "voice_id": "bad"},
                    {"alias": "reader", "label": "Reader", "voice_id": "voice-1"},
                    {"alias": "READER", "label": "Duplicate", "voice_id": "voice-2"},
                    {"alias": "", "label": "Missing", "voice_id": "voice-3"},
                ],
            }
        ),
        encoding="utf-8",
    )

    loaded = load_user_settings()

    assert loaded.elevenbytes_custom_voices == [CustomVoiceSetting(alias="reader", label="Reader", voice_id="voice-1")]


@pytest.mark.parametrize(
    ("profile", "bitrate", "expected"),
    [
        ("eac3", "192K", "192k"),
        ("opus", "96k", "96k"),
        ("wav", "192k", None),
        ("flac", "192k", None),
        ("eac3", "fast", None),
    ],
)
def test_codec_specific_bitrate_validation(
    config_file: Path,
    profile: str,
    bitrate: str,
    expected: str | None,
) -> None:
    config_file.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "tts_output_profile": profile,
                "tts_output_bitrate": bitrate,
            }
        ),
        encoding="utf-8",
    )

    assert load_user_settings().tts_output_bitrate == expected


def test_default_profile_maps_are_not_shared() -> None:
    first = UserSettings()
    second = UserSettings()
    key = f"elevenbytes:{DALLIN_VOICE_ID}"

    first.tts_voice_profiles[key].postprocess_tempo = 1.5

    assert second.tts_voice_profiles[key].postprocess_tempo == 1.25


def test_custom_elevenbytes_alias_resolves_profile_by_provider_voice_id() -> None:
    settings = UserSettings(
        tts_voice_id="reader",
        elevenbytes_custom_voices=[
            CustomVoiceSetting(
                alias="reader",
                label="Reader",
                voice_id="provider-voice-id",
            ),
        ],
        tts_voice_profiles={
            "elevenbytes:provider-voice-id": TtsVoiceProfileSettings(
                postprocess_tempo=1.4,
            ),
        },
    )

    assert settings.resolved_tts_voice_id == "provider-voice-id"
    assert settings.tts_voice_label == "Reader"
    assert settings.active_tts_profile.postprocess_tempo == 1.4


def test_default_elevenbytes_voice_keeps_the_legacy_human_label() -> None:
    assert UserSettings().tts_voice_label == "Dallin"


@pytest.mark.parametrize(
    ("stored", "loaded_value"),
    [
        ("  C:/Fonts/Officina - Bold.ttf  ", "C:/Fonts/Officina - Bold.ttf"),
        ("   ", ""),
        (12, ""),
        (None, ""),
    ],
)
def test_load_keeps_the_dialogue_font_file_only_as_a_stripped_path(
    stored: object, loaded_value: str, config_file: Path
) -> None:
    config_file.write_text(json.dumps({"dialogue_font_file": stored}), encoding="utf-8")

    assert load_user_settings().dialogue_font_file == loaded_value


@pytest.mark.unit
def test_default_tts_voice_profiles_elevenreader_voices_have_measured_tempo_offset_and_four_episodes() -> None:
    profiles = default_tts_voice_profiles()
    fronczewski = profiles[f"elevenreader:{VOICES['fronczewski'].voice_id}"]
    adam = profiles[f"elevenreader:{VOICES['adam'].voice_id}"]

    assert (fronczewski.postprocess_tempo, fronczewski.voice_mix_offset_db, fronczewski.concurrency) == (1.35, 0.5, 4)
    assert (adam.postprocess_tempo, adam.voice_mix_offset_db, adam.concurrency) == (1.35, 2.5, 4)


@pytest.mark.unit
def test_user_settings_elevenreader_alias_resolves_voice_label_and_profile() -> None:
    settings = UserSettings(tts_engine="elevenreader", tts_voice_id="adam")

    assert settings.tts_provider_model_id == "eleven_v4"
    assert settings.resolved_tts_voice_id == VOICES["adam"].voice_id
    assert settings.tts_voice_label == "Adam"
    assert settings.active_tts_profile.postprocess_tempo == 1.35


@pytest.mark.unit
def test_user_settings_switch_to_elevenreader_selects_default_voice() -> None:
    settings = UserSettings()

    settings.tts_engine = "elevenreader"
    settings.__post_init__()

    assert (settings.tts_provider_model_id, settings.tts_voice_id) == ("eleven_v4", "fronczewski")
    assert settings.tts_voice_label == "Piotr Fronczewski"


@pytest.mark.unit
def test_user_settings_switch_from_elevenreader_to_elevenbytes_selects_dallin_and_keeps_profiles() -> None:
    settings = UserSettings(tts_engine="elevenreader", tts_voice_id="adam")
    settings.active_tts_profile.postprocess_tempo = 1.3

    settings.tts_engine = "elevenbytes"
    settings.__post_init__()

    assert (settings.tts_provider_model_id, settings.tts_voice_id) == ("run5", "dallin")
    assert settings.tts_voice_profiles[f"elevenreader:{VOICES['adam'].voice_id}"].postprocess_tempo == 1.3


@pytest.mark.unit
@pytest.mark.parametrize("saved_endpoint", ["run6", "run7"])
def test_saved_removed_elevenbytes_endpoint_becomes_run5(saved_endpoint: str) -> None:
    settings = UserSettings(tts_engine="elevenbytes", tts_provider_model_id=saved_endpoint)

    assert settings.tts_provider_model_id == "run5"


@pytest.mark.unit
@pytest.mark.parametrize(("engine", "voice"), [("edge", "pl-PL-MarekNeural"), ("sapi", "agnieszka")])
def test_user_settings_switch_from_elevenreader_selects_engine_default_voice(engine: str, voice: str) -> None:
    settings = UserSettings(tts_engine="elevenreader", tts_voice_id="fronczewski")

    settings.tts_engine = engine
    settings.__post_init__()

    assert settings.tts_voice_id == voice


@pytest.mark.unit
def test_user_settings_switch_from_elevenreader_to_elevenlabs_leaves_the_voice_unchosen() -> None:
    settings = UserSettings(tts_engine="elevenreader", tts_voice_id="fronczewski")

    settings.tts_engine = "elevenlabs"
    settings.__post_init__()

    assert settings.tts_voice_missing


@pytest.mark.unit
def test_user_settings_custom_elevenbytes_alias_named_like_elevenreader_voice_is_kept() -> None:
    settings = UserSettings(
        tts_engine="elevenbytes",
        tts_voice_id="adam",
        elevenbytes_custom_voices=[CustomVoiceSetting(alias="adam", label="Adam", voice_id="own-adam-id")],
    )

    assert settings.tts_voice_id == "adam"
    assert settings.resolved_tts_voice_id == "own-adam-id"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("engine", "stored_voice", "loaded_voice"),
    [("elevenbytes", "fronczewski", "dallin"), ("elevenreader", "dallin", "fronczewski")],
)
def test_load_user_settings_foreign_voice_alias_selects_engine_default(
    config_file: Path,
    engine: str,
    stored_voice: str,
    loaded_voice: str,
) -> None:
    config_file.write_text(json.dumps({"tts_engine": engine, "tts_voice_id": stored_voice}), encoding="utf-8")

    assert load_user_settings().tts_voice_id == loaded_voice
