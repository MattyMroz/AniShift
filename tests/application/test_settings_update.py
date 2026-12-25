from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Final

import pytest
from conftest import memory_settings_store

from anishift.application import service as service_module
from anishift.application.inspection import InspectedSourceGroup, WorkspaceInspector
from anishift.application.intents import GroupIntent, ProductIntent, ProductKind, RunMode
from anishift.application.planning import ExecutionPlan, TaskKind
from anishift.application.scheduler_contracts import TaskHandler
from anishift.application.service import AppService, AutoPresetDraft
from anishift.application.workflows import WorkflowTarget
from anishift.config import user_settings as user_settings_module
from anishift.config.field_catalog import SettingCondition, SettingScope, SettingSpec, SettingValueType
from anishift.config.presets import default_preset_file
from anishift.config.settings import Settings
from anishift.config.user_settings import (
    CustomVoiceSetting,
    UserSettings,
    load_user_settings,
    save_user_settings,
    tts_profile_key,
    update_user_settings,
)
from anishift.errors import ConfigError, ErrorCode
from anishift.services.media import DefaultMediaProbe
from anishift.services.tts.engines.edge.constants import MAREK_VOICE_ID, ZOFIA_VOICE_ID
from anishift.services.tts.engines.elevenbytes.constants import DALLIN_ALIAS, DALLIN_VOICE_ID

_SYSTEM_ARIAL: Final[Path] = Path("C:/Windows/Fonts/arial.ttf")
_needs_arial = pytest.mark.skipif(not _SYSTEM_ARIAL.is_file(), reason="the Windows Arial font is not available")
_ASS_SOURCE: Final[str] = """[Script Info]
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Arial,40

[Events]
Format: Layer, Start, End, Style, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,Hello
"""


def _unused_handlers(
    run_root: Path,
    plan: ExecutionPlan,
    source_groups: Mapping[str, InspectedSourceGroup],
) -> TaskHandler:
    del run_root, plan, source_groups
    raise AssertionError("Updating settings must not execute a plan")


def _service(
    tmp_path: Path,
    user_settings: UserSettings,
    saver: Callable[[UserSettings], None],
) -> AppService:
    return AppService(
        workspace_root=tmp_path,
        settings=Settings(_env_file=None),
        user_settings=user_settings,
        inspector=WorkspaceInspector(DefaultMediaProbe()),
        handler_factory=_unused_handlers,
        preset_loader=default_preset_file,
        preset_saver=lambda value: None,
        settings_store=memory_settings_store(saver),
    )


def test_update_setting_persists_one_field_and_adopts_it_in_memory(tmp_path: Path) -> None:
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    updated: UserSettings = service.update_setting("translation_concurrency", 3)

    assert updated.translation_concurrency == 3
    assert len(saved) == 1
    assert saved[0].translation_concurrency == 3
    assert service.settings_snapshot().translation_concurrency == 3
    assert updated is not service.settings_snapshot()


def test_update_setting_stores_the_columns_of_a_table_in_their_order(tmp_path: Path) -> None:
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    service.update_setting("mal_anime_columns", ("studio", "progress"))
    service.update_setting("season_columns", ())

    assert service.settings_snapshot().mal_anime_columns == ("studio", "progress")
    assert saved[-1].season_columns == ()
    assert saved[-1].mal_manga_columns == UserSettings().mal_manga_columns


def test_update_setting_refuses_unknown_secret_and_inactive_fields(tmp_path: Path) -> None:
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(translation_engine="google"), saved.append)

    with pytest.raises(ConfigError, match="Unknown editable setting") as unknown:
        service.update_setting("nonexistent_setting", 1)
    with pytest.raises(ConfigError, match="Unknown editable setting"):
        service.update_setting("deepl_api_key", "secret-value")
    with pytest.raises(ConfigError, match="Unknown editable setting"):
        service.update_setting("openai_compatible_base_url", "https://example.invalid")
    with pytest.raises(ConfigError, match="not active for the current selections") as inactive:
        service.update_setting("llm_temperature", 0.5)
    with pytest.raises(ConfigError, match="Unknown editable setting"):
        service.update_setting("mkv_tracks", frozenset({"spoken_pl"}))

    assert unknown.value.context.code is ErrorCode.CONFIG_INVALID
    assert inactive.value.context.code is ErrorCode.CONFIG_INVALID
    assert inactive.value.context.suggestion
    assert saved == []
    assert service.settings_snapshot() == UserSettings(translation_engine="google")


