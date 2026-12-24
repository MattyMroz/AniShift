from __future__ import annotations

import base64
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import pytest

from anishift.services.composition.commands import CommandOutcome
from anishift.services.composition.config import CompositionConfig
from anishift.services.composition.errors import CompositionValidationError
from anishift.services.composition.service import CompositionService, _notify
from anishift.services.composition.types import (
    AttachedSubtitle,
    CompositionPlan,
    CompositionStatus,
    ContainerCompositionRequest,
    ContainerTarget,
    OutputVariant,
    SubtitleRole,
)

_SYSTEM_FONTS: Final[Path] = Path("C:/Windows/Fonts")
_needs_fonts = pytest.mark.skipif(
    not all((_SYSTEM_FONTS / name).is_file() for name in ("arial.ttf", "times.ttf", "verdana.ttf")),
    reason="Windows system fonts are not available",
)


class _FakeRunner:
    def __init__(self, *, produces: Path | None = None, payload: bytes = b"result") -> None:
        self._produces = produces
        self._payload = payload
        self.commands: list[tuple[str, ...]] = []

    def run(self, command: Any, **kwargs: Any) -> CommandOutcome:
        self.commands.append(tuple(command))
        if self._produces is not None:
            self._produces.write_bytes(self._payload)
        return CommandOutcome(command=tuple(command), returncode=0, stderr="", had_warnings=False)


class _FailingRunner:
    def run(self, command: Any, **kwargs: Any) -> CommandOutcome:
        raise CompositionValidationError("merge failed")


class _ContainerRunner:
    def __init__(self, *, progress_line: str | None = None) -> None:
        self.commands: list[tuple[str, ...]] = []
        self._progress_line: str | None = progress_line

    def run(self, command: Any, **kwargs: Any) -> CommandOutcome:
        captured = tuple(command)
        self.commands.append(captured)
        destination = Path(captured[captured.index("--output") + 1]) if "--output" in captured else Path(captured[-1])
        destination.write_bytes(b"container")
        if self._progress_line is not None:
            percent: int | None = kwargs["progress"](self._progress_line)
            assert percent is not None
            kwargs["on_percent"](percent)
        return CommandOutcome(command=captured, returncode=0, stderr="", had_warnings=False)


def _service(runner: Any, tmp_path: Path) -> CompositionService:
    return CompositionService(
        CompositionConfig(),
        runner=runner,
        mkvmerge=tmp_path / "mkvmerge.exe",
        ffmpeg=tmp_path / "ffmpeg.exe",
        ffprobe=tmp_path / "ffprobe.exe",
    )


def test_compose_without_material_is_skipped(tmp_path: Path) -> None:
    plan = CompositionPlan(
        source_path=tmp_path / "Episode.mkv",
        variant=OutputVariant.MERGE,
        destination=tmp_path / "output" / "Episode.pl.mkv",
    )

    result = _service(_FakeRunner(), tmp_path).compose(plan)

    assert result.status is CompositionStatus.SKIPPED_NOTHING_TO_ADD
    assert result.output_path is None


def test_failed_merge_keeps_inputs_and_source(tmp_path: Path) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    lector = tmp_path / "Episode.eac3"
    lector.write_bytes(b"audio")
    plan = CompositionPlan(
        source_path=source,
        variant=OutputVariant.MERGE,
        narration_audio=lector,
        destination=tmp_path / "output" / "Episode.pl.mkv",
    )

    with pytest.raises(CompositionValidationError):
        _service(_FailingRunner(), tmp_path).compose(plan)

    assert source.read_bytes() == b"source"
    assert lector.read_bytes() == b"audio"
    assert list((tmp_path / "output").glob("*.mkv")) == []


def test_players_moves_products_next_to_source(tmp_path: Path) -> None:
    media_dir = tmp_path / "media"
    media_dir.mkdir()
    source = media_dir / "Episode.mkv"
    source.write_bytes(b"source")
    subtitle = tmp_path / "Episode.pl.ass"
    subtitle.write_text("[Script Info]", encoding="utf-8")
    plan = CompositionPlan(
        source_path=source,
        variant=OutputVariant.PLAYERS,
        subtitles=(AttachedSubtitle(subtitle, SubtitleRole.FULL, "pol", "Napisy PL"),),
    )

    result = _service(_FakeRunner(), tmp_path).compose(plan)

    assert result.status is CompositionStatus.COMPLETED
    assert (media_dir / "Episode.pl.ass").is_file()
    assert result.moved_paths == (media_dir / "Episode.pl.ass",)


