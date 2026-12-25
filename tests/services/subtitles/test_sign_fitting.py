from __future__ import annotations

import re
from pathlib import Path

import pytest
from pysubs2 import Color, SSAEvent, SSAFile, SSAStyle

from anishift.services.fonts import (
    FontFace,
    FontIndex,
    FontMatch,
    GlyphMetrics,
    font_scale,
    glyph_metrics,
    system_font_paths,
)
from anishift.services.subtitles import fitting
from anishift.services.subtitles.fitting import fit_signs
from anishift.services.subtitles.geometry import Rect, RenderProfile, screen_rects
from anishift.services.subtitles.layout import Scale
from anishift.services.subtitles.linebreak import NO_WRAP
from anishift.services.subtitles.service import load_subtitles, split_subtitles, write_translated
from anishift.services.subtitles.text import visible_text, visible_verses
from anishift.services.subtitles.types import LayoutReport

_FULL_HD: dict[str, str] = {"PlayResX": "1920", "PlayResY": "1080", "WrapStyle": "0"}


def _files(
    sources: list[SSAEvent],
    targets: list[str],
    styles: dict[str, SSAStyle] | None = None,
    info: dict[str, str] | None = None,
) -> tuple[SSAFile, SSAFile, RenderProfile]:
    subs: SSAFile = SSAFile()
    subs.styles = {"Default": SSAStyle(), **(styles or {})}
    subs.info.update(info or {})
    subs.events = sources
    translated: SSAFile = SSAFile()
    translated.styles = subs.styles
    translated.events = [event.copy() for event in sources]
    for event, text in zip(translated.events, targets, strict=True):
        event.text = text
    return subs, translated, RenderProfile.from_subs(subs, None)


def _fit(
    source: str,
    target: str,
    style: SSAStyle | None = None,
    styles: dict[str, SSAStyle] | None = None,
    info: dict[str, str] | None = None,
) -> str:
    subs, translated, profile = _files(
        [SSAEvent(text=source, end=1000)], [target], {"Default": style or SSAStyle(), **(styles or {})}, info
    )
    return fit_signs(subs, translated, [0], profile, LayoutReport())[0]


def _scales(text: str) -> list[tuple[str, float]]:
    return [(tag, float(value)) for tag, value in re.findall(r"\\(fsc[xy])(-?[\d.]+)", text)]


def _overflow(rects: tuple[Rect, ...], width: float, height: float) -> float:
    return max(
        (
            max(0.0, -rect.left) + max(0.0, rect.right - width) + max(0.0, -rect.top) + max(0.0, rect.bottom - height)
            for rect in rects
        ),
        default=0.0,
    )


def _area(rects: tuple[Rect, ...], others: tuple[Rect, ...]) -> float:
    return sum(
        max(0.0, min(a.right, b.right) - max(a.left, b.left)) * max(0.0, min(a.bottom, b.bottom) - max(a.top, b.top))
        for a in rects
        for b in others
    )


@pytest.mark.unit
def test_one_word_sign_much_wider_than_its_original_shrinks_both_axes_in_proportion() -> None:
    style: SSAStyle = SSAStyle(fontsize=200, scalex=80, scaley=120)
    result: str = _fit(r"{\an7\pos(10,100)}Red", r"{\an7\pos(10,100)}Czerwony", style)
    (_, x), (_, y) = _scales(result)[:2]
    assert result.startswith(r"{\fscx")
    assert r"\an7\pos(10,100)}" in result
    assert x / 80 == pytest.approx(y / 120, abs=0.001)
    assert x / 80 < 1
    assert visible_text(result) == "Czerwony"


@pytest.mark.unit
@pytest.mark.parametrize("target", ["Red", "R", ""])
def test_shorter_or_unchanged_sign_is_byte_identical(target: str) -> None:
    assert _fit("Red", target) == target


@pytest.mark.unit
def test_slightly_wider_small_sign_keeps_its_size() -> None:
    assert _fit(r"{\pos(100,100)}Red", r"{\pos(100,100)}Czerwony") == r"{\pos(100,100)}Czerwony"


@pytest.mark.unit
def test_scaling_preserves_geometry_and_scales_inline_animation_and_reset() -> None:
    style: SSAStyle = SSAStyle(fontsize=80, scalex=90, scaley=110)
    other: SSAStyle = SSAStyle(scalex=60, scaley=80)
    tags: str = r"{\an7\move(1,2,3,4)\org(5,6)\fad(80,90)"
    tags += r"\fscx120\fscy150\t(0,500,\fscx180\fscy200)}"
    target: str = tags + r"Czerwony{\rOther}Czerwony"
    result: str = _fit(tags + r"Red{\rOther}Red", target, style, {"Other": other})
    factor: float = _scales(result)[0][1] / 90
    assert factor < 1
    assert r"\an7\move(1,2,3,4)\org(5,6)\fad(80,90)" in result
    assert [value for _, value in _scales(result)] == pytest.approx(
        [90 * factor, 110 * factor, 120 * factor, 150 * factor, 180 * factor, 200 * factor, 60 * factor, 80 * factor],
        abs=0.001,
    )
    assert visible_text(result) == visible_text(target)


@pytest.mark.unit
def test_mirrored_scale_keeps_its_sign() -> None:
    result: str = _fit(r"{\an7\fscx-50}Red", r"{\an7\fscx-50}Czerwony", SSAStyle(fontsize=600))
    assert [value < 0 for tag, value in _scales(result) if tag == "fscx"] == [False, True]


@pytest.mark.unit
def test_drawing_is_never_scaled() -> None:
    source: str = r"{\p1}m 0 0 l 10 10"
    assert _fit(source, source + " 20 20") == source + " 20 20"


@pytest.mark.unit
def test_two_line_original_keeps_two_lines_for_a_two_word_translation() -> None:
    result: str = _fit(r"{\pos(200,40)}Public\Nschool", r"{\pos(200,40)}Publiczna szkoła")
    assert visible_verses(result) == ("Publiczna", "szkoła")
    assert r"\pos(200,40)" in result


@pytest.mark.unit
def test_short_translation_of_a_two_line_original_may_take_one_line() -> None:
    result: str = _fit(r"{\pos(200,40)}Come back\Nhome", r"{\pos(200,40)}Wróć")
    assert visible_verses(result) == ("Wróć",)


@pytest.mark.unit
def test_list_of_single_words_keeps_one_item_per_line_and_its_empty_lines() -> None:
    result: str = _fit(r"{\an8\pos(192,10)}1st\N\N2nd\N\N3rd", r"{\an8\pos(192,10)}1. 2. 3.")
    assert result == r"{\an8\pos(192,10)}1.\N\N2.\N\N3."


@pytest.mark.unit
def test_spaced_list_with_as_many_translated_words_keeps_its_items_on_their_lines() -> None:
    result: str = _fit(r"{\an8\pos(192,10)}500 p\N\N497 p\N\N489 p", r"{\an8\pos(192,10)}500 pkt 497 pkt 489 pkt")
    assert re.sub(r"\{[^}]*\}", "", result) == r"500 pkt\N\N497 pkt\N\N489 pkt"
    assert r"\an8\pos(192,10)}" in result


@pytest.mark.unit
def test_empty_authored_lines_stay_between_the_text_lines() -> None:
    result: str = _fit(
        r"{\an7\pos(10,10)}Has a tea ceremony license\N\N\N\NKnowledgeable",
        r"{\an7\pos(10,10)}Ma licencję na ceremonię herbacianą i ogromną wiedzę",
    )
    assert re.sub(r"\{[^}]*\}", "", result).count(r"\N\N\N\N") == 1
    assert len([verse for verse in visible_verses(result) if verse]) == 2


