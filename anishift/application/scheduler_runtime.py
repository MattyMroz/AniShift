"""Private mutable state and transitions used by the graph coordinator."""

from __future__ import annotations

import os
import queue
import re
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Never

from anishift.application.artifacts import Artifact, ArtifactKind, ArtifactLifetime, ArtifactState
from anishift.application.cancellation import EventCancellationToken
from anishift.application.events import RunEventEmitter, RunEventKind, WorkerNotification, sanitize_event_message
from anishift.application.intents import RequestOrigin
from anishift.application.planning import (
    ExecutionPlan,
    PlanTask,
    ProcessingOrderPolicy,
    TaskKind,
    TaskState,
    resource_family,
)
from anishift.application.results import (
    ArtifactSnapshot,
    GroupResult,
    GroupStatus,
    ProducedArtifact,
    RunResult,
    TaskResult,
)
from anishift.application.scheduler_contracts import (
    NaturalOrderGate,
    RunRequest,
    TaskHandler,
)
from anishift.application.sessions import RunSession
from anishift.errors import AniShiftError, ErrorCode, ErrorContext, ExecutionError
from anishift.utils.logger import get_logger

if TYPE_CHECKING:
    from anishift.application.recovery import RunJournal

logger = get_logger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────

TERMINAL_TASK_STATES: Final[frozenset[TaskState]] = frozenset(
    {TaskState.BLOCKED, TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED}
)
"""Task states that require no further scheduler work."""

_VALIDATED_STAGING_KEY: Final[str] = "validated"
"""Produced-artifact metadata flag allowing coordinator-owned publication."""

_PUBLICATION_LOCK_RETRIES: Final[int] = 240
"""Additional atomic publication attempts allowed for a locked Windows target."""

_PUBLICATION_LOCK_RETRY_DELAY_S: Final[float] = 0.25
"""Delay between atomic publication attempts without holding cancellation locks."""

_WINDOWS_TRANSIENT_ERRORS: Final[frozenset[int]] = frozenset({5, 32, 33})
"""Windows denials that disappear once a scanner, mapping or reader handle closes."""

_EXTRACTION_TASK_KINDS: Final[frozenset[TaskKind]] = frozenset(
    {TaskKind.EXTRACT_AUDIO, TaskKind.EXTRACT_SUBTITLES, TaskKind.EXTRACT_TRACKS}
)
"""Task kinds competing for the shared media extraction pool."""


@dataclass(frozen=True, slots=True)
class TaskStarted:
    """Internal worker-start notification consumed only by the coordinator."""

    task_id: str


@dataclass(frozen=True, slots=True)
class SubmittedTask:
    """Future ownership needed to maintain one resource admission window."""

    run_id: str
    task: PlanTask
    resource_key: str
    interrupt: EventCancellationToken


@dataclass(frozen=True, slots=True, order=True)
class ReadyTask:
    """One admissible task ordered by precedence, acceptance, then plan position."""

    rank: int
    sequence: int
    task_index: int
    run_id: str
    task_id: str


@dataclass(frozen=True, slots=True)
class RunUpdate:
    """One worker notification tagged with the graph context that produced it."""

    run_id: str
    update: TaskStarted | WorkerNotification


class UpdateChannel:
    """Worker-to-coordinator queue that also wakes the sleeping coordination loop."""

    __slots__ = ("_queue", "_wake")

    def __init__(self, wake: Callable[[], None]) -> None:
        """Bind the queue to the callback that wakes the coordination thread."""
        self._wake: Callable[[], None] = wake
        self._queue: queue.SimpleQueue[RunUpdate] = queue.SimpleQueue()

    def put(self, run_id: str, update: TaskStarted | WorkerNotification) -> None:
        """Queue one worker update and wake the coordinator immediately."""
        self._queue.put(RunUpdate(run_id, update))
        self._wake()

    def drain(self) -> tuple[RunUpdate, ...]:
        """Remove and return every queued update without blocking."""
        drained: list[RunUpdate] = []
        while True:
            try:
                drained.append(self._queue.get_nowait())
            except queue.Empty:
                return tuple(drained)


