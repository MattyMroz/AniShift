from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path

import pytest
from conftest import HANG_GUARD_S

from anishift.application import recovery as recovery_module
from anishift.application import scheduler as scheduler_module
from anishift.application import scheduler_runtime
from anishift.application.artifacts import Artifact, ArtifactKind, ArtifactLifetime, ArtifactState
from anishift.application.cancellation import CancellationToken, EventCancellationToken, NeverCancelledToken
from anishift.application.events import RunEvent, RunEventKind, WorkerNotification, WorkerNotificationKind
from anishift.application.intents import GroupIntent, ProductIntent, ProductKind, RequestOrigin, RunMode
from anishift.application.planning import (
    ExecutionPlan,
    GroupPlan,
    PlanProblem,
    PlanTask,
    ProcessingOrderPolicy,
    RunSettingsSnapshot,
    TaskKind,
    TaskState,
    stable_topological_order,
)
from anishift.application.recovery import RunJournal, read_checkpoint
from anishift.application.results import ArtifactSnapshot, GroupStatus, ProducedArtifact, RunResult, TaskResult
from anishift.application.scheduler import (
    GraphCoordinator,
    GraphScheduler,
    NaturalOrderGate,
    ResourceLimits,
    RunHandle,
    TaskProgressSink,
)
from anishift.application.scheduler_contracts import RunRequest, is_remote, resource_key
from anishift.application.sessions import RunSession
from anishift.errors import ExecutionError, FatalError

_PARAMETERS: dict[TaskKind, tuple[tuple[str, str | int | bool], ...]] = {
    TaskKind.TRANSLATE_SUBTITLES: (("output_format", "ass"),),
    TaskKind.SYNTHESIZE_SPEECH: (("narration_timeline", "source_times"), ("script_kind", "full_pl")),
    TaskKind.TRANSCODE_AUDIO: (("output_profile", "eac3"),),
    TaskKind.PUBLISH_ARTIFACT: (),
}


@dataclass(frozen=True, slots=True)
class _TaskSpec:
    group_id: str
    task_id: str
    depends_on: tuple[str, ...] = ()
    kind: TaskKind = TaskKind.TRANSLATE_SUBTITLES
    durable: bool = False


class _CollectingSink:
    def __init__(self) -> None:
        self.events: list[RunEvent] = []
        self._lock: threading.Lock = threading.Lock()

    def emit(self, event: RunEvent) -> None:
        with self._lock:
            self.events.append(event)


class _FakeHandler:
    def __init__(  # noqa: PLR0913
        self,
        run_root: Path,
        *,
        delays: dict[str, float] | None = None,
        failures: dict[str, Exception] | None = None,
        modes: dict[str, str] | None = None,
        notifications: dict[str, tuple[WorkerNotificationKind, ...]] | None = None,
        ignore_cancel: frozenset[str] = frozenset(),
        barriers: dict[str, threading.Barrier] | None = None,
    ) -> None:
        self.run_root: Path = run_root
        self.delays: dict[str, float] = delays or {}
        self.failures: dict[str, Exception] = failures or {}
        self.modes: dict[str, str] = modes or {}
        self.notifications: dict[str, tuple[WorkerNotificationKind, ...]] = notifications or {}
        self.ignore_cancel: frozenset[str] = ignore_cancel
        self.barriers: dict[str, threading.Barrier] = barriers or {}
        self.calls: list[str] = []
        self.settings: dict[str, RunSettingsSnapshot] = {}
        self.started: dict[str, float] = {}
        self.finished: dict[str, float] = {}
        self.max_active: dict[str, int] = {}
        self._active: dict[str, int] = {}
        self._lock: threading.Lock = threading.Lock()
        self.entered: threading.Event = threading.Event()

    def execute(
        self,
        task: PlanTask,
        artifacts: ArtifactSnapshot,
        settings: RunSettingsSnapshot,
        cancel: CancellationToken,
        progress: TaskProgressSink,
    ) -> TaskResult:
        resource_bucket: str = resource_key(task, settings)
        with self._lock:
            self.calls.append(task.task_id)
            self.settings[task.task_id] = settings
            self.started[task.task_id] = time.monotonic()
            active: int = self._active.get(resource_bucket, 0) + 1
            self._active[resource_bucket] = active
            self.max_active[resource_bucket] = max(self.max_active.get(resource_bucket, 0), active)
        self.entered.set()
        try:
            barrier: threading.Barrier | None = self.barriers.get(task.task_id)
            if barrier is not None:
                barrier.wait(timeout=HANG_GUARD_S)
            for kind in self.notifications.get(task.task_id, ()):
                percentage: int | None = 50 if kind is WorkerNotificationKind.PROGRESS else None
                progress.emit(WorkerNotification(kind, task.task_id, percentage, "worker update"))
            self._wait(task, cancel)
            failure: Exception | None = self.failures.get(task.task_id)
            if failure is not None:
                raise failure
            outputs: tuple[ProducedArtifact, ...] = tuple(
                self._produce(task, artifacts.require_output(artifact_id)) for artifact_id in task.produces
            )
            return TaskResult(task.task_id, outputs)
        finally:
            with self._lock:
                self.finished[task.task_id] = time.monotonic()
                self._active[resource_bucket] -= 1

    def _wait(
        self,
        task: PlanTask,
        cancel: CancellationToken,
    ) -> None:
        delay: float = self.delays.get(task.task_id, 0.0)
        deadline: float = time.monotonic() + delay
        while time.monotonic() < deadline:
            if task.task_id not in self.ignore_cancel:
                cancel.raise_if_cancelled()
            time.sleep(0.002)

    def _produce(self, task: PlanTask, planned: Artifact) -> ProducedArtifact:
        mode: str = self.modes.get(task.task_id, "normal")
        if mode == "wrong_id":
            path: Path = self.run_root / task.group_id / f"{planned.artifact_id}.bin"
            path.write_bytes(b"result")
            return ProducedArtifact("another-artifact", path, {})
        if planned.lifetime is ArtifactLifetime.DURABLE:
            destination: Path | None = planned.planned_destination
            assert destination is not None
            path = self.run_root / task.group_id / f"{planned.artifact_id}{destination.suffix}"
            metadata: dict[str, str | int | bool] = {"validated": mode != "unpublished"}
        else:
            path = self.run_root / task.group_id / f"{planned.artifact_id}.bin"
            metadata = {}
        if mode == "escape":
            path = self.run_root.parent / f"escaped-{planned.artifact_id}.bin"
        if mode != "missing":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"result")
        return ProducedArtifact(planned.artifact_id, path, metadata)

    def wait_finished(self, task_id: str) -> bool:
        deadline: float = time.monotonic() + HANG_GUARD_S
        while time.monotonic() < deadline:
            with self._lock:
                if task_id in self.finished:
                    return True
            time.sleep(0.002)
        return False


def _settings(policy: ProcessingOrderPolicy = ProcessingOrderPolicy.READY_FIRST) -> RunSettingsSnapshot:
    return RunSettingsSnapshot(
        translation_profile_id="google",
        translation_max_retries=3,
        translation_concurrency=2,
        llm_profile_id="gemini",
        llm_max_concurrency=4,
        tts_profile_id="edge",
        tts_max_retries=3,
        tts_group_jobs=3,
        composition_profile_id="default",
        processing_order_policy=policy,
    )


