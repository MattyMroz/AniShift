from __future__ import annotations

import re
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from conftest import HANG_GUARD_S
from rich.cells import cell_len
from rich.text import Text

from anishift.application import ArtifactKind, RunEvent, RunEventKind, TaskKind, TaskState
from anishift.cli.interactive.progress import RichRunProgress, render_material_progress
from anishift.cli.run import PreparedAutoRun


class _BlockingInvalidate:
    def __init__(self) -> None:
        self.armed: threading.Event = threading.Event()
        self.entered: threading.Event = threading.Event()
        self.release: threading.Event = threading.Event()
        self.calls: int = 0

    def __call__(self) -> None:
        self.calls += 1
        if self.armed.is_set() and not self.entered.is_set():
            self.entered.set()
            assert self.release.wait(timeout=HANG_GUARD_S)


def _prepared(
    groups: tuple[tuple[str, str], ...],
    tasks: tuple[tuple[str, str, TaskKind], ...],
) -> PreparedAutoRun:
    workspace_groups: tuple[SimpleNamespace, ...] = tuple(
        SimpleNamespace(
            group_id=group_id,
            source=SimpleNamespace(stem=stem),
            artifacts=(SimpleNamespace(kind=ArtifactKind.VIDEO_MKV, path=Path(f"{stem}.mkv")),),
        )
        for group_id, stem in groups
    )
    plan_groups: tuple[SimpleNamespace, ...] = tuple(SimpleNamespace(group_id=group_id) for group_id, _ in groups)
    plan_tasks: tuple[SimpleNamespace, ...] = tuple(
        SimpleNamespace(task_id=task_id, group_id=group_id, kind=kind) for task_id, group_id, kind in tasks
    )
    value: SimpleNamespace = SimpleNamespace(
        preset_id="default",
        workspace=SimpleNamespace(groups=workspace_groups),
        group_ids=tuple(group_id for group_id, _ in groups),
        plan=SimpleNamespace(groups=plan_groups, tasks=plan_tasks),
    )
    return cast("PreparedAutoRun", value)


def _event(  # noqa: PLR0913
    sequence: int,
    kind: RunEventKind,
    *,
    group_id: str | None = "group-1",
    task_id: str | None = None,
    state: TaskState | None = None,
    progress_percent: int | None = None,
    message: str | None = None,
) -> RunEvent:
    return RunEvent(
        run_id="run-1",
        sequence=sequence,
        kind=kind,
        group_id=group_id,
        task_id=task_id,
        state=state,
        progress_percent=progress_percent,
        message=message,
    )


def _lines(progress: RichRunProgress, columns: int = 140) -> list[str]:
    return progress.render(columns).plain.split("\n")


def _parse(plain: str) -> list[tuple[str, int | None]]:
    rows: list[tuple[str, int | None]] = []
    for line in plain.split("\n"):
        head, percent_text, _ = line.split(" | ")
        percent: int | None = None if percent_text.strip() == "--" else int(percent_text.strip().rstrip("%"))
        rows.append((" ".join(head.rstrip("\u2588\u258c\u2591 ").split()), percent))
    return rows


def _rows(progress: RichRunProgress, columns: int = 140) -> list[tuple[str, int | None]]:
    return _parse(progress.render(columns).plain)


def _styles(progress: RichRunProgress, columns: int = 140) -> set[str]:
    return {str(span.style) for span in progress.render(columns).spans}


