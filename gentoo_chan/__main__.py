"""Command line entry point."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .config import load_config
from .states import ALL_STATES


def _graphics(cfg, assets: Path):
    from .figure import detect_graphics
    from .sprites import load_sprites

    method, cell = detect_graphics(cfg.ui.graphics if cfg.ui.graphics != "none" else "auto")
    sprites = load_sprites(assets)
    return sprites, method, cell


def _character(cfg, name: str | None):
    from .characters import load_character

    try:
        return load_character(name or cfg.ui.character, cfg.ui.assets)
    except ValueError as e:
        print(e, file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gentoo-chan")
    char = argparse.ArgumentParser(add_help=False)
    char.add_argument("-c", "--character", default=argparse.SUPPRESS, metavar="NAME",
                      help="character from assets/characters/ (default: [ui] character, gentoo-chan)")
    p.add_argument("-c", "--character", default=None, metavar="NAME",
                   help="character from assets/characters/ (default: [ui] character, gentoo-chan)")
    sub = p.add_subparsers(dest="cmd")
    pv = sub.add_parser("preview", help="show an animation state", parents=[char])
    pv.add_argument("state", nargs="?", default="idle", choices=ALL_STATES)
    pv.add_argument("--graphics", choices=["auto", "kitty", "sixel", "halfcell"])
    pv.add_argument("--cycle", type=float, default=0.0, metavar="SEC", help="switch state every SEC seconds")
    sub.add_parser("toolcheck", help="test streaming and tool calling against the backend")
    sub.add_parser("characters", help="list the available characters")
    p.add_argument("-C", "--dir", default=".", help="project directory (default: current directory)")
    args = p.parse_args(argv)
    cfg = load_config()

    if args.cmd == "preview":
        if args.graphics:
            cfg.ui.graphics = args.graphics
        from .preview import PreviewApp

        character = _character(cfg, args.character)
        if character is None:
            return 2
        sprites, method, cell = _graphics(cfg, character.assets)
        PreviewApp(sprites, method, cell, args.state, args.cycle).run()
        return 0

    if args.cmd == "characters":
        from .characters import available

        current = args.character or cfg.ui.character
        for name in available():
            print(f"{'→' if name == current else ' '} {name}")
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
    character = _character(cfg, args.character)
    if character is None:
        return 2
    sprites, method, cell = (None, "none", (10, 20))
    if cfg.ui.graphics != "none":
        try:
            sprites, method, cell = _graphics(cfg, character.assets)
        except FileNotFoundError as e:
            print(f"Sprites fehlen ({e}), Figur ausgeblendet.", file=sys.stderr)
    if "GENTOO_CHAN_MODEL" not in os.environ:
        from .models import load_last_model

        cfg.backend.model = load_last_model() or cfg.backend.model
    app = GentooChan(cfg, sprites, method, cell, root, character)
    try:
        app.run()
    finally:
        if app.server.proc is not None:
            app.server.stop()  # own llama-server: stopping it frees the VRAM
        elif not _other_instances():
            # free the VRAM now instead of after Ollama's 5 minute keep-alive,
            # unless another gentoo-chan window still uses the model
            app.client.unload_sync()
    return 0


def _other_instances() -> bool:
    """True if another interactive gentoo-chan process is running."""
    me = os.getpid()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == me:
            continue
        try:
            args = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        # only python processes that run gentoo-chan (not a terminal or editor with it in argv)
        if len(args) < 2 or not os.path.basename(args[0]).startswith(b"python"):
            continue
        runs_us = os.path.basename(args[1]) == b"gentoo-chan" or args[1:3] == [b"-m", b"gentoo_chan"]
        if runs_us and not {b"preview", b"toolcheck", b"characters"} & set(args):
            return True
    return False


if __name__ == "__main__":
    sys.exit(main())
