import os
import sys
import textwrap

import pytest

from gentoo_chan.config import Config, LlamaCppConfig
from gentoo_chan.models import LlamaServer, ModelEntry, find_model, gguf_models, resolve_backend

FAKE_SERVER = textwrap.dedent("""\
    #!{python}
    import sys, http.server
    args = sys.argv[1:]
    if "--fail" in args:
        print("error: model is broken"); sys.exit(1)
    port = int(args[args.index("--port") + 1])
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/health" else 404); self.end_headers(); self.wfile.write(b"ok")
        def log_message(self, *a): pass
    http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
""")


@pytest.fixture
def models_dir(tmp_path):
    d = tmp_path / "models"
    d.mkdir()
    (d / "Big-Model-Q4.gguf").write_bytes(b"x" * 10)
    (d / "mmproj-F16.gguf").write_bytes(b"x")
    (d / "notes.txt").write_text("x")
    return d


@pytest.fixture
def fake_server(tmp_path):
    p = tmp_path / "llama-server"
    p.write_text(FAKE_SERVER.format(python=sys.executable))
    p.chmod(0o755)
    return str(p)


def test_gguf_listing_skips_mmproj(models_dir):
    entries = gguf_models(LlamaCppConfig(models_dir=str(models_dir)))
    assert [(e.name, e.backend, e.size) for e in entries] == [("Big-Model-Q4", "llamacpp", 10)]


def test_resolve_backend(models_dir):
    cfg = Config()
    cfg.llamacpp.models_dir = str(models_dir)
    assert resolve_backend(cfg, "Big-Model-Q4").backend == "llamacpp"
    assert resolve_backend(cfg, "qwen3.5:9b").backend == "ollama"


def test_find_model():
    es = [ModelEntry("qwen3.5:9b", "ollama"), ModelEntry("Qwen3.6-35B-A3B-UD-Q4_K_M", "llamacpp")]
    assert find_model(es, "2").name == "Qwen3.6-35B-A3B-UD-Q4_K_M"
    assert find_model(es, "qwen3.5:9b").backend == "ollama"
    assert find_model(es, "35b").backend == "llamacpp"
    assert find_model(es, "qwen") is None  # ambiguous
    assert find_model(es, "3") is None


def test_per_model_args():
    cfg = Config()
    cfg.models = {"Big": {"args": ["--n-cpu-moe", 24]}}
    assert cfg.model_args("Big") == ["--n-cpu-moe", "24"] and cfg.model_args("other") == []


async def test_server_start_and_stop(models_dir, fake_server):
    srv = LlamaServer(LlamaCppConfig(server=fake_server, models_dir=str(models_dir)))
    entry = gguf_models(srv.cfg)[0]
    await srv.start(entry, 32768, ["--n-cpu-moe", "24"], timeout=20)
    assert srv.proc.poll() is None and srv.base_url.startswith("http://127.0.0.1:")
    assert ["-c", "32768"] == srv.args[srv.args.index("-c"):srv.args.index("-c") + 2]
    assert "--jinja" in srv.args and srv.args[-2:] == ["--n-cpu-moe", "24"]
    pid = srv.proc.pid
    srv.stop()
    assert srv.proc is None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def test_server_crash_is_reported(models_dir, fake_server):
    srv = LlamaServer(LlamaCppConfig(server=fake_server, models_dir=str(models_dir)))
    with pytest.raises(RuntimeError, match="model is broken"):
        await srv.start(gguf_models(srv.cfg)[0], 4096, ["--fail"], timeout=20)
    assert srv.proc is None


async def test_missing_binary(models_dir):
    srv = LlamaServer(LlamaCppConfig(server="/nonexistent/llama-server", models_dir=str(models_dir)))
    with pytest.raises(RuntimeError, match="nicht gefunden"):
        await srv.start(gguf_models(srv.cfg)[0], 4096, [], timeout=5)