def _intent(group_id: str) -> GroupIntent:
    return GroupIntent(
        group_id=group_id,
        mode=RunMode.AUTO,
        products=ProductIntent(requested_products=frozenset({ProductKind.FULL_PL})),
    )


def _single_slot() -> RunSettingsSnapshot:
    return replace(_settings(), translation_concurrency=1, tts_group_jobs=1, llm_max_concurrency=1)


def _plan(
    tmp_path: Path,
    specs: tuple[_TaskSpec, ...],
    *,
    extra_groups: tuple[str, ...] = (),
    problem: PlanProblem | None = None,
) -> ExecutionPlan:
    group_ids: list[str] = list(dict.fromkeys((*extra_groups, *(spec.group_id for spec in specs))))
    artifacts: list[Artifact] = []
    tasks: list[PlanTask] = []
    output_by_task: dict[str, str] = {}
    for group_id in group_ids:
        source_path: Path = tmp_path / f"{group_id}.source.ass"
        source_path.write_bytes(b"source")
        artifacts.append(
            Artifact(
                artifact_id=f"source-{group_id}",
                group_id=group_id,
                kind=ArtifactKind.SOURCE_SUBTITLES,
                path=source_path,
                state=ArtifactState.READY,
                lifetime=ArtifactLifetime.SOURCE,
                planned_destination=source_path,
            )
        )
    for spec in specs:
        output_id: str = f"output-{spec.task_id}"
        output_by_task[spec.task_id] = output_id
        lifetime: ArtifactLifetime = ArtifactLifetime.DURABLE if spec.durable else ArtifactLifetime.INTERMEDIATE
        destination: Path | None = tmp_path / f"{spec.task_id}.pl.ass" if spec.durable else None
        artifacts.append(
            Artifact(
                artifact_id=output_id,
                group_id=spec.group_id,
                kind=ArtifactKind.FULL_PL,
                path=None,
                state=ArtifactState.MISSING,
                lifetime=lifetime,
                planned_destination=destination,
            )
        )
        required: tuple[str, ...] = (
            tuple(output_by_task[dependency] for dependency in spec.depends_on)
            if spec.depends_on
            else (f"source-{spec.group_id}",)
        )
        tasks.append(
            PlanTask(
                task_id=spec.task_id,
                group_id=spec.group_id,
                kind=spec.kind,
                requires=required,
                produces=(output_id,),
                depends_on=spec.depends_on,
                parameters=_PARAMETERS[spec.kind],
            )
        )
    problems: tuple[PlanProblem, ...] = (problem,) if problem is not None else ()
    groups: tuple[GroupPlan, ...] = tuple(
        GroupPlan(
            group_id,
            _intent(group_id),
            tuple(artifact.artifact_id for artifact in artifacts if artifact.group_id == group_id),
            tuple(task.task_id for task in tasks if task.group_id == group_id),
            tuple(item for item in problems if item.group_id in {None, group_id}),
        )
        for group_id in group_ids
    )
    ordered_tasks: tuple[PlanTask, ...] = stable_topological_order(tasks)
    return ExecutionPlan(groups, tuple(artifacts), ordered_tasks, problems)


def _wait_until(condition: Callable[[], bool]) -> bool:
    deadline: float = time.monotonic() + HANG_GUARD_S
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.002)
    return False


def _submit(  # noqa: PLR0913, PLR0917 - one coordinator context needs every collaborator
    coordinator: GraphCoordinator,
    stack: ExitStack,
    tmp_path: Path,
    run_id: str,
    plan: ExecutionPlan,
    handler_factory: Callable[[Path], _FakeHandler],
    *,
    origin: RequestOrigin = RequestOrigin.USER,
    automatic: bool = False,
) -> tuple[RunHandle, _FakeHandler, _CollectingSink]:
    run_root: Path = tmp_path / "tmp" / run_id
    session: RunSession = stack.enter_context(RunSession(run_root))
    handler: _FakeHandler = handler_factory(run_root)
    sink: _CollectingSink = _CollectingSink()
    handle: RunHandle = coordinator.submit(
        RunRequest(
            run_id=run_id,
            plan=plan,
            session=session,
            handler=handler,
            cancel=NeverCancelledToken(),
            events=sink,
            origin=origin,
            automatic=automatic,
        )
    )
    return handle, handler, sink


def _intervals(handler: _FakeHandler) -> tuple[tuple[float, float], ...]:
    return tuple((handler.started[task_id], handler.finished[task_id]) for task_id in handler.calls)


def _named_worker_threads() -> tuple[str, ...]:
    return tuple(thread.name for thread in threading.enumerate() if thread.name.startswith("anishift-"))


def _run(
    tmp_path: Path,
    plan: ExecutionPlan,
    handler_factory: Callable[[Path], _FakeHandler],
    *,
    cancel: EventCancellationToken | NeverCancelledToken | None = None,
    settings: RunSettingsSnapshot | None = None,
) -> tuple[RunResult, _FakeHandler, _CollectingSink]:
    run_root: Path = tmp_path / "tmp" / "run-1"
    sink: _CollectingSink = _CollectingSink()
    token: EventCancellationToken | NeverCancelledToken = cancel or NeverCancelledToken()
    with RunSession(run_root) as session:
        handler: _FakeHandler = handler_factory(run_root)
        scheduler: GraphScheduler = GraphScheduler(
            handler,
            settings=settings or _settings(),
            run_id="run-1",
            session=session,
        )
        result: RunResult = scheduler.run(plan, cancel=token, events=sink)
    return result, handler, sink


def test_natural_order_gate_skips_resolved_later_group_without_deadlock() -> None:
    gate = NaturalOrderGate(("group-1", "group-2", "group-3"))

    assert gate.skip("group-2") == ()
    assert gate.current_group == "group-1"
    assert gate.skip("group-1") == ("group-1", "group-2")
    assert gate.can_release("group-3") is True


def test_resource_limits_give_every_pool_its_own_limit_and_sapi_one_worker() -> None:
    limits = ResourceLimits(extraction=2, translation=3, llm=4, tts=5)

    assert limits.worker_limit("translation:google") == 3
    assert limits.worker_limit("llm:gemini") == 4
    assert limits.worker_limit("tts:edge") == 5
    assert limits.worker_limit("tts:sapi") == 1
    assert limits.worker_limit("audio") == 2
    assert limits.worker_limit("composition") == 1
    assert limits.worker_limit("filesystem") == 1
    assert limits.worker_limit("subtitles") == 2
    with pytest.raises(ValueError, match="positive"):
        ResourceLimits(extraction=1, translation=0, llm=1, tts=1)


