import csv
import hashlib
import json
from pathlib import Path

import pytest
from cuad_leakage_synthetic import words, write_release, write_split

from lexshift import cuad_leakage_cli as cli
from lexshift.cuad_leakage_review import LabelStore


def _word(number: int) -> str:
    return "".join(chr(97 + int(digit)) * 3 for digit in f"{number:03}")


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Return a function that runs one step on 510 invented contracts."""
    texts = {}
    for number in range(510):
        word = _word(number)
        name = f"{word}Inc_20200101_10-K_EX-10.1_1_EX-10.1_Supply Agreement.pdf"
        # Contracts 0 and 1, 2 and 3, and so on up to 59 share most of their text.
        shared = words(f"{_word(number // 2)}s", 200) if number < 60 else ""
        texts[name] = f"{shared} {words(word, 60)}"
    texts["Orchard Tools Inc.SUPPLY AGREEMENT.pdf"] = texts.pop(name)
    release, manifest = write_release(tmp_path, texts)
    split = tmp_path / "data.zip"
    names = sorted(texts)
    monkeypatch.setattr(cli, "OFFICIAL_SPLIT_SHA256", write_split(split, names[102:], names[:102]))
    out = tmp_path / "private"

    def step(name: str, *extra: str) -> Path:
        cli.main([name, "--release", str(release), "--manifest", str(manifest),
                  "--split", str(split), "--out", str(out), *extra])
        return out

    return step


def _answer_issuers(out: Path) -> None:
    path = out / "issuer_questions.csv"
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, rows[0])
        writer.writeheader()
        writer.writerows(
            {**row, "decision": "ok" if row["kind"] == "name" else "different"} for row in rows
        )


def test_steps_run_in_order_and_report_totals_only(run, capsys) -> None:
    out = run("issuers")
    assert "issuer question" in capsys.readouterr().out
    assert not (out / "pairs.json").exists()
    with pytest.raises(SystemExit, match="undecided"):
        run("pairs")
    assert not (out / "pairs.json").exists()

    _answer_issuers(out)
    run("pairs")
    printed = capsys.readouterr().out
    assert "30 candidate" in printed
    assert "similarity: 30" in printed and "issuer: 0" in printed
    assert "Inc" not in printed
    with pytest.raises(SystemExit, match="already exists"):
        run("pairs")
    with pytest.raises(SystemExit, match="still has"):
        run("report")

    _label_everything(out)

    run("report")
    text = (out / "report.json").read_text(encoding="utf-8")
    report = json.loads(text)
    assert report["decision"] == "hold" and report["provisional"] is False
    assert report["leakage"]["groups"] == 30
    assert report["leakage"]["largest_group"] == 2
    assert report["rules_sha256"] == cli.RULES_SHA256
    assert report["sensitivity"]["20"] == {"pairs": 30, "labeled": 30, "leakage": 30}
    assert set(report["sensitivity"]) == {"10", "20", "40"}
    assert "Inc" not in text and "Orchard" not in text


def _label_everything(out: Path, *, second: bool = True) -> None:
    items = json.loads((out / "pairs.json").read_text(encoding="utf-8"))
    second_ids = json.loads((out / "analysis.json").read_text(encoding="utf-8"))["second_labels"]
    assert len(second_ids) == 30
    stores = [(LabelStore(out / "labels_owner.csv"), {item["item_id"] for item in items})]
    if second:
        stores.append((LabelStore(out / "labels_second.csv"), set(second_ids)))
    for store, wanted in stores:
        for item in items:
            if item["item_id"] in wanted:
                store.save(
                    item["item_id"],
                    "same_agreement" if item["source"] == "candidate" else "unrelated",
                )


def test_status_counts_labels_without_results(run, capsys) -> None:
    out = run("issuers")
    _answer_issuers(out)
    run("pairs")
    LabelStore(out / "labels_owner.csv").save("001", "duplicate")
    capsys.readouterr()
    run("status")
    printed = capsys.readouterr().out
    total = len(json.loads((out / "pairs.json").read_text(encoding="utf-8")))
    assert printed.splitlines() == [
        f"Owner: 1 of {total} labeled, {total - 1} left.",
        "Second labeler: 0 of 30 labeled, 30 left.",
        "The results have not been seen.",
    ]
    assert not list(out.glob("report*")) and not (out / "label_lock.json").exists()


def test_first_report_locks_the_labels_and_is_never_replaced(run, capsys) -> None:
    out = run("issuers")
    _answer_issuers(out)
    run("pairs")
    with pytest.raises(SystemExit, match="still has"):
        run("report")
    _label_everything(out, second=False)
    with pytest.raises(SystemExit, match="second labeler has 30"):
        run("report")
    assert not (out / "label_lock.json").exists()

    run("report", "--without-second")
    lock = json.loads((out / "label_lock.json").read_text(encoding="utf-8"))
    owner = out / "labels_owner.csv"
    assert lock["labels_owner.csv"] == hashlib.sha256(owner.read_bytes()).hexdigest()
    assert lock["labels_second.csv"] is None
    assert lock["locked_at"].endswith("+00:00")
    first = (out / "report.json").read_bytes()
    assert json.loads(first)["provisional"] is True

    run("report", "--without-second")
    assert (out / "report.json").read_bytes() == first
    assert not list(out.glob("report_labels_changed*"))

    candidate = next(
        item["item_id"]
        for item in json.loads((out / "pairs.json").read_text(encoding="utf-8"))
        if item["source"] == "candidate" and item["repeat_of"] is None
    )
    for number, label in ((1, "template"), (2, "unrelated")):
        LabelStore(owner).save(candidate, label)
        capsys.readouterr()
        run("report", "--without-second")
        assert "labels changed after results were seen" in capsys.readouterr().out
        changed = json.loads(
            (out / f"report_labels_changed_{number}.json").read_text(encoding="utf-8")
        )
        assert changed["note"] == "labels changed after results were seen"
        assert changed["label_lock"] == lock
        assert changed["labels_used"]["labels_owner.csv"] != lock["labels_owner.csv"]
    assert (out / "report.json").read_bytes() == first
    assert json.loads((out / "label_lock.json").read_text(encoding="utf-8")) == lock

    capsys.readouterr()
    run("status")
    assert "results were seen" in capsys.readouterr().out.splitlines()[-1]
    (out / "label_lock.json").unlink()
    with pytest.raises(SystemExit, match="lock is missing"):
        run("report", "--without-second")


def test_changed_issuer_answers_after_pairing_are_noticed(run) -> None:
    out = run("issuers")
    _answer_issuers(out)
    run("pairs")
    path = out / "issuer_questions.csv"
    path.write_text(
        path.read_text(encoding="utf-8-sig").replace(",ok,", ",Other Name,"), encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="Issuer decisions changed"):
        run("label")


def test_output_inside_a_repository_is_refused(run, tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    with pytest.raises(SystemExit, match="Git repository"):
        run("issuers")
