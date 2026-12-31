"""Invented labeling inputs, shaped like the private ones."""

import csv
import hashlib
import zipfile
from pathlib import Path

GUIDE = """# Invented guide

## 1. The job
Not shown on the page.

## 2. Is the file usable?

Decide this first. Stop if the file is:
- not a contract
- a blank <form>

A **restated** agreement is usable.

## 3. The three answers

| Answer | Use it when |
|---|---|
| **Present** | It is there. |

**Reasons for "cannot tell":** pages missing; text redacted.

- Tick **unsure** when needed.

## 4. The five questions

Intro.

""" + "\n".join(f"""### 4.{number} {name}
> Is there a {name.lower()} clause?

| Present | Absent |
|---|---|
| "Yes {number}" | "No {number}" |
| *Another* yes | |

Note {number}.
""" for number, name in enumerate(
    ("Governing law", "Color choice", "Snack rule", "Non-compete", "Anti-moving"), 1)
) + """
## 5. Rules that need a legal reviewer

1. Undecided rule.

## 7. How to work

1. Read it all.
2. Work alone.

## 8. Checking the labels
Not shown either.
"""

TEXTS = {
    "T01": (
        "PENCIL SUPPLY AGREEMENT\r\n\r\n\r\nThis invented deal is governed by the laws of "
        "Oz & <b>Kansas</b>.\r\nNeither party may move without written consent.\r\n"
    ),
    "T02": "KITE LOAN\n\nThe kite \U0001fa81 costs $5.\nIt ends on 30 days\u2019 notice.\n",
}


def normalized_sha256(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()


def write_inputs(root: Path, texts: dict[str, str] = TEXTS) -> Path:
    (root / "frame").mkdir(parents=True)
    (root / "text").mkdir()
    (root / "frame" / "labeling_guide.md").write_text(GUIDE, encoding="utf-8")
    with (root / "frame" / "practice_20.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.writer(handle)
        writer.writerow(["contract_id", "arbel_filename", "part", "title_group",
                         "characters", "text_sha256"])
        for part, (name, text) in enumerate(texts.items()):
            writer.writerow([name, f"secret-file-{name}.txt", part, "SECRETGROUP",
                             len(" ".join(text.split())), normalized_sha256(text)])
            with zipfile.ZipFile(root / "text" / f"text_part_{part:03}.zip", "w") as archive:
                archive.writestr(f"secret-file-{name}.txt", text.encode("utf-8"))
    return root
