"""The animated figure widget.

Kitty path: every frame is uploaded once (zlib RGBA) with a virtual placement; showing a
frame means emitting unicode placeholder cells whose foreground color encodes the image id.
Switching frames therefore costs a few hundred bytes, no image data.

Fallback path (Sixel / half blocks): textual-image widgets fed with pre-scaled frames.
"""

from __future__ import annotations

import base64
import os
import random
import sys
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from PIL import Image as PILImage
from rich.console import Console, ConsoleOptions, RenderResult
from rich.segment import Segment
from rich.style import Style
from textual import work
from textual.app import ComposeResult
from textual.containers import Container
from textual.widget import Widget
from textual.worker import get_current_worker

from .debug import debug_log
from .sprites import SpriteSet, fit_cells, scale_frame
from .states import State, StateController

# Diacritics for row/column numbers (kitty rowcolumn-diacritics.txt, first 297 entries).
_DIACRITICS = [
    0x0305, 0x030D, 0x030E, 0x0310, 0x0312, 0x033D, 0x033E, 0x033F, 0x0346, 0x034A, 0x034B, 0x034C,
    0x0350, 0x0351, 0x0352, 0x0357, 0x035B, 0x0363, 0x0364, 0x0365, 0x0366, 0x0367, 0x0368, 0x0369,
    0x036A, 0x036B, 0x036C, 0x036D, 0x036E, 0x036F, 0x0483, 0x0484, 0x0485, 0x0486, 0x0487, 0x0592,
    0x0593, 0x0594, 0x0595, 0x0597, 0x0598, 0x0599, 0x059C, 0x059D, 0x059E, 0x059F, 0x05A0, 0x05A1,
    0x05A8, 0x05A9, 0x05AB, 0x05AC, 0x05AF, 0x05C4, 0x0610, 0x0611, 0x0612, 0x0613, 0x0614, 0x0615,
    0x0616, 0x0617, 0x0657, 0x0658, 0x0659, 0x065A, 0x065B, 0x065D, 0x065E, 0x06D6, 0x06D7, 0x06D8,
    0x06D9, 0x06DA, 0x06DB, 0x06DC, 0x06DF, 0x06E0, 0x06E1, 0x06E2, 0x06E4, 0x06E7, 0x06E8, 0x06EB,
    0x06EC, 0x0730, 0x0732, 0x0733, 0x0735, 0x0736, 0x073A, 0x073D, 0x073F, 0x0740, 0x0741, 0x0743,
    0x0745, 0x0747, 0x0749, 0x074A, 0x07EB, 0x07EC, 0x07ED, 0x07EE, 0x07EF, 0x07F0, 0x07F1, 0x07F3,
    0x0816, 0x0817, 0x0818, 0x0819, 0x081B, 0x081C, 0x081D, 0x081E, 0x081F, 0x0820, 0x0821, 0x0822,
    0x0823, 0x0825, 0x0826, 0x0827, 0x0829, 0x082A, 0x082B, 0x082C, 0x082D, 0x0951, 0x0953, 0x0954,
    0x0F82, 0x0F83, 0x0F86, 0x0F87, 0x135D, 0x135E, 0x135F, 0x17DD, 0x193A, 0x1A17, 0x1A75, 0x1A76,
    0x1A77, 0x1A78, 0x1A79, 0x1A7A, 0x1A7B, 0x1A7C, 0x1B6B, 0x1B6D, 0x1B6E, 0x1B6F, 0x1B70, 0x1B71,
    0x1B72, 0x1B73, 0x1CD0, 0x1CD1, 0x1CD2, 0x1CDA, 0x1CDB, 0x1CE0, 0x1DC0, 0x1DC1, 0x1DC3, 0x1DC4,
    0x1DC5, 0x1DC6, 0x1DC7, 0x1DC8, 0x1DC9, 0x1DCB, 0x1DCC, 0x1DD1, 0x1DD2, 0x1DD3, 0x1DD4, 0x1DD5,
    0x1DD6, 0x1DD7, 0x1DD8, 0x1DD9, 0x1DDA, 0x1DDB, 0x1DDC, 0x1DDD, 0x1DDE, 0x1DDF, 0x1DE0, 0x1DE1,
    0x1DE2, 0x1DE3, 0x1DE4, 0x1DE5, 0x1DE6, 0x1DFE, 0x20D0, 0x20D1, 0x20D4, 0x20D5, 0x20D6, 0x20D7,
    0x20DB, 0x20DC, 0x20E1, 0x20E7, 0x20E9, 0x20F0, 0x2CEF, 0x2CF0, 0x2CF1, 0x2DE0, 0x2DE1, 0x2DE2,
    0x2DE3, 0x2DE4, 0x2DE5, 0x2DE6, 0x2DE7, 0x2DE8, 0x2DE9, 0x2DEA, 0x2DEB, 0x2DEC, 0x2DED, 0x2DEE,
    0x2DEF, 0x2DF0, 0x2DF1, 0x2DF2, 0x2DF3, 0x2DF4, 0x2DF5, 0x2DF6, 0x2DF7, 0x2DF8, 0x2DF9, 0x2DFA,
    0x2DFB, 0x2DFC, 0x2DFD, 0x2DFE, 0x2DFF, 0xA66F, 0xA67C, 0xA67D, 0xA6F0, 0xA6F1, 0xA8E0, 0xA8E1,
    0xA8E2, 0xA8E3, 0xA8E4, 0xA8E5, 0xA8E6, 0xA8E7, 0xA8E8, 0xA8E9, 0xA8EA, 0xA8EB, 0xA8EC, 0xA8ED,
    0xA8EE, 0xA8EF, 0xA8F0, 0xA8F1, 0xAAB0, 0xAAB2, 0xAAB3, 0xAAB7, 0xAAB8, 0xAABE, 0xAABF, 0xAAC1,
    0xFE20, 0xFE21, 0xFE22, 0xFE23, 0xFE24, 0xFE25, 0xFE26, 0x10A0F, 0x10A38, 0x1D185, 0x1D186,
    0x1D187, 0x1D188, 0x1D189, 0x1D1AA, 0x1D1AB, 0x1D1AC, 0x1D1AD, 0x1D242, 0x1D243, 0x1D244,
]
_PLACEHOLDER = chr(0x10EEEE)
_ESC_START, _ESC_END = "\x1b_G", "\x1b\\"

