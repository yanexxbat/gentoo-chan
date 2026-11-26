"""Headless UI tests: layout and event -> state mapping."""

from pathlib import Path

import pytest

from gentoo_chan.app import ApprovalPanel, GentooChan
from gentoo_chan.config import Config, PACKAGE_ROOT
from gentoo_chan.sprites import load_sprites
from gentoo_chan.states import State
from gentoo_chan.toolparse import ToolCall
from test_agent import D, FakeClient

SPRITES = load_sprites(PACKAGE_ROOT / "assets")


def make_app(proj, script=()):
    cfg = Config()
    cfg.ui.min_hold = 0.05
    app = GentooChan(cfg, SPRITES, "halfcell", (10, 20), proj)
    fake = FakeClient(script)

    async def prepare():
        return "fake"

    async def warmup():
        return None

    fake.prepare, fake.warmup, fake.model, fake.is_ollama = prepare, warmup, "fake", True
    app.client = fake
    app.agent.client = fake
    return app


@pytest.mark.parametrize("width,display,pct", [(70, False, None), (100, True, 28), (150, True, 38)])
async def test_figure_layout(tmp_path, width, display, pct):
    app = make_app(tmp_path)
    async with app.run_test(size=(width, 40)) as pilot:
        await pilot.pause(0.1)
        assert app.figure.display is display
        if pct:
            assert app.figure.styles.width.value == pct


async def test_states_follow_events(tmp_path):
    (tmp_path / "a.py").write_text("port = 8080\n")
    app = make_app(tmp_path, [
        D(thinking="lesen", calls=[ToolCall("read_file", {"path": "a.py"})]),
        D(calls=[ToolCall("edit_file", {"path": "a.py", "old": "8080", "new": "9090"})]),
        D(text="Erledigt, Port ist 9090."),
    ])
    seen = []
    async with app.run_test(size=(150, 40)) as pilot:
        ctl = app.figure.controller
        orig = ctl._on_change
        ctl._on_change = lambda s: (seen.append(s), orig(s))
        await pilot.click("#prompt")
        await pilot.press(*"mach")
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause(0.05)
            if app.query_one(ApprovalPanel).has_class("active"):
                await pilot.press("j")
            if not app.busy and seen and seen[-1] == State.IDLE:
                break
        await pilot.pause(0.3)
    assert (tmp_path / "a.py").read_text() == "port = 9090\n"
    order = [State.LISTENING, State.THINKING, State.READING, State.ASKING, State.WRITING, State.SUCCESS, State.IDLE]
    it = iter(seen)
    assert all(s in it for s in order), seen


async def test_backend_error_shows_error_state(tmp_path):
    app = make_app(tmp_path)

    async def boom(*a, **k):
        raise ConnectionError("kein Server")
        yield

    app.agent.client.stream = boom
    seen = []
    async with app.run_test(size=(150, 40)) as pilot:
        ctl = app.figure.controller
        orig = ctl._on_change
        ctl._on_change = lambda s: (seen.append(s), orig(s))
        await pilot.click("#prompt")
        await pilot.press(*"hi", "enter")
        await pilot.pause(0.5)
    assert State.ERROR in seen


async def test_discarded_attempt_is_removed_from_log(tmp_path):
    from textual.widgets import Markdown
    from gentoo_chan.app import ThinkBlock
    garbage = "1415926535" * 80
    app = make_app(tmp_path, [D(thinking="Pi = 3." + garbage), D(text="Pi: 3.1415926535")])
    async with app.run_test(size=(150, 40)) as pilot:
        await pilot.click("#prompt")
        await pilot.press(*"pi", "enter")
        for _ in range(60):
            await pilot.pause(0.05)
            if not app.busy:
                break
        await pilot.pause(0.2)
        thinks = list(app.query(ThinkBlock))
        answers = [m.source for m in app.query(Markdown)]
        notices = [str(w.render()) for w in app.query("NoticeLine")]
    assert all(garbage not in "".join(t._buf) for t in thinks)
    assert answers == ["Pi: 3.1415926535"]
    assert any("verworfen" in n for n in notices)
