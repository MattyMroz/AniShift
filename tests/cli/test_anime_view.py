from __future__ import annotations

import codecs
import shutil
import subprocess
from dataclasses import replace
from unittest.mock import Mock

import pytest
from prompt_toolkit.data_structures import Point
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from rich.console import Console
from rich.text import Text

from anishift.cli.interactive import anime_clipboard
from anishift.cli.interactive.anime_panel import AnimePanel
from anishift.cli.interactive.anime_state import (
    AnimeRow,
    AnimeScreen,
    AnimeSnapshot,
    AnimeViewState,
    NoticeKind,
)
from anishift.cli.interactive.anime_view import AnimeFrame, notice_lines, render_anime
from anishift.cli.interactive.palette import BRAND_THEME
from anishift.cli.interactive.pointer import POINTER, SELECTION_GAP_STYLE, SELECTION_STYLE, TextCell, TextPoint
from anishift.cli.interactive.prompts import _WheelControl
from anishift.cli.interactive.text_input import TextInput

pytestmark = pytest.mark.unit


def rows() -> tuple[AnimeRow, ...]:
    return (
        AnimeRow("one", "Zażółć 日本語", number="1", date="01.09.2026"),
        AnimeRow("three", "A Promise", number="3", date="15.09.2026"),
        AnimeRow("special", "Special", number="7.5", date="16.09.2026"),
        AnimeRow("future", "Next", number="8", eligible=False, status="Przed emisją"),
    )


def panel() -> tuple[AnimePanel, Mock, Mock]:
    action: Mock = Mock()
    clipboard: Mock = Mock(return_value=True)
    state: AnimeViewState = AnimeViewState(screen=AnimeScreen.EPISODES, title="Slime", items=rows())
    return AnimePanel(state, action, lambda: 10.0, clipboard), action, clipboard


def first_row(view: AnimePanel, width: int = 80) -> int:
    return render_anime(view.state.snapshot(), width, 24, 0).first_row


@pytest.mark.parametrize("width", [50, 80, 120])
def test_selection_and_results_preserve_row_positions_and_footer(width: int) -> None:
    view: AnimePanel
    view, _, _ = panel()
    before: list[str] = view.frame(width, 24).plain.splitlines()
    top: int = first_row(view, width)
    view.handle("space")
    view.handle("down")
    view.handle("space")
    selected: list[str] = view.frame(width, 24).plain.splitlines()
    summary: int = next(index for index, line in enumerate(selected) if "Zaznaczone: 2 (1, 3)" in line)
    assert summary >= top + len(rows())
    assert first_row(view, width) == top
    assert "Zaż" in before[top]
    assert "Zaż" in selected[top]
    view.searching(("one", "three"))
    busy: str = view.frame(width, 24).plain
    assert "⠋ Szukam" in busy
    assert "Zlecam" not in busy
    view.result("one", admitted=True, status="Zlecono")
    assert view.state.selected == {"three"}
    assert view.state.searching == {"three"}
    assert "Zlecono" in view.frame(width, 24).plain.splitlines()[top]
    assert before[-1] == selected[-1]
    assert all(Text(line).cell_len == width for line in selected)
    assert len(selected) == len(before) == 24


@pytest.mark.parametrize("screen", [AnimeScreen.ENTRIES, AnimeScreen.SUBSCRIPTIONS, AnimeScreen.LIBRARY])
def test_a_title_cut_by_the_blank_after_its_star_stands_whole_under_the_table(screen: AnimeScreen) -> None:
    for length in range(20, 60):
        title: str = "Magical★" + "x" * length + "END"
        frame: AnimeFrame = render_anime(AnimeSnapshot(screen, "", items=(AnimeRow("1", title),)), 80, 24, 0)
        assert "END" in frame.text.plain, length


def test_space_all_range_and_batch_download_use_exact_keys() -> None:
    view: AnimePanel
    action: Mock
    view, action, _ = panel()
    view.handle("text:a")
    assert view.state.selected == {"one", "three", "special"}
    view.handle("text:a")
    assert not view.state.selected
    view.handle("text:z")
    view.handle("paste:1,7.5")
    view.handle("enter")
    assert view.state.selected == {"one", "special"}
    view.handle("text:d")
    action.assert_called_once_with("download", ("one", "special"))
    view.handle("text:z")
    view.handle("paste:99")
    view.handle("enter")
    assert view.state.selected == {"one", "special"}
    assert view.state.range_input is not None


def mouse(view: AnimePanel, kind: MouseEventType, x: int, y: int) -> None:
    view.mouse(MouseEvent(Point(x, y), kind, MouseButton.LEFT, frozenset()))