def _all_stages() -> tuple[tuple[str, str, TaskKind], ...]:
    return (
        ("extract", "group-1", TaskKind.EXTRACT_SUBTITLES),
        ("translate", "group-1", TaskKind.TRANSLATE_SUBTITLES),
        ("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),
        ("mix", "group-1", TaskKind.MIX_NARRATION),
    )


def test_progress_preallocates_rows_in_natural_order() -> None:
    frames: list[str] = []
    prepared: PreparedAutoRun = _prepared((("group-2", "Odcinek 02"), ("group-10", "Odcinek 10")), ())

    with RichRunProgress(prepared, lambda: frames.append("frame")) as progress:
        rows: list[tuple[str, int | None]] = _rows(progress)

    assert progress.row_count == 2
    assert rows == [
        ("Wyodrębnianie Odcinek 02.mkv", 0),
        ("Wyodrębnianie Odcinek 10.mkv", 0),
    ]
    assert frames == ["frame", "frame"]


@pytest.mark.parametrize("columns", [80, 120])
@pytest.mark.parametrize("kind", [TaskKind.SYNTHESIZE_SPEECH, TaskKind.EXTRACT_TRACKS])
def test_download_matches_full_processing_geometry_and_rich_spans(
    monkeypatch: pytest.MonkeyPatch, columns: int, kind: TaskKind
) -> None:
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: clock[0])
    prepared: PreparedAutoRun = _prepared((("group-1", "Episode 01"),), (("task", "group-1", kind),))
    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="task"))
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="task", progress_percent=37))
        clock[0] = 112.5
        original: Text = progress.render(columns)
        download: Text = render_material_progress("Episode 01.mkv", "Pobieranie", 0.37, columns, elapsed_seconds=12.5)
    assert download.plain == f"{'Pobieranie':15}" + original.plain[15:]
    assert download.spans == original.spans
    assert " |  37% | 00:00:12.500" in download.plain
    assert download.plain.index("Episode") == 16
    assert download.cell_len == original.cell_len


@pytest.mark.parametrize("kind", [ArtifactKind.SOURCE_AUDIO, ArtifactKind.SOURCE_SUBTITLES])
def test_local_standalone_progress_preserves_concrete_filename(kind: ArtifactKind) -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Episode"),), ())
    path: Path = Path("Episode.flac" if kind is ArtifactKind.SOURCE_AUDIO else "Episode.srt")
    group: SimpleNamespace = cast("SimpleNamespace", prepared.workspace.groups[0])
    group.artifacts = (SimpleNamespace(kind=kind, path=path),)
    assert path.name in RichRunProgress(prepared, lambda: None).render(120).plain


def test_an_unmeasured_row_displays_numeric_fallback_without_changing_measurement() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),), (("extract", "group-1", TaskKind.EXTRACT_TRACKS),)
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="extract"))
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="extract", message="working"))
        line: str = _lines(progress)[0]

    assert re.fullmatch(
        r"Wyodrębnianie {3}Odcinek 01\.mkv +[\u2591]+ \|   0% \| \d\d:\d\d:\d\d\.\d\d\d",
        line,
    )


@pytest.mark.parametrize("columns", [80, 120])
def test_new_work_starts_zero_and_unknown_activity_retains_last_value_across_background_completion(
    monkeypatch: pytest.MonkeyPatch, columns: int
) -> None:
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: 100.0)
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Episode"),),
        (*_all_stages(), ("publish", "group-1", TaskKind.PUBLISH_ARTIFACT)),
    )
    with RichRunProgress(prepared, lambda: None) as progress:
        assert " |   0% | 00:00:00.000" in progress.render(columns).plain
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="extract"))
        assert " |   0% | 00:00:00.000" in progress.render(columns).plain
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="extract", progress_percent=100))
        progress.emit(_event(3, RunEventKind.TASK_STARTED, task_id="tts"))
        assert _rows(progress) == [("Nagrywanie Episode.mkv", 0)]
        progress.emit(_event(4, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=40))
        progress.emit(_event(5, RunEventKind.TASK_PROGRESS, task_id="tts", message="working"))
        assert _rows(progress) == [("Nagrywanie Episode.mkv", 40)]
        progress.emit(_event(6, RunEventKind.TASK_STARTED, task_id="publish"))
        progress.emit(_event(7, RunEventKind.TASK_FINISHED, task_id="publish", state=TaskState.SUCCEEDED))
        assert _rows(progress) == [("Nagrywanie Episode.mkv", 40)]


