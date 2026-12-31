"""Load the passages a person checks, and save that person's answers.

The passage file sits beside an answer key. Nothing here lists the folder or opens the key.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from lexshift.labeling_log import LabelLog, check_seconds
from lexshift.sec_labeling_inputs import Guide

ANSWERS = {"yes": "Yes", "no": "No", "cannot_tell": "Cannot tell"}
_PASSAGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")


@dataclass(frozen=True)
class CheckPassage:
    passage_id: str
    clause: str
    text_sha256: str
    text: str = field(repr=False)


def load_passages(root: str | Path, guide: Guide) -> list[CheckPassage]:
    """Load the practice passages in file order, stopping if any text has changed."""
    path = Path(root) / "passages" / "practice_passages.jsonl"
    clauses = {clause.key for clause in guide.clauses}
    passages: list[CheckPassage] = []
    seen: set[str] = set()
    for number, line in enumerate(path.read_bytes().split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            values = [row[key] for key in ("passage_id", "clause", "text_sha256", "text")]
        except (KeyError, TypeError, ValueError):
            values = []
        if not values or not all(isinstance(value, str) for value in values) or (
            not _PASSAGE_ID.fullmatch(values[0])
        ):
            raise ValueError(f"The passage file is not as expected at line {number}.")
        passage = CheckPassage(*values)
        name = passage.passage_id
        if name.casefold() in seen:
            raise ValueError(f"{name} is in the passage file more than once.")
        seen.add(name.casefold())
        if passage.clause not in clauses:
            raise ValueError(f"The labeling guide has no rules for the clause of {name}.")
        if hashlib.sha256(passage.text.encode()).hexdigest() != passage.text_sha256:
            raise ValueError(f"The text of {name} does not match its text_sha256.")
        passages.append(passage)
    if not passages:
        raise ValueError("The passage file has no passages.")
    return passages


@dataclass
class PassageState:
    returned: bool = False
    answer: str | None = None
    unsure: bool = False
    active_seconds: float = 0.0
    changed_after_return: int = 0


class PassageStore(LabelLog):
    """One person's answers. Each change is on disk before the method returns."""

    def __init__(
        self, folder: Path, labeler_id: str, passages: Sequence[CheckPassage], guide: Guide
    ) -> None:
        super().__init__(folder, labeler_id)
        self.guide = guide
        self.passages = {item.passage_id: item for item in passages}
        self.states = {name: PassageState() for name in self.passages}
        self._current: str | None = None
        self._load()

    @property
    def answered(self) -> int:
        return sum(state.answer is not None for state in self.states.values())

    def first_unanswered(self) -> str | None:
        return next((name for name, state in self.states.items() if state.answer is None), None)

    def _apply(self, event: dict) -> None:
        name, kind = event["passage_id"], event["event"]
        state = self.states[name]
        if event["text_sha256"] != self.passages[name].text_sha256:
            raise ValueError(f"The text of {name} changed after labeling started.")
        state.active_seconds = event["active_seconds"]
        if kind == "opened":
            state.returned = state.answer is not None
            self._current = name
        elif kind == "answer":
            if event["previous"] is not None and event["after_return"]:
                state.changed_after_return += 1
            state.answer, state.unsure = event["answer"], event["unsure"]
        elif kind != "reading":
            raise KeyError(kind)

    def _write(self, name: str, kind: str, **values: object) -> None:
        self._append({
            "event": kind,
            "labeler_id": self.labeler_id,
            "passage_id": name,
            "clause": self.passages[name].clause,
            "saved_at": self._now(),
            "active_seconds": self.states[name].active_seconds,
            "text_sha256": self.passages[name].text_sha256,
            "guide_sha256": self.guide.sha256,
            **values,
        })

    def open(self, name: str) -> None:
        """Record that a passage is shown. Reloading the same one adds nothing."""
        with self._lock:
            if name != self._current:
                self._write(name, "opened")

    def reading(self, name: str, seconds: float) -> None:
        check_seconds(seconds)
        with self._lock:
            if seconds:
                total = round(self.states[name].active_seconds + seconds, 1)
                self._write(name, "reading", active_seconds=total)

    def answer(
        self, name: str, answer: str, *, unsure: bool = False, seconds: float = 0
    ) -> None:
        """Save an answer with the time so far, and what it replaced if it is a change."""
        check_seconds(seconds)
        if name not in self.passages or answer not in ANSWERS:
            raise ValueError("Unknown passage or answer.")
        with self._lock:
            state = self.states[name]
            if (state.answer, state.unsure) == (answer, unsure):
                return self.reading(name, seconds)
            previous = None
            if state.answer is not None:
                previous = {"answer": state.answer, "unsure": state.unsure}
            self._write(
                name, "answer", answer=answer, unsure=unsure, previous=previous,
                after_return=state.returned,
                active_seconds=round(state.active_seconds + seconds, 1),
            )