@pytest.mark.parametrize("width", [50, 80, 120])
@pytest.mark.parametrize("query", ["", "slime", "日本e\u0301"])
def test_query_keeps_the_classic_heading_and_prompt_box_without_a_context_line(width: int, query: str) -> None:
    state: AnimeViewState = AnimeViewState(query=TextInput(query), query_focused=True)
    frame: AnimeFrame = render_anime(state.snapshot(width), width, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()
    row: int = frame.first_row
    assert lines[row - 2].index("ANIME") == (width - len("ANIME")) // 2
    assert not "".join(lines[: row - 2]).strip()
    assert not lines[row - 1].strip()
    left: int = max((width - min(max(len(query) + 3, 32), width)) // 2, 0)
    assert lines[row][left : left + 2] == f"{POINTER} "
    assert not lines[row][:left].strip()
    field: Text = state.query.render(width - left - 3, focused=True)
    cells: tuple[TextCell, ...] = tuple(cell for cell in frame.cells if cell.point.row == row)
    assert cells[0].point.column == left + 2
    assert "".join(cell.text for cell in cells) == field.plain
    assert frame.selected_text((TextPoint(row, left), TextPoint(row, width - 1))) == query
    assert any(span.style == "reverse" for span in frame.text.spans)


@pytest.mark.parametrize("key", ["interrupt", "text:c", "text:C"])
def test_multiline_mouse_copy_excludes_chrome_and_retains_unicode(key: str) -> None:
    view: AnimePanel
    action: Mock
    clipboard: Mock
    view, action, clipboard = panel()
    view.frame(80, 24)
    top: int = first_row(view)
    mouse(view, MouseEventType.MOUSE_DOWN, 0, 0)
    mouse(view, MouseEventType.MOUSE_MOVE, 79, top + 4)
    mouse(view, MouseEventType.MOUSE_UP, 79, top + 4)
    highlighted: Text = view.frame(80, 24)
    painted: dict[object, set[str]] = {
        style: {highlighted.plain[span.start : span.end] for span in highlighted.spans if span.style == style}
        for style in (SELECTION_STYLE, SELECTION_GAP_STYLE)
    }
    assert painted[SELECTION_STYLE]
    assert all(len(value) == 1 for value in painted[SELECTION_STYLE] if value.isspace())
    assert painted[SELECTION_GAP_STYLE]
    assert all(value.isspace() for value in painted[SELECTION_GAP_STYLE])
    view.handle(key)
    value: str = clipboard.call_args.args[0]
    assert "Zażółć 日本語" in value
    assert "A Promise" in value
    assert "\n" in value
    assert view.state.notice == "Skopiowano zaznaczenie"
    assert not any(token in value for token in ("[Anime]", "[ ]", "[x]", ">", "+---", "Subskrypcje"))
    action.assert_not_called()


def test_click_clears_mouse_selection_and_unselected_interrupt_returns() -> None:
    view: AnimePanel
    action: Mock
    clipboard: Mock
    view, action, clipboard = panel()
    view.frame(80, 24)
    top: int = first_row(view)
    mouse(view, MouseEventType.MOUSE_DOWN, 13, top)
    mouse(view, MouseEventType.MOUSE_UP, 22, top + 1)
    mouse(view, MouseEventType.MOUSE_DOWN, 13, top + 1)
    mouse(view, MouseEventType.MOUSE_UP, 13, top + 1)
    assert view.state.selection is None
    view.handle("text:c")
    assert view.state.cursor == 1
    assert not view.state.selected
    clipboard.assert_called_once_with(rows()[1].copy_text)
    assert view.state.notice == "Skopiowano wiersz"
    view.handle("interrupt")
    action.assert_called_once_with("back", ())


def dragged() -> tuple[AnimePanel, Mock, Mock]:
    view, action, clipboard = panel()
    view.frame(80, 24)
    top: int = first_row(view)
    mouse(view, MouseEventType.MOUSE_DOWN, 0, top)
    mouse(view, MouseEventType.MOUSE_MOVE, 79, top + 1)
    mouse(view, MouseEventType.MOUSE_UP, 79, top + 1)
    view.frame(80, 24)
    return view, action, clipboard


def right_press(view: AnimePanel) -> None:
    view.mouse(MouseEvent(Point(0, 0), MouseEventType.MOUSE_DOWN, MouseButton.RIGHT, frozenset()))


def test_a_right_press_copies_the_dragged_text_like_the_copy_key_and_drops_the_selection() -> None:
    keyed, _keyed_action, keyed_clipboard = dragged()
    view, action, clipboard = dragged()

    keyed.handle("copy")
    right_press(view)

    assert clipboard.call_args_list == keyed_clipboard.call_args_list
    assert "A Promise" in clipboard.call_args.args[0]
    assert view.state.selection is None
    assert view.state.notice == "Skopiowano zaznaczenie"
    assert not any(span.style == SELECTION_STYLE for span in view.frame(80, 24).spans)
    action.assert_not_called()


def test_a_right_press_without_a_selection_copies_nothing_and_never_goes_back() -> None:
    view, action, clipboard = panel()
    view.frame(80, 24)
    view.handle("down")

    right_press(view)

    assert view.state.cursor == 1
    assert view.state.selection is None
    clipboard.assert_not_called()
    action.assert_not_called()


def test_cjk_hit_testing_preserves_whole_graphemes_and_columns() -> None:
    snapshot: AnimeSnapshot = AnimeSnapshot(AnimeScreen.EPISODES, "Slime", rows())
    frame: AnimeFrame = render_anime(snapshot, 80, 24, 0)
    japanese: TextCell = next(cell for cell in frame.cells if cell.text == "日")
    selection: tuple[TextPoint, TextPoint] = (japanese.point, TextPoint(japanese.point.row, japanese.point.column + 1))
    assert frame.selected_text(selection) == "日"
    assert frame.text.plain.splitlines()[frame.first_row].index("01.09.2026") < 52
    assert Text(frame.text.plain.splitlines()[frame.first_row]).cell_len == 80


def test_confirmed_status_has_no_temporary_background_style() -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.result("one", admitted=True, status="Zlecono")
    snapshot: AnimeSnapshot = view.state.snapshot()
    first: AnimeFrame = render_anime(snapshot, 80, 24, 10.0)
    expired: AnimeFrame = render_anime(snapshot, 80, 24, 10.41)
    assert first.text.spans == expired.text.spans
    console: Console = Console(theme=BRAND_THEME)
    assert all(first.text.get_style_at_offset(console, index).bgcolor is None for index in range(len(first.text)))
    assert first.text.plain == expired.text.plain
    assert "Zlecono" in expired.text.plain


@pytest.mark.parametrize("width", [50, 80])
def test_release_columns_keep_seeds_and_no_repeat_shortcut(width: int) -> None:
    items: tuple[AnimeRow, ...] = tuple(replace(item, image="1080p", subtitles="EN", seeds="312") for item in rows())
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", items), width, 24, 0)
    header: str = frame.text.plain.splitlines()[frame.first_row - 1]
    assert "Seedy" in header
    assert "312" in frame.text.plain.splitlines()[frame.first_row + 2]
    assert "Jakość" in header
    assert "Pewność" in header
    assert "P ponownie" not in frame.text.plain
    assert all(Text(line).cell_len == width for line in frame.text.plain.splitlines())


@pytest.mark.parametrize("width", [50, 80, 120])
@pytest.mark.parametrize(
    "confidence", ["97%", "68% · niepewne", "inny sezon", "inny wariant montażu", "inny rodzaj materiału"]
)
def test_offer_columns_quality_confidence_last(width: int, confidence: str) -> None:
    item: AnimeRow = AnimeRow(
        "one",
        "[Group] 日本e\u0301 - 04",
        image="1080p",
        subtitles="PL+EN",
        seeds="312",
        quality="69",
        confidence=confidence,
        suggested=True,
        uncertain=confidence == "68% · niepewne",
    )
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", (item,)), width, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()
    header: str = lines[frame.first_row - 1]
    row: str = lines[frame.first_row]
    assert header.rstrip().endswith("Jakość  Pewność")
    assert "69" in row
    assert confidence in row or (width == 50 and row.rstrip().endswith("…"))
    assert "*" in row
    assert ("!" in row) is item.uncertain
    assert all(Text(line).cell_len == width for line in lines)
    copied: str = frame.selected_text((TextPoint(frame.first_row, 0), TextPoint(frame.first_row, width - 1)))
    assert "69" in copied
    assert "*" not in copied
    assert "!" not in copied
    assert item.copy_text.endswith(f"Jakość: 69 · Pewność: {confidence}")
    displayed: str = " ".join(frame.text.plain.split())
    assert "1080p" in displayed
    assert "PL+EN" in displayed
    assert "312" in displayed
    assert confidence in displayed
    if width == 120:
        assert item.title in row


def test_release_size_column_follows_subtitles_and_aligns_sizes_right_at_120_columns() -> None:
    first: AnimeRow = AnimeRow(
        "one",
        "[Group] Slime - 04",
        image="1080p",
        size="1.40 GB",
        audio="JA",
        subtitles="PL",
        seeds="312",
        quality="69",
        confidence="95%",
        detail="zgodny: powód",
    )
    sizes: tuple[str, ...] = ("1.40 GB", "350.2 MiB", "?")
    items: tuple[AnimeRow, ...] = tuple(replace(first, key=str(index), size=size) for index, size in enumerate(sizes))
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", items), 120, 40, 0)
    lines: list[str] = frame.text.plain.splitlines()
    header: str = lines[frame.first_row - 1]
    labels: tuple[str, ...] = ("Wydanie", "Obraz", "Audio", "Napisy", "Rozmiar", "Seedy", "Jakość", "Pewność")
    starts: list[int] = [header.index(label) for label in labels]
    end: int = header.index("Rozmiar") + len("Rozmiar")
    rows_shown: list[str] = lines[frame.first_row : frame.first_row + len(sizes)]
    assert starts == sorted(starts)
    assert all(row[:end].endswith(f" {size}") for row, size in zip(rows_shown, sizes, strict=True))
    assert "rozmiar" not in " ".join(lines[frame.first_row + len(sizes) :])


def test_release_size_column_hides_first_and_moves_to_the_notice_at_100_columns() -> None:
    item: AnimeRow = AnimeRow(
        "one",
        "[SubsPlease] Tensei shitara Slime Datta Ken S4 - 04 (1080p)",
        image="1080p",
        size="350.2 MiB",
        audio="JA",
        subtitles="PL+EN",
        seeds="312",
        quality="69",
        confidence="95%",
    )
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", (item,)), 100, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()
    header: str = lines[frame.first_row - 1]
    assert "Rozmiar" not in header
    assert all(label in header for label in ("Wydanie", "Obraz", "Audio", "Napisy", "Seedy", "Jakość", "Pewność"))
    assert "rozmiar 350.2 MiB" in " ".join(lines[frame.first_row + 1 :])


def release_rows() -> tuple[AnimeRow, ...]:
    base: AnimeRow = AnimeRow(
        "toonshub",
        "[ToonsHub] A Certain Dark Item S01E03 1080p CR WEB-DL AAC2.0 H.264 (Multi-Subs)",
        image="1080p",
        audio="JA+EN+PL+11",
        subtitles="PL+EN+15",
        size="1.4 GB",
        seeds="312",
        quality="70",
        confidence="97%",
    )
    return (
        base,
        replace(
            base,
            key="subsplease",
            title="[SubsPlease] A Certain Dark Item - 03 (1080p) [ABCDEF12].mkv",
            audio="JA",
            subtitles="EN",
            size="349.7 MB",
            seeds="1203",
            quality="40",
        ),
        replace(base, key="erai", audio="JA+?", subtitles="+5", seeds="?", confidence="68% · niepewne"),
        replace(base, key="varyg", audio="JA+ZH+KO+EN+PL+12", subtitles="—", size="1.5 GB", seeds="45"),
        replace(base, key="dub", audio="EN", subtitles="PL", size="700.0 MB", seeds="9", quality="12"),
    )


@pytest.mark.parametrize("width", [80, 100, 120])
def test_release_columns_start_in_the_same_cell_on_every_row(width: int) -> None:
    items: tuple[AnimeRow, ...] = release_rows()
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", items), width, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()
    header: str = lines[frame.first_row - 1]
    shown: list[str] = lines[frame.first_row : frame.first_row + len(items)]
    left: dict[str, list[str]] = {
        "Wydanie": [item.title[:10] for item in items],
        "Obraz": [item.image for item in items],
        "Audio": [item.audio for item in items],
        "Napisy": [item.subtitles for item in items],
        "Pewność": [item.confidence for item in items],
    }
    right: dict[str, list[str]] = {
        "Rozmiar": [item.size for item in items],
        "Seedy": [item.seeds for item in items],
        "Jakość": [item.quality for item in items],
    }
    starts: dict[str, int] = {label: header.index(label) for label in left if label in header}
    ends: dict[str, int] = {label: header.index(label) + len(label) for label in right if label in header}
    assert {"Wydanie", "Pewność"} <= starts.keys()
    assert "Jakość" in ends
    for index, row in enumerate(shown):
        assert all(
            row[start - 1] == " " and row[start:].startswith(left[label][index]) for label, start in starts.items()
        )
        assert all(row[:end].endswith(f" {right[label][index]}") and row[end] == " " for label, end in ends.items())
    assert all(Text(line).cell_len == width for line in lines)


def test_release_columns_keep_their_cells_while_the_list_scrolls() -> None:
    items: tuple[AnimeRow, ...] = (
        *(replace(item, key=f"{item.key}-{copy}") for copy in range(6) for item in release_rows()[:3]),
        release_rows()[3],
    )
    snapshot: AnimeSnapshot = AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", items)
    top: AnimeFrame = render_anime(snapshot, 120, 16, 0)
    bottom: AnimeFrame = render_anime(
        replace(snapshot, cursor=len(items) - 1, offset=len(items) - top.visible), 120, 16, 0
    )
    assert "JA+ZH+KO+EN+PL+12" not in top.text.plain
    assert "JA+ZH+KO+EN+PL+12" in bottom.text.plain
    assert top.text.plain.splitlines()[top.first_row - 1] == bottom.text.plain.splitlines()[bottom.first_row - 1]


@pytest.mark.parametrize("rows_count", [12, 24])
def test_narrow_episode_table_keeps_the_full_state_label(rows_count: int) -> None:
    items: tuple[AnimeRow, ...] = tuple(replace(item, title=item.title * 4) for item in rows())
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items, cursor=3), 50, rows_count, 0)
    lines: list[str] = frame.text.plain.splitlines()
    header: str = lines[frame.first_row - 1]
    assert "Tytuł" in header
    assert "Stan" in header
    assert any("Przed emisją" in line for line in lines[frame.first_row :])
    assert all(Text(line).cell_len == 50 for line in lines)


