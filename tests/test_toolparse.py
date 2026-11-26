import pytest

from gentoo_chan.toolparse import ThinkSplitter, ToolParseError, extract_text_tool_calls, parse_arguments

KNOWN = {"read_file", "edit_file", "run_shell"}


@pytest.mark.parametrize("raw,expected", [
    ('{"path": "a.py"}', {"path": "a.py"}),
    ('```json\n{"path": "a.py"}\n```', {"path": "a.py"}),
    ('{"path": "a.py",}', {"path": "a.py"}),
    ('{"path": "a.py"', {"path": "a.py"}),
    ('{"cmd": "echo \\"hi\\"", "x": [1, 2', {"cmd": 'echo "hi"', "x": [1, 2]}),
    ("{'path': 'a.py', 'force': True}", {"path": "a.py", "force": True}),
    ('"{\\"path\\": \\"a.py\\"}"', {"path": "a.py"}),
    ("", {}),
    (None, {}),
    ({"a": 1}, {"a": 1}),
])
def test_parse_arguments(raw, expected):
    assert parse_arguments(raw) == expected


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", "{path: }"])
def test_parse_arguments_fails(raw):
    with pytest.raises(ToolParseError):
        parse_arguments(raw)


def test_hermes_json_tool_call():
    text = 'Ich lese die Datei.\n<tool_call>\n{"name": "read_file", "arguments": {"path": "x.py"}}\n</tool_call>'
    calls, rest = extract_text_tool_calls(text, KNOWN)
    assert [(c.name, c.arguments) for c in calls] == [("read_file", {"path": "x.py"})]
    assert rest == "Ich lese die Datei."


def test_qwen_xml_tool_call():
    text = (
        "<tool_call>\n<function=edit_file>\n<parameter=path>\nconfig.py\n</parameter>\n"
        '<parameter=old>\nname = "alt"\n</parameter>\n<parameter=new>\nname = "neu"\ndebug = True\n'
        "</parameter>\n</function>\n</tool_call>"
    )
    calls, rest = extract_text_tool_calls(text, KNOWN)
    assert len(calls) == 1
    assert calls[0].name == "edit_file"
    assert calls[0].arguments == {"path": "config.py", "old": 'name = "alt"', "new": 'name = "neu"\ndebug = True'}
    assert rest == ""


def test_xml_without_wrapper_and_unclosed():
    text = "<function=run_shell>\n<parameter=command>\nls -la\n"
    calls, _ = extract_text_tool_calls(text, KNOWN)
    assert [(c.name, c.arguments) for c in calls] == [("run_shell", {"command": "ls -la"})]


def test_fenced_json_tool_call():
    text = 'Mache ich:\n```json\n{"name": "run_shell", "arguments": {"command": "make"}}\n```'
    calls, rest = extract_text_tool_calls(text, KNOWN)
    assert calls[0].name == "run_shell" and calls[0].arguments == {"command": "make"}
    assert rest == "Mache ich:"


def test_bare_json_tool_call():
    calls, rest = extract_text_tool_calls('{"name": "read_file", "arguments": {"path": "a"}}', KNOWN)
    assert calls[0].arguments == {"path": "a"} and rest == ""


def test_unknown_tool_ignored():
    calls, rest = extract_text_tool_calls('<tool_call>{"name": "rm_rf", "arguments": {}}</tool_call>', KNOWN)
    assert calls == []


def test_broken_json_marks_error():
    calls, _ = extract_text_tool_calls('<tool_call>{"name": "read_file", "arguments": {path: x}}</tool_call>', KNOWN)
    assert calls[0].name == "read_file" and calls[0].error


def test_plain_text_no_calls():
    calls, rest = extract_text_tool_calls("Das ist nur Text mit {Klammern}.", KNOWN)
    assert calls == [] and rest == "Das ist nur Text mit {Klammern}."


def test_think_splitter_across_chunks():
    s = ThinkSplitter()
    out = []
    for chunk in ["<thi", "nk>abc</th", "ink>Hallo", " Welt<", "b>"]:
        out += s.feed(chunk)
    out += s.flush()
    think = "".join(t for k, t in out if k == "think")
    text = "".join(t for k, t in out if k == "text")
    assert think == "abc"
    assert text == "Hallo Welt<b>"
