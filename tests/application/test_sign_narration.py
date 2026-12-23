from __future__ import annotations

import random
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import pytest

from anishift.application.sign_narration import (
    SignSelection,
    SignSpeed,
    load_sign_candidates,
    select_signs,
    shortened,
    write_sign_candidates,
)
from anishift.services.audio.timeline import plan_timeline
from anishift.services.audio.types import AudioFormat, NormalizedClip, TimedClip, TimelinePlan
from anishift.services.subtitles import SignCandidate
from anishift.services.subtitles.signs import static_weights

_SMALL: tuple[float, float] = (0.344, 0.3)

_TITLE: tuple[float, float] = (0.7744, 0.0)

_STRONGEST: tuple[float, float] = (0.832, 0.0)

_PLATES: tuple[SignCandidate, ...] = (
    SignCandidate(47, 221_740, 223_950, "Destra, Dar: Bliźniaczy Szermierz (S)", "destra", 0.57, 0.11),
    SignCandidate(49, 223_990, 226_450, "Sinistra, Dar: Bliźniaczy Szermierz (S)", "sinistra", 0.57, 0.11),
    SignCandidate(51, 226_490, 228_830, "Rory, Dar: Zwiadowca Superwysokiego Poziomu (A)", "rory", 0.57, 0.11),
    SignCandidate(53, 228_870, 231_460, "Celica, Dar: Uzdrowicielka Wysokiego Poziomu (B)", "celica", 0.57, 0.11),
    SignCandidate(55, 231_500, 233_960, "Shannon, Dar: Mag Superwysokiego Poziomu (A)", "shannon", 0.57, 0.11),
)


_PLATE_GROUPS: tuple[int, ...] = tuple(plate.group for plate in _PLATES)

_PLATE_LINES: tuple[tuple[int, int], ...] = ((217_560, 3880), (234_170, 2780))


def _clip(request_id: str, start_ms: int, frames: int, order: int, sample_rate: int = 1000) -> NormalizedClip:
    duration_ms: int = frames * 1000 // sample_rate
    timed: TimedClip = TimedClip(
        request_id,
        start_ms,
        start_ms + duration_ms,
        order,
        Path(f"{request_id}.mp3"),
        AudioFormat.MP3,
        sample_rate,
        1,
        duration_ms,
    )
    return NormalizedClip(timed, Path(f"{request_id}.pcm"), sample_rate, 2, 1, frames)


def _sign(group: int, start: int, end: int, weights: tuple[float, float] = _SMALL, key: str = "gate") -> SignCandidate:
    return SignCandidate(group, start, end, "Brama", key, *weights)


def _recordings(*groups: int, frames: int = 1000, sample_rate: int = 1000) -> dict[int, NormalizedClip]:
    return {group: _clip(f"sign-{group}", 0, frames, group, sample_rate) for group in groups}


def _plate_recordings(characters_per_second: float) -> dict[int, NormalizedClip]:
    return {
        plate.group: _clip(f"sign-{plate.group}", 0, round(len(plate.text) * 1000 / characters_per_second), plate.group)
        for plate in _PLATES
    }


def _lines(*spans: tuple[int, int]) -> tuple[NormalizedClip, ...]:
    return tuple(_clip(f"line-{index}", start, frames, index) for index, (start, frames) in enumerate(spans))


def _places(selection: SignSelection) -> list[tuple[int, int, int, int]]:
    return [(item.group, item.start_ms, item.end_ms, item.speed_up_percent) for item in selection.placements]


def _speeds(selection: SignSelection) -> dict[int, int]:
    return {item.group: item.speed_up_percent for item in selection.placements}


def _decision(selection: SignSelection, group: int) -> str:
    return dict(selection.decisions)[group]


def _margin(selection: SignSelection, group: int) -> float:
    return dict(selection.margins)[group]


