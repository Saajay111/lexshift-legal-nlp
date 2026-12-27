import hashlib
from datetime import date
from pathlib import Path

import pytest
from cuad_leakage_synthetic import write_release, write_split

from lexshift.cuad_leakage_sources import (
    RULES_SHA256,
    load_contracts,
    load_official_split,
    parse_agreement_date,
    parse_filename,
    private_directory,
    title_key,
)

ROOT = Path(__file__).parents[1]
FIRST = "AlphaInc_20200102_10-K_EX-10.1_1234567_EX-10.1_Supply Agreement.pdf"
SECOND = "BETACORP_03_04_2005-EX-10.2-SERVICES AGREEMENT.PDF"


def test_frozen_rules_have_not_changed() -> None:
    text = (ROOT / "docs" / "cuad_leakage_rules.md").read_text(encoding="utf-8")
    assert hashlib.sha256(text.encode()).hexdigest() == RULES_SHA256


@pytest.mark.parametrize(
    "name",
    ["A_B-1.pdf", "a b 1", "A_B-1.PDF_.pdf", "A_B-1.pdf.pdf "],
)
def test_title_key_ignores_case_punctuation_and_repeated_endings(name: str) -> None:
    assert title_key(name) == "ab1"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (FIRST, ("AlphaInc", "2020-01-02", "EX-10.1", "Supply Agreement", True)),
        (SECOND, ("BETACORP", "2005-03-04", "EX-10.2", "SERVICES AGREEMENT", True)),
        ("Gamma, Inc. - Supply Agreement.pdf", ("Gamma, Inc.", "", "", "Supply Agreement", True)),
        (
            "DeltaInc_20190808_1-A_EX1A-6 MAT CTRCT_11_EX1A-6 MAT CTRCT_Supply Agreement.pdf",
            ("DeltaInc", "2019-08-08", "EX1A-6 MAT CTRCT", "Supply Agreement", False),
        ),
        (
            "EPSILON_04_28_2020-EX-99.SERV AGREE-SERVICES AGREEMENT_AMENDMENT.pdf",
            ("EPSILON", "2020-04-28", "EX-99.SERV AGREE", "SERVICES AGREEMENT_AMENDMENT", False),
        ),
        ("Zeta Inc.SUPPLY AGREEMENT.pdf", ("Zeta Inc.SUPPLY AGREEMENT", "", "", "", False)),
    ],
)
def test_filename_parts(name: str, expected: tuple[object, ...]) -> None:
    parts = parse_filename(name)
    assert (parts.issuer, parts.date, parts.exhibit, parts.title, parts.regular) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("7/11/06", date(2006, 7, 11)),
        ("12/1/1999", date(1999, 12, 1)),
        ("3/4/99", date(1999, 3, 4)),
        ("[]/[]/2005", None),
        ("13/40/05", None),
        ("", None),
    ],
)
def test_agreement_date(value: str, expected: date | None) -> None:
    assert parse_agreement_date(value) == expected


def test_contracts_load_with_checked_text_and_metadata(tmp_path: Path) -> None:
    release, manifest = write_release(tmp_path, {SECOND: "beta text", FIRST: "alpha text"})
    contracts = load_contracts(release, manifest, expected=2)
    assert [item.contract_id for item in contracts] == [FIRST, SECOND]
    assert contracts[0].text == "alpha text"
    assert contracts[0].title == "Supply Agreement"
    assert contracts[0].parties == "A; B"
    assert contracts[0].agreement_date == date(2005, 3, 4)


def test_changed_missing_or_short_text_sets_are_rejected(tmp_path: Path) -> None:
    release, manifest = write_release(tmp_path, {FIRST: "alpha text", SECOND: "beta text"})
    with pytest.raises(ValueError, match="Expected 510"):
        load_contracts(release, manifest)
    path = release / "full_contract_txt" / f"{FIRST.removesuffix('.pdf')}.txt"
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match its recorded SHA-256"):
        load_contracts(release, manifest, expected=2)
    path.unlink()
    with pytest.raises(ValueError, match="found 0 text files"):
        load_contracts(release, manifest, expected=2)


def test_official_split_matches_every_contract_once(tmp_path: Path) -> None:
    path = tmp_path / "data.zip"
    digest = write_split(path, ["alphainc 20200102 10 k ex 10 1 1234567 ex 10 1 supply agreement"],
                         ["BETACORP_03_04_2005-EX-10.2-SERVICES AGREEMENT"])
    ids = [FIRST, SECOND.replace(".PDF", ".PDF_.pdf")]
    assert load_official_split(path, ids, sha256=digest) == {ids[0]: "train", ids[1]: "test"}
    with pytest.raises(ValueError, match="SHA-256"):
        load_official_split(path, ids)
    with pytest.raises(ValueError, match="exactly once"):
        load_official_split(path, [*ids, "Other - Agreement.pdf"], sha256=digest)
    digest = write_split(path, [FIRST], [FIRST, SECOND])
    with pytest.raises(ValueError, match="exactly once"):
        load_official_split(path, [FIRST, SECOND], sha256=digest)


def test_outputs_may_not_go_inside_a_git_repository(tmp_path: Path) -> None:
    assert private_directory(tmp_path / "new" / "out").is_dir()
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(ValueError, match="Git repository"):
        private_directory(tmp_path / "repo" / "out")
    assert not (tmp_path / "repo" / "out").exists()