def test_update_setting_surfaces_a_broken_catalog_dependency_instead_of_reporting_inactive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    broken: SettingSpec = SettingSpec(
        setting_id="translation_concurrency",
        label="Translation concurrency",
        description="Preference wired to a dependency no preference file stores.",
        value_type=SettingValueType.INTEGER,
        default=1,
        scope=SettingScope.GLOBAL,
        minimum=1,
        maximum=16,
        depends_on=(SettingCondition("requested_products", ("mkv",)),),
    )
    monkeypatch.setattr(service_module, "setting_catalog", lambda context: (broken,))
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    with pytest.raises(ValueError, match="not a persisted user preference"):
        service.update_setting("translation_concurrency", 2)

    assert saved == []
    assert service.settings_snapshot().translation_concurrency == 1


def test_update_setting_rejects_an_out_of_range_value_without_writing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target: Path = tmp_path / "settings.json"
    monkeypatch.setattr(user_settings_module, "config_path", lambda: target)
    save_user_settings(UserSettings())
    baseline: str = target.read_text(encoding="utf-8")
    service: AppService = _service(tmp_path, UserSettings(), save_user_settings)

    with pytest.raises(ValueError, match="above its maximum"):
        service.update_setting("translation_concurrency", 99)

    assert target.read_text(encoding="utf-8") == baseline
    assert service.settings_snapshot().translation_concurrency == 1


def test_update_setting_rejects_a_wrongly_typed_value_without_writing(tmp_path: Path) -> None:
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    with pytest.raises(TypeError, match="does not match its declared type"):
        service.update_setting("translation_concurrency", "three")

    assert saved == []
    assert service.settings_snapshot().translation_concurrency == 1


def test_update_setting_keeps_memory_and_disk_intact_when_saving_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target: Path = tmp_path / "settings.json"
    monkeypatch.setattr(user_settings_module, "config_path", lambda: target)
    save_user_settings(UserSettings())
    baseline: str = target.read_text(encoding="utf-8")

    def failing_saver(settings: UserSettings) -> None:
        del settings
        message: str = "settings file is locked"
        raise OSError(message)

    service: AppService = _service(tmp_path, UserSettings(), failing_saver)

    with pytest.raises(OSError, match="locked"):
        service.update_setting("translation_concurrency", 5)

    assert target.read_text(encoding="utf-8") == baseline
    assert service.settings_snapshot().translation_concurrency == 1


def test_elevenbytes_profile_drops_saved_voice_options(tmp_path: Path) -> None:
    initial: UserSettings = UserSettings(tts_engine="elevenbytes")
    initial.active_tts_profile.engine_options = {"stability": 0.9}
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, initial, saved.append)

    updated: UserSettings = service.update_setting("tts_profile.postprocess_tempo", 1.2)

    assert updated.tts_provider_model_id == "run5"
    assert updated.active_tts_profile.engine_options == {}
    assert saved[-1].active_tts_profile.engine_options == {}


def test_changing_the_engine_materializes_the_new_voice_profile(tmp_path: Path) -> None:
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    switched: UserSettings = service.update_setting("tts_engine", "edge")

    assert switched.tts_voice_id == MAREK_VOICE_ID
    assert tts_profile_key("edge", MAREK_VOICE_ID) in switched.tts_voice_profiles
    assert switched.active_tts_profile.engine_options == {}
    assert saved[-1].tts_voice_id == MAREK_VOICE_ID


def test_changing_from_sapi_to_elevenbytes_selects_dallin(tmp_path: Path) -> None:
    initial: UserSettings = UserSettings(tts_engine="sapi", tts_voice_id="agnieszka")
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, initial, saved.append)

    switched: UserSettings = service.update_setting("tts_engine", "elevenbytes")

    assert switched.tts_voice_id == DALLIN_ALIAS
    assert switched.resolved_tts_voice_id == DALLIN_VOICE_ID
    assert saved[-1].tts_voice_id == DALLIN_ALIAS