def test_task_clock_runs_through_unknown_activity_and_retries_and_freezes_only_while_unobserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock: list[float] = [100.0]
    monkeypatch.setattr("anishift.cli.interactive.progress.time.monotonic", lambda: clock[0])
    prepared: PreparedAutoRun = _prepared((("group-1", "Episode"),), (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),))
    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts"))
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=17))
        clock[0] = 102.0
        progress.emit(_event(3, RunEventKind.TASK_PROGRESS, task_id="tts", message="waiting"))
        clock[0] = 110.0
        progress.emit(_event(4, RunEventKind.TASK_RETRY, task_id="tts", message="TTS retry 1/3"))
        clock[0] = 120.0
        assert "17% | 00:00:20.000" in progress.render(120).plain
        progress.emit(_event(5, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=42))
        clock[0] = 123.0
        progress.observe_activity(active=False)
        clock[0] = 130.0
        assert "42% | 00:00:23.000" in progress.render(120).plain
        progress.observe_activity(active=True)
        clock[0] = 132.0
        assert "42% | 00:00:25.000" in progress.render(120).plain


def test_cover_composition_names_its_stage_and_uses_only_reported_progress() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Cover"),), (("cover", "group-1", TaskKind.COMPOSE_COVER),))
    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="cover"))
        assert _rows(progress) == [("Okładka Cover.mkv", 0)]
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="cover", progress_percent=35))
        assert _rows(progress) == [("Okładka Cover.mkv", 35)]


def test_file_reuses_one_row_across_every_auto_stage() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Odcinek 01"),), _all_stages())
    seen: list[tuple[str, int | None]] = []

    with RichRunProgress(prepared, lambda: None) as progress:
        for event in (
            _event(1, RunEventKind.TASK_STARTED, task_id="extract", state=TaskState.RUNNING),
            _event(2, RunEventKind.TASK_PROGRESS, task_id="extract", progress_percent=100),
            _event(3, RunEventKind.TASK_STARTED, task_id="translate", state=TaskState.RUNNING),
            _event(4, RunEventKind.TASK_PROGRESS, task_id="translate", progress_percent=100),
            _event(5, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING),
            _event(6, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=40),
            _event(7, RunEventKind.TASK_RETRY, task_id="tts", message="TTS retry 2/3"),
            _event(8, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=50),
            _event(9, RunEventKind.TASK_PROGRESS, task_id="mix", progress_percent=0, message="mixing"),
            _event(10, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED),
        ):
            progress.emit(event)
            seen.append(_rows(progress)[0])

    assert progress.row_count == 1
    assert seen == [
        ("Wyodrębnianie Odcinek 01.mkv", 0),
        ("Wyodrębnianie Odcinek 01.mkv", 100),
        ("Tłumaczenie Odcinek 01.mkv", 0),
        ("Tłumaczenie Odcinek 01.mkv", 100),
        ("Nagrywanie Odcinek 01.mkv", 0),
        ("Nagrywanie Odcinek 01.mkv", 40),
        ("Ponawianie Odcinek 01.mkv", 40),
        ("Nagrywanie Odcinek 01.mkv", 50),
        ("Miksowanie Odcinek 01.mkv", 0),
        ("✓ Gotowe Odcinek 01.mkv", 100),
    ]


def test_bulk_extraction_forwards_every_percent_without_averaging() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("extract", "group-1", TaskKind.EXTRACT_TRACKS),),
    )
    percents: list[int | None] = []

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="extract", state=TaskState.RUNNING))
        for sequence, percent in ((2, 12), (3, 56), (4, 100)):
            progress.emit(_event(sequence, RunEventKind.TASK_PROGRESS, task_id="extract", progress_percent=percent))
            percents.append(_rows(progress)[0][1])

    assert percents == [12, 56, 100]
    assert _rows(progress)[0][0] == "Wyodrębnianie Odcinek 01.mkv"


def test_extraction_keeps_the_backend_percent_even_when_it_drops() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("extract", "group-1", TaskKind.EXTRACT_TRACKS),),
    )
    percents: list[int | None] = []

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="extract", state=TaskState.RUNNING))
        for sequence, percent in ((2, 56), (3, 55)):
            progress.emit(_event(sequence, RunEventKind.TASK_PROGRESS, task_id="extract", progress_percent=percent))
            percents.append(_rows(progress)[0][1])

    assert percents == [56, 55]


