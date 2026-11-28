#!/usr/bin/env python3
"""Cut a labelled character sheet into <character dir>/<state>/00.png.

Expected sheet: transparent background, one pose per state, a label pill under every pose,
labels in reading order = STATE_ORDER. Each pose (plus nearby effect symbols) is assigned to the
nearest label in its row. Faint background haze is removed, edges are kept. All poses keep the
sheet's scale and are placed on one common canvas, anchored bottom-center on the body.

usage: slice_sheet.py SHEET [OUT_DIR] [--order idle,listening,...] [--label-color R,G,B] [--upscale 3]
OUT_DIR defaults to the directory of SHEET (assets/characters/<name>/).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gentoo_chan.states import ALL_STATES  # noqa: E402

STATE_ORDER = ["idle", "listening", "thinking", "talking", "reading", "writing",
               "running", "asking", "success", "error", "sleeping"]
SOLID = 64  # alpha that counts as "part of something"
MIN_PIXELS = 40  # smaller components are specks
EDGE = 3  # keep soft pixels this close to solid parts
MARGIN = 12
PILL_MARGIN = 3  # px around the detected pill (outline glow)


def components(mask: bytearray, w: int, h: int) -> list[dict]:
    seen = bytearray(w * h)
    out = []
    for start in range(w * h):
        if not mask[start] or seen[start]:
            continue
        q = deque([start])
        seen[start] = 1
        pix = []
        x0, y0, x1, y1 = w, h, 0, 0
        while q:
            i = q.popleft()
            pix.append(i)
            x, y = i % w, i // w
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for j in (i - 1 if x else -1, i + 1 if x < w - 1 else -1, i - w, i + w):
                if 0 <= j < w * h and mask[j] and not seen[j]:
                    seen[j] = 1
                    q.append(j)
        out.append({"pix": pix, "box": (x0, y0, x1 + 1, y1 + 1), "n": len(pix)})
    return out


def _outline(p: tuple[int, int, int, int]) -> bool:
    """Light purple of the label outline."""
    r, g, b, a = p
    return a >= 180 and 95 <= b <= 230 and b >= r + 25 and b >= g + 45 and r >= 70


def find_outline_pills(img: Image.Image) -> list[tuple[float, float, float, float]]:
    """Pills with a light purple outline (they may touch the feet and share their colour).

    Each pill gives a thin top and bottom edge line; pair them into the stadium's bounding box.
    """
    w, h = img.size
    px = img.load()
    edge = bytearray(1 if _outline(px[i % w, i // w]) else 0 for i in range(w * h))
    lines = [c for c in components(edge, w, h)
             if c["n"] >= 40 and 50 <= c["box"][2] - c["box"][0] <= 130 and c["box"][3] - c["box"][1] <= 25]
    pills = []
    for top in sorted(lines, key=lambda c: c["box"][1]):
        for bot in lines:
            dy = bot["box"][3] - top["box"][1]
            ox = min(top["box"][2], bot["box"][2]) - max(top["box"][0], bot["box"][0])
            if bot is not top and 20 <= dy <= 45 and ox > 40 and bot["box"][1] > top["box"][1] + 10:
                if not any(top in pr or bot in pr for pr in pills):
                    pills.append((top, bot))
                break
    boxes = []
    for top, bot in pills:
        y0, y1 = top["box"][1], bot["box"][3]
        r = (y1 - y0) / 2  # the edge lines stop where the round ends begin
        boxes.append((min(top["box"][0], bot["box"][0]) - r, y0, max(top["box"][2], bot["box"][2]) + r, y1))
    return boxes


def find_fill_pills(img: Image.Image, ref: tuple[int, ...], tol: int = 40) -> list[tuple[int, int, int, int]]:
    """Solid pills of one colour (`ref`, RGB) with light text on them.

    Rows are scanned for long runs of the pill colour (short gaps from the letters are bridged);
    runs stacked over 22..45 rows form one pill. Works when a pill touches the feet.
    """
    w, h = img.size
    px = img.load()
    gap, min_run, vgap = 10, 90, 6

    def near(p) -> bool:
        return p[3] >= 200 and sum(abs(a - b) for a, b in zip(p[:3], ref)) <= tol

    boxes: list[list[int]] = []
    for y in range(h):
        runs, start, last = [], None, -gap - 1
        for x in range(w):
            if near(px[x, y]):
                if start is None or x - last > gap:
                    if start is not None:
                        runs.append((start, last + 1))
                    start = x
                last = x
        if start is not None:
            runs.append((start, last + 1))
        for r0, r1 in runs:
            if r1 - r0 < min_run:
                continue
            for b in boxes:
                if y - b[3] <= vgap and min(b[2], r1) - max(b[0], r0) > 0.6 * (r1 - r0):
                    b[0], b[2], b[3] = min(b[0], r0), max(b[2], r1), y
                    break
            else:
                boxes.append([r0, y, r1, y])
    boxes = [b for b in boxes if 22 <= b[3] - b[1] + 1 <= 45]
    if not boxes:
        return []
    # where a pill touches the feet its top rows merge with the shoes; all pills have the same
    # height, so the top is taken from the bottom edge and the common height
    height = sorted(b[3] - b[1] + 1 for b in boxes)[len(boxes) // 2]
    return [(x0, min(y0, y1 + 1 - height), x1, y1 + 1) for x0, y0, x1, y1 in boxes]


def upscale(files: list[Path], factor: float) -> None:
    """Real-ESRGAN anime model 4x (keeps alpha), then Lanczos down to `factor` x the original size."""
    exe = shutil.which("realesrgan-ncnn-vulkan")
    if not exe:
        sys.exit("realesrgan-ncnn-vulkan not found (emerge media-gfx/realesrgan-ncnn-vulkan)")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in", Path(tmp) / "out"
        src.mkdir()
        dst.mkdir()
        for i, f in enumerate(files):
            shutil.copy(f, src / f"{i:03d}.png")
        subprocess.run([exe, "-i", str(src), "-o", str(dst), "-n", "realesrgan-x4plus-anime", "-s", "4",
                        "-f", "png"], check=True, stderr=subprocess.DEVNULL)
        for i, f in enumerate(files):
            orig = Image.open(f)
            big = Image.open(dst / f"{i:03d}.png").convert("RGBA")
            size = (round(orig.width * factor), round(orig.height * factor))
            big.resize(size, Image.Resampling.LANCZOS).save(f)
            print(f"upscaled {f} -> {size[0]}x{size[1]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("sheet", type=Path)
    ap.add_argument("assets", type=Path, nargs="?", help="output directory (default: directory of SHEET)")
    ap.add_argument("--order", default=",".join(STATE_ORDER))
    ap.add_argument("--label-color", metavar="R,G,B",
                    help="labels are solid pills of this colour (default: pills with a light purple outline)")
    ap.add_argument("--upscale", type=float, default=0, metavar="N",
                    help="upscale the cut frames with realesrgan-ncnn-vulkan (anime model, 4x) and store them at N x")
    args = ap.parse_args()
    order = args.order.split(",")
    args.assets = args.assets or args.sheet.resolve().parent
    assert set(order) <= set(ALL_STATES), "unknown state in --order"

    img = Image.open(args.sheet).convert("RGBA")
    w, h = img.size
    alpha = img.getchannel("A")
    # find the label pills, rebuild their stadium shape and remove exactly that area
    if args.label_color:
        ref = tuple(int(v) for v in args.label_color.split(","))
        boxes = find_fill_pills(img, ref)
    else:
        boxes = find_outline_pills(img)
    if len(boxes) != len(order):
        hint = "" if args.label_color else " (labels without a light purple outline: try --label-color R,G,B)"
        sys.exit(f"found {len(boxes)} labels, expected {len(order)}{hint}")
    pill_img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(pill_img)
    labels = []
    for x0, y0, x1, y1 in boxes:
        r = (y1 - y0) / 2 + PILL_MARGIN
        draw.rounded_rectangle((x0 - PILL_MARGIN, y0 - PILL_MARGIN, x1 + PILL_MARGIN, y1 + PILL_MARGIN),
                               radius=r, fill=255)
        labels.append({"box": (int(x0), int(y0), int(x1), int(y1))})
    alpha = Image.composite(Image.new("L", (w, h), 0), alpha, pill_img)
    img.putalpha(alpha)

    mask = bytearray(1 if a >= SOLID else 0 for a in alpha.get_flattened_data())
    parts = [c for c in components(mask, w, h) if c["n"] >= MIN_PIXELS]

    # labels in reading order: group into rows by y, then sort by x
    labels.sort(key=lambda c: c["box"][1])
    rows: list[list[dict]] = []
    for c in labels:
        if rows and abs(c["box"][1] - rows[-1][0]["box"][1]) < 40:
            rows[-1].append(c)
        else:
            rows.append([c])
    ordered = [c for row in rows for c in sorted(row, key=lambda c: c["box"][0])]
    row_bottoms = [max(c["box"][3] for c in row) for row in rows]

    def label_center(c):
        x0, _, x1, _ = c["box"]
        return (x0 + x1) / 2

    # assign every part to the nearest label in the row it belongs to (row = first label row below it)
    groups: dict[str, list[dict]] = {s: [] for s in order}
    for p in parts:
        cy = (p["box"][1] + p["box"][3]) / 2
        r = next((i for i, b in enumerate(row_bottoms) if cy < b), len(rows) - 1)
        cx = (p["box"][0] + p["box"][2]) / 2
        cand = [(abs(label_center(l) - cx), ordered.index(l)) for l in rows[r]]
        groups[order[min(cand)[1]]].append(p)

    # alpha cleanup: keep soft pixels only near solid parts that belong to a pose
    keep = Image.new("L", (w, h), 0)
    kp = keep.load()
    for g in groups.values():
        for p in g:
            for i in p["pix"]:
                kp[i % w, i // w] = 255
    keep = keep.filter(ImageFilter.MaxFilter(2 * EDGE + 1))
    clean = img.copy()
    clean.putalpha(Image.composite(alpha, Image.new("L", (w, h), 0), keep))

    # crop each pose; anchor = bottom of the pose, horizontal center of its largest part (the body)
    crops = {}
    for state, g in groups.items():
        if not g:
            sys.exit(f"no pose found for {state}")
        x0 = min(p["box"][0] for p in g) - EDGE
        y0 = min(p["box"][1] for p in g) - EDGE
        x1 = max(p["box"][2] for p in g) + EDGE
        y1 = max(p["box"][3] for p in g) + EDGE
        body = max(g, key=lambda p: p["n"])
        cx = (body["box"][0] + body["box"][2]) / 2
        crops[state] = (clean.crop((x0, y0, x1, y1)), cx - x0)

    half = max(max(ax, im.width - ax) for im, ax in crops.values())
    cw = int(2 * half + 2 * MARGIN)
    ch = max(im.height for im, _ in crops.values()) + 2 * MARGIN
    for state, (im, ax) in crops.items():
        canvas = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        canvas.alpha_composite(im, (int(round(cw / 2 - ax)), ch - MARGIN - im.height))
        out = args.assets / state
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("*.png"):
            old.unlink()
        canvas.save(out / "00.png")
        print(f"{state:10s} {len(groups[state])} parts -> {out / '00.png'}")
    print(f"canvas {cw}x{ch}")
    if args.upscale:
        upscale([args.assets / s / "00.png" for s in order], args.upscale)


if __name__ == "__main__":
    main()
