"""Local pages for labeling CUAD contract pairs side by side.

The pages run only on this computer. They never show scores, or the rule that found a
pair, and each label is saved to disk before the next pair is shown.
"""

from __future__ import annotations

import csv
import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from lexshift.cuad_leakage_pairs import SEQUENCE_WORDS, LabelItem, Rule
from lexshift.cuad_leakage_sources import Contract

LABELS = {
    "duplicate": "Same text",
    "same_exhibit": "Parts of one filed exhibit",
    "same_agreement": "Amendment, restatement, renewal, or another version",
    "template": "Different deal, largely the same drafting",
    "same_issuer": "Only the issuer in common",
    "unrelated": "Unrelated, or only standard clauses in common",
    "unsure": "Cannot tell from the texts",
}
_OPENING_CHARACTERS = 2_500
_PASSAGES = 5
_POSITIONS_TRIED = 20
_WORD = re.compile(r"[^\W_]+")

Span = tuple[int, int]


@dataclass(frozen=True)
class Passage:
    """Matching wording as character ranges in the two original texts."""

    words: int
    left: Span
    right: Span


def shared_passages(left: str, right: str, *, limit: int = _PASSAGES) -> list[Passage]:
    """Return the longest wording both texts share, ignoring case and punctuation."""
    spans = [[match.span() for match in _WORD.finditer(text)] for text in (left, right)]
    first, second = (
        [text[start:end].casefold() for start, end in places]
        for text, places in zip((left, right), spans, strict=True)
    )
    places: dict[tuple[str, ...], list[int]] = {}
    for index in range(len(second) - SEQUENCE_WORDS + 1):
        found = places.setdefault(tuple(second[index:index + SEQUENCE_WORDS]), [])
        if len(found) < _POSITIONS_TRIED:
            found.append(index)

    runs: list[tuple[int, int, int]] = []
    index = 0
    while index <= len(first) - SEQUENCE_WORDS:
        best = (0, 0, 0)
        for other in places.get(tuple(first[index:index + SEQUENCE_WORDS]), ()):
            start, match = index, other
            while start and match and first[start - 1] == second[match - 1]:
                start, match = start - 1, match - 1
            end, stop = index + SEQUENCE_WORDS, other + SEQUENCE_WORDS
            while end < len(first) and stop < len(second) and first[end] == second[stop]:
                end, stop = end + 1, stop + 1
            best = max(best, (end - start, -start, -match))
            if end == len(first):
                break
        if best[0]:
            runs.append((best[0], -best[1], -best[2]))
            index = max(index + 1, -best[1] + best[0] - SEQUENCE_WORDS + 1)
        else:
            index += 1

    chosen: list[tuple[int, int, int]] = []
    for size, start, match in sorted(runs, key=lambda run: (-run[0], run[1])):
        if len(chosen) == limit:
            break
        if all(start + size <= other or other + length <= start for length, other, _ in chosen):
            chosen.append((size, start, match))
    return [
        Passage(
            size,
            (spans[0][start][0], spans[0][start + size - 1][1]),
            (spans[1][match][0], spans[1][match + size - 1][1]),
        )
        for size, start, match in chosen
    ]


