"""Main Textual app: chat on the left, figure on the right."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

from rich.syntax import Syntax
from rich.text import Text as RichText
from textual import events, on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widget import Widget
from textual.widgets import Collapsible, Input, Markdown, Static
from textual.worker import Worker, WorkerState

from . import agent as A
from .agent import Agent
from .backend import ChatClient
from .characters import Character
from .config import Config
from . import __version__
from .figure import Figure, KittyIcon
from .speed import SpeedMeter
from .models import LlamaServer, ModelEntry, all_models, find_model, resolve_backend, save_last_model, unload_ollama
from .sprites import SpriteSet, head_icon
from .states import State
from .prompts import GENTOO_PERSONA
from .tools import ApprovalRequest, Tools

READ_TOOLS = {"read_file", "list_files", "grep", "gentoo_package"}
HELP = """\
**Befehle**
- `/help` – diese Hilfe
- `/clear` – Gespräch leeren
- `/compact` – Verlauf zusammenfassen lassen (spart Kontext)
- `/model [nummer|name]` – Modelle anzeigen oder wechseln (Ollama und .gguf-Dateien)
- `/think [on|off]` – Denkmodus umschalten
- `/quit` – beenden

**Tasten**: `Strg+C` bricht die laufende Antwort ab · `Strg+O` letzten Denkblock auf/zu · `Strg+D` beenden
"""


def _short(args: dict) -> str:
    for key in ("path", "command", "pattern"):
        if key in args:
            v = str(args[key]).replace("\n", " ")
            return v if len(v) < 70 else v[:67] + "..."
    return ""


class UserMsg(Static):
    pass


class NoticeLine(Static):
    pass


class ToolLine(Static):
    def __init__(self, name: str, args: dict) -> None:
        self.tool, self.args = name, args
        self.done = False
        super().__init__(self._head("…"))

    def _head(self, mark: str) -> RichText:
        t = RichText()
        t.append(f"{mark} ", style="bold")
        t.append(self.tool, style="bold cyan")
        t.append(f" {_short(self.args)}", style="dim")
        return t

    def finish(self, ok: bool, result: str) -> None:
        self.done = True
        t = self._head("✓" if ok else "✗")
        lines = result.strip().splitlines()
        preview = lines[:4]
        if preview:
            t.append("\n")
            t.append("\n".join("  " + ln[:110] for ln in preview), style="dim" if ok else "red")
            if len(lines) > 4:
                t.append(f"\n  … {len(lines) - 4} weitere Zeilen", style="dim")
        self.update(t)


class ThinkBlock(Collapsible):
    def __init__(self) -> None:
        self.body = Static("", classes="think-body")
        self.chars = 0
        self.t0 = time.monotonic()
        super().__init__(self.body, title="denkt …", collapsed=True, classes="think")
        self._buf: list[str] = []

    def add(self, text: str) -> None:
        self._buf.append(text)
        self.chars += len(text)
        self.title = f"denkt … ({self.chars} Zeichen)"
        if not self.collapsed:
            self.body.update("".join(self._buf))

    def finish(self) -> None:
        self.title = f"Gedanken ({time.monotonic() - self.t0:.0f}s, {self.chars} Zeichen)"
        self.body.update("".join(self._buf))


class Header(Horizontal):
    """Top of the transcript: icon, name, model, project."""

    def __init__(self, icon: Widget | None) -> None:
        super().__init__()
        self.icon = icon
        self.text = Static(id="header-text")

    def compose(self) -> ComposeResult:
        if self.icon is not None:
            yield self.icon
        yield self.text


class ApprovalPanel(Vertical):
    def compose(self) -> ComposeResult:
        yield Static(id="approval-title")
        with VerticalScroll(id="approval-diff-scroll"):
            yield Static(id="approval-diff")
        yield Static("[b]j[/b] ja   [b]n[/b] nein   [b]i[/b] immer (diese Sitzung)", id="approval-keys")


class GentooChan(App):
    TITLE = "gentoo-chan"
    # Modal screens dim the screen below, which alters the kitty placeholder colors (= image ids).
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { layout: vertical; background: ansi_default; }
    * { scrollbar-background: ansi_default; scrollbar-background-hover: ansi_default;
        scrollbar-background-active: ansi_default; scrollbar-color: #555555;
        scrollbar-color-hover: #777777; scrollbar-color-active: #999999; scrollbar-size-vertical: 1; }
    #body { height: 1fr; }
    #log { width: 1fr; height: 1fr; padding: 1 2 0 2; }
    #figure { height: 1fr; }
    Header { height: auto; margin: 0 0 1 0; }
    #header-text { padding: 0 0 0 2; height: auto; }
    UserMsg { margin: 1 0 0 0; text-style: bold; }
    NoticeLine { color: #a0a0a0; text-style: italic; }
    Markdown { margin: 0; padding: 0; background: ansi_default; }
    .think { border: none; padding: 0; margin: 0; background: ansi_default; }
    .think CollapsibleTitle { color: #a0a0a0; padding: 0; background: ansi_default; }
    .think CollapsibleTitle:hover, .think CollapsibleTitle:focus { background: ansi_default; color: ansi_default; }
    .think Contents { padding: 0; background: ansi_default; }
    .think-body { color: #a0a0a0; text-style: italic; padding: 0 0 0 2; }
    #meta-row { height: 1; padding: 0 2; }
    #speed { width: 1fr; color: #a0a0a0; }
    #meta { width: auto; color: #a0a0a0; }
    .rule { height: 1; border-top: solid #8a8a8a; margin: 0 2; }
    #prompt-row { height: 1; margin: 0 2; }
    #prompt-glyph { width: 2; color: ansi_default; text-style: bold; }
    #prompt { border: none; padding: 0; height: 1; background: ansi_default; }
    #prompt:focus { border: none; background: ansi_default; }
    #prompt > .input--placeholder { color: #8a8a8a; }
    #footer { height: 1; padding: 0 4; color: #a0a0a0; margin: 1 0 0 0; }
    ApprovalPanel { height: auto; max-height: 60%; border: round #d7b84a; margin: 0 2; padding: 0 1;
                    display: none; background: ansi_default; }
    ApprovalPanel.active { display: block; }
    #approval-title { text-style: bold; color: #d7b84a; }
    #approval-diff-scroll { height: auto; max-height: 30; background: ansi_default; }
    #approval-keys { color: #a0a0a0; }
    """
    BINDINGS = [
        Binding("ctrl+c", "interrupt", "Abbrechen", priority=True, show=False),
        Binding("ctrl+d", "quit", "Beenden", priority=True, show=False),
        Binding("ctrl+o", "toggle_think", "Denkblock", show=False),
    ]

    def __init__(self, cfg: Config, sprites: SpriteSet | None, method: str, cell: tuple[int, int],
                 root: Path, character: Character | None = None) -> None:
        super().__init__(ansi_color=True)
        self.character = character or Character("gentoo-chan", Path(), GENTOO_PERSONA)
        self.title = self.character.name
        self.theme = "ansi-dark"  # terminal colours, transparent background
        self.cfg, self.sprites, self.method, self.cell = cfg, sprites, method, cell
        self.root = root
        self.client = ChatClient(cfg.backend)
        self.server = LlamaServer(cfg.llamacpp)
        self.tools = Tools(root, self._approve)
        self.agent = Agent(self.client, self.tools, root, self.character.name, self.character.persona)
        self.turn: Worker | None = None
        self.always: set[str] = set()
        self._approval: asyncio.Future[bool] | None = None
        self._md: Markdown | None = None
        self._md_stream = None
        self._think: ThinkBlock | None = None
        self._listen_timer = None
        self._turn_wrote = False
        self._turn_failed = False
        self._attempt_widgets: list = []
        self.speed = SpeedMeter()
        self._speed_drawn = 0.0

    # --- layout ------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        icon = None
        if self.sprites is not None and self.method == "kitty":
            icon = KittyIcon(head_icon(self.sprites.get("idle").frames[0]), self.cell, cols=8, rows=4)
        self.header = Header(icon)
        with Horizontal(id="body"):
            with VerticalScroll(id="log"):
                yield self.header
            if self.sprites is not None and self.cfg.ui.graphics != "none":
                fig = Figure(self.sprites, self.method, self.cell, id="figure")
                fig.controller.min_hold = self.cfg.ui.min_hold
                fig.controller.sleep_after = self.cfg.ui.sleep_after
                self.figure: Figure | None = fig
                yield fig
            else:
                self.figure = None
        yield ApprovalPanel(id="approval")
        with Horizontal(id="meta-row"):
            yield Static(id="speed")
            yield Static(id="meta")
        yield Static(classes="rule")
        with Horizontal(id="prompt-row"):
            yield Static("❯", id="prompt-glyph")
            yield Input(placeholder=f"Frag {self.character.name} …  (/help)", id="prompt")
        yield Static(classes="rule")
        yield Static(id="footer")

    def on_mount(self) -> None:
        self.query_one("#prompt", Input).focus()
        self._layout_figure(self.size.width)
        self._status()
        entry = resolve_backend(self.cfg, self.cfg.backend.model)
        self.turn = self.run_worker(self._activate(entry, startup=True), exclusive=True, group="agent")

    async def _activate(self, entry: ModelEntry, startup: bool = False) -> bool:
        """Load a model: Ollama directly, GGUF files through an own llama-server."""
        ctx = self.cfg.model_context(entry.name)
        try:
            if entry.backend == "llamacpp":
                self._notice(f"Lade {entry.name} in llama-server …")
                self.state(State.THINKING)
                await unload_ollama(self.client.ollama_native_url)  # free the VRAM first
                await self.server.start(entry, ctx, self.cfg.model_args(entry.name))
                self.client.use(self.server.base_url, entry.name, ctx)
            else:
                self.server.stop()
                self.client.use(self.cfg.backend.base_url, entry.name, ctx)
            await self.client.prepare()
            self._status()
            # load into VRAM in the background; input stays usable meanwhile
            self.run_worker(self._warmup(), group="warmup", exclusive=True)
            if not startup:
                self._notice(f"Modell: {entry.label}")
            self.state(State.IDLE)
            return True
        except asyncio.CancelledError:
            self.server.stop()
            raise
        except Exception as e:
            url = self.client.base_url
            msg = f"Modell {entry.name} nicht bereit: {type(e).__name__}: {e}"
            if entry.backend == "ollama" and ("localhost" in url or "127.0.0.1" in url):
                msg += "\nLäuft Ollama?  sudo rc-service ollama start"
            self._mount(NoticeLine(RichText(msg, style="red")))
            self._transient(State.ERROR)
            return False
        finally:
            self._status()

    def on_resize(self, event: events.Resize) -> None:
        self._layout_figure(event.size.width)

    def _layout_figure(self, width: int) -> None:
        if not self.figure:
            return
        if width < self.cfg.ui.hide_below:
            self.figure.display = False
            return
        self.figure.display = True
        pct = self.cfg.ui.figure_width if width >= 120 else max(25, self.cfg.ui.figure_width - 10)
        self.figure.styles.width = f"{pct}%"

    # --- figure state ------------------------------------------------------------
    def state(self, s: State, *, hold: float | None = None, then: State | None = None) -> None:
        if self.figure:
            self.figure.controller.request(s, hold=hold, then=then)

    def _transient(self, s: State) -> None:
        if not self.figure:
            return
        anim = self.figure.sprites.get(s.value)
        hold = (anim.duration + anim.hold) if not anim.loop else anim.hold + 1.0
        self.state(s, hold=hold, then=State.IDLE)

    def _activity(self) -> None:
        if self.figure:
            self.figure.controller.activity()

    @property
    def busy(self) -> bool:
        return self.turn is not None and self.turn.state in (WorkerState.PENDING, WorkerState.RUNNING)

    @on(Input.Changed, "#prompt")
    def _typing(self, event: Input.Changed) -> None:
        self._activity()
        if self.busy or not event.value:
            return
        self.state(State.LISTENING)
        if self._listen_timer:
            self._listen_timer.stop()
        self._listen_timer = self.set_timer(2.0, self._stop_listening)

    def _stop_listening(self) -> None:
        if not self.busy and self.figure and self.figure.controller.state == State.LISTENING:
            self.state(State.IDLE)

    # --- chat log helpers --------------------------------------------------------
    @property
    def log_view(self) -> VerticalScroll:
        return self.query_one("#log", VerticalScroll)

    def _mount(self, widget) -> None:
        log = self.log_view
        at_bottom = log.scroll_y >= log.max_scroll_y - 2
        log.mount(widget)
        if at_bottom:
            log.scroll_end(animate=False)

    def _notice(self, text: str) -> None:
        self._mount(NoticeLine(text))

    def _status(self) -> None:
        b = self.cfg.backend
        try:
            meta = self.query_one("#meta", Static)
            footer = self.query_one("#footer", Static)
        except NoMatches:  # app is shutting down
            return
        used = self.agent.last_usage.get("prompt_tokens", 0) + self.agent.last_usage.get("completion_tokens", 0)
        backend = "Ollama" if self.client.is_ollama else "llama.cpp"
        notes = " · GENTOO.md geladen" if self.agent.project_notes else ""
        head = RichText()
        head.append(self.character.name, style="bold")
        head.append(f" v{__version__}\n", style="#a0a0a0")
        head.append(f"{self.client.model} · {self.client.context // 1024}k Kontext · {backend} lokal\n", style="#a0a0a0")
        root = str(self.root)
        home = str(Path.home())
        if root.startswith(home + "/"):
            root = "~" + root[len(home):]
        head.append(f"{root}{notes}", style="#a0a0a0")
        self.header.text.update(head)

        m = RichText(style="#a0a0a0")
        if used:
            ctx = self.client.context
            full = used / ctx
            m.append(f"Kontext {used}/{ctx}", style="#d7b84a" if full > 0.8 else "#a0a0a0")
            m.append(" (/compact) · " if full > 0.8 else " · ")
        m.append("● ", style="bold" if self.agent.think else "#6a6a6a")
        m.append(f"denken {'an' if self.agent.think else 'aus'} · /think")
        meta.update(m)

        f = RichText(style="#a0a0a0")
        names = {"write": "Schreiben", "shell": "Shell", "web": "Web"}
        free = [names[k] for k in ("write", "shell", "web") if k in self.always]
        mode = f"ohne Rückfrage: {', '.join(free)}" if free else "fragt vor Änderungen und Web"
        f.append("▸▸ ", style="#d7b84a")
        f.append(mode, style="#d7b84a")
        f.append(" (j/n/i)" if not self.always else "")
        f.append(" · Strg+C abbrechen · /help")
        footer.update(f)

    async def _end_stream(self) -> None:
        if self._md_stream is not None:
            await self._md_stream.stop()
        self._md_stream = None
        self._md = None
        if self._think is not None:
            self._think.finish()
            self._think = None

    # --- input -------------------------------------------------------------------
    @on(Input.Submitted, "#prompt")
    async def _submit(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return
        if text.startswith("/"):
            event.input.value = ""
            self._activity()
            await self._command(text)
            return
        if self.busy:
            self._notice("Läuft noch. Strg+C zum Abbrechen.")
            return
        event.input.value = ""
        self._activity()
        self._mount(UserMsg(f"› {text}"))
        self.log_view.scroll_end(animate=False)
        self._turn_wrote = self._turn_failed = False
        self.turn = self.run_worker(self._run_turn(text), exclusive=True, group="agent")

    async def _run_turn(self, text: str) -> None:
        try:
            await self.agent.run(text, self._on_event)
        except asyncio.CancelledError:
            if self.speed.active:
                self._speed_finish(discarded=True)
            await self._end_stream()
            self.tools.kill_shell()
            line = getattr(self, "_tool_line", None)
            if line is not None and not line.done:
                line.finish(False, "abgebrochen")
            self._drop_dangling()
            self._notice("Abgebrochen.")
            self.state(State.IDLE)
            raise
        except Exception as e:  # backend down, HTTP errors, ...
            await self._end_stream()
            self._drop_dangling()
            text = str(e)
            m = re.search(r"request \((\d+) tokens\) exceeds the available context size \((\d+) tokens\)", text)
            if m or "context length" in text.lower() or "context size" in text.lower():
                # the unanswered question stays out of the history, so /compact works on the rest
                if self.agent.messages and self.agent.messages[-1]["role"] == "user":
                    self.agent.messages.pop()
                size = f" ({m.group(1)} von {m.group(2)} Tokens)" if m else ""
                msg = (f"Kontext voll{size}. /compact fasst den Verlauf zusammen, /clear leert ihn. "
                       "Danach die Frage nochmal stellen.")
            else:
                msg = f"Fehler: {type(e).__name__}: {e}"
            self._mount(NoticeLine(RichText(msg, style="red")))
            self._transient(State.ERROR)
        finally:
            self._status()

    def _drop_dangling(self) -> None:
        """After an abort the history may end in tool calls without results; close them."""
        msgs = self.agent.messages
        if msgs and msgs[-1]["role"] == "user":
            return
        pending = []
        for m in reversed(msgs):
            if m["role"] == "tool":
                break
            if m["role"] == "assistant" and m.get("tool_calls"):
                pending = m["tool_calls"]
                break
            if m["role"] in ("assistant", "user"):
                break
        answered = {m.get("tool_call_id") for m in msgs if m["role"] == "tool"}
        for tc in pending:
            if tc["id"] not in answered:
                msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": "Abgebrochen vom Benutzer."})

    async def _on_event(self, ev: A.AgentEvent) -> None:
        if isinstance(ev, (A.Thinking, A.Text)):
            self._speed_chunk()
        elif self.speed.active and isinstance(ev, (A.StepStart, A.ToolStart, A.TurnDone, A.TurnError, A.Discard)):
            self._speed_finish(discarded=isinstance(ev, A.Discard))
        if isinstance(ev, A.StepStart):
            self.speed.start()
            await self._end_stream()
            self._attempt_widgets = []
            self.state(State.THINKING)
        elif isinstance(ev, A.Discard):
            # the model got stuck: remove what this attempt streamed into the log
            await self._end_stream()
            for w in self._attempt_widgets:
                await w.remove()
            self._attempt_widgets = []
            self.state(State.THINKING)
        elif isinstance(ev, A.Thinking):
            if self._think is None:
                self._think = ThinkBlock()
                self._attempt_widgets.append(self._think)
                self._mount(self._think)
            self._think.add(ev.text)
            self.state(State.THINKING)
        elif isinstance(ev, A.Text):
            if self._think is not None:
                self._think.finish()
                self._think = None
            if self._md is None:
                if not ev.text.strip():
                    return
                self._md = Markdown()
                self._attempt_widgets.append(self._md)
                self._mount(self._md)
                self._md_stream = Markdown.get_stream(self._md)
            await self._md_stream.write(ev.text)
            log = self.log_view
            if log.scroll_y >= log.max_scroll_y - 3:
                log.scroll_end(animate=False)
            self.state(State.TALKING)
        elif isinstance(ev, A.ToolStart):
            await self._end_stream()
            self._tool_line = ToolLine(ev.name, ev.args)
            self._mount(self._tool_line)
            if ev.name in READ_TOOLS:
                self.state(State.READING)
            # write/shell: state is set by the approval step
        elif isinstance(ev, A.ToolEnd):
            self._tool_line.finish(ev.ok, ev.result)
            if ev.ok and ev.name in ("write_file", "edit_file", "run_shell"):
                self._turn_wrote = True
            if not ev.ok and not ev.rejected:
                self._turn_failed = True
                self._transient(State.ERROR)
        elif isinstance(ev, A.Notice):
            self._notice(ev.text)
        elif isinstance(ev, A.TurnDone):
            await self._end_stream()
            if ev.rejected:
                self._notice("Gestoppt. Was soll ich stattdessen tun?")
                self.state(State.IDLE)
            elif self._turn_wrote:
                self._transient(State.SUCCESS)
            else:
                self.state(State.IDLE)
        elif isinstance(ev, A.TurnError):
            await self._end_stream()
            self._mount(NoticeLine(RichText(ev.message, style="red")))
            self._transient(State.ERROR)
        self._status()

    # --- generation speed ---------------------------------------------------------
    def _speed_chunk(self) -> None:
        if not self.speed.active:
            self.speed.start()
        self.speed.chunk()
        now = time.monotonic()
        if now - self._speed_drawn >= 0.25:
            self._speed_drawn = now
            rate = self.speed.live()
            if rate:
                self._speed_show(RichText(f"… {rate:.0f} tok/s", style="#a0a0a0"))

    def _speed_finish(self, discarded: bool = False) -> None:
        usage = {} if discarded else self.agent.step_usage
        rate, n = self.speed.finish(usage.get("completion_tokens"))
        if rate:
            self._speed_show(RichText(f"{rate:.1f} tok/s · {n} Tokens", style="#a0a0a0"))

    def _speed_show(self, text: RichText) -> None:
        try:
            self.query_one("#speed", Static).update(text)
        except NoMatches:
            pass

    # --- approval ----------------------------------------------------------------
    async def _approve(self, req: ApprovalRequest) -> bool:
        working = {"shell": State.RUNNING, "write": State.WRITING}.get(req.kind, State.READING)
        # after web content in this turn, "always" no longer covers write/shell (prompt injection)
        guarded = self.tools.tainted and req.kind in ("write", "shell")
        if req.kind in self.always and not guarded:
            self.state(working)
            return True
        self.last_approval = req
        panel = self.query_one(ApprovalPanel)
        label = {"shell": "Befehl ausführen?", "write": "Datei ändern?", "web": "Ins Internet?"}[req.kind]
        note = "  (Webinhalt in diesem Zug: Rückfrage trotz »immer«)" if guarded and req.kind in self.always else ""
        self.query_one("#approval-title", Static).update(f"{label}  {req.title}{note}")
        diff = self.query_one("#approval-diff", Static)
        if req.diff:
            diff.update(Syntax(req.diff, "diff", theme="ansi_dark", word_wrap=True))
            diff.display = True
        else:
            diff.display = False
        panel.add_class("active")
        prompt = self.query_one("#prompt", Input)
        prompt.disabled = True
        panel.focus()
        self.state(State.ASKING)
        self._approval = asyncio.get_running_loop().create_future()
        try:
            answer = await self._approval
        finally:
            self._approval = None
            panel.remove_class("active")
            prompt.disabled = False
            prompt.focus()
        if answer == "always":
            self.always.add(req.kind)
            self._status()
        ok = answer in ("yes", "always")
        if answer != "yes":
            self._notice({"always": "erlaubt (immer, diese Sitzung)", "no": "abgelehnt"}[answer])
        self.state(working if ok else State.THINKING)
        return ok

    def on_key(self, event: events.Key) -> None:
        if self._approval is None or self._approval.done():
            return
        key = event.key.lower()
        answer = {"j": "yes", "y": "yes", "n": "no", "i": "always", "a": "always"}.get(key)
        if answer:
            event.stop()
            self._approval.set_result(answer)

    # --- actions -----------------------------------------------------------------
    def action_interrupt(self) -> None:
        if self.busy and self.turn:
            self.turn.cancel()
            self.tools.kill_shell()
            return
        prompt = self.query_one("#prompt", Input)
        if prompt.value:
            prompt.value = ""
        else:
            self._notice("Nichts läuft. Strg+D oder /quit beendet.")

    def action_toggle_think(self) -> None:
        blocks = list(self.query(ThinkBlock))
        if blocks:
            b = blocks[-1]
            b.collapsed = not b.collapsed
            b.body.update("".join(b._buf))

    # --- slash commands ----------------------------------------------------------
    async def _command(self, line: str) -> None:
        cmd, _, arg = line.partition(" ")
        arg = arg.strip()
        blocking = cmd in ("/clear", "/compact") or (cmd == "/model" and arg)
        if blocking and self.busy:
            self._notice(f"{cmd} geht gerade nicht, es läuft noch etwas. Strg+C bricht ab.")
            return
        if cmd == "/help":
            self._mount(Markdown(HELP))
        elif cmd == "/clear":
            self.agent.clear()
            await self.log_view.remove_children()
            self._notice("Gespräch geleert.")
        elif cmd == "/compact":
            self._notice("Fasse zusammen …")
            self.state(State.THINKING)
            self.turn = self.run_worker(self._compact(), exclusive=True, group="agent")
        elif cmd == "/model":
            await self._model(arg)
        elif cmd == "/think":
            if arg in ("on", "an"):
                self.agent.think = True
            elif arg in ("off", "aus"):
                self.agent.think = False
            else:
                self.agent.think = not self.agent.think
            self._notice(f"Denkmodus {'an' if self.agent.think else 'aus'}.")
        elif cmd in ("/quit", "/exit"):
            self.exit()
        else:
            self._notice(f"Unbekannter Befehl {cmd}. /help zeigt alle.")
        self._status()

    async def _compact(self) -> None:
        try:
            before = self.agent.last_usage.get("prompt_tokens", 0)
            summary = await self.agent.compact()
            if not summary:
                self._notice("Nichts zum Zusammenfassen.")
            else:
                self._mount(Markdown(f"**Zusammenfassung** (vorher {before} Tokens)\n\n{summary}"))
            self.state(State.IDLE)
        except Exception as e:
            self._mount(NoticeLine(RichText(f"/compact fehlgeschlagen: {e}", style="red")))
            self._transient(State.ERROR)
        finally:
            self._status()

    async def _warmup(self) -> None:
        try:
            await self.client.warmup()
        except Exception:
            pass  # the first real request reports problems

    async def _model(self, query: str) -> None:
        entries = await all_models(self.cfg, self.client.ollama_native_url)
        if not entries:
            self._notice("Keine Modelle gefunden (Ollama aus? Keine .gguf in "
                         f"{self.cfg.llamacpp.models_dir}?)")
            return
        if not query:
            current = self.client.requested
            lines = [f"{'→' if e.name == current else ' '} {i}  {e.label}" for i, e in enumerate(entries, 1)]
            self._notice("Modelle (wechseln mit /model <nummer>):\n" + "\n".join(lines))
            return
        entry = find_model(entries, query)
        if entry is None:
            self._notice(f"Modell {query!r} nicht gefunden oder nicht eindeutig. /model zeigt alle.")
            return
        if entry.name == self.client.requested:
            self._notice(f"{entry.name} ist schon aktiv.")
            return
        self.turn = self.run_worker(self._switch(entry), exclusive=True, group="agent")

    async def _switch(self, entry: ModelEntry) -> None:
        if await self._activate(entry):
            self.cfg.backend.model = entry.name
            save_last_model(entry.name)