@pytest.mark.parametrize("height", [12, 24])
def test_hidden_release_columns_follow_cursor_and_remain_copyable_at_fifty_columns(height: int) -> None:
    first: AnimeRow = AnimeRow(
        "one",
        "[Group] Slime - 04 [1080p]",
        image="1080p",
        size="1.40 GB",
        audio="JA",
        subtitles="PL+EN",
        seeds="321",
        quality="69",
        confidence="95% · niepewne",
        detail="Details " * 40,
    )
    second: AnimeRow = replace(first, key="two", image="2160p", audio="?", size="?", subtitles="EN", seeds="?")
    snapshot: AnimeSnapshot = AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", (first, second))
    frame: AnimeFrame = render_anime(snapshot, 50, height, 0)
    next_frame: AnimeFrame = render_anime(replace(snapshot, cursor=1), 50, height, 0)
    lines: list[str] = frame.text.plain.splitlines()
    next_lines: list[str] = next_frame.text.plain.splitlines()
    footer: str = " ".join(" ".join(lines[-5:]).split())
    next_footer: str = " ".join(" ".join(next_lines[-5:]).split())
    assert footer.startswith(f"{first.title} · obraz 1080p")
    assert "audio JA · napisy PL+EN · rozmiar 1.40 GB" in footer
    assert "seedy 321" in footer
    assert "obraz 2160p" in next_footer
    assert "audio ? · napisy EN · rozmiar ? · seedy ?" in next_footer
    assert "Details" not in footer
    assert frame.first_row == next_frame.first_row
    assert lines[frame.first_row - 1] == next_lines[next_frame.first_row - 1]
    assert frame.selected_text((TextPoint(height - 5, 0), TextPoint(height - 3, 49))).startswith(first.title)
    assert all(Text(line).cell_len == 50 for line in lines)