@pytest.mark.unit
def test_signature_dash_of_the_original_starts_its_line() -> None:
    result: str = _fit(
        r"{\an5\pos(192,144)}Come to the roof\N- Peek-a-Boo Seniors",
        r"{\an5\pos(192,144)}Zbiórka na dachu – Starsi z Peek-a-Boo",
    )
    assert [verse for verse in visible_verses(result) if verse] == ["Zbiórka na dachu", "– Starsi z Peek-a-Boo"]


@pytest.mark.unit
def test_style_change_at_an_authored_line_end_stays_a_line_end() -> None:
    result: str = _fit(
        r"{\an8\pos(960,100)\fs60}Episode 01\N{\fs40}The Boy Who Is the World's Strongest Sorcerer",
        r"{\an8\pos(960,100)\fs60}Odcinek pierwszy: {\fs40}Chłopiec, który jest najsilniejszym magikiem na świecie",
        info=_FULL_HD,
    )
    assert visible_verses(result)[0] == "Odcinek pierwszy:"


@pytest.mark.unit
def test_leading_label_with_a_colon_heads_the_sign_without_a_style_change() -> None:
    result: str = _fit(
        r"{\an8\pos(960,100)\fs50}Episode 02\NThe Boy Who Is the\NWorld's Strongest Sorcerer Dons a Mask",
        r"{\an8\pos(960,100)\fs50}Odcinek drugi: Chłopiec, który jest najsilniejszym magiem, przywdziewa maskę",
        info=_FULL_HD,
    )
    assert visible_verses(result)[0] == "Odcinek drugi:"


@pytest.mark.unit
def test_sign_at_the_screen_edge_does_not_leave_the_screen_more_than_its_original() -> None:
    subs, translated, profile = _files(
        [SSAEvent(text=r"{\an5\pos(40,540)\fs60}Safety Hazard", end=1000)],
        [r"{\an5\pos(40,540)\fs60}Zagrożenie dla bezpieczeństwa"],
        info=_FULL_HD,
    )
    result: str = fit_signs(subs, translated, [0], profile, LayoutReport())[0]
    before: float = _overflow(screen_rects(subs[0], subs[0].text, profile), 1920, 1080)
    after: float = _overflow(screen_rects(translated[0], result, profile), 1920, 1080)
    assert after <= before + 1 + 0.07 * 400
    assert visible_text(result) == "Zagrożenie dla bezpieczeństwa"


@pytest.mark.unit
def test_sign_does_not_grow_into_a_sign_shown_beside_it() -> None:
    sources: list[SSAEvent] = [
        SSAEvent(text=r"{\an5\pos(700,540)\fs60}Sale", end=1000),
        SSAEvent(text=r"{\an4\pos(820,540)\fs60}Japanese", end=1000),
    ]
    subs, translated, profile = _files(
        sources, [r"{\an5\pos(700,540)\fs60}Wielka wyprzedaż sezonowa", sources[1].text], info=_FULL_HD
    )
    result: str = fit_signs(subs, translated, [0], profile, LayoutReport())[0]
    neighbour: tuple[Rect, ...] = screen_rects(subs[1], subs[1].text, profile)
    before: float = _area(screen_rects(subs[0], subs[0].text, profile), neighbour)
    assert _area(screen_rects(translated[0], result, profile), neighbour) <= before + 1
    assert visible_text(result) == "Wielka wyprzedaż sezonowa"


@pytest.mark.unit
def test_sign_inside_a_clip_frame_stays_inside_it() -> None:
    clip: str = r"\clip(600,500,1320,580)"
    subs, translated, profile = _files(
        [SSAEvent(text=r"{\an5\pos(960,540)\fs50" + clip + "}Note: can't swim", end=1000)],
        [r"{\an5\pos(960,540)\fs50" + clip + "}Przypis: nie potrafi pływać ani trochę w ogóle"],
        info=_FULL_HD,
    )
    result: str = fit_signs(subs, translated, [0], profile, LayoutReport())[0]
    (rect,) = screen_rects(translated[0], result, profile)
    assert rect.left >= 600 - 0.07 * 720
    assert rect.right <= 1320 + 0.07 * 720


@pytest.mark.unit
def test_rotated_sign_is_boxed_by_its_turned_corners() -> None:
    subs, _, profile = _files([SSAEvent(text=r"{\an5\pos(960,540)\fs60}Wide sign text", end=1000)], ["x"])
    (flat,) = screen_rects(subs[0], subs[0].text, profile)
    (turned,) = screen_rects(subs[0], r"{\an5\pos(960,540)\fs60\frz90}Wide sign text", profile)
    assert turned.right - turned.left == pytest.approx(flat.bottom - flat.top, abs=0.01)
    assert turned.bottom - turned.top == pytest.approx(flat.right - flat.left, abs=0.01)


@pytest.mark.unit
def test_frames_of_one_sign_share_one_layout() -> None:
    sources: list[SSAEvent] = [
        SSAEvent(start=0, end=40, text=r"{\an5\pos(192,100)}Public\Nschool"),
        SSAEvent(start=40, end=80, text=r"{\an5\pos(193,100)}Public\Nschool"),
    ]
    subs, translated, profile = _files(
        sources, [r"{\an5\pos(192,100)}Publiczna szkoła", r"{\an5\pos(193,100)}Publiczna szkoła"]
    )
    fitted: dict[int, str] = fit_signs(subs, translated, [0, 1], profile, LayoutReport())
    assert fitted[0].replace("192", "193") == fitted[1]


@pytest.mark.integration
def test_translated_writer_fits_signs_but_does_not_resize_dialogue(tmp_path: Path) -> None:
    subs: SSAFile = SSAFile()
    subs.styles["Default"] = SSAStyle(fontsize=300)
    subs.styles["Sign"] = SSAStyle(fontsize=300)
    subs.events = [
        SSAEvent(style="Default", text="Red", start=0, end=2000),
        SSAEvent(style="Sign", text=r"{\an7\pos(10,10)}Red", start=0, end=2000),
    ]
    split = split_subtitles(subs, kind="ass", spoken_styles={"Default"})
    path: Path = tmp_path / "output.pl.ass"
    write_translated(split, {0: "Czerwony", 1: "Czerwony"}, path, fonts=None, dialogue_font=None)
    result: SSAFile = load_subtitles(path)
    assert result.events[0].text == "Czerwony"
    assert result.events[1].text.startswith(r"{\fscx")
    assert visible_text(result.events[1].text) == "Czerwony"


@pytest.mark.integration
def test_translated_writer_keeps_karaoke_untouched(tmp_path: Path) -> None:
    subs: SSAFile = SSAFile()
    subs.styles["Default"] = SSAStyle()
    subs.styles["OP"] = SSAStyle()
    karaoke: str = r"{\k20}Ai {\ko30}no {\kf40}uta"
    subs.events = [
        SSAEvent(style="Default", text="Red", start=0, end=2000),
        SSAEvent(style="OP", text=karaoke, start=0, end=2000),
    ]
    split = split_subtitles(subs, kind="ass", spoken_styles={"Default"})
    path: Path = tmp_path / "output.pl.ass"
    write_translated(split, {0: "Czerwony", 1: "Pieśń miłości"}, path, fonts=None, dialogue_font=None)
    assert load_subtitles(path).events[1].text == karaoke


@pytest.mark.unit
def test_fit_signs_returns_texts_only_for_the_requested_events() -> None:
    subs, translated, profile = _files(
        [SSAEvent(text="Red", end=1000), SSAEvent(text=r"{\pos(10,10)}Red", end=1000)],
        ["Czerwony", r"{\pos(10,10)}Czerwony"],
    )
    fitted: dict[int, str] = fit_signs(subs, translated, [1], profile, LayoutReport())
    assert list(fitted) == [1]
    assert visible_text(fitted[1]) == "Czerwony"