# Pixel budget for all uploaded frames (kitty evicts images beyond its storage quota).
KITTY_BUDGET_BYTES = 160 * 1024 * 1024


def detect_graphics(preferred: str = "auto") -> tuple[str, tuple[int, int]]:
    """Return (method, (cell_w, cell_h)). Must run before Textual starts."""
    from textual_image._terminal import probe_terminal

    if not (sys.__stdout__ and sys.__stdout__.isatty()):
        return "halfcell", (10, 20)
    caps = probe_terminal()
    cell = (caps.cell_size.width, caps.cell_size.height)
    if preferred != "auto":
        return preferred, cell
    is_kitty = "kitty" in os.environ.get("TERM", "") or "KITTY_WINDOW_ID" in os.environ
    if caps.tgp and is_kitty:
        return "kitty", cell
    if caps.sixel:
        return "sixel", cell
    return "halfcell", cell


def _apc(**kw: object) -> str:
    payload = kw.pop("payload", None)
    ctrl = ",".join(f"{k}={v}" for k, v in kw.items() if v is not None)
    return f"{_ESC_START}{ctrl}{';' + str(payload) if payload else ''}{_ESC_END}"


@dataclass
class KittyFrameSet:
    """Prepared (not yet uploaded) frames for one widget size."""

    cols: int
    rows: int
    pixel: tuple[int, int]
    # source state -> list of (image_id, base64 zlib rgba)
    data: dict[str, list[tuple[int, str]]]

    def ids(self) -> list[int]:
        return [i for frames in self.data.values() for i, _ in frames]


class _IdAlloc:
    # 24 bit ids: fit into one truecolor value, no extra id diacritic needed
    _next = random.randint(1, 1 << 23)

    @classmethod
    def take(cls) -> int:
        cls._next = cls._next % ((1 << 24) - 2) + 1
        return cls._next


