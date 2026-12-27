from pathlib import Path

import pytest
from cuad_leakage_synthetic import contract

from lexshift.cuad_leakage_issuers import (
    IssuerQuestion,
    group_issuers,
    issuer_key,
    issuer_questions,
    read_decisions,
    write_questions,
)


def _name(issuer: str, number: int = 1) -> str:
    return f"{issuer}_2020010{number}_10-K_EX-10.{number}_123_EX-10.{number}_Supply Agreement.pdf"


def _reasons(*issuers: str, texts: dict[int, str] | None = None) -> list[tuple[str, ...]]:
    contracts = [
        contract(_name(issuer), (texts or {}).get(index, ""))
        for index, issuer in enumerate(issuers)
    ]
    return [(q.name_a, q.name_b, q.reason) for q in issuer_questions(contracts)]


@pytest.mark.parametrize(
    "name", ["Orchard Tools, Inc.", "ORCHARDTOOLSINC", "OrchardToolsCorp", "Orchard Tools Co Ltd"]
)
def test_case_punctuation_and_common_endings_do_not_matter(name: str) -> None:
    assert issuer_key(name) in {"orchardtools", "orchardtoolsco"}


def test_an_ending_is_never_the_whole_name() -> None:
    assert issuer_key("Inc") == "inc"
    assert issuer_key("ABInc") == "abinc"


def test_equal_names_need_no_question() -> None:
    assert _reasons("OrchardToolsInc", "ORCHARD TOOLS CORP") == []


@pytest.mark.parametrize(
    ("first", "second", "reason"),
    [
        ("OrchardToolsInc", "OrchardToolsCo", "same after removing a weaker ending"),
        ("OrchardInc", "OrchardHoldingsInc", "same after removing a weaker ending"),
        ("OrchardToo", "OrchardToolsMakersInc", "one name starts with the other"),
        ("OrchardTolsInc", "OrchardToolsInc", "similar spelling"),
        ("OrchardFinanceInc", "OrchardMediaInc", "same first 6 or more letters"),
    ],
)
def test_possible_matches_are_questions(first: str, second: str, reason: str) -> None:
    assert _reasons(first, second) == [(first, second, reason)]


def test_unlike_names_are_not_questions() -> None:
    assert _reasons("OrchardToolsInc", "RiverbendMediaInc") == []


def test_a_stated_former_name_is_a_question() -> None:
    texts = {1: 'Riverbend Media, Inc. (formerly known as "Orchard Tools, Inc."), a company'}
    assert _reasons("OrchardToolsInc", "RiverbendMediaInc", texts=texts) == [
        ("OrchardToolsInc", "RiverbendMediaInc", "a text states a former or other name")
    ]
    assert _reasons("OrchardToolsInc", texts={0: "formerly known as Orchard Tools"}) == []


def test_irregular_filenames_are_questions() -> None:
    questions = issuer_questions([contract("Zeta Inc.SUPPLY AGREEMENT.pdf")])
    assert [(q.kind, q.name_a, q.reason) for q in questions] == [
        ("name", "Zeta Inc.SUPPLY AGREEMENT", "irregular filename")
    ]


def test_questions_do_not_depend_on_input_order() -> None:
    contracts = [contract(_name(name)) for name in ("OrchardToo", "OrchardTools", "RiverInc")]
    assert issuer_questions(contracts) == issuer_questions(contracts[::-1])


def _decide(questions: list[IssuerQuestion], path: Path, *answers: str) -> dict[str, str]:
    write_questions(questions, path)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0].endswith(",decision,note")
    path.write_text(
        "\n".join(
            [lines[0], *(f"{line[:-1]}{answer}," for line, answer in
                         zip(lines[1:], answers, strict=True))]
        ),
        encoding="utf-8",
    )
    return read_decisions(questions, path)


def test_groups_follow_the_decisions(tmp_path: Path) -> None:
    names = [_name("OrchardToolsInc"), _name("ORCHARDTOOLSCORP", 2), _name("OrchardTolsInc"),
             "Orchard Tools Inc.SUPPLY AGREEMENT.pdf"]
    contracts = [contract(name) for name in names]
    questions = issuer_questions(contracts)
    pair = [q for q in questions if q.kind == "pair" and q.reason == "similar spelling"]
    assert len(pair) == 1

    answers = [
        "same" if q in pair else "Orchard Tools Inc" if q.kind == "name" else "different"
        for q in questions
    ]
    groups = group_issuers(contracts, questions, _decide(questions, tmp_path / "a.csv", *answers))
    assert len(set(groups.values())) == 1

    answers = ["ok" if q.kind == "name" else "different" for q in questions]
    groups = group_issuers(contracts, questions, _decide(questions, tmp_path / "b.csv", *answers))
    assert groups[names[0]] == groups[names[1]]
    assert len(set(groups.values())) == 3


def test_undecided_or_outdated_answers_are_rejected(tmp_path: Path) -> None:
    questions = issuer_questions([contract(_name("OrchardTolsInc")),
                                  contract(_name("OrchardToolsInc"))])
    with pytest.raises(ValueError, match="undecided"):
        _decide(questions, tmp_path / "blank.csv", "")
    with pytest.raises(ValueError, match="same, different"):
        _decide(questions, tmp_path / "bad.csv", "maybe")
    _decide(questions, tmp_path / "good.csv", "same")
    with pytest.raises(ValueError, match="do not match"):
        read_decisions([], tmp_path / "good.csv")


def test_answers_are_never_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "questions.csv"
    write_questions([], path)
    with pytest.raises(FileExistsError):
        write_questions([], path)
