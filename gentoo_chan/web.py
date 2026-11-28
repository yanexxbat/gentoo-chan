"""Read-only web access: fetch a page as plain text, search Gentoo/Arch wiki.

Guards: http(s) only, no private/loopback addresses (also after redirects), size and time
limits, output truncated. The caller marks results as untrusted data.
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse

import httpx

USER_AGENT = "gentoo-chan/0.1 (local terminal assistant)"
MAX_BYTES = 2_000_000
MAX_CHARS = 12_000  # ~3k tokens
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
WIKIS = {
    "gentoo": "https://wiki.gentoo.org",
    "arch": "https://wiki.archlinux.org",
}


class WebError(Exception):
    pass


# --- address checks ---------------------------------------------------------------

def _is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
                or a.is_reserved or a.is_unspecified)


async def check_url(url: str) -> str:
    p = urlparse(url.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise WebError("nur http:// und https:// Adressen")
    host = p.hostname
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80),
                                                             type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise WebError(f"Host nicht gefunden: {host}") from None
    for info in infos:
        if not _is_public(info[4][0]):
            raise WebError(f"{host} zeigt auf eine lokale/private Adresse, gesperrt")
    return url.strip()


# --- HTML to text ----------------------------------------------------------------------

_SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form", "button",
         "iframe", "template", "select"}
_BLOCK = {"p", "div", "section", "article", "main", "br", "tr", "table", "ul", "ol", "dl", "dt", "dd",
          "blockquote", "figure", "figcaption", "hr"}
_MAIN_IDS = {"mw-content-text", "content", "main-content", "main"}


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.pre = 0
        self.main_depth = 0  # >0 while inside the main content element
        self.stack: list[tuple[str, bool]] = []
        self.all: list[str] = []
        self.main: list[str] = []
        self.title = ""
        self._in_title = False

    def _emit(self, s: str) -> None:
        self.all.append(s)
        if self.main_depth:
            self.main.append(s)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        is_main = tag in ("main", "article") or a.get("id") in _MAIN_IDS or a.get("role") == "main"
        if tag not in ("br", "hr", "img", "meta", "link", "input"):
            self.stack.append((tag, is_main))
            if is_main:
                self.main_depth += 1
        if tag == "title":
            self._in_title = True
        if tag in _SKIP:
            self.skip += 1
        if self.skip:
            return
        if tag == "pre":
            self.pre += 1
            self._emit("\n```\n")
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._emit("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self._emit("\n- ")
        elif tag in ("td", "th"):
            self._emit(" | ")
        elif tag in _BLOCK:
            self._emit("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        # pop to the matching tag (HTML in the wild is not always well formed)
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                for t, m in self.stack[i:]:
                    if m:
                        self.main_depth -= 1
                    if t in _SKIP:
                        self.skip = max(0, self.skip - 1)
                    if t == "pre" and self.pre:
                        self.pre -= 1
                        if not self.skip:
                            self._emit("\n```\n")
                del self.stack[i:]
                break
        if not self.skip and (tag in _BLOCK or tag in ("h1", "h2", "h3", "h4", "h5", "h6")):
            self._emit("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self.skip:
            return
        self._emit(data if self.pre else re.sub(r"\s+", " ", data))


def html_to_text(doc: str) -> tuple[str, str]:
    """Returns (title, text). Prefers the main content area when the page marks one."""
    p = _Extractor()
    p.feed(doc)
    p.close()
    body = "".join(p.main) if len("".join(p.main).strip()) > 300 else "".join(p.all)
    lines = [ln.rstrip() for ln in body.splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return " ".join(p.title.split()), text


def clip(text: str, limit: int = MAX_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n[… gekürzt, {len(text) - limit} weitere Zeichen]"


# --- fetching ------------------------------------------------------------------------------

async def fetch_text(url: str) -> tuple[str, str, str]:
    """Returns (final_url, title, text)."""
    url = await check_url(url)
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                 headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain,*/*"}) as http:
        for _ in range(MAX_REDIRECTS + 1):
            async with http.stream("GET", url) as r:
                if r.is_redirect:
                    url = await check_url(urljoin(url, r.headers.get("location", "")))
                    continue
                if r.status_code >= 400:
                    raise WebError(f"HTTP {r.status_code} für {url}")
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if ctype and not (ctype.startswith("text/") or ctype in ("application/json", "application/xhtml+xml",
                                                                          "application/xml")):
                    raise WebError(f"kein Text ({ctype})")
                data = bytearray()
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_BYTES:
                        break
                text = data[:MAX_BYTES].decode(r.encoding or "utf-8", errors="replace")
                if "html" in ctype or (not ctype and "<html" in text[:2000].lower()):
                    title, text = html_to_text(text)
                else:
                    title = ""
                return url, title, clip(text)
    raise WebError("zu viele Weiterleitungen")


async def search_wiki(query: str, wiki: str = "gentoo", limit: int = 6) -> list[dict]:
    base = WIKIS.get(wiki)
    if base is None:
        raise WebError(f"unbekanntes Wiki {wiki!r}, möglich: {', '.join(WIKIS)}")
    params = {"action": "query", "list": "search", "srsearch": query, "format": "json",
              "srlimit": str(limit), "srprop": "snippet"}
    async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}) as http:
        r = await http.get(f"{base}/api.php", params=params)
    if r.status_code >= 400:
        raise WebError(f"HTTP {r.status_code} von {base}")
    hits = r.json().get("query", {}).get("search", [])
    out = []
    for h in hits:
        snippet = html.unescape(re.sub(r"<[^>]+>", "", h.get("snippet", "")))
        title = h.get("title", "")
        out.append({"title": title, "url": f"{base}/wiki/{quote(title.replace(' ', '_'))}",
                    "snippet": " ".join(snippet.split())})
    return out
