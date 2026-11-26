"""ChatClient.stream against a fake OpenAI stream (no server needed)."""

from openai.types.chat import ChatCompletionChunk

from gentoo_chan.backend import ChatClient, Done, TextDelta, ThinkDelta, ToolCallStart
from gentoo_chan.config import BackendConfig
from gentoo_chan.tools import Tools


def chunk(content=None, reasoning=None, tool_calls=None, finish=None):
    delta = {"role": "assistant"}
    if content is not None:
        delta["content"] = content
    if reasoning is not None:
        delta["reasoning"] = reasoning
    if tool_calls is not None:
        delta["tool_calls"] = tool_calls
    return ChatCompletionChunk.model_validate({
        "id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    })


class FakeStream:
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for c in self.chunks:
            yield c

    async def close(self):
        self.closed = True


class FakeCompletions:
    def __init__(self, chunks):
        self.chunks = chunks
        self.kwargs = None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        self.stream = FakeStream(self.chunks)
        return self.stream


def client_with(chunks, url="http://localhost:11434/v1"):
    c = ChatClient(BackendConfig(base_url=url))
    fake = FakeCompletions(chunks)
    c.client = type("C", (), {"chat": type("Ch", (), {"completions": fake})()})()
    return c, fake


async def collect(c, tools=None, think=True):
    return [ev async for ev in c.stream([{"role": "user", "content": "hi"}], tools=tools, think=think)]


async def test_reasoning_field_is_thinking():
    c, fake = client_with([chunk(reasoning="hm "), chunk(reasoning="ok"), chunk(content="Hallo"), chunk(finish="stop")])
    evs = await collect(c)
    assert [e.text for e in evs if isinstance(e, ThinkDelta)] == ["hm ", "ok"]
    done = evs[-1]
    assert isinstance(done, Done) and done.text == "Hallo" and done.thinking == "hm ok"
    assert fake.stream.closed


async def test_think_tags_in_content():
    c, _ = client_with([chunk(content="<think>abc</thi"), chunk(content="nk>Antwort"), chunk(finish="stop")])
    done = (await collect(c))[-1]
    assert done.thinking == "abc" and done.text == "Antwort"


async def test_think_off_sends_reasoning_effort_none_to_ollama():
    c, fake = client_with([chunk(content="x", finish="stop")])
    await collect(c, think=False)
    assert fake.kwargs["reasoning_effort"] == "none"
    await collect(c, think=True)
    assert "reasoning_effort" not in fake.kwargs


async def test_think_off_for_llama_cpp_uses_template_kwargs():
    c, fake = client_with([chunk(content="x", finish="stop")], url="http://localhost:8080/v1")
    await collect(c, think=False)
    assert fake.kwargs["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}


async def test_structured_tool_call_accumulates_fragments():
    tc = lambda **f: [{"index": 0, **f}]
    c, _ = client_with([
        chunk(tool_calls=tc(id="call_9", type="function", function={"name": "read_file", "arguments": '{"pa'})),
        chunk(tool_calls=tc(function={"arguments": 'th": "a.py"}'})),
        chunk(finish="tool_calls"),
    ])
    evs = await collect(c, tools=Tools.openai_tools())
    assert any(isinstance(e, ToolCallStart) and e.name == "read_file" for e in evs)
    done = evs[-1]
    assert [(t.id, t.name, t.arguments, t.error) for t in done.tool_calls] == [("call_9", "read_file", {"path": "a.py"}, None)]
    assert not done.text_fallback


async def test_broken_structured_arguments_are_flagged():
    c, _ = client_with([
        chunk(tool_calls=[{"index": 0, "id": "c", "type": "function", "function": {"name": "grep", "arguments": "{pattern: x}"}}]),
        chunk(finish="tool_calls"),
    ])
    done = (await collect(c, tools=Tools.openai_tools()))[-1]
    assert done.tool_calls[0].name == "grep" and done.tool_calls[0].error


async def test_tool_call_as_text_is_recovered():
    text = "<tool_call>\n<function=list_files>\n<parameter=path>\n.\n</parameter>\n</function>\n</tool_call>"
    c, _ = client_with([chunk(content=text[:20]), chunk(content=text[20:]), chunk(finish="stop")])
    done = (await collect(c, tools=Tools.openai_tools()))[-1]
    assert done.text_fallback and done.tool_calls[0].name == "list_files"
    assert done.tool_calls[0].arguments == {"path": "."} and done.text == ""


async def test_no_fallback_without_tools():
    c, _ = client_with([chunk(content='{"name": "read_file", "arguments": {}}'), chunk(finish="stop")])
    done = (await collect(c, tools=None))[-1]
    assert done.tool_calls == [] and not done.text_fallback
