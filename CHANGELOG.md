# Changelog

Player-facing changes to Pluto Launcher, newest first. Every number is measured
on our own reference machine — RTX 5070 12 GB, 32 GB RAM, CachyOS, driver
620.85.02, Series S profile (720 render / 1080 output, ray tracing off) — unless
the entry says otherwise. A dropped experiment stays in the list: knowing what
did not help is part of the result.

## 0.3.2-alpha — 2026-12-11

- **The desktop keeps 768 MB.** The 12 GB budget is 7,200 MB (was 9,200):
  12,227 − 1,380 desktop − 2,200 driver growth = 8,647; the worst floor the
  card was seen at is 8,047; minus a 768 MB display reserve = 7,279. In 0.3.1
  the card reached 0 MB free while the title ran, and the compositor's own
  256 KiB buffer failed before the game did.
- **DLSS-G survives a stall.** Frame generation switched off for the 2.5 s
  stall reset and back on could leave Streamline reading a null
  (`nvngx_dlssg`, access violation, exit code 9). The profile sends
  `PLUTO_FRAMEGEN_STALL_HOLD=1`: the resources stay through the stall and the
  options are asked again on the first fresh frame.
- **GE-Proton11-17.** The HDR path moves three releases forward: the
  Wine-Wayland swapchain-destroy-on-exit fix, vkd3d-proton v3.2, DXVK 3.2-24
  and the Wayland fullscreen fixes. 11-17 also carries the rb-tree server view
  store (its hotfix 0078), so the viewtree rebuild skips our patch when the
  source already has it.
- **The CLI gets the measured texture stage.** `TEXTURE_STAGE_MS` 16/12 -> 4/3
  in `run.sh`: the 16/12 pair was the losing control of the arm the GUI sends
  (11,714 MB, p10 7.1 fps, 43 frames over 100 ms against 10,065 MB, p10 21.2,
  11).
- **A known NVIDIA 620.x bug is named in the docs.** The intermap insert
  failure path unlinks `DevMemoryTable` unconditionally, corrupting it and
  hanging the desktop; NVIDIA PR #1542 fixes it and CachyOS package PR #2249
  carries it. Until a driver with it ships, keeping the card under the wall is
  the portable mitigation.

## 0.3.1-alpha — 2026-12-11

Supersedes 0.3.0-alpha.

- **The in-place memory cap follows the PC, not a fixed 8 GB.** 0.3.0 turned
  memory-in-place on everywhere but held 8 GB whatever the card; on an 8 GB
  card or a 16 GB PC that is more pages than the machine should hand the GPU.
  The cap is now sized from the card and the RAM: 8 GB on the 12 GB reference,
  4 GB on an 8 GB card, 3 GB on a 6 GB card, and never more than a quarter of
  system RAM. Same switch, same measured win where it was measured.
- **The release notes now carry the 1440p profile**: Series X draws at native
  2560×1440, and the 1440-output arms are stated with their own numbers
  instead of only the 720p Series S band. Everything else is the 0.3.0
  section below.

## 0.3.0-alpha — 2026-12-11

### Launcher — one settings surface, one profile per console
- **Series S and Series X are separate profiles.** Resolution, upscaler,
  quality tier, ray tracing, frame generation, HDR, sync, monitor, sharpness
  and every texture/memory switch are saved per console. Switching console
  saves the old one and restores the new one; nothing crosses. A resolution
  from the other console's range is a console switch, not a value change.
- **The four tiles are the settings.** Menus open upwards from the tiles and
  save to the active profile, so there is no second Settings page to keep in
  sync. The duplicate sidebar entry and the hero's Settings button are gone.
- **Series S shows its own art; Series X keeps yours.** The Series S profile
  draws the green-jersey backdrop, the Series X profile keeps the player's own
  `launcher-backdrop.png`. The picture changes the moment the console does,
  with no resize.
- **Series X means native 1440.** Picking Series X sets a 1440 render instead
  of the 1080-render preset the old dropdown implied; Series S is 720–1080.
- **The page's resolution always reaches the launch.** A quality tier is a set
  of defaults now, not a replacement: what the page shows is what `run.sh`
  gets. This fixes a window that said 1440p while the game drew 720p.