@pytest.mark.unit
def test_letters_shrunk_below_the_readable_height_are_reported() -> None:
    clip: str = r"\clip(900,250,1020,350)"
    subs, translated, profile = _files(
        [SSAEvent(text=r"{\an5\pos(960,300)" + clip + "}Closed", end=1000)],
        [r"{\an5\pos(960,300)" + clip + "}Zamknięte-z-powodu-przeglądu-technicznego-i-remontu"],
        {"Default": SSAStyle(fontsize=60)},
        _FULL_HD,
    )
    report: LayoutReport = LayoutReport()
    result: str = fit_signs(subs, translated, [0], profile, report)[0]
    assert _scales(result)[0][1] * 60 / 100 < 16
    assert report.signs_small == 1


@pytest.mark.unit
def test_readable_shrunk_sign_is_not_reported_small() -> None:
    subs, translated, profile = _files(
        [SSAEvent(text=r"{\an5\pos(960,300)}Closed today", end=1000)],
        [r"{\an5\pos(960,300)}Zamknięte dzisiaj"],
        {"Default": SSAStyle(fontsize=60)},
        _FULL_HD,
    )
    report: LayoutReport = LayoutReport()
    fit_signs(subs, translated, [0], profile, report)
    assert report.signs_small == 0


@pytest.mark.unit
def test_horizontal_squeeze_writes_no_vertical_scale_that_does_not_change() -> None:
    assert fitting._scaled(r"{\pos(1,1)}Red", Scale(0.8), SSAStyle(), {}) == r"{\fscx80\pos(1,1)}Red"


@pytest.mark.unit
def test_horizontal_squeeze_keeps_the_vertical_reset_of_a_full_scale_reset() -> None:
    result: str = fitting._scaled(r"Red{\fsc}Red", Scale(0.8), SSAStyle(scaley=90), {})
    assert result == r"{\fscx80}Red{\fscx80\fscy90}Red"


@pytest.mark.unit
def test_sign_that_libass_would_wrap_gets_the_shared_no_wrap_override() -> None:
    subs, translated, profile = _files(
        [SSAEvent(text=r"{\an8\pos(960,10)}Sign text", end=1000)],
        [r"{\an8\pos(960,10)}Napis ekranowy dość długi"],
        {"Default": SSAStyle(fontsize=60, marginl=800, marginr=800)},
        _FULL_HD,
    )
    assert NO_WRAP in fit_signs(subs, translated, [0], profile, LayoutReport())[0]


@pytest.mark.unit
@pytest.mark.parametrize("translated", [r"Obczaj\N to,\hjoł", r"Obczaj\N to,\h joł", r"Obczaj to,\N\hjoł"])
def test_translation_lines_joined_by_a_hard_space_still_get_a_layout(translated: str) -> None:
    result: str = _fit(r"{\pos(960,100)}Check it\N out, yo", r"{\pos(960,100)}" + translated)

    assert "joł" in visible_text(result)


@pytest.mark.unit
def test_box_drawn_under_a_sign_grows_to_hold_the_longer_translation() -> None:
    box: str = r"{\an5\pos(960,100)\fscx200\fscy40\p1}m 0 0 l 150 0 150 150 0 150"
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000, layer=0), SSAEvent(text=r"{\an5\pos(960,100)}Note", end=1000, layer=1)],
        [box, r"{\an5\pos(960,100)}Przypis: nie potrafi pływać"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    fitted: dict[int, str] = fit_signs(subs, translated, [1], profile, LayoutReport())

    assert r"\fscx200\fscy40" in fitted[0]
    assert float(re.search(r"l ([0-9.]+) 0", fitted[0])[1]) > 150  # type: ignore[index]


@pytest.mark.unit
def test_a_grown_box_keeps_the_corner_its_points_start_from() -> None:
    box: str = r"{\an7\pos(800,80)\p1}m -20 30 l 80 30 80 80 -20 80{\p0}"
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000, layer=0), SSAEvent(text=r"{\an5\pos(830,135)}Note", end=1000, layer=1)],
        [box, r"{\an5\pos(830,135)}Przypis: nie potrafi pływać"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    fitted: dict[int, str] = fit_signs(subs, translated, [1], profile, LayoutReport())
    points: list[float] = [float(point) for point in re.findall(r"-?[0-9.]+", re.sub(r"\{[^}]*\}", "", fitted[0]))]

    assert points[:2] == [-20, 30]
    assert max(points[0::2]) > 80
    assert fitted[0].endswith(r"{\p0}")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("place", "tags"),
    [
        (r"\an7\pos(760,340)", r"\p1"),
        (r"\an5\pos(860,390)", r"\p1"),
        (r"\an2\pos(860,440)", r"\p1"),
        (r"\an5\pos(860,390)", r"\fscx50\fscy50\p1"),
        (r"\an5\pos(860,390)", r"\p2"),
    ],
)
def test_box_whose_points_start_away_from_zero_grows_around_the_text_it_is_drawn_under(place: str, tags: str) -> None:
    unit: int = 1 if tags == r"\p1" else 2
    points: str = " ".join(str(point * unit) for point in (100, 150, 300, 150, 300, 250, 100, 250))
    box: str = f"{{{place}{tags}}}m {points}"
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000), SSAEvent(text=r"{\an5\pos(960,540)}Note", end=1000, layer=1)],
        [box, r"{\an5\pos(960,540)}Przypis: nie potrafi pływać"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    drawn: str = fit_signs(subs, translated, [1], profile, LayoutReport())[0]

    x, y = (float(number) for number in re.findall(r"\\pos\(([^,]+),([^)]+)\)", drawn)[0])
    grown: list[float] = [float(number) / unit for number in re.findall(r"-?[\d.]+", drawn[drawn.index("}") :])]
    width, height = max(grown[0::2]) - min(grown[0::2]), max(grown[1::2]) - min(grown[1::2])
    column, row = {"7": (0, 0), "5": (0.5, 0.5), "2": (0.5, 1)}[place[3]]
    assert width > 300
    assert x + min(grown[0::2]) - width * column + width / 2 == pytest.approx(960, abs=0.1)
    assert y + min(grown[1::2]) - height * row + height / 2 == pytest.approx(540, abs=0.1)


@pytest.mark.unit
@pytest.mark.parametrize(
    "box",
    [
        r"{\an7\pos(800,80)\p1}m 0 0 l 100 0 100 50 0 50{\p0}12 34",
        r"{\an7\pos(800,80)\p1}m 0 0 l 100 0 100 50 0 50{\p0}{\b1}12 34",
        r"{\an7\pos(800,80)\p1}m 0 0 l 100 0 100 50 0 50{\p0}{\b1}{\i1}\N12{\b0} 34",
        r"{\an7\pos(800,80)\p1}m 0 0 l 100 0 100 50 0 50{\p0}{\p1}m 0 0 l 9 0 9 9{\p}12 34",
        r"{\an7\pos(800,80)}5 5 {\p1}m 0 0 l 100 0 100 50 0 50",
    ],
)
def test_a_drawing_that_shares_its_event_with_text_is_left_alone(box: str) -> None:
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000, layer=0), SSAEvent(text=r"{\an5\pos(850,105)}Note", end=1000, layer=1)],
        [box, r"{\an5\pos(850,105)}Przypis: nie potrafi pływać"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    assert 0 not in fit_signs(subs, translated, [1], profile, LayoutReport())


@pytest.mark.unit
@pytest.mark.parametrize(("left", "wanted"), [(0.45, 0.45), (0.15, 0.6)])
def test_box_with_a_wide_margin_grows_only_when_little_of_a_usual_margin_is_left(left: float, wanted: float) -> None:
    size: float = 40.0
    note: str = r"{\an5\pos(960,100)}Przypis: nie potrafi pływać"
    styles: dict[str, SSAStyle] = {"Default": SSAStyle(fontsize=size)}
    subs, _, profile = _files([SSAEvent(text=note)], [note], styles, _FULL_HD)
    text: Rect = screen_rects(subs[0], note, profile)[0]
    width: float = text.right - text.left + 2 * left * size
    box: str = rf"{{\an5\pos(960,100)\p1}}m 0 0 l {width:.3f} 0 {width:.3f} 200 0 200"
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000), SSAEvent(text=r"{\an5\pos(960,100)}Note", end=1000, layer=1)],
        [box, note],
        styles,
        _FULL_HD,
    )

    drawn: str = fit_signs(subs, translated, [1], profile, LayoutReport()).get(0, box)

    stretched: float = float(re.search(r"l ([0-9.]+) 0", drawn)[1])  # type: ignore[index]
    assert stretched == pytest.approx(text.right - text.left + 2 * wanted * size, abs=1)


