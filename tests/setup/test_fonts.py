from __future__ import annotations

import shutil
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, Final
from unittest.mock import Mock

import pytest
from conftest import HANG_GUARD_S
from download_support import serving, silent, status

from anishift.config.user_settings import UserSettings
from anishift.setup import fonts
from anishift.setup.installer import ResourceResult

_NETWORK_FAULT: Final[str] = 'Post "https://api.github.com/graphql": dial tcp: connectex: przekroczono limit czasu'

_OCCUPIED: Final[str] = "external/fonts holds something else than the font repository; move it away to get the fonts"


def _prepare(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, settings: UserSettings, *errors: str, code: int = 1
) -> dict[str, Any]:
    seen: dict[str, Any] = {"saved": None, "commands": [], "limits": []}
    answers: list[str] = [*errors]

    def _run(
        helper: list[str], *, stderr: IO[bytes], timeout: float, **_: object
    ) -> subprocess.CompletedProcess[bytes]:
        command: list[str] = helper[3:]
        seen["commands"].append(command)
        seen["limits"].append(timeout)
        time.sleep(0.01)
        error: str = answers.pop(0) if answers else ""
        if error:
            stderr.write(error.encode())
            return subprocess.CompletedProcess(command, code)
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


def _junction(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi  # noqa: PLC0415

        _winapi.CreateJunction(str(target), str(link))


def _git(*arguments: str) -> None:
    subprocess.run(["git", *arguments], check=True)  # noqa: S603, S607


def _linked_clone(tmp_path: Path, url: str) -> None:
    root: str = str(tmp_path / "fonts")
    _git("init", "--quiet", root)
    _git("-C", root, "remote", "add", "origin", url)


@pytest.mark.unit
def test_install_fonts_clones_the_repository_and_chooses_its_dialogue_font(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings())

    result = fonts.install_fonts()

    assert result.outcome == "installed"
    assert seen["commands"][0][:3] == ["gh", "repo", "clone"]
    assert Path(seen["commands"][0][4]).parent == tmp_path
    assert seen["saved"].dialogue_font_file == str(tmp_path / "fonts" / fonts.DIALOGUE_FONT)


@pytest.mark.unit
def test_install_fonts_updates_an_existing_clone_and_keeps_a_chosen_font(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "fonts" / ".git").mkdir(parents=True)
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(dialogue_font_file="C:/own.ttf"))

    result = fonts.install_fonts()

    assert result.outcome == "installed"
    assert [command[3] for command in seen["commands"]] == ["fetch", "merge"]
    assert "--ff-only" in seen["commands"][1]
    assert seen["saved"] is None


@pytest.mark.unit
def test_install_fonts_finishes_an_update_that_outlasts_the_network_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lock: Path = tmp_path / "fonts" / ".git" / "index.lock"
    lock.parent.mkdir(parents=True)
    _prepare(monkeypatch, tmp_path, UserSettings(dialogue_font_file="C:/own.ttf"))
    monkeypatch.setattr(fonts, "_TIMEOUT_S", 5.0)

    def _run(helper: list[str], *, timeout: float, **_: object) -> subprocess.CompletedProcess[bytes]:
        writes_files: bool = bool({"pull", "merge"} & set(helper))
        if writes_files and timeout < 60.0:
            lock.touch()
            raise subprocess.TimeoutExpired(helper, timeout)
        return subprocess.CompletedProcess(helper, 0)

    monkeypatch.setattr(subprocess, "run", _run)

    result = fonts.install_fonts()

    assert (result.outcome, lock.exists()) == ("installed", False), result.detail


@pytest.mark.unit
def test_install_fonts_gives_all_attempts_one_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(), _NETWORK_FAULT, _NETWORK_FAULT)

    fonts.install_fonts()

    first, second, third = seen["limits"]
    assert first > second > third


@pytest.mark.unit
@pytest.mark.parametrize(
    "error",
    [
        "HTTP 401: Bad credentials (https://api.github.com/graphql)",
        "GraphQL: Could not resolve to a Repository with the name 'MattyMroz/fonts'. (repository)",
        "fatal: unable to access 'https://github.com/x.git/': The requested URL returned error: 403",
        "fatal: could not read Username for 'https://github.com': terminal prompts disabled",
        "remote: Repository not found.\nfatal: repository 'https://github.com/x.git/' not found",
    ],
)
def test_install_fonts_skips_without_access_to_the_repository(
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
        "To get started with GitHub CLI, please run:  gh auth login",
        "gh: To use GitHub CLI in a GitHub Actions workflow, set the GH_TOKEN environment variable.",
    ],
)
def test_install_fonts_reads_the_sign_in_code_of_gh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: str
) -> None:
    _prepare(monkeypatch, tmp_path, UserSettings(), error, code=4)

    assert fonts.install_fonts().detail == "font repository not available to this account"