@dataclass(frozen=True, slots=True)
class PendingPublication:
    """Completed work retained until its next atomic publication attempt."""

    task: PlanTask
    result: TaskResult
    retries: int
    retry_at: float


class PublicationLockedError(Exception):
    """Transient destination lock requiring a later coordinator attempt."""

    def __init__(self, error: OSError, staging: Path, destination: Path, artifact_kind: str) -> None:
        super().__init__("Durable publication is waiting for a destination lock")
        self.error: OSError = error
        self.staging: Path = staging
        self.destination: Path = destination
        self.artifact_kind: str = artifact_kind


@dataclass(slots=True)
class RunState:
    """Mutable graph state owned exclusively by the coordinator thread."""

    task_states: dict[str, TaskState]
    unresolved: dict[str, int]
    dependants: dict[str, tuple[str, ...]]
    task_groups: dict[str, str]
    task_results: dict[str, TaskResult] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    terminal_groups: set[str] = field(default_factory=set)
    reported_groups: set[str] = field(default_factory=set)


@dataclass(slots=True)
class SchedulerRuntime:
    """One independent graph context; only ``ready`` and ``updates`` are shared."""

    run_id: str
    origin: RequestOrigin
    sequence: int
    plan: ExecutionPlan
    session: RunSession
    handler: TaskHandler
    cancel: EventCancellationToken
    emitter: RunEventEmitter
    generation: int
    store: ArtifactStore
    state: RunState
    gate: NaturalOrderGate | None
    ready: dict[str, list[ReadyTask]]
    held: dict[str, list[tuple[PlanTask, TaskResult]]]
    updates: UpdateChannel
    task_by_id: dict[str, PlanTask]
    task_index: dict[str, int]
    extraction_groups: frozenset[str]
    commit_if_current: Callable[[Callable[[], None]], bool]
    pending_publications: dict[str, PendingPublication] = field(default_factory=dict)
    automatic: bool = False
    journal: RunJournal | None = None
    pausing: bool = False


class QueuedProgressSink:
    """Validate task ownership before queueing one worker notification."""

    __slots__ = ("_run_id", "_task_id", "_updates")

    def __init__(self, task_id: str, run_id: str, updates: UpdateChannel) -> None:
        self._task_id: str = task_id
        self._run_id: str = run_id
        self._updates: UpdateChannel = updates

    def emit(self, notification: WorkerNotification) -> None:
        """Queue a notification belonging to this sink's task."""
        if notification.task_id != self._task_id:
            msg = "Worker notification task ID does not match its running task"
            raise ExecutionError(msg)
        self._updates.put(self._run_id, notification)


