"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config
from .states import ALL_STATES


def _graphics(cfg):
    from .figure import detect_graphics
    from .sprites import load_sprites

    method, cell = detect_graphics(cfg.ui.graphics if cfg.ui.graphics != "none" else "auto")
    sprites = load_sprites(Path(cfg.ui.assets))
    return sprites, method, cell


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gentoo-chan")
    sub = p.add_subparsers(dest="cmd")
    pv = sub.add_parser("preview", help="show an animation state")
    pv.add_argument("state", nargs="?", default="idle", choices=ALL_STATES)
    pv.add_argument("--graphics", choices=["auto", "kitty", "sixel", "halfcell"])
    pv.add_argument("--cycle", type=float, default=0.0, metavar="SEC", help="switch state every SEC seconds")
    sub.add_parser("toolcheck", help="test streaming and tool calling against the backend")
    p.add_argument("-C", "--dir", default=".", help="project directory (default: current directory)")
    args = p.parse_args(argv)
    cfg = load_config()

    if args.cmd == "preview":
        if args.graphics:
            cfg.ui.graphics = args.graphics
        from .preview import PreviewApp

        sprites, method, cell = _graphics(cfg)
        PreviewApp(sprites, method, cell, args.state, args.cycle).run()
        return 0

    if args.cmd == "toolcheck":
        from .toolcheck import run

        return run(cfg.backend)

    from .app import GentooChan

    root = Path(args.dir).resolve()
    if not root.is_dir():
        print(f"kein Verzeichnis: {root}", file=sys.stderr)
        return 2
    if root == Path.home() or root == Path("/"):
        print(f"Projektverzeichnis {root} ist zu weit gefasst. Bitte in einem Projektordner starten.",
              file=sys.stderr)
        return 2
    sprites, method, cell = (None, "none", (10, 20))
    if cfg.ui.graphics != "none":
        try:
            sprites, method, cell = _graphics(cfg)
        except FileNotFoundError as e:
            print(f"Sprites fehlen ({e}), Figur ausgeblendet.", file=sys.stderr)
    GentooChan(cfg, sprites, method, cell, root).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
