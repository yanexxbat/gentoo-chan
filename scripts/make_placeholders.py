#!/usr/bin/env python3
"""Generate plain placeholder sprites: <dir>/<state>/NN.png (512x768 RGBA, transparent).

usage: make_placeholders.py [DIR]   (default: assets/characters/placeholder)
"""

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gentoo_chan.states import ALL_STATES  # noqa: E402

W, H = 512, 768
FRAMES = 6
COLORS = {
    "idle": (150, 150, 170), "listening": (90, 170, 230), "thinking": (170, 120, 230),
    "reading": (90, 200, 160), "writing": (230, 180, 80), "running": (230, 120, 70),
    "talking": (120, 200, 230), "asking": (240, 210, 90), "success": (110, 210, 110),
    "error": (230, 80, 80), "sleeping": (110, 110, 140),
}


def frame(state: str, i: int, n: int) -> Image.Image:
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = COLORS[state]
    d.rounded_rectangle((16, 16, W - 16, H - 16), radius=40, outline=c + (255,), width=6, fill=c + (40,))
    font = ImageFont.load_default(size=56)
    small = ImageFont.load_default(size=32)
    d.text((W / 2, H * 0.42), state, font=font, fill=(255, 255, 255, 255), anchor="mm",
           stroke_width=3, stroke_fill=(0, 0, 0, 255))
    d.text((W / 2, H * 0.50), f"{i + 1}/{n}", font=small, fill=c + (255,), anchor="mm")
    # moving dot so the animation speed is visible
    a = 2 * math.pi * i / n
    x, y = W / 2 + 140 * math.cos(a), H * 0.72 + 60 * math.sin(a)
    d.ellipse((x - 24, y - 24, x + 24, y + 24), fill=c + (255,))
    return im


def main() -> None:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "assets" / "characters" / "placeholder"
    for state in ALL_STATES:
        out = root / state
        out.mkdir(parents=True, exist_ok=True)
        for i in range(FRAMES):
            frame(state, i, FRAMES).save(out / f"{i:02d}.png")
    print(f"wrote {len(ALL_STATES)} x {FRAMES} frames to {root}")


if __name__ == "__main__":
    main()
