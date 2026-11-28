# Characters and sprites

```
assets/characters/
  gentoo-chan/
    sheet.png          character sheet the frames were cut from
    persona.txt        personality lines for the system prompt
    manifest.toml
    idle/00.png 01.png ...
    thinking/00.png ...
    ...
  windows-chan/
    ...
```

Every folder with frames in `idle/` is a character (`gentoo-chan characters`), selected with
`gentoo-chan -c NAME` or `[ui] character = "NAME"` in the config.

States: `idle listening thinking reading writing running talking asking success error sleeping`

## persona.txt

One style rule per line, in English (the system prompt is English, the answers stay German).
They are inserted as a list under "Style:" in the system prompt. Keep it to two or three lines;
the model is small. Without `persona.txt` the character gets "Short, calm, direct."

```
Friendly, cheerful and a little eager, but still to the point.
You are a Windows fan who ended up on a Gentoo machine and makes the best of it.
A joke about reboots, updates or blue screens is allowed only rarely.
```

## Format

- PNG, RGBA with a transparent background.
- Recommended size: **512 x 768 px** (portrait, 2:3). Anything up to about 1024 x 1536 works;
  larger only costs memory. Frames are scaled down to the panel, never up beyond the source size
  (kitty scales the image into the cell box).
- All frames of all states should have the same size. If they differ, they share one scale factor
  (taken from the largest frame) and are anchored bottom-center, so nothing jumps.
- Frames are played in file name order: `00.png`, `01.png`, ...
- A missing state (no folder or no PNGs) uses the `idle` frames and the `idle` settings.
  `idle` is required.

## manifest.toml

```toml
[default]        # applies to every state
fps = 6
loop = true

[success]
fps = 8
loop = false     # play once, stay on the last frame
hold = 1.2       # then wait this long (seconds) before returning to idle
```

`hold` only matters for non-looping states (`success`, `error`).

## Test

```
gentoo-chan preview thinking -c windows-chan   # arrow keys switch states, space restarts
gentoo-chan preview --cycle 1.5                # cycle through all states
```

## From a character sheet

```
.venv/bin/python scripts/slice_sheet.py assets/characters/gentoo-chan/sheet.png --upscale 3
.venv/bin/python scripts/slice_sheet.py assets/characters/windows-chan/sheet.png --label-color 29,110,189 --upscale 3
```

The frames are written next to the sheet (`assets/characters/<name>/<state>/00.png`); a second
argument sets another output folder.

`--upscale 3` runs every cut pose through Real-ESRGAN (`realesrgan-x4plus-anime`, 4x, keeps
alpha; `emerge media-gfx/realesrgan-ncnn-vulkan`) and stores it at 3x the sheet size
(gentoo-chan: 261x500 -> 783x1500, windows-chan: 299x503 -> 897x1509). Without the option the
poses keep the sheet resolution.
The sheet must be a PNG with real transparency (a JPG with a baked-in checkerboard does not work).

Cuts a sheet with one pose per state and a label pill under each pose (reading order:
idle, listening, thinking, talking, reading, writing / running, asking, success, error, sleeping;
change with `--order`). Labels are found in one of two ways:

- default: pills with a light purple outline (gentoo-chan). Works when the pills touch the feet
  and share their colour.
- `--label-color R,G,B`: solid pills of that colour with light text (windows-chan: blue
  `29,110,189`). Rows are scanned for long runs of the colour; a pill that touches the shoes
  gets its top from the common pill height.

The labels are removed, faint background haze is cleared, effect symbols near a pose are kept
with it. All poses keep the sheet scale and share one canvas, anchored bottom-center on the
body. Existing PNGs in the state folders are replaced.

## Placeholders

`scripts/make_placeholders.py [DIR]` writes simple numbered placeholder frames
(default: `assets/characters/placeholder/`, which then shows up as a character).
