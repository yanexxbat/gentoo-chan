"""Generation speed: live estimate from stream chunks, exact value from server usage."""

from __future__ import annotations

import time
from typing import Callable


class SpeedMeter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.active = False
        self.chunks = 0
        self.t_first: float | None = None
        self.t_last: float | None = None

    def start(self) -> None:
        self.active, self.chunks, self.t_first, self.t_last = True, 0, None, None

    def chunk(self) -> None:
        now = self.clock()
        if self.t_first is None:
            self.t_first = now
        self.t_last = now
        self.chunks += 1

    def live(self) -> float | None:
        """Tokens per second so far (one stream chunk is about one token)."""
        if self.chunks < 2 or self.t_first is None:
            return None
        dt = self.clock() - self.t_first
        return (self.chunks - 1) / dt if dt > 0 else None

    def finish(self, completion_tokens: int | None = None) -> tuple[float | None, int]:
        """Stop and return (tokens/s, tokens). Uses the server count when available."""
        self.active = False
        n = completion_tokens or self.chunks
        if n < 2 or self.t_first is None or self.t_last is None or self.t_last <= self.t_first:
            return None, n
        return (n - 1) / (self.t_last - self.t_first), n