@pytest.mark.unit
@pytest.mark.parametrize(
    "error",
    [
        "error: Unable to create 'C:/x/external/fonts/.git/index.lock': File exists.",
        "error: Your local changes to the following files would be overwritten by merge:\n\tvideo/a.ttf\nAborting",
        "fatal: Not possible to fast-forward, aborting.",
        "HTTP 403: API rate limit exceeded for user ID 1. (https://api.github.com/graphql)",
    ],
)
@pytest.mark.parametrize("before", [(), ("",)], ids=["fetch", "merge"])
def test_install_fonts_names_the_code_and_a_command_when_the_reason_is_another(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: str, before: tuple[str, ...]
) -> None:
    (tmp_path / "fonts" / ".git").mkdir(parents=True)
    _prepare(monkeypatch, tmp_path, UserSettings(), *before, error, code=7)
    log: Mock = Mock()
    monkeypatch.setattr(fonts, "logger", log)

    result = fonts.install_fonts()

    assert result.outcome == "skipped"
    assert result.detail == "git ended with code 7; run `git -C external/fonts pull --ff-only` to see why"
    assert {"tool": "git", "code": 7} in [call.kwargs for call in log.warning.call_args_list]


@pytest.mark.unit
def test_install_fonts_names_a_clone_command_that_keeps_the_fonts_in_their_ignored_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _prepare(monkeypatch, tmp_path, UserSettings(), "fatal: unable to write new index file")

    detail: str = fonts.install_fonts().detail

    assert detail == "gh ended with code 1; run `gh repo clone MattyMroz/fonts external/fonts` to see why"


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("git") is None, reason="git unavailable")
def test_install_fonts_is_not_ready_when_the_followed_branch_is_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source: str = str(tmp_path / "source")
    author: tuple[str, ...] = ("-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false")
    monkeypatch.setattr(fonts, "external_dir", lambda: tmp_path)
    _git("init", "--quiet", "--initial-branch=old", source)
    _git("-C", source, *author, "commit", "--quiet", "--allow-empty", "--message=a")
    _git("clone", "--quiet", source, str(tmp_path / "fonts"))
    _git("-C", source, "branch", "--move", "new")

    result: ResourceResult = fonts.install_fonts()

    assert result.outcome == "skipped"
    assert result.detail == "git ended with code 1; run `git -C external/fonts pull --ff-only` to see why"


@pytest.mark.unit
@pytest.mark.parametrize(
    "error",
    [
        "fatal: unable to access 'https://github.com/x.git/': SSL certificate OpenSSL verify result: self-signed",
        "fatal: unable to access 'https://github.com/x.git/': schannel: SEC_E_UNTRUSTED_ROOT (0x80090325) - nieufny",
        'Post "https://api.github.com/graphql": tls: failed to verify certificate: x509: unknown authority',
    ],
)
def test_install_fonts_does_not_repeat_a_clone_with_an_untrusted_certificate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error: str
) -> None:
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings(), error)

    result = fonts.install_fonts()

    assert result.detail == "the certificate of GitHub is not trusted on this computer"
    assert len(seen["commands"]) == 1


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
        "error: RPC failed; curl 28 Operation too slow\nfatal: expected flush after ref listing",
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
        pack: Path = Path(helper[7]) / ".git" / "pack"
        pack.parent.mkdir(parents=True)
        pack.touch()
        pack.chmod(stat.S_IREAD)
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
    seen: dict[str, Any] = _prepare(monkeypatch, tmp_path, UserSettings())

    result = fonts.install_fonts()

    assert (result.outcome, result.detail) == ("skipped", _OCCUPIED)
    assert seen["commands"] == []
    assert [path.name for path in tmp_path.rglob("*")] == ["fonts", "own.ttf"]


@pytest.mark.unit
def test_install_fonts_clones_into_the_place_of_an_empty_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "fonts").mkdir()
    _prepare(monkeypatch, tmp_path, UserSettings())

    assert fonts.install_fonts().outcome == "installed"
    assert (tmp_path / "fonts" / fonts.DIALOGUE_FONT).is_file()


@pytest.mark.integration
@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory junctions")
@pytest.mark.parametrize("files", [("own.ttf",), ()], ids=["filled", "empty"])
def test_install_fonts_keeps_a_junction_to_a_folder_of_the_user(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, files: tuple[str, ...]
) -> None:
    external: Path = tmp_path / "external"
    own: Path = tmp_path / "own"
    external.mkdir()
    own.mkdir()
    for name in files:
        (own / name).write_bytes(b"own")
    _junction(external / "fonts", own)
    seen: dict[str, Any] = _prepare(monkeypatch, external, UserSettings())

    result = fonts.install_fonts()

    assert (external / "fonts").is_junction()
    assert (result.outcome, result.detail) == ("skipped", _OCCUPIED)
    assert seen["commands"] == []
    assert tuple(path.name for path in own.iterdir()) == files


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