@pytest.mark.unit
@pytest.mark.parametrize(("target", "widened"), [("Przypis: nie potrafi pływać", True), ("Hint: notes", False)])
def test_box_tight_around_its_source_gets_a_clear_margin_on_both_sides_only_when_it_is_widened(
    target: str, widened: bool
) -> None:
    size: float = 40.0
    place: str = r"{\an5\pos(960,100)}"
    styles: dict[str, SSAStyle] = {"Default": SSAStyle(fontsize=size)}
    texts: list[str] = [f"{place}Hint: notes", f"{place}{target}"]
    subs, _, profile = _files([SSAEvent(text=text) for text in texts], texts, styles, _FULL_HD)
    source, text = (screen_rects(event, event.text, profile)[0] for event in subs)
    left, right = source.left - 0.15 * size, source.right + 0.3 * size
    box: str = rf"{{\an7\pos({left:.3f},0)\p1}}m 0 0 l {right - left:.3f} 0 {right - left:.3f} 200 0 200"
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000), SSAEvent(text=texts[0], end=1000, layer=1)], [box, texts[1]], styles, _FULL_HD
    )

    drawn: str = fit_signs(subs, translated, [1], profile, LayoutReport()).get(0, box)

    start: float = float(re.search(r"\\pos\(([0-9.]+),", drawn)[1])  # type: ignore[index]
    end: float = start + float(re.search(r"l ([0-9.]+) 0", drawn)[1])  # type: ignore[index]
    if widened:
        assert (text.left - start, end - text.right) == pytest.approx((0.42 * size, 0.42 * size), abs=0.1)
    else:
        assert drawn == box


@pytest.mark.unit
def test_box_drawn_under_a_sign_keeps_its_size_when_the_translation_fits() -> None:
    box: str = r"{\an5\pos(960,100)\fscx600\fscy40\p1}m 0 0 l 150 0 150 150 0 150"
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=1000, layer=0), SSAEvent(text=r"{\an5\pos(960,100)}Note", end=1000, layer=1)],
        [box, r"{\an5\pos(960,100)}Uwaga"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    assert 0 not in fit_signs(subs, translated, [1], profile, LayoutReport())


_PANEL_BOX: str = r"{\an7\pos(660,440)\p1}m 0 0 l 600 0 600 200 0 200"
_SOURCE: str = r"Little Brother\Nof the Boss"


def _on_panel(
    captions: list[SSAEvent],
    targets: list[str],
    *,
    box: str = _PANEL_BOX,
    style: SSAStyle | None = None,
    signs: int | None = None,
) -> tuple[list[tuple[float, float]], float, float]:
    texts: list[str] = [box, *targets]
    base: SSAStyle = style or SSAStyle(fontsize=40.0)
    subs, translated, profile = _files(
        [SSAEvent(text=box, end=9000), *captions], texts, {"Default": base, "Opening Song": base}, _FULL_HD
    )
    moved: list[int] = list(range(1, signs or len(texts)))
    fitted: dict[int, str] = fit_signs(subs, translated, moved, profile, LayoutReport())
    assert fitted.get(0, box) == box
    final: list[str] = [fitted.get(index, text) for index, text in enumerate(texts)][1:]
    rects: list[Rect] = [
        rect
        for event, text in zip(translated.events[1:], final, strict=True)
        for rect in screen_rects(event, text, profile)
    ]
    shifts: list[tuple[float, float]] = []
    for before, after in zip(targets, final, strict=True):
        old, new = (
            [float(number) for number in re.split(",", re.findall(r"\\(?:pos|move)\(([^)]*)\)", text)[0])[:2]]
            for text in (before, after)
        )
        shifts.append((new[0] - old[0], new[1] - old[1]))
    return shifts, min(rect.top for rect in rects) - 440, 640 - max(rect.bottom for rect in rects)


def _caption(text: str, start: int = 0, end: int = 1000, style: str = "Default") -> SSAEvent:
    return SSAEvent(text=text, start=start, end=end, style=style, layer=1)


@pytest.mark.unit
@pytest.mark.parametrize("tags", [r"\an2\pos(960,580)", r"\an8\pos(960,500)", r"\an7\pos(680,500)"])
def test_text_with_fewer_lines_than_its_source_stands_in_the_middle_of_its_panel(tags: str) -> None:
    shifts, above, below = _on_panel([_caption(f"{{{tags}}}{_SOURCE}")], [f"{{{tags}}}Brat"])

    assert above == pytest.approx(below, abs=0.1)
    assert shifts[0][0] == 0
    assert abs(shifts[0][1]) == pytest.approx(20, abs=0.1)


@pytest.mark.unit
def test_long_block_that_filled_its_panel_stands_in_the_middle_of_it_when_shorter() -> None:
    place: str = r"{\an7\pos(680,445)}"

    shifts, above, below = _on_panel(
        [_caption(rf"{place}Skill\N\N{_SOURCE}\N(rare)")], [rf"{place}Umiejętność\N\NBrat"]
    )

    assert above == pytest.approx(below, abs=0.1)
    assert shifts[0][0] == 0


@pytest.mark.unit
def test_texts_shown_together_move_to_the_middle_of_their_panel_by_the_same_distance() -> None:
    first, second = r"{\an2\pos(960,560)}", r"{\an2\pos(960,602)}Kamil"

    shifts, above, below = _on_panel([_caption(first + _SOURCE), _caption(second)], [f"{first}Brat", second])

    assert shifts[0][1] < 0
    assert shifts[0] == pytest.approx(shifts[1])
    assert above == pytest.approx(below, abs=0.1)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tags", "drawing"),
    [
        (r"\an8\pos(960,446)", ""),
        (r"\an2\pos(960,634)", ""),
        (r"\an2\pos(960,580)\frz3", ""),
        (r"\an2\pos(960,580)\frx20", ""),
        (r"\an2\pos(960,580)\fax-0.2", ""),
        (r"\an2\pos(960,580)\org(960,580)", ""),
        (r"\an2\pos(960,580)\clip(0,0,1920,1080)", ""),
        (r"\an2\pos(960,580)\t(\fscx110)", ""),
        (r"\an2\move(960,580,960,581)", ""),
        (r"\an2\pos(960,580)", r"\frz3"),
        (r"\an2\pos(960,580)", r"\clip(0,0,1920,1080)"),
    ],
)
def test_text_placed_on_purpose_keeps_its_place_on_the_panel(tags: str, drawing: str) -> None:
    box: str = _PANEL_BOX.replace(r"\p1", rf"{drawing}\p1")

    assert _on_panel([_caption(f"{{{tags}}}{_SOURCE}")], [f"{{{tags}}}Brat"], box=box)[0] == [(0, 0)]


