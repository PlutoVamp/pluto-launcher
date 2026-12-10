<p align="center"><img src="github-banner.jpg" alt="Pluto Launcher" width="100%"></p>

<h1 align="center">Pluto Launcher</h1>

<p align="center">
  <b>The Xbox Series build of one title, running on Linux.</b><br>
  <a href="https://github.com/PlutoVamp/pluto-launcher/releases/latest">Download</a> ·
  <a href="#install">Install</a> ·
  <a href="#if-something-goes-wrong">Troubleshooting</a>
</p>

Pluto Launcher runs the Xbox Series build of a title on a Linux PC through
Proton and an open-source compatibility layer, tuned for one card: an NVIDIA
RTX 5070 with 12 GB. It is an early public alpha, made by one person in their
spare time. Every source is credited in [CREDITS.md](CREDITS.md), and every
number published here comes with the log it was read from.

| | |
|---|---|
| Status | Public alpha; a 20–25 fps preview, not a 30 fps build |
| Default profile | 720 render / 1080 output, Series S — a starting point: DLSS, 2×–4× frame generation, HDR10, the ray-tracing build and High Textures are each one switch away |
| Card | NVIDIA 12 GB class (RTX 5070 reference), 32 GB RAM |
| Licence | GPL-3.0-or-later |

> **No original title files are in this repository**, nor any NVIDIA or Microsoft files.
> You supply your own copy of the title and Microsoft's `d3dcompiler_47.dll`.

## New in this build

- **Hardware ray tracing** works and is measured: host-built acceleration
  structures, the title's ray-tracing shaders rewritten into DXR inline ray
  queries, **27.5 fps / 35.2 ms in a 150 s arm with 0 faults** and real
  reflections. Opt-in, off by default.
- **Frame-rate display**: a DISPLAY switch draws the rate in the game's
  top-left corner, and with frame generation the base rate and the multiplier.
  Drawn by the runtime; no overlay program is loaded any more.
- **Honest memory numbers**: 17–18 GB working set on the default profile,
  26–27 GB with High Textures.

## Status

