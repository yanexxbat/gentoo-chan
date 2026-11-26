"""`gentoo-chan preview <state>`: show one animation, cycle states with arrow keys."""

from __future__ import annotations

import time

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widgets import Footer, Static

from .figure import Figure
from .sprites import SpriteSet
from .states import ALL_STATES, State


class PreviewApp(App):
    # Modal screens dim the screen below, which alters the kitty placeholder colors (= image ids).
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    #info { height: 1; padding: 0 1; background: $panel; }
    Figure { height: 1fr; }
    """
    BINDINGS = [
        Binding("left,h", "cycle(-1)", "prev"),
        Binding("right,l", "cycle(1)", "next"),
        Binding("space", "restart", "restart"),
        Binding("q,escape", "quit", "quit"),
    ]

    def __init__(self, sprites: SpriteSet, method: str, cell: tuple[int, int], state: str,
                 cycle: float = 0.0) -> None:
        super().__init__()
        self.cycle = cycle
        self.sprites, self.method, self.cell = sprites, method, cell
        self.idx = ALL_STATES.index(state)
        self._t = time.monotonic()
        self._frames0 = 0

    def compose(self) -> ComposeResult:
        yield Static(id="info")
        self.figure = Figure(self.sprites, self.method, self.cell)
        self.figure.controller.min_hold = 0
        self.figure.controller.sleep_after = 1e9
        yield self.figure
        yield Footer()

    def on_mount(self) -> None:
        self.figure.set_state(State(ALL_STATES[self.idx]))
        self.set_interval(0.5, self._info)
        if self.cycle > 0:
            self.set_interval(self.cycle, lambda: self.action_cycle(1))

    def _info(self) -> None:
        now = time.monotonic()
        fps = (self.figure.frame_changes - self._frames0) / (now - self._t)
        self._t, self._frames0 = now, self.figure.frame_changes
        anim = self.sprites.get(ALL_STATES[self.idx])
        src = "" if anim.source == anim.state else f"  (fallback: {anim.source})"
        self.query_one("#info", Static).update(
            f"{anim.state}{src}  ·  {len(anim.frames)} frames  ·  {anim.fps:g} fps soll / {fps:.1f} ist"
            f"  ·  loop={anim.loop}  ·  {self.method}"
        )

    def action_cycle(self, step: int) -> None:
        self.idx = (self.idx + step) % len(ALL_STATES)
        self.figure.set_state(State(ALL_STATES[self.idx]))
        self._info()

    def action_restart(self) -> None:
        self.figure.set_state(State(ALL_STATES[self.idx]))
