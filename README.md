# gentoo-chan

Lokaler Coding-Assistent fürs Terminal. Chat links, animierte Figur rechts. Läuft gegen ein
lokales Modell (Qwen 3.5 9B) über eine OpenAI-kompatible API (Ollama oder llama.cpp-Server).

![gentoo-chan](assets/gentoo-chan.jpg)

## Installation

Voraussetzungen: Python ≥ 3.12, ein laufendes Backend (Ollama oder `llama-server`) und für
die Figur am besten ein Terminal mit Kitty-Grafikprotokoll (sonst Sixel oder Halbblöcke).

```
git clone https://github.com/yanexxbat/gentoo-chan.git
cd gentoo-chan
./install.sh            # --dev installiert zusätzlich pytest
ollama pull qwen3.5:9b
gentoo-chan toolcheck
```

`install.sh` arbeitet nur im Benutzerkontext: Es legt `.venv` im Repo an (editable Install,
die Sprites bleiben in `assets/`), setzt den Symlink `~/.local/bin/gentoo-chan` und kopiert
`config.example.toml` nach `~/.config/gentoo-chan/config.toml`, falls dort noch keine liegt.
Das Repo muss danach an seinem Ort bleiben. Ollama mit Vulkan auf Gentoo einrichten (als root):
`scripts/install-system.sh`, siehe [Systemvoraussetzungen](#systemvoraussetzungen-so-eingerichtet).

## Start

```
cd ~/projects/irgendwas
gentoo-chan                 # Projektverzeichnis = aktuelles Verzeichnis
gentoo-chan -C pfad/zum/projekt
gentoo-chan preview [zustand] [--cycle SEK] [--graphics kitty|sixel|halfcell]
gentoo-chan toolcheck       # Streaming, Thinking und Tool-Calling gegen das Backend testen
```

`~/.local/bin/gentoo-chan` ist ein Symlink auf `.venv/bin/gentoo-chan`.

Im Home-Verzeichnis oder in `/` startet gentoo-chan nicht, weil der Dateizugriff auf das
Projektverzeichnis beschränkt ist und das dann alles wäre.

## Bedienung

| Eingabe | Wirkung |
|---|---|
| `/help` | Hilfe |
| `/clear` | Gespräch leeren |
| `/compact` | Verlauf vom Modell zusammenfassen lassen |
| `/model [name]` | Modelle auflisten / wechseln |
| `/think [on\|off]` | Denkmodus umschalten |
| `/quit`, `Strg+D` | Beenden |
| `Strg+C` | Laufende Antwort (und laufenden Shell-Befehl) abbrechen |
| `Strg+O` | Letzten Denkblock auf-/zuklappen (auch per Klick) |

Rückfragen vor Schreiben und Shell-Befehlen: `j` ja, `n` nein, `i` immer (für diese Sitzung,
getrennt nach Schreiben und Shell). Bei Dateiänderungen wird vorher ein Diff angezeigt.
Ein `n` beendet den aktuellen Zug, gentoo-chan wartet dann auf eine neue Anweisung.

`GENTOO.md` im Projektverzeichnis wird beim Start gelesen und an den System-Prompt angehängt
(max. 8000 Zeichen).

## Konfiguration

`~/.config/gentoo-chan/config.toml`, siehe `config.example.toml`. Umgebungsvariablen
überschreiben die Datei: `GENTOO_CHAN_URL`, `GENTOO_CHAN_MODEL`, `GENTOO_CHAN_CONTEXT`,
`GENTOO_CHAN_GRAPHICS`.

### Kontextlänge

Ollamas `/v1`-Endpunkt ignoriert `num_ctx`. gentoo-chan legt deshalb beim Start einmalig ein
abgeleitetes Modell an (`qwen3.5:9b-ctx32k`, `PARAMETER num_ctx 32768`) und benutzt dieses.
Ändert man `context`, entsteht ein neues abgeleitetes Modell. Kontrolle: `ollama ps`.

Gemessen auf RTX 3060 12 GB (Vulkan): 32k Kontext → 6,6 GB, 100 % GPU, ca. 30 Token/s.

Beim llama.cpp-Server wird der Kontext beim Serverstart gesetzt (`llama-server -c 32768 --jinja`),
`base_url = "http://localhost:8080/v1"`.

### Denkmodus

Ollama `/v1` ignoriert `think: false`; abgeschaltet wird über `reasoning_effort: "none"`.
Bei llama.cpp über `chat_template_kwargs.enable_thinking`.

## Verhalten gegenüber dem Modell

- Tool-Calls werden strukturiert erwartet. Kommen sie als Text (`<tool_call>` mit JSON oder im
  Qwen-XML-Format `<function=...><parameter=...>`, oder als JSON-Codeblock), werden sie erkannt.
- Kaputtes JSON wird erst repariert (Codefences, Kommas am Ende, fehlende Klammern,
  Python-Literale). Gelingt das nicht, bekommt das Modell eine Fehlermeldung und versucht es neu
  (max. 2 Mal in Folge).
- Qwen 3.5 9B beendet mit Denkmodus in mehrstufigen Tool-Abläufen manchmal den Zug direkt nach
  dem Denken (gemessen: 6 von 10 Mal in einem Edit-Schritt). Ein leerer Schritt wird deshalb
  einmal ohne Denkmodus wiederholt (gemessen: 10 von 10 Mal korrekt).
- Ohne Denkmodus halluziniert das Modell bei Wissensfragen deutlich mehr. Standard ist daher an.
- Schleifenschutz (`gentoo_chan/guard.py`): Gelegentlich (gemessen ca. 1 von 20 Läufen) hängt
  das Modell in einer Endlosausgabe fest, z. B. Pi-Ziffern im Denkblock oder in der Antwort.
  Der Stream wird abgebrochen, wenn
  - über 500 Zeichen ohne Leerzeichen kommen,
  - ein Textstück (12–300 Zeichen) sich am Ende über mindestens 300 Zeichen wörtlich wiederholt,
  - das Denken länger als `think_budget` (12000 Zeichen) wird.

  Die Ausgabe dieses Versuchs wird aus Chat und Verlauf entfernt und der Schritt einmal ohne
  Denkmodus wiederholt. Hängt auch der fest, wird der Zug mit Fehler beendet. Gegen den echten
  Server geprüft: Abbruch nach 501 bzw. 410 Zeichen, Ollama generiert danach nicht weiter.
  Nebenwirkung: Bewusst gewünschte Wiederholungen („Satz 50-mal“) werden ebenfalls abgebrochen.

## Figur

Zustände: `idle listening thinking reading writing running talking asking success error sleeping`.

Sie kommen ausschließlich aus Programm-Events, nie aus dem Modelltext:

| Event | Zustand |
|---|---|
| Tippen im Eingabefeld | listening (2 s nach dem letzten Tastendruck zurück zu idle) |
| Anfrage ans Modell, Thinking-Stream | thinking |
| Antwort-Stream | talking |
| read_file, list_files, grep | reading |
| Rückfrage offen | asking |
| write_file/edit_file erlaubt | writing |
| run_shell erlaubt | running |
| Tool-Fehler, Backend-Fehler | error (einmal abspielen, dann idle) |
| Zug mit erfolgreichem Schreiben/Shell beendet | success (einmal abspielen, dann idle) |
| 180 s keine Aktivität | sleeping |

Jeder Zustand bleibt mindestens `min_hold` (0,6 s) sichtbar. Aktions-Zustände (reading, writing,
running, asking, success, error) werden nie übersprungen, auch wenn sie nur kurz dauern;
thinking/talking/listening/idle dürfen von neueren Zuständen ersetzt werden.

Layout: Kopf (Icon aus dem Kopf der idle-Figur, Name, Modell, Projekt) oben im Verlauf, Figur
rechts direkt über der Eingabezeile, darunter Meta-Zeile, Eingabe zwischen zwei Linien und
Fußzeile mit dem Rückfrage-Modus. Hintergrund transparent (Textual-Theme `ansi-dark`), damit
der Terminalhintergrund durchscheint.

Sprite-Format und Manifest: siehe `assets/README.md`. Aus einem beschrifteten Sheet:
`scripts/slice_sheet.py`.

### Darstellung

- **Kitty** (Unicode-Platzhalter des Kitty-Grafikprotokolls): Alle Frames werden einmal pro
  Panelgröße skaliert und hochgeladen. Ein Frame-Wechsel ändert nur die Vordergrundfarbe der
  Platzhalterzellen (= Bild-ID), es werden keine Bilddaten übertragen. Gemessen: Soll-fps werden
  gehalten (10,0 bei 10 fps während Streaming), in 60 bzw. 72 Screenshots während Zustandswechseln
  und Streaming war die Figur immer vollständig sichtbar.
- **Sixel**: über textual-image mit vorskalierten Frames. Nicht getestet (Kitty kann kein Sixel).
- **Halbblöcke**: über textual-image, Frames vorab auf die Hintergrundfarbe gelegt.

Skalierung und Kodierung laufen in einem Worker-Thread, die Animation in einem 30-Hz-Timer im
Event-Loop. Eingabe und Streaming werden dadurch nicht blockiert.

Bei Terminalbreite < 80 Spalten wird die Figur ausgeblendet, unter 120 Spalten auf 28 % verkleinert.

## Entwicklung

```
.venv/bin/pytest            # Tools, Parser, Backend-Stream, Agent-Loop, Zustände, UI (headless)
GENTOO_CHAN_DEBUG=1 gentoo-chan   # schreibt ~/.cache/gentoo-chan/debug.jsonl
                                  # (Modellschritte, Zustandswechsel, gemessene fps)
.venv/bin/python scripts/make_placeholders.py   # Platzhalter neu erzeugen
```

Aufbau:

```
gentoo_chan/
  __main__.py    CLI
  app.py         Textual-App, Event -> Zustand, Rückfragen, Slash-Befehle
  agent.py       Agent-Loop, Retry-Logik, /compact
  backend.py     Streaming-Client, Thinking-Trennung, Kontext-Modell
  toolparse.py   JSON-Reparatur, Tool-Calls aus Text, <think>-Splitter
  tools.py       Tools + Sandbox
  prompts.py     System-Prompt
  states.py      Zustände, StateController (Mindestdauer, Warteschlange)
  figure.py      Figur-Widget (Kitty-Pfad, Fallback), Animation
  sprites.py     Laden, Manifest, Skalierung
  preview.py     gentoo-chan preview
  toolcheck.py   gentoo-chan toolcheck
```

## Systemvoraussetzungen (so eingerichtet)

- `sci-ml/ollama` mit `sci-ml/ggml[vulkan]` (kein CUDA-Toolkit nötig), Dienst über OpenRC.
- Der Dienst-User `ollama` muss in der Gruppe `video` sein, sonst sieht Ollama die NVIDIA-GPU
  über Vulkan nicht (Log: `total_vram="0 B"`). Gesetzt über
  `ACCT_USER_OLLAMA_GROUPS_ADD="video"` in `/etc/portage/env/gentoo-chan-ollama-user.conf`.
  (`acct-user/ollama[cuda]` würde dasselbe tun, ist aber für stabile Pakete im Profil maskiert.)
- Portage-Dateien: `scripts/install-system.sh`.
- Optional für `slice_sheet.py --upscale`: `media-gfx/realesrgan-ncnn-vulkan` (stabil, als
  `--oneshot` installiert, zieht `dev-libs/ncnn[vulkan]`).