def test_the_resource_key_of_a_task_follows_the_settings_it_starts_with(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(
        tmp_path,
        (
            _TaskSpec("group-1", "translate"),
            _TaskSpec("group-1", "speak", kind=TaskKind.SYNTHESIZE_SPEECH),
            _TaskSpec("group-1", "mix", kind=TaskKind.TRANSCODE_AUDIO),
        ),
    )
    translate, speak, mix = (
        next(task for task in plan.tasks if task.task_id == name) for name in ("translate", "speak", "mix")
    )
    llm: RunSettingsSnapshot = replace(_settings(), translation_profile_id="llm", tts_profile_id="sapi")

    assert (resource_key(translate, _settings()), resource_key(translate, llm)) == ("translation:google", "llm:gemini")
    assert (resource_key(speak, _settings()), resource_key(speak, llm)) == ("tts:edge", "tts:sapi")
    assert resource_key(mix, llm) == "audio"
    assert is_remote(translate, _settings())
    assert is_remote(speak, _settings())
    assert not is_remote(speak, replace(llm, tts_is_network=False))
    assert not is_remote(mix, _settings())


def test_dependent_task_streams_before_another_group_finishes(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (
        _TaskSpec("group-1", "slow-first"),
        _TaskSpec("group-1", "slow-second", ("slow-first",)),
        _TaskSpec("group-2", "fast-first"),
        _TaskSpec("group-2", "fast-second", ("fast-first",)),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)
    overlap_barrier: threading.Barrier = threading.Barrier(2)

    result, handler, _ = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(
            run_root,
            barriers={"slow-first": overlap_barrier, "fast-second": overlap_barrier},
        ),
    )

    assert result.succeeded is True
    assert handler.started["fast-second"] < handler.finished["slow-first"]


def test_audio_for_one_group_overlaps_tts_for_the_next_group(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (
        _TaskSpec("group-1", "tts-1", kind=TaskKind.SYNTHESIZE_SPEECH),
        _TaskSpec("group-1", "audio-1", ("tts-1",), kind=TaskKind.TRANSCODE_AUDIO),
        _TaskSpec("group-2", "tts-2", kind=TaskKind.SYNTHESIZE_SPEECH),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)

    result, handler, _ = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(
            run_root,
            delays={"tts-1": 0.01, "audio-1": 0.08, "tts-2": 0.08},
        ),
        settings=replace(_settings(), tts_profile_id="sapi"),
    )

    assert result.succeeded is True
    assert handler.started["audio-1"] < handler.finished["tts-2"]
    assert handler.started["tts-2"] < handler.finished["audio-1"]


@pytest.mark.parametrize(("engine", "key", "limit"), [("google", "translation:google", 2), ("llm", "llm:gemini", 4)])
def test_scheduler_respects_provider_and_sapi_worker_limits(tmp_path: Path, engine: str, key: str, limit: int) -> None:
    specs: tuple[_TaskSpec, ...] = (
        *(_TaskSpec("group-1", f"translate-{index}") for index in range(6)),
        *(_TaskSpec("group-1", f"sapi-{index}", kind=TaskKind.SYNTHESIZE_SPEECH) for index in range(3)),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)
    barrier: threading.Barrier = threading.Barrier(limit)
    barriers: dict[str, threading.Barrier] = {f"translate-{index}": barrier for index in range(limit)}

    result, handler, _ = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(run_root, barriers=barriers),
        settings=replace(_settings(), translation_profile_id=engine, tts_profile_id="sapi"),
    )

    assert result.succeeded is True
    assert handler.max_active[key] == limit
    assert handler.max_active["tts:sapi"] == 1


def test_failed_group_does_not_stop_independent_group(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (
        _TaskSpec("group-1", "fails"),
        _TaskSpec("group-1", "blocked", ("fails",), durable=True),
        _TaskSpec("group-2", "succeeds", durable=True),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)

    result, handler, _ = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(run_root, failures={"fails": FatalError("fatal input")}),
    )

    assert tuple(group.status for group in result.groups) == (GroupStatus.FAILED, GroupStatus.SUCCEEDED)
    assert "blocked" not in handler.calls
    assert (tmp_path / "succeeds.pl.ass").is_file()


def test_overwrite_reports_preserved_product_only_when_publication_fails(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "publish", durable=True),))
    target: Artifact = next(artifact for artifact in plan.artifacts if artifact.lifetime is ArtifactLifetime.DURABLE)
    destination: Path = tmp_path / "publish.pl.ass"
    destination.write_bytes(b"old")
    target = Artifact(
        target.artifact_id,
        target.group_id,
        target.kind,
        target.path,
        target.state,
        target.lifetime,
        target.planned_destination,
        preserved_path=destination,
    )
    plan = ExecutionPlan(
        plan.groups,
        tuple(target if artifact.artifact_id == target.artifact_id else artifact for artifact in plan.artifacts),
        plan.tasks,
        plan.problems,
    )

    succeeded, _, _ = _run(tmp_path, plan, _FakeHandler)
    assert succeeded.groups[0].status is GroupStatus.SUCCEEDED
    assert succeeded.groups[0].products
    assert succeeded.groups[0].preserved_products == ()

    destination.write_bytes(b"old-again")
    failed, _, _ = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(run_root, failures={"publish": FatalError("failed")}),
    )
    assert failed.groups[0].status is GroupStatus.FAILED
    assert failed.groups[0].preserved_products[0].path == destination


