from __future__ import annotations

import time
from typing import cast

import pytest
from rich.cells import cell_len

from anishift.application import AppService, AutoPreset, AutoPresetDraft, EnvironmentSettingStatus
from anishift.application.intents import VIDEO_PRODUCTS, ProductIntent, ProductKind
from anishift.cli.interactive.settings import _PRODUCTS, SettingsController, SettingsResult, _Feedback
from anishift.cli.resident import ResidentSession
from anishift.config.field_access import assign_setting_value, read_setting_value
from anishift.config.field_catalog import (
    SettingCatalogContext,
    SettingSpec,
    SettingValue,
    setting_catalog,
)
from anishift.config.presets import DEFAULT_PRESET_ID
from anishift.config.settings import Settings
from anishift.config.user_settings import UserSettings
from anishift.errors import AniShiftError

_DELAY = 0.5


class FakeSettingsService:
    def __init__(self) -> None:
        self.settings = UserSettings(translation_batch_size=42, translation_concurrency=2)
        self.saves: list[tuple[str, SettingValue]] = []
        self.secrets: list[tuple[str, str | None]] = []
        self.keys: dict[str, list[str]] = {}
        self.resets = 0
        self.products: frozenset[ProductKind] = frozenset(
            {ProductKind.FULL_PL, ProductKind.NARRATION_AUDIO},
        )
        self.preset_saves = 0
        self.environment: Settings = Settings.model_construct()
        self.environment_saves: list[tuple[str, str]] = []

    def elevenreader_session(self) -> None:
        return None

    def settings_snapshot(self) -> UserSettings:
        return self.settings

    def settings_catalog(self, draft: UserSettings | None = None) -> tuple[SettingSpec, ...]:
        context = SettingCatalogContext.from_user_settings(draft if draft is not None else self.settings)
        return setting_catalog(context)

    def update_setting(self, setting_id: str, value: SettingValue) -> UserSettings:
        self.saves.append((setting_id, value))
        specs = {spec.setting_id: spec for spec in self.settings_catalog()}
        assign_setting_value(self.settings, specs[setting_id], value)
        self.settings.__post_init__()
        return self.settings

    def environment_setting_statuses(self) -> tuple[EnvironmentSettingStatus, ...]:
        return (
            EnvironmentSettingStatus(
                setting_id="gemini_api_keys",
                is_configured=False,
                is_system_override=False,
            ),
        )

    def update_secret(self, setting_id: str, value: str | None) -> None:
        self.secrets.append((setting_id, value))

    def api_key_count(self, setting_id: str) -> int:
        return len(self.keys.get(setting_id, []))

    def add_api_key(self, setting_id: str, key: str) -> None:
        self.secrets.append((setting_id, key))
        self.keys.setdefault(setting_id, []).append(key)

    def remove_api_key(self, setting_id: str, index: int) -> None:
        self.keys[setting_id].pop(index)

    def current_settings(self) -> Settings:
        return self.environment

    def update_environment_setting(self, setting_id: str, value: str) -> None:
        self.environment_saves.append((setting_id, value))
        self.environment = self.environment.model_copy(update={setting_id: value})

    def reset_settings(self) -> UserSettings:
        self.resets += 1
        self.settings = UserSettings()
        return self.settings

    def default_preset_id(self) -> str:
        return DEFAULT_PRESET_ID

    def get_preset(self, preset_id: str) -> AutoPreset:
        return AutoPreset(
            preset_id=preset_id,
            name="Polish lector",
            products=ProductIntent(requested_products=self.products),
        )

    def save_preset(self, draft: AutoPresetDraft) -> None:
        self.preset_saves += 1
        self.products = frozenset(draft.products.requested_products)


class FakeReloadSession:
    def __init__(self, error: AniShiftError | OSError | None = None) -> None:
        self.error: AniShiftError | OSError | None = error
        self.calls: int = 0

    def command(self, command: str) -> None:
        assert command == "reload_settings"
        self.calls += 1
        if self.error is not None:
            raise self.error


@pytest.fixture
def service() -> FakeSettingsService:
    return FakeSettingsService()


@pytest.fixture
def panel(service: FakeSettingsService) -> SettingsController:
    return SettingsController(cast("AppService", service), lambda: None)


def _activate(panel: SettingsController, key: str) -> None:
    for index, item in enumerate(panel._items):
        if item.key == key:
            panel._selected = index
            panel.handle_key("enter")
            return
    raise AssertionError(f"{key} is not on this screen")


def _select(panel: SettingsController, category: str, setting_id: str) -> None:
    _activate(panel, f"category:{category}")
    panel._selected = next(index for index, item in enumerate(panel._items) if item.key == f"setting:{setting_id}")


def _open_field(panel: SettingsController, category: str, setting_id: str) -> None:
    _activate(panel, f"category:{category}")
    _activate(panel, f"setting:{setting_id}")


def _idle(panel: SettingsController) -> None:
    time.sleep(_DELAY)
    panel.flush_pending()


