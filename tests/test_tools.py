import asyncio
import os

import pytest

from gentoo_chan.tools import Rejected, ToolError, Tools


class Approver:
    def __init__(self, answer=True):
        self.answer = answer
        self.requests = []

    async def __call__(self, req):
        self.requests.append(req)
        return self.answer


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text('x = 1\nname = "alt"\nx = 1\n')
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("hallo welt\n")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("secret\n")
    (tmp_path / "outside.txt").write_text("nope\n")
    return root


def tools(root, answer=True):
    ap = Approver(answer)
    return Tools(root, ap), ap


# --- sandbox -----------------------------------------------------------------------

@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd", "sub/../../outside.txt", "~/.bashrc"])
async def test_paths_outside_are_rejected(proj, path):
    t, _ = tools(proj)
    with pytest.raises(ToolError, match="außerhalb"):
        await t.call("read_file", {"path": path})


async def test_symlink_escape_is_rejected(proj, tmp_path):
    os.symlink(tmp_path / "outside.txt", proj / "link.txt")
    t, _ = tools(proj)
    with pytest.raises(ToolError, match="außerhalb"):
        await t.call("read_file", {"path": "link.txt"})


async def test_write_outside_is_rejected_before_asking(proj):
    t, ap = tools(proj)
    with pytest.raises(ToolError):
        await t.call("write_file", {"path": "../evil.txt", "content": "x"})
    assert ap.requests == []


async def test_absolute_path_inside_is_ok(proj):
    t, _ = tools(proj)
    assert "hallo" in await t.call("read_file", {"path": str(proj / "sub" / "b.txt")})


# --- read / list / grep ----------------------------------------------------------------

async def test_read_file_and_start_line(proj):
    t, _ = tools(proj)
    assert await t.call("read_file", {"path": "a.py"}) == 'x = 1\nname = "alt"\nx = 1\n'
    out = await t.call("read_file", {"path": "a.py", "start_line": 2})
    assert out.startswith('name = "alt"') and "Zeilen 2-3 von 3" in out


async def test_read_missing_and_binary(proj):
    t, _ = tools(proj)
    with pytest.raises(ToolError, match="nicht gefunden"):
        await t.call("read_file", {"path": "nope.py"})
    (proj / "bin").write_bytes(b"\0\1\2")
    with pytest.raises(ToolError, match="Binär"):
        await t.call("read_file", {"path": "bin"})


async def test_list_files_skips_hidden_dirs(proj):
    t, _ = tools(proj)
    out = (await t.call("list_files", {})).splitlines()
    assert out == ["a.py", "sub/b.txt"]
    assert await t.call("list_files", {"pattern": "*.txt"}) == "sub/b.txt"


async def test_grep(proj):
    t, _ = tools(proj)
    assert await t.call("grep", {"pattern": "hal+o"}) == "sub/b.txt:1: hallo welt"
    assert await t.call("grep", {"pattern": "zzz"}) == "(keine Treffer)"
    with pytest.raises(ToolError, match="regulärer"):
        await t.call("grep", {"pattern": "("})


# --- write / edit -------------------------------------------------------------------------

async def test_write_file_asks_with_diff(proj):
    t, ap = tools(proj)
    out = await t.call("write_file", {"path": "new/c.py", "content": "print(1)\n"})
    assert out.startswith("OK")
    assert (proj / "new" / "c.py").read_text() == "print(1)\n"
    assert ap.requests[0].kind == "write" and "+print(1)" in ap.requests[0].diff


async def test_write_file_rejected_leaves_disk_alone(proj):
    t, _ = tools(proj, answer=False)
    with pytest.raises(Rejected):
        await t.call("write_file", {"path": "c.py", "content": "x"})
    assert not (proj / "c.py").exists()


async def test_edit_file_exact_replace(proj):
    t, ap = tools(proj)
    await t.call("edit_file", {"path": "a.py", "old": 'name = "alt"', "new": 'name = "neu"'})
    assert (proj / "a.py").read_text() == 'x = 1\nname = "neu"\nx = 1\n'
    assert '-name = "alt"' in ap.requests[0].diff and '+name = "neu"' in ap.requests[0].diff


@pytest.mark.parametrize("old,msg", [("x = 1", "2x"), ("fehlt", "nicht vor"), ("", "leer")])
async def test_edit_file_errors(proj, old, msg):
    t, ap = tools(proj)
    with pytest.raises(ToolError, match=msg):
        await t.call("edit_file", {"path": "a.py", "old": old, "new": "y"})
    assert ap.requests == []


async def test_edit_file_whitespace_hint(proj):
    t, _ = tools(proj)
    with pytest.raises(ToolError, match="Einrückung"):
        await t.call("edit_file", {"path": "a.py", "old": '  name = "alt"', "new": "y"})


async def test_edit_rejected(proj):
    t, _ = tools(proj, answer=False)
    with pytest.raises(Rejected):
        await t.call("edit_file", {"path": "a.py", "old": 'name = "alt"', "new": "y"})
    assert 'name = "alt"' in (proj / "a.py").read_text()


# --- shell -------------------------------------------------------------------------------

async def test_run_shell_in_project_dir(proj):
    t, ap = tools(proj)
    out = await t.call("run_shell", {"command": "pwd; echo err >&2; exit 3"})
    assert out.startswith("exit code 3") and str(proj) in out and "err" in out
    assert ap.requests[0].kind == "shell"


async def test_run_shell_rejected(proj):
    t, _ = tools(proj, answer=False)
    with pytest.raises(Rejected):
        await t.call("run_shell", {"command": "touch x"})
    assert not (proj / "x").exists()


async def test_run_shell_timeout(proj):
    t, _ = tools(proj)
    out = await t.call("run_shell", {"command": "sleep 5", "timeout": 1})
    assert "Timeout" in out


async def test_run_shell_cancel_kills_process(proj):
    t, _ = tools(proj)
    task = asyncio.create_task(t.call("run_shell", {"command": "sleep 30; touch late"}))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.2)
    assert not (proj / "late").exists()


async def test_unknown_tool_and_bad_args(proj):
    t, _ = tools(proj)
    with pytest.raises(ToolError, match="unbekannt"):
        await t.call("rm_rf", {})
    with pytest.raises(ToolError, match="falsche Argumente"):
        await t.call("read_file", {})