def test_strict_natural_holds_later_result_and_group_event(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (
        _TaskSpec("group-1", "slow"),
        _TaskSpec("group-1", "slow-next", ("slow",)),
        _TaskSpec("group-2", "fast"),
        _TaskSpec("group-2", "fast-next", ("fast",)),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)
    run_root: Path = tmp_path / "tmp" / "run-1"
    sink: _CollectingSink = _CollectingSink()
    hold: threading.Barrier = threading.Barrier(2)
    with RunSession(run_root) as session:
        handler = _FakeHandler(run_root, barriers={"slow": hold})
        scheduler = GraphScheduler(
            handler, settings=_settings(ProcessingOrderPolicy.STRICT_NATURAL), run_id="run-1", session=session
        )
        captured: list[RunResult] = []
        thread = threading.Thread(
            target=lambda: captured.append(scheduler.run(plan, cancel=NeverCancelledToken(), events=sink))
        )
        thread.start()
        assert handler.wait_finished("fast")
        hold.wait(timeout=HANG_GUARD_S)
        thread.join(timeout=HANG_GUARD_S)
        assert thread.is_alive() is False

    group_events: tuple[str | None, ...] = tuple(
        event.group_id for event in sink.events if event.kind is RunEventKind.GROUP_FINISHED
    )
    assert captured[0].succeeded is True
    assert handler.finished["fast"] < handler.finished["slow"]
    assert handler.started["fast-next"] >= handler.finished["slow"]
    assert group_events == ("group-1", "group-2")


def test_strict_natural_keeps_later_durable_staging_private(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (
        _TaskSpec("group-1", "slow"),
        _TaskSpec("group-2", "fast-durable", durable=True),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)
    run_root: Path = tmp_path / "tmp" / "run-1"
    destination: Path = tmp_path / "fast-durable.pl.ass"
    sink: _CollectingSink = _CollectingSink()
    hold: threading.Barrier = threading.Barrier(2)
    with RunSession(run_root) as session:
        handler = _FakeHandler(run_root, delays={"fast-durable": 0.01}, barriers={"slow": hold})
        scheduler = GraphScheduler(
            handler, settings=_settings(ProcessingOrderPolicy.STRICT_NATURAL), run_id="run-1", session=session
        )
        captured: list[RunResult] = []
        thread = threading.Thread(
            target=lambda: captured.append(scheduler.run(plan, cancel=NeverCancelledToken(), events=sink))
        )
        thread.start()
        assert handler.wait_finished("fast-durable")
        assert destination.exists() is False
        assert "slow" not in handler.finished
        hold.wait(timeout=HANG_GUARD_S)
        thread.join(timeout=HANG_GUARD_S)
        assert thread.is_alive() is False

    assert captured[0].succeeded is True
    assert destination.is_file()


def test_cancel_before_admission_executes_no_handler(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (_TaskSpec("group-1", "never"),)
    plan: ExecutionPlan = _plan(tmp_path, specs)
    token: EventCancellationToken = EventCancellationToken()
    token.cancel()

    result, handler, _ = _run(tmp_path, plan, _FakeHandler, cancel=token)

    assert result.cancelled is True
    assert handler.calls == []


def test_cancel_rejects_noncooperative_late_durable_result(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (_TaskSpec("group-1", "late", durable=True),)
    plan: ExecutionPlan = _plan(tmp_path, specs)
    run_root: Path = tmp_path / "tmp" / "run-1"
    token: EventCancellationToken = EventCancellationToken()
    sink: _CollectingSink = _CollectingSink()
    with RunSession(run_root) as session:
        handler = _FakeHandler(
            run_root,
            delays={"late": 0.05},
            ignore_cancel=frozenset({"late"}),
        )
        scheduler = GraphScheduler(handler, settings=_settings(), run_id="run-1", session=session)
        captured: list[RunResult] = []

        def execute() -> None:
            captured.append(scheduler.run(plan, cancel=token, events=sink))

        thread = threading.Thread(target=execute)
        thread.start()
        assert handler.entered.wait(timeout=HANG_GUARD_S)
        token.cancel()
        thread.join(timeout=HANG_GUARD_S)
        assert thread.is_alive() is False
        result: RunResult = captured[0]

    assert result.cancelled is True
    assert result.groups[0].task_results == ()
    assert (tmp_path / "late.pl.ass").exists() is False
    assert run_root.exists() is False


@pytest.mark.parametrize("mode", ["missing", "escape", "wrong_id", "unpublished"])
def test_invalid_handler_output_fails_only_its_group(tmp_path: Path, mode: str) -> None:
    specs: tuple[_TaskSpec, ...] = (
        _TaskSpec("group-1", "invalid", durable=mode == "unpublished"),
        _TaskSpec("group-2", "valid", durable=True),
    )
    plan: ExecutionPlan = _plan(tmp_path, specs)

    result, _, _ = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(run_root, modes={"invalid": mode}),
    )

    assert tuple(group.status for group in result.groups) == (GroupStatus.FAILED, GroupStatus.SUCCEEDED)


def test_worker_notifications_become_monotonic_coordinator_events(tmp_path: Path) -> None:
    specs: tuple[_TaskSpec, ...] = (_TaskSpec("group-1", "notify"),)
    plan: ExecutionPlan = _plan(tmp_path, specs)
    notification_kinds: tuple[WorkerNotificationKind, ...] = (
        WorkerNotificationKind.PROGRESS,
        WorkerNotificationKind.RETRY,
        WorkerNotificationKind.FALLBACK,
    )

    _, _, sink = _run(
        tmp_path,
        plan,
        lambda run_root: _FakeHandler(run_root, notifications={"notify": notification_kinds}),
    )

    kinds: tuple[RunEventKind, ...] = tuple(event.kind for event in sink.events)
    sequences: tuple[int, ...] = tuple(event.sequence for event in sink.events)
    assert RunEventKind.TASK_PROGRESS in kinds
    assert RunEventKind.TASK_RETRY in kinds
    assert RunEventKind.TASK_FALLBACK in kinds
    assert sequences == tuple(range(1, len(sequences) + 1))


def test_blocking_plan_is_rejected_before_run_event(tmp_path: Path) -> None:
    problem = PlanProblem("blocked", "Resolve input", "group-1")
    plan: ExecutionPlan = _plan(tmp_path, (), extra_groups=("group-1",), problem=problem)
    sink: _CollectingSink = _CollectingSink()
    run_root: Path = tmp_path / "tmp" / "run-1"
    with RunSession(run_root) as session:
        scheduler = GraphScheduler(
            _FakeHandler(run_root),
            settings=_settings(),
            run_id="run-1",
            session=session,
        )
        with pytest.raises(ExecutionError, match="blocking"):
            scheduler.run(plan, cancel=NeverCancelledToken(), events=sink)

    assert sink.events == []


def test_executors_shutdown_without_named_thread_leaks(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "work"),))

    result, _, _ = _run(tmp_path, plan, _FakeHandler)

    thread_names: tuple[str, ...] = tuple(thread.name for thread in threading.enumerate())
    assert result.succeeded is True
    assert not any(name.startswith("anishift-") for name in thread_names)


@pytest.mark.parametrize("failure", [KeyboardInterrupt, RuntimeError])
def test_coordinator_failure_cancels_workers_before_join(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: type[BaseException],
) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "work"),))
    entered: threading.Event = threading.Event()
    observed_cancellation: list[bool] = []

    def wait_for_cancel(self: _FakeHandler, task: PlanTask, cancel: CancellationToken) -> None:
        entered.set()
        deadline: float = time.monotonic() + HANG_GUARD_S
        while not cancel.is_cancelled() and time.monotonic() < deadline:
            time.sleep(0.002)
        observed_cancellation.append(cancel.is_cancelled())
        cancel.raise_if_cancelled()

    deadline: float = time.monotonic() + HANG_GUARD_S

    def interrupt_wait(*_: object, **__: object) -> bool:
        if entered.is_set():
            raise failure("coordinator interrupted")
        assert time.monotonic() < deadline
        time.sleep(0.002)
        return False

    monkeypatch.setattr(_FakeHandler, "_wait", wait_for_cancel)
    monkeypatch.setattr(scheduler_module, "wait_for_updates", interrupt_wait)

    with pytest.raises(failure, match="coordinator interrupted"):
        _run(tmp_path, plan, _FakeHandler)

    assert observed_cancellation == [True]


class _LockedDestinationError(PermissionError):
    def __init__(self) -> None:
        super().__init__(13, "target locked")
        self.winerror: int = 32


def test_locked_publication_allows_other_group_to_finish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan: ExecutionPlan = _plan(
        tmp_path,
        (_TaskSpec("group-1", "locked", durable=True), _TaskSpec("group-2", "independent", durable=True)),
    )
    attempted: threading.Event = threading.Event()
    released: threading.Event = threading.Event()
    original_replace: Callable[[Path, Path], Path] = Path.replace
    original_wait: Callable[[_FakeHandler, PlanTask, CancellationToken], None] = _FakeHandler._wait

    def replace(staging: Path, destination: Path) -> Path:
        if destination.name == "locked.pl.ass" and not released.is_set():
            attempted.set()
            raise _LockedDestinationError
        return original_replace(staging, destination)

    def wait_for_attempt(self: _FakeHandler, task: PlanTask, cancel: CancellationToken) -> None:
        if task.task_id == "independent":
            assert attempted.wait(timeout=HANG_GUARD_S)
        original_wait(self, task, cancel)

    class ReleasingSink(_CollectingSink):
        def emit(self, event: RunEvent) -> None:
            super().emit(event)
            if event.kind is RunEventKind.GROUP_FINISHED and event.group_id == "group-2":
                released.set()

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(_FakeHandler, "_wait", wait_for_attempt)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRIES", 3)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRY_DELAY_S", 0.01)
    sink: ReleasingSink = ReleasingSink()
    run_root: Path = tmp_path / "tmp" / "run-1"
    with RunSession(run_root) as session:
        handler: _FakeHandler = _FakeHandler(run_root)
        scheduler: GraphScheduler = GraphScheduler(handler, settings=_settings(), run_id="run-1", session=session)
        result: RunResult = scheduler.run(plan, cancel=NeverCancelledToken(), events=sink)

    assert result.succeeded
    assert handler.calls.count("locked") == 1
    finished_groups: list[str | None] = [
        event.group_id for event in sink.events if event.kind is RunEventKind.GROUP_FINISHED
    ]
    assert finished_groups == ["group-2", "group-1"]