def prepare_kitty(sprites: SpriteSet, cols: int, rows: int, cell: tuple[int, int],
                  cancelled: Callable[[], bool] = lambda: False) -> KittyFrameSet | None:
    cw, ch = cell
    c, r = fit_cells(*sprites.size, cols, rows, cw, ch)
    if c == 0:
        return None
    c, r = min(c, len(_DIACRITICS)), min(r, len(_DIACRITICS))
    pw, ph = c * cw, r * ch
    # never upscale beyond the source; kitty scales the image into the cell box anyway
    s = min(1.0, sprites.size[0] / pw, sprites.size[1] / ph)
    sources = {a.source: a.frames for a in sprites.animations.values()}
    n = sum(len(f) for f in sources.values())
    budget = (KITTY_BUDGET_BYTES / max(1, n) / 4) ** 0.5
    s = min(s, budget / (pw * ph) ** 0.5)
    pw, ph = max(1, int(pw * s)), max(1, int(ph * s))
    def encode(im: PILImage.Image) -> str:
        if cancelled():
            return ""
        canvas = scale_frame(im, pw, ph, sprites.size)
        return base64.standard_b64encode(zlib.compress(canvas.tobytes(), 1)).decode()

    # PIL resize and zlib release the GIL, so threads give a real speedup
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
        blobs = {src: pool.map(encode, frames) for src, frames in sources.items()}
        data = {src: [(_IdAlloc.take(), b) for b in it] for src, it in blobs.items()}
    if cancelled():
        return None
    return KittyFrameSet(c, r, (pw, ph), data)