def test_a_sign_is_read_in_the_pause_before_the_line_inside_its_window() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 5000, 1000, 10),)

    selection: SignSelection = select_signs((_sign(3, 1000, 4000),), _recordings(3), lines, "smart")

    assert _decision(selection, 3) == "read"
    assert [(item.group, item.start_ms, item.end_ms) for item in selection.placements] == [(3, 1000, 2000)]


def test_a_sign_is_read_after_the_line_when_only_that_pause_is_free() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 3000, 0),)

    selection: SignSelection = select_signs((_sign(3, 1000, 2500, (0.9, 0.0)),), _recordings(3), lines, "smart")

    assert _decision(selection, 3) == "read"
    assert selection.placements[0].start_ms == 3200


def test_a_sign_without_a_pause_is_not_read_and_lines_keep_their_places() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 3000, 0), _clip("line-2", 3000, 3000, 1))

    selection: SignSelection = select_signs((_sign(3, 1000, 2000, (0.9, 0.0)),), _recordings(3), lines, "smart")

    assert _decision(selection, 3) == "no_pause"
    assert selection.placements == ()


def test_example_a_reads_a_small_sign_in_a_long_pause() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 800, 0), _clip("line-2", 5200, 800, 10))

    selection: SignSelection = select_signs((_sign(3, 1000, 4000),), _recordings(3), lines, "smart")

    assert _decision(selection, 3) == "read"
    assert _margin(selection, 3) == pytest.approx(0.372)


def test_example_b_reads_a_short_small_sign_in_a_tight_pause() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 800, 0), _clip("line-2", 2300, 10_000, 10))

    selection: SignSelection = select_signs((_sign(3, 1000, 4000),), _recordings(3), lines, "smart")

    assert _decision(selection, 3) == "read"
    assert _margin(selection, 3) == pytest.approx(0.372)


def test_example_c_reads_a_large_title_in_the_same_tight_pause() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 800, 0), _clip("line-2", 2300, 10_000, 10))

    selection: SignSelection = select_signs((_sign(3, 1000, 4000, _TITLE),), _recordings(3), lines, "smart")

    assert _decision(selection, 3) == "read"
    assert _margin(selection, 3) == pytest.approx(0.8872)


def test_a_later_pause_that_passes_the_margin_wins_over_an_earlier_one_that_only_fits() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 10_500, 24_500, 10),)
    candidates: tuple[SignCandidate, ...] = (_sign(3, 1000, 4000, _TITLE), _sign(7, 9000, 40_000, _TITLE))

    selection: SignSelection = select_signs(candidates, _recordings(3, 7), lines, "smart")

    assert _decision(selection, 7) == "read"
    assert selection.placements[1].start_ms == 35_200


@pytest.mark.parametrize(
    ("weights", "margin"),
    [(_SMALL, 0.672 - 0.86), (_TITLE, 0.8872 - 0.8), (_STRONGEST, 0.116)],
)
def test_a_sign_read_five_seconds_earlier_is_not_read_again(weights: tuple[float, float], margin: float) -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 100_000, 800, 50),)
    candidates: tuple[SignCandidate, ...] = (_sign(3, 1000, 4000, weights), _sign(7, 6000, 9000, weights))

    selection: SignSelection = select_signs(candidates, _recordings(3, 7), lines, "smart")

    assert _decision(selection, 3) == "read"
    assert _decision(selection, 7) == "weight"
    assert _margin(selection, 7) == pytest.approx(margin, abs=1e-4)


def test_the_strongest_sign_is_read_again_fifteen_seconds_later() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 100_000, 800, 50),)
    candidates: tuple[SignCandidate, ...] = (_sign(3, 1000, 4000, _STRONGEST), _sign(7, 16_000, 19_000, _STRONGEST))

    selection: SignSelection = select_signs(candidates, _recordings(3, 7), lines, "smart")

    assert _decision(selection, 7) == "read"
    assert _margin(selection, 7) == pytest.approx(0.196, abs=1e-4)


