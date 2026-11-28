"""Streaming chat client for an OpenAI compatible server (Ollama, llama.cpp)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import AsyncIterator

import httpx
from openai import AsyncOpenAI

from .config import BackendConfig
from .toolparse import ThinkSplitter, ToolCall, ToolParseError, extract_text_tool_calls, parse_arguments


# --- stream events ---------------------------------------------------------------

@dataclass
class ThinkDelta:
    text: str


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolCallStart:
    name: str  # emitted as soon as the name of a structured tool call is known


@dataclass
class Done:
    text: str
    thinking: str
    tool_calls: list[ToolCall]
    finish_reason: str | None
    usage: dict = field(default_factory=dict)
    text_fallback: bool = False  # tool calls were recovered from the text


Event = ThinkDelta | TextDelta | ToolCallStart | Done


class ChatClient:
    def __init__(self, cfg: BackendConfig) -> None:
        self.cfg = cfg
        self.base_url = cfg.base_url  # current endpoint; cfg.base_url stays the Ollama URL
        self.requested = cfg.model  # model name as chosen by the user
        self.model = cfg.model  # name actually sent (Ollama: derived -ctxNk model)
        self.context = cfg.context  # context length of the current model
        self._make_client()

    def _make_client(self) -> None:
        self.client = AsyncOpenAI(
            base_url=self.base_url,
            api_key=self.cfg.api_key or "none",
            timeout=httpx.Timeout(600.0, connect=5.0),
            max_retries=0,
        )

    def use(self, base_url: str, model: str, context: int | None = None) -> None:
        """Switch endpoint and model (call prepare() afterwards)."""
        self.base_url, self.requested, self.model = base_url, model, model
        self.context = context or self.cfg.context
        self._make_client()

    @property
    def ollama_native_url(self) -> str:
        url = self.cfg.base_url.rstrip("/")
        return url[:-3] if url.endswith("/v1") else url

    def _thinking_params(self, think: bool) -> tuple[dict, dict]:
        """Returns (kwargs, extra_body) that switch thinking on or off."""
        if self.is_ollama:
            # Ollama /v1 ignores "think": false, but honours reasoning_effort
            return ({} if think else {"reasoning_effort": "none"}), {}
        # llama.cpp server (jinja templates)
        return {}, {"chat_template_kwargs": {"enable_thinking": think}}

    @property
    def is_ollama(self) -> bool:
        return ":11434" in self.base_url or "ollama" in self.base_url

    @property
    def native_url(self) -> str:
        url = self.base_url.rstrip("/")
        return url[:-3] if url.endswith("/v1") else url

    async def prepare(self) -> str:
        """Make sure the configured context length is actually used.

        Ollama's /v1 endpoint ignores num_ctx, so a derived model with the context baked in
        is created once (e.g. qwen3.5:9b-ctx32k). llama.cpp takes the context at server start.
        Returns the model name that will be used.
        """
        self.model = self.requested
        if not self.is_ollama:
            return self.model
        base = re.sub(r"-ctx\d+k$", "", self.requested)
        derived = f"{base}-ctx{self.context // 1024}k"
        async with httpx.AsyncClient(base_url=self.native_url, timeout=60) as http:
            r = await http.post("/api/show", json={"model": derived})
            if r.status_code == 200 and f"num_ctx {self.context}" in " ".join(
                    (r.json().get("parameters") or "").split()):
                self.model = derived
                return derived
            r = await http.post("/api/create", json={
                "model": derived, "from": base,
                "parameters": {"num_ctx": self.context}, "stream": False,
            })
            r.raise_for_status()
        self.model = derived
        return derived

    async def warmup(self) -> None:
        """Tiny request so the model is loaded into VRAM before the first real question."""
        think_kwargs, extra_body = self._thinking_params(False)
        await self.client.chat.completions.create(
            model=self.model, messages=[{"role": "user", "content": "ok"}],
            max_tokens=1, extra_body=extra_body, **think_kwargs,
        )

    def unload_sync(self) -> bool:
        """Free the VRAM right away (Ollama only). Returns True if the server confirmed."""
        if not self.is_ollama:
            return False
        try:
            r = httpx.post(f"{self.native_url}/api/generate",
                           json={"model": self.model, "keep_alive": 0}, timeout=5)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def list_models(self) -> list[str]:
        models = await self.client.models.list()
        return sorted(m.id for m in models.data)

    async def stream(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        think: bool | None = None,
    ) -> AsyncIterator[Event]:
        think = self.cfg.think if think is None else think
        think_kwargs, extra_body = self._thinking_params(think)
        kwargs: dict = dict(
            model=self.model,
            messages=messages,
            stream=True,
            temperature=self.cfg.temperature,
            max_tokens=self.cfg.max_tokens,
            stream_options={"include_usage": True},
            extra_body=extra_body,
            **think_kwargs,
        )
        if tools:
            kwargs["tools"] = tools
        stream = await self.client.chat.completions.create(**kwargs)

        text: list[str] = []
        thinking: list[str] = []
        partial: dict[int, dict] = {}
        splitter = ThinkSplitter()
        finish_reason = None
        usage: dict = {}
        try:
            async for chunk in stream:
                if chunk.usage:
                    usage = chunk.usage.model_dump()
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish_reason = choice.finish_reason or finish_reason
                delta = choice.delta
                extra = delta.model_extra or {}
                reasoning = extra.get("reasoning") or extra.get("reasoning_content")
                if reasoning:
                    thinking.append(reasoning)
                    yield ThinkDelta(reasoning)
                if delta.content:
                    for kind, part in splitter.feed(delta.content):
                        if kind == "think":
                            thinking.append(part)
                            yield ThinkDelta(part)
                        else:
                            text.append(part)
                            yield TextDelta(part)
                for tc in delta.tool_calls or []:
                    slot = partial.setdefault(tc.index or 0, {"id": None, "name": "", "args": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        if not slot["name"]:
                            slot["name"] = tc.function.name
                            yield ToolCallStart(tc.function.name)
                    if tc.function and tc.function.arguments:
                        slot["args"] += tc.function.arguments
        finally:
            await stream.close()

        for kind, part in splitter.flush():
            (thinking if kind == "think" else text).append(part)
            yield (ThinkDelta if kind == "think" else TextDelta)(part)

        calls: list[ToolCall] = []
        for i in sorted(partial):
            slot = partial[i]
            call = ToolCall(slot["name"], raw_arguments=slot["args"])
            if slot["id"]:
                call.id = slot["id"]
            try:
                call.arguments = parse_arguments(slot["args"])
            except ToolParseError as e:
                call.error = str(e)
            calls.append(call)

        full_text = "".join(text)
        fallback = False
        if not calls and tools:
            known = {t["function"]["name"] for t in tools}
            found, rest = extract_text_tool_calls(full_text, known)
            if found:
                calls, full_text, fallback = found, rest, True
        yield Done(full_text, "".join(thinking), calls, finish_reason, usage, fallback)