def test_cancel_during_publication_retry_preserves_existing_product(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "locked", durable=True),))
    destination: Path = tmp_path / "locked.pl.ass"
    destination.write_bytes(b"existing")
    token: EventCancellationToken = EventCancellationToken()
    original_replace: Callable[[Path, Path], Path] = Path.replace
    attempts: list[Path] = []

    def replace(staging: Path, target: Path) -> Path:
        if target == destination:
            attempts.append(staging)
            raise _LockedDestinationError
        return original_replace(staging, target)

    deadline: float = time.monotonic() + HANG_GUARD_S

    def cancel_after_attempt(*_: object) -> bool:
        assert time.monotonic() < deadline
        if attempts:
            token.cancel()
        time.sleep(0.002)
        return False

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(scheduler_module, "wait_for_updates", cancel_after_attempt)

    result, _, _ = _run(tmp_path, plan, _FakeHandler, cancel=token)

    assert result.cancelled
    assert len(attempts) == 1
    assert destination.read_bytes() == b"existing"


def test_exhausted_publication_retries_preserve_existing_product(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "locked", durable=True),))
    destination: Path = tmp_path / "locked.pl.ass"
    destination.write_bytes(b"existing")
    attempts: list[Path] = []
    original_replace: Callable[[Path, Path], Path] = Path.replace

    def replace(staging: Path, target: Path) -> Path:
        if target == destination:
            attempts.append(staging)
            raise _LockedDestinationError
        return original_replace(staging, target)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRIES", 2)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRY_DELAY_S", 0.0)

    result, _, _ = _run(tmp_path, plan, _FakeHandler)

    assert result.groups[0].status is GroupStatus.FAILED
    assert len(attempts) == 3
    assert destination.read_bytes() == b"existing"


@pytest.mark.parametrize("policy", [ProcessingOrderPolicy.READY_FIRST, ProcessingOrderPolicy.STRICT_NATURAL])
def test_publication_retry_releases_dependants_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: ProcessingOrderPolicy,
) -> None:
    plan: ExecutionPlan = _plan(
        tmp_path,
        (_TaskSpec("group-1", "locked", durable=True), _TaskSpec("group-1", "next", ("locked",))),
    )
    attempts: list[Path] = []
    original_replace: Callable[[Path, Path], Path] = Path.replace

    def replace(staging: Path, target: Path) -> Path:
        if target.name == "locked.pl.ass":
            attempts.append(staging)
            if len(attempts) == 1:
                raise _LockedDestinationError
        return original_replace(staging, target)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRY_DELAY_S", 0.0)

    result, handler, _ = _run(tmp_path, plan, _FakeHandler, settings=_settings(policy))

    assert result.succeeded
    assert handler.calls == ["locked", "next"]
    assert len(attempts) == 2


def test_publication_retry_rechecks_session_generation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "locked", durable=True),))
    destination: Path = tmp_path / "locked.pl.ass"
    destination.write_bytes(b"existing")
    attempts: list[Path] = []
    original_replace: Callable[[Path, Path], Path] = Path.replace
    original_commit: Callable[[RunSession, int, Callable[[], None]], bool] = RunSession.commit_if_generation

    def replace(staging: Path, target: Path) -> Path:
        if target == destination:
            attempts.append(staging)
            raise _LockedDestinationError
        return original_replace(staging, target)

    def commit_if_generation(session: RunSession, generation: int, action: Callable[[], None]) -> bool:
        if attempts:
            return False
        return original_commit(session, generation, action)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(RunSession, "commit_if_generation", commit_if_generation)
    monkeypatch.setattr(RunSession, "accepts_generation", lambda session, generation: not attempts)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRY_DELAY_S", 0.0)

    result, _, _ = _run(tmp_path, plan, _FakeHandler)

    assert result.cancelled
    assert len(attempts) == 1
    assert destination.read_bytes() == b"existing"


@pytest.mark.parametrize("kind", [TaskKind.TRANSLATE_SUBTITLES, TaskKind.SYNTHESIZE_SPEECH, TaskKind.PUBLISH_ARTIFACT])
def test_manual_request_takes_the_next_free_slot_before_buffered_background(tmp_path: Path, kind: TaskKind) -> None:
    background: ExecutionPlan = _plan(
        tmp_path,
        tuple(_TaskSpec("background", f"background-{index}", kind=kind) for index in range(3)),
    )
    manual: ExecutionPlan = _plan(tmp_path, (_TaskSpec("manual", "manual-task", kind=kind),))
    hold: threading.Barrier = threading.Barrier(2)
    coordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            background_handle, background_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-background",
                background,
                lambda run_root: _FakeHandler(run_root, barriers={"background-0": hold}),
                origin=RequestOrigin.BACKGROUND,
            )
            assert _wait_until(lambda: "background-0" in background_handler.started)
            manual_handle, manual_handler, manual_sink = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-manual",
                manual,
                _FakeHandler,
            )
            assert _wait_until(
                lambda: any(event.kind is RunEventKind.TASK_QUEUED for event in tuple(manual_sink.events))
            )
            hold.wait(timeout=HANG_GUARD_S)

            assert manual_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert background_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert manual_handler.started["manual-task"] < background_handler.started["background-1"]
    finally:
        coordinator.close()


def test_every_context_starts_its_tasks_with_the_current_settings_and_only_its_own_tasks(tmp_path: Path) -> None:
    background: ExecutionPlan = _plan(tmp_path, (_TaskSpec("background", "background-task"),))
    manual: ExecutionPlan = _plan(tmp_path, (_TaskSpec("manual", "manual-task"),))
    overlap: threading.Barrier = threading.Barrier(2)
    current: RunSettingsSnapshot = replace(_settings(), tts_voice_id="current-voice")
    coordinator = GraphCoordinator(lambda: current)
    try:
        with ExitStack() as stack:
            background_handle, background_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-background",
                background,
                lambda run_root: _FakeHandler(run_root, barriers={"background-task": overlap}),
                origin=RequestOrigin.BACKGROUND,
            )
            manual_handle, manual_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-manual",
                manual,
                lambda run_root: _FakeHandler(run_root, barriers={"manual-task": overlap}),
            )

            assert manual_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert background_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert manual_handler.calls == ["manual-task"]
            assert background_handler.calls == ["background-task"]
            assert manual_handler.settings["manual-task"] == current
            assert background_handler.settings["background-task"] == current
    finally:
        coordinator.close()


def test_shared_resource_limit_does_not_grow_with_the_number_of_plans(tmp_path: Path) -> None:
    first: ExecutionPlan = _plan(tmp_path, tuple(_TaskSpec("first", f"first-{index}") for index in range(3)))
    second: ExecutionPlan = _plan(tmp_path, tuple(_TaskSpec("second", f"second-{index}") for index in range(3)))
    coordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            first_handle, first_handler, _ = _submit(coordinator, stack, tmp_path, "run-first", first, _FakeHandler)
            second_handle, second_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-second",
                second,
                _FakeHandler,
                origin=RequestOrigin.BACKGROUND,
            )

            assert first_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert second_handle.result(timeout=HANG_GUARD_S).succeeded is True
            windows: list[tuple[float, float]] = sorted(_intervals(first_handler) + _intervals(second_handler))
            assert first_handler.max_active["translation:google"] == 1
            assert second_handler.max_active["translation:google"] == 1
            assert all(earlier[1] <= later[0] for earlier, later in pairwise(windows))
    finally:
        coordinator.close()


