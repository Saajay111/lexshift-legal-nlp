import zipfile
from pathlib import Path

import pytest
from sec_labeling_synthetic import GUIDE, TEXTS, normalized_sha256, write_inputs

from lexshift.sec_labeling_inputs import load_contracts, parse_guide


def test_contracts_are_loaded_exactly_and_without_the_title_group(tmp_path: Path) -> None:
    contracts = load_contracts(write_inputs(tmp_path))
    assert [(item.contract_id, item.text) for item in contracts] == list(TEXTS.items())
    assert contracts[0].text_sha256 == normalized_sha256(TEXTS["T01"])
    assert "SECRETGROUP" not in repr(contracts)
    assert "secret-file" not in repr(contracts)


def test_filing_header_lines_are_ignored_by_the_hash_but_kept_in_the_text(
    tmp_path: Path,
) -> None:
    root = write_inputs(tmp_path)
    text = "<TYPE>EX-10.1\n<SEQUENCE>2\n" + TEXTS["T01"]
    with zipfile.ZipFile(root / "text" / "text_part_000.zip", "w") as archive:
        archive.writestr("secret-file-T01.txt", "\ufeff" + text)
    assert load_contracts(root)[0].text == text


def test_text_that_is_not_utf8_is_read_as_the_download_script_did(tmp_path: Path) -> None:
    root = write_inputs(tmp_path, {"T01": "Caf\u00e9 \u201cdeal\u201d"})
    with zipfile.ZipFile(root / "text" / "text_part_000.zip", "w") as archive:
        archive.writestr("secret-file-T01.txt", "Caf\u00e9 \u201cdeal\u201d".encode("cp1252"))
    assert load_contracts(root)[0].text == "Caf\u00e9 \u201cdeal\u201d"


def test_changed_text_stops_without_showing_it(tmp_path: Path) -> None:
    root = write_inputs(tmp_path)
    with zipfile.ZipFile(root / "text" / "text_part_001.zip", "w") as archive:
        archive.writestr("secret-file-T02.txt", "KITE LOAN changed")
    with pytest.raises(ValueError, match="T02.*text_sha256") as error:
        load_contracts(root)
    assert "KITE" not in str(error.value)


def test_missing_files_and_bad_ids_stop(tmp_path: Path) -> None:
    root = write_inputs(tmp_path / "a")
    with zipfile.ZipFile(root / "text" / "text_part_001.zip", "w") as archive:
        archive.writestr("other.txt", "x")
    with pytest.raises(ValueError, match="T02.*not in"):
        load_contracts(root)
    for number, bad in enumerate(("../T1", "")):
        with pytest.raises(ValueError, match="contract_id"):
            load_contracts(write_inputs(tmp_path / f"b{number}", {bad: "x"}))
    root = write_inputs(tmp_path / "c")
    table = root / "frame" / "practice_20.csv"
    table.write_text(table.read_text("utf-8-sig").replace("T02,", "T01,"), encoding="utf-8")
    with pytest.raises(ValueError, match="more than once"):
        load_contracts(root)


def test_guide_gives_the_reasons_questions_and_short_rules() -> None:
    guide = parse_guide(GUIDE)
    assert guide.unusable_reasons == ("not a contract", "a blank <form>")
    assert guide.cannot_tell_reasons == ("pages missing", "text redacted")
    assert [clause.key for clause in guide.clauses] == [
        "governing_law", "color_choice", "snack_rule", "non_compete", "anti_moving"]
    first = guide.clauses[0]
    assert first.name == "Governing law"
    assert first.question == "Is there a governing law clause?"
    assert first.present == ('"Yes 1"', "*Another* yes")
    assert first.absent == ('"No 1"',)
    assert first.note == "Note 1."
    assert "Read it all." in guide.how_to_work
    assert "Undecided" not in repr(guide)
    assert len(guide.sha256) == 64


@pytest.mark.parametrize(("old", "new"), [
    ("### 4.5 Anti-moving", "### 4.5 Governing law"),
    ("### 4.5 Anti-moving", "Anti-moving"),
    ("> Is there a snack rule clause?", ""),
    ("| Present | Absent |", "| Absent | Present |"),
    ("**Reasons for", "**Causes for"),
    ("- not a contract\n- a blank <form>\n", ""),
    ("## 7. How to work", "## 9. How to work"),
])
def test_a_guide_that_cannot_be_read_with_certainty_stops(old: str, new: str) -> None:
    assert old in GUIDE
    with pytest.raises(ValueError, match="guide"):
        parse_guide(GUIDE.replace(old, new))