@pytest.mark.parametrize("width", [50, 80])
def test_truncated_release_name_is_shown_in_full_without_moving_the_table(width: int) -> None:
    name: str = "[SubsPlease] Tensei shitara Slime Datta Ken - 01 (1080p) [ABCDEF12].mkv"
    short: AnimeRow = AnimeRow(
        "one", "Short", image="1080p", size="1 GB", subtitles="PL", seeds="312", audio="JA", detail="Szczegóły"
    )
    long: AnimeRow = replace(short, title=name)
    plain: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", (short,)), width, 24, 0)
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.RELEASES, "Wydania", (long,)), width, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()
    assert name not in lines[frame.first_row]
    assert name in " ".join(" ".join(lines[frame.first_row + 1 :]).split())
    assert "Szczegóły" not in frame.text.plain
    assert "Szczegóły" in plain.text.plain or "rozmiar 1 GB" in plain.text.plain
    assert frame.first_row == plain.first_row
    assert all(Text(line).cell_len == width for line in lines)


def test_mouse_callback_is_forwarded_by_shared_terminal_control() -> None:
    callback: Mock = Mock()
    wheel: Mock = Mock()
    control_view: _WheelControl = _WheelControl(wheel, callback, text="test")
    event: MouseEvent = MouseEvent(Point(1, 2), MouseEventType.MOUSE_MOVE, MouseButton.LEFT, frozenset())
    control_view.mouse_handler(event)
    assert callback.call_count == 1
    assert callback.call_args.args[0].position == event.position
    assert callback.call_args.args[0].event_type == event.event_type
    control_view.mouse_handler(MouseEvent(Point(1, 2), MouseEventType.SCROLL_DOWN, MouseButton.NONE, frozenset()))
    wheel.assert_called_once_with(1)


