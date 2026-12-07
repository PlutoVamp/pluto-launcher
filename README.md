<p align="center"><img src="github-banner.jpg" alt="Pluto Launcher" width="100%"></p>

<h1 align="center">Pluto Launcher</h1>

<p align="center">
  <b>Play an Xbox Series title you own on Linux, on an NVIDIA card.</b><br>
  <a href="https://github.com/PlutoVamp/pluto-launcher/releases/latest">Download</a> ·
  <a href="#install">Install</a> ·
  <a href="https://plutovamp.github.io/pluto-launcher/">Project site</a> ·
  <a href="#if-something-goes-wrong">Troubleshooting</a>
</p>

Pluto Launcher runs the game's own code on the PC's CPU, through Proton and an
open-source compatibility layer, and tunes it for one card: an NVIDIA RTX 5070
with 12 GB. It is an early public alpha, made by one person in their spare
time. Every source it builds on is credited in [CREDITS.md](CREDITS.md), and
every number it publishes comes with the log it was read from.

| | |
|---|---|
| Status | Public alpha; a 20–25 fps preview, not a 30 fps build |
| Profile | 720 render / 1080 output, Series S, RT/DLSS/frame generation off |
| Card | NVIDIA 12 GB class (RTX 5070 reference), 32 GB RAM |
| Licence | GPL-3.0 |

