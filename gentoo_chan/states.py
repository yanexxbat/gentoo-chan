"""Figure states and a controller that enforces a minimum display time."""

from __future__ import annotations

import time
from enum import Enum
from typing import Callable


class State(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    READING = "reading"
    WRITING = "writing"
    RUNNING = "running"
    TALKING = "talking"
    ASKING = "asking"
    SUCCESS = "success"
    ERROR = "error"
    SLEEPING = "sleeping"


ALL_STATES = [s.value for s in State]

# States that mark a concrete program action. They are always shown for at least
# `min_hold`, even if a newer state is requested meanwhile. The others may be skipped.
STICKY = {State.READING, State.WRITING, State.RUNNING, State.ASKING, State.SUCCESS, State.ERROR}
MAX_QUEUE = 3


class StateController:
    """Holds the current state and delays changes until the minimum hold time passed.

    Clock-driven: call `tick()` regularly (the animation timer does). Requests during the
    hold time are queued. Non-sticky entries at the end of the queue are replaced by newer
    requests, sticky ones stay, so a quick file write is still visible.
    """

    def __init__(
        self,
        on_change: Callable[[State], None],
        min_hold: float = 0.6,
        sleep_after: float = 180.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._on_change = on_change
        self._clock = clock
        self.min_hold = min_hold
        self.sleep_after = sleep_after
        self.state = State.IDLE
        self._since = clock()
        self._queue: list[tuple[State, State | None, float]] = []  # (state, then, hold)
        self._last_activity = clock()
        self._return_to: State | None = None
        self._return_after = 0.0

    @property
    def pending(self) -> list[State]:
        return [s for s, _, _ in self._queue]

    def request(self, state: State, *, hold: float | None = None, then: State | None = None) -> None:
        """Ask for a state change. For transient states pass `then` (fallback) and `hold`."""
        self._last_activity = self._clock()
        while self._queue and self._queue[-1][0] not in STICKY:
            self._queue.pop()
        last = self._queue[-1][0] if self._queue else self.state
        if state == last and then is None:
            if not self._queue:
                self._return_to = None  # e.g. THINKING requested again while THINKING
            self.tick()
            return
        self._queue.append((state, then, max(hold or 0.0, self.min_hold)))
        if len(self._queue) > MAX_QUEUE:
            del self._queue[0:len(self._queue) - MAX_QUEUE]
        self.tick()

    def activity(self) -> None:
        """Mark user/program activity (resets the sleep timer, wakes up)."""
        self._last_activity = self._clock()
        if self.state == State.SLEEPING and not self._queue:
            self.request(State.IDLE)

    def tick(self) -> None:
        now = self._clock()
        elapsed = now - self._since
        if self._queue and elapsed >= self.min_hold:
            state, then, hold = self._queue.pop(0)
            self._return_to, self._return_after = then, hold
            self._set(state, now)
            return
        if not self._queue and self._return_to is not None and elapsed >= self._return_after:
            target, self._return_to = self._return_to, None
            self._set(target, now)
            return
        if not self._queue and self.state == State.IDLE and now - self._last_activity >= self.sleep_after:
            self._set(State.SLEEPING, now)

    def _set(self, state: State, now: float) -> None:
        self._since = now
        if state == self.state:
            return
        self.state = state
        self._on_change(state)
