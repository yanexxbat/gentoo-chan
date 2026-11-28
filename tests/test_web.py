import asyncio
import http.server
import threading

import pytest

from gentoo_chan import web
from gentoo_chan.tools import Rejected, ToolError, Tools

PAGE = """<html><head><title>Test Seite</title><script>alert('x')</script></head><body>
<nav>Menü Startseite Impressum</nav>
<div id="mw-content-text"><h2>Installation</h2><p>Erst <b>emerge</b> ausführen,
dann   konfigurieren.</p><ul><li>eins</li><li>zwei</li></ul>
<pre>emerge --ask sci-misc/llama-cpp
  eingerückt</pre>
<p>""" + "Fülltext. " * 40 + """</p></div>
<footer>Copyright</footer></body></html>"""


def test_html_to_text_prefers_main_and_drops_noise():
    title, text = web.html_to_text(PAGE)
    assert title == "Test Seite"
    assert "## Installation" in text and "Erst emerge ausführen, dann konfigurieren." in text
    assert "- eins" in text and "- zwei" in text
    assert "```\nemerge --ask sci-misc/llama-cpp\n  eingerückt\n```" in text
    for noise in ("alert", "Menü", "Copyright"):
        assert noise not in text


def test_clip():
    assert web.clip("abc", 10) == "abc"
    out = web.clip("x" * 50, 10)
    assert out.startswith("x" * 10) and "40 weitere Zeichen" in out


@pytest.mark.parametrize("url", ["http://localhost/", "http://127.0.0.1:11434/api/tags", "http://192.168.0.1/",
                                 "http://[::1]/", "file:///etc/passwd", "ftp://example.org/", "javascript:alert(1)"])
async def test_blocked_urls(url):
    with pytest.raises(web.WebError):
        await web.check_url(url)


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/page":
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        elif self.path == "/redirect-private":
            self.send_response(302)
            self.send_header("Location", "http://10.1.2.3/secret")
            body = b""
        elif self.path == "/binary":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            body = b"\0" * 100
        else:
            self.send_response(404)
            body = b""
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def local_server(monkeypatch):
    # allow exactly 127.0.0.1 for these tests; everything else private stays blocked
    real = web._is_public
    monkeypatch.setattr(web, "_is_public", lambda ip: ip == "127.0.0.1" or real(ip))
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


async def test_fetch_text(local_server):
    url, title, text = await web.fetch_text(local_server + "/page")
    assert title == "Test Seite" and "## Installation" in text


async def test_redirect_to_private_address_is_blocked(local_server):
    with pytest.raises(web.WebError, match="privat"):
        await web.fetch_text(local_server + "/redirect-private")


async def test_binary_and_404_rejected(local_server):
    with pytest.raises(web.WebError, match="kein Text"):
        await web.fetch_text(local_server + "/binary")
    with pytest.raises(web.WebError, match="404"):
        await web.fetch_text(local_server + "/missing")


class Approver:
    def __init__(self, answer=True):
        self.answer, self.requests = answer, []

    async def __call__(self, req):
        self.requests.append(req)
        return self.answer


async def test_fetch_tool_marks_untrusted_and_taints(tmp_path, local_server):
    ap = Approver()
    t = Tools(tmp_path, ap)
    out = await t.call("fetch_url", {"url": local_server + "/page"})
    assert ap.requests[0].kind == "web" and ap.requests[0].title.endswith("/page")
    assert out.startswith("[Content from") and "untrusted" in out and "## Installation" in out
    assert t.tainted


async def test_fetch_tool_refuses_local_before_asking(tmp_path):
    ap = Approver()
    with pytest.raises(ToolError, match="lokale"):
        await Tools(tmp_path, ap).call("fetch_url", {"url": "http://localhost:11434/api/tags"})
    assert ap.requests == []


async def test_fetch_tool_rejected(tmp_path, local_server):
    t = Tools(tmp_path, Approver(False))
    with pytest.raises(Rejected):
        await t.call("fetch_url", {"url": local_server + "/page"})
    assert not t.tainted