def test_players_does_not_require_external_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = tmp_path / "Episode.mkv"
    source.touch()
    plan = CompositionPlan(
        source_path=source,
        variant=OutputVariant.PLAYERS,
        destination=tmp_path / "Episode.pl.mkv",
    )

    monkeypatch.setattr(
        "anishift.services.composition.service.require_binary",
        lambda _binary: pytest.fail("players resolved an external tool"),
    )

    result = CompositionService(CompositionConfig()).compose(plan)

    assert result.status is CompositionStatus.COMPLETED


def test_players_leaves_products_already_next_to_source(tmp_path: Path) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    subtitle = tmp_path / "Episode.pl.ass"
    subtitle.write_text("[Script Info]", encoding="utf-8")
    plan = CompositionPlan(
        source_path=source,
        variant=OutputVariant.PLAYERS,
        subtitles=(AttachedSubtitle(subtitle, SubtitleRole.FULL, "pol", "Napisy PL"),),
    )

    result = _service(_FakeRunner(), tmp_path).compose(plan)

    assert result.moved_paths == ()
    assert subtitle.is_file()


def test_progress_observer_failure_is_contained() -> None:
    class _Throwing:
        def __init__(self) -> None:
            self.calls = 0

        def on_composition_phase(self, scope_id: str, phase: str, percent: int) -> None:
            self.calls += 1
            raise RuntimeError("renderer unavailable")

    sink = _Throwing()

    _notify(sink, "scope", "merging", 50)

    assert sink.calls == 1


def test_compose_container_builds_mkv_with_selected_tracks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "Episode.mp4"
    source.write_bytes(b"source")
    narration = tmp_path / "Episode.eac3"
    narration.write_bytes(b"audio")
    subtitle = tmp_path / "Episode.displayed.pl.ass"
    subtitle.write_text("[Script Info]", encoding="utf-8")
    destination = tmp_path / "Episode.pl.mkv"
    runner = _ContainerRunner()
    service = _service(runner, tmp_path)
    monkeypatch.setattr("anishift.services.composition.service.extract_attachments", lambda *_args: ())
    monkeypatch.setattr("anishift.services.composition.service.validate_merged", lambda *_args, **_kwargs: None)
    request = ContainerCompositionRequest(
        source_video=source,
        destination=destination,
        target=ContainerTarget.MKV,
        burn_subtitle=None,
        attached_subtitles=(AttachedSubtitle(subtitle, SubtitleRole.DISPLAYED, "pol", "Signs PL"),),
        narration_audio=narration,
        keep_original_audio=True,
    )

    result = service.compose_container(request)

    assert result.output_path == destination
    assert result.target is ContainerTarget.MKV
    assert destination.read_bytes() == b"container"
    assert narration.read_bytes() == b"audio"
    assert str(narration) in runner.commands[0]
    assert str(subtitle) in runner.commands[0]


