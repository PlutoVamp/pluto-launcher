# Changelog

Player-facing changes to Pluto Launcher, newest first. Every number is measured
on our own reference machine — RTX 5070 12 GB, 32 GB RAM, CachyOS, driver
620.85.02, Series S profile (720 render / 1080 output, ray tracing off) — unless
the entry says otherwise. A dropped experiment stays in the list: knowing what
did not help is part of the result.

## Unreleased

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