**Playable, not release-ready.** The story, its cutscenes and free play run on
this build. The densest downtown blocks still have limited stutter, and frame
time sits in the 20–25 fps band at the Series S profile. Launch reliability is
the biggest open issue: on some boots the NVIDIA driver faults at startup.
Start a session on a fresh boot, and read
[If something goes wrong](#if-something-goes-wrong).

## What it does

- **The console build, not a PC port.** The console executable's x86-64 code
  runs directly on your CPU; the Xbox layer, the Windows boundary and the
  graphics API are translated underneath it.
- **One measured PC.** One card, one driver, one profile. Numbers are published
  with the run they came from, including the bad ones.
- **A launcher, not a script.** A GTK4 window with Play, Logs, resolution,
  upscaler, frame generation, HDR and presets; everything is also available as
  switches under `./play.sh`.
- **Shaders translated once and cached.** The first launch compiles the opening
  set (about four minutes); later launches reuse it and the title makes only
  what you touch.

**"Native" here means the CPU side is native and the graphics side is
translated.** There is no emulator and no recompiled port: the console's
machine code runs as host code, while D3D12 and the title's shaders go through
vkd3d-proton on Vulkan.

## What you need

| | |
|---|---|
| Linux | CachyOS (Arch) is the tested system; kernel 7.3 or newer |
| Graphics | NVIDIA card of the 12 GB class; RTX 5070 is the reference; driver 620.85.02 exactly |
| Memory | 32 GB recommended (26–27 GB working set with High Textures; 17–18 GB on the default profile). 16 GB swaps hard; 24 GB is untested |
| Proton | Proton Experimental (HDR also needs GE-Proton11-14) |
| Microsoft DLL | `d3dcompiler_47.dll` version 10 or newer; `setup.sh` finds it |
| Title | your own copy; nothing is bundled |

Steam is only where Proton comes from. The title is not added to Steam, Steam
does not need to run, and nothing signs in to it.

## The machine this is tested on

Every number here comes from one PC, because that is what the project owns:

| | |
|---|---|
| CPU | AMD Ryzen 7 9800X3D (8 cores, 16 threads) |
| GPU | NVIDIA GeForce RTX 5070, 12 GB (12,227 MB usable) |
| Driver | 620.85.02 exactly |
| RAM | 32 GB |
| OS | CachyOS, kernel 7.3.7 |
| Display | 2560×1440, Wayland session |

## Testers welcome

This is one person's project on one card. A report from *your* machine is worth
more than our guess, and it is how the "experimental" labels turn into numbers:

- **Other NVIDIA cards** — 8, 10, 16 GB; 30-, 40- and 50-series.
- **AMD** — RDNA 2, 3 or 4. The layer has an AMD path that has never been run on
  an AMD card; you would be the first.
- **Other systems** — a different distro, kernel, Proton build or compositor.
- **Paths we have not measured** — HDR10, 1440p and 4K, 3× and 4× frame
  generation, hardware ray tracing.

The fastest useful report: your GPU model and VRAM, driver version, distro and
kernel, Proton version, the profile and switches you used, the output of
`./play.sh --doctor`, and the run log. A report with numbers and a log can move
a label; "it crashed" cannot. Thank you — every one of these so far has become a
fix.

## Install

**The AppImage is the download.** It installs nothing and builds nothing:

```sh
chmod +x PlutoLauncher-*-x86_64.AppImage
./PlutoLauncher-*-x86_64.AppImage
```

No FUSE? Run it with `--appimage-extract-and-run`. The GPL corresponding
source and the patches are inside the file, under `source/`.

From source:

```sh
git clone https://github.com/PlutoVamp/pluto-launcher.git
cd pluto-launcher
./setup.sh
```

`setup.sh` asks only what it cannot find itself and offers to compile the
opening shaders (about four minutes). `./setup.sh --check` only reports. Then
start **Pluto Launcher** from the app menu, or run `./play.sh`.

## Supported today

| | |
|---|---|
| Default profile | 720 render / 1080 output, Series S; 20–25 fps |
| DLSS and frame generation | supported (2× on RTX 40/50; 3× and 4× on RTX 50) |
| High Textures | opt-in: 2K streamed textures, spill to memory instead of waiting |
| HDR | opt-in (HDR10, GE-Proton11-14 and an HDR monitor) |
| Ray tracing | hardware DXR: host-built acceleration structures and the title's ray-tracing shaders rewritten into inline ray queries. 27.5 fps, 35.2 ms in-world median, 0 faults in the 150 s arm, real reflections and soft shadows. Opt-in, off by default, needs the `pluto-nvidia-rt` build |
| 4K | refused on a 12 GB card |
| AMD | experimental, opted in with `PLUTO_EXPERIMENTAL_AMD=1` |
| 10 GB cards | not supported or measured |

## Frame rate

Measured on the reference card at the default profile (720 render / 1080
output, Series S), on one in-game session:

| Setting | Base (the game's own rate) | Shown (with frame generation) |
|---|---:|---:|
| 2x frame generation | ~21 fps (17.9-30.1) | **~41 fps** (20 presents, 40 frames shown) |
| 3x frame generation | ~21 fps | ~63 fps (scales; not measured in this build) |
| 4x frame generation | ~21 fps | ~84 fps (scales; not measured in this build) |

Frame generation raises what you see, not the game's own rate: input and
simulation still run at the base figure.

Turn on **Frame-rate display** (DISPLAY) and the game's top-left corner shows
the rate it is actually showing; with frame generation on, the base rate and
the multiplier sit under it (`41.3 FPS` / `21.1 BASE  FG 2X`). It is drawn by
the runtime itself — no overlay program is loaded — and costs one small rectangle
copy a frame.

### By profile (frame generation off)

Measured on the reference card; each row is one 100 s trial, not a paired arm,
so read them as a band.

| Profile | Render -> output | Upscaler | Median | Base fps |
|---|---|---|---:|---:|
| Series S (default) | 720 -> 1080 | title FSR | 39.4 ms | 25 |
| Series S | 720 -> 1080 | DLSS Quality | 37.4 ms | 27 |
| Series S | 720 -> 1080 | DLSS Balanced | 35.5 ms | 28 |
| **Series S** | **720 -> 1080** | **DLSS Performance** | **33.3 ms** | **30** |
| **Series S** | **720 -> 1080** | **DLSS Ultra Performance** | **33.3 ms** | **30** |
| Series X | 1080 -> 1440 | DLSS Performance | ~45-48 ms | ~21 |
| 4K | any -> 4K | DLSS Quality | 377 ms | 3 |

So the **30 fps profiles are the 720 render / 1080 output ones** with DLSS
Performance or Ultra Performance; the 1440p output profile sits around 21 fps.
Frame generation multiplies whichever base you pick (2x, 3x, 4x). The base rate with frame generation
off, at the same profile, is the same ~20-25 fps band.

## Settings that matter

- **Recommended for this GPU** (Ray Tracing & GPU Pipeline): one click sets the
  tested 12 GB profile — DXR off, scoped barriers on, VRAM headroom on, High
  Textures on. Every switch stays editable.
- **High Textures**: 2K streamed textures instead of the 1024 px cap, textures
  spill to memory instead of waiting, and no filled reflections. Sharper cloth,
  less pop-in; uses more VRAM and RAM.
- **HDR and ray tracing** are opt-in and cost frame time. On the alpha profile
  both are off.

## If something goes wrong

Start on a fresh boot, check the Logs page, and read
[docs/known-issues.md](docs/known-issues.md). The launcher writes everything it
does to `~/.local/state/pluto-launcher/play.log`; that file is what makes a bug
report useful.

## Clean room and no original files

No original title files, no shader dumps, no decompiled code. The runtime is
GPL-3 upstream plus our patches; the title is read from your copy at run time.
`setup.sh` finds Microsoft's `d3dcompiler_47.dll` on your PC and never bundles
it.

## Credits and licence

Pluto Launcher is built from other people's work: [foxhound](https://github.com/readmet3xt-lab/foxhound),
[VIctory](https://github.com/Marvisak/VIctory), [VIctory-linux](https://github.com/BrayanOfficiel/VIctory-linux),
[Proton](https://github.com/ValveSoftware/Proton), [vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton)
and [dxvk](https://github.com/doitsujin/dxvk). [CREDITS.md](CREDITS.md) lists
every project and which patch came from where.

GPL-3.0-or-later, as upstream: see [LICENSE](LICENSE). A permissively licensed
component would have to be a separate, clean-room project with no GPL code or
patches.

Free and GPL-3.0; if it gets you into the title, the tip jar is at
[ko-fi.com/plutovamp](https://ko-fi.com/plutovamp). Nothing is gated behind it.

## For developers

Build, profile and the full credit table are in [CREDITS.md](CREDITS.md); the
runtime patch stack and its notes are under `scripts/bases/`.