def test_a_rejected_sign_does_not_count_as_a_repeat() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 2700, 0), _clip("line-2", 30_000, 800, 20))
    candidates: tuple[SignCandidate, ...] = (_sign(3, 0, 1000), _sign(15, 13_000, 16_000))

    selection: SignSelection = select_signs(candidates, _recordings(3, 15), lines, "smart")

    assert _decision(selection, 3) == "weight"
    assert _decision(selection, 15) == "read"
    assert _margin(selection, 15) == pytest.approx(0.372)


def test_always_reads_a_sign_smart_rejects_for_its_weight() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 2700, 0),)

    selection: SignSelection = select_signs((_sign(3, 0, 1000),), _recordings(3), lines, "always")

    assert _decision(selection, 3) == "read"
    assert selection.placements[0].start_ms == 2900


def test_always_reads_in_the_same_span_after_the_sign_window_as_smart() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 3000, 0),)

    selection: SignSelection = select_signs((_sign(3, 1000, 2500, (0.9, 0.0)),), _recordings(3), lines, "always")

    assert _decision(selection, 3) == "read"
    assert selection.placements[0].start_ms == 3200


def test_always_never_reads_past_three_seconds_after_the_sign_window() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 3000, 0),)

    selection: SignSelection = select_signs((_sign(3, 0, 500, (0.9, 0.0)),), _recordings(3), lines, "always")

    assert _decision(selection, 3) == "no_pause"


@pytest.mark.parametrize(("mode", "decision"), [("smart", "weight"), ("always", "read")])
def test_a_sound_written_as_a_repeated_word_is_read_only_in_always(mode: str, decision: str) -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 100_000, 800, 50),)
    weights: tuple[float, float] = static_weights(
        height=0.12, centre=1.0, on_screen_ms=2000, alone=True, edge=0.0, echo=False, sound=True
    )

    selection: SignSelection = select_signs((_sign(3, 1000, 3000, weights, "tup tup"),), _recordings(3), lines, mode)

    assert _decision(selection, 3) == decision


@pytest.mark.parametrize("mode", ["smart", "always"])
def test_a_run_of_plates_longer_to_read_than_to_show_is_read_plate_after_plate(mode: str) -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 217_560, 3880, 0), _clip("line-2", 240_000, 2000, 60))

    selection: SignSelection = select_signs(_PLATES, _recordings(47, 49, 51, 53, 55, frames=2600), lines, mode)

    assert selection.decisions == ((47, "read"), (49, "read"), (51, "read"), (53, "read"), (55, "read"))
    assert [(item.start_ms, item.end_ms) for item in selection.placements] == [
        (221_740, 224_340),
        (224_540, 227_140),
        (227_340, 229_940),
        (230_140, 232_740),
        (232_940, 235_540),
    ]


@pytest.mark.parametrize("mode", ["smart", "always"])
def test_a_run_of_plates_is_read_in_order_until_the_next_line_leaves_no_room(mode: str) -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 217_560, 3880, 0), _clip("line-2", 234_170, 2780, 60))

    selection: SignSelection = select_signs(_PLATES, _recordings(47, 49, 51, 53, 55, frames=2600), lines, mode)

    assert selection.decisions == ((47, "read"), (49, "read"), (51, "read"), (53, "read"), (55, "no_pause"))


@pytest.mark.parametrize("mode", ["smart", "always"])
def test_a_run_of_plates_missing_a_little_room_is_read_in_full_at_one_smallest_speed(mode: str) -> None:
    lines: tuple[NormalizedClip, ...] = _lines(*_PLATE_LINES)
    recordings: dict[int, NormalizedClip] = _plate_recordings(17.4)

    plain: SignSelection = select_signs(_PLATES, recordings, lines, mode)
    selection: SignSelection = select_signs(_PLATES, recordings, lines, mode, SignSpeed(15))
    tighter: SignSelection = select_signs(_PLATES, recordings, lines, mode, SignSpeed(12))

    assert [decision for _, decision in plain.decisions] == ["read", "read", "read", "read", "no_pause"]
    assert _speeds(selection) == dict.fromkeys(_PLATE_GROUPS, 13)
    assert selection.placements[0].start_ms == 221_740
    assert all(after.start_ms - before.end_ms >= 200 for before, after in pairwise(selection.placements))
    assert selection.placements[-1].end_ms <= 234_170 - 200
    assert tighter == plain