def test_removing_the_active_custom_voice_leaves_no_dangling_selection(tmp_path: Path) -> None:
    initial: UserSettings = UserSettings(tts_engine="elevenbytes")
    initial.add_elevenbytes_voice(alias="reader", label="Reader", voice_id="provider-id")
    initial.tts_voice_id = "reader"
    initial.ensure_active_tts_profile()
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, initial, saved.append)

    switched: UserSettings = service.update_setting("elevenbytes_custom_voices", ())

    assert switched.elevenbytes_custom_voices == []
    assert switched.tts_voice_id == DALLIN_ALIAS
    assert switched.resolved_tts_voice_id == DALLIN_VOICE_ID
    assert tts_profile_key("elevenbytes", "reader") not in switched.tts_voice_profiles
    assert saved[-1].tts_voice_id == DALLIN_ALIAS


def test_a_preference_update_reaches_the_settings_every_later_task_starts_with(tmp_path: Path) -> None:
    service: AppService = _service(tmp_path, UserSettings(), lambda value: None)
    before: int = service.run_settings().translation_concurrency

    service.update_setting("translation_concurrency", 4)

    assert before == 1
    assert service.run_settings().translation_concurrency == 4
    assert service.settings_snapshot().translation_concurrency == 4


@_needs_arial
def test_update_setting_saves_a_usable_dialogue_font_file(tmp_path: Path) -> None:
    font: Path = Path(shutil.copyfile(_SYSTEM_ARIAL, tmp_path / "arial.ttf"))
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    updated: UserSettings = service.update_setting("dialogue_font_file", str(font))

    assert updated.dialogue_font_file == str(font)
    assert saved[-1].dialogue_font_file == str(font)


def test_update_setting_rejects_an_unusable_dialogue_font_file_without_writing(tmp_path: Path) -> None:
    (tmp_path / "notes.ttf").write_text("not a font", encoding="utf-8")
    saved: list[UserSettings] = []
    service: AppService = _service(tmp_path, UserSettings(), saved.append)

    for value in (str(tmp_path / "gone.ttf"), str(tmp_path / "notes.ttf")):
        with pytest.raises(ValueError, match="Dialogue font file is unusable"):
            service.update_setting("dialogue_font_file", value)

    assert saved == []
    assert service.update_setting("dialogue_font_file", "").dialogue_font_file == ""


@pytest.mark.parametrize(("font_file", "warned"), [("gone.ttf", True), ("", False)])
def test_planning_warns_when_the_configured_dialogue_font_file_is_unusable(
    tmp_path: Path, font_file: str, warned: bool
) -> None:
    source: Path = tmp_path / "translate" / "Episode.ass"
    source.parent.mkdir()
    source.write_text(_ASS_SOURCE, encoding="utf-8")
    configured: str = str(tmp_path / font_file) if font_file else ""
    service: AppService = _service(tmp_path, UserSettings(dialogue_font_file=configured), lambda value: None)
    group_id: str = service.discover().groups[0].group_id

    plan: ExecutionPlan = service.plan_auto(
        (group_id,), AutoPresetDraft("preview", "Preview", ProductIntent(frozenset({ProductKind.FULL_PL})))
    )

    assert plan.can_execute
    assert [problem.code for problem in plan.problems] == (["dialogue_font_unusable"] if warned else [])


_FOREIGN_VOICES: Final[tuple[str, ...]] = (
    MAREK_VOICE_ID,
    ZOFIA_VOICE_ID,
    "agnieszka",
    "zosia",
    "fronczewski",
    "adam",
    DALLIN_ALIAS,
    "narrator",
)


def _audiobook_window(tmp_path: Path, voice: str) -> tuple[AppService, str]:
    book: Path = tmp_path / "audiobook" / "Book.txt"
    book.parent.mkdir(exist_ok=True)
    book.write_text("A sentence to read.", encoding="utf-8")
    service: AppService = _service(
        tmp_path,
        UserSettings(
            tts_engine="elevenlabs",
            tts_voice_id=voice,
            elevenbytes_custom_voices=[CustomVoiceSetting("narrator", "Narrator", "own-narrator-id")],
        ),
        lambda value: None,
    )
    service._settings = Settings(_env_file=None, elevenlabs_api_key="key")
    return service, service.discover().groups[0].group_id


