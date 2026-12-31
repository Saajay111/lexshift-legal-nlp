"""Save one labeler's answers for the SEC contracts, one line per change.

The file is only added to. The last line for each question is the answer in use, and a
"finished" line repeats the contract's whole result.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from lexshift.sec_labeling_inputs import Guide, SecContract

ANSWERS = {"present": "Present", "absent": "Absent", "cannot_tell": "Cannot tell"}
MAX_SECONDS = 60
_LABELER_ID = re.compile(r"L[1-9][0-9]?")


@dataclass(frozen=True)
class Passage:
    """Copied wording, with its place in the contract's text."""

    start: int
    end: int
    text: str


@dataclass(frozen=True)
class ClauseAnswer:
    answer: str
    passages: tuple[Passage, ...] = ()
    reason: str | None = None
    unsure: bool = False


@dataclass
class ContractState:
    opened_at: str | None = None
    usable: bool | None = None
    unusable_reason: str | None = None
    clauses: dict[str, ClauseAnswer] = field(default_factory=dict)
    active_seconds: float = 0.0
    finished_at: str | None = None


def _passages(values: Sequence[Passage]) -> list[dict]:
    return [{"start": p.start, "end": p.end, "text": p.text} for p in values]


class LabelStore:
    """One labeler's answers. Each change is on disk before the method returns."""

    def __init__(
        self, folder: Path, labeler_id: str, contracts: Sequence[SecContract], guide: Guide
    ) -> None:
        if not _LABELER_ID.fullmatch(labeler_id):
            raise ValueError("Use a labeler ID from L1 to L99, not a name.")
        self.labeler_id = labeler_id
        self.path = folder / f"labels_{labeler_id}.jsonl"
        self.guide = guide
        self.contracts = {item.contract_id: item for item in contracts}
        self.states = {name: ContractState() for name in self.contracts}
        self._lock = threading.RLock()
        self._size = 0
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        data = self.path.read_bytes()
        whole = data[:data.rfind(b"\n") + 1]
        for number, line in enumerate(whole.splitlines(), 1):
            try:
                event = json.loads(line)
                labeler = event["labeler_id"]
                if labeler == self.labeler_id:
                    self._apply(event)
            except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
                raise ValueError(f"{self.path.name} is damaged at line {number}.") from None
            if labeler != self.labeler_id:
                raise ValueError(f"{self.path.name} holds another labeler's answers.")
        if whole != data:
            # The page never confirmed a line that was cut off while being written.
            with self.path.open("r+b") as handle:
                handle.truncate(len(whole))
        self._size = len(whole)

    def _apply(self, event: dict) -> None:
        name, kind = event["contract_id"], event["event"]
        state = self.states[name]
        state.active_seconds = event["active_seconds"]
        if kind == "opened":
            if event["file_sha256"] != self.contracts[name].file_sha256:
                raise ValueError(f"The text for {name} changed after labeling started.")
            state.opened_at = event["saved_at"]
        elif kind == "usable":
            state.usable, state.unusable_reason = event["usable"], event["reason"]
        elif kind == "clause":
            state.clauses[event["clause"]] = ClauseAnswer(
                event["answer"],
                tuple(Passage(p["start"], p["end"], p["text"]) for p in event["passages"]),
                event["reason"],
                event["unsure"],
            )
        elif kind == "finished":
            state.finished_at = event["saved_at"]
        elif kind == "reopened":
            state.finished_at = None
        elif kind != "reading":
            raise KeyError(kind)

    def _write(self, name: str, kind: str, **values: object) -> None:
        event = {
            "event": kind,
            "labeler_id": self.labeler_id,
            "contract_id": name,
            "saved_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "active_seconds": self.states[name].active_seconds,
            **values,
        }
        if kind == "finished":
            event["result"] = self._result(name, str(event["saved_at"]))
        line = json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n"
        with self.path.open("ab") as handle:
            if os.fstat(handle.fileno()).st_size != self._size:
                raise ValueError(
                    f"{self.path.name} was changed by another program. Close the other "
                    "labeling page, then start this one again."
                )
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        self._size += len(line)
        self._apply(event)

    def _state(self, name: str) -> ContractState:
        if name not in self.states:
            raise ValueError("Unknown contract.")
        state = self.states[name]
        if state.finished_at is not None:
            raise ValueError(f"{name} is finished. Reopen it to change an answer.")
        if state.opened_at is None:
            contract = self.contracts[name]
            self._write(name, "opened", text_sha256=contract.text_sha256,
                        file_sha256=contract.file_sha256, guide_sha256=self.guide.sha256)
        return state

    def open(self, name: str) -> None:
        """Record when a contract is first shown."""
        with self._lock:
            if self.states[name].finished_at is None:
                self._state(name)

    def usable(self, name: str, usable: bool, reason: str | None = None) -> None:
        if usable and reason or reason not in (None, *self.guide.unusable_reasons):
            raise ValueError("Unknown reason for an unusable file.")
        with self._lock:
            self._state(name)
            self._write(name, "usable", usable=usable, reason=reason)

    def clause(
        self, name: str, key: str, *, answer: str,
        passages: Sequence[tuple[int, int]] = (), reason: str | None = None,
        unsure: bool = False,
    ) -> None:
        if key not in {clause.key for clause in self.guide.clauses} or answer not in ANSWERS:
            raise ValueError("Unknown clause or answer.")
        if reason not in (None, *self.guide.cannot_tell_reasons):
            raise ValueError("Unknown reason.")
        with self._lock:
            state = self._state(name)
            if not state.usable:
                raise ValueError("Mark the file usable before answering a clause.")
            text = self.contracts[name].text
            found: dict[tuple[int, int], Passage] = {}
            for start, end in passages:
                piece = text[start:end] if 0 <= start < end <= len(text) else ""
                if not piece.strip():
                    raise ValueError("That passage is not in the contract.")
                start += len(piece) - len(piece.lstrip())
                end = start + len(piece.strip())
                found[start, end] = Passage(start, end, text[start:end])
            self._write(name, "clause", clause=key, answer=answer,
                        passages=_passages(tuple(found.values())), reason=reason, unsure=unsure)

    def reading(self, name: str, seconds: float) -> None:
        """Add active reading time. A finished contract's time no longer changes."""
        if not 0 <= seconds <= MAX_SECONDS:
            raise ValueError("Impossible reading time.")
        with self._lock:
            if name in self.states and self.states[name].finished_at is None and seconds:
                state = self._state(name)
                total = round(state.active_seconds + seconds, 1)
                self._write(name, "reading", active_seconds=total)

    def missing(self, name: str) -> list[str]:
        """List what the labeler still has to do for one contract."""
        state = self.states[name]
        if state.usable is None:
            return ["Say whether the file is usable."]
        if not state.usable:
            known = state.unusable_reason in self.guide.unusable_reasons
            return [] if known else ["Choose why the file is not usable."]
        left = []
        for clause in self.guide.clauses:
            given = state.clauses.get(clause.key)
            if given is None:
                left.append(f"{clause.name}: choose an answer.")
            elif given.answer == "present" and not given.passages:
                left.append(f"{clause.name}: select at least one passage.")
            elif (given.answer == "cannot_tell"
                  and given.reason not in self.guide.cannot_tell_reasons):
                left.append(f"{clause.name}: choose a reason.")
        return left

    def _result(self, name: str, finished_at: str) -> dict:
        state = self.states[name]
        clauses = {}
        for clause in self.guide.clauses if state.usable else ():
            given = state.clauses[clause.key]
            if given.answer != "present":
                given = replace(given, passages=())
            if given.answer != "cannot_tell":
                given = replace(given, reason=None)
            clauses[clause.key] = {
                "answer": given.answer,
                "unsure": given.unsure,
                "reason": given.reason,
                "passages": _passages(given.passages),
            }
        return {
            "text_sha256": self.contracts[name].text_sha256,
            "guide_sha256": self.guide.sha256,
            "opened_at": state.opened_at,
            "finished_at": finished_at,
            "active_seconds": state.active_seconds,
            "usable": state.usable,
            "unusable_reason": state.unusable_reason,
            "clauses": clauses,
        }

    def finish(self, name: str) -> None:
        with self._lock:
            self._state(name)
            if self.missing(name):
                raise ValueError(f"{name} is not complete yet.")
            self._write(name, "finished")

    def reopen(self, name: str) -> None:
        with self._lock:
            if self.states[name].finished_at is not None:
                self._write(name, "reopened")
