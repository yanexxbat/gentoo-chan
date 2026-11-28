"""Agent loop: model <-> tools, one step at a time. Emits program events for the UI."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from .debug import debug_log
from .backend import ChatClient, Done, TextDelta, ThinkDelta
from .prompts import COMPACT_PROMPT, GENTOO_PERSONA, system_prompt
from .toolparse import ToolCall
from .guard import LoopGuard
from .tools import Rejected, ToolError, Tools

MAX_STEPS = 25
MAX_PARSE_RETRIES = 2
COMPACT_TOOL_CHARS = 800


class Degenerate(Exception):
    """The model got stuck (loop, endless digits, runaway thinking)."""
REJECTED = ("The user rejected this action. Do not try it another way. "
            "Wait for the user's next instruction.")


# --- events (program state, never derived from model text) ---------------------

@dataclass
class StepStart:  # a model request starts
    step: int


@dataclass
class Thinking:
    text: str


@dataclass
class Text:
    text: str


@dataclass
class ToolStart:
    name: str
    args: dict


@dataclass
class ToolEnd:
    name: str
    ok: bool
    result: str
    rejected: bool = False


@dataclass
class Discard:  # output of the current attempt is garbage; UI removes it
    reason: str


@dataclass
class Notice:  # info line for the user (retry, fallback, ...)
    text: str


@dataclass
class TurnDone:
    text: str
    usage: dict
    rejected: bool = False


@dataclass
class TurnError:
    message: str


AgentEvent = StepStart | Thinking | Text | ToolStart | ToolEnd | Discard | Notice | TurnDone | TurnError


def _assistant_message(done: Done) -> dict:
    msg: dict = {"role": "assistant", "content": done.text or ""}
    if done.tool_calls:
        msg["tool_calls"] = [
            {"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
            for c in done.tool_calls
        ]
    return msg


class Agent:
    def __init__(self, client: ChatClient, tools: Tools, root: Path, name: str = "gentoo-chan",
                 persona: str = GENTOO_PERSONA) -> None:
        self.client = client
        self.name, self.persona = name, persona
        self.tools = tools
        self.root = root
        self.project_notes = self._read_notes()
        self.think = client.cfg.think
        self.messages: list[dict] = []
        self.last_usage: dict = {}
        self.step_usage: dict = {}
        self.clear()

    def _read_notes(self) -> str | None:
        p = self.root / "GENTOO.md"
        if p.is_file():
            return p.read_text(errors="replace")[:8000]
        return None

    def clear(self) -> None:
        self.messages = [{"role": "system", "content": system_prompt(self.root, self.project_notes, self.name, self.persona)}]
        self.last_usage = {}

    async def run(self, user_text: str, emit: Callable[[AgentEvent], Awaitable[None]]) -> None:
        self.messages.append({"role": "user", "content": user_text})
        self.tools.tainted = False
        parse_failures = 0
        tool_defs = Tools.openai_tools()
        for step in range(1, MAX_STEPS + 1):
            await emit(StepStart(step))
            try:
                done = await self._request(tool_defs, self.think, emit)
            except Degenerate as e:
                # Measured: a stuck attempt usually works when repeated without thinking.
                debug_log({"step": step, "degenerate": str(e)})
                await emit(Discard(str(e)))
                await emit(Notice(f"Ausgabe verworfen ({e}), neuer Versuch ohne Denkmodus."))
                try:
                    done = await self._request(tool_defs, False, emit)
                except Degenerate as e2:
                    await emit(Discard(str(e2)))
                    await emit(TurnError(f"Das Modell hängt in einer Schleife ({e2}). Abgebrochen."))
                    return
            if self.think and not done.tool_calls and not done.text.strip():
                # Small models sometimes end the turn right after thinking. Measured: the same
                # step without thinking produces the intended tool call reliably.
                debug_log({"step": step, "empty_retry": True, "thinking": done.thinking})
                await emit(Notice("Leere Antwort nach dem Denken, neuer Versuch ohne Denkmodus."))
                done = await self._request(tool_defs, False, emit)
            assert done is not None
            debug_log({"step": step, "finish": done.finish_reason, "text": done.text,
                       "thinking": done.thinking, "fallback": done.text_fallback,
                       "tool_calls": [(c.name, c.arguments, c.error) for c in done.tool_calls]})
            self.step_usage = done.usage or {}
            self.last_usage = done.usage or self.last_usage
            if done.text_fallback:
                await emit(Notice("Tool-Aufruf kam als Text, wurde erkannt."))
            self.messages.append(_assistant_message(done))

            if not done.tool_calls:
                if done.finish_reason == "length":
                    await emit(Notice("Antwort wurde wegen max_tokens abgeschnitten."))
                await emit(TurnDone(done.text, done.usage))
                return

            broken = [c for c in done.tool_calls if c.error]
            if broken:
                parse_failures += 1
                if parse_failures > MAX_PARSE_RETRIES:
                    await emit(TurnError("Das Modell liefert wiederholt kaputte Tool-Argumente."))
                    return
                await emit(Notice(f"Kaputtes JSON in Tool-Aufruf, neuer Versuch ({parse_failures}/{MAX_PARSE_RETRIES})."))
            else:
                parse_failures = 0

            for i, call in enumerate(done.tool_calls):
                try:
                    result = await self._execute(call, emit)
                except Rejected:
                    # Stop here and wait for the user, like a human pair programmer would.
                    for c in done.tool_calls[i:]:
                        self.messages.append({"role": "tool", "tool_call_id": c.id, "content": REJECTED})
                    await emit(ToolEnd(call.name, False, "abgelehnt", rejected=True))
                    await emit(TurnDone("", done.usage, rejected=True))
                    return
                self.messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
        await emit(TurnError(f"Abbruch nach {MAX_STEPS} Schritten."))

    async def _request(self, tool_defs: list[dict], think: bool,
                       emit: Callable[[AgentEvent], Awaitable[None]]) -> Done:
        done: Done | None = None
        guard = LoopGuard(getattr(self.client.cfg, "think_budget", 12000))
        stream = self.client.stream(self.messages, tools=tool_defs, think=think)
        try:
            async for ev in stream:
                reason = None
                if isinstance(ev, ThinkDelta):
                    await emit(Thinking(ev.text))
                    reason = guard.feed("think", ev.text)
                elif isinstance(ev, TextDelta):
                    await emit(Text(ev.text))
                    reason = guard.feed("text", ev.text)
                elif isinstance(ev, Done):
                    done = ev
                if reason:
                    raise Degenerate(reason)
        finally:
            await stream.aclose()  # closes the HTTP stream, the server stops generating
        assert done is not None
        return done

    async def _execute(self, call: ToolCall, emit: Callable[[AgentEvent], Awaitable[None]]) -> str:
        if call.error:
            return (f"ERROR: the arguments for {call.name} were not valid JSON ({call.error}). "
                    "Send the tool call again with valid JSON arguments.")
        await emit(ToolStart(call.name, call.arguments))
        try:
            result = await self.tools.call(call.name, call.arguments)
            ok = not result.startswith("FEHLER")
        except ToolError as e:
            result, ok = f"ERROR: {e}", False
        except OSError as e:
            result, ok = f"ERROR: {type(e).__name__}: {e}", False
        await emit(ToolEnd(call.name, ok, result))
        return result

    async def compact(self) -> str:
        """Replace the history with a summary written by the model.

        Only a summary survives: detailed file contents and long tool outputs are dropped.
        """
        if len(self.messages) <= 2:
            return ""
        # long tool outputs (file contents, logs) are not needed for a summary and may not fit
        convo = []
        for m in self.messages[1:]:
            if m["role"] == "tool" and len(m.get("content") or "") > COMPACT_TOOL_CHARS:
                m = {**m, "content": m["content"][:COMPACT_TOOL_CHARS] + " […]"}
            convo.append(m)
        request = self.messages[:1] + convo + [{"role": "user", "content": COMPACT_PROMPT}]
        summary = ""
        async for ev in self.client.stream(request, tools=None, think=False):
            if isinstance(ev, Done):
                summary = ev.text.strip()
        if not summary:
            raise RuntimeError("leere Zusammenfassung")
        self.clear()
        self.messages.append({"role": "user", "content": f"Zusammenfassung des bisherigen Gesprächs:\n{summary}"})
        self.messages.append({"role": "assistant", "content": "Verstanden."})
        return summary