@pytest.mark.parametrize(
    ("characters_per_second", "limit", "read"),
    [(19.7, 0, 5), (19.5, 0, 4), (17.2, 15, 5), (17.0, 15, 4), (17.0, 20, 5), (16.5, 20, 5), (16.3, 20, 4)],
)
def test_the_reported_run_of_plates_is_read_in_full_from_a_voice_pace_set_by_the_limit(
    characters_per_second: float, limit: int, read: int
) -> None:
    recordings: dict[int, NormalizedClip] = _plate_recordings(characters_per_second)

    selection: SignSelection = select_signs(_PLATES, recordings, _lines(*_PLATE_LINES), "smart", SignSpeed(limit))

    assert [item.group for item in selection.placements] == list(_PLATE_GROUPS[:read])


def test_signs_that_fit_their_pause_keep_their_places_and_speed() -> None:
    lines: tuple[NormalizedClip, ...] = _lines((217_560, 3880), (240_000, 2000))
    recordings: dict[int, NormalizedClip] = _recordings(*_PLATE_GROUPS, frames=2600)

    selection: SignSelection = select_signs(_PLATES, recordings, lines, "smart", SignSpeed(20))

    assert selection == select_signs(_PLATES, recordings, lines, "smart")
    assert set(_speeds(selection).values()) == {0}


def test_a_run_missing_more_room_than_the_limit_gives_drops_its_last_sign_and_keeps_the_others_as_spoken() -> None:
    lines: tuple[NormalizedClip, ...] = _lines(*_PLATE_LINES)
    recordings: dict[int, NormalizedClip] = _recordings(*_PLATE_GROUPS, frames=2800)

    selection: SignSelection = select_signs(_PLATES, recordings, lines, "smart", SignSpeed(20))

    assert _decision(selection, 55) == "no_pause"
    assert _speeds(selection) == {47: 0, 49: 0, 51: 0, 53: 0}
    assert selection == select_signs(_PLATES, recordings, lines, "smart")


def test_only_the_run_that_misses_room_is_sped_up_in_a_pause_with_two_runs() -> None:
    candidates: tuple[SignCandidate, ...] = (
        _sign(1, 0, 1000, _TITLE, "a"),
        _sign(2, 1000, 2000, _TITLE, "b"),
        _sign(3, 6000, 7000, _TITLE, "c"),
        _sign(4, 7000, 8000, _TITLE, "d"),
    )

    selection: SignSelection = select_signs(
        candidates, _recordings(1, 2, 3, 4), _lines((8250, 5000)), "smart", SignSpeed(15)
    )

    assert _places(selection) == [(1, 200, 1200, 0), (2, 1400, 2400, 0), (3, 6000, 6918, 9), (4, 7118, 8036, 9)]


def test_plates_that_follow_a_moment_after_each_other_share_one_speed() -> None:
    selection: SignSelection = select_signs(
        _PLATES, _plate_recordings(18), _lines(*_PLATE_LINES), "smart", SignSpeed(15)
    )

    assert _speeds(selection) == dict.fromkeys(_PLATE_GROUPS, 10)


def test_a_sign_before_a_short_line_keeps_its_speed_when_the_sign_after_the_line_is_sped_up() -> None:
    candidates: tuple[SignCandidate, ...] = (_sign(1, 0, 1000, _TITLE, "a"), _sign(2, 1400, 2500, _TITLE, "b"))

    selection: SignSelection = select_signs(
        candidates, _recordings(1, 2), _lines((1400, 200), (2930, 9000)), "smart", SignSpeed(15)
    )

    assert _places(selection) == [(1, 200, 1200, 0), (2, 1800, 2726, 8)]


