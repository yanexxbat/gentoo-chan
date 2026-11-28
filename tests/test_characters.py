from pathlib import Path

import pytest

from gentoo_chan.characters import available, load_character
from gentoo_chan.config import load_config
from gentoo_chan.prompts import system_prompt
from gentoo_chan.sprites import load_sprites
from gentoo_chan.states import ALL_STATES


def test_bundled_characters():
    assert {"gentoo-chan", "windows-chan"} <= set(available())


@pytest.mark.parametrize("name", ["gentoo-chan", "windows-chan"])
def test_every_state_has_own_frames(name):
    sprites = load_sprites(load_character(name).assets)
    assert all(sprites.get(s).source == s for s in ALL_STATES)


def test_persona_goes_into_system_prompt():
    c = load_character("windows-chan")
    text = system_prompt(Path("/p"), None, c.name, c.persona)
    assert text.startswith("You are windows-chan,")
    assert "- You are a Windows fan" in text
    assert "Gentoo nerd" not in text


def test_unknown_character(tmp_path):
    (tmp_path / "a" / "idle").mkdir(parents=True)
    (tmp_path / "a" / "idle" / "00.png").write_bytes(b"")
    with pytest.raises(ValueError, match="vorhanden: a"):
        load_character("nope", root=tmp_path)


def test_missing_persona_and_assets_override(tmp_path):
    (tmp_path / "x").mkdir()
    c = load_character("x", assets="/other/sprites", root=tmp_path)
    assert c.persona and c.assets == Path("/other/sprites")


def test_character_from_config_and_env(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[ui]\ncharacter = "windows-chan"\n')
    monkeypatch.delenv("GENTOO_CHAN_CHARACTER", raising=False)
    assert load_config(cfg).ui.character == "windows-chan"
    monkeypatch.setenv("GENTOO_CHAN_CHARACTER", "gentoo-chan")
    assert load_config(cfg).ui.character == "gentoo-chan"
