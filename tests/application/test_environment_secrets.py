from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from conftest import memory_settings_store
from loguru import logger as loguru_logger

from anishift.application import runtime
from anishift.application import service as service_module
from anishift.application.handlers import ExecutionHandlers
from anishift.application.inspection import InspectedSourceGroup, WorkspaceInspector
from anishift.application.planning import ExecutionPlan, ProcessingOrderPolicy, RunSettingsSnapshot
from anishift.application.scheduler_contracts import TaskHandler
from anishift.application.service import AppService
from anishift.bootstrap import AppContext, create_app_service
from anishift.config.presets import default_preset_file
from anishift.config.settings import Settings
from anishift.config.user_settings import UserSettings
from anishift.errors import ConfigError, ErrorCode
from anishift.services.media import DefaultMediaProbe


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in tuple(os.environ):
        if name.startswith("ANISHIFT_"):
            monkeypatch.delenv(name, raising=False)


def _unused_handlers(
    run_root: Path,
    plan: ExecutionPlan,
    source_groups: Mapping[str, InspectedSourceGroup],
) -> TaskHandler:
    del run_root, plan, source_groups
    raise AssertionError("Editing secrets must not execute a plan")


def _service(tmp_path: Path, env_file: Path | None) -> AppService:
    return AppService(
        workspace_root=tmp_path,
        settings=Settings(_env_file=None),
        user_settings=UserSettings(),
        inspector=WorkspaceInspector(DefaultMediaProbe()),
        handler_factory=_unused_handlers,
        preset_loader=default_preset_file,
        preset_saver=lambda value: None,
        settings_store=memory_settings_store(lambda value: None),
        env_file=env_file,
    )