> **No game files are in this repository**, nor any NVIDIA or Microsoft files.
> You supply your own copy of the game and Microsoft's `d3dcompiler_47.dll`.
> [What is claimed, and what enforces it](#clean-room-and-no-game-files)

## Status

**Playable, not release-ready.** The story, its cutscenes and free play have
been played through on this build. The densest downtown blocks still have
limited stutter, and the frame time sits in the 20–25 fps band at the Series S
profile. Launch reliability is the biggest open issue: on some boots the
NVIDIA driver faults at startup, and in three default runs on the supported
card two ran the card out of memory. Start a session on a fresh boot, and read
[Before you judge it](#if-something-goes-wrong).

## What it does

- **Runs the game, not an emulation of it.** The title's x86-64 code executes
  directly on your CPU. The Xbox layer, the Windows boundary and the graphics
  API are translated underneath it. [What "native" means here](#what-does-native-mean-here).
- **The console profile, tuned for one PC.** 720 render / 1080 output, Series S
  settings, the title's own FSR, ray tracing and frame generation off.
- **A launcher, not a script.** A GTK4 window with Play, Logs, resolution and
  upscaler choices, an experimental ray-tracing toggle and presets; the same
  things are available as switches under `./play.sh`.
- **Shaders translated once and cached.** The console's precompiled shaders go
  through our translator, and every pipeline made is kept on disk. The first
  launch compiles the opening set (about four minutes); later launches reuse it
  and the game makes only what you touch.
- **One measured PC.** One card, one driver, one profile. Numbers are published
  with the run they came from, including the ones that are bad.

## What does "native" mean here?

**It does not mean "no translation layer."** The console and this PC are both
x86-64, so the game's machine code runs directly on the CPU: there is no
emulator, no virtual machine and no recompiled port. What is translated is the
console around that code: Xbox's D3D12Xbox and OS calls are answered by the
Pluto layer, Windows by Proton, and D3D12 plus the title's shaders by
vkd3d-proton on Vulkan.

So the CPU side is native and the graphics side is translated. It is not a
source port, and it is not a Linux binary. When this project says "native", it
means the game's own code is running as host code, not being emulated.

## Built from the bottom up

Most compatibility work starts with Xbox Series X: the fastest profile, the one
that looks best in a first demo, and then scales down. **We did the opposite.**
The first target is the Series S profile at 720 render / 1080 output, the
smallest memory and weakest GPU profile, and the work moves upward from there.

Starting at the small profile exposes the memory floor and the frame-time cost
on a 12 GB card. A Series X-first build can hide both until it meets a card
that cannot hold them. This alpha is that small profile on purpose; it is a
20–25 fps preview, not a 4K or 30 fps claim.

## How this differs from other layers

- **Our own shader translator.** The console ships its shaders precompiled for
  its GPU. We translate them ourselves (DXC and SPIRV-Cross under the shader
  gate) and keep the translated pipelines in a disk cache, so the work is paid
  once, not every launch. Some other layers ship per-effect replacement
  shaders instead; we keep one generic path and cache it.
- **One title, one card, measured.** The project is built around an RTX 5070
  and 12 GB; every change is measured on this PC, and the alpha is the Series S
  profile rather than a best-case demo.
- **RT is a generic path, not a set of replacements.** Ray tracing is an opt-in
  track: the design builds the structures on the host and emits the ray queries
  generically, rather than shipping per-scene replacement shaders. It is not
  ready and it is not part of the alpha.
- **The clean room is real.** No game files, no shader dumps, no decompiled
  code. The runtime is GPL-3 upstream plus our patches; the game is read from
  your copy at run time.

## Story, cutscenes and stutter

A full story pass, including the cutscenes, has been played on this build.
Free play and the story are the normal case. The densest downtown blocks still
have limited stutter: traffic and effects there are the remaining frame-time
work, not a crash. The known visual reports (a cutscene drop, a black floor in
one gunfight, flashing windows) are listed with their status under
[troubleshooting](#if-something-goes-wrong); none are confirmed as blockers yet.

## What this is, and what it is not

**This is** a launcher and a compatibility layer for one Xbox Series title, on
one class of Linux PC, with its source and patches under GPL-3.0.

**This is not** an emulator, a source port, a game or asset download, or a
finished product. It is not ready for AMD, 10 GB cards or 4K, and it does not
promise 30 fps, working ray tracing or every visual effect the console had.

## What you need

| | |
|---|---|
| Linux | CachyOS (Arch) is the tested system; kernel 7.3 or newer |
| Graphics | NVIDIA card of the 12 GB class; RTX 5070 is the reference; driver 620.85.02 exactly |
| Memory | 32 GB of RAM; 16 GB is not viable, 24 GB is untested |
| Proton | Proton Experimental, installed through Steam |
| Microsoft DLL | `d3dcompiler_47.dll` version 10 or newer; often already in a game folder or Proton prefix, and `setup.sh` finds it |
| Game | your own copy; nothing is bundled |

Steam is only where Proton comes from. The game is not added to Steam, Steam
does not need to run, and nothing signs in to it.

## Install

### From the release bundle (no Rust build)

```sh
tar -xzf pluto-launcher-*.tar.gz
cd pluto-launcher-*
./setup.sh
./play.sh
```

The bundle carries the prebuilt game layer. `setup.sh` finds the game, Proton
and the Microsoft DLL, and offers to compile the opening shaders (about four
minutes).

### From source

```sh
git clone https://github.com/PlutoVamp/pluto-launcher.git
cd pluto-launcher
./setup.sh
```

`setup.sh` walks through eight steps and asks only what it cannot find itself:
build tools, Proton Experimental, the faster Proton copy (10–20 minutes),
pinned vkd3d-proton, the Microsoft DLL, the game, the game layer and the Linux
side (ntsync, memory-map limit, swap, OOM handler, resizable BAR, NVIDIA
modesetting, CPU profile). `./setup.sh --check` only reports.

Then start **Pluto Launcher** from the app menu, or run `./play.sh`.

## Supported today

| | |
|---|---|
| Profile | 720 render / 1080 output, Series S, RT/DLSS/frame generation off; 20–25 fps |
| 4K | refused on a 12 GB card; it runs for seconds and collapses once memory fills |
| AMD | experimental, opted in with `PLUTO_EXPERIMENTAL_AMD=1`; never run on an AMD card |
| 10 GB cards | not supported or measured |
| Ray tracing | experimental, not verified; it is slower and can hang the driver (Xid 109) |
| HDR | not supported in this build |
| Launch | start on a fresh boot; startup driver faults are the biggest open issue |

## How it runs

```
  the title's own x86-64 code
        │  Xbox OS and D3D12Xbox calls
  Pluto layer (foxhound + our patches)        ← native CPU execution
        │  Win32 and D3D12
  Proton / Wine                                ← the Windows boundary
        │  D3D12 and the title's shaders
  vkd3d-proton + our shader translator
        │  Vulkan
  NVIDIA driver and GPU                        ← translated graphics
```

The runtime is GPL-3.0 open source, built from the credited upstream projects
plus our patches; its source ships with every binary. Nothing from the game is
in this repository.

## Everyday use

| To... | Run |
|---|---|
| play | **Pluto Launcher** in the app menu, or `./play.sh` |
| play with the MangoHud overlay | `./play.sh --hud` (`PLUTO_HUD=1` always) |
| precompile known pipelines ahead of time | `./play.sh --warm`; add `PLUTO_PRELOAD=1` to do the opening set before every Play |
| end a game left running | `./play.sh --stop` |
| check the runtime, caches and your hardware (read-only) | `./play.sh --doctor` |
| add Pluto Launcher to Steam (Big Picture and Deck game mode) | `./play.sh --steam-shortcut` (`--remove` takes it out) |
| rebuild the faster Proton after Steam updates Proton Experimental, and update this repository | `./update.sh` |
| check that everything is still in place | `./setup.sh --check` |

Closing the window or pressing Ctrl-C ends the game, and only Pluto
Launcher's own Wine programs. A second start while the game runs is refused.
More switches, and what `play.sh` does around the game, are under
[For developers and testers](#for-developers-and-testers).

`./play.sh --steam-shortcut` adds **Pluto Launcher** to every Steam account on
the PC as a non-Steam game running this checkout's `play.sh` (which opens the
launcher; Play starts the game), so it can be started from Steam, Big Picture
and Steam Deck's game mode. Steam must be closed: the script refuses while it
is running, copies `shortcuts.vdf` to `shortcuts.vdf.pluto-bak-<time>` first,
and replaces the file atomically. Running it again updates the same entry
instead of adding another. It prints the shortcut's grid id, which names the
artwork in Steam's `grid` folder. `--dry-run` shows the change without writing,
`--user <id>` limits it to one Steam account, and `--remove` deletes only the
entry it added.

## What is new, and opt-in

Everything here is **off unless you ask**. The default stays the measured
720 render / 1080 output profile.

### Resolution and upscaler presets

Two switches, set in front of `./play.sh` (or in the launcher window's
Resolution and Upscaler lists):

| Switch | Values |
|---|---|
| `PLUTO_RES` | `720-1080` (default), `1080`, `1080-1440`, `1440`, `4k` |
| `PLUTO_UPSCALER` | `title` (default, the game's own FidelityFX path), `dlss-<mode>`, `fsr-<mode>` |

`<mode>` is one of `dlaa`, `quality`, `balanced`, `performance`,
`ultraperformance`. For example `PLUTO_RES=4k PLUTO_UPSCALER=dlss-quality ./play.sh`.

- **DLSS** is NVIDIA only. `setup.sh` fetches NVIDIA's Streamline files under
  NVIDIA's licence; none of them are in this repository. DLSS frame
  generation is `PLUTO_FRAMEGEN=1` with DLSS, and its number is "shown FPS",
  not the game's frame time.
- **`fsr-<mode>`** uses the game's own FidelityFX path and works on any card.
- **No frame rate is published for these presets yet.** They are tested
  offline (`scripts/test-presets.sh`); the first measurements are still to be
  run, and a number appears on the
  [project site](#project-site) only after its own run.

### HDR (experimental, source builds)

`PLUTO_HDR=1 ./play.sh` presents HDR10 on a monitor with HDR on in KDE, through
Wine's Wayland driver. It needs a source checkout (the HDR build compiles on
first use) and a Proton with `winewayland.drv` — **GE-Proton11-14** is tested;
set `PROTON=~/.local/share/Steam/compatibilitytools.d/GE-Proton11-14-x86_64`.
`PLUTO_HDR=sdr-wayland` is the A/B control (same stack, SDR). The prebuilt
release bundle does not carry the HDR build, and the colour and latency cost is
not measured yet, so it is not part of the alpha.

### Panels wider or taller than 16:9

On a 21:9, 16:10 or 4:3 panel, fullscreen fills the monitor and stretches the
16:9 picture. Choose **borderless (keeps aspect)** in the launcher's Display
list, or run `PLUTO_DISPLAY=borderless ./play.sh`: the picture keeps its aspect
at its own size, centred, and lets the desktop show around it. The picture is
still the console size (1920x1080 by default, 2560x1440 with the Series X
opt-in); this is not a wider 3D view.

### Experimental AMD

AMD cards are refused unless you ask: `PLUTO_EXPERIMENTAL_AMD=1 ./play.sh`.
That handles an AMD card's memory, its fault messages and Mesa's shader cache,
and skips the NVIDIA-only pieces. **It has never been run on an AMD card**:
the settings are NVIDIA's and nothing is measured. If you try it, a log from
your run is what turns "experimental" into a claim. An AMD card under 2 GB
(a Ryzen's integrated graphics) is never taken for the game's card.

### Ray tracing

Off, and not part of the default. Rain, puddle and floor reflections and some
glass are left out because of it. Making it work on this card is an opt-in
track (the RT track), never part of a frame-time claim.

## If something goes wrong

1. Run `./play.sh --doctor`. It is read-only and says what to try first,
   including on a card under 10 GB, RAM plus swap under 40 GB, or a spinning
   disk under the game or its caches.
2. Read the **Logs** tab, or `play.log` under
   `${XDG_STATE_HOME:-~/.local/state}/pluto-launcher`.
3. If the screen freezes, `play.sh` captures a stall report there and offers
   an **End the game** button. If the card ever hangs
   (`journalctl -k` shows `NVRM: Xid`), see the notes at the top of `play.sh`.
4. Reporting a bug: include the `./play.sh --doctor` output, the run log
   (`play.raw.log` in the same folder), and the exact command you used.

Known problems today, in short: black or smeared wall textures, frosted glass
over a face in places, models and textures loading late when the card's memory
is full, trees flashing in the biggest scenes, and slowdowns to 2-4 fps when
RAM runs out. A free-play run also reported skin tone, green-textured arms,
glasses flashing and bright windows; those reports are not yet triaged. The
list with causes and numbers is under
[For developers and testers](#for-developers-and-testers).

## Clean room and no game files

**What this covers:** how the project handles the game, and the code we write
to change its behaviour. The runtime is GPL-3.0 open source, built from credited
upstream code plus our patches (see [CREDITS.md](CREDITS.md)). Each claim says
what enforces it.

**1. Original game material is never stored in this repository.** The asset
policy ([docs/asset-policy.md](docs/asset-policy.md)) bars the game's files and
assets (models, textures, shaders, audio, video, archives), its executable or
any part of it, and dumps or verbatim copies: converted assets, shader dumps,
extracted tables, screenshots, pasted SDK text. The game is read from the folder
you point `setup.sh` at, and you must own it; generated lifts, caches and saves
stay on your machine and are never shared.

- **Enforced by** a pre-commit hook (kept in the maintainer checkout) that
  rejects staged files by type (an allowlist), by size (512 KB), by binary
  signature (executables, DDS, RIFF, zip and similar), by NUL bytes and by
  long hex or base64 runs. It is switched on in the maintainer's checkout
  through `core.hooksPath`; a fresh clone does not turn it on by itself.
- **Kept by policy and review, not by a tool:** the hook only reads staged
  files, so the ban on original game material in commit messages, logs,
  prompts and reports rests on the written policy.
- **What the policy does allow**, so that the claim is no larger than the
  truth: our own code written from observed behaviour (never the game's
  decompiled code, which stays on your machine), plus build identity hashes, short
  byte-pattern signatures that locate a function, per-build offsets of functions
  a patch hooks (under names we chose), and small interoperability constants.
  One exception is named in the policy: the BCPack constant tables that
  upstream ships, which cannot be derived.

**2. Behaviour is described in words first.** Our hooks are written against
a description of what the title does, never against copied title code.
[docs/behaviour-map.md](docs/behaviour-map.md) keeps function names,
addresses, bytes and call graphs out, and
[docs/hook-provenance.md](docs/hook-provenance.md) is the checklist a hook
passes: a name we chose, a test that can fail, nothing copied from a
binary-annotation project. **Kept by review**, not by a tool.

**3. GPL-3.0, and what that means.** The runtime is built by applying this
repository's patches to GPL-3.0 sources (foxhound, upstream), so the patched
tree and every binary built from it are derivative works and stay GPL-3.0.
Those projects are credited in [CREDITS.md](CREDITS.md).

## How this is made

This is a solo project made by a fan. It is not affiliated with any game
publisher, or with NVIDIA or Microsoft, and every copy of the game is the
player's own.

A lot of the work here is done with AI agents: Claude, OpenCode and NVIDIA's
free NIM endpoints, local models, and college student discounts when I can,
plus careful prompting and stretching tokens as far as they go. I
research the prompts, tools, swarms and agent setups other people publish, then
test them on this one PC. What I do not do is hand an agent "make no mistakes"
and ship whatever comes back. Every change is measured here, and the record of what passed and what did not
stays in the development tree.

It has made me a lot more interested in game development and in actually
reading and learning how this layer works. Fixes are coming. This stays a solo
project on purpose. One person's quality bar, one tone, no meme names, and none
of the drama that projects leaning heavily on AI attract. It is my side hobby
and I want it taken seriously as one.

Enjoy. :)

## Credits

Pluto Launcher is built from other people's work. The main sources:

- [Marvisak/VIctory](https://github.com/Marvisak/VIctory): the original open-source project; our first tests ran on it, and the runtime lineage we build on (through foxhound) starts there.
- [BrayanOfficiel/VIctory-linux](https://github.com/BrayanOfficiel/VIctory-linux): where this repository started (its first Proton scripts and the faster Wine server).
- [readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound): the build the game runs on.
- [ValveSoftware/Proton](https://github.com/ValveSoftware/Proton) and [wine](https://github.com/ValveSoftware/wine), [HansKristian-Work/vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton) and [doitsujin/dxvk](https://github.com/doitsujin/dxvk).

[CREDITS.md](CREDITS.md) lists every project, which patch came from where,
and the commit each build is pinned at. The full table is also under
[For developers and testers](#for-developers-and-testers).

## Licence

GPL-3.0-or-later, as upstream and every project used: see [LICENSE](LICENSE).

That is not a preference. The launcher is built by applying our patches to
GPL-3.0 sources (foxhound, upstream), so the patched tree and every binary built
from it are derivative works and stay GPL-3.0; the patches are GPL-3.0 for the
same reason. Contributions are accepted under the same licence (inbound =
outbound). A permissively licensed component would have to be a separate,
clean-room project with no GPL code or patches, not a relabel of this one.

## Support the project

Pluto Launcher is free and stays GPL-3.0. If it gets you into the game, the tip
jar is on the [project site](https://plutovamp.github.io/pluto-launcher/) — one
link, no account needed. Nothing in the launcher is gated behind it.

## Project site

`site/` builds a static page set (overview, capabilities, architecture and the
public experiment ledger) with `python3 site/build.py --base /pluto-launcher`.
Every number on it comes from a data file or a bench record, never from typed
text. The capabilities page says, for each feature, how to turn it on and what
test backs it.

---

## For developers and testers

Everything below is detail. It is kept here, not deleted, so nothing is lost.

<details>
<summary><b>At a glance</b>: build, profile, speed, picture, stack</summary>

| | |
|---|---|
| **Build** | default NVIDIA build: [readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound) `b90bb90` + 18 patches (`01`–`18`; `opt-in/` patches are separate and not applied by default), in a window (the base has no full screen; `scripts/fullscreen.sh` full-screens it in benches) |
| **Profile** | Series S: renders 1280x720, presents **1920x1080** (the title's own FSR), 30 fps pacing; VRAM-scaled defaults (`PLUTO_PORT_CONSTANTS=1` and 2048 MB target reserve on >=10 GB VRAM, `0` and 1024 MB under 10 GB) |
| **Speed** | ~24–27 fps on the 300 s `BENCH_TIER=cpu` bench with `PLUTO_TEXTURE_MAX=1024`, 12 GB RTX 5070 (2026-12-01 A/B control arms, `v082old`: 24.6–26.8 fps median, p10 21–23); older porch bench 18–20 fps |
| **Picture** | heat-haze/in-scattering pass on (`731a39171b568298`), tuned light stand-ins (`AMBIENT=0.8`, `AMBIENT_SPECULAR=0.25`, `AMBIENT_SPECULAR_ALPHA=0`, `AMBIENT_SHADE=1.3,1.0`, `AMBIENT_AIR=1.5`) |
| **Tested on** | CachyOS (kernel 7.3), Ryzen 7 9800X3D, 32 GB RAM (31.1 GB reported), RTX 5070 12 GB (driver 620.85.02, open module, resizable BAR on; the earliest rows in the notes are 620.70.06) |
| **Stack** | Proton Experimental 11 with the view-tree Wine server, pinned vkd3d-proton `71cae091` (SHA-256 checked), ntsync, isolated per-game NVIDIA shader cache |
| **Limit now** | **CPU-bound**: `preparing` 23.3 ms and `copy-back` 10.6 ms against 2.3 ms on the GPU (fresh 1800 s soak, [alpha package](docs/reviews/2026-12-04-alpha-package.md)); whole-card VRAM peaks at 94 %. 20–25 fps, not 30 |

</details>

<details>
<summary><b>More switches and commands</b></summary>

| To... | Run |
|---|---|
| rebuild with the pinned vkd3d-proton again, or fetch the newest unchecked | `./update.sh --vkd3d`, `VKD3D_PROTON_COMMIT=master ./update.sh` |
| play and log RAM, swap and VRAM (for crashes and slowdowns) | `bench/long-run.sh` |
| measure one setting (about 4 minutes, hands off) | `bench/bench.sh <name> [VAR=value ...]` |
| measure every optional setting, one by one | `bench/ab.sh` |
| try Protonida (Linux-first NVIDIA build; its ray tracing does not work on this card yet) | `PLUTO_BUILD=protonida ./play.sh` |
| ... with its ray tracing on | `PLUTO_BUILD=protonida PLUTO_PROTONIDA_RT=1 ./play.sh` |
| try the Series X profile | `PLUTO_NVIDIA_RES=1080to1440 ./play.sh` (the older spelling of `PLUTO_RES=1080-1440`) |
| present the 1080 picture at the screen's size | press full screen (or `scripts/fullscreen.sh`): on a 1080 display it is already 1:1; on a 1440/4K panel the compositor scales 1080 up |
| turn the room air/fog stand-in off (default `1.5`) | `PLUTO_AMBIENT_AIR=0 ./play.sh` |
| opt in to patch 36 (first-use-sparing pipeline waits) | `PLUTO_PIPELINE_WAIT_ONCE=1 PLUTO_PIPELINE_WAIT_BACKLOG=64 ./play.sh` |
| keep the CPU's current power profile | `PLUTO_NO_PERFORMANCE=1 ./play.sh` |
| see what a launch resolves to (presets included) without touching the card | `PLUTO_SHOW_SETTINGS=1` in front of `run.sh`: it prints the settings and exits |

Your paths are in `~/.config/pluto-launcher/config` (written by `setup.sh`).
Runtime logs and stall captures live in
`${XDG_STATE_HOME:-~/.local/state}/pluto-launcher` (`PLUTO_STATE_DIR` to
move): `play.log`, `play.prev.log`, `warm.log`, and `stalls/`.
[bench/README.md](bench/README.md) explains the benchmarks.

</details>

<details>
<summary><b>What <code>play.sh</code> does around the game</b></summary>

- **One game at a time.** A second start while the game runs (or while a
  game left behind is still running) is refused, so RAM isn't needed twice.
- **Isolated NVIDIA shader cache, warm canary, and an optional warm.** `run.sh`
  points the driver at a dedicated per-game cache folder
  (`${XDG_CACHE_HOME:-~/.cache}/pluto-launcher/nvidia`, override with
  `PLUTO_NV_CACHE` or `__GL_SHADER_DISK_CACHE_PATH`), capped at 10 GB with
  cleanup skipped so desktop apps and other games do not evict compiled
  pipelines. `proton-run.sh` exports the active Proton and vkd3d-proton
  versions into the warm fingerprint (`40-warm-canary-fingerprint.patch`), and
  each warm probes up to 20 "done" pipelines (`PLUTO_WARM_CANARY`) to detect
  driver cache wipes directly.
- **Play starts the game; preparing shaders is a choice.** A normal Play does
  not block on shader preparation: the game compiles a pipeline the first time
  it needs it, which can hitch. `./play.sh --warm` prepares pipelines ahead of
  time and keeps what was built for next time (`warm.log` under
  `${XDG_STATE_HOME:-~/.local/state}/pluto-launcher`). `--warm` makes the
  **opening set** the game starts with (about 5,400 pipelines, ~4 minutes on a
  cold cache, seconds once cached); `--warm all` makes the whole catalogue
  (about 92,000, ~30 minutes) and is rarely needed. `PLUTO_PRELOAD=1` does the
  opening set before Play, and `PLUTO_PRELOAD_SPLIT=1` adds the rest after the
  game exits; both are opt-in because a cold cache can hold Play for minutes.
  Nothing is ever made twice: a finished set is reused on every later launch. A new, wiped, or upgraded cache is said so, not hidden behind a
  longer progress bar.
- **Closing its window or pressing Ctrl-C ends the game**, and only Pluto
  Launcher's own Wine programs: Steam games such as Deadlock run apart.
- **Relative RAM and VRAM warnings.** Warns when free RAM is below 5/8 of
  total RAM (clamped to 4–20 GB, override with `PLUTO_MIN_FREE_GB`), or when
  card memory already in use exceeds 20 % of total VRAM (floor 1536 MB,
  override with `PLUTO_MAX_CARD_USED_MB`), listing graphics and compute
  programs holding over 150 MB of VRAM. If memory does run out, the kernel
  ends the game first instead of your desktop (`PLUTO_OOM_SCORE=0` turns that
  off).
- **The CPU's performance profile while playing** (CachyOS's
  `game-performance`), and the screen kept awake; back to normal afterwards.
- **Out-of-process stall watcher.** Once in the world, if no frame report
  arrives for `PLUTO_STALL_S` seconds (default `60`, `0` off), `play.sh`
  captures GPU utilization, per-thread CPU/state/wchan, Linux stacks
  (`eu-stack`/`gdb`, when `kernel.yama.ptrace_scope` allows), and a Windows
  minidump (`winedbg --minidump`) into
  `${XDG_STATE_HOME:-~/.local/state}/pluto-launcher/stalls/stall-<timestamp>.{txt,dmp}`,
  and notifies the desktop with an **End the game** button without killing it
  unasked.
- **Game-scoped NVIDIA driver error reporting.** Only `NVRM: Xid` entries
  belonging to the game's PID tree (or card-wide faults) alert and end a hung
  game after 20 s; another game's Xid is ignored. `NV_ERR_NO_MEMORY` is also
  reported during and after a session.

</details>

<details>
<summary><b>Measured results</b> (older benches, with builds and settings)</summary>

150 s in the world, medians (`bench/bench.sh`, 2026-11-27/28; the first row is a 300 s run from 2026-12-01):

| Build and setting | fps | GPU ms | Notes |
|---|---|---|---|
| **`v082old` control, `BENCH_TIER=cpu`, 300 s** | **26.8** (`24.6–26.8`) | - | newest control (2026-12-01, boot-clean pair, `PLUTO_TEXTURE_MAX=1024`, `TEXTURES_IN_PC=0`): p10 22.9, frame p50 35.2 ms, hitches >50 ms 703. Rejected on the same bench: `PLUTO_WINDOWS_BAR_MB=768` (24.0 fps, hitches 1768); the default stays 0 |
| **NVIDIA b90 foxhound `9f8838b` + patches `01`–`40`, Series S, fullscreen porch** | **19.3** (`17.7–19.6`) | 1.4 | historical baseline on the old `9f8838b` base (2026-11-28, 3-pair A/B porch bench, 12 GB card, CPU-bound; patches `29`–`35`, `37`–`38` + `WAIT_RESIDENT=0`, `STORE_BESIDE=1`, `COPY_BESIDE=1` on by default; patch `36` opt-in; fixed patch 29 cut flight waits `12.9 -> 1.4 ms` and lifted worst 5 s fps `+2.1–2.5`) |
| NVIDIA b90 foxhound `9f8838b`, Series S, window (parking lot walk) | 25.5–26.0 | 2–12 | earlier parking-lot walk round (2026-11-27) with `PLUTO_PORT_CONSTANTS=1` (21.0–22.9 without); different scene and windowed, not directly comparable to the fullscreen porch bench |
| NVIDIA b90 foxhound `9f8838b`, Series S, window (parking lot, initial A/B) | 22.4–22.9 | 6 | initial A/B against `959dcaf` (22.9–23.0). NVIDIA's shader cache grew 15–94 MB a start instead of 108–179 (static samplers in one order), fewer textures waiting |
| NVIDIA b90 `959dcaf`, Series S, full screen | 22.1–23.1 | 5–7 | the base before (no longer built), with patch 17 (title watchdog off), raw view clamp off (on: 19.0 fps, ~1,220 draws dropped a frame; off: 23.1 fps, 267), ambient specular 0.5 |
| NVIDIA b90 `c437b05`, Series S | 23.5 (25.3 once) | 5.5 | the build before; CPU-bound: ~27 ms preparing a frame |
| NVIDIA b90 `1010e02`, Series S | 18.4 | 10 | before that update; the best picture then |
| NVIDIA b90, Series S, fog stand-in on (before haze pass) | 18.7 | 12 | a brown fog over rooms before `731a39171b568298` was re-enabled |
| NVIDIA b90, Series X, scene at 1080p | 6.5 | 82 | the GPU can't keep up |
| protonida, `PLUTO_PROTONIDA_RT=1`, after a full `./play.sh --warm` | 2.1 | 423 | scene black (only the HUD drawn), NVIDIA Xid 13 four times; 83,535 pipelines made in 31 min, 0 failures |
| an early test build, Series S at half scale | 16.1 | 28 | since removed; a "clay" look |

Protonida's first runs (`PLUTO_BUILD=protonida`) were not comparable:
with its pipelines still being made (about 1,200 waiting, and under 1,000
draws a frame left out) it drew 1,950 draws a frame instead of 4,470, at 28.0
fps (21.5 with its ray tracing). Its own launcher makes them all ahead first
("Prebake Shaders"). The opt-in switches are compared with `bench/ab.sh`.

The newer, level-camera gate numbers (late median 38.4–44.6 ms, late p95
44–53 ms) and the closed levers are in the gate record kept in the development tree. Every run
of the public ledger is on the project site.

**Release evidence page.** `index.html` shows one release the way a reviewer
wants it: the gates that judged it, frame time, host memory, the runs, and the
known limits, all rendered from `evidence.js` (`schema pluto.evidence/2`) with
no server and nothing fetched; a double-click works. `node test.js` runs the
contract's checks; the page's own numbers are never typed into the code.
Regenerate the data with `bench/evidence-export.py` (`--summary`, `--report`,
`--gates`, `--memory`, `--release`). Contract:
[docs/reviews/2026-12-02-pluto-evidence-contract.md](docs/reviews/2026-12-02-pluto-evidence-contract.md).

</details>

<details>
<summary><b>Known problems</b>, with causes and numbers</summary>

- **A black wall photo and black smears on walls**: textures whose sharp
  levels never arrive. Not fixed yet.
- **Frosted glass drawn over a face** in places.
- **Models and textures loading late**, flying most: the card's memory runs
  full (12 GB card: the driver gives the game a budget of about 9.9 GB,
  textures up to that less 768 MB), and new textures wait. Smaller memory
  windows on the card (`PLUTO_WINDOWS_BAR_MB=768`, default 1,528) took
  the peak from 95-96 % to 93 % at the same frame rate but left 1 GB less
  RAM free; a smaller texture share (`PLUTO_TEXTURE_ROOM_PERCENT=85`)
  changed nothing (2026-11-27).
- **Trees flashing** where the scene is biggest: NVIDIA caps the texture-slot
  heap at 1,000,000 of the 1,245,184 the game asks for, and when the spare
  slots run out a draw is left out. No fix yet (a heap rebalance measured in
  the NVIDIA line pull request 19 is not public).
- **Purple trees and walls** from the light stand-in reading leftover memory
  as light: fixed upstream in the NVIDIA line `826ba15` (our former patch 15
  was dropped). A slight rainbow still shows sometimes on the glass door; the
  cause is not found.
- **Running out of memory ends the run; it does not slow it down.** At 4K the
  frame rate falls to ~2.6 fps (377 ms) once the 7,500 MB texture budget fills
  (F-0090); at a 16 GiB RAM cap both control runs crashed at 59 s. Close other
  programs; `bench/long-run.sh` shows whether memory was the cause.
- **The title's own watchdog** ended the game about 30 s after loading the
  porch save in about half the runs (a write to address 0 after a thread
  stalled for ~30 s). `PLUTO_NO_WATCHDOG=1` did nothing in this build until
  patch 17 (2026-11-27); with it, 22.1 fps and no crash in the benchmark.
- **The card's memory is full**: the game takes it up to the budget the
  driver gives it (peak 95-96 %, 11.7 of 12.2 GB). Another program growing
  after the game starts can push it over; `play.sh` lists programs holding
  over 150 MB of the card before it starts.
- **No ray tracing** in the default build: a stand-in estimates indirect
  light. Its own ray tracing (`PLUTO_BVH_BUILDER=1`) is still broken on this
  base (its structures overwrite each other; the NVIDIA line's
  `docs/fork-ray-tracing.md`). Protonida says its ray tracing works on NVIDIA
  under Linux, but on this card it ran at 2.1 fps with a black scene and four
  Xid 13 errors (2026-11-27): not usable yet. No upstream fork uses the card's
  RT cores; all emulate the console's node test in shaders.
- **Rain, puddle and floor reflections missing**: by design while ray
  tracing is off (about 793 draws a frame in rain are configured ray-tracing
  leave-outs, the RT track).
- **Reported, not yet triaged** (a 2026-12-04 free-play run, claimed, not a
  gate): face and body tone, green-textured arms, glasses flashing, bright
  windows. They are being triaged before any fix.

If the card ever hangs (`journalctl -k` shows `NVRM: Xid`), see the notes at
the top of `play.sh`.

</details>

<details>
<summary><b>One launcher, one stack</b></summary>

**Use Pluto Launcher as this repository ships it — one pinned set.** That means
the pinned base in the table above, this repository's patches, and the scripts
beside them. Do not mix it with another launcher, a Windows-native fork, or a
patch set, DLL or config from a different repository — even one built on the
same upstream.

Every fork pins a different base commit and its own patch stack. A mixed install
is a build nobody measured, so a bug cannot be attributed to a version or
reproduced by anyone else, and two players comparing "the same" release are not
running the same code. The projects in [CREDITS.md](CREDITS.md) are credited
because their work is used or was read; that is not a promise that their files
drop in.

If another launcher suits you better, use it whole. If you report a bug here,
run `./play.sh --doctor` and include its output, the run log (`play.raw.log`
under the state directory), and the exact command you used.

</details>

<details>
<summary><b>What's in this repository</b></summary>

```
setup.sh                    first-time setup, step by step (start here)
play.sh                     starts the game: preload warm, stall/Xid watcher, tested settings
update.sh                   updates Proton, pinned vkd3d-proton and this repository
run.sh                      picks and sets up a build with VRAM-scaled defaults
pluto-launcher.png          the logo, also the app's icon
gui/                        the launcher window
scripts/
  config.sh                 shared config (~/.config/pluto-launcher/config), cache, watcher helpers
  pluto-gui.sh              what the app-menu entries run
  presets.sh                PLUTO_RES and PLUTO_UPSCALER presets
  gpu-vendor.sh             which card the game would use; the experimental AMD side
  base.sh                   fetches a pinned build, patches it, builds it
  bases/pluto-nvidia/       the current patches in b90/ for the default build (README inside)
  bases/protonida/          Protonida's patch (scripted keys for the benchmarks)
  fullscreen.sh             full-screens the game window for benchmarks
  proton-run.sh             runs a build under Proton
  streamline.sh             fetches optional NVIDIA Streamline DLSS files
  vkd3d-proton-master.sh    fetches pinned vkd3d-proton 71cae091 with SHA-256 verification
bench/                      benchmarks: bench.sh, ab.sh, long-run.sh, rt-diag.sh, report.py
docs/
  asset-policy.md           what may never enter the repository
  gpu-profiles.md           NVIDIA and AMD support
  troubleshooting.md        what each fault means
  reviews/                  the alpha sheet and the evidence contract
CREDITS.md                  every project used, and what came from each
```

The upstream runtime itself is not vendored here: the builds that actually run
are fetched by `scripts/base.sh` into `~/.cache/pluto/bases/`.

</details>

<details>
<summary><b>More reading</b></summary>

- [scripts/bases/pluto-nvidia/README.md](scripts/bases/pluto-nvidia/README.md):
  what each patch does.
- [docs/gpu-profiles.md](docs/gpu-profiles.md): NVIDIA and AMD support status.

</details>

<details>
<summary><b>Full credits table</b></summary>

| Project | What comes from it |
|---|---|
| [Marvisak/VIctory](https://github.com/Marvisak/VIctory) | the original project, where our first tests ran and the runtime lineage starts; patch 16 (phone calls, TVs and radios) from its pull request 3332 |
| [BrayanOfficiel/VIctory-linux](https://github.com/BrayanOfficiel/VIctory-linux) | where this repository started: its first Proton scripts, the faster Wine server, the Proton patches |
| [readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound) | the build the game runs on (the default NVIDIA build) |
| [trustno1-coder/VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA) | the base before (no longer built) and its NVIDIA settings |
| [FiveNine/victory-proton](https://github.com/FiveNine/victory-proton) | patch 13: memory reservations Wine can't report; the ray-tracing walk limit (`opt-in/18`, not applied) |
| [kroeeee-eeee/VIctory-Linux-Proton-Wine-7900XT-XTX](https://github.com/kroeeee-eeee/VIctory-Linux-Proton-Wine-7900XT-XTX) | patch 14: uncommitted memory remembered (through FiveNine's) |
| [fxceless/victory-fork](https://github.com/fxceless/victory-fork) | patch 11: a texture held alive while another is copied from it |
| [deynesdev/Protonida](https://github.com/deynesdev/Protonida) | a second build to try (`PLUTO_BUILD=protonida`), the LTO and AVX2 build settings, and guard timings compared in the benchmarks |
| [itzwayago/VIctory-Tux](https://github.com/itzwayago/VIctory-Tux) | the vkd3d-proton settings for NVIDIA's 620 driver compared in the benchmarks |

Patch 17 (the title's watchdog hook) is ported from this repository's former
patch for [avatarmanz/VIctory-7900XTX](https://github.com/avatarmanz/VIctory-7900XTX).

VIctory-NVIDIA itself came from avatarmanz/VIctory-7900XTX,
[Belobug/VIctory-Belobug-AMD](https://github.com/Belobug/VIctory-Belobug-AMD),
[DexNom/VIctory](https://github.com/DexNom/VIctory), CGBJ's cool_fox and readmet3xt-lab's foxhound (both no
longer on GitHub), and the others its README names.

Tried here before and since removed: the previous build,
[corgansm/victory-corgi](https://github.com/corgansm/victory-corgi), with patches from Belobug,
[Kumquat7/VIctory-Fork-exe](https://github.com/Kumquat7/VIctory-Fork-exe) and
[kyouma-vi/rtx-vi](https://github.com/kyouma-vi/rtx-vi).

Tools: [ValveSoftware/Proton](https://github.com/ValveSoftware/Proton) and [ValveSoftware/wine](https://github.com/ValveSoftware/wine),
[HansKristian-Work/vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton), [doitsujin/dxvk](https://github.com/doitsujin/dxvk),
[rust-cross/cargo-xwin](https://github.com/rust-cross/cargo-xwin) and [microsoft/mimalloc](https://github.com/microsoft/mimalloc).

[CREDITS.md](CREDITS.md) has the details: which patch came from where, and the
commit each build is pinned at.

</details>