def test_strict_natural_background_does_not_hold_an_independent_manual_result(tmp_path: Path) -> None:
    background: ExecutionPlan = _plan(
        tmp_path,
        (_TaskSpec("background-1", "background-slow"), _TaskSpec("background-2", "background-fast")),
    )
    manual: ExecutionPlan = _plan(tmp_path, (_TaskSpec("manual", "manual-task", kind=TaskKind.TRANSCODE_AUDIO),))
    hold: threading.Barrier = threading.Barrier(2)
    coordinator = GraphCoordinator(lambda: _settings(ProcessingOrderPolicy.STRICT_NATURAL))
    try:
        with ExitStack() as stack:
            background_handle, background_handler, background_sink = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-background",
                background,
                lambda run_root: _FakeHandler(run_root, barriers={"background-slow": hold}),
                origin=RequestOrigin.BACKGROUND,
            )
            assert background_handler.wait_finished("background-fast")
            manual_handle, _, manual_sink = _submit(coordinator, stack, tmp_path, "run-manual", manual, _FakeHandler)

            assert manual_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert background_handle.done() is False
            assert any(event.kind is RunEventKind.GROUP_FINISHED for event in tuple(manual_sink.events))
            assert not any(event.kind is RunEventKind.GROUP_FINISHED for event in tuple(background_sink.events))
            hold.wait(timeout=HANG_GUARD_S)
            assert background_handle.result(timeout=HANG_GUARD_S).succeeded is True
    finally:
        coordinator.close()


@pytest.mark.parametrize("origin", [RequestOrigin.BACKGROUND, RequestOrigin.USER])
def test_paused_automatic_admission_finishes_started_work_and_lets_manual_run(
    tmp_path: Path,
    origin: RequestOrigin,
) -> None:
    background: ExecutionPlan = _plan(
        tmp_path,
        (_TaskSpec("background", "background-0"), _TaskSpec("background", "background-1")),
    )
    manual: ExecutionPlan = _plan(tmp_path, (_TaskSpec("manual", "manual-task"),))
    hold: threading.Barrier = threading.Barrier(2)
    coordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            background_handle, background_handler, background_sink = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-background",
                background,
                lambda run_root: _FakeHandler(run_root, barriers={"background-0": hold}),
                origin=origin,
                automatic=True,
            )
            assert _wait_until(lambda: "background-0" in background_handler.started)
            coordinator.set_background_admission(False)
            hold.wait(timeout=HANG_GUARD_S)
            assert background_handler.wait_finished("background-0")
            manual_handle, _, _ = _submit(coordinator, stack, tmp_path, "run-manual", manual, _FakeHandler)

            assert manual_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert background_handler.calls == ["background-0"]
            assert any(
                event.kind is RunEventKind.TASK_FINISHED
                and event.task_id == "background-0"
                and event.state is TaskState.SUCCEEDED
                for event in tuple(background_sink.events)
            )

            coordinator.set_background_admission(True)
            assert background_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert background_handler.calls == ["background-0", "background-1"]
    finally:
        coordinator.close()


def test_cancelling_one_context_leaves_the_independent_context_succeeding(tmp_path: Path) -> None:
    cancelled_plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("cancelled", "cancelled-task"),))
    kept_plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("kept", "kept-task", kind=TaskKind.TRANSCODE_AUDIO),))
    coordinator = GraphCoordinator(_settings)
    try:
        with ExitStack() as stack:
            cancelled_handle, cancelled_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-cancelled",
                cancelled_plan,
                lambda run_root: _FakeHandler(run_root, delays={"cancelled-task": 2 * HANG_GUARD_S}),
            )
            kept_handle, _, _ = _submit(coordinator, stack, tmp_path, "run-kept", kept_plan, _FakeHandler)
            assert _wait_until(lambda: "cancelled-task" in cancelled_handler.started)
            cancelled_handle.cancel()

            assert cancelled_handle.result(timeout=HANG_GUARD_S).cancelled is True
            assert kept_handle.result(timeout=HANG_GUARD_S).succeeded is True
    finally:
        coordinator.close()


def test_locked_publication_in_one_context_does_not_block_another_context(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    locked_plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("locked", "locked-task", durable=True),))
    free_plan: ExecutionPlan = _plan(
        tmp_path,
        (_TaskSpec("free", "free-task", durable=True, kind=TaskKind.TRANSCODE_AUDIO),),
    )
    attempted: threading.Event = threading.Event()
    released: threading.Event = threading.Event()
    original_replace: Callable[[Path, Path], Path] = Path.replace

    def replace_path(staging: Path, destination: Path) -> Path:
        if destination.name == "locked-task.pl.ass" and not released.is_set():
            attempted.set()
            raise _LockedDestinationError
        return original_replace(staging, destination)

    monkeypatch.setattr(Path, "replace", replace_path)
    monkeypatch.setattr(scheduler_runtime, "_PUBLICATION_LOCK_RETRY_DELAY_S", 0.01)
    coordinator = GraphCoordinator(_settings)
    try:
        with ExitStack() as stack:
            locked_handle, locked_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-locked",
                locked_plan,
                _FakeHandler,
            )
            assert attempted.wait(timeout=HANG_GUARD_S)
            free_handle, _, _ = _submit(coordinator, stack, tmp_path, "run-free", free_plan, _FakeHandler)

            assert free_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert locked_handle.done() is False
            released.set()
            assert locked_handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert locked_handler.calls.count("locked-task") == 1
            assert (tmp_path / "locked-task.pl.ass").is_file()
    finally:
        coordinator.close()


def test_idle_coordinator_holds_no_thread_and_does_not_poll(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "held"),))
    hold: threading.Barrier = threading.Barrier(2)
    coordinator = GraphCoordinator(_single_slot)
    try:
        assert coordinator.active_run_ids() == ()
        assert _named_worker_threads() == ()
        with ExitStack() as stack:
            handle, _, sink = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-1",
                plan,
                lambda run_root: _FakeHandler(run_root, barriers={"held": hold}),
            )
            assert _wait_until(lambda: any(event.kind is RunEventKind.TASK_STARTED for event in tuple(sink.events)))
            time.sleep(0.05)
            baseline: int = coordinator.wakeups
            time.sleep(0.3)

            assert coordinator.wakeups == baseline
            hold.wait(timeout=HANG_GUARD_S)
            assert handle.result(timeout=HANG_GUARD_S).succeeded is True
    finally:
        coordinator.close()


def test_finished_contexts_leave_no_named_worker_threads(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "work"),))
    coordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, _, _ = _submit(coordinator, stack, tmp_path, "run-1", plan, _FakeHandler)

            assert handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert _wait_until(lambda: _named_worker_threads() == ())
    finally:
        coordinator.close()

    assert _named_worker_threads() == ()


