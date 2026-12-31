import json
from pathlib import Path

import pytest
from passage_check_synthetic import PASSAGES, write_passages
from sec_labeling_synthetic import GUIDE

from lexshift.passage_check import PassageStore, load_passages
from lexshift.sec_labeling_inputs import parse_guide

GUIDE_READ = parse_guide(GUIDE)


@pytest.fixture
def passages(tmp_path: Path):
    return load_passages(write_passages(tmp_path / "private"), GUIDE_READ)


@pytest.fixture
def store(tmp_path: Path, passages) -> PassageStore:
    return PassageStore(tmp_path, "L1", passages, GUIDE_READ)


def lines(store: PassageStore) -> list[dict]:
    return [json.loads(line) for line in store.path.read_bytes().splitlines()]


def test_passages_are_loaded_exactly_and_only_with_the_needed_fields(passages) -> None:
    assert [(p.passage_id, p.clause, p.text) for p in passages] == PASSAGES
    # A field that says where a passage came from must not travel with it.
    assert "SECRETSOURCE" not in repr([vars(p) for p in passages])
    assert "umbrella" not in repr(passages)


@pytest.mark.parametrize(("old", "new", "message"), [
    ("umbrella", "Umbrella", "T01.*text_sha256"),
    ('"governing_law"', '"tax"', "clause of T01"),
    ('"T02"', '"T01"', "more than once"),
    ('"T02"', '"../T2"', "line 2"),
    ('"clause"', '"claws"', "line 1"),
    ('{"passage_id": "T02"', '["passage_id": "T02"', "line 2"),
])
def test_a_wrong_passage_file_stops_without_showing_text(
    tmp_path, old: str, new: str, message: str
) -> None:
    root = write_passages(tmp_path / "private")
    path = root / "passages" / "practice_passages.jsonl"
    text = path.read_text("utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), "utf-8", newline="\n")
    with pytest.raises(ValueError, match=message) as error:
        load_passages(root, GUIDE_READ)
    assert "mbrella" not in str(error.value)


def test_an_empty_passage_file_stops(tmp_path) -> None:
    root = write_passages(tmp_path / "private")
    (root / "passages" / "practice_passages.jsonl").write_text("\n")
    with pytest.raises(ValueError, match="no passages"):
        load_passages(root, GUIDE_READ)


def test_an_answer_is_saved_at_once_with_its_time_and_resumed(
    tmp_path, passages, store
) -> None:
    store.open("T01")
    store.answer("T01", "yes", seconds=12.5)
    line = lines(store)[-1]
    assert {key: line[key] for key in (
        "event", "labeler_id", "passage_id", "clause", "answer", "unsure", "previous",
        "after_return", "active_seconds", "text_sha256", "guide_sha256",
    )} == {
        "event": "answer", "labeler_id": "L1", "passage_id": "T01", "clause": "governing_law",
        "answer": "yes", "unsure": False, "previous": None, "after_return": False,
        "active_seconds": 12.5, "text_sha256": passages[0].text_sha256,
        "guide_sha256": GUIDE_READ.sha256,
    }
    again = PassageStore(tmp_path, "L1", passages, GUIDE_READ)
    assert again.states == store.states
    assert (again.answered, again.first_unanswered()) == (1, "T02")
    assert "umbrella" not in store.path.read_text("utf-8")


def test_going_back_to_change_an_answer_is_recorded(tmp_path, passages, store) -> None:
    store.open("T01")
    store.answer("T01", "yes")
    store.answer("T01", "yes", unsure=True)
    assert lines(store)[-1]["after_return"] is False
    assert store.states["T01"].changed_after_return == 0
    store.open("T02")
    store.open("T01")
    assert lines(store)[-1]["event"] == "opened"
    store.answer("T01", "no")
    line = lines(store)[-1]
    assert line["previous"] == {"answer": "yes", "unsure": True}
    assert line["after_return"] is True
    assert store.states["T01"].changed_after_return == 1
    assert PassageStore(tmp_path, "L1", passages, GUIDE_READ).states == store.states


def test_a_reload_or_a_repeated_answer_is_not_a_change(store) -> None:
    store.open("T01")
    store.answer("T01", "no")
    count = len(lines(store))
    store.open("T01")
    store.answer("T01", "no")
    assert len(lines(store)) == count
    store.answer("T01", "no", seconds=3)
    assert lines(store)[-1]["event"] == "reading"
    assert store.states["T01"].active_seconds == 3


def test_a_late_time_report_does_not_count_as_going_back(store) -> None:
    store.open("T01")
    store.answer("T01", "no")
    store.open("T02")
    store.reading("T01", 4)
    store.answer("T02", "yes")
    assert store.states["T01"].active_seconds == 4
    assert lines(store)[-1]["after_return"] is False


def test_bad_answers_and_times_change_nothing(store) -> None:
    store.open("T01")
    size = store.path.stat().st_size
    for name, answer, seconds in (
        ("T01", "maybe", 0), ("T01", "", 0), ("T09", "yes", 0),
        ("T01", "yes", -1), ("T01", "yes", 61), ("T01", "yes", float("nan")),
    ):
        with pytest.raises(ValueError):
            store.answer(name, answer, seconds=seconds)
    with pytest.raises(ValueError):
        store.reading("T01", 61)
    assert store.path.stat().st_size == size


def test_each_person_has_a_file_and_a_changed_passage_stops(
    tmp_path, passages, store
) -> None:
    store.open("T01")
    store.answer("T01", "cannot_tell", unsure=True)
    other = PassageStore(tmp_path, "L2", passages, GUIDE_READ)
    assert other.path != store.path and other.answered == 0
    with pytest.raises(ValueError, match="labeler ID"):
        PassageStore(tmp_path, "Sam", passages, GUIDE_READ)
    store.path.write_text(
        store.path.read_text("utf-8").replace(passages[0].text_sha256, "0" * 64), "utf-8")
    with pytest.raises(ValueError, match="T01.*changed"):
        PassageStore(tmp_path, "L1", passages, GUIDE_READ)
