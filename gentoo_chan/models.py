"""Model catalogue (Ollama + local GGUF files) and a managed llama-server process."""

from __future__ import annotations

import asyncio
import ctypes
import os
import re
import signal
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .config import Config, LlamaCppConfig

STATE_FILE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "gentoo-chan" / "model"
SERVER_LOG = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "gentoo-chan" / "llama-server.log"


@dataclass
class ModelEntry:
    name: str
    backend: str  # "ollama" | "llamacpp"
    path: Path | None = None
    size: int = 0  # bytes

    @property
    def label(self) -> str:
        where = "Ollama" if self.backend == "ollama" else "llama.cpp"
        size = f", {self.size / 1e9:.1f} GB" if self.size else ""
        return f"{self.name}  ({where}{size})"


def gguf_models(cfg: LlamaCppConfig) -> list[ModelEntry]:
    d = Path(cfg.models_dir).expanduser()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.gguf")):
        if p.name.startswith("mmproj"):
            continue
        out.append(ModelEntry(p.stem, "llamacpp", p, p.stat().st_size))
    return out


async def ollama_models(native_url: str) -> list[ModelEntry]:
    try:
        async with httpx.AsyncClient(timeout=3) as http:
            r = await http.get(f"{native_url}/api/tags")
            r.raise_for_status()
    except httpx.HTTPError:
        return []
    out = []
    for m in r.json().get("models", []):
        name = m.get("name", "")
        if re.search(r"-ctx\d+k$", name):  # derived context models created by gentoo-chan
            continue
        out.append(ModelEntry(name, "ollama", None, m.get("size", 0)))
    return sorted(out, key=lambda e: e.name)


async def unload_ollama(native_url: str) -> None:
    """Unload every model Ollama currently holds in VRAM."""
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.get(f"{native_url}/api/ps")
            for m in r.json().get("models", []):
                await http.post(f"{native_url}/api/generate", json={"model": m["name"], "keep_alive": 0})
    except (httpx.HTTPError, ValueError):
        pass  # Ollama not running: nothing to free


async def all_models(cfg: Config, native_url: str) -> list[ModelEntry]:
    return await ollama_models(native_url) + gguf_models(cfg.llamacpp)


def find_model(entries: list[ModelEntry], query: str) -> ModelEntry | None:
    """By number (1-based), exact name, or unique substring."""
    if query.isdigit() and 1 <= int(query) <= len(entries):
        return entries[int(query) - 1]
    for e in entries:
        if e.name == query:
            return e
    hits = [e for e in entries if query.lower() in e.name.lower()]
    return hits[0] if len(hits) == 1 else None


def resolve_backend(cfg: Config, name: str) -> ModelEntry:
    """Decide where a configured model name lives (GGUF file wins over Ollama)."""
    for e in gguf_models(cfg.llamacpp):
        if e.name == name:
            return e
    return ModelEntry(name, "ollama")


def load_last_model() -> str | None:
    try:
        return STATE_FILE.read_text().strip() or None
    except OSError:
        return None


def save_last_model(name: str) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(name + "\n")
    except OSError:
        pass


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _die_with_parent() -> None:
    """Child process setup: get SIGTERM when gentoo-chan dies (Linux prctl)."""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except OSError:
        pass
    os.setsid()


@dataclass
class LlamaServer:
    """One llama-server process owned by this gentoo-chan instance."""

    cfg: LlamaCppConfig
    proc: subprocess.Popen | None = None
    port: int = 0
    model: ModelEntry | None = None
    args: list[str] = field(default_factory=list)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def command(self, entry: ModelEntry, context: int, extra: list[str]) -> list[str]:
        return [
            self.cfg.server, "-m", str(entry.path), "--alias", entry.name,
            "--host", "127.0.0.1", "--port", str(self.port),
            "-c", str(context), "--jinja", *self.cfg.args, *extra,
        ]

    async def start(self, entry: ModelEntry, context: int, extra: list[str], timeout: float = 300) -> None:
        self.stop()
        self.port = _free_port()
        self.args = self.command(entry, context, extra)
        SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
        log = SERVER_LOG.open("w")
        try:
            self.proc = subprocess.Popen(self.args, stdout=log, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, preexec_fn=_die_with_parent)
        except FileNotFoundError:
            raise RuntimeError(f"{self.cfg.server} nicht gefunden (emerge sci-misc/llama-cpp)") from None
        finally:
            log.close()
        self.model = entry
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        async with httpx.AsyncClient(timeout=2) as http:
            while loop.time() < deadline:
                if self.proc.poll() is not None:
                    tail = SERVER_LOG.read_text(errors="replace").strip().splitlines()[-3:]
                    self.proc = None
                    raise RuntimeError("llama-server beendet: " + " | ".join(tail))
                try:
                    r = await http.get(f"http://127.0.0.1:{self.port}/health")
                    if r.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.5)
        self.stop()
        raise RuntimeError(f"llama-server nicht bereit nach {timeout:.0f}s (Log: {SERVER_LOG})")

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        self.model = None
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=10)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