def test_tts_keeps_a_monotonic_visible_percentage() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),),
    )
    percents: list[int | None] = []

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        for sequence, percent in ((2, 75), (3, 25)):
            progress.emit(_event(sequence, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=percent))
            percents.append(_rows(progress)[0][1])

    assert percents == [75, 75]


def test_a_synthesizing_row_names_only_the_file() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        description: str = _rows(progress)[0][0]

    assert description == "Nagrywanie Odcinek 01.mkv"
    assert "\u00b7" not in description


def test_a_retry_keeps_the_stage_column_separate_from_the_filename() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        before: str = _lines(progress)[0]
        progress.emit(_event(2, RunEventKind.TASK_RETRY, task_id="tts", message="TTS retry 2/3"))
        after: str = _lines(progress)[0]

    assert _rows(progress)[0][0] == "Ponawianie Odcinek 01.mkv"
    assert "2/3" not in after
    assert before.startswith("Nagrywanie      Odcinek 01.mkv ")
    assert after.startswith("Ponawianie      Odcinek 01.mkv ")
    assert before.index("Odcinek") == after.index("Odcinek") == 16
    assert "warning" in _styles(progress)


@pytest.mark.parametrize("kind", list(TaskKind))
def test_every_task_kind_shows_a_polish_stage_label(kind: TaskKind) -> None:
    expected: str = {
        TaskKind.EXTRACT_AUDIO: "Wyodrębnianie",
        TaskKind.EXTRACT_SUBTITLES: "Wyodrębnianie",
        TaskKind.EXTRACT_TRACKS: "Wyodrębnianie",
        TaskKind.NORMALIZE_SUBTITLES: "Wyodrębnianie",
        TaskKind.TRANSLATE_SUBTITLES: "Tłumaczenie",
        TaskKind.SPLIT_SUBTITLES: "Tłumaczenie",
        TaskKind.SYNTHESIZE_SPEECH: "Nagrywanie",
        TaskKind.TRANSCODE_AUDIO: "Miksowanie",
        TaskKind.MIX_NARRATION: "Miksowanie",
        TaskKind.COMPOSE_MKV: "Składanie",
        TaskKind.COMPOSE_MP4: "Składanie",
        TaskKind.COMPOSE_COVER: "Okładka",
        TaskKind.PUBLISH_ARTIFACT: "Zapisywanie",
    }[kind]
    prepared: PreparedAutoRun = _prepared((("group-1", "Odcinek 01"),), (("task", "group-1", kind),))

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="task", state=TaskState.RUNNING))
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="task", progress_percent=30))

    assert _rows(progress) == [(f"{expected} Odcinek 01.mkv", 30)]


@pytest.mark.parametrize(
    ("phase", "label"),
    [
        ("normalizing", "Miksowanie"),
        ("timeline", "Miksowanie"),
        ("mixing", "Miksowanie"),
        ("narration_resume", "Miksowanie"),
        ("skipped_no_spoken", "Brak mowy"),
    ],
)
def test_every_audio_phase_reuses_the_file_row(phase: str, label: str) -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("mix", "group-1", TaskKind.MIX_NARRATION),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_PROGRESS, task_id="mix", progress_percent=0, message=phase))

    assert progress.row_count == 1
    assert _rows(progress) == [(f"{label} Odcinek 01.mkv", 0)]
    assert " |   0% | " in progress.render(140).plain


def test_translation_retry_displays_zero_before_any_measurement() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("translate", "group-1", TaskKind.TRANSLATE_SUBTITLES),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="translate", state=TaskState.RUNNING))
        progress.emit(_event(2, RunEventKind.TASK_RETRY, task_id="translate", message="llm retry 1/3"))
        progress.emit(_event(3, RunEventKind.TASK_FALLBACK, task_id="translate", message="llm fallback"))

    assert _rows(progress) == [("Ponawianie Odcinek 01.mkv", 0)]


