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

_READ: Final[str] = "read"
"""Decision on a sign the narrator reads."""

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

    @property
    def placement(self) -> SignPlacement:
        timed: TimedClip = self.placed.timed_clip
        return SignPlacement(self.candidate.group, timed.start_ms, timed.end_ms, timed.speed_up_percent)


@dataclass(frozen=True, slots=True)
class _Run:
    """Signs read one after another at one speed in one stretch of a pause, the last of them not accepted yet."""

    signs: tuple[tuple[SignCandidate, NormalizedClip], ...]
    room: Interval
    identity: int
    percent: int


@dataclass(frozen=True, slots=True)
class _Verdict:
    """Decision on one sign, all readings accepted after it and its best weight margin when weighed."""

    reason: str
    readings: tuple[_Reading, ...]
    margin: float | None = None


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
    """Place sign readings greedily in sign order, moving no spoken line.

    A sign that misses its pause is sped up only when every sign read without any speed-up is still read.
    """
    baseline: TimelinePlan | None = plan_timeline(lines)
    if baseline is None:
        return SignSelection((), tuple((candidate.group, "no_pause") for candidate in candidates), ())
    return _Selector(candidates, clips, lines, baseline, mode, speed).select()


class _Selector:
    __slots__ = (
        "_baseline_starts",
        "_breath",
        "_candidates",
        "_clips",
        "_lines",
        "_mode",
        "_pauses",
        "_rendered",
        "_sample_rate",
        "_speed",
    )

    def __init__(  # noqa: PLR0913, PLR0917 - one selection binds every input of select_signs and their timeline
        self,
        candidates: Sequence[SignCandidate],
        clips: Mapping[int, NormalizedClip],
        lines: tuple[NormalizedClip, ...],
        baseline: TimelinePlan,
        mode: str,
        speed: SignSpeed,
    ) -> None:
        self._candidates: Sequence[SignCandidate] = candidates
        self._clips: Mapping[int, NormalizedClip] = clips
        self._lines: tuple[NormalizedClip, ...] = lines
        self._mode: str = mode
        self._speed: SignSpeed = speed
        self._sample_rate: int = baseline.sample_rate
        self._breath: int = _frames(SIGN_BREATH_MS, baseline.sample_rate)
        self._baseline_starts: dict[str, int] = {item.request_id: item.start_frame for item in baseline.placements}
        self._pauses: tuple[Interval, ...] = free_intervals(baseline)
        self._rendered: dict[tuple[int, int], NormalizedClip] = {}

    def select(self) -> SignSelection:
        limit: int = self._speed.limit_percent
        as_spoken: frozenset[int] = self._finish(0, ()) if limit else frozenset()
        readings: tuple[_Reading, ...] = ()
        decisions: list[tuple[int, str]] = []
        margins: list[tuple[int, float]] = []
        for index, candidate in enumerate(self._candidates):
            verdict: _Verdict = self._consider(candidate, readings, hurry=False)
            if verdict.reason != _READ and limit:
                hurried: _Verdict = self._consider(candidate, readings, hurry=True)
                if hurried.reason == _READ and as_spoken <= self._finish(index + 1, hurried.readings):
                    verdict = hurried
            readings = verdict.readings
            decisions.append((candidate.group, verdict.reason))
            if verdict.margin is not None:
                margins.append((candidate.group, verdict.margin))
        placements: tuple[SignPlacement, ...] = tuple(reading.placement for reading in readings)
        return SignSelection(placements, tuple(decisions), tuple(margins))

    def _finish(self, index: int, readings: tuple[_Reading, ...]) -> frozenset[int]:
        """Return the groups read once the signs from *index* on join *readings* without any new speed-up."""
        for candidate in self._candidates[index:]:
            readings = self._consider(candidate, readings, hurry=False).readings
        return frozenset(reading.candidate.group for reading in readings)

    def _consider(self, candidate: SignCandidate, readings: tuple[_Reading, ...], *, hurry: bool) -> _Verdict:
        reachable: tuple[Interval, ...] = self._reachable(candidate, readings)
        if not reachable:
            return _Verdict("no_pause", readings)
        if candidate.group not in self._clips:
            return _Verdict("missing", readings)
        options: Iterator[tuple[_Reading, ...]] = (self._hurried if hurry else self._unhurried)(
            candidate, reachable, readings
        )
        reason: str = "no_pause"
        margins: list[float] = []
        for option in options:
            reason = "weight"
            if self._mode == _SMART:
                margins.append(self._margin(option[-1], readings))
            if margins and margins[-1] < SIGN_MARGIN:
                continue
            kept: bool = self._keeps_lines(option)
            return _Verdict(_READ if kept else "late", option if kept else readings, max(margins, default=None))
        return _Verdict(reason, readings, max(margins, default=None))

    def _reachable(self, candidate: SignCandidate, readings: tuple[_Reading, ...]) -> tuple[Interval, ...]:
        area: tuple[int, int] = _area(candidate, self._sample_rate)
        return tuple(interval for interval in self._free(readings) if _overlap(interval, area))

    def _unhurried(
        self, candidate: SignCandidate, reachable: tuple[Interval, ...], readings: tuple[_Reading, ...]
    ) -> Iterator[tuple[_Reading, ...]]:
        """Yield the readings with the sign added to each interval it fits at the speed its run already has."""
        for interval in reachable:
            run: _Run = self._run(candidate, interval, readings)
            joined: tuple[_Reading, ...] | None = self._join(run, run.percent, readings)
            if joined is not None:
                yield joined

    def _hurried(
        self, candidate: SignCandidate, reachable: tuple[Interval, ...], readings: tuple[_Reading, ...]
    ) -> Iterator[tuple[_Reading, ...]]:
        """Yield the readings with the sign added to each interval only a faster run fits, never before a later sign."""
        last_start: int = max((reading.start_frame for reading in readings), default=0)
        for interval in reachable:
            _, end = interval
            if end is not None and end <= last_start:
                continue
            run: _Run = self._run(candidate, interval, readings)
            if self._join(run, run.percent, readings) is not None:
                continue
            joined: tuple[_Reading, ...] | None = self._join_faster(run, readings)
            if joined is not None:
                yield joined

    def _join_faster(self, run: _Run, readings: tuple[_Reading, ...]) -> tuple[_Reading, ...] | None:
        for percent in range(run.percent + 1, self._speed.limit_percent + 1):
            if self._row(run, percent, shortened) is None:
                continue
            joined: tuple[_Reading, ...] | None = self._join(run, percent, readings)
            if joined is not None:
                return joined
        return None

    def _join(self, run: _Run, percent: int, readings: tuple[_Reading, ...]) -> tuple[_Reading, ...] | None:
        """Return *readings* with the whole run read *percent* faster and its new sign last, or None when it misses."""
        placed: list[NormalizedClip] | None = self._row(run, percent, self._render)
        if placed is None:
            return None
        moved: dict[int, _Reading] = {
            candidate.group: _Reading(candidate, recording, clip, run.identity)
            for (candidate, recording), clip in zip(run.signs, placed, strict=True)
        }
        kept: list[_Reading] = [moved.pop(reading.candidate.group, reading) for reading in readings]
        return (*kept, *moved.values())

    def _row(self, run: _Run, percent: int, render: SignRenderer) -> list[NormalizedClip] | None:
        """Place the signs of a run one after another, or return None at the first that does not fit."""
        start, end = run.room
        placed: list[NormalizedClip] = []
        for candidate, recording in run.signs:
            area_start, area_end = _area(candidate, self._sample_rate)
            start_ms: int = math.ceil(max(area_start, start) * 1000 / self._sample_rate)
            clip: NormalizedClip = render(recording, percent) if percent else recording
            finish: int = _frames(start_ms, self._sample_rate) + clip.frame_count
            if finish > _bounded(end, area_end):
                return None
            placed.append(self._timed(clip, start_ms))
            start = finish + self._breath
        return placed

    def _render(self, recording: NormalizedClip, percent: int) -> NormalizedClip:
        key: tuple[int, int] = (recording.timed_clip.source_order, percent)
        if key not in self._rendered:
            self._rendered[key] = self._speed.render(recording, percent)
        return self._rendered[key]

    def _run(self, candidate: SignCandidate, interval: Interval, readings: tuple[_Reading, ...]) -> _Run:
        """Return the run the sign continues when read in *interval*, or a run of its own."""
        start, end = interval
        new: tuple[SignCandidate, NormalizedClip] = (candidate, self._clips[candidate.group])
        previous: _Reading | None = next((item for item in readings if item.end_frame + self._breath == start), None)
        reading_start: int = max(_area(candidate, self._sample_rate)[0], start)
        if previous is None or reading_start - previous.end_frame > _frames(SIGN_RUN_GAP_MS, self._sample_rate):
            return _Run((new,), interval, candidate.group, 0)
        signs: tuple[tuple[SignCandidate, NormalizedClip], ...] = tuple(
            (item.candidate, item.recording) for item in readings if item.run == previous.run
        )
        others: tuple[_Reading, ...] = tuple(item for item in readings if item.run != previous.run)
        room: Interval = next(item for item in self._free(others) if item[1] == end)
        return _Run((*signs, new), room, previous.run, previous.speed_up_percent)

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

    def _margin(self, reading: _Reading, readings: tuple[_Reading, ...]) -> float:
        """Weigh the sign by its recording as spoken, so speeding it up never makes it matter more."""
        candidate: SignCandidate = reading.candidate
        start_ms: float = reading.start_frame * 1000 / self._sample_rate
        previous: list[int] = [item.start_frame for item in readings if item.candidate.key == candidate.key]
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
