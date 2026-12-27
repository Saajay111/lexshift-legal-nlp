"""Invented contracts and files for the CUAD leakage tests. No CUAD text."""

import csv
import hashlib
import json
import zipfile
from pathlib import Path

from lexshift.cuad_leakage_sources import Contract, parse_agreement_date, parse_filename


def words(prefix: str, count: int) -> str:
    """Return ``count`` different invented words."""
    return " ".join(f"{prefix}{number}" for number in range(count))


def contract(
    name: str, text: str = "text", *, title: str = "", parties: str = "", date: str = ""
) -> Contract:
    return Contract(
        name, text, title, parties, date, parse_agreement_date(date), parse_filename(name)
    )


def write_release(root: Path, texts: dict[str, str]) -> tuple[Path, Path]:
    """Write a CUAD-shaped folder and manifest; return both paths."""
    release = root / "CUAD_v1"
    folder = release / "full_contract_txt"
    folder.mkdir(parents=True)
    with (release / "master_clauses.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["Filename", "Document Name-Answer", "Parties-Answer", "Agreement Date-Answer"]
        )
        writer.writerows([name, "Supply Agreement", "A; B", "3/4/05"] for name in texts)
    manifest = root / "manifest.csv"
    with manifest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["contract_id", "selected_text_path", "full_text_sha256"])
        for name, text in texts.items():
            path = folder / f"{name.removesuffix('.pdf')}.txt"
            path.write_bytes(text.encode())
            writer.writerow([name, path.name, hashlib.sha256(text.encode()).hexdigest()])
    return release, manifest


def write_split(path: Path, train: list[str], test: list[str]) -> str:
    """Write a zip shaped like the official split; return its SHA-256."""
    with zipfile.ZipFile(path, "w") as archive:
        for name, titles in (("train_separate_questions.json", train), ("test.json", test)):
            data = {"data": [{"title": title, "paragraphs": []} for title in titles]}
            archive.writestr(name, json.dumps(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()