def test_a_snapshot_failure_during_admission_finishes_the_run_instead_of_sleeping_forever(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "only-task"),))
    original: Callable[[scheduler_runtime.ArtifactStore, PlanTask], ArtifactSnapshot] = (
        scheduler_runtime.ArtifactStore.snapshot
    )

    def broken_snapshot(store: scheduler_runtime.ArtifactStore, task: PlanTask) -> ArtifactSnapshot:
        if task.task_id == "only-task":
            msg = "Scheduler admitted task with unready artifact: broken"
            raise ExecutionError(msg)
        return original(store, task)

    monkeypatch.setattr(scheduler_runtime.ArtifactStore, "snapshot", broken_snapshot)
    coordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(coordinator, stack, tmp_path, "run-broken", plan, _FakeHandler)

            result: RunResult = handle.result(timeout=HANG_GUARD_S)

            assert result.groups[0].status is GroupStatus.FAILED
            assert handler.calls == []
    finally:
        coordinator.close()


def test_shared_limits_come_from_the_settings_read_at_admission(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, tuple(_TaskSpec("group-1", f"llm-{index}") for index in range(3)))
    assert _settings().llm_max_concurrency > 1
    coordinator = GraphCoordinator(lambda: replace(_single_slot(), translation_profile_id="llm"))
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(coordinator, stack, tmp_path, "run-llm", plan, _FakeHandler)

            assert handle.result(timeout=HANG_GUARD_S).succeeded is True
            assert handler.max_active["llm:gemini"] == 1
    finally:
        coordinator.close()


@pytest.mark.parametrize("origin", [RequestOrigin.USER, RequestOrigin.BACKGROUND])
def test_draining_interrupts_active_work_and_pauses_the_whole_graph(tmp_path: Path, origin: RequestOrigin) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "active"), _TaskSpec("group-1", "waiting")))
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, handler, sink = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-draining",
                plan,
                lambda run_root: _FakeHandler(run_root, delays={"active": math.inf}),
                origin=origin,
            )
            assert _wait_until(lambda: "active" in handler.started)
            coordinator.drain()

            result: RunResult = handle.result(timeout=HANG_GUARD_S)

            assert result.paused
            assert not result.succeeded
            assert handler.calls == ["active"]
            assert result.groups[0].task_results == ()
            assert result.groups[0].status is GroupStatus.CANCELLED
            assert [
                (event.task_id, event.message)
                for event in sink.events
                if event.kind is RunEventKind.TASK_FINISHED and event.state is TaskState.CANCELLED
            ] == [("active", "Interrupted by shutdown"), ("waiting", "Paused before admission")]
            assert coordinator.active_run_ids() == ()
    finally:
        coordinator.close()


def test_work_that_finishes_despite_the_drain_keeps_its_result(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "active"), _TaskSpec("group-1", "waiting")))
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-finished",
                plan,
                lambda run_root: _FakeHandler(run_root, delays={"active": 0.5}, ignore_cancel=frozenset({"active"})),
            )
            assert _wait_until(lambda: "active" in handler.started)
            coordinator.drain()

            result: RunResult = handle.result(timeout=HANG_GUARD_S)

            assert result.paused
            assert handler.calls == ["active"]
            assert [item.task_id for item in result.groups[0].task_results] == ["active"]
    finally:
        coordinator.close()


def test_a_user_cancel_after_the_drain_stays_a_cancellation_and_not_a_pause(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "active"), _TaskSpec("group-1", "waiting")))
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-cancelled-late",
                plan,
                lambda run_root: _FakeHandler(run_root, delays={"active": 0.5}, ignore_cancel=frozenset({"active"})),
            )
            assert _wait_until(lambda: "active" in handler.started)
            coordinator.drain()
            handle.cancel()

            result: RunResult = handle.result(timeout=HANG_GUARD_S)

            assert result.cancelled
            assert not result.paused
            assert result.groups[0].task_results == ()
    finally:
        coordinator.close()


def test_an_unsaved_interruption_keeps_the_remote_work_uncertain_and_blocks_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "active"), _TaskSpec("group-1", "waiting")))
    journal_path: Path = tmp_path / "journal.json"
    run_root: Path = tmp_path / "tmp" / "run-unsaved"
    journal: RunJournal = RunJournal.create(journal_path, plan, run_root)

    def unsaved(self: RunJournal, task: PlanTask) -> None:
        del self, task
        raise OSError("Injected checkpoint failure")

    monkeypatch.setattr(RunJournal, "interrupted", unsaved)
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    try:
        with RunSession(run_root) as session:
            handler: _FakeHandler = _FakeHandler(run_root, delays={"active": 60.0})
            sink: _CollectingSink = _CollectingSink()
            handle: RunHandle = coordinator.submit(
                RunRequest(
                    run_id="run-unsaved",
                    plan=plan,
                    session=session,
                    handler=handler,
                    cancel=NeverCancelledToken(),
                    events=sink,
                    origin=RequestOrigin.USER,
                    journal=journal,
                )
            )
            assert _wait_until(lambda: "active" in handler.started)
            coordinator.drain()

            result: RunResult = handle.result(timeout=HANG_GUARD_S)

            assert result.paused
            assert {
                event.task_id: event.state
                for event in sink.events
                if event.kind is RunEventKind.TASK_FINISHED and event.task_id is not None
            } == {"active": TaskState.CANCELLED}
            assert RunJournal.load(journal_path).uncertain_remote_work
    finally:
        coordinator.close()


def test_a_checkpoint_save_waits_for_a_concurrent_read_instead_of_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_path: Path = tmp_path / "journal.json"
    journal: RunJournal = RunJournal.create(
        journal_path, _plan(tmp_path, (_TaskSpec("group-1", "active"),)), tmp_path / "tmp" / "run-read"
    )
    saved: bytes = journal_path.read_bytes()
    reading: threading.Event = threading.Event()
    contended: threading.Event = threading.Event()
    read_bytes: Callable[[Path], bytes] = Path.read_bytes
    lock: threading.Lock = threading.Lock()

    class _ObservedLock:
        def __enter__(self) -> None:
            if not lock.acquire(blocking=False):
                contended.set()
                lock.acquire()

        def __exit__(self, *_: object) -> None:
            lock.release()

    def held_read(path: Path) -> bytes:
        with path.open("rb"):
            reading.set()
            assert contended.wait(HANG_GUARD_S)
        return read_bytes(path)

    monkeypatch.setattr(recovery_module, "_CHECKPOINT_FILES", _ObservedLock())
    monkeypatch.setattr(Path, "read_bytes", held_read)
    with ThreadPoolExecutor(max_workers=2) as pool:
        read: Future[bytes] = pool.submit(read_checkpoint, journal_path)
        assert reading.wait(HANG_GUARD_S)
        save: Future[None] = pool.submit(journal.persist)
        save.add_done_callback(lambda _: contended.set())
        save.result()
        assert read.result() == saved
    assert not journal.failed
    assert RunJournal.load(journal_path).plan == journal.plan


def test_a_user_cancel_before_the_drain_stays_a_cancellation_and_not_a_pause(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "active"), _TaskSpec("group-1", "waiting")))
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-cancelled",
                plan,
                lambda run_root: _FakeHandler(run_root, delays={"active": 2 * HANG_GUARD_S}),
            )
            assert _wait_until(lambda: "active" in handler.started)
            handle.cancel()
            coordinator.drain()

            result: RunResult = handle.result(timeout=HANG_GUARD_S)

            assert result.cancelled
            assert not result.paused
    finally:
        coordinator.close()


