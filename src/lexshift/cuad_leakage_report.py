"""Turn labels into the CUAD leakage pilot's counts, split results, and decision.

The rules are in ``docs/cuad_leakage_rules.md``. Reports contain totals only, never
contract names or text.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from functools import lru_cache
from math import comb
from typing import Any

import numpy as np

from lexshift.cuad_leakage_pairs import SECOND_LABELS, LabelItem, Pair

RANDOM_SPLITS = 10_000
TEST_CONTRACTS = 102
LEAKAGE_LABELS = ("duplicate", "same_exhibit", "same_agreement")
REPORTED_TYPES = (*LEAKAGE_LABELS, "template")
GO_SHARE = Fraction(10, 100)
HOLD_SHARE = Fraction(5, 100)
GO_GROUPS = 20
MOST_RELATED_MISSED_PAIRS = 2
MOST_DIFFERENT_REPEATS = 2


class Decision(StrEnum):
    GO = "go"
    HOLD = "hold"
    NO_GO = "no-go"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class SplitShares:
    """Results over random splits. Shares are of the test contracts."""

    median: float
    low: float
    high: float
    mean: float
    across_median: float
    across_low: float
    across_high: float


def split_counts(pairs: Collection[Pair], sides: Sequence[str]) -> tuple[int, int]:
    """Count test contracts with a direct relative in training, and all contracts across."""
    crossing = [pair for pair in pairs if sides[pair[0]] != sides[pair[1]]]
    contracts = {index for pair in crossing for index in pair}
    return sum(sides[index] == "test" for index in contracts), len(contracts)


@lru_cache(maxsize=2)
def _random_tests(contracts: int, splits: int) -> np.ndarray:
    """Mark the test contracts of each split, using seeds 0, 1, 2, and so on."""
    marks = np.zeros((splits, contracts), dtype=bool)
    for seed in range(splits):
        marks[seed, random.Random(seed).sample(range(contracts), TEST_CONTRACTS)] = True
    marks.flags.writeable = False
    return marks


def random_split_shares(
    pairs: Collection[Pair], contracts: int, *, splits: int = RANDOM_SPLITS
) -> SplitShares:
    """Summarize the same random splits for any set of pairs."""
    in_test = _random_tests(contracts, splits)
    found = np.zeros_like(in_test)
    for first, second in pairs:
        crossing = in_test[:, first] != in_test[:, second]
        found[:, first] |= crossing
        found[:, second] |= crossing
    tests, across = (found & in_test).sum(axis=1), found.sum(axis=1)
    shares = tests / TEST_CONTRACTS
    return SplitShares(
        *(float(value) for value in np.percentile(shares, (50, 2.5, 97.5))),
        float(shares.mean()),
        *(float(value) for value in np.percentile(across, (50, 2.5, 97.5))),
    )


def expected_test_share(pairs: Iterable[Pair], contracts: int, test: int) -> Fraction:
    """Return the exact mean share of test contracts with a direct relative in training."""
    relatives: dict[int, set[int]] = {}
    for first, second in pairs:
        relatives.setdefault(first, set()).add(second)
        relatives.setdefault(second, set()).add(first)
    others = comb(contracts - 1, test - 1)
    total = sum(
        (1 - Fraction(comb(contracts - 1 - len(found), test - 1 - len(found)), others)
         if len(found) < test else Fraction(1))
        for found in relatives.values()
    )
    return Fraction(total) / contracts


def decide(share: float, groups: int) -> Decision:
    """Apply the frozen decision table."""
    if share < HOLD_SHARE:
        return Decision.NO_GO
    if share >= GO_SHARE and groups >= GO_GROUPS:
        return Decision.GO
    return Decision.HOLD


def kappa(first: Sequence[str], second: Sequence[str]) -> float | None:
    """Return Cohen's kappa, or None when chance agreement is already complete."""
    size = len(first)
    left, right = Counter(first), Counter(second)
    chance = sum(left[label] * right[label] for label in left) / size**2
    if chance == 1:
        return None
    observed = sum(a == b for a, b in zip(first, second, strict=True)) / size
    return (observed - chance) / (1 - chance)


def _leakage_answer(label: str) -> str:
    return "unsure" if label == "unsure" else "yes" if label in LEAKAGE_LABELS else "no"


def _groups(pairs: Iterable[Pair]) -> list[set[int]]:
    groups: list[set[int]] = []
    for pair in pairs:
        joined = set(pair)
        apart = []
        for group in groups:
            if group & joined:
                joined |= group
            else:
                apart.append(group)
        groups = [*apart, joined]
    return groups


