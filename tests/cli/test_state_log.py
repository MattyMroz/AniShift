from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Final

import pytest
from conftest import HANG_GUARD_S
from rich.cells import cell_len
from rich.text import Text
from test_panel_keys import _FIXTURES, _Probe

from anishift.cli.interactive import state as state_module
from anishift.cli.interactive import state_log
from anishift.cli.interactive.pointer import CRUMB_SEPARATOR, Click, ClickKind, TextPoint, click_at
from anishift.cli.interactive.state import StateController, StateResult
from anishift.cli.interactive.state_log import LogTail

pytestmark = pytest.mark.unit


_COLUMNS: Final[int] = 140

_TABS: Final[dict[str, str]] = {
    "titles": "Anime",
    "episodes": "Anime",
    "subscriptions": "Subskrypcje",
    "processing_download": "Przetwarzanie",
    "history": "Przetwarzanie",
    "library": "Biblioteka",
    "library_details": "Biblioteka",
}


def _line(message: str, level: str = "INFO") -> bytes:
    record: dict[str, object] = {
        "elapsed": {"repr": "0:00:13.161466", "seconds": 13.161466},
        "exception": None,
        "extra": {"logger_name": "anishift.services.catalog.anilist", "entries": 49},
        "file": {"name": "anilist.py", "path": "anilist.py"},
        "function": "library_graph",
        "level": {"icon": "ℹ️", "name": level, "no": 20},
        "line": 255,
        "message": message,
        "module": "anilist",
        "name": "anishift.services.catalog.anilist",
        "process": {"id": 32212, "name": "MainProcess"},
        "thread": {"id": 45592, "name": "anishift-owner-io_0"},
        "time": {"repr": "2026-11-30 17:38:44.824722+01:00", "timestamp": 1796056724.824722},
    }
    return json.dumps({"text": f"{message}\n", "record": record}).encode() + b"\n"


def _append(path: Path, *messages: str) -> None:
    with path.open("ab") as file:
        file.write(b"".join(_line(message) for message in messages))


def _until(condition: Callable[[], bool]) -> None:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.fixture
def log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path: Path = tmp_path / "anishift.log.jsonl"
    monkeypatch.setattr(state_module, "log_path", lambda: path)
    monkeypatch.setattr(state_log, "_POLL_S", 0.01)
    return path


@pytest.fixture
def build(monkeypatch: pytest.MonkeyPatch, log: Path) -> Iterator[Callable[[str], _Probe]]:
    del log
    monkeypatch.setattr(StateController, "_watch", lambda self: None)
    built: list[StateController] = []

    def make(name: str) -> _Probe:
        probe: _Probe = _FIXTURES[name](monkeypatch)
        built.append(probe.panel)
        probe.panel.render(_COLUMNS, 30)
        return probe

    yield make
    for panel in built:
        panel.close()
        panel._thread.join(HANG_GUARD_S)


def _opened(probe: _Probe, *, text: str = "") -> str:
    assert probe.panel.handle_key("text:l") is StateResult.CONTINUE
    tail: LogTail | None = probe.panel._log
    assert tail is not None
    _until(lambda: (entries := tail.entries()) is not None and text in "".join(entry.plain for entry in entries))
    return probe.panel.render(_COLUMNS, 30).plain


def _crumb(frame: str) -> str:
    return next(line.strip() for line in frame.splitlines() if line.strip().endswith("Log"))


@pytest.mark.parametrize("name", sorted(_TABS))
def test_l_opens_the_log_over_every_panel_tab(build: Callable[[str], _Probe], log: Path, name: str) -> None:
    _append(log, "Library graph lookup completed")
    probe: _Probe = build(name)

    frame: str = _opened(probe, text="Library graph lookup completed")

    assert probe.panel.breadcrumb() == ("Log",)
    assert _crumb(frame) == "Log"
    assert CRUMB_SEPARATOR not in _crumb(frame)
    assert "| anishift.services.catalog.anilist | Library graph lookup completed" in frame
    assert "Esc wróć" in frame


def test_a_click_on_the_shown_tab_closes_the_log(build: Callable[[str], _Probe], log: Path) -> None:
    _append(log, "Library graph lookup completed")
    probe: _Probe = build("subscriptions")
    _opened(probe, text="Library graph lookup completed")

    frame: Text = probe.panel.render(_COLUMNS, 30)
    lines: list[str] = frame.plain.split("\n")
    row: int = next(index for index, line in enumerate(lines) if "Subskrypcje" in line and "Biblioteka" in line)

    assert click_at(frame, TextPoint(row, lines[row].index("Subskrypcje"))) == Click(ClickKind.KEY, key="escape")