@pytest.mark.parametrize("origin", [RequestOrigin.USER, RequestOrigin.BACKGROUND])
def test_pausing_holds_the_remaining_graph_and_a_resume_admits_the_next_run(
    tmp_path: Path, origin: RequestOrigin
) -> None:
    paused_plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "active"), _TaskSpec("group-1", "waiting")))
    resumed_plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-2", "later"),))
    hold: threading.Barrier = threading.Barrier(2)
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-paused",
                paused_plan,
                lambda run_root: _FakeHandler(run_root, barriers={"active": hold}),
                origin=origin,
            )
            assert _wait_until(lambda: "active" in handler.started)
            coordinator.pause()
            hold.wait(timeout=HANG_GUARD_S)
            held: RunResult = handle.result(timeout=HANG_GUARD_S)

            coordinator.resume()
            later, later_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-resumed",
                resumed_plan,
                _FakeHandler,
                origin=origin,
            )
            admitted: RunResult = later.result(timeout=HANG_GUARD_S)

            assert held.paused
            assert handler.calls == ["active"]
            assert not admitted.paused
            assert later_handler.calls == ["later"]
            assert coordinator.active_run_ids() == ()
    finally:
        hold.abort()
        coordinator.close()


def test_a_pause_after_closing_stays_closed_to_new_work(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("group-1", "only"),))
    coordinator: GraphCoordinator = GraphCoordinator(_single_slot)
    coordinator.close()

    coordinator.resume()

    with ExitStack() as stack, pytest.raises(ExecutionError):
        _submit(coordinator, stack, tmp_path, "run-closed", plan, _FakeHandler)


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        (TaskKind.TRANSLATE_SUBTITLES, {"llm_model_id": "new-model"}),
        (TaskKind.SYNTHESIZE_SPEECH, {"tts_profile_id": "elevenreader", "tts_voice_id": "new-voice"}),
    ],
)
def test_a_task_in_flight_keeps_its_settings_while_the_next_group_starts_with_the_changed_ones(
    tmp_path: Path, kind: TaskKind, changes: dict[str, str]
) -> None:
    plan: ExecutionPlan = _plan(
        tmp_path, (_TaskSpec("group-1", "first", kind=kind), _TaskSpec("group-2", "second", kind=kind))
    )
    initial: RunSettingsSnapshot = replace(_single_slot(), translation_profile_id="llm", llm_model_id="old-model")
    current: list[RunSettingsSnapshot] = [initial]
    hold: threading.Barrier = threading.Barrier(2)
    coordinator: GraphCoordinator = GraphCoordinator(lambda: current[0])
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-1",
                plan,
                lambda run_root: _FakeHandler(run_root, barriers={"first": hold}),
            )
            assert _wait_until(lambda: "first" in handler.started)
            current[0] = replace(initial, **changes)  # type: ignore[arg-type]
            coordinator.refresh()
            hold.wait(timeout=HANG_GUARD_S)

            assert handle.result(timeout=HANG_GUARD_S).succeeded
    finally:
        coordinator.close()

    assert handler.settings["first"] == initial
    assert handler.settings["second"] == current[0]


def test_a_queued_task_takes_the_pool_and_limit_of_the_engine_chosen_while_it_waited(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(
        tmp_path,
        (
            _TaskSpec("group-1", "first", kind=TaskKind.SYNTHESIZE_SPEECH),
            _TaskSpec("group-2", "second", kind=TaskKind.SYNTHESIZE_SPEECH),
        ),
    )
    current: list[RunSettingsSnapshot] = [replace(_settings(), tts_profile_id="sapi")]
    hold: threading.Barrier = threading.Barrier(2)
    coordinator: GraphCoordinator = GraphCoordinator(lambda: current[0])
    try:
        with ExitStack() as stack:
            handle, handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-1",
                plan,
                lambda run_root: _FakeHandler(run_root, barriers={"first": hold}),
            )
            assert _wait_until(lambda: "first" in handler.started)
            time.sleep(0.05)
            assert "second" not in handler.started
            current[0] = replace(current[0], tts_profile_id="edge")
            coordinator.refresh()

            assert _wait_until(lambda: "second" in handler.started)
            assert "first" not in handler.finished
            hold.wait(timeout=HANG_GUARD_S)
            assert handle.result(timeout=HANG_GUARD_S).succeeded
    finally:
        coordinator.close()

    tasks: dict[str, PlanTask] = {task.task_id: task for task in plan.tasks}
    assert resource_key(tasks["first"], handler.settings["first"]) == "tts:sapi"
    assert resource_key(tasks["second"], handler.settings["second"]) == "tts:edge"
    assert handler.max_active == {"tts:sapi": 1, "tts:edge": 1}


def test_the_remote_mark_follows_the_engine_a_task_was_sent_with(tmp_path: Path) -> None:
    plan: ExecutionPlan = _plan(
        tmp_path,
        (
            _TaskSpec("group-1", "local", kind=TaskKind.SYNTHESIZE_SPEECH),
            _TaskSpec("group-2", "remote", kind=TaskKind.SYNTHESIZE_SPEECH),
        ),
    )
    run_root: Path = tmp_path / "tmp" / "run-mark"
    journal_path: Path = tmp_path / "journal.json"
    journal: RunJournal = RunJournal.create(journal_path, plan, run_root)
    current: list[RunSettingsSnapshot] = [replace(_settings(), tts_profile_id="sapi", tts_is_network=False)]
    hold: threading.Barrier = threading.Barrier(3)
    coordinator: GraphCoordinator = GraphCoordinator(lambda: current[0])
    try:
        with RunSession(run_root) as session:
            handler: _FakeHandler = _FakeHandler(run_root, barriers={"local": hold, "remote": hold})
            handle: RunHandle = coordinator.submit(
                RunRequest(
                    "run-mark", plan, session, handler, NeverCancelledToken(), _CollectingSink(), journal=journal
                )
            )
            assert _wait_until(lambda: "local" in handler.started)
            assert json.loads(read_checkpoint(journal_path))["inflight"] == []
            current[0] = replace(_settings(), tts_profile_id="edge")
            coordinator.refresh()
            assert _wait_until(lambda: "remote" in handler.started)
            assert json.loads(read_checkpoint(journal_path))["inflight"] == ["remote"]
            hold.wait(timeout=HANG_GUARD_S)

            assert handle.result(timeout=HANG_GUARD_S).succeeded
    finally:
        coordinator.close()


def test_pausing_one_run_lets_its_active_task_finish_and_leaves_the_other_run_running(tmp_path: Path) -> None:
    paused_plan: ExecutionPlan = _plan(
        tmp_path, (_TaskSpec("paused", "active"), _TaskSpec("paused", "waiting", ("active",)))
    )
    other_plan: ExecutionPlan = _plan(tmp_path, (_TaskSpec("other", "other-task"),))
    hold: threading.Barrier = threading.Barrier(2)
    coordinator: GraphCoordinator = GraphCoordinator(_settings)
    try:
        with ExitStack() as stack:
            paused, paused_handler, _ = _submit(
                coordinator,
                stack,
                tmp_path,
                "run-paused",
                paused_plan,
                lambda run_root: _FakeHandler(run_root, barriers={"active": hold}),
            )
            assert _wait_until(lambda: "active" in paused_handler.started)
            coordinator.pause_run("run-paused")
            other, other_handler, _ = _submit(coordinator, stack, tmp_path, "run-other", other_plan, _FakeHandler)
            hold.wait(timeout=HANG_GUARD_S)

            held: RunResult = paused.result(timeout=HANG_GUARD_S)
            assert held.paused
            assert paused_handler.calls == ["active"]
            assert other.result(timeout=HANG_GUARD_S).succeeded
            assert other_handler.calls == ["other-task"]
    finally:
        coordinator.close()
