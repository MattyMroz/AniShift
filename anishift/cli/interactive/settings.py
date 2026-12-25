"""Curated interactive settings built on the single terminal renderer."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Final

from rich.text import Text

from anishift.application import (
    ELEVENREADER_VOICES,
    AppService,
    AutoPreset,
    AutoPresetDraft,
    EnvironmentSettingStatus,
    ModelAvailability,
    ModelProbeResult,
    ProductKind,
    RecipePreferences,
    SessionRecord,
    SignInOutcome,
    SignOutOutcome,
    TranslationModelOption,
)
from anishift.cli.interactive.mal_list import MalAccount
from anishift.cli.interactive.menu import with_footer
from anishift.cli.interactive.pointer import POINTER, mark_inert, mark_row
from anishift.cli.interactive.settings_editors import format_voice_input, parse_setting_input, parse_voice_input
from anishift.cli.interactive.text_input import TextInput, is_edit_key
from anishift.cli.resident import ResidentSession
from anishift.config.field_access import (
    preset_setting_is_active,
    preset_with_value,
    read_preset_value,
    read_recipe_value,
    read_setting_value,
    setting_is_active,
)
from anishift.config.field_catalog import SettingScope, SettingSpec, SettingValue, SettingValueType
from anishift.config.model_catalog import ModelCatalog, ModelEntry
from anishift.config.presets import default_preset_file
from anishift.config.user_settings import CustomVoiceSetting, UserSettings
from anishift.errors import AniShiftError

__all__ = ["SettingsController", "SettingsResult"]

# ── Constants ─────────────────────────────────────────────────────────────────

_MENU_HINT: Final[str] = "Enter otwórz · Esc wróć"
"""Keyboard hint used by settings menus on a category, reset or back row."""

_SETTING_HINT: Final[str] = "Enter zmień · Esc wróć"
"""Keyboard hint used by settings menus on a setting row, whose arrows also step its value."""

_MULTI_HINT: Final[str] = "Enter zmień · Esc wróć"
"""Keyboard hint used by the output product selector."""

_MULTI_SELECT_HINT: Final[str] = "Space zmień · Esc wróć"
"""Keyboard hint used by multi-choice setting editors."""

_MARK_HINT: Final[str] = "Space zaznacz · Enter zaznacz i wróć · Esc wróć"
"""Keys of a list whose choice is stored as soon as it is marked."""

_SELECT_HINT: Final[str] = "Enter wybierz · Esc wróć"
"""Keyboard hint used by single-choice editors, where moving is not choosing."""

_SECRET_HINT: Final[str] = "Enter zatwierdź · Esc anuluj"  # noqa: S105 - keyboard hint, never a credential
"""Keyboard hint used by the secret editor, the only value not saved on its own."""

_INPUT_HINT: Final[str] = "Enter zatwierdź · Esc wróć"
"""Keyboard hint used by editors that persist what was typed on their own."""

_VOICE_HINT: Final[str] = "alias | nazwa | ID głosu · Enter zatwierdź · Esc wróć"
"""Keyboard hint used by the editor of a new custom voice, including its line format."""

_VOICE_EDIT_HINT: Final[str] = "alias | nazwa | ID głosu · Enter zatwierdź · pusta linia usuwa · Esc wróć"
"""Keyboard hint used by the editor of an existing custom voice, which an emptied line removes."""

_VOICES_SETTING_ID: Final[str] = "elevenbytes_custom_voices"
"""Setting holding the list of user-defined ElevenBytes voices."""

_VOICES_TITLE: Final[str] = "WŁASNE GŁOSY"
"""Heading shown above the custom voice list."""

_ADD_VOICE_KEY: Final[str] = "voice-add"
"""Stable action key opening an empty custom voice editor."""

_ADD_VOICE_LABEL: Final[str] = "Dodaj głos"
"""Label of the row that creates one custom voice."""

_SESSION_SECTION: Final[str] = "SESJA"
"""Section holding the ElevenReader session status and its sign-in action."""

_SESSION_KEY: Final[str] = "elevenreader-session"
"""Stable key of the read-only row showing the last ElevenReader session check."""

_SIGN_IN_KEY: Final[str] = "elevenreader-sign-in"
"""Stable action key opening a plain Chrome window on ElevenReader for the owner to sign in."""

_CLEANUP_KEY: Final[str] = "elevenreader-cleanup"
"""Stable key of the read-only row warning about account cleanup still owed."""

_CLEANUP_REPAIR: Final[str] = "posprząta następne nagranie"
"""Value of the account cleanup row naming what finishes the cleanup."""

_SIGN_OUT_KEY: Final[str] = "elevenreader-sign-out"
"""Stable action key asking to sign out of ElevenReader by deleting its cookies and site data."""


_STATUS_ROWS: Final[int] = 1
"""Rows every screen spends on its status line, spent whether it says anything or not."""

_RECIPE_DESCRIPTION_MIN_ROWS: Final[int] = 12
"""Minimum height keeping recipe help alongside the selected row, back action and key hints."""

_ZERO_MEANS_DEFAULT: Final[frozenset[str]] = frozenset({"translation_batch_size"})
"""Fields where zero is not a quantity but a request for the engine default."""

_FONT_FILE_SETTING: Final[str] = "dialogue_font_file"
"""Field holding the dialogue font path, shown by file name and checked by the service on save."""

_VALUE_SUFFIXES: Final[dict[str, str]] = {
    "tts_profile.postprocess_tempo": "×",
    "tts_profile.engine_options.speed": "×",
    "tts_profile.voice_mix_offset_db": " LU",
    "narrator_over_source_lu": " LU",
    "original_gain_db": " dB",
    "sign_speed_up_percent": "%",
}
"""Unit appended to a numeric setting value, keyed by setting id."""

_BACK_KEY: Final[str] = "back"
"""Stable action key returning to the parent menu."""

_RESET_KEY: Final[str] = "reset-settings"
"""Stable action key restoring non-secret panel preferences."""

_BACK_LABEL: Final[str] = "Cofnij"
"""Label of the row that collapses one level."""

_RESET_LABEL: Final[str] = "Przywróć domyślne"
"""Label of the row that restores the defaults of the screen it sits on."""

_RESET_SCOPE_PREFIX: Final[str] = "reset-scope:"
"""Action key prefix naming which screen a reset row restores."""

_VOICES_SCOPE: Final[str] = "voices"
"""Reset scope covering the user-defined voice list."""

_ROOT_SCOPE: Final[str] = "all"
"""Reset scope of the root row, covering everything any screen can restore."""

_ROOT_SCOPE_TITLE: Final[str] = "WSZYSTKO"
"""Heading naming the root reset scope in its confirmation."""

_ROOT_RESET_PARTIAL: Final[str] = "✗ Preferencje przywrócone; recepty: błąd · Enter ponawia"
"""Status shown when the root reset restored preferences but a recipe write failed."""

_WHEEL_ROWS: Final[int] = 3
"""Rows one wheel notch moves the view."""

_SAVE_DELAY_SECONDS: Final[float] = 0.4
"""Idle time that coalesces a run of arrow presses into one saved transaction."""

_EDITOR_DEFERRING_KEYS: Final[frozenset[str]] = frozenset(
    {"up", "down", "pageup", "pagedown", "home", "end", "space", "backspace"},
)
"""Editor keys that build the value further, so they postpone its save."""

_COARSE_INTEGER_SPAN: Final[int] = 1000
"""Range above which whole numbers step by hundreds instead of by one."""

_FINE_FLOAT_SPAN: Final[float] = 2.0
"""Range up to which fractional values step by hundredths."""

_MEDIUM_FLOAT_SPAN: Final[float] = 20.0
"""Range up to which fractional values step by halves."""

_FINE_FLOAT_STEP: Final[float] = 0.05
"""Step used by probabilities, temperatures and other narrow fractions."""

_COARSE_FLOAT_STEP: Final[float] = 0.5
"""Step used by tempo multipliers and loudness levels."""

_COARSE_INTEGER_STEP: Final[int] = 100
"""Step used by token limits and other wide whole-number ranges."""

_ROOT_ITEMS: Final[tuple[tuple[str, str], ...]] = (
    ("Ogólne", "category:general"),
    ("Napisy", "category:subtitles"),
    ("Tłumaczenie", "category:translation"),
    ("Lektor", "category:tts"),
    ("Wynik", "category:output"),
    ("Auto", "category:auto"),
    ("Pobieranie", "category:download"),
    ("Połączenia", "category:connections"),
    (_RESET_LABEL, _RESET_KEY),
    (_BACK_LABEL, _BACK_KEY),
)
"""Settings root entries in product-defined order."""

type _SettingField = tuple[str, str, str]
"""Setting ID, Polish label, and visible menu section."""

_GENERAL_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("processing_order_policy", "Kolejność przetwarzania", "PRZETWARZANIE"),
    ("audio_language_priority", "Priorytet języków audio", "JĘZYKI"),
    ("subtitle_language_priority", "Priorytet języków napisów", "JĘZYKI"),
    ("composition_quality_preset", "Jakość obrazu", "WYNIK"),
    ("show_covers", "Okładki", "PANEL"),
)
"""General persisted preferences exposed by the product."""

_SUBTITLE_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("dialogue_font_file", "Plik czcionki dialogów", "CZCIONKA"),
    ("sign_narration", "Lektor a napisy ekranowe", "LEKTOR"),
    ("sign_speed_up_percent", "Najwyższe przyspieszenie napisów", "LEKTOR"),
)
"""Persisted subtitle layout fields exposed by the product."""

_DOWNLOAD_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("source_tsukihime", "TsukiHime", "ŹRÓDŁA WYDAŃ"),
    ("source_torrentio", "Torrentio", "ŹRÓDŁA WYDAŃ"),
    ("source_nyaa", "Nyaa", "ŹRÓDŁA WYDAŃ"),
    ("source_knaben", "Knaben", "ŹRÓDŁA WYDAŃ"),
    ("source_nekobt", "nekoBT", "ŹRÓDŁA WYDAŃ"),
    ("subscription_polish_wait_h", "Czekanie na polskie napisy (h)", "SUBSKRYPCJE"),
)
"""Release source switches and subtitle waiting time exposed by the product."""

_TRANSLATION_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("translation_engine", "Silnik tłumaczenia", "PODSTAWOWE"),
    ("translation_chunk_chars", "Znaków na fragment TXT", "WYDAJNOŚĆ"),
    ("translation_batch_size", "Linii na zapytanie", "WYDAJNOŚĆ"),
    ("translation_concurrency", "Plików jednocześnie (Google/DeepL)", "WYDAJNOŚĆ"),
    ("llm_max_concurrency", "Plików jednocześnie (LLM)", "WYDAJNOŚĆ"),
    ("translation_max_retries", "Ponowień po błędzie tłumaczenia", "WYDAJNOŚĆ"),
    ("llm_temperature", "Temperatura", "MODEL LLM"),
    ("llm_top_p", "Top-p", "MODEL LLM"),
    ("llm_max_output_tokens", "Limit tokenów odpowiedzi", "MODEL LLM"),
    ("llm_translation_style", "Styl", "PROMPT"),
)
"""Persisted translation fields exposed by the product."""

_TRANSLATION_MODEL_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("llm_provider", "Model tłumaczenia", "PODSTAWOWE"),
    ("llm_provider_model_id", "Model tłumaczenia", "PODSTAWOWE"),
)
"""Provider and model behind the single model row, restored with their screen."""

_TTS_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("tts_engine", "Silnik", "PODSTAWOWE"),
    ("tts_provider_model_id", "Model / endpoint", "PODSTAWOWE"),
    ("tts_voice_id", "Głos", "PODSTAWOWE"),
    ("elevenbytes_custom_voices", "Własne głosy", "PODSTAWOWE"),
    ("tts_profile.concurrency", "Syntez jednocześnie", "WYDAJNOŚĆ"),
    ("tts_max_retries", "Ponowień po błędzie syntezy głosu", "WYDAJNOŚĆ"),
    ("elevenbytes_vpn_enabled", "VPN ElevenBytes", "WYDAJNOŚĆ"),
    ("tts_profile.postprocess_tempo", "Tempo końcowe", "GŁOS"),
    ("tts_profile.voice_mix_offset_db", "Korekta głośności głosu", "GŁOS"),
    ("tts_profile.native_rate", "Tempo natywne", "GŁOS"),
    ("tts_profile.native_volume", "Głośność natywna", "GŁOS"),
    ("tts_profile.native_pitch", "Wysokość głosu", "GŁOS"),
    ("tts_profile.engine_options.stability", "Stabilność", "GŁOS"),
    ("tts_profile.engine_options.similarity_boost", "Podobieństwo", "GŁOS"),
    ("tts_profile.engine_options.style", "Ekspresja", "GŁOS"),
    ("tts_profile.engine_options.use_speaker_boost", "Wzmocnienie mówcy", "GŁOS"),
    ("tts_profile.engine_options.speed", "Prędkość natywna", "GŁOS"),
    ("tts_profile.engine_options.output_format", "Format natywny", "DŹWIĘK"),
    ("tts_output_profile", "Kodek lektora", "DŹWIĘK"),
    ("tts_output_bitrate", "Bitrate lektora", "DŹWIĘK"),
    ("narrator_over_source_lu", "Głośność lektora", "DŹWIĘK"),
    ("original_gain_db", "Głośność oryginału", "DŹWIĘK"),
)
"""Persisted narration fields exposed by the product."""

_CONNECTION_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("api_key_mode", "Kilka kluczy jednego dostawcy", "KLUCZE API"),
)
"""Persisted connection preferences shown below the provider list."""

_AUTO_FIELDS: Final[tuple[_SettingField, ...]] = (
    ("requested_products", "Produkty wideo", "WYNIK"),
    ("subtitle_source_policy", "Źródło napisów", "ŹRÓDŁO NAPISÓW"),
    ("source_subtitle_language", "Język źródła", "ŹRÓDŁO NAPISÓW"),
    ("translation_action", "Tłumaczenie", "TŁUMACZENIE I FORMAT"),
    ("subtitle_output_format", "Format napisów", "TŁUMACZENIE I FORMAT"),
    ("mkv_tracks", "Ścieżki MKV", "KONTENERY"),
    ("mp4_audio_source", "Dźwięk MP4", "KONTENERY"),
    ("burn_subtitle_product", "Napisy wypalone w MP4", "KONTENERY"),
)
"""Policies of the default automatic preset, beside the products it requests."""

_RECIPE_FIELDS: Final[dict[str, tuple[_SettingField, ...]]] = {
    "video": _AUTO_FIELDS,
    "translate": (
        ("translate.text_result", "Wynik TXT", "TEKST I NAPISY"),
        ("translate.translation_action", "Tłumaczenie", "TEKST I NAPISY"),
    ),
    "audiobook": (
        ("audiobook.translation_action", "Tłumaczenie", "SAMODZIELNE AUDIO"),
        ("audiobook.timeline", "Czytanie SRT", "SAMODZIELNE AUDIO"),
    ),
}
"""Editable deltas of the three base recipes."""

_RECIPE_LABELS: Final[dict[str, str]] = {"video": "Wideo", "translate": "Tłumaczenie", "audiobook": "Audiobook"}
"""Names of the three base recipe screens."""

_RECIPE_DESCRIPTIONS: Final[dict[str, str]] = {
    "video": "subs: wideo + obowiązkowe napisy obok",
    "translate": "TXT/SRT/ASS/SSA → bez głosu",
    "audiobook": "cover: audiobook + obraz → MP4",
}
"""Short role descriptions explaining inherited folder behavior."""


_FIELDS_COVERED_ELSEWHERE: Final[dict[str, str]] = {
    "llm_provider": "chosen atomically together with the model",
    "llm_provider_model_id": "chosen atomically together with the provider",
    "mal_client_id": "edited on the MyAnimeList screen of the connections category",
    "openai_compatible_base_url": "edited inside the connections category",
    "palantir_enrollment_base_url": "edited inside the connections category",
    "palantir_fallback_enrollment_base_url": "edited inside the connections category",
    "primary_model_alias": "deliberately hidden from the product surface",
    "mal_anime_columns": "chosen with W on the table itself",
    "mal_manga_columns": "chosen with W on the table itself",
    "season_columns": "chosen with W on the table itself",
}
"""Editable fields intentionally absent from the section layout, with the reason."""

_KNOWN_LAYOUT_GAPS: Final[dict[str, str]] = {}

"""Editable fields still unreachable, tracked so the shortfall stays counted."""

_PRODUCTS: Final[tuple[tuple[ProductKind, str], ...]] = (
    (ProductKind.FULL_PL, "Polskie napisy"),
    (ProductKind.NARRATION_AUDIO, "Polski lektor"),
    (ProductKind.MKV, "MKV"),
    (ProductKind.MP4, "MP4"),
    (ProductKind.SOURCE_SUBTITLES, "Napisy źródłowe"),
    (ProductKind.SPOKEN_PL, "Polskie dialogi"),
    (ProductKind.DISPLAYED_PL, "Polskie napisy ekranowe"),
)
"""Public output products and their labels."""

_CHOICE_LABELS: Final[dict[tuple[str, str], str]] = {
    **{("requested_products", product.value): label for product, label in _PRODUCTS},
    ("processing_order_policy", "ready_first"): "Najpierw gotowe",
    ("processing_order_policy", "strict_natural"): "Ścisła kolejność plików",
    ("sign_narration", "off"): "Nie czyta",
    ("sign_narration", "smart"): "Czyta inteligentnie",
    ("sign_narration", "always"): "Czyta zawsze",
    ("api_key_mode", "failover"): "Pierwszy, następny po błędzie",
    ("api_key_mode", "rotate"): "Na zmianę",
    ("composition_quality_preset", "high"): "Wysoka",
    ("composition_quality_preset", "balanced"): "Zrównoważona",
    ("composition_quality_preset", "compact"): "Kompaktowa",
    ("subtitle_source_policy", "auto"): "Automatycznie",
    ("subtitle_source_policy", "sidecar"): "Plik obok źródła",
    ("subtitle_source_policy", "embedded"): "Osadzone w MKV",
    ("subtitle_source_policy", "none"): "Bez napisów",
    ("translation_action", "auto"): "Automatycznie · tłumaczy, gdy źródło nie jest polskie",
    ("translation_action", "translate"): "Zawsze tłumacz · także polskie źródło",
    ("translation_action", "do_not_translate"): "Nie tłumacz · produkty PL wymagają polskiego źródła",
    ("subtitle_output_format", "preserve"): "Jak źródło",
    ("subtitle_output_format", "ass"): "ASS",
    ("subtitle_output_format", "srt"): "SRT",
    ("burn_subtitle_product", "none"): "Brak",
    ("burn_subtitle_product", "source"): "Napisy źródłowe",
    ("burn_subtitle_product", "full_pl"): "Polskie napisy",
    ("burn_subtitle_product", "displayed_pl"): "Polskie napisy ekranowe",
    ("mkv_tracks", "source_subtitles"): "Napisy źródłowe",
    ("mkv_tracks", "full_pl_subtitles"): "Polskie napisy",
    ("mkv_tracks", "displayed_pl_subtitles"): "Polskie napisy ekranowe",
    ("mkv_tracks", "narration_audio"): "Polski lektor",
    ("mp4_audio_source", "auto"): "Automatycznie",
    ("mp4_audio_source", "original"): "Oryginalne audio",
    ("mp4_audio_source", "narration"): "Polski lektor",
    **{("tts_voice_id", alias): voice.label for alias, voice in ELEVENREADER_VOICES.items()},
    ("tts_voice_id", "pl-PL-MarekNeural"): "Marek",
    ("tts_voice_id", "pl-PL-ZofiaNeural"): "Zofia",
    ("tts_output_profile", "aac"): "AAC",
    ("tts_output_profile", "eac3"): "EAC3",
    ("tts_output_profile", "flac"): "FLAC",
    ("tts_output_profile", "mp3"): "MP3",
    ("tts_output_profile", "opus"): "Opus",
    ("tts_output_profile", "wav"): "WAV",
}
"""Polish labels of choice values whose catalog identifiers would read poorly."""

_ENGINE_LABELS: Final[dict[str, str]] = {
    "anthropic": "Anthropic",
    "deepseek": "DeepSeek",
    "deepl": "DeepL",
    "edge": "Microsoft Edge",
    "elevenbytes": "ElevenBytes",
    "elevenlabs": "ElevenLabs",
    "elevenreader": "ElevenReader",
    "gemini": "Gemini",
    "google": "Google",
    "llm": "LLM",
    "openai": "OpenAI",
    "openai_compatible": "OpenAI-compatible",
    "openrouter": "OpenRouter",
    "palantir": "Palantir Foundry",
    "sapi": "Windows SAPI",
}
"""Readable labels for engine IDs exposed by the curated menus."""


class SettingsResult(StrEnum):
    """Signal whether the settings controller remains active."""

    STAY = "stay"
    BACK_HOME = "back_home"


class _Category(StrEnum):
    GENERAL = "general"
    SUBTITLES = "subtitles"
    TRANSLATION = "translation"
    TTS = "tts"
    OUTPUT = "output"
    AUTO = "auto"
    DOWNLOAD = "download"
    CONNECTIONS = "connections"


_SCOPE_FIELDS: Final[dict[str, tuple[_SettingField, ...]]] = {
    _Category.GENERAL.value: _GENERAL_FIELDS,
    _Category.DOWNLOAD.value: _DOWNLOAD_FIELDS,
    _Category.SUBTITLES.value: _SUBTITLE_FIELDS,
    # The model goes before `translation_engine` on purpose: both its fields depend on
    # the `llm` engine, so restoring the engine first would make the reset skip them.
    _Category.TRANSLATION.value: _TRANSLATION_MODEL_FIELDS + _TRANSLATION_FIELDS,
    _Category.TTS.value: _TTS_FIELDS,
}
"""Fields each reset row restores, keyed by the screen it sits on."""


class _EditorKind(StrEnum):
    SELECT = "select"
    MULTI_SELECT = "multi_select"
    TEXT = "text"
    PASSWORD = "password"  # noqa: S105 - editor kind, never a credential
    VOICE = "voice"
    CONFIRM = "confirm"


class _EditorAction(StrEnum):
    UPDATE_SETTING = "update_setting"
    UPDATE_PRESET = "update_preset"
    UPDATE_RECIPE = "update_recipe"
    UPDATE_VOICE = "update_voice"
    SELECT_MODEL = "select_model"
    SELECT_MODEL_PROVIDER = "select_model_provider"
    SELECT_CUSTOM_MODEL = "select_custom_model"
    UPDATE_SECRET = "update_secret"  # noqa: S105 - operation name, never a credential
    UPDATE_ENVIRONMENT = "update_environment"
    UPDATE_CLIENT_ID = "update_client_id"
    REMOVE_SECRET = "remove_secret"  # noqa: S105 - operation name, never a credential
    ADD_KEY = "add_key"
    REMOVE_KEY = "remove_key"
    RESET_SCOPE = "reset_scope"
    SIGN_OUT = "sign_out"


class _PartialResetError(OSError):
    """The root reset restored preferences but did not finish restoring recipes."""


@dataclass(frozen=True, slots=True)
class _MenuItem:
    key: str
    label: str
    current: str = ""
    section: str = ""


@dataclass(frozen=True, slots=True)
class _Option:
    value: str
    label: str
    group: str = ""
    provider_id: str = ""


@dataclass(frozen=True, slots=True)
class _Connection:
    key: str
    label: str
    secret_id: str
    address_id: str = ""
    can_probe: bool = False
    key_list: bool = False


@dataclass(slots=True)
class _Editor:
    title: str
    kind: _EditorKind
    action: _EditorAction
    setting_id: str
    options: tuple[_Option, ...] = ()
    selected: int = 0
    offset: int = 0
    visible_count: int = 0
    current_value: str = ""
    input: TextInput = field(default_factory=lambda: TextInput(pristine=True))
    provider_id: str = ""
    selected_values: set[str] = field(default_factory=set)
    key_index: int = 0

    @property
    def buffer(self) -> str:
        return self.input.text

    @buffer.setter
    def buffer(self, value: str) -> None:
        self.input.reset(value)


@dataclass(slots=True)
class _PendingEdit:
    setting_id: str
    value: SettingValue
    deadline: float
    action: _EditorAction = _EditorAction.UPDATE_SETTING


@dataclass(frozen=True, slots=True)
class _CatalogSnapshot:
    settings: UserSettings
    specs: dict[str, SettingSpec]


@dataclass(frozen=True, slots=True)
class _Feedback:
    text: str
    style: str


_CONNECTIONS: Final[tuple[_Connection, ...]] = (
    _Connection("palantir", "Palantir Foundry", "palantir_token", "palantir_enrollment_base_url", True),
    _Connection(
        "palantir-secondary",
        "Palantir Foundry · konto 2",
        "palantir_secondary_token",
        "palantir_fallback_enrollment_base_url",
    ),
    _Connection("gemini", "Gemini", "gemini_api_keys", key_list=True),
    _Connection("openai", "OpenAI", "openai_api_keys", key_list=True),
    _Connection("anthropic", "Anthropic", "anthropic_api_keys", key_list=True),
    _Connection("deepseek", "DeepSeek", "deepseek_api_keys", key_list=True),
    _Connection("openrouter", "OpenRouter", "openrouter_api_keys", key_list=True),
    _Connection(
        "openai-compatible",
        "OpenAI-compatible",
        "openai_compatible_api_keys",
        "openai_compatible_base_url",
        key_list=True,
    ),
    _Connection("deepl", "DeepL", "deepl_api_key"),
    _Connection("elevenlabs", "ElevenLabs", "elevenlabs_api_key"),
)
"""Environment-backed connections that already exist in the backend."""

_MAL_KEY: Final[str] = "mal-account"
"""Menu key of the MyAnimeList sign-in."""

_CLIENT_ID_SETTING: Final[str] = "mal_client_id"
"""Setting with the owner's MyAnimeList application."""

