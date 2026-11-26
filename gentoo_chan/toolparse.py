"""Tool call parsing: lenient JSON arguments and tool calls that arrive as plain text."""

from __future__ import annotations

import ast
import json
import re
import uuid
from dataclasses import dataclass, field


class ToolParseError(ValueError):
    pass


@dataclass
class ToolCall:
    name: str
    arguments: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: "call_" + uuid.uuid4().hex[:12])
    raw_arguments: str = ""
    error: str | None = None  # set if the arguments could not be parsed


_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.S)
_TRAILING_COMMA = re.compile(r",\s*([}\]])")


def parse_arguments(raw: str | dict | None) -> dict:
    """Parse tool arguments. Tolerates code fences, trailing commas, python literals,
    and missing closing brackets. Raises ToolParseError if nothing works."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    s = raw.strip()
    m = _FENCE.match(s)
    if m:
        s = m.group(1)
    attempts = [s, _TRAILING_COMMA.sub(r"\1", s)]
    # truncated output: close open strings/brackets
    attempts.append(_close_brackets(attempts[-1]))
    for a in attempts:
        try:
            v = json.loads(a)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(v, str):  # double encoded
            try:
                v = json.loads(v)
            except (json.JSONDecodeError, ValueError):
                pass
        if isinstance(v, dict):
            return v
    try:
        v = ast.literal_eval(s)
        if isinstance(v, dict):
            return v
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        pass
    raise ToolParseError(f"invalid JSON arguments: {raw[:200]!r}")


def _close_brackets(s: str) -> str:
    stack: list[str] = []
    in_str = esc = False
    for ch in s:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
    out = s + ('"' if in_str else "")
    return out + "".join(reversed(stack))


# --- tool calls embedded in text -------------------------------------------------

_TOOL_CALL_BLOCK = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.S)
_XML_FUNC = re.compile(r"<function=([\w\-.]+)>\s*(.*?)\s*(?:</function>|$)", re.S)
_XML_PARAM = re.compile(r"<parameter=([\w\-.]+)>\n?(.*?)\n?(?:</parameter>|(?=<parameter=)|$)", re.S)
_JSON_FENCE = re.compile(r"```(?:json|tool_call)?\s*(\{.*?\})\s*```", re.S)


def _from_xml(body: str) -> list[ToolCall]:
    calls = []
    for fm in _XML_FUNC.finditer(body):
        args: dict = {}
        for pm in _XML_PARAM.finditer(fm.group(2)):
            val = pm.group(2)
            # numbers / bools / json objects are sent as text in this format
            try:
                parsed = json.loads(val)
                if not isinstance(parsed, str):
                    val = parsed
            except (json.JSONDecodeError, ValueError):
                pass
            args[pm.group(1)] = val
        calls.append(ToolCall(fm.group(1), args, raw_arguments=fm.group(2)))
    return calls


def _from_json_obj(text: str, known: set[str] | None) -> ToolCall | None:
    try:
        obj = parse_arguments(text)
    except ToolParseError as e:
        name = re.search(r'"name"\s*:\s*"([\w\-.]+)"', text)
        if name and (known is None or name.group(1) in known):
            return ToolCall(name.group(1), {}, raw_arguments=text, error=str(e))
        return None
    name = obj.get("name") or obj.get("tool") or obj.get("function")
    if isinstance(name, dict):  # {"function": {"name":..., "arguments":...}}
        obj, name = name, name.get("name")
    if not isinstance(name, str) or (known is not None and name not in known):
        return None
    args = obj.get("arguments", obj.get("parameters", obj.get("args", {})))
    call = ToolCall(name, {}, raw_arguments=json.dumps(args) if not isinstance(args, str) else args)
    try:
        call.arguments = parse_arguments(args)
    except ToolParseError as e:
        call.error = str(e)
    return call


def extract_text_tool_calls(text: str, known: set[str] | None = None) -> tuple[list[ToolCall], str]:
    """Find tool calls written into the message text. Returns (calls, text without them)."""
    calls: list[ToolCall] = []
    rest = text
    blocks = list(_TOOL_CALL_BLOCK.finditer(text))
    if blocks:
        for b in blocks:
            body = b.group(1)
            if "<function=" in body:
                calls += _from_xml(body)
            else:
                c = _from_json_obj(body, known)
                if c:
                    calls.append(c)
        rest = _TOOL_CALL_BLOCK.sub("", text)
    elif "<function=" in text:
        calls = _from_xml(text)
        rest = _XML_FUNC.sub("", text)
    else:
        for m in _JSON_FENCE.finditer(text):
            c = _from_json_obj(m.group(1), known)
            if c:
                calls.append(c)
                rest = rest.replace(m.group(0), "")
        if not calls:
            s = text.strip()
            if s.startswith("{") and '"name"' in s:
                c = _from_json_obj(s, known)
                if c:
                    calls.append(c)
                    rest = ""
    if known is not None:
        calls = [c for c in calls if c.name in known]
    return calls, rest.strip()


class ThinkSplitter:
    """Splits a content stream into thinking and answer parts on <think>...</think> tags.

    Handles tags that are split across chunks. Used when the server does not deliver
    reasoning in a separate field.
    """

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self) -> None:
        self.in_think = False
        self._buf = ""

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        """Returns a list of (kind, text) with kind in {"think", "text"}."""
        self._buf += chunk
        out: list[tuple[str, str]] = []
        while self._buf:
            tag = self.CLOSE if self.in_think else self.OPEN
            i = self._buf.find(tag)
            if i >= 0:
                if i:
                    out.append(("think" if self.in_think else "text", self._buf[:i]))
                self._buf = self._buf[i + len(tag):]
                self.in_think = not self.in_think
                continue
            # keep a possible partial tag at the end
            keep = 0
            for k in range(min(len(tag) - 1, len(self._buf)), 0, -1):
                if tag.startswith(self._buf[-k:]):
                    keep = k
                    break
            emit = self._buf[: len(self._buf) - keep]
            if emit:
                out.append(("think" if self.in_think else "text", emit))
            self._buf = self._buf[len(self._buf) - keep:]
            break
        return out

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        out = [("think" if self.in_think else "text", self._buf)]
        self._buf = ""
        return out