@pytest.mark.unit
def test_text_turned_by_its_style_keeps_its_place_on_the_panel() -> None:
    place: str = r"{\an2\pos(960,580)}"
    style: SSAStyle = SSAStyle(fontsize=40.0, angle=3)
    box: str = _PANEL_BOX.replace(r"\p1", r"\frz0\p1")

    assert _on_panel([_caption(place + _SOURCE)], [f"{place}Brat"], box=box, style=style)[0] == [(0, 0)]


@pytest.mark.unit
def test_text_a_little_off_the_middle_of_its_panel_keeps_its_place() -> None:
    place: str = r"{\an2\pos(960,584)}"

    assert _on_panel([_caption(place + _SOURCE)], [rf"{place}Młodszy brat\Nszefa"])[0] == [(0, 0)]


@pytest.mark.unit
def test_texts_shown_one_after_another_keep_their_place_on_the_panel() -> None:
    place: str = r"{\an2\pos(960,580)}"
    captions: list[SSAEvent] = [_caption(place + _SOURCE), _caption(place + _SOURCE, 1000, 2000)]

    assert _on_panel(captions, [f"{place}Brat", f"{place}Siostra"])[0] == [(0, 0), (0, 0)]


@pytest.mark.unit
def test_song_line_keeps_its_place_on_the_panel() -> None:
    place: str = r"{\an2\pos(960,580)}"

    assert _on_panel([_caption(place + _SOURCE, style="Opening Song")], [f"{place}Brat"])[0] == [(0, 0)]


@pytest.mark.unit
def test_text_shown_with_one_that_is_no_sign_keeps_its_place_on_the_panel() -> None:
    first, second = r"{\an8\pos(960,480)}", r"{\an2\pos(960,602)}Kamil"

    shifts = _on_panel([_caption(first + _SOURCE), _caption(second)], [f"{first}Brat", second], signs=2)[0]

    assert shifts == [(0, 0), (0, 0)]


@pytest.mark.integration
def test_text_whose_glow_reaches_past_a_tight_panel_keeps_its_place_with_the_glow() -> None:
    box: str = r"{\an7\pos(800,495)\p1}m 0 0 l 320 0 320 90 0 90"
    glow, plain = r"{\an2\pos(960,588)\bord14\blur12}", r"{\an2\pos(960,588)}"
    events: list[SSAEvent] = [SSAEvent(text=text, end=1000) for text in (box, glow + _SOURCE, plain + _SOURCE)]

    fitted, _, _ = _in_arial(events, [box, f"{glow}Brat", f"{plain}Brat"])

    assert [_position(fitted[index]) for index in (1, 2)] == [r"\pos(960,588)"] * 2


