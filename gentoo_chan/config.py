"""Configuration: defaults, overridden by ~/.config/gentoo-chan/config.toml and env vars."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "gentoo-chan" / "config.toml"
PACKAGE_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class BackendConfig:
    base_url: str = "http://localhost:11434/v1"
    api_key: str = "ollama"
    model: str = "qwen3.5:9b"
    context: int = 32768
    temperature: float = 0.6
    max_tokens: int = 4096
    think: bool = True
    think_budget: int = 12000  # characters; longer thinking is treated as a loop


@dataclass
class UIConfig:
    graphics: str = "auto"  # auto | kitty | sixel | halfcell | none
    figure_width: int = 38  # percent of terminal width
    hide_below: int = 80  # hide figure if terminal is narrower (columns)
    min_hold: float = 0.6  # seconds every state stays visible at least
    sleep_after: float = 180.0  # seconds idle until "sleeping"
    character: str = "gentoo-chan"  # folder in assets/characters/
    assets: str = ""  # optional: other sprite folder (overrides the character's sprites)


@dataclass
class LlamaCppConfig:
    server: str = "llama-server"
    models_dir: str = "~/.local/share/gentoo-chan/models"  # *.gguf here show up in /model
    # applied to every GGUF model; per-model extras go into [models."<name>"] args = [...]
    args: list = field(default_factory=lambda: ["-ngl", "999", "-fa", "on"])


@dataclass
class Config:
    backend: BackendConfig = field(default_factory=BackendConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    llamacpp: LlamaCppConfig = field(default_factory=LlamaCppConfig)
    models: dict = field(default_factory=dict)  # name -> {"args": [...]}

    def model_args(self, name: str) -> list[str]:
        return [str(a) for a in self.models.get(name, {}).get("args", [])]

    def model_context(self, name: str) -> int:
        """Per-model context length ([models."<name>"] context = N), else [backend] context."""
        return int(self.models.get(name, {}).get("context", self.backend.context))


def _apply(obj, data: dict) -> None:
    names = {f.name: f for f in fields(obj)}
    for k, v in data.items():
        if k in names:
            setattr(obj, k, type(getattr(obj, k))(v))


def load_config(path: Path = CONFIG_PATH) -> Config:
    cfg = Config()
    if path.exists():
        with path.open("rb") as f:
            data = tomllib.load(f)
        _apply(cfg.backend, data.get("backend", {}))
        _apply(cfg.ui, data.get("ui", {}))
        _apply(cfg.llamacpp, data.get("llamacpp", {}))
        cfg.models.update(data.get("models", {}))
    env = {
        "GENTOO_CHAN_URL": ("backend", "base_url"),
        "GENTOO_CHAN_MODEL": ("backend", "model"),
        "GENTOO_CHAN_CONTEXT": ("backend", "context"),
        "GENTOO_CHAN_GRAPHICS": ("ui", "graphics"),
        "GENTOO_CHAN_CHARACTER": ("ui", "character"),
    }
    for var, (section, key) in env.items():
        if var in os.environ:
            _apply(getattr(cfg, section), {key: os.environ[var]})
    return cfg