def test_render_progress_uses_backend_measurements_and_brand_gradient() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Episode"),),
        (("compose", "group-1", TaskKind.COMPOSE_MKV),),
    )
    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="compose", state=TaskState.RUNNING))
        assert _rows(progress) == [("Składanie Episode.mkv", 0)]
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="compose", progress_percent=60))
        assert _rows(progress) == [("Składanie Episode.mkv", 60)]
        colors: set[str] = {style for style in _styles(progress) if style.startswith("#")}
        assert len(colors) > 2


def test_early_publication_does_not_hide_later_speech_work() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Episode"),),
        (("publish", "group-1", TaskKind.PUBLISH_ARTIFACT), ("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH)),
    )
    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="publish", state=TaskState.RUNNING))
        assert _rows(progress) == [("Zapisywanie Episode.mkv", 0)]
        progress.emit(_event(2, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        progress.emit(_event(3, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=35))
        assert _rows(progress) == [("Nagrywanie Episode.mkv", 35)]


@pytest.mark.parametrize("publish_finishes_first", [False, True])
@pytest.mark.parametrize("kind", [TaskKind.SYNTHESIZE_SPEECH, TaskKind.MIX_NARRATION])
def test_background_publication_never_hides_active_speech(publish_finishes_first: bool, kind: TaskKind) -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Episode"),),
        (("publish", "group-1", TaskKind.PUBLISH_ARTIFACT), ("tts", "group-1", kind)),
    )
    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        phase: str | None = "mixing" if kind is TaskKind.MIX_NARRATION else None
        label: str = "Miksowanie" if phase else "Nagrywanie"
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=40, message=phase))
        progress.emit(_event(3, RunEventKind.TASK_STARTED, task_id="publish", state=TaskState.RUNNING))
        assert _rows(progress) == [(f"{label} Episode.mkv", 40)]
        finished: str = "publish" if publish_finishes_first else "tts"
        progress.emit(_event(4, RunEventKind.TASK_FINISHED, task_id=finished, state=TaskState.SUCCEEDED))
        if publish_finishes_first:
            progress.emit(_event(5, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=60))
            assert _rows(progress) == [(f"{label} Episode.mkv", 60)]
        else:
            assert _rows(progress) == [("Zapisywanie Episode.mkv", 0)]


def test_terminal_states_label_and_freeze_every_row() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"), ("group-2", "Odcinek 02"), ("group-3", "Odcinek 03")),
        (("translate", "group-2", TaskKind.TRANSLATE_SUBTITLES),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.FAILED))
        progress.emit(
            _event(2, RunEventKind.TASK_STARTED, group_id="group-2", task_id="translate", state=TaskState.RUNNING)
        )
        progress.emit(_event(3, RunEventKind.RUN_FINISHED, group_id=None, state=TaskState.CANCELLED))
        progress.emit(
            _event(4, RunEventKind.TASK_PROGRESS, group_id="group-2", task_id="translate", progress_percent=90)
        )

    assert _rows(progress) == [
        ("Błąd przetwarzania Odcinek 01.mkv", 0),
        ("Anulowane Odcinek 02.mkv", 0),
        ("Anulowane Odcinek 03.mkv", 0),
    ]
    assert {"error", "warning"} <= _styles(progress)


@pytest.mark.parametrize("columns", [80, 140])
def test_a_failed_row_keeps_every_filename_in_one_column(columns: int) -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Odcinek 01"), ("group-2", "Odcinek 02")), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.FAILED))
        lines: list[str] = _lines(progress, columns)
        window: list[str] = progress.render(columns, offset=1, limit=1).plain.split("\n")

    assert lines[0].index("Odcinek 01") == lines[1].index("Odcinek 02") == window[0].index("Odcinek 02")


def test_a_failed_run_marks_an_unstarted_row_not_processed() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Odcinek 01"),), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.RUN_FINISHED, group_id=None, state=TaskState.FAILED))

    assert _rows(progress) == [("Nie wykonano Odcinek 01.mkv", 0)]
    assert "error" in _styles(progress)


