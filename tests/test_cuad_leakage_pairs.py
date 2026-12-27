import random

import pytest
from cuad_leakage_synthetic import contract, words

from lexshift.cuad_leakage_pairs import (
    Candidates,
    Rule,
    at_least_percent,
    choose_items,
    choose_second_labels,
    compare_sequences,
    find_candidates,
)


def _name(issuer: str, title: str = "Supply Agreement", exhibit: str = "10.1") -> str:
    return f"{issuer}_20200101_10-K_EX-{exhibit}_123_EX-{exhibit}_{title}.pdf"


def _groups(contracts) -> dict[str, str]:
    return {item.contract_id: item.filename.issuer for item in contracts}


def _rules(contracts, groups=None) -> dict[tuple[int, int], set[Rule]]:
    found = find_candidates(contracts, groups or _groups(contracts))
    return {pair: set(rules) for pair, rules in found.rules.items()}


def _slow_sequences(text: str) -> set[tuple[str, ...]]:
    tokens = text.casefold().split()
    return {tuple(tokens[i : i + 8]) for i in range(len(tokens) - 7)}


def test_sequence_counts_match_a_direct_count() -> None:
    chooser = random.Random(1)
    texts = [" ".join(chooser.choice("abc") for _ in range(chooser.randint(0, 400)))
             for _ in range(12)]
    groups = [str(index // 2) for index in range(12)]
    result = compare_sequences(texts, groups)
    sets = [_slow_sequences(text) for text in texts]
    holders: dict[tuple[str, ...], set[str]] = {}
    for group, sequences in zip(groups, sets, strict=True):
        for sequence in sequences:
            holders.setdefault(sequence, set()).add(group)
    distinctive = [{s for s in sequences if len(holders[s]) < 4} for sequences in sets]
    assert any(distinctive) and distinctive != sets
    for a in range(12):
        assert result.total[a] == len(sets[a])
        assert result.distinctive[a] == len(distinctive[a])
        for b in range(a + 1, 12):
            assert result.shared_total[a, b] == len(sets[a] & sets[b])
            assert result.shared_distinctive[a, b] == len(distinctive[a] & distinctive[b])


def test_case_punctuation_and_spacing_do_not_change_sequences() -> None:
    result = compare_sequences(
        ["One two, three four (five) six_seven eight.", "ONE TWO three\nfour five six seven eight"],
        ["a", "b"],
    )
    assert result.shared_total[0, 1] == 1


def test_a_sequence_is_boilerplate_when_four_issuers_use_it() -> None:
    clause = words("clause", 100)
    names = [_name(issuer) for issuer in ("Ash", "Birch", "Cedar", "Dogwood")]
    contracts = [contract(name, f"{clause} {words(name[:3], 400)}") for name in names]
    three = compare_sequences([c.text for c in contracts[:3]], ["a", "b", "c"])
    assert three.shared_distinctive[0, 1] == 93
    four = compare_sequences([c.text for c in contracts], ["a", "b", "c", "d"])
    assert four.shared_distinctive[0, 1] == 0
    assert four.shared_total[0, 1] == 93
    same_issuer = compare_sequences([c.text for c in contracts], ["a", "b", "c", "c"])
    assert same_issuer.shared_distinctive[0, 1] == 93


@pytest.mark.parametrize(
    ("shared", "own", "found"),
    [
        # Shared text gives (shared - 7) sequences; the shorter contract has 500 or 100.
        (107, 400, True),
        (106, 400, False),
        (57, 50, True),
        (56, 50, False),
    ],
)
def test_similarity_threshold_is_exact(shared: int, own: int, found: bool) -> None:
    contracts = [
        contract(_name("Ash"), f"{words('s', shared)} {words('a', own + 107 - shared)}"
                 if own == 400 else f"{words('s', shared)} {words('a', 107 - shared)}"),
        contract(_name("Birch"), f"{words('s', shared)} {words('b', 900)}"),
    ]
    rules = _rules(contracts).get((0, 1), set())
    assert (Rule.SIMILARITY in rules) is found


def test_a_share_exactly_on_the_threshold_is_not_lost_to_rounding() -> None:
    for smaller in range(250, 3000, 5):
        assert at_least_percent(smaller // 5, 20, smaller)
        assert not at_least_percent(smaller // 5 - 1, 20, smaller)


def test_abbreviated_september_is_read() -> None:
    original = contract(_name("Ash"), "first", title="Supply Agreement", date="9/4/05")
    later = contract(_name("Birch"), "Amends the Supply Agreement of Sept. 4, 2005")
    assert _rules([original, later]) == {(0, 1): {Rule.REFERENCE}}


def test_safety_net_catches_a_template_used_by_four_issuers() -> None:
    contracts = [
        contract(_name(issuer), f"{words('form', 300)} {words(issuer, 100)}")
        for issuer in ("Ash", "Birch", "Cedar", "Dogwood")
    ]
    assert set(map(frozenset, _rules(contracts).values())) == {frozenset({Rule.SAFETY_NET})}


def test_identical_text_ignores_only_case_and_spacing() -> None:
    contracts = [
        contract(_name("Ash"), "Short  text."),
        contract(_name("Birch"), "short\ntext."),
        contract(_name("Cedar"), "short text"),
    ]
    assert _rules(contracts) == {(0, 1): {Rule.IDENTICAL}}


def test_issuer_and_exhibit_rules() -> None:
    contracts = [
        contract(_name("Ash", "Supply Agreement1")),
        contract(_name("Ash", "Supply Agreement2")),
        contract(_name("Ash", "License Agreement", "10.7").replace("2020", "2019")),
        contract(_name("Birch")),
    ]
    for index, item in enumerate(contracts):
        contracts[index] = contract(item.contract_id, words(f"t{index}x", 20))
    assert _rules(contracts) == {
        (0, 1): {Rule.ISSUER, Rule.EXHIBIT},
        (0, 2): {Rule.ISSUER},
        (1, 2): {Rule.ISSUER},
    }
    parts = [
        contract("Ash - Supply Agreement 1.pdf", "one"),
        contract("Ash - Supply Agreement 2.pdf", "two"),
        contract("Ash - Supply Agreement 2009.pdf", "three"),
    ]
    assert Rule.EXHIBIT in _rules(parts)[0, 1]
    assert Rule.EXHIBIT not in _rules(parts)[0, 2]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("This amendment changes the Supply Agreement dated March 4, 2005", True),
        ("This AMENDED form restates the SUPPLY  AGREEMENT of the 4th day of March, 2005", True),
        ("Renewal of the Supply Agreement made 3/4/2005", True),
        ("Renewal of the Supply Agreement made 4 March 2005", True),
        ("Renewal of the Supply Agreement made Mar. 4, 2005", True),
        ("This refers to the Supply Agreement dated March 4, 2005", False),
        ("This amendment changes the Supply Agreement dated March 5, 2005", False),
        ("This amendment changes the License Agreement dated March 4, 2005", False),
        ("x" * 5000 + " This amendment changes the Supply Agreement dated March 4, 2005", False),
    ],
)
def test_reference_rule(text: str, found: bool) -> None:
    original = contract(_name("Ash"), "first", title="SUPPLY AGREEMENT", date="3/4/05")
    later = contract(_name("Birch"), text, title="Amendment No. 1")
    expected = {(0, 1): {Rule.REFERENCE}} if found else {}
    assert _rules([original, later]) == expected
    assert _rules([later, original]) == expected


def _many(count: int) -> Candidates:
    """Contracts in one long chain; neighbours share a varying amount of text."""
    contracts = [
        contract(
            _name(f"Issuer{index:03}"),
            " ".join((
                words(f"n{index}x", 60 + (index * 13) % 160),
                words(f"n{index + 1}x", 60 + ((index + 1) * 13) % 160),
                words(f"own{index}x", 400),
            )),
        )
        for index in range(count)
    ]
    return find_candidates(contracts, _groups(contracts))


def test_all_candidates_are_labeled_when_there_are_few() -> None:
    found = _many(120)
    items = choose_items(found)
    first_time = [item for item in items if item.repeat_of is None]
    candidates = {item.pair for item in first_time if item.source == "candidate"}
    assert 0 < len(found.rules) <= 200
    assert candidates == set(found.rules)

    near = [item.pair for item in first_time if item.source == "near_miss"]
    closest = [item.pair for item in first_time if item.source == "most_similar"]
    assert (len(near), len(closest)) == (20, 30)
    assert len({item.pair for item in first_time}) == len(first_time)
    for pair in near:
        assert pair not in found.rules
        assert 0.10 <= found.scores.distinctive_share(*pair) < 0.20
    assert not set(closest) & set(found.rules)

    repeats = [item for item in items if item.repeat_of is not None]
    by_id = {item.item_id: item for item in items}
    assert len(repeats) == 20
    for item in repeats:
        original = by_id[item.repeat_of]
        assert (item.left, item.right) == (original.right, original.left)
    assert [item.item_id for item in items] == [f"{n:03}" for n in range(1, len(items) + 1)]
    assert choose_items(_many(120)) == items


def test_missed_pairs_are_filled_when_near_misses_are_few() -> None:
    contracts = [contract(_name(f"Issuer{n:03}"), words(f"own{n}x", 50)) for n in range(80)]
    items = choose_items(find_candidates(contracts, _groups(contracts)))
    sources = [item.source for item in items if item.repeat_of is None]
    assert sources == ["most_similar"] * 50


def test_many_candidates_keep_the_first_rules_and_sample_the_rest() -> None:
    names = [_name("Ash", f"Agreement {word}", f"10.{n}") for n, word in
             enumerate(("Red", "Blue", "Green"))]
    contracts = [contract(name, words(name[-9:-4], 30)) for name in names]
    contracts += [
        contract(_name(f"Same{n:03}"), f"{words('form', 200)} {words(f'own{n}x', 20)}")
        for n in range(40)
    ]
    found = find_candidates(contracts, _groups(contracts))
    assert len(found.rules) == 3 + 780
    chosen = [i.pair for i in choose_items(found) if i.source == "candidate" and not i.repeat_of]
    assert len(chosen) == 200
    assert {(0, 1), (0, 2), (1, 2)} <= set(chosen)


def test_second_labels_cover_every_rule() -> None:
    contracts = [
        contract(_name("Ash", "Supply Agreement1"), words("p", 30)),
        contract(_name("Ash", "Supply Agreement2"), words("q", 30)),
    ]
    contracts += [
        contract(_name(f"Issuer{n:03}"), f"{words(f'pair{n // 2}x', 107)} {words(f'o{n}x', 400)}")
        for n in range(120)
    ]
    items = choose_items(find_candidates(contracts, _groups(contracts)))
    second = choose_second_labels(items)
    assert len(second) == len({item.item_id for item in second}) == 30
    assert all(item.repeat_of is None for item in second)
    rules = {rule for item in second for rule in item.rules}
    assert {Rule.ISSUER, Rule.EXHIBIT, Rule.SIMILARITY} <= rules
    assert any(item.source != "candidate" for item in second)
    assert choose_second_labels(items) == second