def _summary(pairs: set[Pair], official: Sequence[str], splits: int) -> dict[str, Any]:
    groups = _groups(sorted(pairs))
    shares = random_split_shares(pairs, len(official), splits=splits)
    tests, across = split_counts(pairs, official)
    return {
        "pairs": len(pairs),
        "contracts": len({index for pair in pairs for index in pair}),
        "groups": len(groups),
        "largest_group": max(map(len, groups), default=0),
        "random_splits": {
            "splits": splits,
            "test_share_median": shares.median,
            "test_share_range": [shares.low, shares.high],
            "test_share_mean": shares.mean,
            "test_share_exact_mean": float(
                expected_test_share(pairs, len(official), TEST_CONTRACTS)
            ),
            "contracts_across_median": shares.across_median,
            "contracts_across_range": [shares.across_low, shares.across_high],
        },
        "official": {
            "test_contracts": tests,
            "test_share": tests / TEST_CONTRACTS,
            "contracts_across": across,
        },
    }


def _agreement(first: list[str], second: list[str]) -> dict[str, Any]:
    if not first:
        return {"pairs": 0}
    answers = [[_leakage_answer(label) for label in labels] for labels in (first, second)]
    return {
        "pairs": len(first),
        "agreement": sum(a == b for a, b in zip(first, second, strict=True)) / len(first),
        "kappa": kappa(first, second),
        "leakage_agreement": sum(a == b for a, b in zip(*answers, strict=True)) / len(first),
        "leakage_kappa": kappa(*answers),
    }


def build_report(
    items: Sequence[LabelItem],
    owner: Mapping[str, str],
    second: Mapping[str, str],
    second_ids: Sequence[str],
    candidates: Collection[Pair],
    official: Sequence[str],
    *,
    splits: int = RANDOM_SPLITS,
) -> dict[str, Any]:
    """Build the report. ``official`` gives each contract's side in contract order."""
    if len(official) != 510 or Counter(official)["test"] != TEST_CONTRACTS:
        raise ValueError("The official split must have 510 contracts and 102 in test.")
    waiting = sum(item.item_id not in owner for item in items)
    if waiting:
        raise ValueError(f"The owner still has {waiting} pair(s) to label.")

    originals = [item for item in items if item.repeat_of is None]
    labels = {item.pair: owner[item.item_id] for item in originals}
    by_type = {
        name: {pair for pair, label in labels.items() if label == name}
        for name in REPORTED_TYPES
    }
    related = set().union(*(by_type[name] for name in LEAKAGE_LABELS))
    unsure = {pair for pair, label in labels.items() if label == "unsure"}
    unlabeled = set(candidates) - labels.keys()

    leakage = _summary(related, official, splits)
    decision = decide(leakage["random_splits"]["test_share_median"], leakage["groups"])
    possible = _summary(related | unsure | unlabeled, official, splits)
    upper = decide(possible["random_splits"]["test_share_median"], possible["groups"])

    missed = [item for item in originals if item.source != "candidate"]
    missed_related = sum(owner[item.item_id] in LEAKAGE_LABELS for item in missed)
    repeats = [item for item in items if item.repeat_of is not None]
    different = sum(
        _leakage_answer(owner[item.item_id]) != _leakage_answer(owner[item.repeat_of])
        for item in repeats
        if item.repeat_of is not None
    )
    reasons = []
    if missed_related > MOST_RELATED_MISSED_PAIRS:
        reasons.append(f"{missed_related} of {len(missed)} missed pairs are leakage")
    if different > MOST_DIFFERENT_REPEATS:
        reasons.append(f"{different} of {len(repeats)} repeats got a different answer")
    if upper != decision:
        reasons.append(
            f"counting {len(unsure)} unsure and {len(unlabeled)} unlabeled pairs as related "
            f"changes the decision from {decision} to {upper}"
        )

    both = [name for name in second_ids if name in second]
    return {
        "decision": str(Decision.INCONCLUSIVE if reasons else decision),
        "decision_before_checks": str(decision),
        "inconclusive_reasons": reasons,
        "provisional": len(both) < SECOND_LABELS,
        "leakage": leakage,
        "leakage_if_unsure_are_related": possible,
        "by_type": {
            name: _summary(pairs, official, splits) for name, pairs in by_type.items()
        },
        "labels": dict(sorted(Counter(labels.values()).items())),
        "candidates": len(set(candidates)),
        "unlabeled_candidates": len(unlabeled),
        "missed_pairs": {"labeled": len(missed), "leakage": missed_related},
        "repeats": {"labeled": len(repeats), "different_answer": different},
        "second_labeler": _agreement(
            [owner[name] for name in both], [second[name] for name in both]
        ),
    }