def test_a_bracketed_filename_survives_without_markup_escaping() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "[x]"),), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))
        line: str = _lines(progress)[0]

    assert "[x].mkv" in line
    assert "\\[" not in line
    assert "Gotowe" in line
    assert "100%" in line


def test_a_row_keeps_one_space_before_every_progress_separator() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Odcinek 01"),), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))
        line: str = _lines(progress)[0]

    assert re.search(r"[\u2588\u258c\u2591]+ \| +100% \| ", line)


def test_rendering_at_another_width_refits_rows_without_losing_state() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=40))
        wide: list[tuple[str, int | None]] = _rows(progress, 140)
        narrow: list[tuple[str, int | None]] = _rows(progress, 80)

    assert wide == [("Nagrywanie Odcinek 01.mkv", 40)]
    assert narrow == wide
    assert cell_len(_lines(progress, 140)[0]) <= 140
    assert cell_len(_lines(progress, 80)[0]) <= 80


def test_rendering_a_shorter_window_keeps_every_row_intact() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"), ("group-2", "Odcinek 02")),
        (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING))
        progress.emit(_event(2, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=40))
        full: list[tuple[str, int | None]] = _rows(progress)
        first_only: list[tuple[str, int | None]] = _parse(progress.render(140, limit=1).plain)
        last_only: list[tuple[str, int | None]] = _parse(progress.render(140, offset=1, limit=1).plain)

    assert full == [("Nagrywanie Odcinek 01.mkv", 40), ("Wyodrębnianie Odcinek 02.mkv", 0)]
    assert first_only == [full[0]]
    assert last_only == [full[1]]


@pytest.mark.parametrize("width", [40, 60, 80, 100, 140])
def test_every_file_fits_one_terminal_row(width: int) -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "[Erai-raws] Very Long Anime Episode Name - 06 [1080p CR WEB-DL AVC AAC][MultiSub]"),),
        (),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))
        lines: list[str] = _lines(progress, width)

    assert len(lines) == 1
    assert len(lines[0]) <= width
    assert "100%" in lines[0]


def test_file_bars_align_across_rows_of_different_name_length() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Short"), ("group-2", "A much longer episode filename")),
        (),
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))
        progress.emit(_event(2, RunEventKind.GROUP_FINISHED, group_id="group-2", state=TaskState.SUCCEEDED))
        lines: list[str] = _lines(progress)

    assert len(lines) == 2
    assert lines[0].index("\u2588") == lines[1].index("\u2588")
    assert all(re.search(r"[\u2588\u258c\u2591]+ \| +100% \| ", line) for line in lines)


def test_stale_events_and_events_after_close_are_ignored() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("translate", "group-1", TaskKind.TRANSLATE_SUBTITLES),),
    )
    progress: RichRunProgress = RichRunProgress(prepared, lambda: None)

    with progress:
        progress.emit(_event(2, RunEventKind.TASK_STARTED, task_id="translate", state=TaskState.RUNNING))
        progress.emit(_event(1, RunEventKind.TASK_PROGRESS, task_id="translate", progress_percent=50))
    progress.emit(_event(3, RunEventKind.TASK_PROGRESS, task_id="translate", progress_percent=80))

    assert _rows(progress) == [("Tłumaczenie Odcinek 01.mkv", 0)]


def test_events_from_another_run_are_ignored() -> None:
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("translate", "group-1", TaskKind.TRANSLATE_SUBTITLES),),
    )
    foreign: RunEvent = RunEvent(
        run_id="run-2",
        sequence=2,
        kind=RunEventKind.TASK_PROGRESS,
        group_id="group-1",
        task_id="translate",
        progress_percent=70,
    )

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.TASK_STARTED, task_id="translate", state=TaskState.RUNNING))
        progress.emit(foreign)

    assert progress.run_id == "run-1"
    assert _rows(progress) == [("Tłumaczenie Odcinek 01.mkv", 0)]