class ArtifactStore:
    """Coordinator-owned artifact state hidden from task workers."""

    __slots__ = ("_artifacts", "_group_roots")

    def __init__(self, artifacts: tuple[Artifact, ...], group_roots: dict[str, Path]) -> None:
        self._artifacts: dict[str, Artifact] = {artifact.artifact_id: artifact for artifact in artifacts}
        self._group_roots: dict[str, Path] = dict(group_roots)

    def snapshot(self, task: PlanTask) -> ArtifactSnapshot:
        """Copy ready inputs and missing output descriptors for one task."""
        inputs: dict[str, Artifact] = {}
        for artifact_id in task.requires:
            artifact: Artifact = self._artifacts[artifact_id]
            if artifact.state not in {ArtifactState.READY, ArtifactState.ABSENT}:
                msg = f"Scheduler admitted task with unready artifact: {artifact_id}"
                raise ExecutionError(msg)
            inputs[artifact_id] = artifact
        outputs: dict[str, Artifact] = {artifact_id: self._artifacts[artifact_id] for artifact_id in task.produces}
        return ArtifactSnapshot(inputs, outputs)

    def register(
        self,
        task: PlanTask,
        result: TaskResult,
        commit_if_current: Callable[[Callable[[], None]], bool],
    ) -> TaskResult:
        """Validate every result and commit durable staging files atomically."""
        if result.task_id != task.task_id:
            msg = "Task result ID does not match the completed task"
            raise ExecutionError(msg)
        expected_ids: frozenset[str] = frozenset(task.produces)
        actual_ids: frozenset[str] = frozenset(output.artifact_id for output in result.outputs) | frozenset(
            result.absent_outputs
        )
        if actual_ids != expected_ids:
            msg = "Task result outputs do not match the execution plan"
            raise ExecutionError(msg)
        durable: bool = any(
            self._artifacts[identifier].lifetime is ArtifactLifetime.DURABLE for identifier in task.produces
        )
        if durable and len(task.produces) != 1:
            msg = "A durable publication task must produce exactly one artifact"
            raise ExecutionError(msg)
        replacements: dict[str, Artifact] = {}
        for identifier in result.absent_outputs:
            planned_absent: Artifact = self._artifacts[identifier]
            if (
                planned_absent.kind is not ArtifactKind.DISPLAYED_PL
                or planned_absent.lifetime is ArtifactLifetime.SOURCE
                or planned_absent.state is not ArtifactState.MISSING
            ):
                msg = "Only missing non-source displayed subtitles can be registered absent"
                raise ExecutionError(msg)
            replacements[identifier] = replace(planned_absent, path=None, state=ArtifactState.ABSENT)
        registered_outputs: list[ProducedArtifact] = []
        for output in result.outputs:
            planned: Artifact = self._artifacts[output.artifact_id]
            artifact, registered = self._validate_output(task, planned, output, commit_if_current)
            replacements[output.artifact_id] = artifact
            registered_outputs.append(registered)
        if result.absent_outputs and not commit_if_current(lambda: self._artifacts.update(replacements)):
            msg = "Artifact registration was cancelled"
            raise ExecutionError(msg)
        if not result.absent_outputs:
            self._artifacts.update(replacements)
        return TaskResult(result.task_id, tuple(registered_outputs), result.absent_outputs)

    def artifact(self, artifact_id: str) -> Artifact:
        """Return the coordinator's latest immutable artifact value."""
        return self._artifacts[artifact_id]

    def _validate_output(
        self,
        task: PlanTask,
        planned: Artifact,
        output: ProducedArtifact,
        commit_if_current: Callable[[Callable[[], None]], bool],
    ) -> tuple[Artifact, ProducedArtifact]:
        if planned.state is not ArtifactState.MISSING:
            msg = f"Artifact already has a runtime result: {planned.artifact_id}"
            raise ExecutionError(msg)
        try:
            is_file: bool = output.path.is_file()
        except OSError as error:
            msg = "Produced artifact cannot be inspected"
            raise ExecutionError(msg) from error
        if not is_file:
            msg = "Produced artifact file is missing"
            raise ExecutionError(msg)
        resolved_output: Path = output.path.resolve()
        if planned.lifetime is ArtifactLifetime.SOURCE:
            msg = "A task cannot register a source artifact"
            raise ExecutionError(msg)
        group_root: Path = self._group_roots[task.group_id].resolve()
        if resolved_output == group_root or not resolved_output.is_relative_to(group_root):
            msg = "Produced artifact escaped its exact run group scope"
            raise ExecutionError(msg)
        if planned.lifetime is ArtifactLifetime.INTERMEDIATE:
            artifact: Artifact = replace(
                planned, path=output.path, state=ArtifactState.READY, font_files=output.font_files
            )
            return artifact, output
        destination: Path | None = planned.planned_destination
        if destination is None:
            msg = "Durable artifact lacks its planned destination"
            raise ExecutionError(msg)
        if output.metadata.get(_VALIDATED_STAGING_KEY) is not True:
            msg = "Durable artifact staging file lacks validation confirmation"
            raise ExecutionError(msg)
        destination.parent.mkdir(parents=True, exist_ok=True)
        committed: bool = _publish_durable(
            output.path,
            destination,
            commit_if_current,
            artifact_kind=planned.kind.value,
        )
        if not committed:
            msg = "Durable artifact publication was cancelled"
            raise ExecutionError(msg)
        metadata: dict[str, str | int | bool] = dict(output.metadata)
        metadata["published"] = True
        registered = ProducedArtifact(output.artifact_id, destination, metadata, output.font_files)
        artifact = replace(
            planned, path=destination, state=ArtifactState.READY, preserved_path=None, font_files=output.font_files
        )
        return artifact, registered


