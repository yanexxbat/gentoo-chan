"""Detects degenerate model output (endless digit strings, verbatim loops, runaway thinking)."""

from __future__ import annotations

import math

MAX_RUN = 500  # characters without whitespace
MIN_UNIT, MAX_UNIT = 12, 300  # length of a repeated unit
MIN_SPAN = 300  # repeated block must cover at least this many characters
MIN_REPEATS = 5
TAIL = 2400
CHECK_EVERY = 100


def repeated_unit(s: str) -> str | None:
    """Return the unit if `s` ends with the same unit repeated back to back."""
    for size in range(MIN_UNIT, MAX_UNIT + 1):
        k = max(MIN_REPEATS, math.ceil(MIN_SPAN / size))
        if len(s) < size * k:
            break
        unit = s[-size:]
        if len(set(unit.strip())) >= 3 and s.endswith(unit * k):
            return unit
    return None


class LoopGuard:
    def __init__(self, think_budget: int = 12000) -> None:
        self.think_budget = think_budget
        self.think_chars = 0
        self._run = {"think": 0, "text": 0}
        self._tail = {"think": "", "text": ""}
        self._since = {"think": 0, "text": 0}

    def feed(self, kind: str, text: str) -> str | None:
        """kind: "think" or "text". Returns a reason string if the output looks degenerate."""
        if kind == "think":
            self.think_chars += len(text)
            if self.think_budget and self.think_chars > self.think_budget:
                return f"Denken länger als {self.think_budget} Zeichen"
        run = self._run[kind]
        for ch in text:
            run = 0 if ch.isspace() else run + 1
            if run > MAX_RUN:
                self._run[kind] = run
                return f"über {MAX_RUN} Zeichen ohne Leerzeichen"
        self._run[kind] = run
        tail = (self._tail[kind] + text)[-TAIL:]
        self._tail[kind] = tail
        self._since[kind] += len(text)
        if self._since[kind] >= CHECK_EVERY:
            self._since[kind] = 0
            unit = repeated_unit(tail)
            if unit:
                return f"wiederholt sich: {unit.strip()[:40]!r}"
        return None