def test_concurrent_events_settle_in_sequence_order() -> None:
    invalidate: _BlockingInvalidate = _BlockingInvalidate()
    prepared: PreparedAutoRun = _prepared(
        (("group-1", "Odcinek 01"),),
        (("tts", "group-1", TaskKind.SYNTHESIZE_SPEECH),),
    )

    with RichRunProgress(prepared, invalidate) as progress:
        invalidate.armed.set()
        started: threading.Thread = threading.Thread(
            target=progress.emit,
            args=(_event(1, RunEventKind.TASK_STARTED, task_id="tts", state=TaskState.RUNNING),),
        )
        started.start()
        assert invalidate.entered.wait(timeout=HANG_GUARD_S)
        progressed: threading.Thread = threading.Thread(
            target=progress.emit,
            args=(_event(2, RunEventKind.TASK_PROGRESS, task_id="tts", progress_percent=50),),
        )
        progressed.start()
        progressed.join(timeout=HANG_GUARD_S)
        invalidate.release.set()
        started.join(timeout=HANG_GUARD_S)

    assert not started.is_alive()
    assert not progressed.is_alive()
    assert _rows(progress) == [("Nagrywanie Odcinek 01.mkv", 50)]


def test_widening_the_terminal_restores_the_full_source_filename() -> None:
    stem: str = "[Erai-raws] A Very Long Anime Episode Name - 06 [1080p CR WEB-DL AVC AAC][MultiSub]"
    prepared: PreparedAutoRun = _prepared((("group-1", stem),), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        narrow: str = progress.render(80).plain
        wide: str = progress.render(240).plain
        narrowed_again: str = progress.render(80).plain

    assert f"{stem}.mkv" not in narrow
    assert f"{stem}.mkv" in wide
    assert ".mkv" in narrow
    assert narrowed_again == narrow


@pytest.mark.parametrize("width", [0, 1, 8, 20, 28, 40, 60, 80, 140, 240])
@pytest.mark.parametrize("stem", ["日本語の長い名前" * 8, "Cafe\u0301 🧑\u200d💻 " * 8])
def test_unicode_progress_rows_fit_the_available_terminal_cells(width: int, stem: str) -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", stem),), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))
        line: str = progress.render(width).plain

    assert cell_len(line) <= width
    if width > 0:
        assert line.startswith("✓")
    if width >= 40:
        assert ".mkv" in line
        assert "100%" in line


def test_unicode_filename_widths_keep_bars_aligned_in_terminal_cells() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "日本語"), ("group-2", "Cafe\u0301 🧑\u200d💻")), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))
        progress.emit(_event(2, RunEventKind.GROUP_FINISHED, group_id="group-2", state=TaskState.SUCCEEDED))
        lines: list[str] = _lines(progress, 100)

    assert cell_len(lines[0].split("█", 1)[0]) == cell_len(lines[1].split("█", 1)[0])


def test_completed_progress_keeps_the_brand_gradient_and_leading_checkmark() -> None:
    prepared: PreparedAutoRun = _prepared((("group-1", "Episode"),), ())

    with RichRunProgress(prepared, lambda: None) as progress:
        progress.emit(_event(1, RunEventKind.GROUP_FINISHED, state=TaskState.SUCCEEDED))

    assert _rows(progress) == [("✓ Gotowe Episode.mkv", 100)]
    assert "success" not in _styles(progress)
    assert {"#0062fa", "#f9011a"} <= _styles(progress)
    assert "Episode" not in progress.render(120, include_completed=False).plain


@pytest.mark.parametrize("columns", [120, 160, 240])
def test_long_titles_do_not_shrink_the_full_progress_bar(columns: int) -> None:
    prepared = _prepared((("group-1", "A very long episode title " * 20),), ())
    with RichRunProgress(prepared, lambda: None) as progress:
        line: str = progress.render(columns).plain

    assert line.count("░") + line.count("█") == 40
    assert cell_len(line) == columns
    assert line.index("A very") == 16