def create_run_state(plan: ExecutionPlan) -> RunState:
    """Build dependency counters and reverse edges from a validated plan."""
    task_states: dict[str, TaskState] = dict.fromkeys((task.task_id for task in plan.tasks), TaskState.READY)
    unresolved: dict[str, int] = {task.task_id: len(task.depends_on) for task in plan.tasks}
    task_groups: dict[str, str] = {task.task_id: task.group_id for task in plan.tasks}
    mutable_dependants: dict[str, list[str]] = {task.task_id: [] for task in plan.tasks}
    for task in plan.tasks:
        for dependency_id in task.depends_on:
            mutable_dependants[dependency_id].append(task.task_id)
    dependants: dict[str, tuple[str, ...]] = {
        task_id: tuple(task_ids) for task_id, task_ids in mutable_dependants.items()
    }
    return RunState(task_states, unresolved, dependants, task_groups)


def create_runtime(
    request: RunRequest,
    *,
    sequence: int,
    order: ProcessingOrderPolicy,
    ready: dict[str, list[ReadyTask]],
    updates: UpdateChannel,
) -> SchedulerRuntime:
    """Build one graph context forwarding results in *order* and bound to the coordinator's shared ready queues."""
    plan: ExecutionPlan = request.plan
    run_cancel: EventCancellationToken = EventCancellationToken(parent=request.cancel)
    generation: int = request.session.generation
    group_roots: dict[str, Path] = {group.group_id: request.session.group_tmp(group.group_id) for group in plan.groups}
    return SchedulerRuntime(
        run_id=request.run_id,
        origin=request.origin,
        automatic=request.automatic or request.origin is RequestOrigin.BACKGROUND,
        sequence=sequence,
        plan=plan,
        session=request.session,
        handler=request.handler,
        cancel=run_cancel,
        emitter=RunEventEmitter(request.run_id, request.events),
        generation=generation,
        store=ArtifactStore(plan.artifacts, group_roots),
        state=create_run_state(plan),
        gate=natural_gate(plan, order),
        ready=ready,
        held=defaultdict(list),
        updates=updates,
        task_by_id={task.task_id: task for task in plan.tasks},
        task_index={task.task_id: index for index, task in enumerate(plan.tasks)},
        extraction_groups=extraction_group_ids(plan),
        commit_if_current=_commit_gate(request.session, run_cancel, generation),
        journal=request.journal,
    )


def extraction_group_ids(plan: ExecutionPlan) -> frozenset[str]:
    """Return the groups of one plan that compete for the shared extraction pool."""
    return frozenset(task.group_id for task in plan.tasks if task.kind in _EXTRACTION_TASK_KINDS)


def _commit_gate(
    session: RunSession,
    cancel: EventCancellationToken,
    generation: int,
    validate: Callable[[], None] | None = None,
) -> Callable[[Callable[[], None]], bool]:
    def commit_if_current(action: Callable[[], None]) -> bool:
        committed: bool = False

        def commit_if_active() -> None:
            nonlocal committed
            if validate is not None:
                validate()
            committed = cancel.commit_if_active(action)

        return session.commit_if_generation(generation, commit_if_active) and committed

    return commit_if_current


def natural_gate(plan: ExecutionPlan, order: ProcessingOrderPolicy) -> NaturalOrderGate | None:
    """Create the ordered forwarding gate only for strict-natural runs."""
    if order is ProcessingOrderPolicy.READY_FIRST:
        return None
    return NaturalOrderGate(tuple(group.group_id for group in plan.groups))