def test_a_sign_waiting_for_a_sped_up_run_keeps_the_speed_of_the_run() -> None:
    candidates: tuple[SignCandidate, ...] = (
        _sign(1, 1000, 2000, _TITLE, "a"),
        _sign(2, 1000, 0, _TITLE, "b"),
        _sign(3, 1100, 4000, _TITLE, "c"),
    )

    selection: SignSelection = select_signs(
        candidates, _recordings(1, 2, 3), _lines((60_000, 1000)), "always", SignSpeed(15)
    )

    assert _speeds(selection) == {1: 12, 2: 12, 3: 12}


def test_a_line_that_starts_before_the_plates_and_ends_over_them_is_not_overlapped() -> None:
    lines: tuple[NormalizedClip, ...] = _lines((220_000, 3000), (234_170, 2780))

    selection: SignSelection = select_signs(
        _PLATES, _recordings(*_PLATE_GROUPS, frames=2200), lines, "smart", SignSpeed(15)
    )

    assert _speeds(selection) == dict.fromkeys(_PLATE_GROUPS, 11)
    assert selection.placements[0].start_ms == 223_200
    assert selection.placements[-1].end_ms <= 233_970


def test_a_zero_limit_leaves_out_a_sign_that_misses_its_pause() -> None:
    lines: tuple[NormalizedClip, ...] = _lines((0, 800), (2100, 10_000))

    skipped: SignSelection = select_signs((_sign(3, 1000, 4000),), _recordings(3), lines, "smart", SignSpeed(0))
    read: SignSelection = select_signs((_sign(3, 1000, 4000),), _recordings(3), lines, "smart", SignSpeed(15))

    assert _decision(skipped, 3) == "no_pause"
    assert _places(read) == [(3, 1000, 1893, 12)]


def test_speeding_up_does_not_make_a_wall_of_text_or_a_repeat_worth_reading() -> None:
    wall: SignSelection = select_signs(
        (_sign(3, 1000, 7000, _STRONGEST),), _recordings(3, frames=8000), _lines((8600, 800)), "smart", SignSpeed(20)
    )
    repeat: SignSelection = select_signs(
        (_sign(3, 1000, 4000), _sign(7, 6000, 9000)), _recordings(3, 7), _lines((7100, 800)), "smart", SignSpeed(20)
    )

    assert wall.placements == ()
    assert [item.group for item in repeat.placements] == [3]


def test_a_sign_is_not_sped_up_when_it_would_take_the_room_of_a_later_sign_read_without_it() -> None:
    lines: tuple[NormalizedClip, ...] = _lines((0, 800), (5100, 9000))
    candidates: tuple[SignCandidate, ...] = (_sign(1, 1000, 1200, _TITLE, "a"), _sign(2, 1100, 6000, _TITLE, "b"))
    recordings: dict[int, NormalizedClip] = {1: _clip("sign-1", 0, 3500, 1), 2: _clip("sign-2", 0, 1000, 2)}

    alone: SignSelection = select_signs(candidates[:1], recordings, lines, "always", SignSpeed(15))
    both: SignSelection = select_signs(candidates, recordings, lines, "always", SignSpeed(15))

    assert _places(alone) == [(1, 1000, 4182, 10)]
    assert _places(both) == [(2, 1100, 2100, 0)]
    assert both.decisions == ((1, "no_pause"), (2, "read"))


