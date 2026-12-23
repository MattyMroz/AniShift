"""Choose the on-screen signs the narrator reads in the pauses its spoken lines leave, and how fast."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from anishift.services.audio.timeline import plan_timeline
from anishift.services.audio.types import PlacementReason
from anishift.services.subtitles import SignCandidate
from anishift.services.subtitles.signs import SIGN_AFTER_MS, SIGN_MARGIN, place_margin

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from anishift.services.audio.types import NormalizedClip, TimedClip, TimelinePlan

__all__ = [
    "SignPlacement",
    "SignSelection",
    "SignSpeed",
    "free_intervals",
    "load_sign_candidates",
    "reachable_signs",
    "select_signs",
    "shortened",
    "write_sign_candidates",
]

# ── Constants ─────────────────────────────────────────────────────────────────

SIGN_BREATH_MS: Final[int] = 200
"""Silence kept between a sign reading and any other reading on either side."""

SIGN_RUN_GAP_MS: Final[int] = 1000
"""Longest silence between 2 sign readings of one pause that still sound like one run, which keeps one speed."""

_SMART: Final[str] = "smart"
"""Sign narration mode that weighs every sign against the pause it would be read in."""

type Interval = tuple[int, int | None]
"""Free narrator frames from a start up to an end, open when the reading may run on to the end of the file."""

type SignRenderer = Callable[[NormalizedClip, int], NormalizedClip]
"""Return a sign recording read the given percent faster, with the length it then really has."""


@dataclass(frozen=True, slots=True)
class SignPlacement:
    """Where one accepted sign group is read, in whole milliseconds, and the percent it is sped up."""

    group: int
    start_ms: int
    end_ms: int
    speed_up_percent: int


@dataclass(frozen=True, slots=True)
class SignSelection:
    """Accepted sign readings and the decision taken on every candidate group, with its weight margin when weighed."""

    placements: tuple[SignPlacement, ...]
    decisions: tuple[tuple[int, str], ...]
    margins: tuple[tuple[int, float], ...]


@dataclass(frozen=True, slots=True)
class _Reading:
    """One accepted sign: its recording as spoken, its place at the chosen speed and the run sharing that speed."""

    candidate: SignCandidate
    recording: NormalizedClip
    placed: NormalizedClip
    run: int

    @property
    def start_frame(self) -> int:
        return _frames(self.placed.timed_clip.start_ms, self.placed.sample_rate)

    @property
    def end_frame(self) -> int:
        return self.start_frame + self.placed.frame_count

    @property
    def speed_up_percent(self) -> int:
        return self.placed.timed_clip.speed_up_percent


def shortened(clip: NormalizedClip, percent: int) -> NormalizedClip:
    """Return the clip with the length it takes read *percent* faster, without rendering it."""
    return replace(
        clip,
        timed_clip=replace(clip.timed_clip, speed_up_percent=percent),
        frame_count=math.ceil(clip.frame_count * 100 / (100 + percent)),
    )


@dataclass(frozen=True, slots=True)
class SignSpeed:
    """Largest percent a sign may be sped up to fit its pause, and what renders a sped-up recording."""

    limit_percent: int = 0
    render: SignRenderer = shortened


def write_sign_candidates(candidates: Sequence[SignCandidate], destination: Path) -> Path:
    """Write sign candidates as private JSON for the synthesis task."""
    payload: list[dict[str, object]] = [
        {
            "group": candidate.group,
            "start_ms": candidate.start,
            "end_ms": candidate.end,
            "text": candidate.text,
            "key": candidate.key,
            "weight_for": candidate.weight_for,
            "weight_against": candidate.weight_against,
        }
        for candidate in candidates
    ]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return destination


def load_sign_candidates(path: Path) -> tuple[SignCandidate, ...]:
    """Load sign candidates written by ``write_sign_candidates``."""
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        msg: str = "Sign candidates must be a list"
        raise TypeError(msg)
    return tuple(
        SignCandidate(
            int(item["group"]),
            int(item["start_ms"]),
            int(item["end_ms"]),
            str(item["text"]),
            str(item["key"]),
            float(item["weight_for"]),
            float(item["weight_against"]),
        )
        for item in payload
    )


def free_intervals(plan: TimelinePlan) -> tuple[Interval, ...]:
    """Return the narrator frames no spoken line needs, each kept a breath away from the lines around it."""
    breath: int = _frames(SIGN_BREATH_MS, plan.sample_rate)
    raw: list[Interval] = []
    previous_end: int = 0
    for placement in plan.placements:
        if placement.reason is PlacementReason.ON_TIME:
            raw.append((previous_end, placement.start_frame))
        previous_end = placement.end_frame
    raw.append((previous_end, None))
    narrowed: list[Interval] = [(start + breath, None if end is None else end - breath) for start, end in raw]
    return tuple((start, end) for start, end in narrowed if end is None or start < end)


def reachable_signs(
    candidates: Sequence[SignCandidate], intervals: Sequence[Interval], sample_rate: int
) -> tuple[SignCandidate, ...]:
    """Return the candidates with free frames inside the span their reading may take."""
    return tuple(
        candidate
        for candidate in candidates
        if any(_overlap(interval, _area(candidate, sample_rate)) for interval in intervals)
    )


def select_signs(
    candidates: Sequence[SignCandidate],
    clips: Mapping[int, NormalizedClip],
    lines: tuple[NormalizedClip, ...],
    mode: str,
    speed: SignSpeed = SignSpeed(),
) -> SignSelection:
    """Place sign readings greedily in sign order, sped up only where they miss a pause, moving no spoken line."""
    baseline: TimelinePlan | None = plan_timeline(lines)
    if baseline is None:
        return SignSelection((), tuple((candidate.group, "no_pause") for candidate in candidates), ())
    selector = _Selector(baseline, lines, mode, speed)
    for candidate in candidates:
        selector.consider(candidate, clips.get(candidate.group))
    return SignSelection(selector.placements, tuple(selector.decisions), tuple(selector.margins))


class _Selector:
    __slots__ = (
        "_baseline_starts",
        "_lines",
        "_mode",
        "_pauses",
        "_readings",
        "_sample_rate",
        "_speed",
        "decisions",
        "margins",
    )

    def __init__(self, baseline: TimelinePlan, lines: tuple[NormalizedClip, ...], mode: str, speed: SignSpeed) -> None:
        self._lines: tuple[NormalizedClip, ...] = lines
        self._mode: str = mode
        self._speed: SignSpeed = speed
        self._sample_rate: int = baseline.sample_rate
        self._baseline_starts: dict[str, int] = {item.request_id: item.start_frame for item in baseline.placements}
        self._pauses: tuple[Interval, ...] = free_intervals(baseline)
        self._readings: tuple[_Reading, ...] = ()
        self.decisions: list[tuple[int, str]] = []
        self.margins: list[tuple[int, float]] = []

    @property
    def placements(self) -> tuple[SignPlacement, ...]:
        timed: list[tuple[int, TimedClip]] = [(item.candidate.group, item.placed.timed_clip) for item in self._readings]
        return tuple(SignPlacement(group, clip.start_ms, clip.end_ms, clip.speed_up_percent) for group, clip in timed)

    def consider(self, candidate: SignCandidate, clip: NormalizedClip | None) -> None:
        area: tuple[int, int] = _area(candidate, self._sample_rate)
        free: tuple[Interval, ...] = tuple(
            interval for interval in self._free(self._readings) if _overlap(interval, area)
        )
        if not free:
            self.decisions.append((candidate.group, "no_pause"))
            return
        if clip is None:
            self.decisions.append((candidate.group, "missing"))
            return
        self.decisions.append((candidate.group, self._decide(candidate, clip, free)))

    def _decide(self, candidate: SignCandidate, clip: NormalizedClip, free: tuple[Interval, ...]) -> str:
        fitted: bool = False
        margins: list[float] = []
        chosen: tuple[_Reading, ...] | None = None
        for readings in self._options(candidate, clip, free):
            fitted = True
            if self._mode == _SMART:
                margins.append(self._margin(readings[-1]))
            if not margins or margins[-1] >= SIGN_MARGIN:
                chosen = readings
                break
        if margins:
            self.margins.append((candidate.group, max(margins)))
        if chosen is None:
            return "weight" if fitted else "no_pause"
        if not self._keeps_lines(chosen):
            return "late"
        self._readings = chosen
        return "read"

    def _options(
        self, candidate: SignCandidate, clip: NormalizedClip, free: tuple[Interval, ...]
    ) -> Iterator[tuple[_Reading, ...]]:
        short: list[tuple[Interval, int]] = []
        for interval in free:
            run: tuple[_Reading, ...] = self._run_before(candidate, interval)
            speed: int = run[-1].speed_up_percent if run else 0
            readings: tuple[_Reading, ...] | None = self._read(candidate, clip, interval, range(speed, speed + 1))
            if readings is None:
                short.append((interval, speed))
            else:
                yield readings
        last_start: int = max((reading.start_frame for reading in self._readings), default=0)
        for interval, speed in short:
            _, end = interval
            if end is not None and end <= last_start:
                continue
            readings = self._read(candidate, clip, interval, range(speed + 1, self._speed.limit_percent + 1))
            if readings is not None:
                yield readings

    def _read(
        self, candidate: SignCandidate, clip: NormalizedClip, interval: Interval, percents: range
    ) -> tuple[_Reading, ...] | None:
        """Return all readings with the sign added to *interval*, its run at the first of *percents* that fits."""
        before: tuple[_Reading, ...] = self._run_before(candidate, interval)
        others: tuple[_Reading, ...] = tuple(reading for reading in self._readings if reading not in before)
        room: Interval = next(item for item in self._free(others) if item[1] == interval[1])
        signs: list[tuple[SignCandidate, NormalizedClip]] = [(item.candidate, item.recording) for item in before]
        signs.append((candidate, clip))
        for percent in percents:
            if self._row(signs, room, percent, shortened) is None:
                continue
            placed: list[NormalizedClip] | None = self._row(signs, room, percent, self._speed.render)
            if placed is None:
                continue
            run: int = before[0].run if before else candidate.group
            moved: list[_Reading] = [
                _Reading(sign, recording, item, run) for (sign, recording), item in zip(signs, placed, strict=True)
            ]
            by_group: dict[int, _Reading] = {reading.candidate.group: reading for reading in moved}
            kept: list[_Reading] = [by_group.get(item.candidate.group, item) for item in self._readings]
            return (*kept, moved[-1])
        return None

    def _row(
        self,
        signs: Sequence[tuple[SignCandidate, NormalizedClip]],
        room: Interval,
        percent: int,
        render: SignRenderer,
    ) -> list[NormalizedClip] | None:
        """Place the signs one after another in *room*, or return None at the first that does not fit."""
        start, end = room
        placed: list[NormalizedClip] = []
        for candidate, recording in signs:
            area_start, area_end = _area(candidate, self._sample_rate)
            start_ms: int = math.ceil(max(area_start, start) * 1000 / self._sample_rate)
            clip: NormalizedClip = render(recording, percent) if percent else recording
            finish: int = _frames(start_ms, self._sample_rate) + clip.frame_count
            if finish > _bounded(end, area_end):
                return None
            placed.append(self._timed(clip, start_ms))
            start = finish + self._breath
        return placed

    def _run_before(self, candidate: SignCandidate, interval: Interval) -> tuple[_Reading, ...]:
        """Return the run the sign continues when read in *interval*, empty when it starts its own."""
        start, _ = interval
        previous: _Reading | None = next(
            (item for item in self._readings if item.end_frame + self._breath == start), None
        )
        if previous is None:
            return ()
        reading_start: int = max(_area(candidate, self._sample_rate)[0], start)
        if reading_start - previous.end_frame > _frames(SIGN_RUN_GAP_MS, self._sample_rate):
            return ()
        return tuple(item for item in self._readings if item.run == previous.run)

    def _free(self, readings: tuple[_Reading, ...]) -> tuple[Interval, ...]:
        """Return the pauses without the frames *readings* take and the breath around them."""
        free: list[Interval] = list(self._pauses)
        for reading in readings:
            index: int = next(
                index
                for index, (start, end) in enumerate(free)
                if start <= reading.start_frame and (end is None or reading.end_frame <= end)
            )
            start, end = free[index]
            pieces: list[Interval] = []
            if reading.start_frame - self._breath > start:
                pieces.append((start, reading.start_frame - self._breath))
            if end is None or reading.end_frame + self._breath < end:
                pieces.append((reading.end_frame + self._breath, end))
            free[index : index + 1] = pieces
        return tuple(free)

    @property
    def _breath(self) -> int:
        return _frames(SIGN_BREATH_MS, self._sample_rate)

    def _margin(self, reading: _Reading) -> float:
        """Weigh the sign by its recording as spoken, so speeding it up never makes it matter more."""
        candidate: SignCandidate = reading.candidate
        start_ms: float = reading.start_frame * 1000 / self._sample_rate
        previous: list[int] = [item.start_frame for item in self._readings if item.candidate.key == candidate.key]
        return place_margin(
            candidate.weight_for,
            candidate.weight_against,
            reading_ms=reading.recording.frame_count * 1000 / self._sample_rate,
            overrun_ms=reading.end_frame * 1000 / self._sample_rate - candidate.end,
            repeat_gap_ms=start_ms - previous[-1] * 1000 / self._sample_rate if previous else None,
        )

    def _timed(self, clip: NormalizedClip, start_ms: int) -> NormalizedClip:
        end_ms: int = start_ms + math.ceil(clip.frame_count * 1000 / self._sample_rate)
        return replace(clip, timed_clip=replace(clip.timed_clip, start_ms=start_ms, end_ms=end_ms))

    def _keeps_lines(self, readings: tuple[_Reading, ...]) -> bool:
        plan: TimelinePlan | None = plan_timeline((*self._lines, *(reading.placed for reading in readings)))
        if plan is None:
            return False
        return all(
            item.start_frame == self._baseline_starts[item.request_id]
            for item in plan.placements
            if item.request_id in self._baseline_starts
        )


def _area(candidate: SignCandidate, sample_rate: int) -> tuple[int, int]:
    return _frames(max(candidate.start, 0), sample_rate), _frames(max(candidate.end, 0) + SIGN_AFTER_MS, sample_rate)


def _overlap(interval: Interval, area: tuple[int, int]) -> bool:
    start, end = interval
    return max(start, area[0]) < _bounded(end, area[1])


def _bounded(end: int | None, limit: int) -> int:
    return limit if end is None else min(end, limit)


def _frames(milliseconds: int, sample_rate: int) -> int:
    return (milliseconds * sample_rate + 500) // 1000
