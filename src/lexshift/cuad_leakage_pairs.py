"""Find candidate pairs and choose the pairs to label for the CUAD leakage pilot.

The rules are in ``docs/cuad_leakage_rules.md``. A candidate is only a pair worth
reading; nothing here decides that two contracts are related.
"""

from __future__ import annotations

import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import numpy as np
from scipy import sparse

from lexshift.cuad_leakage_sources import Contract

SEED = 20261227
SEQUENCE_WORDS = 8
BOILERPLATE_ISSUERS = 4
SIMILARITY_PERCENT = 20
SIMILARITY_MINIMUM = 50
SENSITIVITY_PERCENTS = (10, SIMILARITY_PERCENT, 40)
SAFETY_NET_PERCENT = 50
NEAR_MISS_PERCENT = 10
REFERENCE_CHARACTERS = 5_000
LABEL_LIMIT = 200
MINIMUM_SAMPLED = 50
NEAR_MISSES = 20
MISSED_PAIRS = 50
REPEATS = 20
SECOND_LABELS = 30

_WORD = re.compile(r"[^\W_]+")
_AMENDS = re.compile(r"\b(?:amend|restat|supplement|renew|extension|addendum)", re.IGNORECASE)
_MONTHS = (
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december",
)
_MONTH = "sept|" + "|".join(f"{name}|{name[:3]}" for name in _MONTHS)
_MONTH_FIRST = re.compile(
    rf"\b({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})\b", re.IGNORECASE
)
_DAY_FIRST = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?({_MONTH})\.?\s*,?\s+(\d{{4}})\b",
    re.IGNORECASE,
)
_NUMERIC = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b")

Pair = tuple[int, int]


class Rule(StrEnum):
    IDENTICAL = "identical"
    ISSUER = "issuer"
    EXHIBIT = "exhibit"
    REFERENCE = "reference"
    SIMILARITY = "similarity"
    SAFETY_NET = "safety_net"


_ALWAYS_LABELED = frozenset({Rule.IDENTICAL, Rule.ISSUER, Rule.EXHIBIT, Rule.REFERENCE})


@dataclass(frozen=True)
class SequenceScores:
    """Counts of different 8-word sequences, per contract and per pair."""

    total: np.ndarray
    distinctive: np.ndarray
    shared_total: np.ndarray
    shared_distinctive: np.ndarray

    def distinctive_share(self, first: int, second: int) -> float:
        smaller = min(self.distinctive[first], self.distinctive[second])
        return float(self.shared_distinctive[first, second] / smaller) if smaller else 0.0

    def total_share(self, first: int, second: int) -> float:
        smaller = min(self.total[first], self.total[second])
        return float(self.shared_total[first, second] / smaller) if smaller else 0.0


@dataclass(frozen=True)
class Candidates:
    contract_ids: tuple[str, ...]
    scores: SequenceScores
    rules: dict[Pair, tuple[Rule, ...]]


@dataclass(frozen=True)
class LabelItem:
    """One page to label. ``rules`` and ``source`` are never shown to a labeler."""

    item_id: str
    left: int
    right: int
    source: str
    rules: tuple[Rule, ...]
    repeat_of: str | None = None

    @property
    def pair(self) -> Pair:
        return (min(self.left, self.right), max(self.left, self.right))


def at_least_percent(shared, percent: int, size):
    """Compare in whole numbers, so rounding never moves a value on the threshold."""
    return shared * 100 >= percent * size


def split_words(text: str) -> list[str]:
    """Return letters-and-digits words without case."""
    return [match[0].casefold() for match in _WORD.finditer(text)]


def _sequence_matrix(texts: Sequence[str]) -> sparse.csr_matrix:
    """Return a contract-by-sequence matrix of ones.

    Sequence numbers are exact, not hashed: pairs of words are numbered first, then
    pairs of pairs, and so on up to eight words.
    """
    vocabulary: dict[str, int] = {}
    ids = [
        np.array([vocabulary.setdefault(word, len(vocabulary)) for word in split_words(text)],
                 dtype=np.int64)
        for text in texts
    ]
    width = 1
    while width < SEQUENCE_WORDS:
        scale = max((int(item.max()) for item in ids if len(item)), default=0) + 1
        joined = [
            item[:-width] * scale + item[width:] if len(item) > width else item[:0]
            for item in ids
        ]
        lengths = [len(item) for item in joined]
        _, numbers = np.unique(np.concatenate(joined), return_inverse=True)
        ids = np.split(numbers.astype(np.int64), np.cumsum(lengths)[:-1])
        width *= 2
    distinct = [np.unique(item) for item in ids]
    columns = np.concatenate(distinct)
    rows = np.repeat(np.arange(len(texts)), [len(item) for item in distinct])
    width = int(columns.max()) + 1 if len(columns) else 0
    return sparse.csr_matrix(
        (np.ones(len(columns), dtype=np.int64), (rows, columns)), shape=(len(texts), width)
    )