def _font(target: Path, system: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((_SYSTEM_FONTS / system).read_bytes())
    return target


def _styled_subtitle(path: Path, *families: str) -> Path:
    styles: str = "\n".join(f"Style: Style{index},{family},40" for index, family in enumerate(families))
    path.write_text(f"[V4+ Styles]\nFormat: Name, Fontname, Fontsize\n{styles}\n", encoding="utf-8")
    return path


def _extracting(*systems: tuple[str, str]) -> Callable[[Path, Path], tuple[Path, ...]]:
    def extract(_container: Path, folder: Path) -> tuple[Path, ...]:
        return tuple(_font(folder / name, system) for name, system in systems)

    return extract


@_needs_fonts
def test_compose_container_mkv_attaches_only_used_font_files_the_source_lacks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    subtitle = _styled_subtitle(tmp_path / "Episode.pl.ass", "Arial", "Times New Roman")
    duplicate = _font(tmp_path / "owner" / "Arial Copy.ttf", "arial.ttf")
    used = _font(tmp_path / "owner" / "Times.ttf", "times.ttf")
    unused = _font(tmp_path / "owner" / "Verdana.ttf", "verdana.ttf")
    runner = _ContainerRunner()
    monkeypatch.setattr(
        "anishift.services.composition.service.extract_attachments", _extracting(("arial.ttf", "arial.ttf"))
    )
    monkeypatch.setattr("anishift.services.composition.service.validate_merged", lambda *_args, **_kwargs: None)
    request = ContainerCompositionRequest(
        source_video=source,
        destination=tmp_path / "Episode.pl.mkv",
        target=ContainerTarget.MKV,
        burn_subtitle=None,
        attached_subtitles=(AttachedSubtitle(subtitle, SubtitleRole.FULL, "pol", "Polish"),),
        narration_audio=None,
        keep_original_audio=True,
        font_files=(duplicate, used, unused),
    )

    result = _service(runner, tmp_path).compose_container(request)

    assert runner.commands[0][-4:] == ("--attachment-name", used.name, "--attach-file", str(used))
    assert str(duplicate) not in runner.commands[0]
    assert str(unused) not in runner.commands[0]
    assert result.warnings == ()
    assert list(tmp_path.glob(".anishift-compose-*")) == []


@_needs_fonts
@pytest.mark.parametrize("current", [("verdana.ttf",), ()])
def test_subtitles_made_with_an_earlier_dialogue_font_get_no_other_font_and_a_warning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    current: tuple[str, ...],
) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    earlier = _styled_subtitle(tmp_path / "Episode.pl.ass", "Arial", "Times New Roman")
    runner = _ContainerRunner()
    monkeypatch.setattr(
        "anishift.services.composition.service.extract_attachments", _extracting(("arial.ttf", "arial.ttf"))
    )
    monkeypatch.setattr("anishift.services.composition.service.validate_merged", lambda *_args, **_kwargs: None)
    request = ContainerCompositionRequest(
        source_video=source,
        destination=tmp_path / "Episode.pl.mkv",
        target=ContainerTarget.MKV,
        burn_subtitle=None,
        attached_subtitles=(AttachedSubtitle(earlier, SubtitleRole.FULL, "pol", "Polish"),),
        narration_audio=None,
        keep_original_audio=True,
        font_files=tuple(_font(tmp_path / "owner" / name, name) for name in current),
    )

    result = _service(runner, tmp_path).compose_container(request)

    assert "--attach-file" not in runner.commands[0]
    assert result.warnings == ("font not embedded: Times New Roman",)


@_needs_fonts
@pytest.mark.parametrize(("offered", "burned"), [("times.ttf", "Times New Roman"), ("verdana.ttf", "Lost Serif")])
def test_burned_signs_whose_font_is_lost_take_the_dialogue_font_their_subtitles_use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, offered: str, burned: str
) -> None:
    subtitle = _styled_subtitle(tmp_path / "Episode.pl.ass", "Times New Roman", "Lost Serif")
    written: str = subtitle.read_text(encoding="utf-8")

    drawn, warnings = _burned(monkeypatch, tmp_path, subtitle, offered)

    assert drawn == written.replace("Lost Serif", burned)
    assert subtitle.read_text(encoding="utf-8") == written
    assert "font not embedded: Lost Serif" in warnings