def queue_task(task: PlanTask, runtime: SchedulerRuntime) -> None:
    """Move one dependency-ready task into the shared queue of its resource family."""
    runtime.state.task_states[task.task_id] = TaskState.QUEUED
    runtime.ready.setdefault(resource_family(task.kind), []).append(
        ReadyTask(
            rank=0 if runtime.origin is RequestOrigin.USER else 1,
            sequence=runtime.sequence,
            task_index=runtime.task_index[task.task_id],
            run_id=runtime.run_id,
            task_id=task.task_id,
        )
    )
    runtime.emitter.emit(
        RunEventKind.TASK_QUEUED,
        group_id=task.group_id,
        task_id=task.task_id,
        state=TaskState.QUEUED,
    )


def commit_success(task: PlanTask, result: TaskResult, runtime: SchedulerRuntime) -> None:
    """Register outputs and forward readiness to direct dependants."""
    commit: Callable[[Callable[[], None]], bool] = runtime.commit_if_current
    journal: RunJournal | None = runtime.journal
    if journal is not None and journal.failed:
        runtime.state.task_states[task.task_id] = TaskState.BLOCKED
        runtime.emitter.emit(
            RunEventKind.TASK_FINISHED,
            group_id=task.group_id,
            task_id=task.task_id,
            state=TaskState.BLOCKED,
        )
        return
    try:
        if journal is not None:
            journal.prepare(task, result)
            commit = _commit_gate(
                runtime.session, runtime.cancel, runtime.generation, lambda: journal.validate_inputs(task.group_id)
            )
        registered: TaskResult = runtime.store.register(task, result, commit)
    except PublicationLockedError as locked:
        _defer_publication(task, result, runtime, locked)
        return
    pending: PendingPublication | None = runtime.pending_publications.pop(task.task_id, None)
    if pending is not None:
        logger.info(
            "Durable publication resumed after destination lock", task_kind=task.kind.value, retries=pending.retries
        )
    runtime.state.task_results[task.task_id] = registered
    if runtime.journal is not None:
        runtime.journal.committed(registered)
    runtime.state.task_states[task.task_id] = TaskState.SUCCEEDED
    if registered.absent_outputs:
        logger.info("Displayed subtitle output omitted", task_kind=task.kind.value, group_id=task.group_id)
    runtime.emitter.emit(
        RunEventKind.TASK_FINISHED,
        group_id=task.group_id,
        task_id=task.task_id,
        state=TaskState.SUCCEEDED,
    )
    for dependant_id in runtime.state.dependants[task.task_id]:
        runtime.state.unresolved[dependant_id] -= 1
        if runtime.state.unresolved[dependant_id] == 0 and runtime.state.task_states[dependant_id] is TaskState.READY:
            queue_task(runtime.task_by_id[dependant_id], runtime)


def _defer_publication(
    task: PlanTask,
    result: TaskResult,
    runtime: SchedulerRuntime,
    locked: PublicationLockedError,
) -> None:
    pending: PendingPublication | None = runtime.pending_publications.get(task.task_id)
    retries: int = 0 if pending is None else pending.retries
    if retries >= _PUBLICATION_LOCK_RETRIES:
        runtime.pending_publications.pop(task.task_id, None)
        _raise_locked_destination(locked.error, locked.artifact_kind, retries, locked.staging, locked.destination)
    if pending is None:
        logger.warning(
            "Durable publication waiting for a locked destination",
            artifact_kind=locked.artifact_kind,
            winerror=getattr(locked.error, "winerror", None),
        )
    runtime.pending_publications[task.task_id] = PendingPublication(
        task,
        result,
        retries + 1,
        time.monotonic() + _PUBLICATION_LOCK_RETRY_DELAY_S,
    )