def compare_sequences(texts: Sequence[str], groups: Sequence[str]) -> SequenceScores:
    """Count shared sequences for every pair, with and without boilerplate."""
    matrix = _sequence_matrix(texts)
    numbers = {group: index for index, group in enumerate(sorted(set(groups)))}
    membership = sparse.csr_matrix(
        (np.ones(len(groups), dtype=np.int64),
         ([numbers[group] for group in groups], range(len(groups)))),
        shape=(len(numbers), len(groups)),
    )
    issuers_per_sequence = (membership @ matrix).getnnz(axis=0)
    distinctive = matrix[:, np.flatnonzero(issuers_per_sequence < BOILERPLATE_ISSUERS)]
    return SequenceScores(
        total=matrix.getnnz(axis=1),
        distinctive=distinctive.getnnz(axis=1),
        shared_total=(matrix @ matrix.T).toarray(),
        shared_distinctive=(distinctive @ distinctive.T).toarray(),
    )


def _dates(text: str) -> set[date]:
    found: set[date] = set()

    def add(year: str, month: int, day: str) -> None:
        number = int(year)
        if number < 100:
            number += 2000 if number < 50 else 1900
        try:
            found.add(date(number, month, int(day)))
        except ValueError:
            pass

    def month_number(name: str) -> int:
        return next(i for i, full in enumerate(_MONTHS, 1) if full[:3] == name[:3].casefold())

    for match in _MONTH_FIRST.finditer(text):
        add(match[3], month_number(match[1]), match[2])
    for match in _DAY_FIRST.finditer(text):
        add(match[3], month_number(match[2]), match[1])
    for match in _NUMERIC.finditer(text):
        add(match[3], int(match[1]), match[2])
    return found


def _reference_pairs(contracts: Sequence[Contract]) -> set[Pair]:
    by_date: dict[date, list[int]] = {}
    titles = [f" {' '.join(split_words(item.title))} " for item in contracts]
    for index, item in enumerate(contracts):
        if item.agreement_date is not None and titles[index].strip():
            by_date.setdefault(item.agreement_date, []).append(index)
    pairs: set[Pair] = set()
    for index, item in enumerate(contracts):
        opening = item.text[:REFERENCE_CHARACTERS]
        if _AMENDS.search(opening) is None:
            continue
        opening_words = f" {' '.join(split_words(opening))} "
        for value in _dates(opening):
            for other in by_date.get(value, ()):
                if other != index and titles[other] in opening_words:
                    pairs.add((min(index, other), max(index, other)))
    return pairs


def _exhibit_pairs(contracts: Sequence[Contract]) -> set[Pair]:
    places: dict[tuple[str, ...], list[int]] = {}
    for index, item in enumerate(contracts):
        name = item.filename
        issuer = " ".join(split_words(name.issuer))
        if name.date and name.exhibit:
            places.setdefault(("exhibit", issuer, name.date, name.exhibit), []).append(index)
        part = re.fullmatch(r"(.*\D)(\d{1,2})", name.title)
        if part is not None:
            base = " ".join(split_words(part[1]))
            places.setdefault(("part", issuer, base), []).append(index)
    return _pairs_within(places.values())


def _pairs_within(groups) -> set[Pair]:
    return {
        (first, second)
        for members in groups
        for position, first in enumerate(members)
        for second in members[position + 1:]
    }


def _indexes_by(values: Sequence[str]) -> list[list[int]]:
    places: dict[str, list[int]] = {}
    for index, value in enumerate(values):
        places.setdefault(value, []).append(index)
    return list(places.values())


def _marked_pairs(mask: np.ndarray) -> list[Pair]:
    rows, columns = np.nonzero(np.triu(mask, 1))
    return list(zip(rows.tolist(), columns.tolist(), strict=True))


def similar_pairs(scores: SequenceScores, percent: int) -> list[Pair]:
    """Return pairs that pass the similarity rule at a given percentage."""
    smaller = np.minimum.outer(scores.distinctive, scores.distinctive)
    return _marked_pairs(
        (scores.shared_distinctive >= SIMILARITY_MINIMUM)
        & at_least_percent(scores.shared_distinctive, percent, smaller)
    )


def find_candidates(
    contracts: Sequence[Contract], issuer_groups: Mapping[str, str]
) -> Candidates:
    """Apply the six candidate rules to contracts sorted in any fixed order."""
    groups = [issuer_groups[item.contract_id] for item in contracts]
    scores = compare_sequences([item.text for item in contracts], groups)
    smaller_total = np.minimum.outer(scores.total, scores.total)
    alike = (smaller_total > 0) & at_least_percent(
        scores.shared_total, SAFETY_NET_PERCENT, smaller_total
    )

    found = {
        Rule.IDENTICAL: _pairs_within(
            _indexes_by([" ".join(item.text.casefold().split()) for item in contracts])
        ),
        Rule.ISSUER: _pairs_within(_indexes_by(groups)),
        Rule.EXHIBIT: _exhibit_pairs(contracts),
        Rule.REFERENCE: _reference_pairs(contracts),
        Rule.SIMILARITY: set(similar_pairs(scores, SIMILARITY_PERCENT)),
        Rule.SAFETY_NET: set(_marked_pairs(alike)),
    }
    return Candidates(
        contract_ids=tuple(item.contract_id for item in contracts),
        scores=scores,
        rules={
            pair: tuple(rule for rule in Rule if pair in found[rule])
            for pair in sorted(set().union(*found.values()))
        },
    )