def _random_layout(
    source: random.Random, characters_per_second: int
) -> tuple[tuple[SignCandidate, ...], dict[int, NormalizedClip], tuple[NormalizedClip, ...]]:
    spans: list[tuple[int, int]] = []
    end: int = 0
    for _ in range(source.randint(1, 6)):
        start: int = end + source.choice((0, source.randint(1, 800), source.randint(500, 14_000)))
        spans.append((start, source.randint(200, 3000)))
        end = sum(spans[-1])
    shown: list[int] = sorted(source.randint(0, end + 8000) for _ in range(source.randint(2, 10)))
    candidates: tuple[SignCandidate, ...] = tuple(
        _sign(
            group,
            start,
            start + source.randint(0, 6000),
            source.choice((_SMALL, _TITLE, _STRONGEST)),
            source.choice("abcdef"),
        )
        for group, start in enumerate(shown, 1)
    )
    recordings: dict[int, NormalizedClip] = {
        item.group: _clip(f"sign-{item.group}", 0, source.randint(4, 55) * 1000 // characters_per_second, item.group)
        for item in candidates
    }
    return candidates, recordings, _lines(*spans)


def _uneven(clip: NormalizedClip, percent: int) -> NormalizedClip:
    planned: NormalizedClip = shortened(clip, percent)
    wobble: int = random.Random(clip.timed_clip.source_order * 100 + percent).randint(-44, 44)  # noqa: S311
    return replace(planned, frame_count=planned.frame_count + wobble)


@pytest.mark.parametrize("limit", [10, 15, 20])
@pytest.mark.parametrize("mode", ["smart", "always"])
@pytest.mark.parametrize("characters_per_second", [15, 17])
def test_speeding_up_keeps_every_sign_read_without_it(limit: int, mode: str, characters_per_second: int) -> None:
    source: random.Random = random.Random(limit * characters_per_second)  # noqa: S311
    gained: int = 0
    for _ in range(150):
        candidates, recordings, lines = _random_layout(source, characters_per_second)
        plain: SignSelection = select_signs(candidates, recordings, lines, mode)
        faster: SignSelection = select_signs(candidates, recordings, lines, mode, SignSpeed(limit, _uneven))
        kept: set[int] = {item.group for item in plain.placements}
        read: set[int] = {item.group for item in faster.placements}
        assert kept <= read
        gained += len(read - kept)

    assert gained > 0


def test_a_sign_is_not_sped_up_into_a_pause_before_an_earlier_sign() -> None:
    lines: tuple[NormalizedClip, ...] = _lines((2000, 1000), (3010, 10))
    candidates: tuple[SignCandidate, ...] = (_sign(1, 900, 3000, _TITLE, "a"), _sign(2, 900, 1000, _TITLE, "b"))
    recordings: dict[int, NormalizedClip] = {1: _clip("sign-1", 0, 1500, 1), 2: _clip("sign-2", 0, 1000, 2)}

    selection: SignSelection = select_signs(candidates, recordings, lines, "always", SignSpeed(20))

    assert selection.decisions == ((1, "read"), (2, "no_pause"))
    assert selection.placements[0].start_ms == 3220


def test_a_recording_that_comes_out_longer_than_planned_is_sped_up_one_percent_more() -> None:
    lines: tuple[NormalizedClip, ...] = _lines((0, 800), (2100, 10_000))
    rendered: list[int] = []

    def render(clip: NormalizedClip, percent: int) -> NormalizedClip:
        rendered.append(percent)
        planned: NormalizedClip = shortened(clip, percent)
        return replace(planned, frame_count=planned.frame_count + 8)

    selection: SignSelection = select_signs(
        (_sign(3, 1000, 4000),), _recordings(3), lines, "smart", SignSpeed(15, render)
    )

    assert rendered == [12, 13]
    assert _places(selection) == [(3, 1000, 1893, 13)]


def test_a_plate_on_screen_during_a_line_is_not_read() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 221_000, 6000, 0), _clip("line-2", 227_400, 3000, 10))

    selection: SignSelection = select_signs(_PLATES[:1], _recordings(47, frames=2600), lines, "smart")

    assert selection.decisions == ((47, "no_pause"),)


def test_a_wall_of_text_is_not_read_even_in_a_long_pause() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 100_000, 800, 50),)

    selection: SignSelection = select_signs(
        (_sign(3, 1000, 12_000, _STRONGEST),), _recordings(3, frames=8000), lines, "smart"
    )

    assert _decision(selection, 3) == "weight"


def test_a_sign_without_a_recording_is_missing() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 5000, 1000, 10),)

    selection: SignSelection = select_signs((_sign(3, 1000, 4000),), {}, lines, "smart")

    assert _decision(selection, 3) == "missing"