- **The profile summary wraps.** The line under PLAY (console · upscaler ·
  frame generation · ray tracing · sync) is two wrapped lines instead of a
  sentence clipped by the window edge, and it still opens Settings.
- **Memory headroom is sized to the card** (4–6 GB cards get a clamped budget,
  4K keeps its measured reserve), and Series S no longer inherits the 12 GB
  texture slab it never had.
- **Monitor picker, DLSS sharpness, and a cache cleaner that says what it
  frees.** The build list shows only player builds, the lab variants are gone,
  and the Backup-saves control is removed.
- **An upgrade keeps its warm shaders.** `glcache-adopt` copies the compiled-
  pipeline files an older Pluto install (or a second launcher) left in
  NVIDIA's default cache into the folder this run reads: only files named
  `pluto*`, never overwriting, and a no-op when the cache is already warm, so
  the four-minute warm is not paid again after an update.
- **The cache cleaner shows the whole bill.** Three tiers (safe, builds, kept)
  with the consequence written on each row, `--dry-run` first, and the
  driver's own pipeline cache is reported too — 23 GB on the reference box,
  the largest and previously invisible piece.
- **Fixed in the window:** a first-run profile read could blank the window
  (the console name was passed as a file path); the console echo no longer
  overwrites a chosen resolution; Auto no longer skips the whole Series X
  memory profile; native 1440 no longer reserves 1,024 MB more than the arm
  that measured it; the measured 2,800 MB slab is actually applied; the
  panel's remembered choices fill only what the launcher did not set, so they
  cannot override the profile; and the legacy software ray tracer is gone —
  one Ray Tracing switch, labelled for the hardware path. Resolution presets
  read "output" and "drawn at" in words.

### Series X — native 1440, not just Series S
- **The Series X tile draws at 2560×1440** with DLSS, optional hardware DXR,
  2×/3× frame generation, HDR10 and High Textures; Series S stays 720–1080.
  The 1440p memory values are the measured ones: a 2,800 MB texture slab,
  512 MB of card windows and a 4,200 MB stream budget.
- **1440 output + DXR + 3× FG + HDR10 fits a 12 GB card**: one 150 s arm
  peaked at 8,888 / 12,227 MB (72 %, 3.34 GB free), locked an exact 3.0000×
  and showed ~50 fps, 0 faults. The 1440 output + DLSS + 2× FG arm held a
  48.45 ms real median (~20.6 fps base, ~41 shown) at 9,823 MB peak, 0 faults.
  These arms draw at 1080 and upscale to 1440; the Series X tile's native
  2560×1440 draw uses the same memory sizing and is the profile the owner runs.
- **The frame-time numbers in this file that say 38–45 ms are the 720p Series
  S profile.** A 1440p draw costs more; that is why the Series S/X split
  exists and why the launcher now keeps a separate profile for each.

### Measured — the first lever that wins
- **Memory in place** (`PLUTO_INPLACE=1`, 8 GB cap): the card reads the
  title's own memory where it lies instead of a copy of it. Three interleaved
  pairs on the Series S profile, in-world frames only: 54.6/47.4, 52.9/48.6,
  58.8/54.0 ms — **−7.2, −4.3 and −4.8 ms**, always the same direction. It
  places 72 windows and 344 MB today; 3,456 windows are refused as "view
  memory or not private memory committed whole", which is the next piece of
  work, not a knob. On by default in the 12 GB profile.
- **In-game settings panel** (F10, `PLUTO_OVERLAY=1`, off by default): the
  runtime draws its own menu — frame-rate line, Frame Gen 2×/3×/4×, DLSS
  sharpness, texture ceiling, stream budget, textures in PC memory. Every one
  takes effect without a restart, and the title's keys and pad are held back
  while it is open.
- **The launcher names a GPU fault** instead of "an error occurred": Xid 13 /
  31 / 79 / 109 and a killed run each say what happened and what to change.
- **High Textures warns before it swaps**: on a PC below 24 GB the switch says
  the working set is 26–27 GB. "Recommended for this GPU" now sizes High
  Textures and the rest of the profile to the card *and* the RAM.