_CLIENT_ID_HINT: Final[str] = "Prawy przycisk wkleja · Enter zapisz · Esc anuluj"
"""Keys of the Client ID field, which stores nothing before Enter."""

_PROFILE_BUSY: Final[_Feedback] = _Feedback(
    "✗ Profil przeglądarki jest w użyciu — zamknij okno ElevenReadera albo poczekaj na koniec nagrywania", "error"
)
"""Status shown when another browser uses the ElevenReader profile, for sign-in and sign-out alike."""

_NO_CHROME: Final[_Feedback] = _Feedback("✗ Nie znaleziono Google Chrome", "error")
"""Status shown when Google Chrome is missing, for sign-in and sign-out alike."""

_SIGN_IN_LABEL: Final[str] = "Zaloguj (otwórz okno Chrome)"
"""Label of the sign-in row, also named by the status after sign-out."""

_SIGN_IN_FEEDBACK: Final[dict[SignInOutcome, _Feedback]] = {
    SignInOutcome.OPENED: _Feedback("Otwarto okno ElevenReadera · zaloguj się i zamknij okno", "success"),
    SignInOutcome.BUSY: _PROFILE_BUSY,
    SignInOutcome.NO_CHROME: _NO_CHROME,
    SignInOutcome.FAILED: _Feedback("✗ Nie udało się otworzyć okna Chrome", "error"),
}
"""Status shown after the sign-in window was opened or refused, for every outcome."""

