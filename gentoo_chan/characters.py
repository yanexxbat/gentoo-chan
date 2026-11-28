"""Characters: assets/characters/<name>/ holds the sprites, manifest.toml and persona.txt."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import PACKAGE_ROOT

CHARACTERS_DIR = PACKAGE_ROOT / "assets" / "characters"
DEFAULT = "gentoo-chan"
FALLBACK_PERSONA = "Short, calm, direct."


@dataclass
class Character:
    name: str
    assets: Path  # sprite folder: <state>/*.png + manifest.toml
    persona: str  # personality lines for the system prompt


def available(root: Path = CHARACTERS_DIR) -> list[str]:
    """Character folders that contain idle frames."""
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir() if any((d / "idle").glob("*.png")))


def load_character(name: str, assets: str = "", root: Path = CHARACTERS_DIR) -> Character:
    """Character `name`. `assets` (config ui.assets) overrides only the sprite folder."""
    folder = root / name
    if not folder.is_dir():
        known = ", ".join(available(root)) or "keine"
        raise ValueError(f"Charakter {name!r} nicht gefunden (vorhanden: {known})")
    persona_file = folder / "persona.txt"
    persona = persona_file.read_text().strip() if persona_file.is_file() else FALLBACK_PERSONA
    return Character(name=name, assets=Path(assets).expanduser() if assets else folder, persona=persona)
