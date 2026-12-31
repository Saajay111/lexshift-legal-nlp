"""Invented passages, shaped like the private file."""

import hashlib
import json
from pathlib import Path

from sec_labeling_synthetic import GUIDE

PASSAGES = [
    ("T01", "governing_law", "This umbrella <b>deal</b> follows the laws of Oz & Kansas."),
    ("T02", "snack_rule", "Each \U0001fa81 kite club member brings\u2028one snack\x07 a day."),
    ("T03", "governing_law", "Pencils are sold in boxes of ten."),
]


def write_passages(root: Path) -> Path:
    (root / "frame").mkdir(parents=True)
    (root / "passages").mkdir()
    (root / "frame" / "labeling_guide.md").write_text(GUIDE, encoding="utf-8")
    rows = [
        json.dumps({
            "passage_id": name, "clause": clause, "text": text,
            "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "source": "SECRETSOURCE",
        }, ensure_ascii=False)
        for name, clause, text in PASSAGES
    ]
    (root / "passages" / "practice_passages.jsonl").write_text(
        "\n".join(rows) + "\n", encoding="utf-8", newline="\n")
    (root / "passages" / "practice_key_do_not_open.csv").write_text(
        "passage_id,source\nT01,SECRETKEY\n", encoding="utf-8")
    return root
