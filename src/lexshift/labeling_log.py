"""An append-only label file for one person, shared by the labeling pages."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import UTC, datetime
from pathlib import Path

MAX_SECONDS = 60
_LABELER_ID = re.compile(r"L[1-9][0-9]?")


def check_seconds(seconds: object) -> float:
    if type(seconds) not in (int, float) or not 0 <= seconds <= MAX_SECONDS:
        raise ValueError("Impossible reading time.")
    return seconds


class LabelLog:
    """Write one JSON line per change, and rebuild the answers from those lines.

    A subclass says what each line means in ``_apply``.
    """

    def __init__(self, folder: Path, labeler_id: str) -> None:
        if not _LABELER_ID.fullmatch(labeler_id):
            raise ValueError("Use a labeler ID from L1 to L99, not a name.")
        self.labeler_id = labeler_id
        self.path = folder / f"labels_{labeler_id}.jsonl"
        self._lock = threading.RLock()
        self._size = 0

    def _apply(self, event: dict) -> None:
        raise NotImplementedError

    def _load(self) -> None:
        if not self.path.exists():
            return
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

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat(timespec="seconds")

    def _append(self, event: dict) -> None:
        """Put one line on disk, then use it."""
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
