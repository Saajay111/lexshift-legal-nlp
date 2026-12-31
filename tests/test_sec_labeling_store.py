import json
from pathlib import Path

import pytest
from sec_labeling_synthetic import GUIDE, TEXTS, write_inputs

from lexshift.sec_labeling_inputs import load_contracts, parse_guide
from lexshift.sec_labeling_store import LabelStore

GUIDE_READ = parse_guide(GUIDE)
KEYS = [clause.key for clause in GUIDE_READ.clauses]


@pytest.fixture
def contracts(tmp_path: Path):
    return load_contracts(write_inputs(tmp_path / "private"))


@pytest.fixture
def store(tmp_path: Path, contracts) -> LabelStore:
    return LabelStore(tmp_path, "L1", contracts, GUIDE_READ)


def lines(store: LabelStore) -> list[dict]:
    return [json.loads(line) for line in store.path.read_text(encoding="utf-8").splitlines()]


def answer_all(store: LabelStore, name: str = "T01") -> None:
    store.usable(name, True)
    for key in KEYS:
        store.clause(name, key, answer="absent")


def test_every_answer_is_on_disk_at_once_and_is_resumed(tmp_path, contracts, store) -> None:
    store.usable("T01", True)
    store.clause("T01", KEYS[0], answer="present", passages=[(29, 40)])
    store.clause("T01", KEYS[1], answer="cannot_tell", reason="text redacted", unsure=True)
    again = LabelStore(tmp_path, "L1", contracts, GUIDE_READ)
    assert again.states == store.states
    clause = again.states["T01"].clauses[KEYS[0]]
    assert [(p.start, p.end) for p in clause.passages] == [(29, 40)]
    assert clause.passages[0].text == TEXTS["T01"][29:40]
    assert again.states["T01"].clauses[KEYS[1]].unsure is True
    assert {line["labeler_id"] for line in lines(store)} == {"L1"}


def test_positions_count_characters_even_after_an_emoji(store) -> None:
    text = TEXTS["T02"]
    start = text.index("costs")
    store.usable("T02", True)
    store.clause("T02", KEYS[0], answer="present", passages=[(start, start + 8)])
    assert lines(store)[-1]["passages"] == [
        {"start": start, "end": start + 8, "text": "costs $5"}]


def test_outer_spacing_is_trimmed_and_the_same_passage_is_kept_once(store) -> None:
    text = TEXTS["T01"]
    start, end = text.index("Neither"), text.index("consent.") + 8
    store.usable("T01", True)
    store.clause("T01", KEYS[4], answer="present",
                 passages=[(start - 2, end + 2), (start, end)])
    found = store.states["T01"].clauses[KEYS[4]].passages
    assert [(p.start, p.end, p.text) for p in found] == [(start, end, text[start:end])]


@pytest.mark.parametrize("passage", [(-1, 5), (5, 5), (9, 5), (0, 10_000), (24, 28)])
def test_impossible_passages_are_refused(store, passage) -> None:
    store.usable("T01", True)
    size = store.path.stat().st_size
    with pytest.raises(ValueError, match="passage"):
        store.clause("T01", KEYS[0], answer="present", passages=[passage])
    assert store.path.stat().st_size == size


def test_a_contract_cannot_finish_until_each_answer_is_complete(store) -> None:
    assert store.missing("T01") == ["Say whether the file is usable."]
    store.usable("T01", True)
    assert len(store.missing("T01")) == 5
    answer_all(store)
    store.clause("T01", KEYS[0], answer="present")
    store.clause("T01", KEYS[1], answer="cannot_tell")
    assert store.missing("T01") == [
        "Governing law: select at least one passage.",
        "Color choice: choose a reason.",
    ]
    with pytest.raises(ValueError, match="not complete"):
        store.finish("T01")
    store.clause("T01", KEYS[0], answer="present", passages=[(0, 6)])
    store.clause("T01", KEYS[1], answer="cannot_tell", reason="pages missing")
    store.finish("T01")
    assert store.states["T01"].finished_at


def test_an_unusable_file_needs_a_reason_and_no_clauses(store) -> None:
    with pytest.raises(ValueError, match="clause"):
        store.clause("T01", KEYS[0], answer="absent")
    store.usable("T01", False)
    assert store.missing("T01") == ["Choose why the file is not usable."]
    with pytest.raises(ValueError, match="reason"):
        store.usable("T01", False, "boring")
    store.usable("T01", False, "a blank <form>")
    store.finish("T01")
    result = lines(store)[-1]["result"]
    assert result["usable"] is False
    assert result["unusable_reason"] == "a blank <form>"
    assert result["clauses"] == {}


