from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, Final

import pytest
from conftest import HANG_GUARD_S
from download_support import serving, silent, status

from anishift.config.user_settings import UserSettings
from anishift.setup import fonts
from anishift.setup.installer import ResourceResult

_NETWORK_FAULT: Final[str] = 'Post "https://api.github.com/graphql": dial tcp: connectex: przekroczono limit czasu'


def _prepare(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, settings: UserSettings, *errors: str) -> dict[str, Any]:
    seen: dict[str, Any] = {"saved": None, "commands": []}
    answers: list[str] = [*errors]

    def _run(helper: list[str], *, stderr: IO[bytes], **_: object) -> subprocess.CompletedProcess[bytes]:
        command: list[str] = helper[3:]
        seen["commands"].append(command)
        if answers:
            stderr.write(answers.pop(0).encode())
            return subprocess.CompletedProcess(command, 1)
        font: Path = Path(command[4] if command[0] == "gh" else command[2]) / fonts.DIALOGUE_FONT
        font.parent.mkdir(parents=True, exist_ok=True)
        font.write_bytes(b"font")
        return subprocess.CompletedProcess(command, 0)

    def _update(current: UserSettings, change: Callable[[UserSettings], None]) -> UserSettings:
        change(settings)
        seen["saved"] = settings
        return settings

    monkeypatch.setattr(fonts, "external_dir", lambda: tmp_path)
    monkeypatch.setattr(fonts, "RETRY_WAITS_S", (0.0, 0.0, 0.0))
    monkeypatch.setattr(shutil, "which", lambda name: f"C:/tools/{name}.exe")
    monkeypatch.setattr(subprocess, "run", _run)
    monkeypatch.setattr(fonts, "load_user_settings", lambda: settings)
    monkeypatch.setattr(fonts, "update_user_settings", _update)
    return seen


def _linked_clone(tmp_path: Path, url: str) -> None:
    root: str = str(tmp_path / "fonts")
    subprocess.run(["git", "init", "--quiet", root], check=True)  # noqa: S603, S607
    subprocess.run(["git", "-C", root, "remote", "add", "origin", url], check=True)  # noqa: S603, S607


@pytest.mark.unit
def test_install_fonts_clones_the_repository_and_chooses_its_dialogue_font(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings())

    result = fonts.install_fonts()

    assert result.outcome == "installed"
    assert seen["commands"][0][:3] == ["gh", "repo", "clone"]
    assert seen["saved"].dialogue_font_file == str(tmp_path / "fonts" / fonts.DIALOGUE_FONT)


@pytest.mark.unit
def test_install_fonts_updates_an_existing_clone_and_keeps_a_chosen_font(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "fonts" / ".git").mkdir(parents=True)
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(dialogue_font_file="C:/own.ttf"))

    result = fonts.install_fonts()

    assert result.outcome == "installed"
    assert seen["commands"][0][3:5] == ["pull", "--ff-only"]
    assert seen["saved"] is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "error",
    [
        "To get started with GitHub CLI, please run:  gh auth login",
        "HTTP 401: Bad credentials (https://api.github.com/graphql)",
        "GraphQL: Could not resolve to a Repository with the name 'MattyMroz/fonts'. (repository)",
        "fatal: unable to access 'https://github.com/x.git/': The requested URL returned error: 403",
        "fatal: Not possible to fast-forward, aborting.",
    ],
)
def test_install_fonts_skips_at_once_without_access_to_the_repository(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: str
) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(), error)

    result = fonts.install_fonts()

    assert (result.outcome, result.detail) == ("skipped", "font repository not available to this account")
    assert len(seen["commands"]) == 1
    assert seen["saved"] is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "error",
    [
        _NETWORK_FAULT,
        "error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com",
        "HTTP 502: 502 Bad Gateway (https://api.github.com/graphql)",
        "fatal: unable to access 'https://github.com/x.git/': Could not resolve host: github.com",
        "fatal: unable to access 'https://github.com/x.git/': The requested URL returned error: 429",
        "error: RPC failed; curl 56 Recv failure: Connection was reset\nfatal: early EOF",
    ],
)
def test_install_fonts_repeats_a_clone_broken_by_the_network(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: str
) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(), error, error)

    result = fonts.install_fonts()

    assert result.outcome == "installed"
    assert len(seen["commands"]) == 3
    assert [path.name for path in tmp_path.iterdir()] == ["fonts"]


@pytest.mark.unit
def test_install_fonts_does_not_wait_past_its_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(), _NETWORK_FAULT)
    monkeypatch.setattr(fonts, "RETRY_WAITS_S", (2 * HANG_GUARD_S,))
    monkeypatch.setattr(fonts, "_TIMEOUT_S", HANG_GUARD_S)

    result = fonts.install_fonts()

    assert result.detail == "font repository not reached because of a network fault"
    assert len(seen["commands"]) == 1


@pytest.mark.unit
def test_install_fonts_leaves_no_partial_clone_after_its_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _prepare(monkeypatch, tmp_path, UserSettings())

    def _stop(helper: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        (Path(helper[7]) / ".git").mkdir(parents=True)
        raise subprocess.TimeoutExpired(helper, 1.0)

    monkeypatch.setattr(subprocess, "run", _stop)

    result = fonts.install_fonts()

    assert (result.outcome, result.detail) == ("skipped", "font repository timed out")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.unit
def test_install_fonts_keeps_a_folder_that_is_not_its_clone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    own: Path = tmp_path / "fonts" / "own.ttf"
    own.parent.mkdir()
    own.write_bytes(b"own")
    _prepare(monkeypatch, tmp_path, UserSettings())

    result = fonts.install_fonts()

    assert result.outcome == "skipped"
    assert result.detail.startswith("font repository could not be saved")
    assert [path.name for path in tmp_path.rglob("*")] == ["fonts", "own.ttf"]


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
@pytest.mark.parametrize(
    ("code", "requests", "detail"),
    [
        (503, 4, "font repository not reached because of a network fault"),
        (404, 1, "font repository not available to this account"),
    ],
)
def test_install_fonts_tells_a_busy_server_from_a_missing_repository(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, code: int, requests: int, detail: str
) -> None:
    monkeypatch.setattr(fonts, "external_dir", lambda: tmp_path)
    monkeypatch.setattr(fonts, "RETRY_WAITS_S", (0.0, 0.0, 0.0))

    with serving(status(code)) as host:
        _linked_clone(tmp_path, host.url)
        result = fonts.install_fonts()

    assert result.detail == detail
    assert host.requests == requests


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32" or shutil.which("git") is None, reason="Windows job ownership and git")
def test_install_fonts_ends_git_and_its_children_when_the_server_falls_silent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    results: list[ResourceResult] = []
    monkeypatch.setattr(fonts, "external_dir", lambda: tmp_path)
    monkeypatch.setattr(fonts, "_TIMEOUT_S", 3.0)

    with serving(silent) as host:
        _linked_clone(tmp_path, host.url)
        setup: threading.Thread = threading.Thread(target=lambda: results.append(fonts.install_fonts()), daemon=True)
        setup.start()
        setup.join(HANG_GUARD_S)

        assert [result.detail for result in results] == ["font repository timed out"]
        assert host.everyone_left()


@pytest.mark.unit
def test_install_fonts_skips_when_the_tool_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _prepare(monkeypatch, tmp_path, UserSettings())
    monkeypatch.setattr(shutil, "which", lambda name: None)

    assert fonts.install_fonts().outcome == "skipped"
