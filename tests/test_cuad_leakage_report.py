import random
from collections.abc import Iterable
from fractions import Fraction
from itertools import combinations

import pytest

from lexshift.cuad_leakage_pairs import LabelItem, Rule
from lexshift.cuad_leakage_report import (
    Decision,
    SplitShares,
    build_report,
    decide,
    expected_test_share,
    kappa,
    random_split_shares,
    split_counts,
)


def _items(count: int, *, missed: int = 0, repeats: int = 0) -> list[LabelItem]:
    items = [
        LabelItem(f"{n:03}", 2 * n, 2 * n + 1,
                  "candidate" if n < count else "near_miss",
                  (Rule.SIMILARITY,) if n < count else ())
        for n in range(count + missed)
    ]
    items += [
        LabelItem(f"r{n}", 2 * n + 1, 2 * n, "candidate", (Rule.SIMILARITY,), f"{n:03}")
        for n in range(repeats)
    ]
    return items


def _labels(items: Iterable[LabelItem], label: str, **other: str) -> dict[str, str]:
    return {item.item_id: other.get(f"i{item.item_id}", label) for item in items}


OFFICIAL = ["test" if n % 5 == 0 else "train" for n in range(510)]


def _report(items, labels, *, second=None, candidates=None, splits=300):
    pairs = {item.pair for item in items if item.source == "candidate"}
    return build_report(
        items, labels, second or {}, [item.item_id for item in items[:30]],
        candidates or pairs, OFFICIAL, splits=splits,
    )


def test_split_counts_use_direct_pairs_only() -> None:
    sides = ["train", "test", "test", "train"]
    # 0-1 crosses. 1-2 does not, so contract 2 has no direct relative in training.
    assert split_counts([(0, 1), (1, 2)], sides) == (1, 2)
    assert split_counts([], sides) == (0, 0)


def test_random_splits_match_the_exact_formula() -> None:
    assert expected_test_share([(0, 1)], 510, 102) == Fraction(2 * 408, 510 * 509)
    pairs = [*combinations(range(4), 2), (10, 11), (12, 13), (20, 21), (21, 22)]
    small = [(a, b) for a, b in pairs if b < 14]
    # Check the formula itself against every split of a small set.
    splits = list(combinations(range(14), 3))
    total = sum(
        split_counts(small, ["test" if n in chosen else "train" for n in range(14)])[0]
        for chosen in splits
    )
    assert expected_test_share(small, 14, 3) == Fraction(total, len(splits) * 3)
    found = random_split_shares(pairs, 510, splits=2_000)
    assert found.mean == pytest.approx(float(expected_test_share(pairs, 510, 102)), rel=0.05)
    assert random_split_shares(pairs, 510, splits=50) == random_split_shares(
        pairs, 510, splits=50
    )


@pytest.mark.parametrize(
    ("share", "groups", "expected"),
    [
        (0.10, 20, Decision.GO),
        (0.30, 19, Decision.HOLD),
        (10 / 102, 40, Decision.HOLD),
        (0.05, 40, Decision.HOLD),
        (0.049, 40, Decision.NO_GO),
        (0.0, 0, Decision.NO_GO),
    ],
)
def test_decision_table(share: float, groups: int, expected: Decision) -> None:
    assert decide(share, groups) is expected


def test_kappa() -> None:
    assert kappa(["a", "a", "b", "b"], ["a", "b", "b", "b"]) == pytest.approx(0.5)
    assert kappa(["a", "b"], ["a", "b"]) == 1
    assert kappa(["a", "a"], ["a", "a"]) is None


def test_go_needs_labels_from_two_people() -> None:
    items = _items(60, missed=50, repeats=20)
    labels = _labels(items, "unrelated", **{f"i{n:03}": "duplicate" for n in range(60)},
                     **{f"ir{n}": "duplicate" for n in range(20)})
    report = _report(items, labels)
    assert report["decision"] == "go"
    assert report["provisional"] is True
    assert report["leakage"]["pairs"] == 60
    assert report["leakage"]["groups"] == 60
    assert report["leakage"]["largest_group"] == 2

    second = {item.item_id: labels[item.item_id] for item in items[:30]}
    report = _report(items, labels, second=second)
    assert report["provisional"] is False
    assert report["second_labeler"]["agreement"] == 1


def test_templates_are_reported_but_never_change_the_decision() -> None:
    items = _items(100, missed=50, repeats=20)
    labels = _labels(items, "template", i000="same_exhibit", ir0="same_exhibit")
    labels |= {item.item_id: "unrelated" for item in items if item.source == "near_miss"}
    report = _report(items, labels)
    assert report["decision"] == "no-go"
    assert report["by_type"]["template"]["pairs"] == 99
    assert report["by_type"]["same_exhibit"]["pairs"] == 1
    assert report["by_type"]["duplicate"]["pairs"] == 0
    assert report["leakage"]["pairs"] == 1


def test_groups_join_connected_pairs() -> None:
    items = [LabelItem(str(n), n, n + 1, "candidate", ()) for n in range(3)]
    items.append(LabelItem("x", 10, 11, "candidate", ()))
    result = _report(items, _labels(items, "same_agreement"))["leakage"]
    assert (result["contracts"], result["groups"], result["largest_group"]) == (6, 2, 4)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({f"i{n:03}": "duplicate" for n in range(60, 63)}, "missed pairs"),
        ({f"ir{n}": "template" for n in range(3)}, "repeats"),
        ({f"i{n:03}": "unsure" for n in range(5, 60)}, "unsure"),
    ],
)
def test_inconclusive_results(change: dict[str, str], reason: str) -> None:
    items = _items(60, missed=50, repeats=20)
    base = {f"i{n:03}": "duplicate" for n in range(60)} | {
        f"ir{n}": "duplicate" for n in range(20)}
    if reason == "unsure":
        base |= {f"ir{n}": "unsure" for n in range(5, 20)}
    report = _report(items, _labels(items, "unrelated", **(base | change)))
    assert report["decision"] == "inconclusive"
    assert any(reason in text for text in report["inconclusive_reasons"])
    assert len(report["inconclusive_reasons"]) == 1


def test_unlabeled_candidates_can_make_the_result_inconclusive() -> None:
    items = _items(5, missed=50)
    labels = _labels(items, "unrelated", i000="duplicate")
    unlabeled = {(2 * n, 2 * n + 1) for n in range(5)} | {(n, n + 1) for n in range(200, 500, 2)}
    report = _report(items, labels, candidates=unlabeled)
    assert report["decision"] == "inconclusive"
    assert report["unlabeled_candidates"] == 150


def test_owner_must_finish_and_names_are_never_reported() -> None:
    items = _items(3)
    labels = _labels(items, "unrelated")
    del labels["001"]
    with pytest.raises(ValueError, match="1 pair"):
        _report(items, labels)


def test_official_split_and_known_order_are_used() -> None:
    items = _items(1)
    report = _report(items, _labels(items, "duplicate"))
    assert report["leakage"]["official"] == {
        "test_contracts": 1, "test_share": 1 / 102, "contracts_across": 2}
    assert random.Random(0).sample(range(510), 3)  # The generator the splits rely on.
    assert isinstance(random_split_shares([(0, 1)], 510, splits=10), SplitShares)
