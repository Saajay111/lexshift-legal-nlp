"""Load and check the files used by the CUAD leakage pilot.

The rules are in ``docs/cuad_leakage_rules.md``. Contract text stays in memory and in
the private folder; it is never written inside a Git repository.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import zipfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from lexshift.cuad_align import _read_text

RULES_SHA256 = "7f6fa3098879f32482f2114d962a55aae1095f3e1a11bdad3a7e5bcb4476119b"
EXPECTED_CONTRACTS = 510
OFFICIAL_SPLIT_SHA256 = "f8161d18bea4e9c05e78fa6dda61c19c846fb8087ea969c172753bc2f45b999a"
_SPLIT_FILES = {"train": "train_separate_questions.json", "test": "test.json"}

_DATED_FILING = re.compile(
    r"^(?P<issuer>.+?)_(?P<date>\d{8})_[^_]+_(?P<exhibit>EX[^_]+)_\d+_EX[^_]+_(?P<title>.+)$"
)
_DATED_EXHIBIT = re.compile(
    r"^(?P<issuer>.+?)_(?P<date>\d{2}_\d{2}_\d{4})-(?P<exhibit>EX\w*-[^-]+)-(?P<title>.*)$"
)
_NAME_AND_TITLE = re.compile(r"^(?P<issuer>.+?) - (?P<title>.+)$")
_REGULAR_EXHIBIT = re.compile(r"^EX-[\w.()]+$")


@dataclass(frozen=True)
class FilenameParts:
    """What a CUAD filename states. ``date`` is ``YYYY-MM-DD`` or empty."""

    issuer: str
    date: str
    exhibit: str
    title: str
    regular: bool


@dataclass(frozen=True)
class Contract:
    contract_id: str
    text: str
    title: str
    parties: str
    date_text: str
    agreement_date: date | None
    filename: FilenameParts


def title_key(name: str) -> str:
    """Remove case, punctuation, and repeated ``.pdf`` endings from a title."""
    key = re.sub(r"[\W_]+", "", name.casefold())
    while key.endswith("pdf"):
        key = key.removesuffix("pdf")
    return key


def parse_filename(name: str) -> FilenameParts:
    """Read issuer, date, exhibit, and title from a filename without guessing."""
    stem = re.sub(r"\.pdf$", "", name.strip(), flags=re.IGNORECASE)
    if match := _DATED_FILING.match(stem):
        value = match["date"]
        filed = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    elif match := _DATED_EXHIBIT.match(stem):
        month, day, year = match["date"].split("_")
        filed = f"{year}-{month}-{day}"
    elif match := _NAME_AND_TITLE.match(stem):
        return FilenameParts(match["issuer"].strip(), "", "", match["title"].strip(), True)
    else:
        return FilenameParts(stem, "", "", "", False)
    exhibit, title = match["exhibit"].strip(), match["title"].strip()
    regular = bool(title) and _REGULAR_EXHIBIT.match(exhibit) is not None
    return FilenameParts(match["issuer"].strip(), filed, exhibit, title, regular)


def parse_agreement_date(value: str) -> date | None:
    """Parse CUAD's month/day/year answers; incomplete dates give None."""
    match = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\s*", value)
    if match is None:
        return None
    month, day, year = map(int, match.groups())
    if year < 100:
        year += 2000 if year < 50 else 1900
    try:
        return date(year, month, day)
    except ValueError:
        return None


def private_directory(path: str | Path) -> Path:
    """Create an output folder, refusing any place inside a Git repository."""
    folder = Path(path).expanduser().resolve()
    if any((parent / ".git").exists() for parent in (folder, *folder.parents)):
        raise ValueError(f"Private output must not be inside a Git repository: {folder}")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_contracts(
    release: str | Path, manifest: str | Path, *, expected: int = EXPECTED_CONTRACTS
) -> list[Contract]:
    """Load every contract, sorted by ID, after checking it against the manifest."""
    release = Path(release)
    rows = _read_csv(Path(manifest))
    if len(rows) != expected or len({row["contract_id"] for row in rows}) != expected:
        raise ValueError(f"Expected {expected} different contracts, found {len(rows)}.")
    files: dict[str, list[Path]] = {}
    for path in sorted((release / "full_contract_txt").rglob("*.txt")):
        files.setdefault(path.name, []).append(path)
    clauses: dict[str, list[dict[str, str]]] = {}
    for clause in _read_csv(release / "master_clauses.csv"):
        clauses.setdefault(title_key(clause["Filename"]), []).append(clause)

    contracts: list[Contract] = []
    for row in rows:
        name = row["contract_id"]
        paths = files.get(Path(row["selected_text_path"]).name, [])
        if len(paths) != 1:
            raise ValueError(f"Expected one text for {name!r}, found {len(paths)} text files.")
        text = _read_text(paths[0])
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != row["full_text_sha256"]:
            raise ValueError(f"Text for {name!r} does not match its recorded SHA-256.")
        details = clauses.get(title_key(name), [])
        if len(details) != 1:
            raise ValueError(f"Expected one master_clauses.csv row for {name!r}.")
        date_text = details[0]["Agreement Date-Answer"]
        contracts.append(Contract(
            contract_id=name,
            text=text,
            title=details[0]["Document Name-Answer"],
            parties=details[0]["Parties-Answer"],
            date_text=date_text,
            agreement_date=parse_agreement_date(date_text),
            filename=parse_filename(name),
        ))
    return sorted(contracts, key=lambda item: item.contract_id)


def load_official_split(
    path: str | Path, contract_ids: Iterable[str], *, sha256: str = OFFICIAL_SPLIT_SHA256
) -> dict[str, str]:
    """Return ``train`` or ``test`` for each contract from the official ``data.zip``."""
    path = Path(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        raise ValueError("The official split does not match its expected SHA-256.")
    sides: dict[str, str] = {}
    counts: Counter[str] = Counter()
    with zipfile.ZipFile(path) as archive:
        for side, filename in _SPLIT_FILES.items():
            for item in json.loads(archive.read(filename))["data"]:
                key = title_key(item["title"])
                sides[key] = side
                counts[key] += 1
    keys = {name: title_key(name) for name in contract_ids}
    if counts != Counter(keys.values()) or set(counts.values()) != {1}:
        raise ValueError("The official split must contain every contract exactly once.")
    return {name: sides[key] for name, key in keys.items()}