def test_read_signs_never_move_a_line_even_after_rounding_frames_to_milliseconds() -> None:
    rate: int = 24_000
    lines: tuple[NormalizedClip, ...] = (
        _clip("line-1", 1003, 24_011, 10, rate),
        _clip("line-2", 4001, 36_007, 20, rate),
        _clip("line-3", 4500, 12_001, 30, rate),
        _clip("line-4", 12_007, 24_013, 40, rate),
    )
    candidates: tuple[SignCandidate, ...] = (
        _sign(1, 0, 3000, (0.9, 0.0), "a"),
        _sign(2, 6000, 9000, (0.9, 0.0), "b"),
        _sign(5, 7000, 10_000, (0.9, 0.0), "c"),
    )
    recordings: dict[int, NormalizedClip] = {
        group: _clip(f"sign-{group}", 0, 17_777, group, rate) for group in (1, 2, 5)
    }

    selection: SignSelection = select_signs(candidates, recordings, lines, "always")
    read: tuple[NormalizedClip, ...] = tuple(
        replace(
            recordings[item.group],
            timed_clip=replace(recordings[item.group].timed_clip, start_ms=item.start_ms, end_ms=item.end_ms),
        )
        for item in selection.placements
    )
    alone: TimelinePlan | None = plan_timeline(lines)
    together: TimelinePlan | None = plan_timeline((*lines, *read))

    assert len(read) == 3
    assert alone is not None
    assert together is not None
    by_id = {item.request_id: item for item in together.placements}
    for placement in alone.placements:
        moved = by_id[placement.request_id]
        assert (moved.start_frame, moved.actual_start_ms, moved.drift_ms) == (
            placement.start_frame,
            placement.actual_start_ms,
            placement.drift_ms,
        )
    starts: list[tuple[int, int]] = sorted((item.start_frame, item.end_frame) for item in together.placements)
    assert all(end <= next_start for (_, end), (next_start, _) in pairwise(starts))


@pytest.mark.parametrize(("frames", "decision"), [(14_399, "no_pause"), (14_376, "read")])
def test_a_read_sign_keeps_a_full_breath_after_its_start_is_rounded_to_milliseconds(frames: int, decision: str) -> None:
    rate: int = 24_000
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 24_001, 10, rate), _clip("line-2", 2000, 120_000, 20, rate))
    recordings: dict[int, NormalizedClip] = {3: _clip("sign-3", 0, frames, 3, rate)}

    selection: SignSelection = select_signs((_sign(3, 1000, 1900, (0.9, 0.0)),), recordings, lines, "always")
    read: tuple[NormalizedClip, ...] = tuple(
        replace(recordings[3], timed_clip=replace(recordings[3].timed_clip, start_ms=item.start_ms, end_ms=item.end_ms))
        for item in selection.placements
    )
    together: TimelinePlan | None = plan_timeline((*lines, *read))

    assert _decision(selection, 3) == decision
    assert together is not None
    spans: list[tuple[int, int]] = sorted((item.start_frame, item.end_frame) for item in together.placements)
    assert all(next_start - end >= 4800 for (_, end), (next_start, _) in pairwise(spans))


def test_the_same_inputs_always_give_the_same_selection() -> None:
    lines: tuple[NormalizedClip, ...] = (_clip("line-1", 0, 800, 0), _clip("line-2", 2300, 800, 10))
    candidates: tuple[SignCandidate, ...] = (_sign(3, 1000, 4000), _sign(7, 1200, 4500, _TITLE, "title"))

    first: SignSelection = select_signs(candidates, _recordings(3, 7), lines, "smart")
    second: SignSelection = select_signs(candidates, _recordings(3, 7), lines, "smart")

    assert first == second


def test_sign_candidates_survive_their_private_file(tmp_path: Path) -> None:
    candidates: tuple[SignCandidate, ...] = (_sign(3, 1000, 4000), _sign(7, 1200, 4500, _TITLE, "title"))

    path: Path = write_sign_candidates(candidates, tmp_path / "signs.json")

    assert load_sign_candidates(path) == candidates