def _keys(panel: SettingsController) -> tuple[str, ...]:
    return tuple(item.key for item in panel._items)


def _stored(service: FakeSettingsService, setting_id: str) -> SettingValue:
    specs = {spec.setting_id: spec for spec in service.settings_catalog()}
    return read_setting_value(service.settings, specs[setting_id])


def test_choosing_in_a_choice_editor_needs_no_confirmation_step(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "general", "processing_order_policy")
    before = _stored(service, "processing_order_policy")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert _stored(service, "processing_order_policy") != before


def test_a_walked_choice_lands_as_one_saved_value(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "general", "processing_order_policy")
    panel.handle_key("down")
    panel.handle_key("down")
    panel.handle_key("down")
    panel.handle_key("enter")
    _idle(panel)

    assert len(service.saves) == 1


def test_only_looking_at_a_choice_reports_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "general", "processing_order_policy")
    _idle(panel)

    assert service.saves == []
    assert panel._feedback is None


def test_walking_the_menu_never_claims_a_save(panel: SettingsController, service: FakeSettingsService) -> None:
    _activate(panel, "category:subtitles")
    for _ in range(4):
        panel.handle_key("down")
    _idle(panel)

    assert service.saves == []
    assert panel._feedback is None


def test_a_real_change_is_saved_without_announcing_it(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "general", "processing_order_policy")
    panel.handle_key("down")
    panel.handle_key("enter")
    _idle(panel)

    assert len(service.saves) == 1
    assert panel._feedback is None