### Changed
- **Arms are compared on in-world frames only.** Medians taken over every frame
  line mixed the menu (a locked 30 fps, zero copies) with the world; in one
  session the identical control read 45.4 ms and then 53.2 ms nine arms later,
  so a 2 ms lever cannot be resolved by a single pair. Interleaved pairs, in-
  world lines, and this changelog records the nulls too.
- **Texture uploads are reported by size** in the five-second line, so a small
  texture crossing the bus every frame (a minimap or fog tile) is visible.

### Dropped (measured, with numbers)
- `PLUTO_TEXTURE_SAME_TABLED`, `PLUTO_INDIRECT_MERGE`, `PLUTO_READ_GUARDED`,
  `PLUTO_LAND_SKIP`, `PLUTO_CARD_STEPS_JOIN`: flat within the machine's own
  drift; none ships on.
- `PLUTO_INDIRECT_BATCH=2` and `PLUTO_RELAY_COPY=1` ship on but are **unproven,
  not wins**: the batch round compared a configuration with itself (identical
  manifests in all four arms) and the relay-copy line was written from an arm
  that was never run. Scoped barriers stay on and do have arms behind them
  (the frame-generation spike and the >50 ms frames both fall).
- Window copies with no byte ceiling: a 3 GB ceiling is one switch away
  (`PLUTO_LOOSE_MB`) but unmeasured on a quiet enough machine yet.

### Notes
- The dropped "host ray-tracing structures, second attempt" below is the
  *host acceleration-structure rebuild* path (`PLUTO_RT_HOST_AS`). The shipped
  ray tracing is the other mechanism: the translator rewrites the title's
  ray-tracing shaders into DXR 1.1 inline ray queries, and that path is the
  27.5 fps / 35.2 ms arm in the README. They are not the same code.


### Changed
- Frame-time work re-targeted from the CPU side to memory placement. The card
  is 97 % SM-busy at 93 W with memory controllers at 14 %; our work is queued
  on it 98 % of every in-world second, so preparing-time levers cannot move
  the frame. A week of dropped levers is re-read in that light.
- Live `fps · ms` in the window title, read once a second from the runtime's
  own frame line.

### Measured
- Window placement, finer windows + card budget + 2 GB BAR room: hot PC-side
  bytes 2,694 → 1,559 MB, PCIe reads −22 %, p95 −4.4 ms, frame median −2.0 ms
  (pairs −0.9 / −3.1), card ≤ 10.5 GB, clean screenshots. Round invalid by its
  own pre-registered band (control arm over its ceiling) and being repeated.
- Default profile footprint on a 10 GB-class budget: sampler p95
  9,836 / 10,128 MB, stand-ins 0.00 %, 0 faults, no frame cost.
- Default build, 150 s level-camera run: SM 97 %, 93 W, memory controller
  14 %, 4.4 GB/s into the card, 39.7 ms median.

### Dropped
- Host ray-tracing structures, second attempt: builder hook clean on every
  window (100 % of 14.7k–17.0k geometries named), but uncapped rebuilding to
  the same destination always ends in a driver MMU fault; single, synthetic and
  bounded builds are clean. Needs rebuild ordering, not tuning.
- 1440→4K output on 12 GB: 71–86 ms for three reports, then 2.2 fps at 96 %
  card memory. Needs texture pooling and streaming, not a budget knob.
- Pipeline residency as the stutter lever: 941 pipeline lines, all during load,
  none in the world; 547 of 2,293 in-world frames over 50 ms, none coinciding.
- Subdividing title windows to 256 KiB: bus reads +19 %, frame 2.0 ms slower.

## 0.1.0-alpha — 2026-12-07

First public build.

- 720 render / 1080 output through the title's own FSR, Series S profile, ray
  tracing and frame generation off.
- Labelled a **20–25 fps preview**, not a 30 fps build. Measured default: late
  median 38.1 ms (26 fps), late p95 46.2 ms on one clean 90 s run.
- Ray tracing available as an unverified experimental option on 10 GB+ NVIDIA
  cards: it draws, misses structure pages, is slower (9–14 fps in a first play
  test), and can hang the driver. Off by default.
- Launcher refuses the four upscaler modes that crash the title at load, and
  does not offer 4K output on 12 GB.
- Requires driver 620.85.02 exactly; the preflight names the version to install
  on anything else.
