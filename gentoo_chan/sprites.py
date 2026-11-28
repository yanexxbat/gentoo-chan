"""Sprite loading: <character dir>/<state>/*.png plus <character dir>/manifest.toml."""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from .states import ALL_STATES

DEFAULT_FPS = 6.0


@dataclass
class Animation:
    state: str
    frames: list[Image.Image]
    fps: float = DEFAULT_FPS
    loop: bool = True
    hold: float = 1.0  # seconds a non-looping animation stays on its last frame
    source: str = ""  # state whose frames are actually used (fallback -> "idle")

    @property
    def duration(self) -> float:
        return len(self.frames) / self.fps if self.fps > 0 else 0.0


@dataclass
class SpriteSet:
    animations: dict[str, Animation] = field(default_factory=dict)
    size: tuple[int, int] = (0, 0)  # pixel size of the original frames (max)

    def get(self, state: str) -> Animation:
        return self.animations.get(state) or self.animations["idle"]


def load_manifest(assets: Path) -> dict:
    path = assets / "manifest.toml"
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def load_sprites(assets: Path) -> SpriteSet:
    """Load all states. Missing states fall back to idle; idle must exist."""
    manifest = load_manifest(assets)
    defaults = manifest.get("default", {})
    raw: dict[str, list[Image.Image]] = {}
    for state in ALL_STATES:
        d = assets / state
        files = sorted(d.glob("*.png")) if d.is_dir() else []
        if files:
            raw[state] = [Image.open(p).convert("RGBA") for p in files]
    if "idle" not in raw:
        raise FileNotFoundError(f"no frames in {assets / 'idle'}")

    w = max(im.width for frames in raw.values() for im in frames)
    h = max(im.height for frames in raw.values() for im in frames)
    sprites = SpriteSet(size=(w, h))
    for state in ALL_STATES:
        cfg = {**defaults, **manifest.get(state, {})}
        source = state if state in raw else "idle"
        if source != state:
            cfg = {**defaults, **manifest.get("idle", {})}
        sprites.animations[state] = Animation(
            state=state,
            frames=raw[source],
            fps=float(cfg.get("fps", DEFAULT_FPS)),
            loop=bool(cfg.get("loop", True)),
            hold=float(cfg.get("hold", 1.0)),
            source=source,
        )
    return sprites


def fit_cells(img_w: int, img_h: int, cols: int, rows: int, cell_w: int, cell_h: int) -> tuple[int, int]:
    """Largest cell box (cols, rows) that holds the image aspect-correct inside cols x rows."""
    if cols <= 0 or rows <= 0:
        return 0, 0
    scale = min(cols * cell_w / img_w, rows * cell_h / img_h)
    c = max(1, min(cols, math.ceil(img_w * scale / cell_w)))
    r = max(1, min(rows, math.ceil(img_h * scale / cell_h)))
    return c, r


def scale_frame(img: Image.Image, canvas_w: int, canvas_h: int, ref: tuple[int, int]) -> Image.Image:
    """Scale `img` into a transparent canvas, keeping its size relative to the reference size.

    All frames share one scale factor (derived from `ref`, the largest frame size), so frames
    of different sizes do not jump. Anchored bottom-center.
    """
    scale = min(canvas_w / ref[0], canvas_h / ref[1])
    w = max(1, round(img.width * scale))
    h = max(1, round(img.height * scale))
    scaled = img.resize((w, h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    canvas.alpha_composite(scaled, ((canvas_w - w) // 2, canvas_h - h))
    return canvas


def head_icon(img: Image.Image) -> Image.Image:
    """Square crop around the head of a full-body frame (top part of the visible figure)."""
    box = img.getchannel("A").point(lambda a: 255 if a > 128 else 0).getbbox()
    if not box:
        return img
    x0, y0, x1, y1 = box
    side = max(8, int((y1 - y0) * 0.24))
    band = img.crop((x0, y0, x1, y0 + side)).getchannel("A").point(lambda a: 255 if a > 128 else 0).getbbox()
    cx = x0 + ((band[0] + band[2]) / 2 if band else (x1 - x0) / 2)
    left = int(cx - side / 2)
    return img.crop((left, y0, left + side, y0 + side))