def test_shared_mouse_control_forwards_a_right_press_but_not_its_release() -> None:
    callback: Mock = Mock()
    control_view: _WheelControl = _WheelControl(None, callback, text="test")
    pressed: MouseEvent = MouseEvent(Point(1, 0), MouseEventType.MOUSE_DOWN, MouseButton.RIGHT, frozenset())
    released: MouseEvent = MouseEvent(Point(1, 0), MouseEventType.MOUSE_UP, MouseButton.RIGHT, frozenset())
    assert control_view.mouse_handler(pressed) is None
    assert control_view.mouse_handler(released) is NotImplemented
    assert callback.call_count == 1
    assert callback.call_args.args[0].button is MouseButton.RIGHT


def test_shared_mouse_control_converts_unicode_character_offsets_to_cells() -> None:
    callback: Mock = Mock()
    control_view: _WheelControl = _WheelControl(None, callback, text="日a日b")
    control_view.mouse_handler(MouseEvent(Point(3, 0), MouseEventType.MOUSE_DOWN, MouseButton.LEFT, frozenset()))
    assert callback.call_args.args[0].position == Point(5, 0)


def test_query_selected_ctrl_c_copies_to_windows_before_blur() -> None:
    view: AnimePanel
    action: Mock
    clipboard: Mock
    view, action, clipboard = panel()
    view.show(AnimeScreen.QUERY, "Anime", ())
    view.state.query.reset("Zażółć 日本語")
    view.handle("select-all")
    view.handle("interrupt")
    clipboard.assert_called_once_with("Zażółć 日本語")
    assert view.state.query_focused
    view.handle("right")
    view.handle("interrupt")
    assert not view.state.query_focused
    action.assert_not_called()
    view.handle("interrupt")
    action.assert_called_once_with("back", ())


def test_query_letters_never_invoke_download_or_select_all() -> None:
    view: AnimePanel
    action: Mock
    view, action, _ = panel()
    view.show(AnimeScreen.QUERY, "Anime", ())
    for key in ("text:d", "text:a", "text:z", "text:c"):
        view.handle(key)
    assert view.state.query.text == "dazc"
    action.assert_not_called()