def _both_plans(service: AppService, group_id: str) -> tuple[ExecutionPlan, ExecutionPlan]:
    narration: ProductIntent = ProductIntent(frozenset({ProductKind.NARRATION_AUDIO}))
    automatic: ExecutionPlan = service.plan_auto((group_id,), AutoPresetDraft("preview", "Preview", narration))
    manual: ExecutionPlan = service.plan_manual(
        (GroupIntent(group_id, RunMode.MANUAL, narration, target=WorkflowTarget.AUDIOBOOK),)
    )
    return automatic, manual


@pytest.mark.parametrize("voice", _FOREIGN_VOICES)
def test_planning_with_a_voice_of_another_engine_starts_no_work_under_elevenlabs(tmp_path: Path, voice: str) -> None:
    service, group_id = _audiobook_window(tmp_path, voice)

    for plan in _both_plans(service, group_id):
        assert not plan.can_execute
        assert plan.tasks == ()
        assert [problem.code for problem in plan.problems if problem.is_blocking] == ["tts_voice_missing"]


@pytest.mark.parametrize("voice", ["Rachel", "narrator-2", "adam2", "T5l58N8RNz5DKoClpKIJ", DALLIN_VOICE_ID])
def test_planning_with_the_owners_own_elevenlabs_voice_sends_exactly_that_voice(tmp_path: Path, voice: str) -> None:
    service, group_id = _audiobook_window(tmp_path, voice)

    for plan in _both_plans(service, group_id):
        assert plan.can_execute
        assert {TaskKind.TRANSLATE_SUBTITLES, TaskKind.SYNTHESIZE_SPEECH} <= {task.kind for task in plan.tasks}
    assert service.run_settings().tts_voice_id == voice


def test_restoring_the_empty_elevenlabs_voice_asks_for_a_voice_instead_of_failing(tmp_path: Path) -> None:
    service, group_id = _audiobook_window(tmp_path, "Rachel")

    service.update_setting("tts_voice_id", "")

    assert not any(plan.can_execute for plan in _both_plans(service, group_id))


def _window(tmp_path: Path) -> AppService:
    return AppService(
        workspace_root=tmp_path,
        settings=Settings(_env_file=None),
        user_settings=load_user_settings(),
        inspector=WorkspaceInspector(DefaultMediaProbe()),
        handler_factory=_unused_handlers,
        env_file=tmp_path / ".env",
    )


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    target: Path = tmp_path / "settings.json"
    monkeypatch.setattr(user_settings_module, "config_path", lambda: target)
    for name in tuple(os.environ):
        if name.startswith("ANISHIFT_"):
            monkeypatch.delenv(name)
    return target


def test_a_second_window_changes_only_the_setting_its_owner_changed(tmp_path: Path, stored: Path) -> None:
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)

    first.update_setting("translation_concurrency", 3)
    updated: UserSettings = second.update_setting("tts_max_retries", 7)

    assert (load_user_settings().translation_concurrency, load_user_settings().tts_max_retries) == (3, 7)
    assert updated.translation_concurrency == 3
    assert second.settings_snapshot().translation_concurrency == 3


def test_reloading_an_unreadable_file_keeps_every_setting_and_the_next_change_repairs_it(
    tmp_path: Path, stored: Path
) -> None:
    window: AppService = _window(tmp_path)
    window.update_setting("translation_concurrency", 3)
    stored.write_text('{"translation_conc', encoding="utf-8")

    window.reload_preferences()
    window.update_setting("tts_max_retries", 7)

    assert (load_user_settings().translation_concurrency, load_user_settings().tts_max_retries) == (3, 7)


def test_choosing_the_shown_model_again_replaces_the_model_another_window_saved(tmp_path: Path, stored: Path) -> None:
    window: AppService = _window(tmp_path)
    window.add_api_key("openai_api_keys", "synthetic-token")
    window.select_translation_model("openai", "model-one")
    update_user_settings(UserSettings(), lambda other: setattr(other, "llm_provider_model_id", "model-two"))

    window.select_translation_model("openai", "model-one")

    assert load_user_settings().llm_provider_model_id == "model-one"


def test_two_windows_saving_at_once_lose_neither_change(tmp_path: Path, stored: Path) -> None:
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for attempt in range(100):
            concurrency: int = 1 + attempt % 7
            retries: int = attempt % 9
            saves: tuple[Future[UserSettings], ...] = (
                pool.submit(first.update_setting, "translation_concurrency", concurrency),
                pool.submit(second.update_setting, "tts_max_retries", retries),
            )
            for save in saves:
                save.result()
            written: UserSettings = load_user_settings()

            assert (written.translation_concurrency, written.tts_max_retries) == (concurrency, retries)