def test_the_finished_line_holds_the_whole_result(store, contracts) -> None:
    answer_all(store)
    store.clause("T01", KEYS[0], answer="present", passages=[(0, 6)], unsure=True)
    # A passage left over from a changed mind must not reach the result.
    store.clause("T01", KEYS[1], answer="absent", passages=[(0, 6)], reason="pages missing")
    store.reading("T01", 12.5)
    store.finish("T01")
    line = lines(store)[-1]
    assert line["event"] == "finished" and line["active_seconds"] == 12.5
    result = line["result"]
    assert result["text_sha256"] == contracts[0].text_sha256
    assert result["guide_sha256"] == GUIDE_READ.sha256
    assert result["opened_at"] == lines(store)[0]["saved_at"]
    assert result["finished_at"] == line["saved_at"]
    assert result["clauses"][KEYS[0]] == {
        "answer": "present", "unsure": True, "reason": None,
        "passages": [{"start": 0, "end": 6, "text": "PENCIL"}]}
    assert result["clauses"][KEYS[1]] == {
        "answer": "absent", "unsure": False, "reason": None, "passages": []}


def test_finished_answers_change_only_after_reopening(tmp_path, contracts, store) -> None:
    answer_all(store)
    store.finish("T01")
    for change in (
        lambda: store.usable("T01", True),
        lambda: store.clause("T01", KEYS[0], answer="absent"),
        lambda: store.finish("T01"),
    ):
        with pytest.raises(ValueError, match="finished"):
            change()
    store.reading("T01", 5)
    assert store.states["T01"].active_seconds == 0
    store.reopen("T01")
    assert store.states["T01"].finished_at is None
    store.clause("T01", KEYS[0], answer="cannot_tell")
    assert LabelStore(tmp_path, "L1", contracts, GUIDE_READ).states == store.states
    assert [line["event"] for line in lines(store)][-3:] == ["finished", "reopened", "clause"]


def test_reading_time_adds_up_and_impossible_times_are_refused(
    tmp_path, contracts, store
) -> None:
    store.reading("T01", 10)
    store.reading("T01", 2.5)
    assert LabelStore(tmp_path, "L1", contracts, GUIDE_READ).states["T01"].active_seconds == 12.5
    for seconds in (-1, 61, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="time"):
            store.reading("T01", seconds)
    assert store.states["T02"].active_seconds == 0


def test_labelers_have_separate_files_and_ids_are_not_names(
    tmp_path, contracts, store
) -> None:
    answer_all(store)
    other = LabelStore(tmp_path, "L2", contracts, GUIDE_READ)
    assert other.path != store.path
    assert other.states["T01"].usable is None
    for bad in ("", "l1", "Sam", "L0", "L1/../L2", "L100"):
        with pytest.raises(ValueError, match="labeler ID"):
            LabelStore(tmp_path, bad, contracts, GUIDE_READ)


def test_another_labelers_lines_or_a_changed_text_stop(tmp_path, contracts, store) -> None:
    answer_all(store)
    (tmp_path / "labels_L2.jsonl").write_bytes(store.path.read_bytes())
    with pytest.raises(ValueError, match="another labeler"):
        LabelStore(tmp_path, "L2", contracts, GUIDE_READ)
    store.path.write_text(
        store.path.read_text("utf-8").replace(contracts[0].file_sha256, "0" * 64), "utf-8")
    with pytest.raises(ValueError, match="T01.*changed"):
        LabelStore(tmp_path, "L1", contracts, GUIDE_READ)


def test_a_line_cut_off_by_a_crash_is_dropped_but_other_damage_stops(
    tmp_path, contracts, store
) -> None:
    store.usable("T01", True)
    states = store.states
    with store.path.open("ab") as handle:
        handle.write('{"event": "clause", "na\u00ef'.encode()[:-1])
    again = LabelStore(tmp_path, "L1", contracts, GUIDE_READ)
    assert again.states == states
    again.clause("T01", KEYS[0], answer="absent")
    assert LabelStore(tmp_path, "L1", contracts, GUIDE_READ).states == again.states
    with store.path.open("ab") as handle:
        handle.write(b"damaged\n")
    with pytest.raises(ValueError, match="line"):
        LabelStore(tmp_path, "L1", contracts, GUIDE_READ)


def test_two_programs_cannot_write_one_labelers_file(tmp_path, contracts, store) -> None:
    store.usable("T01", True)
    other = LabelStore(tmp_path, "L1", contracts, GUIDE_READ)
    store.clause("T01", KEYS[0], answer="absent")
    with pytest.raises(ValueError, match="another"):
        other.clause("T01", KEYS[1], answer="absent")
    assert LabelStore(tmp_path, "L1", contracts, GUIDE_READ).states == store.states