class _Placeholders:
    """Rich renderable: placeholder cells for one image id, centered in the widget."""

    def __init__(self, image_id: int, cols: int, rows: int, width: int, height: int) -> None:
        self.image_id, self.cols, self.rows = image_id, cols, rows
        self.width, self.height = width, height

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        i = self.image_id
        style = Style(color=f"rgb({(i >> 16) & 255},{(i >> 8) & 255},{i & 255})")
        left = max(0, (self.width - self.cols) // 2)
        top = max(0, self.height - self.rows)  # bottom aligned
        pad_l = " " * left
        pad_r = " " * max(0, self.width - left - self.cols)
        for _ in range(top):
            yield Segment(" " * self.width + "\n")
        for r in range(self.rows):
            rd = chr(_DIACRITICS[r])
            cells = "".join(f"{_PLACEHOLDER}{rd}{chr(_DIACRITICS[c])}" for c in range(self.cols))
            yield Segment(pad_l)
            yield Segment(cells, style)
            yield Segment(pad_r + "\n")


class KittySprite(Widget):
    DEFAULT_CSS = "KittySprite { width: 1fr; height: 1fr; }"

    def __init__(self, sprites: SpriteSet, cell: tuple[int, int], **kw) -> None:
        super().__init__(**kw)
        self.sprites = sprites
        self.cell = cell
        self.frameset: KittyFrameSet | None = None
        self.source = "idle"
        self.index = 0
        self._resize_timer = None
        self._prepared_for: tuple[int, int] | None = None

    def _write(self, data: str) -> None:
        driver = getattr(self.app, "_driver", None)
        if driver is not None and hasattr(driver, "write"):
            driver.write(data)

    def on_resize(self) -> None:
        if self._resize_timer:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(0.15, self._rebuild)

    def _rebuild(self) -> None:
        size = (self.size.width, self.size.height)
        if size == self._prepared_for or size[0] < 4 or size[1] < 4:
            return
        self._prepared_for = size
        self._prepare(size)

    @work(thread=True, exclusive=True, group="kitty-prepare")
    def _prepare(self, size: tuple[int, int]) -> None:
        worker = get_current_worker()
        fs = prepare_kitty(self.sprites, size[0], size[1], self.cell, lambda: worker.is_cancelled)
        if fs is not None and not worker.is_cancelled:
            self.app.call_from_thread(self._install, fs)

    def _install(self, fs: KittyFrameSet) -> None:
        old = self.frameset
        parts = []
        for frames in fs.data.values():
            for image_id, blob in frames:
                pw, ph = fs.pixel
                for off in range(0, len(blob), 4096):
                    chunk = blob[off:off + 4096]
                    more = 1 if off + 4096 < len(blob) else 0
                    if off == 0:
                        parts.append(_apc(a="t", f=32, s=pw, v=ph, o="z", i=image_id, q=2, m=more, payload=chunk))
                    else:
                        parts.append(_apc(m=more, q=2, payload=chunk))
                parts.append(_apc(a="p", U=1, i=image_id, c=fs.cols, r=fs.rows, q=2))
        self._write("".join(parts))
        fs.data = {k: [(i, "") for i, _ in v] for k, v in fs.data.items()}  # drop blobs
        self.frameset = fs
        self.refresh()
        if old:
            self._free(old)

    def _free(self, fs: KittyFrameSet) -> None:
        self._write("".join(_apc(a="d", d="I", i=i, q=2) for i in fs.ids()))

    def on_unmount(self) -> None:
        if self.frameset:
            self._free(self.frameset)
            self.frameset = None

    def show(self, source: str, index: int) -> None:
        if (source, index) != (self.source, self.index):
            self.source, self.index = source, index
            self.refresh()

    def render(self):
        fs = self.frameset
        if fs is None:
            return ""
        frames = fs.data.get(self.source) or fs.data["idle"]
        image_id = frames[min(self.index, len(frames) - 1)][0]
        return _Placeholders(image_id, fs.cols, fs.rows, self.size.width, self.size.height)


class KittyIcon(Widget):
    """A small static image (kitty only), e.g. the head of the figure in the header."""

    def __init__(self, image: PILImage.Image, cell: tuple[int, int], cols: int = 8, rows: int = 4, **kw) -> None:
        super().__init__(**kw)
        self.image, self.cell, self.cols, self.rows = image, cell, cols, rows
        self.image_id: int | None = None
        self.styles.width, self.styles.height = cols, rows

    def on_mount(self) -> None:
        driver = getattr(self.app, "_driver", None)
        if driver is None or not hasattr(driver, "write"):
            return
        pw, ph = self.cols * self.cell[0], self.rows * self.cell[1]
        im = self.image.copy()
        im.thumbnail((pw, ph), PILImage.Resampling.LANCZOS)
        canvas = PILImage.new("RGBA", (pw, ph), (0, 0, 0, 0))
        canvas.alpha_composite(im, ((pw - im.width) // 2, (ph - im.height) // 2))
        blob = base64.standard_b64encode(zlib.compress(canvas.tobytes(), 6)).decode()
        self.image_id = _IdAlloc.take()
        parts = []
        for off in range(0, len(blob), 4096):
            chunk, more = blob[off:off + 4096], 1 if off + 4096 < len(blob) else 0
            if off == 0:
                parts.append(_apc(a="t", f=32, s=pw, v=ph, o="z", i=self.image_id, q=2, m=more, payload=chunk))
            else:
                parts.append(_apc(m=more, q=2, payload=chunk))
        parts.append(_apc(a="p", U=1, i=self.image_id, c=self.cols, r=self.rows, q=2))
        driver.write("".join(parts))
        self.refresh()

    def on_unmount(self) -> None:
        driver = getattr(self.app, "_driver", None)
        if self.image_id and driver is not None and hasattr(driver, "write"):
            driver.write(_apc(a="d", d="I", i=self.image_id, q=2))

    def render(self):
        if self.image_id is None:
            return ""
        return _Placeholders(self.image_id, self.cols, self.rows, self.cols, self.rows)


class FallbackSprite(Container):
    """Sixel / half-block rendering via textual-image with pre-scaled frames."""

    DEFAULT_CSS = "FallbackSprite { width: 1fr; height: 1fr; align: center bottom; } FallbackSprite > * { width: auto; height: auto; }"

    def __init__(self, sprites: SpriteSet, cell: tuple[int, int], method: str, **kw) -> None:
        super().__init__(**kw)
        self.sprites, self.cell, self.method = sprites, cell, method
        self.cache: dict[str, list[PILImage.Image]] = {}
        self.source, self.index = "idle", 0
        self._resize_timer = None

    def compose(self) -> ComposeResult:
        from textual_image.widget import HalfcellImage, SixelImage
        cls = SixelImage if self.method == "sixel" else HalfcellImage
        self.img = cls()
        yield self.img

    def on_resize(self) -> None:
        if self._resize_timer:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(0.15, self._prepare_start)

    def _prepare_start(self) -> None:
        color = self.background_colors[1]
        self._bg = (color.r, color.g, color.b) if color.a > 0 else (18, 18, 18)
        self._prepare((self.size.width, self.size.height))

    @work(thread=True, exclusive=True, group="fallback-prepare")
    def _prepare(self, size: tuple[int, int]) -> None:
        cw, ch = self.cell
        c, r = fit_cells(*self.sprites.size, size[0], size[1], cw, ch)
        if c == 0:
            return
        pw, ph = c * cw, r * ch
        if self.method == "halfcell":  # 1 cell = 1x2 pixels
            pw, ph = c, r * 2
        cache = {a.source: [scale_frame(f, pw, ph, self.sprites.size) for f in a.frames]
                 for a in self.sprites.animations.values()}
        if self.method == "halfcell":
            # half blocks have no alpha: blend onto the background color up front
            bg = PILImage.new("RGBA", (pw, ph), self._bg + (255,))
            cache = {k: [PILImage.alpha_composite(bg, f).convert("RGB") for f in v] for k, v in cache.items()}
        self.app.call_from_thread(self._install, cache, c, r)

    def _install(self, cache, c: int, r: int) -> None:
        self.cache = cache
        self.img.styles.width, self.img.styles.height = c, r
        self._apply()

    def show(self, source: str, index: int) -> None:
        if (source, index) != (self.source, self.index):
            self.source, self.index = source, index
            self._apply()

    def _apply(self) -> None:
        frames = self.cache.get(self.source) or self.cache.get("idle")
        if frames:
            self.img.image = frames[min(self.index, len(frames) - 1)]


class Figure(Container):
    """Animates the current state of a StateController-driven figure."""

    DEFAULT_CSS = "Figure { width: 1fr; height: 1fr; }"
    TICK_HZ = 30

    def __init__(self, sprites: SpriteSet, method: str, cell: tuple[int, int], **kw) -> None:
        super().__init__(**kw)
        self.sprites = sprites
        self.method = method
        self.cell = cell
        self.state = State.IDLE
        self._t0 = time.monotonic()
        self.frame_changes = 0  # for diagnostics
        self.controller = StateController(self.set_state)

    def compose(self) -> ComposeResult:
        if self.method == "kitty":
            self.sprite = KittySprite(self.sprites, self.cell)
        else:
            self.sprite = FallbackSprite(self.sprites, self.cell, self.method)
        yield self.sprite

    def on_mount(self) -> None:
        self.set_interval(1 / self.TICK_HZ, self._tick)
        self._fps_mark = (time.monotonic(), 0)
        self.set_interval(2.0, self._log_fps)

    def _log_fps(self) -> None:
        t, n = self._fps_mark
        now = time.monotonic()
        anim = self.sprites.get(self.state.value)
        debug_log({"fps": round((self.frame_changes - n) / (now - t), 2), "target": anim.fps,
                   "anim_state": self.state.value})
        self._fps_mark = (now, self.frame_changes)

    def set_state(self, state: State) -> None:
        debug_log({"state": state.value})
        self.state = state
        self._t0 = time.monotonic()
        self._tick()

    def current_frame(self, now: float | None = None) -> tuple[str, int]:
        anim = self.sprites.get(self.state.value)
        t = (now or time.monotonic()) - self._t0
        n = len(anim.frames)
        idx = int(t * anim.fps) if anim.fps > 0 else 0
        idx = idx % n if anim.loop else min(idx, n - 1)
        return anim.source, idx

    def _tick(self) -> None:
        self.controller.tick()
        source, idx = self.current_frame()
        if (source, idx) != (self.sprite.source, self.sprite.index):
            self.frame_changes += 1
            self.sprite.show(source, idx)
