"""Group contracts by issuer from their filenames, asking about uncertain names."""

from __future__ import annotations

import csv
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from lexshift.cuad_leakage_sources import Contract

# Removing these endings is safe enough to group names automatically.
_COMMON_ENDINGS = (
    "incorporated", "corporation", "company", "limited", "corp", "inc", "llc", "llp",
    "ltd", "plc",
)
# These also end ordinary words or separate real companies, so they only raise questions.
_WEAKER_ENDINGS = (
    "international", "holdings", "holding", "trust", "group", "co", "lp", "sa", "nv", "ag",
)
_SIMILAR_SPELLING = 0.85
_SHARED_START = 6
_OTHER_NAME = re.compile(
    r"(?:formerly(?:\s+known\s+as)?|f/k/a|n/k/a|now\s+known\s+as|also\s+known\s+as|a/k/a"
    r"|d/b/a|doing\s+business\s+as)\b(.{3,100})",
    re.IGNORECASE | re.DOTALL,
)
_FIELDS = (
    "question", "kind", "reason", "name_a", "name_b", "contracts_a", "contracts_b",
    "decision", "note",
)


@dataclass(frozen=True)
class IssuerQuestion:
    """One uncertain name pair, or one irregular filename (``kind`` is ``name``)."""

    kind: str
    reason: str
    name_a: str
    name_b: str
    contracts_a: tuple[str, ...]
    contracts_b: tuple[str, ...]

    @property
    def question_id(self) -> str:
        parts = (self.name_a, self.name_b) if self.kind == "pair" else self.contracts_a
        return " | ".join((self.kind, *parts))


def _strip_endings(key: str, endings: tuple[str, ...]) -> str:
    changed = True
    while changed:
        changed = False
        for ending in endings:
            if key.endswith(ending) and len(key) - len(ending) >= 3:
                key = key.removesuffix(ending)
                changed = True
    return key


def issuer_key(name: str) -> str:
    """Return a name without case, punctuation, or common company endings."""
    return _strip_endings(re.sub(r"[\W_]+", "", name.casefold()), _COMMON_ENDINGS)


def _loose_key(key: str) -> str:
    return _strip_endings(key, _COMMON_ENDINGS + _WEAKER_ENDINGS)


def _stated_other_names(text: str) -> list[str]:
    return [
        re.sub(r"[\W_]+", "", match[1].casefold()) for match in _OTHER_NAME.finditer(text)
    ]


def _name_reason(first: str, second: str) -> str | None:
    if _loose_key(first) == _loose_key(second):
        return "same after removing a weaker ending"
    shared = len(os.path.commonprefix((first, second)))
    if shared >= _SHARED_START and shared == min(len(first), len(second)):
        return "one name starts with the other"
    matcher = SequenceMatcher(None, first, second, autojunk=False)
    # The first two are fast upper bounds of the ratio, so they only skip clear misses.
    if (
        matcher.real_quick_ratio() >= _SIMILAR_SPELLING
        and matcher.quick_ratio() >= _SIMILAR_SPELLING
        and matcher.ratio() >= _SIMILAR_SPELLING
    ):
        return "similar spelling"
    if shared >= _SHARED_START:
        return "same first 6 or more letters"
    return None


def issuer_questions(contracts: Sequence[Contract]) -> list[IssuerQuestion]:
    """List every name that cannot be grouped with confidence."""
    members: dict[str, list[Contract]] = {}
    irregular: list[IssuerQuestion] = []
    for item in sorted(contracts, key=lambda value: value.contract_id):
        members.setdefault(issuer_key(item.filename.issuer), []).append(item)
        if not item.filename.regular:
            irregular.append(IssuerQuestion(
                "name", "irregular filename", item.filename.issuer, "",
                (item.contract_id,), (),
            ))
    stated = {
        key: [name for item in items for name in _stated_other_names(item.text)]
        for key, items in members.items()
    }

    def states(first: str, second: str) -> bool:
        return len(second) >= 5 and any(name.startswith(second) for name in stated[first])

    pairs: list[IssuerQuestion] = []
    keys = sorted(members)
    for index, first in enumerate(keys):
        for second in keys[index + 1:]:
            reason = _name_reason(first, second)
            if reason is None and (states(first, second) or states(second, first)):
                reason = "a text states a former or other name"
            if reason is None:
                continue
            pairs.append(IssuerQuestion(
                "pair", reason,
                members[first][0].filename.issuer, members[second][0].filename.issuer,
                tuple(item.contract_id for item in members[first]),
                tuple(item.contract_id for item in members[second]),
            ))
    return irregular + pairs


def write_questions(questions: Sequence[IssuerQuestion], path: Path) -> None:
    """Write the questions with blank decisions, never replacing an existing file."""
    with path.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(_FIELDS)
        for item in questions:
            writer.writerow([
                item.question_id, item.kind, item.reason, item.name_a, item.name_b,
                "; ".join(item.contracts_a), "; ".join(item.contracts_b), "", "",
            ])


def read_decisions(questions: Sequence[IssuerQuestion], path: Path) -> dict[str, str]:
    """Read one decision for each question.

    A pair is ``same`` or ``different``. An irregular filename is ``ok`` when the issuer
    shown is right; otherwise the decision is the correct issuer name.
    """
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if [row["question"] for row in rows] != [item.question_id for item in questions]:
        raise ValueError("The decisions do not match the current issuer questions.")
    decisions: dict[str, str] = {}
    for item, row in zip(questions, rows, strict=True):
        decision = (row["decision"] or "").strip()
        if not decision:
            raise ValueError(f"Issuer question is undecided: {item.question_id}")
        if item.kind == "pair" and decision.casefold() not in {"same", "different"}:
            raise ValueError(f"Decision must be same, different: {item.question_id}")
        decisions[item.question_id] = decision
    return decisions


def group_issuers(
    contracts: Sequence[Contract],
    questions: Sequence[IssuerQuestion],
    decisions: Mapping[str, str],
) -> dict[str, str]:
    """Return an issuer group for each contract, using the owner's decisions."""
    names = {item.contract_id: item.filename.issuer for item in contracts}
    parents: dict[str, str] = {}

    def find(key: str) -> str:
        while parents.setdefault(key, key) != key:
            key = parents[key]
        return key

    for item in questions:
        decision = decisions[item.question_id]
        if item.kind == "name" and decision.casefold() != "ok":
            names[item.contracts_a[0]] = decision
        elif item.kind == "pair" and decision.casefold() == "same":
            first, second = sorted((find(issuer_key(item.name_a)), find(issuer_key(item.name_b))))
            parents[second] = first
    return {name: find(issuer_key(issuer)) for name, issuer in names.items()}
