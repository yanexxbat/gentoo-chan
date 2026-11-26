"""`gentoo-chan toolcheck`: checks streaming, thinking and tool calling against the backend."""

from __future__ import annotations

import asyncio
import json
import time

from .backend import ChatClient, Done, TextDelta, ThinkDelta
from .config import BackendConfig

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "file path"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace an exact string in a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old": {"type": "string", "description": "exact text to replace"},
                    "new": {"type": "string", "description": "replacement text"},
                },
                "required": ["path", "old", "new"],
            },
        },
    },
]

_EDIT_FOLLOWUP = [
    {"role": "user", "content": 'Ersetze in config.py die Zeile `name = "alt"` durch zwei Zeilen: '
                                '`name = "neu"` und `debug = True`.'},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "call_1", "type": "function", "function": {
        "name": "read_file", "arguments": '{"path": "config.py"}'}}]},
    {"role": "tool", "tool_call_id": "call_1", "content": 'import os\n\nname = "alt"\nport = 8080\n'},
]

CASES = [
    ("plain chat, think on", "Sag in einem Satz, was ein USE-Flag ist.", None, True),
    ("plain chat, think off", "Sag in einem Satz, was ein USE-Flag ist.", None, False),
    ("tool: read_file", "Lies die Datei src/main.py.", TOOLS, True),
    ("tool: edit_file (quotes, newline)",
     'Ersetze in config.py die Zeile `name = "alt"` durch zwei Zeilen: `name = "neu"` und `debug = True`.',
     TOOLS, False),
    ("tool: edit_file after read (quotes, newline)", _EDIT_FOLLOWUP, TOOLS, False),
    ("tool: edit_file after read, think on", _EDIT_FOLLOWUP, TOOLS, True),
]


async def run_case(client: ChatClient, title: str, prompt, tools, think: bool) -> dict:
    msgs = [{"role": "system", "content": "You are a coding assistant. Use tools when needed."}]
    msgs += prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
    t0 = time.monotonic()
    first = None
    n_think = n_text = 0
    done: Done | None = None
    async for ev in client.stream(msgs, tools=tools, think=think):
        if first is None and isinstance(ev, (ThinkDelta, TextDelta)):
            first = time.monotonic() - t0
        if isinstance(ev, ThinkDelta):
            n_think += len(ev.text)
        elif isinstance(ev, TextDelta):
            n_text += len(ev.text)
        elif isinstance(ev, Done):
            done = ev
    dt = time.monotonic() - t0
    assert done is not None
    toks = done.usage.get("completion_tokens") or 0
    return {
        "case": title,
        "seconds": round(dt, 1),
        "first_token_s": round(first or 0, 2),
        "tok_per_s": round(toks / dt, 1) if toks else None,
        "thinking_chars": n_think,
        "text": done.text[:160],
        "tool_calls": [{"name": c.name, "args": c.arguments, "error": c.error} for c in done.tool_calls],
        "via_text_fallback": done.text_fallback,
        "finish": done.finish_reason,
        "usage": {k: done.usage.get(k) for k in ("prompt_tokens", "completion_tokens")},
    }


async def main(cfg: BackendConfig) -> int:
    client = ChatClient(cfg)
    model = await client.prepare()
    print(f"backend {cfg.base_url}  model {model}  num_ctx {cfg.context}")
    ok = True
    for case in CASES:
        try:
            r = await run_case(client, *case)
        except Exception as e:  # report and continue
            print(f"\n## {case[0]}\n  FEHLER: {type(e).__name__}: {e}")
            ok = False
            continue
        print(f"\n## {r.pop('case')}")
        for k, v in r.items():
            print(f"  {k}: {json.dumps(v, ensure_ascii=False)}")
    return 0 if ok else 1


def run(cfg: BackendConfig) -> int:
    return asyncio.run(main(cfg))
