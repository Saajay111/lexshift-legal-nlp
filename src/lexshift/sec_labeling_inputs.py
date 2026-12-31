"""Read and check the private inputs for labeling SEC contracts.

The contracts and the labeling guide stay outside Git. The guide's reasons and rules are
read from the private file each time, so they are never copied into the code.
"""

from __future__ import annotations

import csv
import hashlib
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

CLAUSES = 5
_CONTRACT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
_FILING_HEADER = re.compile(
    r"(?im)^\s*<(TYPE|SEQUENCE|FILENAME|DESCRIPTION|DOCUMENT|TEXT)>.*$"
)


@dataclass(frozen=True)
class SecContract:
    """One contract. Positions in saved passages count characters of ``text``."""

    contract_id: str
    text_sha256: str
    file_sha256: str
    text: str = field(repr=False)


@dataclass(frozen=True)
class Clause:
    key: str
    name: str
    question: str
    present: tuple[str, ...]
    absent: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class Guide:
    sha256: str
    unusable_reasons: tuple[str, ...]
    cannot_tell_reasons: tuple[str, ...]
    clauses: tuple[Clause, ...]
    usable_rules: str
    answer_rules: str
    how_to_work: str


def private_directory(path: str | Path) -> Path:
    """Create an output folder, refusing any place inside a Git repository."""
    folder = Path(path).expanduser().resolve()
    if any((parent / ".git").exists() for parent in (folder, *folder.parents)):
        raise ValueError(f"Private labels must not be inside a Git repository: {folder}")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _decode(raw: bytes) -> str:
    # The same two steps as the script that downloaded the text and made the hashes.
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _text_sha256(text: str) -> str:
    # The recorded hash ignores the short filing header and all spacing.
    return hashlib.sha256(" ".join(_FILING_HEADER.sub("", text).split()).encode()).hexdigest()


def load_contracts(root: str | Path) -> list[SecContract]:
    """Load the practice contracts in table order, stopping if any text has changed."""
    root = Path(root)
    with (root / "frame" / "practice_20.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError("The practice table has no contracts.")
    contracts: list[SecContract] = []
    seen: set[str] = set()
    for row in rows:
        name = row["contract_id"]
        if not _CONTRACT_ID.fullmatch(name):
            raise ValueError(f"The practice table has an unusable contract_id: {name!r}")
        if name.casefold() in seen:
            raise ValueError(f"{name} is in the practice table more than once.")
        seen.add(name.casefold())
        part = f"text_part_{int(row['part']):03}.zip"
        with zipfile.ZipFile(root / "text" / part) as archive:
            try:
                raw = archive.read(row["arbel_filename"])
            except KeyError:
                raise ValueError(f"The text for {name} is not in {part}.") from None
        text = _decode(raw)
        if _text_sha256(text) != row["text_sha256"]:
            raise ValueError(f"The text for {name} does not match its text_sha256.")
        contracts.append(
            SecContract(name, row["text_sha256"], hashlib.sha256(raw).hexdigest(), text)
        )
    return contracts


def _section(text: str, number: int) -> str:
    match = re.search(rf"(?ms)^## {number}\. [^\n]*\n(.*?)(?=^## |\Z)", text)
    if match is None:
        raise ValueError(f"The labeling guide has no section {number}.")
    return match[1].strip()


def _clause(name: str, body: str) -> Clause:
    question = " ".join(re.findall(r"(?m)^> ?(.+)$", body)).strip()
    lines = body.splitlines()
    try:
        top = lines.index("| Present | Absent |")
    except ValueError:
        raise ValueError(f"The labeling guide has no Present/Absent table: {name}") from None
    present, absent, end = [], [], top + 2
    while end < len(lines) and lines[end].startswith("|"):
        cells = [cell.strip() for cell in lines[end].strip().strip("|").split("|")]
        if len(cells) != 2:
            raise ValueError(f"The labeling guide has an unclear table row: {name}")
        present += [cells[0]] if cells[0] else []
        absent += [cells[1]] if cells[1] else []
        end += 1
    if not (question and present and absent):
        raise ValueError(f"The labeling guide is missing a question or rules: {name}")
    key = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    note = "\n".join(lines[end:]).strip()
    return Clause(key, name, question, tuple(present), tuple(absent), note)


def parse_guide(text: str) -> Guide:
    """Read sections 2, 3, 4, and 7, stopping if anything needed is not found."""
    text = text.replace("\r\n", "\n")
    usable, answers, questions, work = (_section(text, number) for number in (2, 3, 4, 7))
    unusable = tuple(re.findall(r"(?m)^- (.+)$", usable))
    found = re.search(r'(?m)^\*\*Reasons for "cannot tell":\*\* (.+?)\.?$', answers)
    if not unusable or found is None:
        raise ValueError("The labeling guide's reasons were not found.")
    parts = re.split(r"(?m)^### 4\.\d+ (.+)$", questions)
    clauses = tuple(
        _clause(name.strip(), body)
        for name, body in zip(parts[1::2], parts[2::2], strict=True)
    )
    if len({clause.key for clause in clauses}) != CLAUSES or len(clauses) != CLAUSES:
        raise ValueError(f"The labeling guide must have {CLAUSES} different clauses.")
    return Guide(
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        unusable_reasons=unusable,
        cannot_tell_reasons=tuple(reason.strip() for reason in found[1].split(";")),
        clauses=clauses,
        usable_rules=usable,
        answer_rules=answers,
        how_to_work=work,
    )


def load_guide(root: str | Path) -> Guide:
    path = Path(root) / "frame" / "labeling_guide.md"
    return parse_guide(path.read_text(encoding="utf-8-sig"))