@pytest.mark.parametrize("reverse", [False, True])
def test_selection_direction_does_not_change_copied_text(*, reverse: bool) -> None:
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.EPISODES, "Slime", rows()), 80, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()
    row: int = frame.first_row
    start: TextPoint = TextPoint(row, lines[row].index("Zaż"))
    end: TextPoint = TextPoint(row + 1, lines[row + 1].index("A Promise") + len("A Promise") - 1)
    adjusted: tuple[TextPoint, TextPoint] = (end, start) if reverse else (start, end)
    assert frame.selected_text(adjusted).startswith("Zażółć 日本語")
    assert frame.selected_text(adjusted).endswith("A Promise")


def test_failed_result_keeps_selection_and_has_no_success_flash() -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.state.selected.add("three")
    view.searching(("three",))
    view.result("three", admitted=False, status="Brak pewnego wydania")
    assert view.state.selected == {"three"}
    assert not view.state.flashes
    assert not view.state.searching
    assert view.state.items[1].status == "Brak pewnego wydania"


def test_pending_download_blocks_repeated_download_and_selection_mutations() -> None:
    view: AnimePanel
    action: Mock
    view, action, _ = panel()
    view.state.selected.add("one")
    view.searching(("one",))
    for key in ("text:d", "space", "text:a", "text:z", "text:p"):
        view.handle(key)
    assert view.state.selected == {"one"}
    assert view.state.range_input is None
    action.assert_not_called()


def test_mouse_selection_is_cleared_after_resize_and_scroll() -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.frame(80, 24)
    view.state.selection = (TextPoint(6, 11), TextPoint(7, 20))
    view.frame(50, 24)
    assert view.state.selection is None
    view.state.selection = (TextPoint(6, 11), TextPoint(7, 20))
    view.scroll(1)
    assert view.state.selection is None


def test_clipboard_receives_bom_and_utf16_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    run: Mock = Mock()
    monkeypatch.setattr(shutil, "which", lambda _: "C:/Windows/System32/clip.exe")
    monkeypatch.setattr(subprocess, "run", run)
    value: str = "Zażółć 日本語 😀\nDrugi wiersz"
    assert anime_clipboard.copy_text(value)
    assert run.call_args.kwargs["input"] == codecs.BOM_UTF16_LE + value.encode("utf-16-le")
    assert value not in run.call_args.args[0]
    assert run.call_args.kwargs["timeout"] == 2


def test_clipboard_failure_is_not_reported_as_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _: "clip.exe")
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("clip", 2)))
    assert not anime_clipboard.copy_text("text")


def test_open_range_skips_ineligible_rows_and_keeps_fractional_specials() -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.state.items = (*rows(), AnimeRow("five", "Fifth", number="5"))
    view.handle("text:z")
    view.handle("paste:5-")
    view.handle("enter")
    assert view.state.selected == {"five", "special"}


@pytest.mark.parametrize("key", ["down", "space", "text:z", "enter"])
def test_next_navigation_or_action_clears_one_shot_notice(key: str) -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.handle("text:c")
    view.handle(key)
    assert view.state.notice == ""
    assert view.state.notice_kind is NoticeKind.INFO


@pytest.mark.parametrize("query", [False, True])
def test_c_is_inserted_in_editor_even_with_mouse_selection(*, query: bool) -> None:
    view: AnimePanel
    clipboard: Mock
    view, _, clipboard = panel()
    if query:
        view.show(AnimeScreen.QUERY, "Anime", ())
        view.state.query.reset("ab")
    else:
        view.handle("text:z")
        view.handle("paste:1")
    view.frame(80, 24)
    view.state.selection = (TextPoint(0, 0), TextPoint(23, 79))
    view.handle("text:c")
    editor: TextInput | None = view.state.query if query else view.state.range_input
    assert editor is not None
    assert editor.text.endswith("c")
    clipboard.assert_not_called()


def test_batch_results_are_aggregated_once_and_reset_for_next_batch() -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.searching(("one", "three"))
    view.result("one", admitted=True, status="Zlecono")
    assert view.state.notice == "Zlecono 1"
    assert view.state.snapshot().notice_kind is NoticeKind.SUCCESS
    view.result("three", admitted=False, status="Brak pewnego wydania")
    view.result("one", admitted=True, status="Zlecono")
    assert view.state.notice == "Zlecono 1 · nie zlecono 3 · I wydania"
    assert view.state.snapshot().notice_kind is NoticeKind.WARNING
    view.searching(("special",))
    view.result("special", admitted=True, status="Zlecono")
    assert view.state.notice == "Zlecono 7.5"


def test_frame_removes_expired_flash_deadlines() -> None:
    clock: Mock = Mock(return_value=10.0)
    view: AnimePanel = AnimePanel(AnimeViewState(items=rows()), Mock(), clock)
    view.result("one", admitted=True, status="Zlecono")
    clock.return_value = 10.41
    view.frame(80, 24)
    assert not view.state.flashes
    assert view.state.items[0].status == "Zlecono"


