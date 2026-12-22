from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest
from loguru import logger as loguru_logger

from anishift.services.catalog.saved import SAVED_ANSWERS, SavedAnswer, SavedAnswers

pytestmark = pytest.mark.unit

_QUERY: str = "query ($ids: [Int]) { id }"


def _store(directory: Path, *, limit: int = SAVED_ANSWERS, clock: float = 1_790_000_000.0) -> SavedAnswers:
    return SavedAnswers(directory, "franchise", _QUERY, limit=limit, clock=lambda: clock)


def _value(answer: SavedAnswer | None) -> object:
    assert answer is not None
    return answer.value


def test_a_saved_answer_is_read_back_with_the_moment_it_was_saved(tmp_path: Path) -> None:
    store: SavedAnswers = _store(tmp_path / "catalog")
    store.save({5: {"id": 5, "title": "転スラ"}, 7: None})
    answer: SavedAnswer | None = store.read(5)
    assert answer is not None
    assert (answer.value, answer.saved_at.timestamp()) == ({"id": 5, "title": "転スラ"}, 1_790_000_000.0)
    assert _value(store.read(7)) is None
    assert store.read(6) is None
    assert sorted(path.name for path in (tmp_path / "catalog").iterdir()) == ["franchise-5.json", "franchise-7.json"]


def test_a_newer_answer_replaces_only_the_same_kind_and_entry(tmp_path: Path) -> None:
    schedules: SavedAnswers = SavedAnswers(tmp_path, "schedule", _QUERY)
    schedules.save({5: "schedule"})
    _store(tmp_path).save({5: "old", 6: "kept"})
    _store(tmp_path).save({5: "new"})
    assert [_value(_store(tmp_path).read(item)) for item in (5, 6)] == ["new", "kept"]
    assert _value(schedules.read(5)) == "schedule"


def test_only_answers_holding_the_whole_node_id_mention_an_entry(tmp_path: Path) -> None:
    store: SavedAnswers = _store(tmp_path)
    store.save({1: {"id": 1, "relations": [{"id": 12}]}, 2: {"id": 2, "episodes": 12}, 3: {"id": 123}})
    assert store.ids() == (1, 2, 3)
    assert store.ids(mentioning=12) == (1,)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b'{"query":',
        b"\xff\xfe",
        b"[]",
        b"{}",
        b'{"query":"x","answer":1}',
        b'{"query":"x","answer":1,"saved_at":5}',
        b'{"query":"x","answer":1,"saved_at":"yesterday"}',
    ],
)
def test_a_damaged_file_counts_as_absent_and_is_logged(tmp_path: Path, body: bytes) -> None:
    (tmp_path / "franchise-5.json").write_bytes(body)
    logged: list[dict[str, object]] = []
    handler: int = loguru_logger.add(lambda message: logged.append(dict(message.record["extra"])))
    try:
        assert _store(tmp_path).read(5) is None
    finally:
        loguru_logger.remove(handler)
    assert [(item["provider"], item["kind"]) for item in logged] == [("saved_catalog", "franchise")]
    assert str(tmp_path) not in str(logged)


def test_an_answer_to_another_query_counts_as_absent(tmp_path: Path) -> None:
    _store(tmp_path).save({5: "answer"})
    assert SavedAnswers(tmp_path, "franchise", _QUERY + " title").read(5) is None


def test_files_with_foreign_names_are_neither_listed_nor_deleted(tmp_path: Path) -> None:
    for name in ("franchise-05.json", "franchise-5.json.tmp", "franchise-x.json", "notes.txt"):
        (tmp_path / name).write_text("{}")
    store: SavedAnswers = _store(tmp_path, limit=1)
    store.save({8: 1, 9: 2})
    assert len(store.ids()) == 1
    assert len(list(tmp_path.iterdir())) == 5


def test_the_entries_saved_longest_ago_are_deleted_over_the_limit(tmp_path: Path) -> None:
    store: SavedAnswers = _store(tmp_path)
    store.save({item: item for item in range(1, SAVED_ANSWERS + 1)})
    assert len(store.ids()) == 256
    for age, item in ((30, 9), (20, 4)):
        os.utime(tmp_path / f"franchise-{item}.json", (1_700_000_000 - age, 1_700_000_000 - age))
    store.save({1000: 1, 1001: 1})
    assert len(store.ids()) == 256
    assert not {4, 9} & set(store.ids())
    assert {1000, 1001} <= set(store.ids())


def test_a_refused_replace_keeps_the_former_answer_and_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: SavedAnswers = _store(tmp_path)
    store.save({5: "former"})

    def refuse(self: Path, target: Path) -> Path:
        raise PermissionError(13, "held", str(target))

    logged: list[dict[str, object]] = []
    handler: int = loguru_logger.add(lambda message: logged.append(dict(message.record["extra"])))
    try:
        with monkeypatch.context() as patched:
            patched.setattr(Path, "replace", refuse)
            store.save({5: "newer"})
    finally:
        loguru_logger.remove(handler)
    assert _value(store.read(5)) == "former"
    assert [path.name for path in tmp_path.iterdir()] == ["franchise-5.json"]
    assert [(item["failed"], item["error_classes"]) for item in logged] == [(1, ["PermissionError"])]


def test_two_processes_worth_of_writers_leave_a_whole_file_and_no_leftovers(tmp_path: Path) -> None:
    barrier: threading.Barrier = threading.Barrier(4)
    bodies: list[list[int]] = [[index] * 5000 for index in range(4)]
    seen: list[object] = []

    def write(body: list[int]) -> None:
        store: SavedAnswers = _store(tmp_path)
        barrier.wait()
        for _ in range(5):
            store.save({5: body})
            answer: SavedAnswer | None = store.read(5)
            seen.append(None if answer is None else answer.value)

    threads: list[threading.Thread] = [threading.Thread(target=write, args=(body,)) for body in bodies]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert _value(_store(tmp_path).read(5)) in bodies
    assert all(value is None or value in bodies for value in seen)
    assert [path.name for path in tmp_path.iterdir()] == ["franchise-5.json"]
    json.loads((tmp_path / "franchise-5.json").read_bytes())