class LabelStore:
    """An append-only label file. The latest label for a pair is the one used."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.labels: dict[str, str] = {}
        if path.exists():
            with path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    if row["label"] not in LABELS:
                        raise ValueError(f"Unknown label in {path.name}: {row['label']!r}")
                    self.labels[row["item_id"]] = row["label"]

    def save(self, item_id: str, label: str) -> None:
        if label not in LABELS:
            raise ValueError(f"Unknown label: {label!r}")
        new = not self.path.exists()
        with self.path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            if new:
                writer.writerow(["item_id", "label", "saved_at"])
            writer.writerow([item_id, label, datetime.now(UTC).isoformat(timespec="seconds")])
            handle.flush()
            os.fsync(handle.fileno())
        self.labels[item_id] = label


def save_items(path: Path, items: Sequence[LabelItem], contract_ids: Sequence[str]) -> None:
    """Save the chosen pairs by contract ID, never replacing an existing file."""
    rows = [
        {
            "item_id": item.item_id,
            "left": contract_ids[item.left],
            "right": contract_ids[item.right],
            "source": item.source,
            "rules": [str(rule) for rule in item.rules],
            "repeat_of": item.repeat_of,
        }
        for item in items
    ]
    with path.open("x", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=1)


def load_items(path: Path, contract_ids: Sequence[str]) -> list[LabelItem]:
    places = {name: index for index, name in enumerate(contract_ids)}
    return [
        LabelItem(
            item_id=row["item_id"],
            left=places[row["left"]],
            right=places[row["right"]],
            source=row["source"],
            rules=tuple(Rule(rule) for rule in row["rules"]),
            repeat_of=row["repeat_of"],
        )
        for row in json.loads(path.read_text(encoding="utf-8"))
    ]


_STYLE = """
:root{color-scheme:light dark}
body{font:15px/1.5 system-ui,sans-serif;margin:0 auto;max-width:1500px;padding:0 20px 120px}
.columns{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.columns>div{min-width:0;overflow-wrap:anywhere}
.text{white-space:pre-wrap;border:1px solid #8886;border-radius:6px;padding:10px;
max-height:340px;overflow:auto}
dt{font-weight:600}dd{margin:0 0 6px}h2{font-size:16px;margin:22px 0 8px}
form{position:fixed;bottom:0;left:0;right:0;background:Canvas;border-top:1px solid #8886;
padding:10px 20px;display:flex;flex-wrap:wrap;gap:8px}
button{font:inherit;padding:6px 10px;text-align:left;cursor:pointer}
button small{display:block}button.current{outline:3px solid Highlight}
"""
_SCRIPT = """
addEventListener('keydown',e=>{if(e.ctrlKey||e.altKey||e.metaKey||e.repeat)return;
const b=document.querySelectorAll('form button')[Number(e.key)-1];if(b)b.click()});
"""


def _columns(left: str, right: str) -> str:
    return f'<div class="columns"><div>{left}</div><div>{right}</div></div>'


def _document(title: str, body: str) -> str:
    return (
        f'<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>{escape(title)}</title>'
        f"<style>{_STYLE}</style><body>{body}<script>{_SCRIPT}</script></body></html>"
    )


def render_page(
    item: LabelItem, number: int, total: int, left: Contract, right: Contract,
    current: str | None,
) -> str:
    """Render one pair without its rule, source, or repeat status."""
    def facts(contract: Contract) -> str:
        rows = (
            ("Title", contract.title or "Not stated"),
            ("Parties", contract.parties or "Not stated"),
            ("Agreement date", contract.date_text or "Not stated"),
            ("File", contract.contract_id),
        )
        return "<dl>" + "".join(
            f"<dt>{name}</dt><dd>{escape(value)}</dd>" for name, value in rows
        ) + "</dl>"

    def box(text: str) -> str:
        return f'<div class="text">{escape(text)}</div>'

    passages = "".join(
        f"<p>{passage.words} words</p>"
        + _columns(box(left.text[slice(*passage.left)]), box(right.text[slice(*passage.right)]))
        for passage in shared_passages(left.text, right.text)
    ) or f"<p>No shared passage of {SEQUENCE_WORDS} words or more.</p>"
    full = _columns(box(left.text), box(right.text))
    buttons = "".join(
        f'<button name="label" value="{label}"{" class=current" if label == current else ""}>'
        f"{key}. {label.replace('_', ' ')}<small>{escape(meaning)}</small></button>"
        for key, (label, meaning) in enumerate(LABELS.items(), 1)
    )
    links = " · ".join(
        f'<a href="/pair/{page}">{name}</a>'
        for page, name in ((number - 1, "Previous"), (number + 1, "Next"))
        if 1 <= page <= total
    )
    opening = _columns(
        box(left.text[:_OPENING_CHARACTERS]), box(right.text[:_OPENING_CHARACTERS])
    )
    return _document(f"Pair {number}", (
        f"<h1>Pair {number} of {total}</h1><p>{links}</p>{_columns(facts(left), facts(right))}"
        f"<h2>Opening text</h2>{opening}<h2>Longest shared passages</h2>{passages}"
        f"<details><summary>Full texts</summary>{full}</details>"
        f'<form method="post" action="/pair/{number}">{buttons}</form>'
    ))


class _Server(ThreadingHTTPServer):
    # On Windows, reuse would let two labelers' servers share one port unnoticed.
    allow_reuse_address = False


def make_server(
    items: Sequence[LabelItem], contracts: Sequence[Contract], store: LabelStore,
    *, port: int = 8765,
) -> _Server:
    """Create the local labeling server; the caller runs ``serve_forever``."""

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: str = "", location: str | None = None) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            if location is not None:
                self.send_header("Location", location)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def _is_local(self) -> bool:
            # Refuse other sites that reach this server through the browser.
            local = f"127.0.0.1:{self.server.server_address[1]}"
            origin = self.headers.get("Origin")
            if self.command == "POST" and origin != f"http://{local}":
                return False
            return self.headers.get("Host") == local

        def _position(self) -> int | None:
            match = re.fullmatch(r"/pair/([0-9]{1,6})", self.path)
            if match is None or not 1 <= int(match[1]) <= len(items):
                return None
            return int(match[1])

        def do_GET(self) -> None:
            if not self._is_local():
                return self._reply(403, "Not allowed.")
            if self.path == "/":
                for number, item in enumerate(items, 1):
                    if item.item_id not in store.labels:
                        return self._reply(303, location=f"/pair/{number}")
                return self._reply(200, _document(
                    "Done",
                    f"<h1>All {len(items)} pairs are labeled</h1><p>You can close this page. "
                    '<a href="/pair/1">Check from the start</a></p>',
                ))
            number = self._position()
            if number is None:
                return self._reply(404, "Not found.")
            item = items[number - 1]
            return self._reply(200, render_page(
                item, number, len(items), contracts[item.left], contracts[item.right],
                store.labels.get(item.item_id),
            ))

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            fields = parse_qs(self.rfile.read(min(size, 1_000)).decode("utf-8", "replace"))
            if not self._is_local():
                return self._reply(403, "Not allowed.")
            number = self._position()
            if number is None:
                return self._reply(404, "Not found.")
            label = fields.get("label", [""])[0]
            if label not in LABELS:
                return self._reply(400, "Unknown label.")
            store.save(items[number - 1].item_id, label)
            return self._reply(303, location="/")

        def log_message(self, format: str, *args: object) -> None:
            return None

    return _Server(("127.0.0.1", port), Handler)