_SIGN_OUT_FEEDBACK: Final[dict[SignOutOutcome, _Feedback]] = {
    SignOutOutcome.SIGNED_OUT: _Feedback(f"✓ Wylogowano · teraz {_SIGN_IN_LABEL}", "success"),
    SignOutOutcome.BUSY: _PROFILE_BUSY,
    SignOutOutcome.NO_CHROME: _NO_CHROME,
    SignOutOutcome.FAILED: _Feedback("✗ Nie udało się usunąć ciasteczek ElevenReadera", "error"),
}
"""Status shown after the ElevenReader sign-out, for every outcome."""


class SettingsController:
    """Own local navigation while preferences and recipes are persisted by their existing owners."""

    def __init__(
        self, service: AppService, invalidate: Callable[[], None], *, resident: ResidentSession | None = None
    ) -> None:
        self._service: AppService = service
        self._resident: ResidentSession | None = resident
        self._recipe: str | None = None
        self._recipes: RecipePreferences = RecipePreferences()
        self._owner_reload_pending: bool = False
        self._invalidate: Callable[[], None] = invalidate
        self._category: _Category | None = None
        self._connection: _Connection | None = None
        self._voices_open: bool = False
        self._mal_open: bool = False
        self._mal: MalAccount | None = None
        if resident is not None:
            self._mal = MalAccount(
                resident, self._mal_changed, has_client_id=lambda: bool(service.current_settings().mal_client_id)
            )
        self._items: tuple[_MenuItem, ...] = ()
        self._selected: int = 0
        self._offset: int = 0
        self._visible_count: int = 0
        self._pending: _PendingEdit | None = None
        self._discard_armed: bool = False
        self._follow_cursor: bool = True
        self._editor: _Editor | None = None
        self._output_products: set[ProductKind] = set()
        self._preset: AutoPreset | None = None
        self._model_label_cache: tuple[str, str] | None = None
        self._feedback: _Feedback | None = None
        self._busy: bool = False
        self._generation: int = 0
        self._lock: threading.Lock = threading.Lock()
        self._refresh_menu()

    def handle_key(self, key: str) -> SettingsResult:  # noqa: PLR0911 - one answer for each mode
        """Apply one normalized terminal key without performing render-time I/O."""
        if key == "interrupt" and self._editor is not None and self._editor.input.selected:
            key = "copy"
        if self._discard_armed and key == "interrupt":
            self._pending = None
            self._editor = None
            self._discard_armed = False
            return SettingsResult.BACK_HOME
        self._discard_armed = False
        if not self._defers_save(key) and not self._commit_pending():
            if key == "interrupt":
                self._discard_armed = True
                self._feedback = _Feedback(
                    "Zapisano. Ctrl+C ponownie: wróć bez przeładowania"
                    if self._pending is None and self._owner_reload_pending
                    else "Nie zapisano zmiany. Ctrl+C ponownie: porzuć i wróć; inny klawisz: zostań",
                    "warning",
                )
            return SettingsResult.STAY
        if self._busy:
            return self._handle_busy_key(key)
        if self._mal is not None and self._mal.signing_in and key in {"escape", "interrupt"}:
            self._mal.cancel()
            return SettingsResult.STAY
        if self._editor is not None:
            self._handle_editor_key(key)
        elif key in {"escape", "interrupt", "backspace"}:
            return self._go_back()
        elif self._category is _Category.OUTPUT:
            self._handle_output_key(key)
        else:
            return self._handle_menu_key(key)
        return SettingsResult.STAY

    def scroll(self, direction: int) -> None:
        """Move the view by one wheel notch without moving the selection."""
        if self._editor is not None:
            if self._editor.options:
                self._editor.selected = min(
                    max(self._editor.selected + direction * _WHEEL_ROWS, 0), len(self._editor.options) - 1
                )
            return
        length: int = self._scrollable_length()
        if not length:
            return
        self._follow_cursor = False
        self._offset = min(max(self._offset + direction * _WHEEL_ROWS, 0), max(length - 1, 0))

    @property
    def open_field(self) -> TextInput | None:
        """Return the field of the open editor, or None while it offers choices or works."""
        choices: set[_EditorKind] = {_EditorKind.SELECT, _EditorKind.MULTI_SELECT, _EditorKind.CONFIRM}
        if self._editor is None or self._busy or self._editor.kind in choices:
            return None
        return self._editor.input

    def place(self, index: int, anchor: int | None = None) -> None:
        """Put the text cursor of the open editor before a clicked character, selecting from ``anchor``."""
        self._discard_armed = False
        if self._editor is not None and not self._busy:
            self._editor.input.place(index, anchor)

    def select(self, index: int) -> bool:
        """Point at a clicked row, marking a clicked option or product, and report whether the cursor stands there."""
        self._discard_armed = False
        if self._busy:
            return False
        editor: _Editor | None = self._editor
        if editor is not None:
            if 0 <= index < len(editor.options):
                editor.selected = index
                self._mark_option(editor)
            return editor.selected == index
        output: bool = self._category is _Category.OUTPUT
        if output and 0 <= index < len(_PRODUCTS):
            stored: bool = self._commit_pending()
            if stored:
                self._selected = index
                self._toggle_output_product(index)
            return stored
        if not 0 <= index < (len(_PRODUCTS) + 2 if output else len(self._items)) or index == self._selected:
            return index == self._selected
        key: str = "" if output else self._items[index].key
        if not self._commit_pending():
            return False
        if output:
            self._selected = index
        else:
            self._selected = next((row for row, item in enumerate(self._items) if item.key == key), self._selected)
        self._feedback = None
        return self._selected == index

    def view_key(self) -> tuple[object, ...]:
        """Identify the painted screen, so a selection never outlives it."""
        return (
            self._category,
            self._connection,
            self._voices_open,
            self._mal_open,
            self._recipe,
            self._editor is not None,
        )

    def _scrollable_length(self) -> int:
        if self._category is _Category.OUTPUT:
            return len(_PRODUCTS) + 1
        if self._items and self._items[-1].key == _BACK_KEY:
            return len(self._items) - 1
        return len(self._items)

    def _defers_save(self, key: str) -> bool:
        if (
            self._editor is not None
            and self._editor.kind not in {_EditorKind.SELECT, _EditorKind.MULTI_SELECT, _EditorKind.CONFIRM}
            and is_edit_key(key)
        ):
            return True
        if key in {"left", "right"}:
            if self._editor is not None:
                return self._editor.kind not in {_EditorKind.SELECT, _EditorKind.MULTI_SELECT, _EditorKind.CONFIRM}
            return bool(self._items and self._items[self._selected].key.startswith("setting:"))
        if self._editor is None:
            return False
        return key in _EDITOR_DEFERRING_KEYS or key == "delete" or key.startswith(("text:", "paste:"))

    def close(self) -> None:
        """Persist a delayed edit at once, whatever reason is closing the panel."""
        self._commit_pending()

    def flush_pending(self) -> None:
        """Persist a delayed edit once the user has stopped pressing arrows."""
        pending: _PendingEdit | None = self._pending
        if pending is None or time.monotonic() < pending.deadline:
            return
        self._commit_pending()
        self._invalidate()

    def _commit_pending(self) -> bool:
        pending: _PendingEdit | None = self._pending
        if pending is None:
            return not self._owner_reload_pending or self._reload_owner_settings()
        if self._already_stored(pending) and not self._owner_reload_pending:
            # Landing back on the stored value is not an edit, so it must neither
            # write a transaction nor claim that anything was saved.
            self._pending = None
            return True
        try:
            if not self._already_stored(pending):
                self._persist_pending(pending)
        except AniShiftError, OSError:
            self._feedback = _Feedback("✗ Nie udało się zapisać ustawienia", "error")
        except TypeError, ValueError:
            self._feedback = _Feedback(self._validation_message(pending.setting_id), "error")
        else:
            self._pending = None
            self._refresh_menu()
            return self._reload_owner_settings()
        # A failed edit remains recoverable, but only a deliberate key press retries it.
        pending.deadline = math.inf
        self._refresh_menu()
        return False

    def _already_stored(self, pending: _PendingEdit) -> bool:
        if pending.action is _EditorAction.UPDATE_ENVIRONMENT:
            current: object = getattr(self._service.current_settings(), pending.setting_id)
            return current == pending.value
        if pending.action not in {
            _EditorAction.UPDATE_SETTING,
            _EditorAction.UPDATE_PRESET,
            _EditorAction.UPDATE_RECIPE,
        }:
            return False
        try:
            snapshot: _CatalogSnapshot = self._catalog_snapshot()
            spec: SettingSpec | None = snapshot.specs.get(pending.setting_id)
            return spec is not None and self._stored_value(snapshot, spec) == pending.value
        except AniShiftError, OSError:
            return False

    def _persist_pending(self, pending: _PendingEdit) -> None:
        self._persist(pending.action, pending.setting_id, pending.value)

    def _persist(self, action: _EditorAction, setting_id: str, value: SettingValue) -> None:
        if action is _EditorAction.UPDATE_RECIPE:
            self._recipes = self._recipe_session().update_recipe(setting_id, str(value))
            return
        if action is _EditorAction.UPDATE_ENVIRONMENT:
            self._service.update_environment_setting(setting_id, str(value))
            return
        if action is _EditorAction.UPDATE_PRESET:
            self._save_preset_field(setting_id, value)
            return
        self._service.update_setting(setting_id, value)

    def _schedule(self, pending: _PendingEdit) -> None:
        self._pending = pending
        self._feedback = None

    def _schedule_typed_save(self, editor: _Editor) -> None:
        self._feedback = None
        if editor.kind is _EditorKind.PASSWORD or editor.action in {
            _EditorAction.UPDATE_VOICE,
            _EditorAction.UPDATE_CLIENT_ID,
            _EditorAction.SELECT_CUSTOM_MODEL,
        }:
            # A half-typed secret or Client ID must never reach .env, and half a voice line is not
            # a voice, so they stay explicit while every other value saves itself.
            return
        self._schedule_editor_save(editor)

    def _schedule_editor_save(self, editor: _Editor) -> None:
        raw_value: str = self._editor_raw_value(editor)
        try:
            spec: SettingSpec = _required_spec(self._catalog_snapshot().specs, editor.setting_id)
            value: SettingValue = parse_setting_input(spec, raw_value)
        except AniShiftError, OSError, TypeError, ValueError:
            # An incomplete value is normal while typing; only the deadline decides
            # when a value is worth persisting, so the row keeps its stored value.
            self._pending = None
            return
        self._schedule(_PendingEdit(editor.setting_id, value, time.monotonic() + _SAVE_DELAY_SECONDS, editor.action))

    def _adjust_selected(self, direction: int) -> bool:
        if not self._items:
            return False
        key: str = self._items[self._selected].key
        if not key.startswith("setting:"):
            return False
        setting_id: str = key.removeprefix("setting:")
        try:
            snapshot: _CatalogSnapshot = self._catalog_snapshot()
        except AniShiftError, OSError:
            return True
        spec: SettingSpec | None = snapshot.specs.get(setting_id)
        if spec is None or spec.value_type in {
            SettingValueType.STRING_LIST,
            SettingValueType.STRING_SET,
            SettingValueType.OBJECT_LIST,
        }:
            return False
        current: SettingValue = self._effective_value(snapshot, spec)
        stepped: tuple[SettingValue] | None = _stepped_value(spec, current, direction)
        if stepped is None:
            return bool(spec.allowed_values) or spec.value_type not in {
                SettingValueType.STRING,
                SettingValueType.OPTIONAL_STRING,
            }
        deadline: float = time.monotonic() + _SAVE_DELAY_SECONDS
        self._pending = _PendingEdit(setting_id, stepped[0], deadline, _value_action(spec))
        self._feedback = None
        # The row carries a formatted value built with the list, so without this the
        # stepped number would appear only once the delayed save rebuilt the menu.
        self._refresh_menu()
        return True

    def _effective_value(self, snapshot: _CatalogSnapshot, spec: SettingSpec) -> SettingValue:
        pending: _PendingEdit | None = self._pending
        if pending is not None and pending.setting_id == spec.setting_id:
            return pending.value
        return self._stored_value(snapshot, spec)

    def _stored_value(self, snapshot: _CatalogSnapshot, spec: SettingSpec) -> SettingValue:
        if spec.scope is SettingScope.RECIPE:
            return read_recipe_value(self._recipes, spec)
        if spec.scope is SettingScope.AUTO_PRESET:
            return read_preset_value(self._current_preset(), spec)
        return read_setting_value(snapshot.settings, spec)

    def _is_active(self, snapshot: _CatalogSnapshot, spec: SettingSpec) -> bool:
        if spec.scope is SettingScope.AUTO_PRESET:
            return preset_setting_is_active(spec, self._current_preset())
        return setting_is_active(spec, snapshot.settings)

    def render(self, columns: int, rows: int) -> Text:
        """Render the cached current menu or editor for one terminal geometry."""
        with self._lock:
            if self._editor is not None:
                return self._render_editor(columns, rows, self._editor)
            if self._category is _Category.OUTPUT:
                return self._render_output(columns, rows)
            return self._render_menu(columns, rows)

    def _handle_busy_key(self, key: str) -> SettingsResult:
        if key not in {"escape", "interrupt"}:
            return SettingsResult.STAY
        with self._lock:
            self._generation += 1
            self._busy = False
            self._feedback = _Feedback("Anulowano", "warning")
        return SettingsResult.STAY

    def _apply_navigation(self, key: str, length: int) -> bool:
        if key in {"up", "backtab"}:
            self._move(-1, length)
        elif key in {"down", "tab"}:
            self._move(1, length)
        elif key == "pageup":
            self._jump(self._selected - self._page_stride(), length)
        elif key == "pagedown":
            self._jump(self._selected + self._page_stride(), length)
        elif key == "home":
            self._jump(0, length)
        elif key == "end":
            self._jump(length - 1, length)
        else:
            return False
        return True

    def _handle_menu_key(self, key: str) -> SettingsResult:
        if self._apply_navigation(key, len(self._items)):
            return SettingsResult.STAY
        if key in {"left", "right"}:
            if self._adjust_selected(1 if key == "right" else -1):
                return SettingsResult.STAY
            if key == "left":
                return self._go_back()
        if key not in {"enter", "right"} or not self._items:
            return SettingsResult.STAY
        return self._activate(self._items[self._selected].key)

    def _handle_output_key(self, key: str) -> None:
        reset_index: int = len(_PRODUCTS)
        back_index: int = reset_index + 1
        row_count: int = back_index + 1
        if self._apply_navigation(key, row_count):
            return
        if key == "left":
            self._go_back()
            return
        if key in {"space", "enter"} and self._selected < len(_PRODUCTS):
            self._toggle_output_product(self._selected)
            return
        if key != "enter":
            return
        if self._selected == reset_index:
            self._open_scoped_reset(_Category.OUTPUT.value)
            return
        if self._selected == back_index:
            self._go_back()

    def _toggle_output_product(self, index: int) -> None:
        previous: set[ProductKind] = set(self._output_products)
        product: ProductKind = _PRODUCTS[index][0]
        if product not in self._output_products:
            self._output_products.add(product)
        elif len(self._output_products) > 1:
            self._output_products.remove(product)
        else:
            # The choice saves itself, so refusing the toggle is the only way to keep
            # the marks on screen equal to what is stored.
            self._feedback = _Feedback("✗ Wybierz co najmniej jeden wynik", "error")
            return
        self._feedback = None
        if not self._save_output():
            self._output_products = previous

    def _handle_editor_key(self, key: str) -> None:
        editor: _Editor | None = self._editor
        if editor is None:
            return
        if key in {"escape", "interrupt"}:
            self._editor = None
            self._feedback = None
            return
        if editor.kind in {_EditorKind.SELECT, _EditorKind.MULTI_SELECT, _EditorKind.CONFIRM}:
            self._handle_choice_editor(editor, key)
            return
        self._handle_text_key(editor, key)

    def _handle_text_key(self, editor: _Editor, key: str) -> None:
        if key.startswith("paste:"):
            key = key.rstrip("\r\n")
        if key.startswith(("text:", "paste:")):
            text: str = key.partition(":")[2]
            if text and not text.isprintable():
                self._feedback = _Feedback(
                    "\u2717 Wpisz jedn\u0105 lini\u0119 bez znak\u00f3w steruj\u0105cych", "error"
                )
                return
        previous: str = editor.input.text
        if editor.input.handle(key):
            if previous != editor.input.text:
                self._schedule_typed_save(editor)
        elif key == "enter":
            self._submit_editor(editor)

    def _handle_choice_editor(self, editor: _Editor, key: str) -> None:
        if key in {"left", "backspace"}:
            self._editor = None
            self._feedback = None
            return
        if _navigate_editor(editor, key):
            # Moving the cursor is not choosing: the bullet marks the stored value, so
            # walking the list must leave both the value and the file untouched.
            return
        if key == "space":
            self._mark_option(editor)
        elif key in {"enter", "right"} and editor.action is _EditorAction.SIGN_OUT:
            self._answer_sign_out(editor)
        elif key in {"enter", "right"}:
            self._submit_editor(editor)

    def _mark_option(self, editor: _Editor) -> None:
        option: _Option = editor.options[editor.selected]
        if editor.kind is _EditorKind.MULTI_SELECT:
            if editor.setting_id == "requested_products" and editor.selected_values == {option.value}:
                return
            editor.selected_values ^= {option.value}
            self._schedule_editor_save(editor)
        elif (
            _stores_marked(editor)
            and _option_mark(editor, option) != editor.current_value
            and self._stores(editor, option.value)
        ):
            editor.current_value = _option_mark(editor, option)
            self._refresh_menu()
            self._reload_owner_settings()

    def _answer_sign_out(self, editor: _Editor) -> None:
        self._editor = None
        self._feedback = None
        if self._editor_raw_value(editor) == "yes":
            self._start_sign_out()

    def _move(self, delta: int, length: int) -> None:
        if length:
            self._selected = (self._selected + delta) % length
        self._follow_cursor = True
        self._feedback = None

    def _jump(self, index: int, length: int) -> None:
        if length:
            self._selected = min(max(index, 0), length - 1)
        self._follow_cursor = True
        self._feedback = None

    def _page_stride(self) -> int:
        return max(self._visible_count - 1, 1)

    def _activate(self, key: str) -> SettingsResult:
        self._feedback = None
        if key == _BACK_KEY:
            return self._go_back()

        action: Callable[[], None] | None = self._exact_actions().get(key)
        if action is not None:
            action()
            return SettingsResult.STAY
        for prefix, handler in self._prefixed_actions():
            if key.startswith(prefix):
                handler(key.removeprefix(prefix))
                break
        return SettingsResult.STAY

    def _exact_actions(self) -> dict[str, Callable[[], None]]:
        return {
            _RESET_KEY: lambda: self._open_scoped_reset(_ROOT_SCOPE),
            _ADD_VOICE_KEY: lambda: self._open_voice_editor(None),
            f"setting:{_VOICES_SETTING_ID}": self._enter_voices,
            "translation-model": self._open_model_editor,
            "connection-secret": self._open_password_editor,
            "connection-address": self._open_address_editor,
            "connection-remove": self._open_remove_confirmation,
            "connection-probe": self._start_probe,
            _SIGN_IN_KEY: self._start_sign_in,
            _SIGN_OUT_KEY: self._open_sign_out_confirmation,
            _MAL_KEY: self._enter_mal,
            "mal-page": self._mal_open_page,
            "mal-callback": self._mal_copy_callback,
            "mal-client": self._open_mal_client_editor,
            "mal-login": self._mal_sign_in,
            "mal-logout": self._mal_sign_out,
        }

    def _prefixed_actions(self) -> tuple[tuple[str, Callable[[str], None]], ...]:
        return (
            ("recipe:", self._enter_recipe),
            ("category:", lambda value: self._enter_category(_Category(value))),
            (_RESET_SCOPE_PREFIX, self._open_scoped_reset),
            ("voice:", self._open_voice_editor),
            ("setting:", self._open_setting_editor),
            ("connection:", self._enter_connection),
            ("connection-key:", self._open_key_remove_confirmation),
        )

    def _enter_connection(self, key: str) -> None:
        self._connection = _connection_by_key(key)
        self._selected = 0
        self._offset = 0
        self._refresh_menu()

    def _enter_voices(self) -> None:
        self._voices_open = True
        self._selected = 0
        self._offset = 0
        self._refresh_menu()

    def _enter_category(self, category: _Category) -> None:
        self._category = category
        self._recipe = None
        self._connection = None
        self._voices_open = False
        self._mal_open = False
        self._selected = 0
        self._offset = 0
        self._preset = None
        if category is _Category.CONNECTIONS and self._mal is not None:
            self._mal.load()
        if category is _Category.TRANSLATION:
            self._model_label_cache = None
        if category is _Category.OUTPUT:
            self._load_output()
            return
        self._refresh_menu()

    def _enter_mal(self) -> None:
        self._mal_open = True
        self._selected = 0
        self._offset = 0
        self._refresh_menu()
        if self._mal is not None:
            self._mal.load()

    def _mal_open_page(self) -> None:
        if self._mal is not None:
            self._mal.open_page()

    def _mal_copy_callback(self) -> None:
        if self._mal is not None:
            self._mal.copy_callback()

    def _open_mal_client_editor(self) -> None:
        self._editor = _Editor(
            title="MYANIMELIST · CLIENT ID",
            kind=_EditorKind.TEXT,
            action=_EditorAction.UPDATE_CLIENT_ID,
            setting_id=_CLIENT_ID_SETTING,
            input=TextInput(self._service.current_settings().mal_client_id, pristine=True),
        )

    def _mal_sign_in(self) -> None:
        if self._mal is not None:
            self._mal.sign_in()

    def _mal_sign_out(self) -> None:
        if self._mal is not None:
            self._mal.sign_out()

    def _mal_changed(self, text: str, style: str) -> None:
        with self._lock:
            if text:
                self._feedback = _Feedback(text, style)
            self._refresh_menu()
        self._invalidate()

    def _recipe_session(self) -> ResidentSession:
        if self._resident is None:
            msg: str = "Recipe settings require the resident owner"
            raise ValueError(msg)
        return self._resident

    def _enter_recipe(self, recipe: str) -> None:
        try:
            if recipe != "video":
                self._recipes = self._recipe_session().recipes()
        except AniShiftError, OSError, ValueError:
            self._feedback = _Feedback("✗ Nie można wczytać recepty właściciela", "error")
            return
        self._recipe = recipe
        self._selected = 0
        self._offset = 0
        self._refresh_menu()

    def _go_back(self) -> SettingsResult:  # noqa: PLR0911 - one answer for each menu level
        self._feedback = None
        if self._editor is not None:
            self._editor = None
            return SettingsResult.STAY
        if self._recipe is not None:
            recipe: str = self._recipe
            self._recipe = None
            self._selected = 0
            self._offset = 0
            self._refresh_menu()
            self._select_menu_key(f"recipe:{recipe}")
            return SettingsResult.STAY
        if self._connection is not None:
            key: str = f"connection:{self._connection.key}"
            self._connection = None
            self._selected = 0
            self._offset = 0
            self._refresh_menu()
            self._select_menu_key(key)
            return SettingsResult.STAY
        if self._mal_open:
            self._mal_open = False
            self._selected = 0
            self._offset = 0
            self._refresh_menu()
            self._select_menu_key(_MAL_KEY)
            return SettingsResult.STAY
        if self._voices_open:
            self._voices_open = False
            self._selected = 0
            self._offset = 0
            self._refresh_menu()
            self._select_menu_key(f"setting:{_VOICES_SETTING_ID}")
            return SettingsResult.STAY
        if self._category is not None:
            key = f"category:{self._category.value}"
            self._category = None
            self._selected = 0
            self._offset = 0
            self._refresh_menu()
            self._select_menu_key(key)
            return SettingsResult.STAY
        return SettingsResult.BACK_HOME

    def _select_menu_key(self, key: str) -> None:
        self._selected = next((index for index, item in enumerate(self._items) if item.key == key), 0)
        self._follow_cursor = True

    def _refresh_menu(self) -> None:
        if self._category is _Category.OUTPUT:
            # The output screen owns its rows, so an empty `_items` must not drag its
            # cursor back to the first product after an editor closes.
            self._items = ()
            return
        try:
            self._items = self._build_menu_items()
        except AniShiftError, OSError, TypeError, ValueError:
            self._items = (_MenuItem(_BACK_KEY, _BACK_LABEL),)
            self._selected = 0
            self._offset = 0
            self._feedback = _Feedback("✗ Nie można wczytać ustawień", "error")
        self._selected = min(self._selected, max(len(self._items) - 1, 0))
        self._offset = min(self._offset, self._selected)

    def _build_menu_items(self) -> tuple[_MenuItem, ...]:
        if self._category is None:
            return tuple(_MenuItem(key, label) for label, key in _ROOT_ITEMS)
        if self._connection is not None:
            return self._connection_menu_items(self._connection)
        if self._voices_open:
            return self._voice_menu_items()
        if self._mal_open and self._mal is not None:
            rows: tuple[_MenuItem, ...] = tuple(_MenuItem(row.key, row.label, row.current) for row in self._mal.rows())
            return (*rows, _MenuItem(_BACK_KEY, _BACK_LABEL))
        if self._category is _Category.GENERAL:
            items: tuple[_MenuItem, ...] = self._setting_items(_GENERAL_FIELDS)
        elif self._category is _Category.SUBTITLES:
            items = self._setting_items(_SUBTITLE_FIELDS)
        elif self._category is _Category.DOWNLOAD:
            items = self._setting_items(_DOWNLOAD_FIELDS)
        elif self._category is _Category.TRANSLATION:
            items = self._translation_items()
        elif self._category is _Category.TTS:
            items = self._tts_items()
        elif self._category is _Category.AUTO:
            items = (
                self._setting_items(_RECIPE_FIELDS[self._recipe])
                if self._recipe is not None
                else (
                    *(_MenuItem(f"recipe:{key}", label) for key, label in _RECIPE_LABELS.items()),
                    self._scoped_reset_item(),
                    _MenuItem(_BACK_KEY, _BACK_LABEL),
                )
            )
        elif self._category is _Category.CONNECTIONS:
            items = self._connection_items()
        else:
            items = ()
        return items

    def _translation_items(self) -> tuple[_MenuItem, ...]:
        snapshot: _CatalogSnapshot = self._catalog_snapshot()
        items: list[_MenuItem] = [self._setting_item(snapshot, *_TRANSLATION_FIELDS[0])]
        if snapshot.settings.translation_engine == "llm":
            items.append(
                _MenuItem(
                    "translation-model",
                    "Model tłumaczenia",
                    self._model_label(snapshot.settings),
                    "PODSTAWOWE",
                ),
            )
        items.extend(self._active_setting_items(snapshot, _TRANSLATION_FIELDS[1:]))
        items.append(self._scoped_reset_item())
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _tts_items(self) -> tuple[_MenuItem, ...]:
        snapshot: _CatalogSnapshot = self._catalog_snapshot()
        items: list[_MenuItem] = list(self._active_setting_items(snapshot, _TTS_FIELDS))
        reads: bool = snapshot.settings.tts_engine == "elevenreader"
        record: SessionRecord | None = self._service.elevenreader_session()
        if reads:
            items.append(_MenuItem(_SESSION_KEY, "Sesja ElevenReader", _session_status(record), _SESSION_SECTION))
        if record is not None and record.cleanup_pending:
            items.append(_MenuItem(_CLEANUP_KEY, _cleanup_label(record), _CLEANUP_REPAIR, _SESSION_SECTION))
        if reads:
            items.append(_MenuItem(_SIGN_IN_KEY, _SIGN_IN_LABEL, "", _SESSION_SECTION))
            items.append(_MenuItem(_SIGN_OUT_KEY, "Wyloguj (usuń ciasteczka ElevenReadera)", "", _SESSION_SECTION))
        items.append(self._scoped_reset_item())
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _setting_items(self, fields: tuple[_SettingField, ...]) -> tuple[_MenuItem, ...]:
        snapshot: _CatalogSnapshot = self._catalog_snapshot()
        items: list[_MenuItem] = list(self._active_setting_items(snapshot, fields))
        items.append(self._scoped_reset_item())
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _scoped_reset_item(self) -> _MenuItem:
        if self._recipe is not None:
            return _MenuItem(f"{_RESET_SCOPE_PREFIX}recipe:{self._recipe}", _RESET_LABEL)
        category: _Category = self._category if self._category is not None else _Category.GENERAL
        return _MenuItem(f"{_RESET_SCOPE_PREFIX}{category.value}", _RESET_LABEL)

    def _active_setting_items(
        self,
        snapshot: _CatalogSnapshot,
        fields: tuple[_SettingField, ...],
    ) -> tuple[_MenuItem, ...]:
        items: list[_MenuItem] = []
        for setting_id, label, section in fields:
            spec: SettingSpec | None = snapshot.specs.get(setting_id)
            if spec is None or not self._is_active(snapshot, spec):
                continue
            items.append(self._setting_item(snapshot, setting_id, label, section))
        return tuple(items)

    def _setting_item(
        self,
        snapshot: _CatalogSnapshot,
        setting_id: str,
        label: str,
        section: str,
    ) -> _MenuItem:
        spec: SettingSpec = _required_spec(snapshot.specs, setting_id)
        value: SettingValue = self._effective_value(snapshot, spec)
        shown: str = _field_label(setting_id, label, snapshot.settings.tts_engine)
        return _MenuItem(f"setting:{setting_id}", shown, _format_value(spec, value), section)

    def _voice_menu_items(self) -> tuple[_MenuItem, ...]:
        items: list[_MenuItem] = [
            _MenuItem(f"voice:{voice.alias}", voice.label, voice.voice_id, "WŁASNE GŁOSY")
            for voice in self._custom_voices()
        ]
        items.append(_MenuItem(_ADD_VOICE_KEY, _ADD_VOICE_LABEL))
        items.append(_MenuItem(f"{_RESET_SCOPE_PREFIX}{_VOICES_SCOPE}", _RESET_LABEL))
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _custom_voices(self) -> tuple[CustomVoiceSetting, ...]:
        return tuple(self._service.settings_snapshot().elevenbytes_custom_voices)

    def _open_voice_editor(self, alias: str | None) -> None:
        voice: CustomVoiceSetting | None = next(
            (item for item in self._custom_voices() if item.alias == alias),
            None,
        )
        self._editor = _Editor(
            title=voice.alias.upper() if voice is not None else _ADD_VOICE_LABEL.upper(),
            kind=_EditorKind.VOICE,
            action=_EditorAction.UPDATE_VOICE,
            setting_id=_VOICES_SETTING_ID,
            current_value=voice.alias if voice is not None else "",
            input=TextInput(format_voice_input(voice) if voice is not None else "", pristine=True),
        )

    def _connection_items(self) -> tuple[_MenuItem, ...]:
        statuses: dict[str, EnvironmentSettingStatus] = {
            status.setting_id: status for status in self._service.environment_setting_statuses()
        }
        items: list[_MenuItem] = []
        for connection in _CONNECTIONS:
            status: EnvironmentSettingStatus | None = statuses.get(connection.secret_id)
            current: str = _connection_status(status)
            items.append(_MenuItem(f"connection:{connection.key}", connection.label, current))
        if self._mal is not None:
            items.append(_MenuItem(_MAL_KEY, "MyAnimeList", self._mal.label()))
        items.extend(self._active_setting_items(self._catalog_snapshot(), _CONNECTION_FIELDS))
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _connection_menu_items(self, connection: _Connection) -> tuple[_MenuItem, ...]:
        if connection.key_list:
            return self._key_list_menu_items(connection)
        items: list[_MenuItem] = [_MenuItem("connection-secret", "Ustaw / zmień klucz")]
        if connection.address_id:
            items.append(_MenuItem("connection-address", "Adres", self._connection_address(connection)))
        items.append(_MenuItem("connection-remove", "Usuń klucz"))
        if connection.can_probe:
            items.append(_MenuItem("connection-probe", "Testuj połączenie"))
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _key_list_menu_items(self, connection: _Connection) -> tuple[_MenuItem, ...]:
        count: int = self._service.api_key_count(connection.secret_id)
        items: list[_MenuItem] = [
            _MenuItem(f"connection-key:{number}", f"Klucz {number}", "Usuń") for number in range(1, count + 1)
        ]
        items.append(_MenuItem("connection-secret", "Dodaj klucz"))
        if connection.address_id:
            items.append(_MenuItem("connection-address", "Adres", self._connection_address(connection)))
        items.append(_MenuItem(_BACK_KEY, _BACK_LABEL))
        return tuple(items)

    def _connection_address(self, connection: _Connection) -> str:
        if connection.address_id in {"palantir_enrollment_base_url", "palantir_fallback_enrollment_base_url"}:
            return str(getattr(self._service.settings_snapshot(), connection.address_id)) or "brak"
        value: str = getattr(self._service.current_settings(), connection.address_id, "")
        return value or "brak"

    def _catalog_snapshot(self) -> _CatalogSnapshot:
        settings: UserSettings = self._service.settings_snapshot()
        specs: dict[str, SettingSpec] = {spec.setting_id: spec for spec in self._service.settings_catalog(settings)}
        return _CatalogSnapshot(settings, specs)

    def _model_label(self, settings: UserSettings) -> str:
        if settings.llm_provider != "palantir":
            provider: str = _ENGINE_LABELS.get(settings.llm_provider, settings.llm_provider)
            return f"{provider} · {settings.llm_provider_model_id}"
        if self._model_label_cache is not None and self._model_label_cache[0] == settings.llm_provider_model_id:
            return self._model_label_cache[1]
        label: str = self._palantir_model_label(settings.llm_provider_model_id)
        self._model_label_cache = (settings.llm_provider_model_id, label)
        return label

    def _palantir_model_label(self, alias: str) -> str:
        try:
            catalog: ModelCatalog = self._service.model_catalog()
        except AniShiftError:
            return "Palantir · katalog niedostępny"
        entry: ModelEntry | None = catalog.models.get(alias)
        if entry is None:
            return f"Palantir · {alias}"
        return f"Palantir · {entry.label}"

    def _open_setting_editor(self, setting_id: str) -> None:
        snapshot: _CatalogSnapshot = self._catalog_snapshot()
        spec: SettingSpec = _required_spec(snapshot.specs, setting_id)
        current: SettingValue = self._stored_value(snapshot, spec)
        action: _EditorAction = _value_action(spec)
        if spec.value_type is SettingValueType.BOOLEAN:
            options: tuple[_Option, ...] = (_Option("true", "Tak"), _Option("false", "Nie"))
            current_text: str = "true" if current is True else "false"
            self._editor = _Editor(
                title=_field_title(setting_id),
                kind=_EditorKind.SELECT,
                action=action,
                setting_id=setting_id,
                options=options,
                selected=_selected_option(options, current_text),
                current_value=current_text,
            )
            return
        if spec.allowed_values and spec.value_type in {SettingValueType.STRING_LIST, SettingValueType.STRING_SET}:
            if not isinstance(current, (tuple, frozenset)):
                msg = f"Collection setting {setting_id!r} returned a scalar value"
                raise TypeError(msg)
            options = tuple(_Option(str(value), _choice_label(setting_id, str(value))) for value in spec.allowed_values)
            if setting_id == "requested_products":
                options = tuple(_Option(product.value, label) for product, label in _PRODUCTS)
            selected_values: set[str] = {str(value) for value in current}
            selected: int = next(
                (index for index, option in enumerate(options) if option.value in selected_values),
                0,
            )
            self._editor = _Editor(
                title=_field_title(setting_id),
                kind=_EditorKind.MULTI_SELECT,
                action=action,
                setting_id=setting_id,
                options=options,
                selected=selected,
                selected_values=selected_values,
            )
            return
        if spec.allowed_values:
            choice_options: tuple[_Option, ...] = tuple(
                _Option(str(value), _choice_label(setting_id, str(value))) for value in spec.allowed_values
            )
            choice_selected: int = _selected_option(choice_options, str(current))
            self._editor = _Editor(
                title=_field_title(setting_id),
                kind=_EditorKind.SELECT,
                action=action,
                setting_id=setting_id,
                options=choice_options,
                selected=choice_selected,
                current_value=str(current),
            )
            return
        self._editor = _Editor(
            title=_field_title(setting_id, snapshot.settings.tts_engine),
            kind=_EditorKind.TEXT,
            action=action,
            setting_id=setting_id,
            input=TextInput(_format_input(current), pristine=True),
        )

    def _voices_after_edit(self, editor: _Editor, raw_value: str) -> tuple[CustomVoiceSetting, ...]:
        current: tuple[CustomVoiceSetting, ...] = self._custom_voices()
        cleaned: str = raw_value.strip()
        if not cleaned:
            return tuple(item for item in current if item.alias != editor.current_value)
        voice: CustomVoiceSetting = parse_voice_input(cleaned)
        if not editor.current_value:
            return (*current, voice)
        return tuple(voice if item.alias == editor.current_value else item for item in current)

    def _open_model_editor(self) -> None:
        self._model_label_cache = None
        try:
            choices: tuple[TranslationModelOption, ...] = self._service.translation_model_options()
        except AniShiftError:
            self._feedback = _Feedback(
                "✗ Nie można wczytać modeli · Sprawdź Połączenia i katalog Palantir",
                "error",
            )
            return
        options: tuple[_Option, ...] = tuple(
            _Option(
                choice.model_id,
                choice.label,
                _model_group_label(choice.group_id),
                choice.provider_id,
            )
            for choice in choices
        )
        if self._custom_model_providers():
            options = (*options, _Option("", "Własny model…", "WŁASNY IDENTYFIKATOR"))
        if not options:
            self._feedback = _Feedback("✗ Brak modeli · Najpierw skonfiguruj dostawcę w Połączeniach", "error")
            return
        settings: UserSettings = self._service.settings_snapshot()
        self._editor = _Editor(
            title="MODEL TŁUMACZENIA",
            kind=_EditorKind.SELECT,
            action=_EditorAction.SELECT_MODEL,
            setting_id="llm_provider_model_id",
            options=options,
            selected=_selected_model_option(options, settings.llm_provider, settings.llm_provider_model_id),
            current_value=f"{settings.llm_provider}\x1f{settings.llm_provider_model_id}",
        )

    def _custom_model_providers(self) -> tuple[_Option, ...]:
        return tuple(
            _Option(status.engine_id, _ENGINE_LABELS.get(status.engine_id, status.engine_id))
            for status in self._service.engine_availability()
            if status.domain == "llm" and status.is_available and status.engine_id != "palantir"
        )

    def _open_custom_model_provider_editor(self) -> None:
        options: tuple[_Option, ...] = self._custom_model_providers()
        if not options:
            self._feedback = _Feedback("✗ Najpierw skonfiguruj dostawcę w Połączeniach", "error")
            return
        self._editor = _Editor(
            title="WŁASNY MODEL · DOSTAWCA",
            kind=_EditorKind.SELECT,
            action=_EditorAction.SELECT_MODEL_PROVIDER,
            setting_id="llm_provider",
            options=options,
        )

    def _open_custom_model_editor(self, provider_id: str) -> None:
        settings: UserSettings = self._service.settings_snapshot()
        self._editor = _Editor(
            title=f"{_ENGINE_LABELS.get(provider_id, provider_id).upper()} · ID MODELU",
            kind=_EditorKind.TEXT,
            action=_EditorAction.SELECT_CUSTOM_MODEL,
            setting_id="llm_provider_model_id",
            provider_id=provider_id,
            input=TextInput(
                settings.llm_provider_model_id if settings.llm_provider == provider_id else "", pristine=True
            ),
        )

    def _open_scoped_reset(self, scope: str) -> None:
        self._editor = _Editor(
            title=f"PRZYWRÓCIĆ DOMYŚLNE · {_scope_title(scope)}?",
            kind=_EditorKind.CONFIRM,
            action=_EditorAction.RESET_SCOPE,
            setting_id=scope,
            options=(_Option("no", "Nie"), _Option("yes", "Tak")),
        )

    def _reset_scope(self, scope: str) -> None:
        if scope.startswith("recipe:"):
            recipe: str = scope.removeprefix("recipe:")
            if recipe == "video":
                self._restore_default_preset()
            else:
                self._recipes = self._recipe_session().reset_recipe(recipe)
            return
        if scope == _Category.AUTO.value:
            self._recipes = self._recipe_session().reset_recipe("all")
            self._restore_default_preset()
            return
        if scope == _ROOT_SCOPE:
            self._service.reset_settings()
            try:
                self._restore_default_preset()
                if self._resident is not None:
                    self._recipes = self._resident.reset_recipe("all")
            except (AniShiftError, OSError) as error:
                raise _PartialResetError(_ROOT_RESET_PARTIAL) from error
            return
        if scope == _VOICES_SCOPE:
            self._service.update_setting(_VOICES_SETTING_ID, ())
            return
        if scope == _Category.OUTPUT.value:
            # Products and Auto policies are one preset in one file, so either screen
            # restores the whole preset in a single write instead of walking fields.
            self._restore_default_preset()
            return
        for setting_id, _label, _section in _SCOPE_FIELDS[scope]:
            snapshot: _CatalogSnapshot = self._catalog_snapshot()
            spec: SettingSpec | None = snapshot.specs.get(setting_id)
            if spec is None or not setting_is_active(spec, snapshot.settings):
                continue
            if read_setting_value(snapshot.settings, spec) == spec.default:
                continue
            self._service.update_setting(setting_id, spec.default)

    def _restore_default_preset(self) -> None:
        current: AutoPreset = self._default_preset()
        restored: AutoPreset = replace(
            default_preset_file().presets[0],
            preset_id=current.preset_id,
            name=current.name,
        )
        if restored != current:
            self._store_preset(restored)
        self._output_products = set(restored.products.requested_products)

    def _open_password_editor(self) -> None:
        connection: _Connection = _required_connection(self._connection)
        suffix: str = "NOWY KLUCZ" if connection.key_list else "KLUCZ"
        self._editor = _Editor(
            title=f"{connection.label.upper()} · {suffix}",
            kind=_EditorKind.PASSWORD,
            action=_EditorAction.ADD_KEY if connection.key_list else _EditorAction.UPDATE_SECRET,
            setting_id=connection.secret_id,
            input=TextInput(pristine=True, secret=True),
        )

    def _open_key_remove_confirmation(self, number: str) -> None:
        connection: _Connection = _required_connection(self._connection)
        self._editor = _Editor(
            title=f"USUNĄĆ KLUCZ {number} · {connection.label.upper()}?",
            kind=_EditorKind.CONFIRM,
            action=_EditorAction.REMOVE_KEY,
            setting_id=connection.secret_id,
            options=(_Option("no", "Nie"), _Option("yes", "Tak")),
            key_index=int(number) - 1,
        )

    def _open_address_editor(self) -> None:
        connection: _Connection = _required_connection(self._connection)
        current: str = self._connection_address(connection)
        if current == "brak":
            current = ""
        action: _EditorAction = (
            _EditorAction.UPDATE_SETTING
            if connection.address_id in {"palantir_enrollment_base_url", "palantir_fallback_enrollment_base_url"}
            else _EditorAction.UPDATE_ENVIRONMENT
        )
        self._editor = _Editor(
            title=f"{connection.label.upper()} · ADRES",
            kind=_EditorKind.TEXT,
            action=action,
            setting_id=connection.address_id,
            input=TextInput(current, pristine=True),
        )

    def _open_remove_confirmation(self) -> None:
        connection: _Connection = _required_connection(self._connection)
        self._editor = _Editor(
            title=f"USUNĄĆ KLUCZ · {connection.label.upper()}?",
            kind=_EditorKind.CONFIRM,
            action=_EditorAction.REMOVE_SECRET,
            setting_id=connection.secret_id,
            options=(_Option("no", "Nie"), _Option("yes", "Tak")),
        )

    def _open_sign_out_confirmation(self) -> None:
        self._editor = _Editor(
            title="WYLOGOWAĆ Z ELEVENREADERA I USUNĄĆ JEGO CIASTECZKA?",
            kind=_EditorKind.CONFIRM,
            action=_EditorAction.SIGN_OUT,
            setting_id=_SIGN_OUT_KEY,
            options=(_Option("no", "Nie"), _Option("yes", "Tak")),
        )

    def _submit_editor(self, editor: _Editor) -> None:
        raw_value: str = self._editor_raw_value(editor)
        if editor.action is _EditorAction.SELECT_MODEL and not editor.options[editor.selected].provider_id:
            self._open_custom_model_provider_editor()
            return
        if editor.action is _EditorAction.SELECT_MODEL_PROVIDER:
            self._open_custom_model_editor(raw_value)
            return
        if (editor.kind is _EditorKind.PASSWORD and not raw_value.strip()) or (
            editor.action in {_EditorAction.REMOVE_SECRET, _EditorAction.REMOVE_KEY, _EditorAction.RESET_SCOPE}
            and raw_value == "no"
        ):
            self._editor = None
            self._feedback = None
            return
        replaced: str = self._service.current_settings().mal_client_id if self._mal_open else ""
        if not self._stores(editor, raw_value):
            return
        self._editor = None
        self._refresh_menu()
        if self._reload_owner_settings() and editor.action is _EditorAction.UPDATE_CLIENT_ID:
            self._tell_client_id(raw_value.strip(), replaced)

    def _tell_client_id(self, stored: str, replaced: str) -> None:
        if self._service.current_settings().mal_client_id != stored:
            self._feedback = _Feedback("Zapisano, ale wygrywa zmienna systemowa ANISHIFT_MAL_CLIENT_ID", "warning")
        elif stored != replaced and self._mal is not None and self._mal.signed_in:
            self._feedback = _Feedback("Zapisano nowy Client ID · zaloguj się ponownie, krok 4", "warning")

    def _stores(self, editor: _Editor, raw_value: str) -> bool:
        self._feedback = None
        try:
            self._apply_editor(editor, raw_value)
        except _PartialResetError as error:
            self._feedback = _Feedback(str(error), "error")
        except AniShiftError, OSError:
            self._feedback = _Feedback("✗ Nie udało się zapisać ustawienia", "error")
        except TypeError, ValueError:
            self._feedback = _Feedback(self._validation_message(editor.setting_id), "error")
        return self._feedback is None

    def _editor_raw_value(self, editor: _Editor) -> str:
        if editor.kind is _EditorKind.MULTI_SELECT:
            return ",".join(option.value for option in editor.options if option.value in editor.selected_values)
        return editor.options[editor.selected].value if editor.options else editor.buffer

    def _apply_editor(self, editor: _Editor, raw_value: str) -> None:
        if editor.action in {
            _EditorAction.UPDATE_SETTING,
            _EditorAction.UPDATE_PRESET,
            _EditorAction.UPDATE_RECIPE,
            _EditorAction.UPDATE_ENVIRONMENT,
        }:
            self._save_setting_editor(editor, raw_value)
            return
        if editor.action is _EditorAction.UPDATE_CLIENT_ID:
            client_id: str = raw_value.strip()
            if client_id and not (client_id.isascii() and client_id.isalnum()):
                msg = "The Client ID holds a character MyAnimeList never uses"
                raise ValueError(msg)
            if client_id != self._service.current_settings().mal_client_id:
                self._service.update_environment_setting(_CLIENT_ID_SETTING, client_id)
            return
        if editor.action is _EditorAction.UPDATE_VOICE:
            voices: tuple[CustomVoiceSetting, ...] = self._voices_after_edit(editor, raw_value)
            if voices != self._custom_voices():
                self._service.update_setting(_VOICES_SETTING_ID, voices)
            return
        if editor.action in {_EditorAction.SELECT_MODEL, _EditorAction.SELECT_CUSTOM_MODEL}:
            provider_id: str = editor.provider_id
            model_id: str = raw_value
            if editor.action is _EditorAction.SELECT_MODEL:
                option: _Option = editor.options[editor.selected]
                provider_id, model_id = option.provider_id, option.value
            self._service.select_translation_model(provider_id, model_id)
            return
        if editor.action is _EditorAction.RESET_SCOPE:
            self._reset_scope(editor.setting_id)
            return
        self._apply_secret_editor(editor, raw_value)

    def _apply_secret_editor(self, editor: _Editor, raw_value: str) -> None:
        if editor.action is _EditorAction.UPDATE_SECRET:
            self._service.update_secret(editor.setting_id, raw_value)
        elif editor.action is _EditorAction.REMOVE_SECRET and raw_value == "yes":
            self._service.update_secret(editor.setting_id, None)
        elif editor.action is _EditorAction.ADD_KEY:
            self._service.add_api_key(editor.setting_id, raw_value)
        elif editor.action is _EditorAction.REMOVE_KEY and raw_value == "yes":
            self._service.remove_api_key(editor.setting_id, editor.key_index)

    def _save_setting_editor(self, editor: _Editor, raw_value: str) -> None:
        snapshot: _CatalogSnapshot = self._catalog_snapshot()
        spec: SettingSpec = _required_spec(snapshot.specs, editor.setting_id)
        value: SettingValue = parse_setting_input(spec, raw_value)
        stored: object = (
            getattr(self._service.current_settings(), editor.setting_id)
            if editor.action is _EditorAction.UPDATE_ENVIRONMENT
            else self._stored_value(snapshot, spec)
        )
        if stored != value:
            self._persist(editor.action, editor.setting_id, value)

    def _validation_message(self, setting_id: str) -> str:
        try:
            spec: SettingSpec = _required_spec(self._catalog_snapshot().specs, setting_id)
        except AniShiftError, OSError, ValueError:
            return "✗ Nieprawidłowa wartość"
        if setting_id == _CLIENT_ID_SETTING:
            return "✗ Client ID to same litery i cyfry"
        if setting_id == _FONT_FILE_SETTING:
            return "✗ Nie można użyć tej czcionki · potrzebny istniejący plik z polskimi literami"
        if spec.minimum is not None and spec.maximum is not None:
            return f"✗ Nieprawidłowa wartość · Zakres: {spec.minimum:g}–{spec.maximum:g}"
        return "✗ Nieprawidłowa wartość"

    def _load_output(self) -> None:
        try:
            preset: AutoPreset = self._current_preset()
        except AniShiftError, OSError, TypeError, ValueError:
            self._output_products = set()
            self._feedback = _Feedback("✗ Nie można wczytać ustawień wyniku", "error")
            return
        self._output_products = set(preset.products.requested_products)

    def _save_output(self) -> bool:
        try:
            requested: frozenset[str] = frozenset(product.value for product in self._output_products)
            self._save_preset_field("requested_products", requested)
        except AniShiftError, OSError, TypeError, ValueError:
            self._feedback = _Feedback("✗ Nie udało się zapisać ustawień wyniku", "error")
            return False
        self._feedback = None
        return True

    def _save_preset_field(self, setting_id: str, value: SettingValue) -> None:
        spec: SettingSpec = _required_spec(self._catalog_snapshot().specs, setting_id)
        # The file is read again right before writing, so a stale cached preset can
        # never overwrite a value another screen saved in the meantime.
        current: AutoPreset = self._default_preset()
        updated: AutoPreset = preset_with_value(current, spec, value)
        if updated != current:
            self._store_preset(updated)
        self._preset = updated

    def _store_preset(self, preset: AutoPreset) -> None:
        self._service.save_preset(_preset_draft(preset))
        self._preset = preset

    def _reload_owner_settings(self) -> bool:
        if self._resident is None:
            return True
        self._owner_reload_pending = True
        try:
            self._resident.command("reload_settings")
        except AniShiftError, OSError:
            self._feedback = _Feedback("Zapisano · nie przeładowano · Enter ponawia", "warning")
            return False
        self._owner_reload_pending = False
        self._feedback = None
        return True

    def _current_preset(self) -> AutoPreset:
        if self._preset is None:
            self._preset = self._default_preset()
        return self._preset

    def _default_preset(self) -> AutoPreset:
        return self._service.get_preset(self._service.default_preset_id())

    def _start_probe(self) -> None:
        try:
            catalog: ModelCatalog = self._service.model_catalog()
            alias: str = self._service.settings_snapshot().llm_provider_model_id
        except AniShiftError:
            self._feedback = _Feedback("✗ Nie można wczytać katalogu modeli", "error")
            return
        if alias not in catalog.models:
            self._feedback = _Feedback("✗ Najpierw wybierz model tłumaczenia", "error")
            return
        with self._lock:
            self._generation += 1
            generation: int = self._generation
            self._busy = True
            self._feedback = _Feedback("Testowanie połączenia…", "info")
        worker: threading.Thread = threading.Thread(
            target=self._run_probe,
            args=(alias, generation),
            name="anishift-connection-probe",
            daemon=True,
        )
        worker.start()

    def _run_probe(self, alias: str, generation: int) -> None:
        try:
            result: ModelProbeResult = self._service.probe_model(alias)
            success: bool = result.availability is ModelAvailability.VERIFIED
        except AniShiftError, OSError, TypeError, ValueError:
            success = False
        with self._lock:
            if generation != self._generation:
                return
            self._busy = False
            self._feedback = _Feedback(
                "✓ Połączenie działa" if success else "✗ Test połączenia nie powiódł się",
                "success" if success else "error",
            )
        self._invalidate()

    def _start_sign_in(self) -> None:
        with self._lock:
            self._generation += 1
            generation: int = self._generation
            self._busy = True
            self._feedback = _Feedback("Otwieram okno Chrome…", "info")
        worker: threading.Thread = threading.Thread(
            target=self._run_sign_in,
            args=(generation,),
            name="anishift-elevenreader-sign-in",
            daemon=True,
        )
        worker.start()

    def _run_sign_in(self, generation: int) -> None:
        try:
            outcome: SignInOutcome = self._service.elevenreader_sign_in()
        except AniShiftError, OSError:
            outcome = SignInOutcome.FAILED
        with self._lock:
            if generation != self._generation:
                return
            self._busy = False
            self._feedback = _SIGN_IN_FEEDBACK[outcome]
            self._refresh_menu()
        self._invalidate()

    def _start_sign_out(self) -> None:
        with self._lock:
            self._generation += 1
            generation: int = self._generation
            self._busy = True
            self._feedback = _Feedback("Usuwam ciasteczka ElevenReadera…", "info")
        worker: threading.Thread = threading.Thread(
            target=self._run_sign_out,
            args=(generation,),
            name="anishift-elevenreader-sign-out",
            daemon=True,
        )
        worker.start()

    def _run_sign_out(self, generation: int) -> None:
        try:
            outcome: SignOutOutcome = self._service.elevenreader_sign_out()
        except AniShiftError, OSError:
            outcome = SignOutOutcome.FAILED
        with self._lock:
            if generation != self._generation:
                return
            self._busy = False
            self._feedback = _SIGN_OUT_FEEDBACK[outcome]
            self._refresh_menu()
        self._invalidate()

    def _render_menu(self, columns: int, rows: int) -> Text:  # noqa: PLR0915
        title: str = _VOICES_TITLE if self._voices_open else _menu_title(self._category, self._connection)
        if self._mal_open:
            title = "MYANIMELIST"
        if self._recipe is not None:
            title = f"AUTO · {_RECIPE_LABELS[self._recipe].upper()}"
        back: _MenuItem | None = self._items[-1] if self._items and self._items[-1].key == _BACK_KEY else None
        scrollable: tuple[_MenuItem, ...] = self._items[:-1] if back is not None else self._items
        row_budget: int = max(rows - 6 - _STATUS_ROWS - int(back is not None), 1)
        sections: tuple[str, ...] = tuple(item.section for item in scrollable)
        start, end = _visible_window(
            sections,
            min(self._selected, max(len(scrollable) - 1, 0)),
            self._offset,
            row_budget,
            follow_cursor=self._follow_cursor,
        )
        # The row budget is only known here, so this is where a corrected offset
        # has to be kept for the next key press to scroll from.
        self._offset = start
        self._visible_count = end - start
        visible: tuple[_MenuItem, ...] = scrollable[start:end]
        has_above: bool = start > 0
        has_below: bool = end < len(scrollable)
        option_rows: int = _sectioned_row_count(tuple(item.section for item in visible))
        body_rows: int = option_rows + int(has_above) + int(has_below) + int(back is not None) + 4 + _STATUS_ROWS
        left: int = _menu_left_padding(columns, visible if back is None else (*visible, back))
        content: Text = Text("\n" * max((max(rows - 1, 1) - body_rows) // 2, 0))
        content.append_text(mark_inert(_centered_title(title, columns)))
        content.append("\n\n")
        if has_above:
            content.append(" " * left)
            content.append_text(mark_inert(Text("↑ więcej\n", style="gray")))
        previous_section: str = ""
        for index, item in enumerate(visible, start=start):
            if item.section and item.section != previous_section:
                content.append(" " * left)
                section: str = _truncate_right(item.section, max(columns - left, 1))
                content.append_text(mark_inert(Text(f"{section}\n", style="gray")))
                previous_section = item.section
            content.append(" " * left)
            available: int = max(columns - left - 2, 1)
            current: str = _truncate_right(item.current, max(available // 2, 1)) if item.current else ""
            label_width: int = max(available - len(current) - (3 if current else 0), 1)
            label: Text = Text(f"{POINTER} " if index == self._selected else "  ", style="brand_accent")
            label.append(
                _truncate_right(item.label, label_width),
                style="brand_accent" if index == self._selected else "white_bold",
            )
            content.append_text(mark_inert(label))
            if current:
                content.append_text(mark_inert(Text(" · ", style="gray")))
                content.append(current, style="gray")
            mark_row(content, index)
            content.append("\n")
        if has_below:
            content.append(" " * left)
            content.append_text(mark_inert(Text("↓ więcej\n", style="gray")))
        if back is not None:
            selected_back: bool = self._selected == len(self._items) - 1
            content.append(" " * left)
            back_label: Text = Text(f"{POINTER} " if selected_back else "  ", style="brand_accent")
            back_label.append(
                _truncate_right(back.label, max(columns - left - 2, 1)),
                style="brand_accent" if selected_back else "white_bold",
            )
            content.append_text(mark_inert(back_label))
            mark_row(content, len(self._items) - 1)
            content.append("\n")
        self._append_feedback(content, left, columns)
        hint: str = _MENU_HINT
        if self._items and self._items[self._selected].key.startswith("setting:"):
            hint = _SETTING_HINT
        described: str = "" if self._recipe is None else _RECIPE_DESCRIPTIONS[self._recipe]
        if self._mal_open and self._mal is not None:
            steps: dict[str, str] = {row.key: row.help for row in self._mal.rows()}
            described = steps.get(self._items[self._selected].key, "") if self._items else ""
        if described and rows >= _RECIPE_DESCRIPTION_MIN_ROWS:
            hint = described + "\n" + hint
        return self._finish(content, hint, columns, rows)

    def _render_output(self, columns: int, rows: int) -> Text:
        reset_index: int = len(_PRODUCTS)
        back_index: int = reset_index + 1
        start, end = _visible_window(
            ("",) * back_index,
            min(self._selected, reset_index),
            self._offset,
            max(rows - 7 - _STATUS_ROWS, 1),
            follow_cursor=self._follow_cursor,
        )
        self._offset = start
        self._visible_count = end - start
        has_above: bool = start > 0
        has_below: bool = end < back_index
        body_rows: int = end - start + int(has_above) + int(has_below) + 6 + _STATUS_ROWS
        labels: tuple[_MenuItem, ...] = tuple(_MenuItem("", label) for _product, label in _PRODUCTS)
        actions: tuple[_MenuItem, ...] = (
            _MenuItem("", _RESET_LABEL),
            _MenuItem("", _BACK_LABEL),
        )
        left: int = _menu_left_padding(columns, (*labels, *actions))
        content: Text = Text("\n" * max((max(rows - 1, 1) - body_rows) // 2, 0))
        content.append_text(_centered_title("WYNIK", columns))
        content.append("\n\n")
        if has_above:
            content.append(" " * left + "↑ więcej\n", style="gray")
        for index, (product, label) in enumerate(_PRODUCTS[start : min(end, reset_index)], start=start):
            content.append(" " * left)
            content.append(f"{POINTER} " if index == self._selected else "  ", style="brand_accent")
            content.append("● " if product in self._output_products else "○ ", style="brand_accent")
            content.append(
                _truncate_right(label, max(columns - left - 4, 1)),
                style="brand_accent" if index == self._selected else "white_bold",
            )
            mark_row(content, index, opens=False)
            content.append("\n")
        if has_below:
            content.append(" " * left + "↓ więcej\n", style="gray")
        visible_actions: tuple[tuple[int, str], ...] = ((back_index, _BACK_LABEL),)
        if start <= reset_index < end:
            visible_actions = ((reset_index, _RESET_LABEL), *visible_actions)
        for index, label in visible_actions:
            content.append(" " * left)
            content.append(f"{POINTER} " if self._selected == index else "  ", style="brand_accent")
            content.append(
                _truncate_right(label, max(columns - left - 2, 1)),
                style="brand_accent" if self._selected == index else "white_bold",
            )
            mark_row(content, index)
            content.append("\n")
        self._append_feedback(mark_inert(content), left, columns)
        hint: str = _MENU_HINT if self._selected >= reset_index else _MULTI_HINT
        if self._selected < reset_index and self._output_products == {_PRODUCTS[self._selected][0]}:
            hint = "Esc wróć"
        return self._finish(content, hint, columns, rows)

    def _render_editor(self, columns: int, rows: int, editor: _Editor) -> Text:
        start, end, body_rows = _editor_window(
            tuple(option.group for option in editor.options),
            editor.selected,
            editor.offset,
            rows,
        )
        editor.offset = start
        editor.visible_count = end - start
        visible: tuple[_Option, ...] = editor.options[start:end]
        has_above: bool = bool(editor.options) and start > 0
        has_below: bool = bool(editor.options) and end < len(editor.options)
        width: int = max([len(editor.title), *(len(option.label) + 4 for option in visible)], default=20)
        left: int = max((columns - min(width, columns)) // 2, 0)
        content: Text = Text("\n" * max((max(rows - 1, 1) - body_rows) // 2, 0))
        content.append_text(_centered_title(editor.title, columns))
        content.append("\n\n")
        if editor.options:
            if has_above:
                content.append(" " * left)
                content.append("↑ więcej\n", style="gray")
            previous_group: str = ""
            for index, option in enumerate(visible, start=start):
                if option.group and option.group != previous_group:
                    content.append(" " * left)
                    content.append(f"{_truncate_right(option.group, max(columns - left, 1))}\n", style="gray")
                    previous_group = option.group
                content.append(" " * left)
                content.append(f"{POINTER} " if index == editor.selected else "  ", style="brand_accent")
                content.append(f"{_option_marker(editor, option, index)} ", style="brand_accent")
                option_width: int = max(columns - left - 4, 1)
                content.append(
                    _truncate_right(option.label, option_width),
                    style="brand_accent" if index == editor.selected else "white_bold",
                )
                mark_row(content, index, opens=editor.kind is not _EditorKind.CONFIRM)
                content.append("\n")
            if has_below:
                content.append(" " * left)
                content.append("↓ więcej\n", style="gray")
            mark_inert(content)
        else:
            _append_editor_buffer(mark_inert(content), editor, columns, left)
        self._append_feedback(content, left, columns)
        hint: str = _INPUT_HINT if not editor.options else _MARK_HINT if _stores_marked(editor) else _SELECT_HINT
        if editor.kind is _EditorKind.MULTI_SELECT:
            hint = _MULTI_SELECT_HINT
        elif editor.action is _EditorAction.UPDATE_CLIENT_ID:
            hint = _CLIENT_ID_HINT
        elif editor.kind is _EditorKind.VOICE:
            hint = _VOICE_EDIT_HINT if editor.current_value else _VOICE_HINT
        elif editor.kind is _EditorKind.PASSWORD:
            hint = _SECRET_HINT
        elif editor.action is _EditorAction.SELECT_CUSTOM_MODEL:
            hint = "ID modelu · Enter zatwierdź · Esc anuluj"
        return self._finish(content, hint, columns, rows)

    def _finish(self, content: Text, hint: str, columns: int, rows: int) -> Text:
        if self._busy:
            hint = "Esc anuluj"
        lines: list[Text] = list(content.split("\n", allow_blank=True))
        feedback: Text = lines[-2]
        feedback = feedback[len(feedback.plain) - len(feedback.plain.lstrip()) :]
        return with_footer(Text("\n").join(lines[:-2]), (feedback, hint), columns, rows)

    def _append_feedback(self, content: Text, left: int, columns: int) -> None:
        # The row is always spent, empty or not: a status appearing between two key
        # presses must never move the list under the cursor.
        if self._feedback is None:
            content.append("\n")
            return
        feedback: str = self._feedback.text
        available: int = max(columns - left, 1)
        if self._discard_armed and len(feedback) > available:
            compact: str = "Ctrl+C: porzuć · inny klawisz: zostań"
            feedback = compact if available >= len(compact) else "Ctrl+C: porzuć zmianę"
            if self._pending is None and self._owner_reload_pending:
                feedback = "Zapisano · Ctrl+C: wróć"
        content.append(" " * left)
        content.append(_truncate_right(feedback, available), style=self._feedback.style)
        content.append("\n")


def _required_spec(specs: dict[str, SettingSpec], setting_id: str) -> SettingSpec:
    try:
        return specs[setting_id]
    except KeyError as error:
        msg = f"Required product setting is absent: {setting_id}"
        raise ValueError(msg) from error


def _required_connection(connection: _Connection | None) -> _Connection:
    if connection is None:
        msg = "Connection action requires an active connection"
        raise ValueError(msg)
    return connection


def _connection_by_key(key: str) -> _Connection:
    for connection in _CONNECTIONS:
        if connection.key == key:
            return connection
    msg = f"Unknown connection key: {key}"
    raise ValueError(msg)


def _selected_option(options: tuple[_Option, ...], current: str) -> int:
    return next((index for index, option in enumerate(options) if option.value == current), 0)


def _value_action(spec: SettingSpec) -> _EditorAction:
    """Return the persistence path a value of *spec* travels: preferences or the preset."""
    if spec.scope is SettingScope.AUTO_PRESET:
        return _EditorAction.UPDATE_PRESET
    if spec.scope is SettingScope.RECIPE:
        return _EditorAction.UPDATE_RECIPE
    return _EditorAction.UPDATE_SETTING


def _preset_draft(preset: AutoPreset) -> AutoPresetDraft:
    """Wrap one validated preset as the draft the facade accepts for saving."""
    return AutoPresetDraft(
        preset_id=preset.preset_id,
        name=preset.name,
        products=preset.products,
        subtitle_source_policy=preset.subtitle_source_policy,
        translation_action=preset.translation_action,
        source_subtitle_language=preset.source_subtitle_language,
        subtitle_output_format=preset.subtitle_output_format,
    )


def _selected_model_option(options: tuple[_Option, ...], provider_id: str, model_id: str) -> int:
    return next(
        (
            index
            for index, option in enumerate(options)
            if option.provider_id == provider_id and option.value == model_id
        ),
        0,
    )


def _field_label(setting_id: str, label: str, tts_engine: str) -> str:
    if setting_id == "tts_profile.concurrency" and tts_engine == "elevenreader":
        return "Odcinków jednocześnie"
    return label


def _field_title(setting_id: str, tts_engine: str = "") -> str:
    labels: dict[str, str] = {
        field_id: label
        for field_id, label, _section in (
            *_GENERAL_FIELDS,
            *_SUBTITLE_FIELDS,
            *_DOWNLOAD_FIELDS,
            *_TRANSLATION_FIELDS,
            *_TTS_FIELDS,
            *_CONNECTION_FIELDS,
            *(item for recipe in _RECIPE_FIELDS.values() for item in recipe),
        )
    }
    return _field_label(setting_id, labels.get(setting_id, setting_id), tts_engine).upper()


def _choice_label(setting_id: str, value: str) -> str:
    if setting_id.endswith(".translation_action"):
        return {"auto": "Automatycznie", "translate": "Zawsze tłumacz", "do_not_translate": "Nie tłumacz"}[value]
    if setting_id == "translate.text_result":
        return {"text": "TXT · zachowaj akapity", "subtitles": "SRT · czasy robocze, bez synchronizacji"}[value]
    if setting_id == "audiobook.timeline":
        return {"continuous": "Ciągłe · przerwy 0,3 s", "source_times": "Zachowaj czasy SRT"}[value]
    if setting_id in {"translation_engine", "tts_engine"}:
        return _ENGINE_LABELS.get(value, value)
    if (setting_id, value) in _CHOICE_LABELS:
        return _CHOICE_LABELS[(setting_id, value)]
    return value.replace("_", " ").strip().title()


def _asks_for_the_engine_default(setting_id: str, value: SettingValue) -> bool:
    """Report whether the stored value asks for a default instead of naming one."""
    if value is None:
        return True
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return value == 0 and setting_id in _ZERO_MEANS_DEFAULT


def _format_value(spec: SettingSpec, value: SettingValue) -> str:
    setting_id: str = spec.setting_id
    if _asks_for_the_engine_default(setting_id, value):
        return "domyślnie"
    if isinstance(value, bool):
        return "tak" if value else "nie"
    if isinstance(value, int | float):
        number: str = f"{value:g}" if isinstance(value, float) else str(value)
        return f"{number}{_VALUE_SUFFIXES.get(setting_id, '')}"
    if isinstance(value, str):
        return _format_text(spec, value)
    if isinstance(value, frozenset):
        # A set has no order, so the row sorts it to read the same on every refresh.
        return _format_collection(setting_id, sorted(value, key=str))
    return _format_collection(setting_id, value) if isinstance(value, tuple) else str(value)


def _format_text(spec: SettingSpec, value: str) -> str:
    if spec.setting_id == _FONT_FILE_SETTING:
        return Path(value).name or "brak"
    # Free text such as a language code is shown as typed; only a choice has a label.
    return _choice_label(spec.setting_id, value) if spec.allowed_values else value


def _format_collection(setting_id: str, value: Iterable[object]) -> str:
    if setting_id == _VOICES_SETTING_ID:
        return ", ".join(_voice_alias(item) for item in value) or "brak"
    return ", ".join(_CHOICE_LABELS.get((setting_id, str(item)), str(item)) for item in value) or "brak"


def _session_status(record: SessionRecord | None) -> str:
    if record is None:
        return "nie sprawdzono"
    state: str = "zalogowano" if record.signed_in else "nie zalogowano"
    return f"{state} · {record.checked_at.astimezone():%d.%m %H:%M}"


def _cleanup_label(record: SessionRecord) -> str:
    left: list[str] = []
    if record.delete_document:
        left.append("dokument wgrany przez AniShift")
    if record.restore is not None:
        left.append("zmieniony głos")
    return "Na koncie mógł zostać " + " i ".join(left)


def _voice_alias(voice: object) -> str:
    return voice.alias if isinstance(voice, CustomVoiceSetting) else str(voice)


def _format_input(value: SettingValue) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, (tuple, frozenset)):
        return ", ".join(str(item) for item in value)
    return str(value)


def _model_group_label(group_id: str) -> str:
    labels: dict[str, str] = {
        "anthropic": "ANTHROPIC",
        "deepseek": "DEEPSEEK",
        "gemini": "GOOGLE GEMINI",
        "openai": "OPENAI",
        "openai_compatible": "OPENAI-COMPATIBLE",
        "openrouter": "OPENROUTER",
        "palantir:openai_responses": "PALANTIR FOUNDRY · OPENAI",
        "palantir:anthropic_messages": "PALANTIR FOUNDRY · ANTHROPIC",
        "palantir:google_generate": "PALANTIR FOUNDRY · GOOGLE",
        "palantir:xai_responses": "PALANTIR FOUNDRY · XAI",
    }
    return labels.get(group_id, group_id.upper())


def _connection_status(status: EnvironmentSettingStatus | None) -> str:
    if status is None or not status.is_configured:
        return "brak"
    return "skonfigurowane · system" if status.is_system_override else "skonfigurowane"


def _menu_title(category: _Category | None, connection: _Connection | None) -> str:
    if connection is not None:
        return connection.label.upper()
    titles: dict[_Category | None, str] = {
        None: "USTAWIENIA",
        _Category.GENERAL: "OGÓLNE",
        _Category.DOWNLOAD: "POBIERANIE",
        _Category.SUBTITLES: "NAPISY",
        _Category.TRANSLATION: "TŁUMACZENIE",
        _Category.TTS: "LEKTOR",
        _Category.CONNECTIONS: "POŁĄCZENIA",
        _Category.OUTPUT: "WYNIK",
        _Category.AUTO: "AUTO",
    }
    return titles[category]


def _scope_title(scope: str) -> str:
    if scope.startswith("recipe:"):
        return _RECIPE_LABELS[scope.removeprefix("recipe:")].upper()
    if scope == _ROOT_SCOPE:
        return _ROOT_SCOPE_TITLE
    if scope == _VOICES_SCOPE:
        return _VOICES_TITLE
    return _menu_title(_Category(scope), None)


def _centered_title(title: str, columns: int) -> Text:
    shown: Text = Text(_truncate_right(title, max(columns, 1)), style="white_bold")
    shown.pad_left((columns - shown.cell_len) // 2)
    return shown


def _menu_left_padding(columns: int, items: tuple[_MenuItem, ...]) -> int:
    width: int = max(
        (len(item.label) + len(item.current) + (3 if item.current else 0) + 2 for item in items), default=1
    )
    return max((columns - min(width, columns)) // 2, 0)


def _sectioned_row_count(sections: tuple[str, ...]) -> int:
    rows: int = len(sections)
    previous: str = ""
    for section in sections:
        if section and section != previous:
            rows += 1
            previous = section
    return rows


def _numeric_step(spec: SettingSpec) -> float:
    """Return the increment one arrow press applies to a numeric field."""
    span: float | None = None
    if spec.minimum is not None and spec.maximum is not None:
        span = float(spec.maximum) - float(spec.minimum)
    if spec.value_type in {SettingValueType.INTEGER, SettingValueType.OPTIONAL_INTEGER}:
        return _COARSE_INTEGER_STEP if span is not None and span > _COARSE_INTEGER_SPAN else 1
    if span is not None and span <= _FINE_FLOAT_SPAN:
        return _FINE_FLOAT_STEP
    if span is not None and span <= _MEDIUM_FLOAT_SPAN:
        return _COARSE_FLOAT_STEP
    return _COARSE_FLOAT_STEP


def _snapped_number(current: float, step: float, direction: int) -> float:
    """Return the neighbouring value that sits on the step grid."""
    if step <= 1:
        return current + direction * step
    grid: float = current / step
    target: float = math.floor(grid) + 1 if direction > 0 else math.ceil(grid) - 1
    return target * step


def _stepped_number(spec: SettingSpec, current: SettingValue, direction: int) -> tuple[SettingValue] | None:
    """Wrap the neighbouring number, or return ``None`` when the field cannot step."""
    optional: bool = spec.value_type in {
        SettingValueType.OPTIONAL_INTEGER,
        SettingValueType.OPTIONAL_FLOAT,
    }
    integral: bool = spec.value_type in {SettingValueType.INTEGER, SettingValueType.OPTIONAL_INTEGER}
    step: float = _numeric_step(spec)
    if current is None:
        start: SettingValue = spec.default if spec.default is not None else spec.minimum
        if not isinstance(start, (int, float)) or isinstance(start, bool):
            return None
        return (int(start) if integral else round(float(start), 2),)
    if not isinstance(current, (int, float)) or isinstance(current, bool):
        return None
    raw: float = _snapped_number(float(current), step, direction)
    if spec.minimum is not None and raw < float(spec.minimum):
        if optional:
            return (None,)
        return (int(spec.minimum) if integral else float(spec.minimum),)
    if spec.maximum is not None and raw > float(spec.maximum):
        raw = float(spec.maximum)
    return (round(raw) if integral else round(raw, 2),)


def _stepped_choice(spec: SettingSpec, current: SettingValue, direction: int) -> tuple[SettingValue] | None:
    """Wrap the neighbouring allowed value, never wrapping past either end."""
    values: tuple[SettingValue, ...] = spec.allowed_values
    if not values:
        return None
    texts: list[str] = [str(value) for value in values]
    try:
        position: int = texts.index(str(current))
    except ValueError:
        position = 0
    target: int = min(max(position + direction, 0), len(values) - 1)
    if target == position:
        return None
    return (values[target],)


def _stepped_value(spec: SettingSpec, current: SettingValue, direction: int) -> tuple[SettingValue] | None:
    """Wrap the value one arrow press away, or return ``None`` when arrows do not apply."""
    if spec.value_type is SettingValueType.BOOLEAN:
        return (not current if isinstance(current, bool) else True,)
    if spec.value_type in {SettingValueType.STRING_LIST, SettingValueType.STRING_SET, SettingValueType.OBJECT_LIST}:
        return None
    if spec.allowed_values:
        return _stepped_choice(spec, current, direction)
    if spec.value_type in {
        SettingValueType.INTEGER,
        SettingValueType.OPTIONAL_INTEGER,
        SettingValueType.FLOAT,
        SettingValueType.OPTIONAL_FLOAT,
    }:
        return _stepped_number(spec, current, direction)
    return None


def _append_editor_buffer(content: Text, editor: _Editor, columns: int, left: int) -> None:
    content.append(" " * left)
    content.append_text(mark_inert(Text(f"{POINTER} ", style="brand_accent")))
    content.append_text(editor.input.render(max(columns - left - 4, 1), masked=editor.input.secret))
    content.append("\n")


def _navigate_editor(editor: _Editor, key: str) -> bool:
    """Move an editor cursor for one navigation key, reporting whether it applied."""
    length: int = len(editor.options)
    if not length:
        return False
    stride: int = max(editor.visible_count - 1, 1)
    if key in {"up", "backtab"}:
        editor.selected = (editor.selected - 1) % length
    elif key in {"down", "tab"}:
        editor.selected = (editor.selected + 1) % length
    elif key == "pageup":
        editor.selected = max(editor.selected - stride, 0)
    elif key == "pagedown":
        editor.selected = min(editor.selected + stride, length - 1)
    elif key == "home":
        editor.selected = 0
    elif key == "end":
        editor.selected = length - 1
    else:
        return False
    return True


def _option_marker(editor: _Editor, option: _Option, index: int) -> str:
    """Return the filled or hollow marker one editor row shows."""
    if editor.kind is _EditorKind.CONFIRM:
        return "●" if index == editor.selected else "○"
    if editor.kind is _EditorKind.MULTI_SELECT:
        return "●" if option.value in editor.selected_values else "○"
    return "●" if _option_mark(editor, option) == editor.current_value else "○"


def _option_mark(editor: _Editor, option: _Option) -> str:
    return f"{option.provider_id}\x1f{option.value}" if editor.action is _EditorAction.SELECT_MODEL else option.value


def _stores_marked(editor: _Editor) -> bool:
    if editor.kind is not _EditorKind.SELECT:
        return False
    if editor.action is _EditorAction.SELECT_MODEL:
        return bool(editor.options[editor.selected].provider_id)
    return editor.action in {
        _EditorAction.UPDATE_SETTING,
        _EditorAction.UPDATE_PRESET,
        _EditorAction.UPDATE_RECIPE,
        _EditorAction.UPDATE_ENVIRONMENT,
    }


def _window_end(sections: tuple[str, ...], start: int, row_budget: int) -> int:
    """Return the first index past the rows that still fit below ``start``."""
    used: int = int(start > 0)
    previous: str = ""
    end: int = start
    while end < len(sections):
        section: str = sections[end]
        cost: int = 1 + int(bool(section) and section != previous)
        if used + cost + int(end + 1 < len(sections)) > row_budget:
            break
        used += cost
        previous = section or previous
        end += 1
    return max(end, start + 1)


def _last_window_start(sections: tuple[str, ...], row_budget: int) -> int:
    """Find the earliest row of a full final page, including section headers."""
    start: int = len(sections) - 1
    used: int = 0
    first_section: str = ""
    for index in range(len(sections) - 1, -1, -1):
        section: str = sections[index]
        used += 1 + int(bool(section) and section != first_section)
        if used + int(index > 0) > row_budget:
            break
        start = index
        first_section = section or first_section
    return start


def _visible_window(
    sections: tuple[str, ...],
    cursor: int,
    offset: int,
    row_budget: int,
    *,
    follow_cursor: bool,
) -> tuple[int, int]:
    """Return the visible slice for one scroll offset, honouring section labels."""
    if not sections:
        return 0, 0
    offset = min(max(offset, 0), _last_window_start(sections, row_budget))
    if not follow_cursor:
        return offset, _window_end(sections, offset, row_budget)
    cursor = min(max(cursor, 0), len(sections) - 1)
    offset = min(offset, cursor)
    end: int = _window_end(sections, offset, row_budget)
    while cursor >= end and offset < len(sections) - 1:
        offset += 1
        end = _window_end(sections, offset, row_budget)
    return offset, end


def _editor_window(
    groups: tuple[str, ...],
    selected: int,
    offset: int,
    rows: int,
) -> tuple[int, int, int]:
    row_budget: int = max(rows - 6 - _STATUS_ROWS, 1)
    start, end = _visible_window(groups, selected, offset, row_budget, follow_cursor=True)
    visible_groups: tuple[str, ...] = groups[start:end]
    option_rows: int = _sectioned_row_count(visible_groups) if visible_groups else 1
    body_rows: int = option_rows + int(start > 0) + int(end < len(groups)) + 4 + _STATUS_ROWS
    return start, end, body_rows


def _truncate_right(value: str, width: int) -> str:
    if len(value) <= width:
        return value
    if width <= 1:
        return "…"
    return f"{value[: width - 1]}…"


def _truncate_left(value: str, width: int) -> str:
    if len(value) <= width:
        return value
    if width <= 1:
        return "…"
    return f"…{value[-(width - 1) :]}"