def finish_failed(task: PlanTask, error: BaseException, runtime: SchedulerRuntime) -> None:
    """Fail one task and block only its same-group dependency descendants."""
    message: str = public_error(error)
    error_code: str = error.context.code.value if isinstance(error, AniShiftError) else "UNEXPECTED"
    logger.error(
        "Workflow task failed",
        group_id=task.group_id,
        task_kind=task.kind.value,
        error_class=type(error).__name__,
        error_code=error_code,
    )
    runtime.state.errors[task.group_id].append(message)
    runtime.state.task_states[task.task_id] = TaskState.FAILED
    runtime.emitter.emit(
        RunEventKind.TASK_FINISHED,
        group_id=task.group_id,
        task_id=task.task_id,
        state=TaskState.FAILED,
        message=message,
        error_code=error_code,
    )
    pending: deque[str] = deque(runtime.state.dependants[task.task_id])
    while pending:
        dependant_id: str = pending.popleft()
        dependant_state: TaskState = runtime.state.task_states[dependant_id]
        if dependant_state in TERMINAL_TASK_STATES:
            continue
        dependant: PlanTask = runtime.task_by_id[dependant_id]
        runtime.state.task_states[dependant_id] = TaskState.BLOCKED
        runtime.emitter.emit(
            RunEventKind.TASK_FINISHED,
            group_id=dependant.group_id,
            task_id=dependant_id,
            state=TaskState.BLOCKED,
            message="Blocked by a failed dependency",
        )
        pending.extend(runtime.state.dependants[dependant_id])


def finish_cancelled(
    task: PlanTask,
    runtime: SchedulerRuntime,
    *,
    message: str = "Cancelled",
) -> None:
    """Mark one unfinished task cancelled exactly once."""
    if runtime.state.task_states[task.task_id] in TERMINAL_TASK_STATES:
        return
    runtime.state.task_states[task.task_id] = TaskState.CANCELLED
    runtime.emitter.emit(
        RunEventKind.TASK_FINISHED,
        group_id=task.group_id,
        task_id=task.task_id,
        state=TaskState.CANCELLED,
        message=message,
    )


def detect_terminal_groups(plan: ExecutionPlan, state: RunState) -> tuple[str, ...]:
    """Record groups whose declared task set is fully terminal."""
    newly_terminal: list[str] = []
    for group in plan.groups:
        if group.group_id in state.terminal_groups:
            continue
        if all(state.task_states[task_id] in TERMINAL_TASK_STATES for task_id in group.task_ids):
            state.terminal_groups.add(group.group_id)
            newly_terminal.append(group.group_id)
    return tuple(newly_terminal)


def build_group_result(group_id: str, runtime: SchedulerRuntime) -> GroupResult:
    """Derive one immutable group result from coordinator-owned terminal state."""
    group = next(group for group in runtime.plan.groups if group.group_id == group_id)
    task_results: tuple[TaskResult, ...] = tuple(
        runtime.state.task_results[task_id] for task_id in group.task_ids if task_id in runtime.state.task_results
    )
    products: tuple[ProducedArtifact, ...] = tuple(
        output
        for result in task_results
        for output in result.outputs
        if runtime.store.artifact(output.artifact_id).lifetime is ArtifactLifetime.DURABLE
    )
    if runtime.journal is not None:
        present: frozenset[str] = frozenset(product.artifact_id for product in products)
        recovered: tuple[ProducedArtifact, ...] = tuple(
            product for product in runtime.journal.products(group_id) if product.artifact_id not in present
        )
        products = (*recovered, *products)
    product_ids: frozenset[str] = frozenset(product.artifact_id for product in products)
    preserved_products: tuple[ProducedArtifact, ...] = tuple(
        ProducedArtifact(artifact.artifact_id, artifact.preserved_path, {"preserved": True})
        for artifact_id in group.artifact_ids
        if (artifact := runtime.store.artifact(artifact_id)).preserved_path is not None
        and artifact.artifact_id not in product_ids
    )
    task_states: tuple[TaskState, ...] = tuple(runtime.state.task_states[task_id] for task_id in group.task_ids)
    errors: tuple[str, ...] = tuple(runtime.state.errors[group_id])
    if any(task_state is TaskState.CANCELLED for task_state in task_states):
        return GroupResult(
            group_id,
            GroupStatus.CANCELLED,
            task_results,
            products,
            (*errors, "Cancelled"),
            preserved_products,
        )
    if any(task_state in {TaskState.FAILED, TaskState.BLOCKED} for task_state in task_states):
        status: GroupStatus = GroupStatus.PARTIAL if products else GroupStatus.FAILED
        failure_messages: tuple[str, ...] = errors or ("A required task failed",)
        return GroupResult(group_id, status, task_results, products, failure_messages, preserved_products)
    return GroupResult(group_id, GroupStatus.SUCCEEDED, task_results, products, preserved_products=preserved_products)