def test_switch_state_discards_old_mouse_map_and_selection() -> None:
    view: AnimePanel
    clipboard: Mock
    view, _, clipboard = panel()
    old: AnimeViewState = view.state
    view.frame(80, 24)
    mouse(view, MouseEventType.MOUSE_DOWN, 11, 5)
    mouse(view, MouseEventType.MOUSE_MOVE, 19, 6)
    new: AnimeViewState = AnimeViewState(screen=AnimeScreen.EPISODES, items=(AnimeRow("new", "New"),))
    view.switch_state(new)
    mouse(view, MouseEventType.MOUSE_UP, 19, 6)
    view.handle("text:c")
    assert old.selection is None
    assert new.selection is None
    clipboard.assert_called_once_with("New")


@pytest.mark.parametrize("button", [MouseButton.NONE, MouseButton.RIGHT, MouseButton.MIDDLE])
def test_unhandled_mouse_events_do_not_read_frame_or_request_redraw(button: MouseButton) -> None:
    callback: Mock = Mock()
    text: Mock = Mock(return_value="text")
    control_view: _WheelControl = _WheelControl(None, callback, text=text)
    event: MouseEvent = MouseEvent(Point(1, 0), MouseEventType.MOUSE_MOVE, button, frozenset())
    assert control_view.mouse_handler(event) is NotImplemented
    callback.assert_not_called()
    text.assert_not_called()


@pytest.mark.parametrize("status", ["", "w emisji", "Zlecono", "Przed emisją"])
def test_footer_is_empty_until_content_needs_explanation(status: str) -> None:
    snapshot: AnimeSnapshot = AnimeSnapshot(
        AnimeScreen.EPISODES, "Slime", (replace(rows()[0], status=status), *rows()[1:])
    )
    assert not render_anime(snapshot, 80, 24, 0).text.plain.splitlines()[-2].strip()
    assert "Zażółć 日本語" in render_anime(snapshot, 50, 24, 0).text.plain.splitlines()[-2]


def test_announcement_uses_existing_gray_for_every_visible_character() -> None:
    snapshot: AnimeSnapshot = AnimeSnapshot(
        AnimeScreen.ENTRIES,
        "Slime",
        (
            AnimeRow("future", "Season 5", date="2027", kind="TV", status="zapowiedź", navigable=False),
            AnimeRow("current", "Season 4", date="2026", kind="TV", status="w emisji"),
        ),
        cursor=1,
    )
    console: Console = Console(theme=BRAND_THEME)
    frame: AnimeFrame = render_anime(snapshot, 80, 24, 0)
    lines: list[Text] = list(frame.text.split("\n"))
    row: int = frame.first_row
    assert all(
        lines[row].get_style_at_offset(console, index).color == BRAND_THEME.styles["gray"].color
        for index, character in enumerate(lines[row].plain)
        if not character.isspace()
    )
    assert "\u276f" not in lines[row].plain
    assert lines[row + 1].plain.lstrip().startswith("\u276f")


def _blank_margins(lines: list[str], columns: int) -> tuple[int, int, int, int]:
    occupied: list[int] = [index for index, line in enumerate(lines) if line.strip()]
    keys: int = len(lines)
    while keys - 1 in occupied:
        keys -= 1
    content: list[int] = [index for index in occupied if index < keys]
    left: int = min(len(lines[index]) - len(lines[index].lstrip()) for index in content)
    right: int = columns - max(Text(lines[index].rstrip()).cell_len for index in content)
    return content[0], keys - content[-1] - 1, left, right


@pytest.mark.parametrize(("columns", "height"), [(80, 20), (120, 26)])
@pytest.mark.parametrize("screen", [AnimeScreen.QUERY, AnimeScreen.ENTRIES, AnimeScreen.EPISODES])
def test_content_is_centered_between_top_and_bottom_pinned_keys(screen: AnimeScreen, columns: int, height: int) -> None:
    state: AnimeViewState = AnimeViewState(
        screen=screen,
        title="Slime",
        items=()
        if screen is AnimeScreen.QUERY
        else tuple(replace(item, status="Czeka na wydanie") for item in rows()[:2]),
        query=TextInput("slime"),
    )
    frame: AnimeFrame = render_anime(state.snapshot(columns), columns, height, 0)
    lines: list[str] = frame.text.plain.splitlines()
    above, below, left, right = _blank_margins(lines, columns)
    heading: int = frame.first_row - (2 if screen is AnimeScreen.QUERY else 3)
    assert lines[heading].strip() == ("ANIME" if screen is AnimeScreen.QUERY else "Slime")
    assert not lines[heading + 1].strip()
    assert above == heading
    assert len(lines) == height
    assert lines[-1].strip()
    assert abs((frame.first_row if screen is AnimeScreen.QUERY else above) - below) <= 1
    assert screen is AnimeScreen.QUERY or abs(left - right) <= 1