def test_a_stepped_number_shows_up_before_it_reaches_storage(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")

    assert panel._items[panel._selected].current == "43"
    assert service.saves == []


@pytest.mark.parametrize(
    "keys",
    [
        (),
        ("category:general",),
        ("category:subtitles",),
        ("category:output",),
        ("category:auto",),
        ("category:connections",),
        ("category:connections", "connection:gemini"),
        ("category:tts", f"setting:{'elevenbytes_custom_voices'}"),
    ],
)
def test_no_screen_moves_when_a_status_appears(panel: SettingsController, keys: tuple[str, ...]) -> None:
    for key in keys:
        _activate(panel, key)
    quiet = panel.render(100, 30).plain

    panel._feedback = _Feedback("✓ Przywrócono ustawienia domyślne", "success")
    noisy = panel.render(100, 30).plain

    assert quiet.count("\n") == noisy.count("\n")
    assert quiet.splitlines()[:-2] == noisy.splitlines()[:-2]


def test_a_long_status_does_not_wrap_the_screen(panel: SettingsController) -> None:
    _activate(panel, "category:subtitles")
    quiet = panel.render(60, 30).plain

    panel._feedback = _Feedback("✗ " + "bardzo długi komunikat " * 12, "error")
    noisy = panel.render(60, 30).plain

    assert quiet.count("\n") == noisy.count("\n")
    assert max(len(line) for line in noisy.splitlines()) <= 60


def test_the_status_row_is_reserved_whether_it_says_anything_or_not(panel: SettingsController) -> None:
    _activate(panel, "category:subtitles")
    quiet = panel.render(100, 30).plain

    panel._feedback = _Feedback("✗ Nie udało się zapisać ustawienia", "error")
    noisy = panel.render(100, 30).plain

    assert quiet.count("\n") == noisy.count("\n")


def test_an_editor_keeps_its_height_when_a_status_appears(panel: SettingsController) -> None:
    _open_field(panel, "general", "processing_order_policy")
    quiet = panel.render(100, 30).plain

    panel._feedback = _Feedback("✗ Nie udało się zapisać ustawienia", "error")
    noisy = panel.render(100, 30).plain

    assert quiet.count("\n") == noisy.count("\n")


def test_stepping_a_number_back_to_its_stored_value_saves_nothing(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")
    panel.handle_key("left")
    _idle(panel)

    assert service.saves == []
    assert panel._feedback is None


def test_walking_a_choice_editor_changes_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "general", "processing_order_policy")
    assert panel._editor is not None
    stored = _stored(service, "processing_order_policy")
    for _ in range(len(panel._editor.options) + 2):
        panel.handle_key("down")
    for _ in range(len(panel._editor.options) + 2):
        panel.handle_key("up")
    _idle(panel)

    assert service.saves == []
    assert _stored(service, "processing_order_policy") == stored
    assert panel._feedback is None


def test_leaving_a_choice_editor_after_walking_it_keeps_the_stored_value(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "general", "processing_order_policy")
    stored = _stored(service, "processing_order_policy")
    panel.handle_key("down")
    panel.handle_key("escape")
    _idle(panel)

    assert service.saves == []
    assert _stored(service, "processing_order_policy") == stored


def test_the_bullet_stays_on_the_stored_value_while_the_cursor_moves(panel: SettingsController) -> None:
    _open_field(panel, "general", "processing_order_policy")
    assert panel._editor is not None
    marked = panel._editor.current_value
    panel.handle_key("down")

    assert panel._editor.current_value == marked


def test_choosing_in_a_choice_editor_saves_once(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "general", "processing_order_policy")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert len(service.saves) == 1
    assert panel._editor is None
    assert panel._feedback is None


@pytest.mark.parametrize("clicked", [True, False])
def test_a_marked_option_is_stored_at_once_and_its_list_stays_until_esc(
    panel: SettingsController, service: FakeSettingsService, *, clicked: bool
) -> None:
    _open_field(panel, "general", "processing_order_policy")
    editor = panel._editor
    assert editor is not None
    target: int = (editor.selected + 1) % len(editor.options)
    if clicked:
        assert panel.select(target)
        assert panel.select(target)
    else:
        for key in ("down", "space", "space"):
            panel.handle_key(key)

    assert panel._editor is editor
    assert editor.current_value == editor.options[target].value
    assert len(service.saves) == 1
    assert _stored(service, "processing_order_policy") == editor.options[target].value
    panel.handle_key("escape")
    assert panel._editor is None
    assert len(service.saves) == 1


def test_walking_a_menu_changes_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    _activate(panel, "category:subtitles")
    for _ in range(6):
        panel.handle_key("down")
    panel.handle_key("home")
    panel.handle_key("end")
    panel.scroll(1)
    panel.scroll(-1)
    _idle(panel)

    assert service.saves == []


def test_closing_the_panel_saves_a_change_younger_than_the_delay(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")
    assert service.saves == []

    panel.close()

    assert _stored(service, "translation_batch_size") == 43


def test_closing_the_panel_twice_saves_once(panel: SettingsController, service: FakeSettingsService) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")
    panel.close()
    panel.close()

    assert len(service.saves) == 1


def test_closing_a_panel_without_a_pending_change_writes_nothing(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:subtitles")
    panel.close()

    assert service.saves == []
    assert panel._feedback is None


def test_the_editor_shows_no_save_action(panel: SettingsController) -> None:
    _open_field(panel, "general", "processing_order_policy")
    frame = panel.render(120, 40).plain

    assert "zapisz" not in frame.casefold()


def test_leaving_a_choice_editor_keeps_the_chosen_value(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "general", "processing_order_policy")
    before = _stored(service, "processing_order_policy")
    panel.handle_key("down")
    panel.handle_key("enter")
    panel.handle_key("escape")

    assert _stored(service, "processing_order_policy") != before


def test_typing_a_number_saves_itself_once_the_typing_stops(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "translation", "translation_batch_size")
    for character in "60":
        panel.handle_key(f"text:{character}")
    _idle(panel)

    assert _stored(service, "translation_batch_size") == 60


def test_the_first_typed_character_replaces_the_stored_value(panel: SettingsController) -> None:
    _open_field(panel, "translation", "translation_concurrency")
    assert panel._editor is not None
    assert panel._editor.buffer == "2"
    panel.handle_key("text:3")

    assert panel._editor.buffer == "3"


def test_typing_over_a_short_range_stays_inside_it(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "translation", "translation_concurrency")
    panel.handle_key("text:3")
    _idle(panel)

    assert _stored(service, "translation_concurrency") == 3
    assert panel._feedback is None


def test_an_out_of_range_number_is_not_announced_while_it_is_typed(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "translation", "translation_concurrency")
    panel.handle_key("text:9")
    panel.handle_key("text:9")
    _idle(panel)

    assert service.saves == []
    assert panel._feedback is None


def test_backspace_edits_the_stored_value_instead_of_replacing_it(panel: SettingsController) -> None:
    _open_field(panel, "translation", "translation_batch_size")
    assert panel._editor is not None
    assert panel._editor.buffer == "42"
    panel.handle_key("backspace")
    panel.handle_key("text:0")

    assert panel._editor.buffer == "40"


def test_an_unfinished_number_is_not_saved_before_the_typing_stops(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "translation", "translation_batch_size")
    panel.handle_key("text:6")
    panel.handle_key("text:0")

    assert service.saves == []


def test_a_toggled_multi_choice_saves_on_the_toggle(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "general", "audio_language_priority")
    panel.handle_key("down")
    panel.handle_key("space")
    _idle(panel)

    assert [setting_id for setting_id, _value in service.saves] == ["audio_language_priority"]


def test_a_secret_is_never_saved_while_it_is_being_typed(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:connections")
    _activate(panel, "connection:gemini")
    _activate(panel, "connection-secret")
    for character in "abc":
        panel.handle_key(f"text:{character}")
    _idle(panel)

    assert service.secrets == []


def test_a_secret_is_stored_once_it_is_confirmed(panel: SettingsController, service: FakeSettingsService) -> None:
    _activate(panel, "category:connections")
    _activate(panel, "connection:gemini")
    _activate(panel, "connection-secret")
    for character in "abc":
        panel.handle_key(f"text:{character}")
    panel.handle_key("enter")

    assert service.secrets == [("gemini_api_keys", "abc")]


def test_the_output_screen_dropped_its_save_action(panel: SettingsController) -> None:
    _activate(panel, "category:output")
    frame = panel.render(120, 40).plain

    assert "Zapisz" not in frame
    assert "Przywróć domyślne" in frame


def test_toggling_an_output_product_is_stored_at_once(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:output")
    panel._selected = 2
    panel.handle_key("space")

    assert ProductKind.MKV in service.products
    assert service.preset_saves == 1


def test_the_output_screen_refuses_to_clear_its_last_product(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:output")
    for index in (0, 1):
        panel._selected = index
        panel.handle_key("space")

    assert service.products
    assert panel._feedback is not None
    assert panel._feedback.style == "error"


def test_the_marks_on_the_output_screen_match_what_is_stored(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:output")
    for index in (0, 1):
        panel._selected = index
        panel.handle_key("space")

    assert panel._output_products == set(service.products)


@pytest.mark.parametrize("category", ["general", "subtitles", "translation", "tts"])
def test_every_settings_screen_offers_a_reset(panel: SettingsController, category: str) -> None:
    _activate(panel, f"category:{category}")

    assert f"reset-scope:{category}" in _keys(panel)


def test_a_screen_reset_restores_only_its_own_fields(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    service.settings.sign_narration = "always"
    service.settings.translation_chunk_chars = 2000
    _activate(panel, "category:subtitles")
    _activate(panel, "reset-scope:subtitles")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert _stored(service, "sign_narration") == "smart"
    assert _stored(service, "translation_chunk_chars") == 2000


def test_the_translation_reset_restores_the_model_row_it_shows(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    service.settings.translation_engine = "llm"
    service.settings.llm_provider = "openai"
    service.settings.llm_provider_model_id = "gpt-4o"
    _activate(panel, "category:translation")
    _activate(panel, "reset-scope:translation")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert service.settings.llm_provider == UserSettings().llm_provider
    assert service.settings.llm_provider_model_id == UserSettings().llm_provider_model_id


def test_a_refused_reset_changes_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    service.settings.sign_narration = "always"
    _activate(panel, "category:subtitles")
    _activate(panel, "reset-scope:subtitles")
    panel.handle_key("enter")

    assert _stored(service, "sign_narration") == "always"


def test_the_voice_list_offers_a_reset_that_clears_it(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:tts")
    _activate(panel, "setting:elevenbytes_custom_voices")
    _activate(panel, "reset-scope:voices")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert service.settings.elevenbytes_custom_voices == []


def test_the_root_reset_still_restores_everything(panel: SettingsController, service: FakeSettingsService) -> None:
    service.products = frozenset({ProductKind.MKV})
    _activate(panel, "reset-settings")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert service.resets == 1
    assert service.products == frozenset({ProductKind.FULL_PL, ProductKind.NARRATION_AUDIO})


def test_a_refused_root_reset_changes_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    service.products = frozenset({ProductKind.MKV})
    _activate(panel, "reset-settings")
    panel.handle_key("enter")

    assert service.resets == 0
    assert service.products == frozenset({ProductKind.MKV})


def test_every_reset_asks_the_same_shape_of_question(panel: SettingsController) -> None:
    _activate(panel, "reset-settings")
    root_title = panel._editor.title if panel._editor is not None else ""
    panel.handle_key("escape")
    _activate(panel, "category:subtitles")
    _activate(panel, "reset-scope:subtitles")
    scoped_title = panel._editor.title if panel._editor is not None else ""

    assert root_title == "PRZYWRÓCIĆ DOMYŚLNE · WSZYSTKO?"
    assert scoped_title == "PRZYWRÓCIĆ DOMYŚLNE · NAPISY?"


def test_the_output_reset_asks_before_it_restores(panel: SettingsController, service: FakeSettingsService) -> None:
    _activate(panel, "category:output")
    panel._selected = len(_PRODUCTS)
    panel._output_products = {ProductKind.MKV}
    panel.handle_key("enter")

    assert panel._editor is not None
    assert "WYNIK" in panel._editor.title
    assert service.preset_saves == 0


def test_a_confirmed_output_reset_restores_the_default_products(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:output")
    panel._selected = len(_PRODUCTS)
    panel._output_products = {ProductKind.MKV}
    panel.handle_key("enter")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert service.products == frozenset({ProductKind.FULL_PL, ProductKind.NARRATION_AUDIO})
    assert panel._editor is None
    assert panel._feedback is None


def test_a_refused_output_reset_changes_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    _activate(panel, "category:output")
    panel._selected = len(_PRODUCTS)
    panel._output_products = {ProductKind.MKV}
    panel.handle_key("enter")
    panel.handle_key("enter")

    assert service.preset_saves == 0
    assert panel._output_products == {ProductKind.MKV}


def test_the_output_reset_leaves_the_cursor_where_it_was(panel: SettingsController) -> None:
    _activate(panel, "category:output")
    panel._selected = len(_PRODUCTS)
    panel.handle_key("enter")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert panel._selected == len(_PRODUCTS)


def test_a_confirmed_reset_says_nothing(panel: SettingsController, service: FakeSettingsService) -> None:
    service.settings.sign_narration = "always"
    _activate(panel, "category:subtitles")
    _activate(panel, "reset-scope:subtitles")
    panel.handle_key("down")
    panel.handle_key("enter")

    assert _stored(service, "sign_narration") == "smart"
    assert panel._feedback is None


def test_output_edit_preserves_every_previously_requested_product(service: FakeSettingsService) -> None:
    service.products = VIDEO_PRODUCTS - {ProductKind.NARRATION_AUDIO}
    panel = SettingsController(cast("AppService", service), lambda: None)
    _activate(panel, "category:output")
    panel._selected = next(
        index for index, (product, _) in enumerate(_PRODUCTS) if product is ProductKind.NARRATION_AUDIO
    )

    panel.handle_key("space")

    assert service.products == VIDEO_PRODUCTS


def test_every_video_product_is_selectable_and_no_translate_only_product_is() -> None:
    assert {product for product, _label in _PRODUCTS} == VIDEO_PRODUCTS


def test_failed_save_keeps_the_edit_and_blocks_navigation(
    panel: SettingsController,
    service: FakeSettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")
    selected = panel._selected

    def fail_save(setting_id: str, value: SettingValue) -> UserSettings:
        del setting_id, value
        raise OSError("synthetic write failure")

    monkeypatch.setattr(service, "update_setting", fail_save)
    panel.handle_key("down")

    assert panel._selected == selected
    assert service.settings.translation_batch_size == 42
    assert panel._pending is not None
    assert panel._pending.value == 43
    assert panel._feedback is not None
    assert "Nie udało się zapisać" in panel._feedback.text


def test_retrying_a_failed_save_commits_before_leaving(
    panel: SettingsController,
    service: FakeSettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")
    update = service.update_setting

    def fail_save(setting_id: str, value: SettingValue) -> UserSettings:
        del setting_id, value
        raise OSError("synthetic write failure")

    monkeypatch.setattr(service, "update_setting", fail_save)
    panel.handle_key("escape")
    assert panel._category is not None
    monkeypatch.setattr(service, "update_setting", update)

    panel.handle_key("escape")

    assert panel._category is None
    assert service.settings.translation_batch_size == 43
    assert len(service.saves) == 1


@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("error_type", [OSError, AniShiftError])
def test_saved_delayed_edit_retries_only_owner_reload_on_user_input(
    service: FakeSettingsService, typed: bool, error_type: type[OSError] | type[AniShiftError]
) -> None:
    resident: FakeReloadSession = FakeReloadSession(error_type("synthetic reload failure"))
    panel: SettingsController = SettingsController(
        cast("AppService", service), lambda: None, resident=cast("ResidentSession", resident)
    )
    if typed:
        _open_field(panel, "translation", "translation_batch_size")
        panel.handle_key("text:43")
    else:
        _select(panel, "translation", "translation_batch_size")
        panel.handle_key("right")
    assert panel._pending is not None
    panel._pending.deadline = 0.0

    panel.flush_pending()

    assert service.settings.translation_batch_size == 43
    assert service.saves == [("translation_batch_size", 43)]
    assert panel._pending is None
    assert panel._owner_reload_pending
    assert panel._feedback is not None
    assert "Zapisano" in panel._feedback.text
    assert "nie przeładowano" in panel._feedback.text
    for _ in range(3):
        frame: str = panel.render(80, 24).plain
        panel.flush_pending()
        assert "Zapisano" in frame
        assert "Enter ponawia" in frame
        assert "Nie udało się zapisać" not in frame
    assert resident.calls == 1

    panel.handle_key("escape")

    assert resident.calls == 2
    assert panel._owner_reload_pending
    assert service.saves == [("translation_batch_size", 43)]
    resident.error = None

    panel.handle_key("escape")

    assert resident.calls == 3
    assert not panel._owner_reload_pending
    assert panel._feedback is None
    assert service.saves == [("translation_batch_size", 43)]


@pytest.mark.parametrize("secret", [False, True])
def test_saved_explicit_editor_retries_reload_without_repeating_its_write(
    service: FakeSettingsService, secret: bool
) -> None:
    resident: FakeReloadSession = FakeReloadSession(OSError("synthetic reload failure"))
    panel: SettingsController = SettingsController(
        cast("AppService", service), lambda: None, resident=cast("ResidentSession", resident)
    )
    before: SettingValue = _stored(service, "processing_order_policy")
    if secret:
        _activate(panel, "category:connections")
        _activate(panel, "connection:gemini")
        _activate(panel, "connection-secret")
        panel.handle_key("paste:synthetic-secret")
    else:
        _open_field(panel, "general", "processing_order_policy")
        panel.handle_key("down")

    panel.handle_key("enter")

    assert panel._editor is None
    assert panel._owner_reload_pending
    assert panel._feedback is not None
    assert "Zapisano" in panel._feedback.text
    assert "nie przeładowano" in panel._feedback.text
    for _ in range(3):
        panel.render(80, 24)
        panel.flush_pending()
    assert resident.calls == 1

    panel.handle_key("enter")

    assert resident.calls == 2
    assert panel._owner_reload_pending
    resident.error = None

    panel.handle_key("enter")

    assert resident.calls == 3
    assert not panel._owner_reload_pending
    assert panel._feedback is None
    if secret:
        assert service.secrets == [("gemini_api_keys", "synthetic-secret")]
        assert service.saves == []
    else:
        assert _stored(service, "processing_order_policy") != before
        assert len(service.saves) == 1
        assert service.secrets == []


@pytest.mark.parametrize("typed", [False, True])
def test_failed_persistence_never_requests_owner_reload(
    service: FakeSettingsService, monkeypatch: pytest.MonkeyPatch, typed: bool
) -> None:
    resident: FakeReloadSession = FakeReloadSession()
    panel: SettingsController = SettingsController(
        cast("AppService", service), lambda: None, resident=cast("ResidentSession", resident)
    )

    def fail_save(setting_id: str, value: SettingValue) -> UserSettings:
        del setting_id, value
        raise OSError("synthetic write failure")

    monkeypatch.setattr(service, "update_setting", fail_save)
    if typed:
        _open_field(panel, "translation", "translation_batch_size")
        panel.handle_key("text:43")
    else:
        _open_field(panel, "general", "processing_order_policy")
        panel.handle_key("down")

    panel.handle_key("enter")

    assert resident.calls == 0
    assert not panel._owner_reload_pending
    assert panel._feedback is not None
    assert "Nie udało się zapisać" in panel._feedback.text
    assert service.saves == []


def test_interrupt_after_reload_failure_does_not_claim_the_saved_edit_was_discarded(
    service: FakeSettingsService,
) -> None:
    resident: FakeReloadSession = FakeReloadSession(OSError("synthetic reload failure"))
    panel: SettingsController = SettingsController(
        cast("AppService", service), lambda: None, resident=cast("ResidentSession", resident)
    )
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")

    assert panel.handle_key("interrupt") is SettingsResult.STAY

    assert "Zapisano" in panel.render(40, 12).plain
    assert "Ctrl+C" in panel.render(40, 12).plain
    assert panel.handle_key("interrupt") is SettingsResult.BACK_HOME
    assert service.settings.translation_batch_size == 43
    assert service.saves == [("translation_batch_size", 43)]
    assert panel._owner_reload_pending
    assert resident.calls == 1


def test_enter_commits_a_typed_value_exactly_once(panel: SettingsController, service: FakeSettingsService) -> None:
    _open_field(panel, "translation", "translation_batch_size")
    panel.handle_key("text:60")

    panel.handle_key("enter")

    assert service.saves == [("translation_batch_size", 60)]


@pytest.mark.parametrize("field", ["translation_batch_size", "translation_concurrency"])
def test_enter_without_editing_writes_nothing(
    panel: SettingsController,
    service: FakeSettingsService,
    field: str,
) -> None:
    _open_field(panel, "translation", field)

    panel.handle_key("enter")

    assert service.saves == []


def test_text_cursor_can_replace_an_internal_character(panel: SettingsController) -> None:
    _open_field(panel, "translation", "translation_batch_size")
    panel.handle_key("home")
    panel.handle_key("delete")
    panel.handle_key("text:6")

    assert panel._editor is not None
    assert panel._editor.buffer == "62"


def test_secret_paste_waits_for_enter_and_is_masked(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:connections")
    _activate(panel, "connection:gemini")
    _activate(panel, "connection-secret")
    secret: str = "synthetic-paste-secret-sentinel"  # noqa: S105

    panel.handle_key(f"paste:{secret}")

    assert service.secrets == []
    assert secret not in panel.render(100, 30).plain
    panel.handle_key("enter")
    assert service.secrets == [("gemini_api_keys", secret)]


def test_multiline_secret_paste_is_rejected_without_echoing(panel: SettingsController) -> None:
    _activate(panel, "category:connections")
    _activate(panel, "connection:gemini")
    _activate(panel, "connection-secret")

    panel.handle_key("paste:private-sentinel\nsecond-line")

    assert panel._editor is not None
    assert panel._editor.buffer == ""
    assert panel._feedback is not None
    assert "private-sentinel" not in panel.render(100, 30).plain


def test_back_returns_to_the_category_that_was_open(panel: SettingsController) -> None:
    _activate(panel, "category:tts")

    panel.handle_key("escape")

    assert panel._items[panel._selected].key == "category:tts"


@pytest.mark.parametrize("back", ["left", "backspace", "escape"])
def test_menu_back_keys_leave_without_changing_preferences(
    panel: SettingsController,
    service: FakeSettingsService,
    back: str,
) -> None:
    panel.handle_key("right")
    assert panel._category is not None
    panel.handle_key("end")

    panel.handle_key(back)

    assert panel._category is None
    assert service.saves == []


def test_choice_arrows_confirm_or_cancel_without_saving_navigation(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _open_field(panel, "general", "processing_order_policy")
    panel.handle_key("tab")
    panel.handle_key("left")
    assert service.saves == []
    _activate(panel, "setting:processing_order_policy")
    panel.handle_key("tab")

    panel.handle_key("right")

    assert len(service.saves) == 1
    assert panel._editor is None


@pytest.mark.parametrize("rows", [10, 12, 16])
def test_all_output_products_remain_reachable_in_a_short_terminal(panel: SettingsController, rows: int) -> None:
    _activate(panel, "category:output")
    for index in range(len(_PRODUCTS)):
        panel._selected = index
        frame: str = panel.render(60, rows).plain
        assert _PRODUCTS[index][1] in frame
        assert "Cofnij" in frame
        assert len(frame.splitlines()) <= rows


def test_output_save_failure_restores_visible_checks(
    panel: SettingsController,
    service: FakeSettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _activate(panel, "category:output")
    before: set[ProductKind] = set(panel._output_products)

    def fail_save(draft: AutoPresetDraft) -> None:
        del draft
        raise OSError("synthetic write failure")

    monkeypatch.setattr(service, "save_preset", fail_save)
    panel.handle_key("space")

    assert panel._output_products == before
    assert panel._feedback is not None


def test_reentering_the_same_address_does_not_write_environment(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    address: str = "https://gateway.example.invalid/v1"
    service.environment = Settings.model_construct(openai_compatible_base_url=address)
    _activate(panel, "category:connections")
    _activate(panel, "connection:openai-compatible")
    _activate(panel, "connection-address")
    panel.handle_key(f"paste:{address}")

    panel.handle_key("enter")

    assert service.environment_saves == []


def test_free_text_row_opens_with_right_and_returns_with_left(panel: SettingsController) -> None:
    _activate(panel, "category:general")
    panel._selected = next(
        index for index, item in enumerate(panel._items) if item.key == "setting:audio_language_priority"
    )
    panel.handle_key("right")
    assert panel._editor is not None
    panel.handle_key("escape")

    panel.handle_key("left")

    assert panel._category is None


@pytest.mark.parametrize("text", ["漢" * 100, "a\u0301" * 100])
def test_wide_or_combining_input_fits_the_terminal_with_a_visible_cursor(
    panel: SettingsController,
    text: str,
) -> None:
    _activate(panel, "category:tts")
    _activate(panel, "setting:elevenbytes_custom_voices")
    panel.handle_key("enter")
    panel.handle_key(f"paste:alias | {text} | id")
    for key in ("left", "home", "end"):
        panel.handle_key(key)
        frame: str = panel.render(60, 20).plain
        assert max(cell_len(line) for line in frame.splitlines()) <= 60
        assert any(span.style == "reverse" for span in panel.render(60, 20).spans)


def test_repeated_interrupt_can_discard_an_unsaved_edit_after_a_write_failure(
    panel: SettingsController,
    service: FakeSettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _open_field(panel, "translation", "translation_batch_size")
    panel.handle_key("text:60")

    def fail_save(setting_id: str, value: SettingValue) -> UserSettings:
        del setting_id, value
        raise OSError("synthetic write failure")

    monkeypatch.setattr(service, "update_setting", fail_save)
    assert panel.handle_key("interrupt") is SettingsResult.STAY
    assert panel._feedback is not None
    assert "Ctrl+C" in panel.render(40, 12).plain
    assert panel._pending is not None

    assert panel.handle_key("interrupt") is SettingsResult.BACK_HOME

    assert panel._pending is None
    assert panel._editor is None
    assert service.settings.translation_batch_size == 42


def test_another_key_disarms_the_unsaved_edit_discard(
    panel: SettingsController,
    service: FakeSettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _select(panel, "translation", "translation_batch_size")
    panel.handle_key("right")

    def fail_save(setting_id: str, value: SettingValue) -> UserSettings:
        del setting_id, value
        raise OSError("synthetic write failure")

    monkeypatch.setattr(service, "update_setting", fail_save)
    panel.handle_key("interrupt")
    panel.handle_key("any")

    assert panel.handle_key("interrupt") is SettingsResult.STAY
    assert panel._pending is not None


def test_the_dialogue_font_row_shows_the_file_name_or_none(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    _activate(panel, "category:subtitles")
    empty: str = next(item.current for item in panel._items if item.key == "setting:dialogue_font_file")
    service.settings.dialogue_font_file = "C:/Fonts/ITC Officina Sans Std PL - Bold.ttf"
    panel.handle_key("escape")
    _activate(panel, "category:subtitles")

    chosen: str = next(item.current for item in panel._items if item.key == "setting:dialogue_font_file")

    assert (empty, chosen) == ("brak", "ITC Officina Sans Std PL - Bold.ttf")


def test_the_sign_speed_up_row_steps_in_percent_up_to_20_and_shows_only_when_signs_are_read(
    panel: SettingsController,
    service: FakeSettingsService,
) -> None:
    service.settings.sign_speed_up_percent = 15
    _activate(panel, "category:subtitles")
    keys: list[str] = [item.key for item in panel._items]
    panel._selected = keys.index("setting:sign_speed_up_percent")

    shown: list[str] = [panel._items[panel._selected].current]
    for _ in range(6):
        panel.handle_key("right")
        shown.append(panel._items[panel._selected].current)
    _idle(panel)
    service.settings.sign_narration = "off"
    panel.handle_key("escape")
    _activate(panel, "category:subtitles")

    assert keys.index("setting:sign_speed_up_percent") == keys.index("setting:sign_narration") + 1
    assert shown == ["15%", "16%", "17%", "18%", "19%", "20%", "20%"]
    assert service.settings.sign_speed_up_percent == 20
    assert "setting:sign_speed_up_percent" not in [item.key for item in panel._items]


def test_an_unusable_dialogue_font_keeps_the_editor_open_with_a_polish_reason(
    panel: SettingsController,
    service: FakeSettingsService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(setting_id: str, value: SettingValue) -> UserSettings:
        del setting_id, value
        msg = "Dialogue font file is unusable"
        raise ValueError(msg)

    monkeypatch.setattr(service, "update_setting", refuse)
    _open_field(panel, "subtitles", "dialogue_font_file")
    panel.handle_key("paste:C:/Fonts/marlett.ttf")

    panel.handle_key("enter")

    assert panel._editor is not None
    assert panel._feedback == _Feedback(
        "✗ Nie można użyć tej czcionki · potrzebny istniejący plik z polskimi literami", "error"
    )


def test_a_provider_with_keys_lists_them_by_number_without_their_values(
    panel: SettingsController, service: FakeSettingsService
) -> None:
    service.keys["gemini_api_keys"] = ["synthetic-private", "synthetic-business"]
    _activate(panel, "category:connections")
    _activate(panel, "connection:gemini")

    assert [(item.key, item.label, item.current) for item in panel._items] == [
        ("connection-key:1", "Klucz 1", "Usuń"),
        ("connection-key:2", "Klucz 2", "Usuń"),
        ("connection-secret", "Dodaj klucz", ""),
        ("back", panel._items[-1].label, ""),
    ]
    frame: str = panel.render(100, 30).plain
    assert "synthetic-private" not in frame
    assert "synthetic-business" not in frame


def test_adding_a_key_appends_it_and_lists_one_more_row(
    panel: SettingsController, service: FakeSettingsService
) -> None:
    service.keys["gemini_api_keys"] = ["synthetic-private"]
    _activate(panel, "category:connections")
    _activate(panel, "connection:gemini")
    _activate(panel, "connection-secret")
    panel.handle_key("paste:synthetic-business")
    panel.handle_key("enter")

    assert service.keys["gemini_api_keys"] == ["synthetic-private", "synthetic-business"]
    assert [item.label for item in panel._items[:3]] == ["Klucz 1", "Klucz 2", "Dodaj klucz"]


@pytest.mark.parametrize(("answer", "remaining"), [("no", ["a", "b"]), ("yes", ["a"])])
def test_removing_a_key_asks_first_and_removes_only_that_key(
    panel: SettingsController, service: FakeSettingsService, answer: str, remaining: list[str]
) -> None:
    service.keys["openai_api_keys"] = ["a", "b"]
    _activate(panel, "category:connections")
    _activate(panel, "connection:openai")
    _activate(panel, "connection-key:2")

    assert panel._editor is not None
    assert panel._editor.title == "USUNĄĆ KLUCZ 2 · OPENAI?"
    panel._editor.selected = next(index for index, option in enumerate(panel._editor.options) if option.value == answer)
    panel.handle_key("enter")

    assert service.keys["openai_api_keys"] == remaining


def test_connections_offer_the_key_mode_with_polish_choices(
    panel: SettingsController, service: FakeSettingsService
) -> None:
    _activate(panel, "category:connections")
    row = next(item for item in panel._items if item.key == "setting:api_key_mode")

    assert (row.label, row.current) == ("Kilka kluczy jednego dostawcy", "Pierwszy, następny po błędzie")
    _activate(panel, "setting:api_key_mode")
    assert panel._editor is not None
    assert [option.label for option in panel._editor.options] == ["Pierwszy, następny po błędzie", "Na zmianę"]
    panel.handle_key("down")
    panel.handle_key("enter")

    assert service.settings.api_key_mode == "rotate"