def group_event_state(group_id: str, state: RunState) -> TaskState:
    """Map terminal task states to the event model's shared state enum."""
    group_states: tuple[TaskState, ...] = tuple(
        task_state for task_id, task_state in state.task_states.items() if state.task_groups[task_id] == group_id
    )
    if any(task_state is TaskState.CANCELLED for task_state in group_states):
        return TaskState.CANCELLED
    failed: bool = any(task_state in {TaskState.FAILED, TaskState.BLOCKED} for task_state in group_states)
    if state.errors[group_id] or failed:
        return TaskState.FAILED
    return TaskState.SUCCEEDED


def run_result_state(result: RunResult) -> TaskState:
    """Map aggregate results to the event model's shared state enum."""
    if result.cancelled:
        return TaskState.CANCELLED
    return TaskState.SUCCEEDED if result.succeeded else TaskState.FAILED


def all_tasks_terminal(state: RunState) -> bool:
    """Return whether no task can produce another coordinator transition."""
    return all(task_state in TERMINAL_TASK_STATES for task_state in state.task_states.values())


def public_error(error: BaseException) -> str:
    """Convert a worker failure to sanitized public text."""
    if isinstance(error, AniShiftError):
        message: str = error.context.message or str(error)
    elif isinstance(error, OSError):
        message = "Task failed while accessing a file"
    else:
        message = str(error) or "Task handler failed unexpectedly"
    return sanitize_event_message(message) or "Task failed"


def _publish_durable(
    staging: Path,
    destination: Path,
    commit_if_current: Callable[[Callable[[], None]], bool],
    *,
    artifact_kind: str,
) -> bool:
    def publish() -> None:
        staging.replace(destination)

    try:
        return commit_if_current(publish)
    except OSError as error:
        if not _is_windows_transient_error(error):
            _raise_publication_error(error, artifact_kind)
        raise PublicationLockedError(error, staging, destination, artifact_kind) from error


def _write_denied(path: Path) -> bool:
    """Tell whether a publication path currently refuses to open for writing."""
    try:
        handle: int = os.open(path, os.O_RDWR)
    except OSError:
        return True
    os.close(handle)
    return False


def _is_windows_transient_error(error: OSError) -> bool:
    return getattr(error, "winerror", None) in _WINDOWS_TRANSIENT_ERRORS


def _raise_locked_destination(
    error: OSError,
    artifact_kind: str,
    attempts: int,
    staging: Path,
    destination: Path,
) -> Never:
    logger.error(
        "Durable publication gave up on a locked destination",
        artifact_kind=artifact_kind,
        winerror=getattr(error, "winerror", None),
        attempts=attempts,
        staging_denied=_write_denied(staging),
        destination_denied=_write_denied(destination),
    )
    context: ErrorContext = ErrorContext(
        code=ErrorCode.IO_ERROR,
        message="The existing product cannot be replaced because a program still holds it",
        suggestion=(
            "Close the player, and the workspace folder in the file explorer, then run Auto again. "
            "A preview or search indexer can map a finished product and block replacing it."
        ),
    )
    raise ExecutionError(context=context) from error


def _raise_publication_error(error: OSError, artifact_kind: str) -> Never:
    logger.error(
        "Durable publication failed",
        artifact_kind=artifact_kind,
        winerror=getattr(error, "winerror", None),
        errno=error.errno,
    )
    context: ErrorContext = ErrorContext(
        code=ErrorCode.IO_ERROR,
        message="Durable artifact could not be published atomically",
        suggestion="Check the destination permissions and available disk space, then run Auto again.",
    )
    raise ExecutionError(context=context) from error


def thread_prefix(resource_key: str) -> str:
    """Create a stable safe executor thread-name prefix."""
    safe_key: str = re.sub(r"[^a-zA-Z0-9-]+", "-", resource_key).strip("-").casefold()
    return f"anishift-{safe_key or 'worker'}"
