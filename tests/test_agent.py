"""Agent loop with a scripted fake client."""

from pathlib import Path

import pytest

from gentoo_chan import agent as A
from gentoo_chan.agent import Agent
from gentoo_chan.backend import Done, TextDelta, ThinkDelta
from gentoo_chan.config import BackendConfig
from gentoo_chan.toolparse import ToolCall
from gentoo_chan.tools import Tools


class FakeClient:
    def __init__(self, script):
        self.cfg = BackendConfig()
        self.script = list(script)
        self.calls = []  # (think, n_messages)

    async def stream(self, messages, tools=None, think=None):
        self.calls.append((think, len(messages)))
        done = self.script.pop(0)
        if done.thinking:
            yield ThinkDelta(done.thinking)
        if done.text:
            yield TextDelta(done.text)
        yield done


def D(text="", calls=(), thinking="", finish=None):
    return Done(text, thinking, list(calls), finish or ("tool_calls" if calls else "stop"), {"prompt_tokens": 10})


class Approver:
    def __init__(self, answer=True):
        self.answer = answer

    async def __call__(self, req):
        return self.answer


@pytest.fixture
def proj(tmp_path):
    (tmp_path / "a.py").write_text("port = 8080\n")
    return tmp_path


async def run(proj, script, answer=True, think=True):
    client = FakeClient(script)
    ag = Agent(client, Tools(proj, Approver(answer)), proj)
    ag.think = think
    events = []

    async def emit(ev):
        events.append(ev)

    await ag.run("Port auf 9090", emit)
    return ag, client, events


async def test_read_edit_answer(proj):
    ag, client, events = await run(proj, [
        D(calls=[ToolCall("read_file", {"path": "a.py"})]),
        D(calls=[ToolCall("edit_file", {"path": "a.py", "old": "8080", "new": "9090"})]),
        D(text="Erledigt."),
    ])
    assert (proj / "a.py").read_text() == "port = 9090\n"
    kinds = [type(e).__name__ for e in events]
    assert kinds.count("ToolStart") == 2 and kinds[-1] == "TurnDone"
    roles = [m["role"] for m in ag.messages]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "tool", "assistant"]
    assert ag.messages[2]["tool_calls"][0]["function"]["name"] == "read_file"


async def test_broken_json_gets_error_result_then_retry(proj):
    bad = ToolCall("read_file", {}, error="invalid JSON arguments")
    ag, client, events = await run(proj, [
        D(calls=[bad]),
        D(calls=[ToolCall("read_file", {"path": "a.py"})]),
        D(text="ok"),
    ])
    tool_msgs = [m for m in ag.messages if m["role"] == "tool"]
    assert "not valid JSON" in tool_msgs[0]["content"]
    assert "port = 8080" in tool_msgs[1]["content"]
    assert any(isinstance(e, A.Notice) and "Kaputtes JSON" in e.text for e in events)
    assert isinstance(events[-1], A.TurnDone)


async def test_repeated_broken_json_gives_up(proj):
    bad = lambda: ToolCall("read_file", {}, error="bad")
    ag, client, events = await run(proj, [D(calls=[bad()]) for _ in range(5)])
    assert isinstance(events[-1], A.TurnError)
    assert len(client.calls) == A.MAX_PARSE_RETRIES + 1


async def test_empty_answer_after_thinking_is_retried_without_thinking(proj):
    ag, client, events = await run(proj, [
        D(thinking="Ich lese die Datei."),
        D(calls=[ToolCall("read_file", {"path": "a.py"})]),
        D(text="Fertig."),
    ])
    assert [t for t, _ in client.calls] == [True, False, True]
    assert any(isinstance(e, A.Notice) and "Leere Antwort" in e.text for e in events)
    assert events[-1].text == "Fertig."


async def test_rejection_ends_turn(proj):
    ag, client, events = await run(proj, [
        D(calls=[ToolCall("edit_file", {"path": "a.py", "old": "8080", "new": "9090"}),
                 ToolCall("run_shell", {"command": "true"})]),
        D(text="darf nicht mehr gefragt werden"),
    ], answer=False)
    assert (proj / "a.py").read_text() == "port = 8080\n"
    assert isinstance(events[-1], A.TurnDone) and events[-1].rejected
    assert len(client.calls) == 1
    tool_msgs = [m for m in ag.messages if m["role"] == "tool"]
    assert len(tool_msgs) == 2 and all("rejected" in m["content"] for m in tool_msgs)


async def test_tool_error_is_reported_to_model(proj):
    ag, client, events = await run(proj, [
        D(calls=[ToolCall("read_file", {"path": "../../etc/passwd"})]),
        D(text="Geht nicht."),
    ])
    tool_msg = [m for m in ag.messages if m["role"] == "tool"][0]
    assert tool_msg["content"].startswith("ERROR:") and "außerhalb" in tool_msg["content"]
    assert any(isinstance(e, A.ToolEnd) and not e.ok for e in events)


async def test_gentoo_md_goes_into_system_prompt(proj):
    (proj / "GENTOO.md").write_text("Nutze nur tabs.")
    ag = Agent(FakeClient([]), Tools(proj, Approver()), proj)
    assert "Nutze nur tabs." in ag.messages[0]["content"]


async def test_compact_replaces_history(proj):
    client = FakeClient([D(text="Hallo"), D(text="- Ziel: Port ändern")])
    ag = Agent(client, Tools(proj, Approver()), proj)

    async def emit(ev):
        pass

    await ag.run("hi", emit)
    summary = await ag.compact()
    assert summary == "- Ziel: Port ändern"
    assert [m["role"] for m in ag.messages] == ["system", "user", "assistant"]
    assert "Port ändern" in ag.messages[1]["content"]


DIGITS = "1415926535" * 80  # 800 characters without whitespace


async def test_runaway_thinking_is_discarded_and_retried_without_thinking(proj):
    ag, client, events = await run(proj, [D(thinking="Pi = 3." + DIGITS), D(text="3.1415926535")])
    assert [t for t, _ in client.calls] == [True, False]
    kinds = [type(e).__name__ for e in events]
    assert kinds.index("Discard") < kinds.index("TurnDone")
    assert events[-1].text == "3.1415926535"
    # the garbage never reaches the history
    assert all(DIGITS not in str(m.get("content")) for m in ag.messages)


async def test_runaway_twice_gives_up(proj):
    ag, client, events = await run(proj, [D(text="3." + DIGITS), D(text="3." + DIGITS)])
    assert isinstance(events[-1], A.TurnError) and "Schleife" in events[-1].message
    assert len(client.calls) == 2


async def test_compact_shortens_long_tool_output(proj):
    client = FakeClient([D(calls=[ToolCall("read_file", {"path": "a.py"})]), D(text="ok"), D(text="- Zusammenfassung")])
    (proj / "a.py").write_text("x = 1\n" * 5000)  # ~30k characters
    ag = Agent(client, Tools(proj, Approver()), proj)

    async def emit(ev):
        pass

    await ag.run("lies a.py", emit)
    seen = {}
    orig = client.stream

    async def spy(messages, tools=None, think=None):
        seen["tool"] = [m["content"] for m in messages if m["role"] == "tool"]
        async for ev in orig(messages, tools, think):
            yield ev

    client.stream = spy
    await ag.compact()
    assert all(len(c) <= A.COMPACT_TOOL_CHARS + 10 for c in seen["tool"])