@_needs_fonts
def test_burned_signs_keep_a_font_their_subtitles_carry_in_themselves(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    subtitle = _styled_subtitle(tmp_path / "Episode.pl.ass", "Times New Roman", "Verdana")
    monkeypatch.setattr("anishift.services.composition.fonts.system_font_paths", lambda: ())
    data: bytes = (_SYSTEM_FONTS / "verdana.ttf").read_bytes()
    base: bytes = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    letters: str = base64.b64encode(data).rstrip(b"=").translate(bytes.maketrans(base, bytes(range(33, 97)))).decode()
    subtitle.write_text(
        f"{subtitle.read_text(encoding='utf-8')}\n[Fonts]\nfontname: v.ttf\n{letters}\n", encoding="utf-8"
    )
    written: str = subtitle.read_text(encoding="utf-8")

    drawn, warnings = _burned(monkeypatch, tmp_path, subtitle, "times.ttf")

    assert drawn == written
    assert warnings == ()


def _burned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, subtitle: Path, offered: str
) -> tuple[str, tuple[str, ...]]:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source" * 100)
    drawn: list[str] = []

    class _BurnRunner(_ContainerRunner):
        def run(self, command: Any, **kwargs: Any) -> CommandOutcome:
            drawn.extend(path.read_text(encoding="utf-8") for path in kwargs["cwd"].glob("subtitle-*.ass"))
            return super().run(command, **kwargs)

    monkeypatch.setattr("anishift.services.composition.service.extract_attachments", _extracting())
    monkeypatch.setattr("anishift.services.composition.service.source_duration_us", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr("anishift.services.composition.service.audio_codec_name", lambda *_args, **_kwargs: "aac")
    monkeypatch.setattr("anishift.services.composition.service.validate_burned", lambda *_args, **_kwargs: None)
    request = ContainerCompositionRequest(
        source_video=source,
        destination=tmp_path / "Episode.pl.mp4",
        target=ContainerTarget.MP4,
        burn_subtitle=subtitle,
        attached_subtitles=(),
        narration_audio=None,
        keep_original_audio=True,
        font_files=(_font(tmp_path / "owner" / offered, offered),),
    )

    result = _service(_BurnRunner(), tmp_path).compose_container(request)

    return "".join(drawn), result.warnings


@_needs_fonts
def test_compose_container_mp4_burns_with_the_source_fonts_and_the_used_dialogue_font_in_one_folder(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source" * 100)
    subtitle = _styled_subtitle(tmp_path / "Episode.pl.ass", "Arial", "Times New Roman")
    used = _font(tmp_path / "owner" / "Times.ttf", "times.ttf")
    unused = _font(tmp_path / "owner" / "Verdana.ttf", "verdana.ttf")
    folders: list[list[str]] = []

    class _BurnRunner(_ContainerRunner):
        def run(self, command: Any, **kwargs: Any) -> CommandOutcome:
            folders.append(sorted(path.name for path in (kwargs["cwd"] / "fonts").iterdir()))
            return super().run(command, **kwargs)

    runner = _BurnRunner()
    monkeypatch.setattr(
        "anishift.services.composition.service.extract_attachments", _extracting(("Episode Arial.ttf", "arial.ttf"))
    )
    monkeypatch.setattr("anishift.services.composition.service.source_duration_us", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr("anishift.services.composition.service.audio_codec_name", lambda *_args, **_kwargs: "aac")
    monkeypatch.setattr("anishift.services.composition.service.validate_burned", lambda *_args, **_kwargs: None)
    request = ContainerCompositionRequest(
        source_video=source,
        destination=tmp_path / "Episode.pl.mp4",
        target=ContainerTarget.MP4,
        burn_subtitle=subtitle,
        attached_subtitles=(),
        narration_audio=None,
        keep_original_audio=True,
        font_files=(used, unused),
    )

    result = _service(runner, tmp_path).compose_container(request)

    filter_value: str = runner.commands[0][runner.commands[0].index("-vf") + 1]
    assert filter_value.startswith("ass=")
    assert filter_value.endswith(":fontsdir='fonts'")
    assert folders == [["Episode Arial.ttf", "Times.ttf"]]
    assert result.warnings == ()
    assert list(tmp_path.glob(".anishift-compose-*")) == []


def test_compose_container_builds_mp4_without_burn_or_narration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    destination = tmp_path / "Episode.pl.mp4"
    runner = _ContainerRunner()
    service = _service(runner, tmp_path)
    monkeypatch.setattr("anishift.services.composition.service.source_duration_us", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr("anishift.services.composition.service.audio_codec_name", lambda *_args, **_kwargs: "aac")
    monkeypatch.setattr("anishift.services.composition.service.validate_burned", lambda *_args, **_kwargs: None)
    request = ContainerCompositionRequest(
        source_video=source,
        destination=destination,
        target=ContainerTarget.MP4,
        burn_subtitle=None,
        attached_subtitles=(),
        narration_audio=None,
        keep_original_audio=True,
    )

    result = service.compose_container(request)

    assert result.output_path == destination
    assert result.target is ContainerTarget.MP4
    assert destination.read_bytes() == b"container"
    assert "-vf" not in runner.commands[0]
    assert "0:a:0?" in runner.commands[0]


def test_mkv_and_mp4_requests_reuse_the_same_narration_artifact(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    narration = tmp_path / "Episode.eac3"
    narration.write_bytes(b"audio")
    runner = _ContainerRunner()
    service = _service(runner, tmp_path)
    monkeypatch.setattr("anishift.services.composition.service.validate_merged", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("anishift.services.composition.service.source_duration_us", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr("anishift.services.composition.service.audio_codec_name", lambda *_args, **_kwargs: "eac3")
    monkeypatch.setattr("anishift.services.composition.service.validate_burned", lambda *_args, **_kwargs: None)
    requests = (
        ContainerCompositionRequest(
            source_video=source,
            destination=tmp_path / "Episode.pl.mkv",
            target=ContainerTarget.MKV,
            burn_subtitle=None,
            attached_subtitles=(),
            narration_audio=narration,
            keep_original_audio=True,
        ),
        ContainerCompositionRequest(
            source_video=source,
            destination=tmp_path / "Episode.pl.mp4",
            target=ContainerTarget.MP4,
            burn_subtitle=None,
            attached_subtitles=(),
            narration_audio=narration,
            keep_original_audio=False,
        ),
    )

    results = tuple(service.compose_container(request) for request in requests)

    assert tuple(result.target for result in results) == (ContainerTarget.MKV, ContainerTarget.MP4)
    assert all(str(narration) in command for command in runner.commands)
    assert narration.read_bytes() == b"audio"


def test_failed_container_composition_preserves_existing_destination(tmp_path: Path) -> None:
    source = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    destination = tmp_path / "Episode.pl.mkv"
    destination.write_bytes(b"previous")
    request = ContainerCompositionRequest(
        source_video=source,
        destination=destination,
        target=ContainerTarget.MKV,
        burn_subtitle=None,
        attached_subtitles=(),
        narration_audio=None,
        keep_original_audio=True,
    )

    with pytest.raises(CompositionValidationError):
        _service(_FailingRunner(), tmp_path).compose_container(request)

    assert destination.read_bytes() == b"previous"


def test_container_request_rejects_source_as_destination(tmp_path: Path) -> None:
    source = tmp_path / "Episode.mkv"

    with pytest.raises(ValueError, match="must differ"):
        ContainerCompositionRequest(
            source_video=source,
            destination=source,
            target=ContainerTarget.MKV,
            burn_subtitle=None,
            attached_subtitles=(),
            narration_audio=None,
            keep_original_audio=True,
        )


@pytest.mark.parametrize(
    ("target", "progress_line", "phase"),
    [(ContainerTarget.MKV, "#GUI#progress 50%", "merging"), (ContainerTarget.MP4, "out_time_us=500000", "burning")],
)
def test_container_composition_reports_measured_progress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: ContainerTarget,
    progress_line: str,
    phase: str,
) -> None:
    class _Progress:
        def __init__(self) -> None:
            self.events: list[tuple[str, int]] = []

        def on_composition_phase(self, scope_id: str, phase: str, percent: int) -> None:
            del scope_id
            self.events.append((phase, percent))

    source: Path = tmp_path / "Episode.mkv"
    source.write_bytes(b"source")
    runner: _ContainerRunner = _ContainerRunner(progress_line=progress_line)
    service: CompositionService = _service(runner, tmp_path)
    observer: _Progress = _Progress()
    monkeypatch.setattr("anishift.services.composition.service.source_duration_us", lambda *_args, **_kwargs: 1_000_000)
    monkeypatch.setattr("anishift.services.composition.service.validate_burned", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("anishift.services.composition.service.validate_merged", lambda *_args, **_kwargs: None)
    request: ContainerCompositionRequest = ContainerCompositionRequest(
        source_video=source,
        destination=tmp_path / f"Episode.pl.{target.value}",
        target=target,
        burn_subtitle=None,
        attached_subtitles=(),
        narration_audio=None,
        keep_original_audio=False,
    )

    service.compose_container(request, callbacks=observer)

    assert observer.events == [(phase, 50)]