def _snapshot() -> RunSettingsSnapshot:
    return RunSettingsSnapshot(
        translation_profile_id="deepl",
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


def test_update_secret_writes_prefixed_environment_key(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    service.update_secret("gemini_api_keys", "gemini-value")

    assert env_file.read_text(encoding="utf-8") == 'ANISHIFT_GEMINI_API_KEYS="gemini-value"\n'


def test_update_secret_refuses_non_secret_unknown_and_preference_ids(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    with pytest.raises(ConfigError, match="Unknown environment secret") as non_secret:
        service.update_secret("openai_compatible_base_url", "https://example.invalid")
    with pytest.raises(ConfigError, match="Unknown environment secret"):
        service.update_secret("nonexistent_api_key", "value")
    with pytest.raises(ConfigError, match="Unknown environment secret"):
        service.update_secret("translation_engine", "deepl")

    assert non_secret.value.context.code is ErrorCode.CONFIG_INVALID
    assert not env_file.exists()


def test_update_secret_never_exposes_the_value_in_errors_logs_or_results(tmp_path: Path) -> None:
    protected: str = "sentinel-secret-must-not-appear"
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)
    captured: list[str] = []
    handler_id: int = loguru_logger.add(captured.append, format="{message} {extra}", level="DEBUG")
    try:
        service.update_secret("gemini_api_keys", protected)
        with pytest.raises(ConfigError) as rejected:
            service.update_secret("nonexistent_api_key", protected)
    finally:
        loguru_logger.remove(handler_id)

    statuses: Mapping[str, bool] = service.reload_environment()

    assert captured
    assert all(protected not in message for message in captured)
    assert protected not in str(rejected.value)
    assert protected not in repr(rejected.value)
    assert protected not in repr(rejected.value.context)
    assert protected not in repr(statuses)
    assert statuses["gemini_api_keys"] is True


def test_update_secret_preserves_comments_unrelated_keys_and_newline_style(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    env_file.write_bytes(b"# secrets\r\nANISHIFT_DEEPL_API_KEY=deepl\r\n")
    service: AppService = _service(tmp_path, env_file)

    service.update_secret("gemini_api_keys", "gemini")

    assert env_file.read_bytes() == (
        b'# secrets\r\nANISHIFT_DEEPL_API_KEY=deepl\r\nANISHIFT_GEMINI_API_KEYS="gemini"\r\n'
    )
    assert service.reload_environment()["deepl_api_key"] is True


def test_update_secret_clears_with_empty_value_and_removes_with_none(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    env_file.write_text("ANISHIFT_DEEPL_API_KEY=deepl\n", encoding="utf-8")
    service: AppService = _service(tmp_path, env_file)

    service.update_secret("gemini_api_keys", "gemini")
    service.update_secret("gemini_api_keys", "")

    assert "ANISHIFT_GEMINI_API_KEYS=\n" in env_file.read_text(encoding="utf-8")
    assert service.reload_environment()["gemini_api_keys"] is False

    service.update_secret("gemini_api_keys", None)
    remaining: str = env_file.read_text(encoding="utf-8")

    assert "ANISHIFT_GEMINI_API_KEYS" not in remaining
    assert "ANISHIFT_DEEPL_API_KEY=deepl" in remaining
    assert service.reload_environment()["gemini_api_keys"] is False


def test_reload_environment_flips_missing_to_configured(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    before: Mapping[str, bool] = service.reload_environment()
    service.update_secret("deepl_api_key", "deepl-value")
    after: Mapping[str, bool] = service.reload_environment()

    assert before["deepl_api_key"] is False
    assert after["deepl_api_key"] is True
    assert after["gemini_api_keys"] is False
    assert service.environment_statuses()["deepl_api_key"] is True


def test_reload_environment_adopts_external_file_edits(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    assert service.environment_statuses()["openai_compatible_base_url"] is False

    env_file.write_text("ANISHIFT_OPENAI_COMPATIBLE_BASE_URL=https://example.invalid\n", encoding="utf-8")

    assert service.reload_environment()["openai_compatible_base_url"] is True


def test_a_task_starting_after_a_secret_change_reads_the_reloaded_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env_file: Path = tmp_path / ".env"
    monkeypatch.setattr(service_module, "env_path", lambda: env_file)
    context = AppContext(
        settings=Settings(_env_file=env_file),
        user_settings=UserSettings(),
        workspace_root=tmp_path,
    )
    service: AppService = create_app_service(context)
    observed: list[str] = []
    original: Callable[[Settings, RunSettingsSnapshot], object] = runtime._translation_setup

    def spy(settings: Settings, snapshot: RunSettingsSnapshot) -> object:
        observed.append(settings.deepl_api_key)
        return original(settings, snapshot)

    monkeypatch.setattr(runtime, "_translation_setup", spy)
    handlers: object = service._handler_factory(tmp_path / "run-1", ExecutionPlan((), (), (), ()), {})
    assert isinstance(handlers, ExecutionHandlers)
    service.update_secret("deepl_api_key", "fresh-deepl-key")
    handlers.translation(_snapshot())

    assert observed == ["fresh-deepl-key"]
    assert context.settings.deepl_api_key == ""


def test_reload_environment_defaults_to_the_repository_env_file(tmp_path: Path) -> None:
    service: AppService = _service(tmp_path, None)

    statuses: Mapping[str, bool] = service.reload_environment()

    assert "deepl_api_key" in statuses
    assert "openai_compatible_base_url" in statuses


def test_api_keys_are_added_in_order_and_listed_only_by_count(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    service.add_api_key("gemini_api_keys", " private ")
    service.add_api_key("gemini_api_keys", "business")
    service.add_api_key("gemini_api_keys", "private")

    assert env_file.read_text(encoding="utf-8") == 'ANISHIFT_GEMINI_API_KEYS="private,business"\n'
    assert service.api_key_count("gemini_api_keys") == 2
    assert service.current_settings().gemini_api_keys == ("private", "business")


def test_removing_api_keys_keeps_the_order_and_drops_the_variable_when_empty(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    env_file.write_text("ANISHIFT_DEEPL_API_KEY=deepl\nANISHIFT_OPENAI_API_KEYS=a,b,c\n", encoding="utf-8")
    service: AppService = _service(tmp_path, env_file)
    service.reload_environment()

    service.remove_api_key("openai_api_keys", 1)
    assert service.current_settings().openai_api_keys == ("a", "c")

    service.remove_api_key("openai_api_keys", 0)
    service.remove_api_key("openai_api_keys", 0)

    assert env_file.read_text(encoding="utf-8") == "ANISHIFT_DEEPL_API_KEY=deepl\n"
    assert service.api_key_count("openai_api_keys") == 0


@pytest.mark.parametrize("key", ["", "   ", "one,two"])
def test_an_empty_or_comma_joined_api_key_is_refused(tmp_path: Path, key: str) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    with pytest.raises(ConfigError) as refused:
        service.add_api_key("gemini_api_keys", key)

    assert refused.value.context.code is ErrorCode.CONFIG_INVALID
    assert not env_file.exists()


def test_key_lists_refuse_single_key_secrets_and_missing_positions(tmp_path: Path) -> None:
    env_file: Path = tmp_path / ".env"
    service: AppService = _service(tmp_path, env_file)

    with pytest.raises(ConfigError):
        service.add_api_key("deepl_api_key", "deepl")
    with pytest.raises(ConfigError):
        service.remove_api_key("gemini_api_keys", 0)
    assert not env_file.exists()
