<p align="center"><img src="github-banner.jpg" alt="Pluto Launcher" width="100%"></p>

<h1 align="center">Pluto Launcher</h1>

<p align="center">
  <b>The console build of a Series title, running on a Linux PC.</b><br>
  <a href="https://github.com/PlutoVamp/pluto-launcher/releases/latest"><b>Download</b></a> ·
  <a href="#install">Install</a> ·
  <a href="#what-makes-it-different">What makes it different</a> ·
  <a href="#if-something-goes-wrong">Troubleshooting</a>
</p>

Pluto Launcher runs the Xbox Series build of a title on a Linux PC: the console
executable's own machine code on your CPU, with the console layer, the Windows
boundary and the graphics API translated underneath it. One person, one card
(an RTX 5070 with 12 GB), and every number published with the log it was read
from.

| | |
|---|---|
| Status | Public alpha: plays from the first cutscene to free play; a 20–25 fps preview, not a 30 fps build |
| Profiles | five, from the Series S default to 4K — see [Profiles](#profiles); each takes DLSS, 2×–4× frame generation, HDR10, the ray-tracing build and High Textures |
| Card | NVIDIA 12 GB class (RTX 5070 reference), 32 GB RAM |
| Licence | GPL-3.0-or-later |

> **No original title files are in this repository**, nor any NVIDIA or Microsoft files.
> You supply your own copy of the title and Microsoft's `d3dcompiler_47.dll`.

## What makes it different

**The shaders are translated once, not at runtime.** The title's console shader
programs are rewritten ahead of time into PC shader code and cached one by one:
the opening set takes about four minutes on the first launch, and every launch
after that reuses it. Nothing compiles in the middle of a fight. A warm canary
checks the driver's cache on each start and says so when it is cold, so the
rebuild happens up front instead of as a stutter you cannot explain.

**Its ray tracing runs on your RT cores.** The console's ray-tracing programs
have no PC equivalent, so the translator rewrites them — 13 compute shaders, at
0 MB of extra VRAM — into DXR 1.1 inline ray queries. That is hardware ray
tracing on the title's own content: **27.5 fps / 35.2 ms median in a 150 s arm
with 0 faults**, real reflections and shadows on screen. Opt-in, off by default.

**Frame generation and HDR10 work.** DLSS 2×–4× frame generation takes a 17–18
fps base to **47–50 shown fps**, and the output is HDR10 on a Wayland session.
The frame-rate display is drawn by the runtime itself, with the base rate and
the multiplier beside it — no overlay program is loaded.

**The memory numbers are honest.** 17–18 GB working set on the default profile,
26–27 GB with High Textures. When a run ends badly, the launcher names what
happened instead of saying "an error occurred".

## Status

**Playable from the first cutscene to free play, not yet release-ready.** The
story, its cutscenes and free play have all been played through on this build.
What is left is frame time: it holds the 20–25 fps band at the Series S
profile, and the densest downtown blocks are the one place it dips visibly.

If a launch does go wrong, [If something goes wrong](#if-something-goes-wrong)
names what happened and what to change.

## What it does

- **A launcher, not a script.** A GTK4 window with Play, Logs, resolution,
  upscaler, frame generation, HDR and presets; everything is also available as
  switches under `./play.sh`.
- **One measured PC.** One card, one driver, one profile. Numbers are published
  with the run they came from, including the bad ones.
- **Diagnosis, not a stack trace.** When a run dies, the launcher says which
  driver fault it was and which switch is worth changing first.

**"Native" here means the CPU side is native and the graphics side is
translated.** There is no emulator and no recompiled port: the console's
machine code runs as host code, while D3D12 and the title's shaders go through
vkd3d-proton on Vulkan.

## Profiles

The resolution preset decides the console profile and the memory the launch is
sized for; the quality menu sizes everything else (and on a 12 GB card it picks
*high* by itself). Every profile takes the same switches: DLSS or the title's
own scaler, 2×–4× frame generation, HDR10, ray tracing and High Textures.

| Preset | What it is | Good for |
|---|---|---|
| **720 → 1080** (default) | Series S. The smallest memory and the safest frame time: 20–25 fps. | First runs, and any card that is not a 12 GB one |
| **1080** | The same Series S memory, with the title's own FidelityFX scaling to 1080 | A sharper picture at the default cost |
| **1080 → 1440** | Series X. DLSS scales 1080 to 1440; the profile the ray-tracing arm was measured on: **27.5 fps / 35.2 ms**, about 50 shown with 3× frame generation | The card this project is tuned for |
| **1440** | Series X at native 1440 | The sharpest picture that still holds |
| **4K** | Offered, and does not hold on a 12 GB card (1–3 fps once memory fills) | A 16 GB card, one day |

## Who it is for

For someone with an NVIDIA 12 GB card on Linux, 32 GB of RAM, a Wayland
session and their own copy of the title — who wants to see the console build
run on a PC today and can live with an alpha. It is **not** for a 16 GB
machine (it swaps), an AMD card (untested), or anyone expecting 60 fps.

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

---

**If this is the project you were hoping someone would build, a ⭐ helps more
than you would think** — it is one person's work, and stars are how the next
person with a 12 GB card finds it. Bug reports and card reports go to
[Issues](https://github.com/PlutoVamp/pluto-launcher/issues): GPU, driver,
distro, profile, and the output of `./play.sh --doctor`.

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