def test_a_tempo_change_reaches_the_voice_the_window_shows(tmp_path: Path, stored: Path) -> None:
    save_user_settings(UserSettings(tts_engine="edge"))
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)

    first.update_setting("tts_voice_id", ZOFIA_VOICE_ID)
    second.update_setting("tts_profile.postprocess_tempo", 1.3)
    written: UserSettings = load_user_settings()

    assert written.tts_voice_id == ZOFIA_VOICE_ID
    assert written.tts_voice_profiles[tts_profile_key("edge", MAREK_VOICE_ID)].postprocess_tempo == 1.3
    assert written.tts_voice_profiles[tts_profile_key("edge", ZOFIA_VOICE_ID)].postprocess_tempo != 1.3


def test_a_choice_for_an_engine_another_window_left_is_refused_and_the_window_catches_up(
    tmp_path: Path, stored: Path
) -> None:
    save_user_settings(UserSettings(tts_engine="edge"))
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)

    first.update_setting("tts_engine", "sapi")

    with pytest.raises(ValueError, match="is not allowed"):
        second.update_setting("tts_voice_id", ZOFIA_VOICE_ID)
    assert load_user_settings().tts_voice_id == "agnieszka"
    assert second.settings_snapshot().tts_engine == "sapi"


def test_custom_voices_added_in_two_windows_are_both_kept(tmp_path: Path, stored: Path) -> None:
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)
    one: CustomVoiceSetting = CustomVoiceSetting("one", "One", "voice-one")
    two: CustomVoiceSetting = CustomVoiceSetting("two", "Two", "voice-two")

    first.update_setting("elevenbytes_custom_voices", (one,))
    second.update_setting("elevenbytes_custom_voices", (two,))

    assert load_user_settings().elevenbytes_custom_voices == [one, two]


@pytest.mark.parametrize("payload", [b"{broken", b'{"schema_version": 3, "translation_concurrency": 99}'])
def test_a_damaged_settings_file_resets_no_setting_the_window_holds(
    tmp_path: Path, stored: Path, payload: bytes
) -> None:
    save_user_settings(UserSettings(translation_concurrency=4))
    window: AppService = _window(tmp_path)
    stored.write_bytes(payload)

    window.update_setting("tts_max_retries", 7)

    assert (load_user_settings().translation_concurrency, load_user_settings().tts_max_retries) == (4, 7)


def test_keys_added_in_two_windows_are_both_kept(tmp_path: Path, stored: Path) -> None:
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)

    first.add_api_key("gemini_api_keys", "key-one")
    second.add_api_key("gemini_api_keys", "key-two")

    assert Settings(_env_file=tmp_path / ".env").gemini_api_keys == ("key-one", "key-two")


def test_a_key_removed_by_its_number_is_the_one_the_window_showed(tmp_path: Path, stored: Path) -> None:
    first: AppService = _window(tmp_path)
    for key in ("key-one", "key-two", "key-three"):
        first.add_api_key("gemini_api_keys", key)
    second: AppService = _window(tmp_path)
    second.reload_environment()

    first.remove_api_key("gemini_api_keys", 0)
    second.remove_api_key("gemini_api_keys", 1)

    assert Settings(_env_file=tmp_path / ".env").gemini_api_keys == ("key-three",)


def test_secrets_saved_by_two_windows_at_once_are_both_kept(tmp_path: Path, stored: Path) -> None:
    first: AppService = _window(tmp_path)
    second: AppService = _window(tmp_path)

    with ThreadPoolExecutor(max_workers=2) as pool:
        for attempt in range(100):
            saves: tuple[Future[None], ...] = (
                pool.submit(first.update_secret, "deepl_api_key", f"deepl-{attempt}"),
                pool.submit(second.update_secret, "elevenlabs_api_key", f"eleven-{attempt}"),
            )
            for save in saves:
                save.result()
            written: Settings = Settings(_env_file=tmp_path / ".env")

            assert (written.deepl_api_key, written.elevenlabs_api_key) == (f"deepl-{attempt}", f"eleven-{attempt}")