@pytest.mark.unit
def test_rows_around_a_row_on_its_own_strip_keep_their_places_on_the_panel() -> None:
    strip: str = r"{\an7\pos(670,498)\p1}m 0 0 l 580 0 580 42 0 42"
    places: list[str] = [r"{\an8\pos(960,455)}", r"{\an8\pos(960,498)}", r"{\an8\pos(960,541)}"]
    rows: list[tuple[str, str]] = [
        ("New game", "Nowa gra"),
        ("Continue", "Wczytaj"),
        (r"Exit the game\Nto the menu", "Wyjście"),
    ]
    subs, translated, profile = _files(
        [
            SSAEvent(text=text, end=1000)
            for text in (
                _PANEL_BOX,
                strip,
                *(place + source for place, (source, _) in zip(places, rows, strict=True)),
            )
        ],
        [_PANEL_BOX, strip, *(place + target for place, (_, target) in zip(places, rows, strict=True))],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    fitted: dict[int, str] = fit_signs(subs, translated, [2, 3, 4], profile, LayoutReport())

    assert [_position(fitted[index]) for index in (2, 3, 4)] == [_position(place) for place in places]


@pytest.mark.integration
@pytest.mark.parametrize(("scales", "moves"), [((100, 100, 100), True), ((100, 110, 120), False)])
def test_text_drawn_frame_by_frame_moves_only_when_every_frame_moves_alike(
    scales: tuple[int, ...], moves: bool
) -> None:
    texts: list[str] = [rf"{{\an2\pos(960,588)\fscx{scale}\fscy{scale}}}" for scale in scales]
    captions: list[SSAEvent] = [_caption(text + _SOURCE, 40 * n, 40 * n + 40) for n, text in enumerate(texts)]
    boxes: list[SSAEvent] = [SSAEvent(text=_PANEL_BOX, start=event.start, end=event.end) for event in captions]

    fitted, _, _ = _in_arial([*boxes, *captions], [_PANEL_BOX] * 3 + [f"{text}Brat" for text in texts])

    places: set[str] = {_position(fitted[index]) for index in (3, 4, 5)}
    assert len(places) == 1
    assert (places != {r"\pos(960,588)"}) is moves


@pytest.mark.integration
@pytest.mark.parametrize("tags", [r"\fs30", r"\fs100\fscx30\fscy30"])
def test_margins_are_measured_in_letters_as_large_as_they_are_drawn(tags: str) -> None:
    source: str = rf"{{{tags}\an5\pos(960,540)}}Hint: notes, ab"
    place: str = rf"{{{tags}\an5\pos(960,548)}}"
    box: str = r"{\an7\pos(865,500)\p1}m 0 0 l 190 0 190 80 0 80"
    events: list[SSAEvent] = [SSAEvent(text=box, end=1000), _caption(source)]

    short, _, _ = _in_arial(events, [box, f"{place}Hint: notes"])
    long, translated, profile = _in_arial(events, [box, f"{place}Przypis: nie potrafi pływać"])

    assert float(re.split(r"[,)]", _position(short[1]))[1]) < 545
    text: Rect = screen_rects(translated[1], long[1], profile)[0]
    width: float = float(re.findall(r"l ([\d.]+) 0", long[0])[0])
    assert width - (text.right - text.left) == pytest.approx(2 * 0.42 * 30, abs=0.1)


@pytest.mark.unit
def test_smallest_letters_on_a_panel_decide_whether_its_texts_stand_off_the_middle() -> None:
    large, small = r"{\an8\pos(960,490)\fs60}Kamil", r"{\an8\pos(960,550)\fs20}"

    shifts, above, below = _on_panel([_caption(large), _caption(rf"{small}Little\NBrother")], [large, f"{small}Brat"])

    assert shifts == [pytest.approx((0, 10), abs=0.1)] * 2
    assert above == pytest.approx(below, abs=0.1)


@pytest.mark.integration
def test_text_that_grew_its_panel_stands_in_the_middle_of_the_grown_one() -> None:
    box: str = r"{\an7\pos(800,495)\p1}m 0 0 l 320 0 320 90 0 90"
    place: str = r"{\an2\pos(960,588)\bord6\blur8}"

    fitted, translated, profile = _in_arial(
        [SSAEvent(text=box, end=1000), _caption(place + _SOURCE)], [box, f"{place}Brat"]
    )

    text: Rect = screen_rects(translated[1], fitted[1], profile)[0]
    bottom: float = 495 + max(float(point) for point in re.findall(r"[\d.]+", fitted[0].partition("}")[2])[1::2])
    assert bottom > 590
    assert text.top - 495 == pytest.approx(bottom - text.bottom, abs=0.1)


@pytest.mark.unit
def test_text_beside_one_without_a_position_of_its_own_keeps_its_place_on_the_panel() -> None:
    first: str = r"{\an8\pos(960,520)}"
    loose: SSAEvent = SSAEvent(text=r"{\an2}Kamil", end=1000, layer=1, marginv=560)
    subs, translated, profile = _files(
        [SSAEvent(text=_PANEL_BOX, end=1000), _caption(first + _SOURCE), loose],
        [_PANEL_BOX, f"{first}Brat", loose.text],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    fitted: dict[int, str] = fit_signs(subs, translated, [1, 2], profile, LayoutReport())

    assert _position(fitted[1]) == r"\pos(960,520)"


@pytest.mark.unit
def test_text_shown_there_at_another_time_does_not_hold_a_text_on_its_panel() -> None:
    place: str = r"{\an2\pos(960,580)}"
    subs, translated, profile = _files(
        [
            SSAEvent(text=_PANEL_BOX, end=1000),
            _caption(place + _SOURCE),
            _caption("{\\an5\\pos(960,540)}Later", 1000, 2000),
        ],
        [_PANEL_BOX, f"{place}Brat", "{\\an5\\pos(960,540)}Później"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    assert r"\pos(960,560.000)" in fit_signs(subs, translated, [1], profile, LayoutReport())[1]


@pytest.mark.unit
def test_rows_shown_with_a_row_from_an_earlier_drawing_of_their_panel_keep_their_places() -> None:
    places: list[str] = [r"{\an8\pos(960,455)}", r"{\an8\pos(960,498)}", r"{\an8\pos(960,541)}"]
    captions: list[SSAEvent] = [
        _caption(f"{places[0]}New game", 0, 2000),
        _caption(f"{places[1]}Continue", 0, 1000),
        _caption(rf"{places[2]}Exit the game\Nto the menu", 0, 2000),
    ]
    targets: list[str] = [f"{places[0]}Nowa gra", f"{places[1]}Wczytaj", f"{places[2]}Wyjście"]
    boxes: list[SSAEvent] = [SSAEvent(text=_PANEL_BOX, start=start, end=start + 1000) for start in (0, 1000)]
    subs, translated, profile = _files(
        [*boxes, *captions], [_PANEL_BOX, _PANEL_BOX, *targets], {"Default": SSAStyle(fontsize=40.0)}, _FULL_HD
    )

    fitted: dict[int, str] = fit_signs(subs, translated, [2, 3, 4], profile, LayoutReport())

    assert [_position(fitted[index]) for index in (2, 3, 4)] == [_position(place) for place in places]


@pytest.mark.unit
def test_text_shown_when_nothing_is_drawn_holds_the_texts_it_is_shown_with() -> None:
    first, second = r"{\an8\pos(960,455)}", r"{\an8\pos(960,498)}"
    subs, translated, profile = _files(
        [
            SSAEvent(text=_PANEL_BOX, end=1000),
            _caption(rf"{second}{_SOURCE}", 0, 2000),
            _caption(f"{first}Kamil", 1000, 2000),
        ],
        [_PANEL_BOX, f"{second}Brat", f"{first}Kamil"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    assert _position(fit_signs(subs, translated, [1, 2], profile, LayoutReport())[1]) == _position(second)


@pytest.mark.unit
def test_same_text_on_two_panels_alike_stands_in_the_middle_of_both() -> None:
    boxes: list[str] = [
        rf"{{\an7\pos({x},{y})\p1}}m 0 0 l 300 0 300 110 0 110" for x, y in ((600, 340.4), (1000, 411.7))
    ]
    places: list[str] = [r"{\an2\pos(750,434.4)}", r"{\an2\pos(1150,505.7)}"]
    subs, translated, profile = _files(
        [*(SSAEvent(text=box, end=1000) for box in boxes), *(_caption(place + _SOURCE) for place in places)],
        [*boxes, *(f"{place}Brat" for place in places)],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    fitted: dict[int, str] = fit_signs(subs, translated, [2, 3], profile, LayoutReport())

    assert [_position(fitted[index]) for index in (2, 3)] == [r"\pos(750,415.400)", r"\pos(1150,486.700)"]


@pytest.mark.integration
@pytest.mark.parametrize(("left", "width"), [(660, 600), (870, 180)])
def test_text_that_starts_with_a_flat_letter_leaves_itself_and_its_panel_alone(left: int, width: int) -> None:
    box: str = rf"{{\an7\pos({left},440)\p1}}m 0 0 l {width} 0 {width} 200 0 200"
    flat: str = r"{\an2\pos(960,580)\fscx0\fscy0}.{\fscx100\fscy100}"

    fitted, _, _ = _in_arial(
        [SSAEvent(text=box, end=1000), _caption(flat + _SOURCE)], [box, f"{flat}Najmłodszy z braci"]
    )

    assert fitted[0] == box
    assert _position(fitted[1]) == r"\pos(960,580)"


@pytest.mark.integration
@pytest.mark.parametrize("flat", [r"\fscx0", r"\fscy0"])
def test_text_squeezed_to_nothing_does_not_stretch_a_panel_far_from_it(flat: str) -> None:
    place: str = rf"{{\an2\pos(200,200){flat}}}"

    fitted, _, _ = _in_arial(
        [SSAEvent(text=_PANEL_BOX, end=1000), _caption(place + _SOURCE)], [_PANEL_BOX, f"{place}Brat"]
    )

    assert fitted[0] == _PANEL_BOX


@pytest.mark.integration
def test_middle_of_a_panel_is_measured_to_the_ink_of_the_letters_not_to_their_lines() -> None:
    place: str = r"{\an8\pos(960,500)}"

    fitted, _, profile = _in_arial(
        [SSAEvent(text=_PANEL_BOX, end=1000), _caption(place + _SOURCE)], [_PANEL_BOX, f"{place}nora"]
    )

    top: float = float(re.split(r"[,)]", _position(fitted[1]))[1])
    assert profile.fonts is not None
    match: FontMatch | None = profile.fonts.match("Arial", weight=400, italic=False)
    assert match is not None
    face: FontFace = match.face
    baseline: float = top + 40 * face.ascent / (face.ascent + face.descent)
    ink: list[GlyphMetrics] = [glyph_metrics(face, letter) for letter in "nora"]
    above: float = baseline - max(glyph.ink_ascent for glyph in ink) * font_scale(face, 40) - 440
    below: float = 640 - baseline - max(glyph.ink_descent for glyph in ink) * font_scale(face, 40)
    assert above == pytest.approx(below, abs=0.2)
    assert abs((top - 440) - (640 - top - 40)) > 5


def _in_arial(events: list[SSAEvent], targets: list[str]) -> tuple[dict[int, str], SSAFile, RenderProfile]:
    index: FontIndex = FontIndex.build((), system_font_paths())
    if index.match("Arial", weight=400, italic=False) is None:
        pytest.skip("system Arial is not available")
    style: SSAStyle = SSAStyle(fontname="Arial", fontsize=40.0, outline=0, shadow=0)
    subs, translated, _ = _files(events, targets, {"Default": style}, _FULL_HD)
    signs: list[int] = [number for number, event in enumerate(events) if r"\p1" not in event.text]
    profile: RenderProfile = RenderProfile.from_subs(subs, index)
    return dict(enumerate(targets)) | fit_signs(subs, translated, signs, profile, LayoutReport()), translated, profile


def _position(text: str) -> str:
    return str(re.findall(r"\\(?:pos|move)\([^)]*\)", text)[0])


@pytest.mark.unit
def test_text_on_a_small_panel_over_a_large_one_stands_in_the_middle_of_the_small_one() -> None:
    place: str = r"{\an2\pos(960,580)}"
    large: str = r"{\an7\pos(0,0)\p1}m 0 0 l 1920 0 1920 700 0 700"
    subs, translated, profile = _files(
        [SSAEvent(text=text, end=1000) for text in (large, _PANEL_BOX, place + _SOURCE)],
        [large, _PANEL_BOX, f"{place}Brat"],
        {"Default": SSAStyle(fontsize=40.0)},
        _FULL_HD,
    )

    assert r"\pos(960,560.000)" in fit_signs(subs, translated, [2], profile, LayoutReport())[2]


@pytest.mark.unit
def test_ragged_source_shape_keeps_a_short_line_where_the_source_had_one() -> None:
    result: str = _fit(
        r"{\an9\pos(1900,10)\fs40}This is a work of fiction and more\Nshort line\Nanother long line of the notice",
        r"{\an9\pos(1900,10)\fs40}To jest dzieło fikcyjne i tyle krótki wiersz kolejny długi wiersz uwagi",
        info=_FULL_HD,
    )
    lines: list[str] = [verse for verse in visible_verses(result) if verse]
    assert len(lines) == 3
    assert len(lines[1]) < len(lines[0])
    assert len(lines[1]) < len(lines[2])


@pytest.mark.unit
def test_one_line_sign_with_a_leading_label_stays_one_line() -> None:
    tags: str = r"{\an1\pos(1065,536)\frz18\fs60}"
    result: str = _fit(tags + "Born 4/20 ~ 5/20", tags + "Urodzeni: 21.03 – 19.04", info=_FULL_HD)
    assert visible_verses(result) == ("Urodzeni: 21.03 – 19.04",)


@pytest.mark.unit
def test_text_blocks_keep_the_empty_lines_and_never_shrink_vertically() -> None:
    result: str = _fit(
        r"{\an7\pos(10,10)}Has a tea ceremony license\N\N\N\N\N\NKnowledgeable",
        r"{\an7\pos(10,10)}Posiada licencję mistrzyni ceremonii herbacianej, wszechstronnie wyedukowana",
        SSAStyle(fontsize=60),
        info=_FULL_HD,
    )
    text_lines: list[str] = [verse for verse in visible_verses(result) if verse]
    assert [tag for tag, _ in _scales(result) if tag == "fscy"] == []
    assert len(visible_verses(result)) == len(text_lines) + 5 - 2 * (len(text_lines) - 2)


@pytest.mark.unit
def test_still_sign_whose_original_runs_off_screen_keeps_its_translation_on_screen() -> None:
    subs, translated, profile = _files(
        [SSAEvent(text=r"{\an4\pos(1500,540)\fs60}Look the Other Way", end=1000)],
        [r"{\an4\pos(1500,540)\fs60}Patrz w drugą stronę"],
        info=_FULL_HD,
    )
    result: str = fit_signs(subs, translated, [0], profile, LayoutReport())[0]
    assert _overflow(screen_rects(subs[0], subs[0].text, profile), 1920, 1080) > 0
    assert _overflow(screen_rects(translated[0], result, profile), 1920, 1080) <= 1 + 0.07 * 420
    assert visible_text(result) == "Patrz w drugą stronę"


@pytest.mark.unit
def test_signs_shown_together_in_one_style_and_size_share_the_smallest_scale() -> None:
    tags: list[str] = [r"{\an5\pos(400,300)\fs60}", r"{\an5\pos(400,500)\fs60}", r"{\an5\pos(400,700)\fs60}"]
    sources: list[SSAEvent] = [
        SSAEvent(start=0, end=2000, text=tags[0] + "Safety Hazard"),
        SSAEvent(start=0, end=2000, text=tags[1] + "Zero"),
        SSAEvent(start=500, end=2500, text=tags[2] + "No Interest"),
    ]
    subs, translated, profile = _files(
        sources,
        [tags[0] + "Zagrożenie dla bezpieczeństwa", tags[1] + "Okrągłe zero", tags[2] + "Brak zainteresowania"],
        info=_FULL_HD,
    )
    report: LayoutReport = LayoutReport()
    fitted: dict[int, str] = fit_signs(subs, translated, [0, 1, 2], profile, report)
    scales: set[tuple[tuple[str, float], ...]] = {tuple(_scales(text)) for text in fitted.values()}
    assert len(scales) == 1
    assert scales != {()}
    assert report.sign_sets_scaled == 1


@pytest.mark.unit
def test_signs_in_other_styles_or_at_other_times_keep_their_own_scales() -> None:
    tags: list[str] = [r"{\an5\pos(400,300)\fs60}", r"{\an5\pos(400,500)\fs60}"]
    sources: list[SSAEvent] = [
        SSAEvent(start=0, end=1000, text=tags[0] + "Safety Hazard"),
        SSAEvent(start=1000, end=2000, text=tags[1] + "Zero"),
    ]
    subs, translated, profile = _files(
        sources, [tags[0] + "Zagrożenie dla bezpieczeństwa", tags[1] + "Okrągłe zero"], info=_FULL_HD
    )
    report: LayoutReport = LayoutReport()
    fit_signs(subs, translated, [0, 1], profile, report)
    assert report.sign_sets_scaled == 0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("sign_tags", "drawing_tags"),
    [
        (r"{\pos(640,100)\clip(,m)}", r"{\pos(640,100)\p1}"),
        (r"{\pos(640,100)\clip(m,)}", r"{\pos(640,100)\p1}"),
        (r"{\pos(640,100)\clip(2000,m 0 0 100 0 100 100)}", r"{\pos(640,100)\p1}"),
        (r"{\pos(640,100)\bord1.2.3\shad.}", r"{\pos(640,100)\p1}"),
        (r"{\pos(.,5)}", r"{\pos(640,100)\p1}"),
        (r"{\pos(1.2.3,4)}", r"{\pos(640,100)\p1}"),
        (r"{\pos(640,100)}", r"{\pos(640,100)\p1\fscx.}"),
        (r"{\pos(640,100)}", r"{\pos(.,100)\p1}"),
        (r"{\pos(640,100)}", r"{\pos(640,100)\p5000}"),
    ],
)
def test_malformed_sign_or_drawing_overrides_keep_the_translation(sign_tags: str, drawing_tags: str) -> None:
    drawing: str = drawing_tags + r"m 0 0 l 100 0 100 100 0 100{\p0}"
    subs, translated, profile = _files(
        [SSAEvent(end=3000, text=sign_tags + "SCHOOL GATE"), SSAEvent(end=3000, text=drawing)],
        [sign_tags + "BRAMA SZKOŁY", drawing],
        info=_FULL_HD,
    )
    fitted: dict[int, str] = fit_signs(subs, translated, [0], profile, LayoutReport())
    assert visible_text(fitted[0]) == "BRAMA SZKOŁY"


def _fit_measured(source: str, target: str, style: SSAStyle, styles: dict[str, SSAStyle] | None = None) -> str:
    paths: tuple[Path, ...] = system_font_paths()
    if not any(path.name.casefold() == "arial.ttf" for path in paths):
        pytest.skip("system Arial is not available")
    subs, translated, _ = _files([SSAEvent(text=source, end=5000)], [target], styles or {"Default": style}, _FULL_HD)
    profile: RenderProfile = RenderProfile.from_subs(subs, FontIndex.build((), paths))
    return fit_signs(subs, translated, [0], profile, LayoutReport())[0]


@pytest.mark.integration
@pytest.mark.parametrize(
    "fade",
    [
        r"\alpha&HFF&\t(2860,2900,\alpha&H00&)",
        r"\1a&HFF&\3a&HFF&\4a&HFF&\t(2860,2900,1,\1a&H00&\3a&H00&)",
    ],
)
def test_a_sign_that_fades_in_is_laid_out_like_the_same_sign_shown_from_the_start(fade: str) -> None:
    style: SSAStyle = SSAStyle(fontname="Arial", fontsize=60)
    place: str = r"\an7\pos(100,100)"
    target: str = "Uwaga, bardzo groźny pies na podwórku"
    plain: str = _fit_measured(f"{{{place}}}Beware of\\Nthe dog", f"{{{place}}}{target}", style)
    faded: str = _fit_measured(f"{{{place}{fade}}}Beware of\\Nthe dog", f"{{{place}{fade}}}{target}", style)
    assert len(visible_verses(plain)) > 1
    assert faded.replace(fade, "") == plain


@pytest.mark.integration
@pytest.mark.parametrize(
    "fade", [r"\alpha&HFF&\t(200,500,\alpha&H00&)", r"\alpha&HFF&\t(200,500,\alpha&H00&)\t(4500,4800,\alpha&HFF&)"]
)
def test_a_sign_that_fades_in_keeps_the_height_of_its_clip_frame(fade: str) -> None:
    style: SSAStyle = SSAStyle(fontname="Arial", fontsize=60)
    place: str = r"\an5\pos(960,540)\clip(660,460,1260,620)"
    target: str = "Uwaga, bardzo groźny pies biega luzem po całym podwórku i gryzie"
    plain: str = _fit_measured(f"{{{place}}}Beware of\\Nthe dog", f"{{{place}}}{target}", style)
    faded: str = _fit_measured(f"{{{place}{fade}}}Beware of\\Nthe dog", f"{{{place}{fade}}}{target}", style)
    assert _scales(plain)
    assert faded.replace(fade, "") == plain


@pytest.mark.integration
@pytest.mark.parametrize(
    "fade", [r"\alpha&HFF&\t(200,500,\alpha&H00&)", r"\alpha&HFF&\t(200,500,\alpha&H00&)\t(4500,4800,\alpha&HFF&)"]
)
def test_a_sign_that_fades_in_by_the_edge_stays_on_the_screen(fade: str) -> None:
    style: SSAStyle = SSAStyle(fontname="Arial", fontsize=60)
    place: str = r"\an7\pos(1600,400)"
    target: str = "uwaga bardzo groźny pies"
    plain: str = _fit_measured(f"{{{place}}}Beware of the dog", f"{{{place}}}{target}", style)
    faded: str = _fit_measured(f"{{{place}{fade}}}Beware of the dog", f"{{{place}{fade}}}{target}", style)
    assert plain != f"{{{place}}}{target}"
    assert faded.replace(fade, "") == plain


@pytest.mark.integration
@pytest.mark.parametrize(("fade", "kept"), [("", True), (r"\t(0,99,\clip(0,0,1920,1080)\alpha&H00&)", False)])
def test_only_a_sign_that_is_ever_shown_grows_the_panel_under_it(fade: str, kept: bool) -> None:
    paths: tuple[Path, ...] = system_font_paths()
    if not any(path.name.casefold() == "arial.ttf" for path in paths):
        pytest.skip("system Arial is not available")
    panel: str = r"{\an7\pos(760,480)\p1}m 0 0 l 400 0 400 120 0 120"
    place: str = rf"{{\an5\pos(960,540)\alpha&HFF&{fade}}}"
    subs, translated, _ = _files(
        [SSAEvent(text=panel, end=5000), SSAEvent(text=f"{place}Exit", end=5000)],
        [panel, f"{place}Wyjście ewakuacyjne na drugim piętrze"],
        {"Default": SSAStyle(fontname="Arial", fontsize=60)},
        _FULL_HD,
    )
    profile: RenderProfile = RenderProfile.from_subs(subs, FontIndex.build((), paths))
    fitted: dict[int, str] = fit_signs(subs, translated, [0, 1], profile, LayoutReport())
    assert (fitted.get(0, panel) == panel) is kept


@pytest.mark.integration
def test_a_line_of_hard_spaces_leaves_the_clip_frame_of_a_faded_sign_alone() -> None:
    style: SSAStyle = SSAStyle(fontname="Arial", fontsize=60)
    place: str = r"\an5\pos(960,540)\clip(660,460,1260,620)"
    fade: str = r"\alpha&HFF&\t(200,500,\alpha&H00&)"
    target: str = "Uwaga, bardzo groźny pies biega luzem po całym podwórku i gryzie"
    plain: str = _fit_measured(f"{{{place}}}Beware of\\Nthe dog\\N\\h", f"{{{place}}}{target}", style)
    faded: str = _fit_measured(f"{{{place}{fade}}}Beware of\\Nthe dog\\N\\h", f"{{{place}{fade}}}{target}", style)
    assert _scales(plain)
    assert faded.replace(fade, "") == plain


@pytest.mark.integration
@pytest.mark.parametrize("show", [r"\alpha&H00&\t(0,100,\fscx100)", r"\t(200,500,\alpha&H00&)"])
def test_a_sign_shown_against_its_transparent_style_keeps_the_height_of_its_clip_frame(show: str) -> None:
    clear: Color = Color(255, 255, 255, 255)
    visible: SSAStyle = SSAStyle(fontname="Arial", fontsize=60)
    hidden: SSAStyle = SSAStyle(fontname="Arial", fontsize=60, primarycolor=clear, outlinecolor=clear, backcolor=clear)
    place: str = r"\an5\pos(960,540)\clip(660,460,1260,620)"
    target: str = "Uwaga, bardzo groźny pies biega luzem po całym podwórku i gryzie"
    plain: str = _fit_measured(f"{{{place}}}Beware of\\Nthe dog", f"{{{place}}}{target}", visible)
    shown: str = _fit_measured(f"{{{place}{show}}}Beware of\\Nthe dog", f"{{{place}{show}}}{target}", hidden)
    assert _scales(plain)
    assert set(_scales(shown)) == set(_scales(plain))


@pytest.mark.integration
@pytest.mark.parametrize("hidden", [r"{\alpha&HFF&\t(2000,2200,\alpha&H00&)}", r"{\rHidden}"])
@pytest.mark.parametrize("lead", [r"Alpha\N\N", r"Alpha\NBravo\N\NCharlie\NDelta\N\N"])
def test_a_list_with_one_transparent_block_keeps_its_whole_translation(lead: str, hidden: str) -> None:
    place: str = r"{\an7\pos(100,100)}"
    clear: Color = Color(255, 255, 255, 255)
    styles: dict[str, SSAStyle] = {
        "Default": SSAStyle(fontname="Arial", fontsize=60),
        "Hidden": SSAStyle(fontname="Arial", fontsize=60, primarycolor=clear, outlinecolor=clear, backcolor=clear),
    }
    source: str = f"{place}{lead}{hidden}Echo\\NFoxtrot"
    target: str = "Jabłka i gruszki, śliwki oraz bardzo dojrzałe czereśnie z sadu"
    fitted: str = _fit_measured(source, place + target, styles["Default"], styles)
    assert " ".join(verse for verse in visible_verses(fitted) if verse) == target


@pytest.mark.integration
def test_a_sign_with_a_transparent_style_keeps_its_translation() -> None:
    hidden: Color = Color(255, 255, 255, 255)
    style: SSAStyle = SSAStyle(
        fontname="Arial", fontsize=60, primarycolor=hidden, outlinecolor=hidden, backcolor=hidden
    )
    fitted: str = _fit_measured(r"{\pos(960,540)}Beware of\Nthe dog", "Uwaga, bardzo groźny pies na podwórku", style)
    assert " ".join(visible_verses(fitted)) == "Uwaga, bardzo groźny pies na podwórku"


@pytest.mark.unit
def test_signs_starting_before_zero_form_their_own_set() -> None:
    tags: list[str] = [r"{\an5\pos(400,300)\fs60}", r"{\an5\pos(400,500)\fs60}"]
    sources: list[SSAEvent] = [
        SSAEvent(start=-2000, end=1000, text=tags[0] + "Safety Hazard"),
        SSAEvent(start=-2000, end=1000, text=tags[1] + "Zero"),
    ]
    subs, translated, profile = _files(
        sources, [tags[0] + "Zagrożenie dla bezpieczeństwa", tags[1] + "Okrągłe zero"], info=_FULL_HD
    )
    fitted: dict[int, str] = fit_signs(subs, translated, [0, 1], profile, LayoutReport())
    assert set(fitted) == {0, 1}