@pytest.mark.parametrize("offset", [0, 6, 16])
def test_a_scrolled_long_table_keeps_its_context_above_the_column_labels(offset: int) -> None:
    items: tuple[AnimeRow, ...] = tuple(
        AnimeRow(str(number), f"Odcinek {number}", number=str(number), date="01.09.2026") for number in range(1, 21)
    )
    title: str = "Anime \u203a That Time I Got Reincarnated as a Slime Season 4 (2026)"
    snapshot: AnimeSnapshot = AnimeSnapshot(AnimeScreen.EPISODES, title, items, cursor=offset, offset=offset)
    frame: AnimeFrame = render_anime(snapshot, 50, 12, 0)
    lines: list[str] = frame.text.plain.splitlines()
    assert frame.first_row == 3
    assert lines[0].strip().startswith("Anime \u203a That Time")
    assert lines[0].strip().endswith("…")
    assert lines[0].count("…") == 1
    assert "Emisja" in lines[2]
    assert f"] {offset + 1} " in lines[frame.first_row]


def test_long_title_uses_two_bottom_lines_without_moving_the_table() -> None:
    title: str = " ".join(f"Słowo{index}" for index in range(18))
    items: tuple[AnimeRow, ...] = (*rows()[:2], AnimeRow("long", title, number="9", date="01.10.2026"))
    plain: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items), 80, 24, 0)
    long: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items, cursor=2), 80, 24, 0)
    lines: list[str] = long.text.plain.splitlines()
    assert long.first_row == plain.first_row
    assert title not in lines[long.first_row + 2]
    assert f"{lines[-3].strip()} {lines[-2].strip()}" == title
    assert plain.text.plain.splitlines()[: plain.first_row] == lines[: long.first_row]


def test_cursor_highlights_a_ready_row_and_keeps_its_green_state() -> None:
    items: tuple[AnimeRow, ...] = (replace(rows()[1], status="Gotowe"), rows()[0])
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items), 80, 24, 0)
    styles: dict[str, str] = {
        frame.text.plain[span.start : span.end]: str(span.style)
        for span in frame.text.spans
        if str(span.style) != "none"
    }
    assert styles["A Promise"] == "brand_accent"
    assert styles["Gotowe"] == "success"
    assert styles["\u276f "] == "brand_accent"


@pytest.mark.parametrize("width", [50, 80, 120])
def test_an_episode_in_progress_keeps_its_checkbox_in_line_with_the_others(width: int) -> None:
    items: tuple[AnimeRow, ...] = (replace(rows()[0], status="Pobieranie", eligible=False), rows()[1], rows()[3])
    frame: AnimeFrame = render_anime(AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items), width, 24, 0)
    lines: list[str] = frame.text.plain.splitlines()[frame.first_row : frame.first_row + len(items)]
    assert len({line.index("[ ]") for line in lines}) == 1


def test_up_and_down_wrap_around_the_episode_list() -> None:
    view: AnimePanel
    view, _, _ = panel()
    view.handle("up")
    assert view.state.cursor == len(rows()) - 1
    view.handle("down")
    assert view.state.cursor == 0


@pytest.mark.parametrize("width", [50, 80, 120])
def test_episode_states_shift_the_table_only_when_the_longest_state_changes(width: int) -> None:
    def start(status: str, searching: frozenset[str] = frozenset()) -> int:
        items: tuple[AnimeRow, ...] = (replace(rows()[1], status=status), rows()[3])
        snapshot: AnimeSnapshot = AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items, searching=searching)
        frame: AnimeFrame = render_anime(snapshot, width, 24, 0)
        return frame.text.plain.splitlines()[frame.first_row].index("A P")

    shorter: set[int] = {
        start(status, searching)
        for status in ("", "Zlecono", "Przetwarzanie", "Przed emisją")
        for searching in (frozenset(), frozenset({"three"}))
    }

    assert len(shorter) == 1
    assert (start("Przed emisją · jeszcze") < shorter.pop()) == (width > 50)


def test_selection_summary_joins_consecutive_numbers_into_ranges() -> None:
    numbers: tuple[str, ...] = ("1", "2", "3", "4", "6", "7", "7.5", "8", "9", "11", "13", "14", "15")
    items: tuple[AnimeRow, ...] = tuple(AnimeRow(number, f"Odcinek {number}", number=number) for number in numbers)
    snapshot: AnimeSnapshot = AnimeSnapshot(AnimeScreen.EPISODES, "Slime", items, selected=frozenset(numbers))
    assert "Zaznaczone: 13 (1-4, 6-7, 7.5, 8-9, 11, 13-15)" in render_anime(snapshot, 120, 30, 0).text.plain


@pytest.mark.parametrize("width", [13, 14])
def test_a_notice_wrapped_at_a_separator_neither_starts_nor_ends_a_row_with_it(width: int) -> None:
    assert notice_lines("odcinki 1/12 · gotowe 0", width) == ["odcinki 1/12", "gotowe 0"]


def test_a_cut_notice_keeps_the_spaces_that_never_break() -> None:
    lines: list[str] = notice_lines("alpha beta Slice\u00a0of\u00a0Life gamma delta", 14)

    assert lines == ["alpha beta", "Slice of Life…"]


def test_a_notice_longer_than_two_rows_joins_its_tail_with_single_spaces() -> None:
    lines: list[str] = notice_lines("alpha beta ee ffffffffffff ggg", 12)

    assert lines[1:] == ["ee ffffffff…"]