def _most_similar(found: Candidates, index: int, excluded: set[Pair]) -> Pair | None:
    """Return the closest pair that is not a candidate; ties use the lower position."""
    best: tuple[float, int, int] | None = None
    for other in range(len(found.contract_ids)):
        pair = (min(index, other), max(index, other))
        if other == index or pair in found.rules:
            continue
        score = (
            found.scores.distinctive_share(*pair),
            int(found.scores.shared_distinctive[pair]),
            -other,
        )
        if best is None or score > best:
            best = score
    if best is None:
        return None
    pair = (min(index, -best[2]), max(index, -best[2]))
    return None if pair in excluded else pair


def choose_items(found: Candidates) -> list[LabelItem]:
    """Choose candidates, missed-pair checks, and repeats, in random order."""
    chooser = random.Random(SEED)
    chosen = sorted(found.rules)
    if len(chosen) > LABEL_LIMIT:
        always = [pair for pair in chosen if _ALWAYS_LABELED & set(found.rules[pair])]
        others = [pair for pair in chosen if not _ALWAYS_LABELED & set(found.rules[pair])]
        wanted = max(MINIMUM_SAMPLED, LABEL_LIMIT - len(always))
        chosen = always + chooser.sample(others, min(wanted, len(others)))

    scores = found.scores
    smaller = np.minimum.outer(scores.distinctive, scores.distinctive)
    near = (
        at_least_percent(scores.shared_distinctive, NEAR_MISS_PERCENT, smaller)
        & ~at_least_percent(scores.shared_distinctive, SIMILARITY_PERCENT, smaller)
    )
    near_pairs = [pair for pair in _marked_pairs(near) if pair not in found.rules]
    near_pairs = chooser.sample(near_pairs, min(NEAR_MISSES, len(near_pairs)))
    used = set(near_pairs)
    closest: list[Pair] = []
    for index in chooser.sample(range(len(found.contract_ids)), len(found.contract_ids)):
        if len(near_pairs) + len(closest) == MISSED_PAIRS:
            break
        pair = _most_similar(found, index, used)
        if pair is not None:
            used.add(pair)
            closest.append(pair)

    entries = [
        (pair, source)
        for source, pairs in (
            ("candidate", chosen), ("near_miss", near_pairs), ("most_similar", closest)
        )
        for pair in pairs
    ]
    # Each page is (left, right, source, position of the pair it repeats).
    pages: list[tuple[int, int, str, int | None]] = []
    for first, second in (pair for pair, _ in entries):
        left, right = chooser.sample((first, second), 2)
        pages.append((left, right, entries[len(pages)][1], None))
    for position in chooser.sample(range(len(pages)), min(REPEATS, len(pages))):
        left, right, source, _ = pages[position]
        pages.append((right, left, source, position))
    order = chooser.sample(range(len(pages)), len(pages))
    # A pair's first showing is the original, whichever copy the shuffle put first.
    item_ids = {page: f"{number:03}" for number, page in enumerate(order, 1)}
    first_shown = {
        original: min(item_ids[original], item_ids[page])
        for page, (_, _, _, original) in enumerate(pages)
        if original is not None
    }
    items: list[LabelItem] = []
    for page in order:
        left, right, source, original = pages[page]
        first = first_shown.get(page if original is None else original, item_ids[page])
        items.append(LabelItem(
            item_id=item_ids[page],
            left=left,
            right=right,
            source=source,
            rules=found.rules.get((min(left, right), max(left, right)), ()),
            repeat_of=first if first != item_ids[page] else None,
        ))
    return items


def choose_second_labels(items: Sequence[LabelItem]) -> list[LabelItem]:
    """Draw the second labeler's pairs in turn from each rule and the missed pairs."""
    chooser = random.Random(SEED)
    originals = [item for item in items if item.repeat_of is None]
    strata = [[item for item in originals if rule in item.rules] for rule in Rule]
    strata.append([item for item in originals if item.source != "candidate"])
    waiting = [chooser.sample(members, len(members)) for members in strata]
    chosen: dict[str, LabelItem] = {}
    while len(chosen) < SECOND_LABELS and any(waiting):
        for members in waiting:
            while members and members[-1].item_id in chosen:
                members.pop()
            if members and len(chosen) < SECOND_LABELS:
                item = members.pop()
                chosen[item.item_id] = item
    return chooser.sample(list(chosen.values()), len(chosen))