@pytest.mark.parametrize("key", ["escape", "backspace", "interrupt", "text:l", "text:L"])
@pytest.mark.parametrize("name", ["titles", "subscriptions", "processing_download", "library"])
def test_escape_or_l_closes_the_log_back_to_the_same_tab_frame(
    build: Callable[[str], _Probe], log: Path, name: str, key: str
) -> None:
    _append(log, "Library graph lookup completed")
    probe: _Probe = build(name)
    before: str = probe.panel.render(_COLUMNS, 30).plain
    _opened(probe)

    assert probe.panel.handle_key(key) is StateResult.CONTINUE

    assert probe.panel._log is None
    assert probe.panel.render(_COLUMNS, 30).plain == before


def test_tab_closes_the_log_and_switches_the_tab(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("subscriptions")
    _opened(probe)

    probe.panel.handle_key("tab")

    assert probe.panel._log is None
    assert probe.panel._tab == state_module._Tab.PROGRESS


def test_l_typed_in_a_text_field_is_text_not_the_log_key(build: Callable[[str], _Probe]) -> None:
    query: _Probe = build("query")
    library: _Probe = build("library")
    library.panel.handle_key("text:/")

    for probe in (query, library):
        probe.panel.handle_key("text:l")

    assert query.panel._log is None
    assert library.panel._log is None
    assert query.anime._query.endswith("l")
    assert library.panel._library_input is not None
    assert library.panel._library_input.text.endswith("l")


def test_l_inside_the_help_opens_the_log_instead(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("subscriptions")
    probe.panel.handle_key("text:?")

    _opened(probe)

    assert not probe.panel._help


def test_log_lines_look_like_the_logger_console_and_errors_take_the_error_color(
    build: Callable[[str], _Probe], log: Path
) -> None:
    with log.open("ab") as file:
        file.write(
            _line("Library graph lookup completed")
            + _line("Library covers slow", "WARNING")
            + _line("Library covers failed", "ERROR")
            + _line("Library covers read", "DEBUG")
        )
    probe: _Probe = build("subscriptions")
    _opened(probe, text="Library covers read")

    frame: Text = probe.panel.render(_COLUMNS, 30)
    lines: list[Text] = [line for line in frame.split("\n") if "Library" in line.plain]
    error: Text = lines[2]
    start: int = error.plain.index("ERROR")

    assert [line.plain.strip() for line in lines] == [
        "17:38:44.824 | ℹ  INFO     | anishift.services.catalog.anilist | Library graph lookup completed",
        "17:38:44.824 | ⚠  WARNING  | anishift.services.catalog.anilist | Library covers slow",
        "17:38:44.824 | ❌ ERROR    | anishift.services.catalog.anilist | Library covers failed",
        "17:38:44.824 | 🔍 DEBUG    | anishift.services.catalog.anilist | Library covers read",
    ]
    assert all(chr(0xFE0F) not in line.plain for line in lines)
    assert len({cell_len(line.plain[: line.plain.index("| anishift")]) for line in lines}) == 1
    assert any(span.start <= start < span.end and str(span.style) == "bright_red bold" for span in error.spans)


def test_a_missing_log_says_it_is_empty(build: Callable[[str], _Probe]) -> None:
    probe: _Probe = build("library")

    frame: str = _opened(probe)

    assert "Log jest pusty" in frame


def test_log_tail_reads_only_the_end_of_a_large_file(log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state_log, "_TAIL_BYTES", 2000)
    _append(log, *(f"Entry number {index:03d}" for index in range(100)))
    tail: LogTail = LogTail(log, lambda: None)

    _until(lambda: tail.entries() is not None)
    tail.close()
    entries: tuple[Text, ...] = tail.entries() or ()

    assert 0 < len(entries) < 10
    assert entries[-1].plain.endswith("Entry number 099")
    assert all("Entry number 000" not in entry.plain for entry in entries)


def test_log_tail_keeps_the_last_500_entries(log: Path) -> None:
    _append(log, *(f"Entry number {index:03d}" for index in range(600)))
    tail: LogTail = LogTail(log, lambda: None)

    _until(lambda: tail.entries() is not None)
    tail.close()
    entries: tuple[Text, ...] = tail.entries() or ()

    assert len(entries) == 500
    assert entries[0].plain.endswith("Entry number 100")
    assert entries[-1].plain.endswith("Entry number 599")


def test_log_tail_skips_broken_and_unfinished_lines(log: Path) -> None:
    log.write_bytes(b"not json\n" + b'{"record": {"message": 1}}\n' + _line("Kept") + _line("Cut")[:40])
    tail: LogTail = LogTail(log, lambda: None)

    _until(lambda: tail.entries() is not None)
    tail.close()

    assert [entry.plain.rsplit("| ", 1)[-1] for entry in tail.entries() or ()] == ["Kept"]


def test_unpaired_markup_shows_literally_and_the_log_keeps_following(build: Callable[[str], _Probe], log: Path) -> None:
    with log.open("ab") as file:
        file.write(_line("Before") + _line("[/x]") + _line("[red]x[/blue]", "ERROR"))
    probe: _Probe = build("subscriptions")
    _opened(probe, text="[red]x[/blue]")

    _append(log, "After")
    _until(lambda: "After" in probe.panel.render(_COLUMNS, 30).plain)

    frame: Text = probe.panel.render(_COLUMNS, 30)
    shown: list[Text] = [line for line in frame.split("\n") if "anishift.services.catalog.anilist" in line.plain]
    error: Text = shown[2]
    start: int = error.plain.index("[red]")
    assert [line.plain.rsplit("| ", 1)[-1] for line in shown] == ["Before", "[/x]", "[red]x[/blue]", "After"]
    assert "ERROR" in error.plain
    assert any(span.start <= start < span.end and str(span.style) == "bold italic bright_red" for span in error.spans)


def test_log_tail_opens_the_file_only_when_its_size_changes(log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[Path] = []
    checked: list[Path] = []
    path_type: type[Path] = type(log)
    real_open: Callable[..., object] = path_type.open
    real_stat: Callable[..., object] = path_type.stat

    def counted_open(self: Path, *args: Any, **kwargs: Any) -> object:
        if self == log and args[:1] == ("rb",):
            opened.append(self)
        return real_open(self, *args, **kwargs)

    def counted_stat(self: Path, *args: Any, **kwargs: Any) -> object:
        if self == log:
            checked.append(self)
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(path_type, "open", counted_open)
    monkeypatch.setattr(path_type, "stat", counted_stat)
    _append(log, "First entry")
    tail: LogTail = LogTail(log, lambda: None)
    _until(lambda: tail.entries() is not None)
    reads: int = len(opened)
    checks: int = len(checked)

    _until(lambda: len(checked) >= checks + 5)
    unchanged: int = len(opened)
    _append(log, "Second entry")
    _until(lambda: "Second entry" in "".join(entry.plain for entry in tail.entries() or ()))
    tail.close()

    assert reads == 1
    assert unchanged == reads
    assert len(opened) > reads


def test_a_failing_read_says_so_in_the_log_view(
    build: Callable[[str], _Probe], log: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(data: bytes, *, cut: bool) -> tuple[Text, ...]:
        raise RuntimeError("broken read")

    monkeypatch.setattr(state_log, "_tail_entries", failing)
    _append(log, "First entry")
    probe: _Probe = build("library")

    frame: str = _opened(probe)

    assert "Nie mogę odczytać logu" in frame


def test_a_failed_read_is_retried_without_a_size_change(log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real: Callable[..., tuple[Text, ...]] = state_log._tail_entries
    failures: list[int] = []

    def failing_once(data: bytes, *, cut: bool) -> tuple[Text, ...]:
        if not failures:
            failures.append(len(data))
            raise RuntimeError("broken read")
        return real(data, cut=cut)

    monkeypatch.setattr(state_log, "_tail_entries", failing_once)
    _append(log, "First entry")
    size: int = log.stat().st_size
    tail: LogTail = LogTail(log, lambda: None)

    _until(lambda: "First entry" in "".join(entry.plain for entry in tail.entries() or ()))
    tail.close()

    assert failures == [size]
    assert log.stat().st_size == size
    assert tail.problem() == ""


def test_new_entries_appear_in_the_open_log_by_themselves(build: Callable[[str], _Probe], log: Path) -> None:
    _append(log, "First entry")
    probe: _Probe = build("processing_download")
    changed: threading.Event = threading.Event()
    probe.panel._invalidate = changed.set
    _opened(probe, text="First entry")
    changed.clear()

    _append(log, "Second entry")
    assert changed.wait(HANG_GUARD_S)
    _until(lambda: "Second entry" in probe.panel.render(_COLUMNS, 30).plain)

    frame: list[str] = probe.panel.render(_COLUMNS, 30).plain.splitlines()
    assert frame.index(next(line for line in frame if "First entry" in line)) < frame.index(
        next(line for line in frame if "Second entry" in line)
    )


def test_scrolling_the_log_holds_its_lines_until_end_follows_again(build: Callable[[str], _Probe], log: Path) -> None:
    _append(log, *(f"Entry number {index:03d}" for index in range(60)))
    probe: _Probe = build("library")
    frame: str = _opened(probe, text="Entry number 059")
    assert "Entry number 059" in frame
    assert "Entry number 000" not in frame

    probe.panel.handle_key("home")
    top: str = probe.panel.render(_COLUMNS, 30).plain
    _append(log, "Entry number 060")
    tail: LogTail | None = probe.panel._log
    assert tail is not None
    _until(lambda: "Entry number 060" in "".join(entry.plain for entry in tail.entries() or ()))

    assert "Entry number 000" in top
    assert "Entry number 059" not in top
    assert probe.panel.render(_COLUMNS, 30).plain == top
    probe.panel.handle_key("end")
    assert "Entry number 060" in probe.panel.render(_COLUMNS, 30).plain
    probe.panel.scroll(-1)
    assert "Entry number 060" not in probe.panel.render(_COLUMNS, 30).plain
    for _step in range(30):
        probe.panel.handle_key("down")
    assert probe.panel._log_top is None
