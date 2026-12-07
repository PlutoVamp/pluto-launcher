# Pluto Launcher — Public Alpha Release Package

- **Branch:** `nvidia-cachyos`
- **Date:** `2026-12-04`
- **Status:** Draft public alpha package — **G0 passed 8/8 under the pre-registered amended method on boot `105a6716`** (`BENCH_SECS=120`, `WALK=0`, `FRAMETIMES=0`, 20 s cooldown; indices 11–18 consecutive, 30–33 frame reports each, kernel cursor delta 0, save restored). A separate **unscored** `play.sh` run reached the world at 50 s. The earlier boot `51d3cbc5` took Xid 69 + Xid 32 at launch index 147, so a fresh boot before a session remains the advice.
- **Evidence bundle caveat:** `bench/result-g1a-stability-20261204Z.json` carries **`verdict: FAIL`** (its VRAM gate is an 11,004 MB cap against the 11,534 MB peak, and the `no_room` bound fails). G1a here means crash-free only, not that VRAM gate.
- **Scope:** Honest **20–25 fps preview** (720p, Series S profile, RT off, DLSS off, frame generation off) that a stranger can install and judge on measured numbers.

---

## 1. README-Ready `Public alpha` Section

> The block below is ready to copy into `README.md`. All paths are repo-relative or XDG-variable paths managed by `scripts/config.sh`.

### Public alpha

Pluto Launcher is an experimental Linux launcher for running an owned Xbox Series title on NVIDIA hardware through upstream and Proton. This public alpha is a **20–25 fps preview** at **720p (Series S profile)** with **ray tracing off, DLSS off, and frame generation off**.

> **No game files, proprietary assets, or Microsoft/NVIDIA binaries are distributed in this repository.** You supply your own copy of the game and your own `d3dcompiler_47.dll` from a Windows 10 or 11 installation.

#### What it is

- A **GTK4 / Libadwaita desktop launcher** (`scripts/pluto-gui.sh`, `gui/app.py`) over the repo's shell scripts, providing:
  - a game executable picker;
  - a **Series S / Series X** profile selector (Series S 720p is the default; Series X is opt-in and **not measured** on the current alpha soak);
  - a **windowed / fullscreen** toggle;
  - a read-only **benchmark readout** (from `bench/result-*.json` when present);
  - an **in-app shader loader** on the **Play** view and a **Logs** view (the standalone `gui/pages/shaders.py` module exists but is not mounted in the current 2-tab window).
- **Immediate Play by default:** `PLUTO_PRELOAD=0` is the default, so clicking **Play** (or running `./play.sh`) starts the game immediately and compiles pipelines on demand.
- **Opt-in, cancellable shader warming:** You can precompile known pipelines via `PLUTO_PRELOAD=1` or `./play.sh --warm`; the in-app loader appears while a warm runs. A full warm covers roughly **86,000 pipelines** and takes **~30 minutes** the first time and can be stopped at any time. A stopped warm now registers its shard (validated in an unscored test), but **whether the next warm reuses it is not measured**, and a stop may lose the last batch the driver had not flushed.
- **Honest measurement:** A fresh 1800 s soak on reference hardware measured **24.3 fps median** (**41.1 ms** median frame time, **35.0 ms** last-third median, **15.8 fps** p10).

#### What it is not

- **Not a 30 fps build.** The 33.3 ms frame-time target is not met; the layer is CPU-bound (`preparing` 23.3 ms, `copy-back` 10.6 ms, GPU 2.3 ms in the 1800 s soak).
- **Not an RT, DLSS, or frame-generation release.** Ray tracing is off. DLSS (`PLUTO_DLSS` via `scripts/streamline.sh`) is wired as an opt-in switch but has **never been scored** (`not measured`). Frame generation is **not in the alpha**; if enabled in future work it would raise **shown FPS only**, not the game's own frame time.
- **Not for AMD GPUs.** AMD is **UNSUPPORTED** (no AMD backend, patch stack, or test hardware exists in this repo; see `docs/gpu-profiles.md`).
- **Not verified on 10 GB VRAM cards.** 10 GB footprint tests were run only on 12 GB hardware; real 10 GB card behaviour is **not measured**.
- **Not tested on 16 GB RAM.** The soak host's sampler read **20.4 GB** game RSS plus **4–5 GB** swap on a 32 GB machine (sampler CSV, not committed); the measured footprint already exceeds 16 GB, so 16 GB is not viable today but was not run as an arm.
- **Not fault-free across long boot histories.** G0 passed 8/8 on a fresh boot under the amended method, but a single boot taken to launch index 147 took **Xid 32 / Xid 69**. Start a play session on a **fresh boot**.

#### Requirements

| Component | Alpha requirement | Measured reference / status |
|---|---|---|
| **GPU** | NVIDIA 12 GB VRAM class | RTX 5070 (12,227 MB VRAM); other NVIDIA GPUs: **not measured**; 10 GB cards: **not measured** on real hardware; AMD: **UNSUPPORTED** |
| **NVIDIA driver** | `620.70.06` (open kernel module) | Reference driver; other driver versions: **not measured** |
| **System RAM** | **32 GB** (plus swap; `./setup.sh` warns under 16 GB swap) | Sampler on the 32 GB soak host: **20.4 GB** game RSS + **4–5 GB** swap (CSV not committed); **16 GB not tested**, footprint exceeds it |
| **OS & runtime** | Linux desktop session + Steam **Proton Experimental** + pinned **vkd3d-proton `71cae091`** | `./setup.sh` builds the view-tree Proton copy (`scripts/proton-viewtree.sh`) and fetches SHA-256-verified `vkd3d-proton` `71cae091` (`scripts/vkd3d-proton-master.sh`); non-reference distros: **not measured** |
| **Disk / shader cache** | **~8 GB** free for the prepared-shader cache (plus build/Proton cache space) | Isolated per-game NVIDIA cache managed by `run.sh` and `scripts/config.sh` |
| **User-supplied files** | Your owned Xbox Series title + Microsoft `d3dcompiler_47.dll` (v10.0+ from Windows 10/11) | Checked by `./setup.sh` and `./play.sh --doctor`; never stored in this repo |
| **Linux host settings** | `ntsync`, `vm.max_map_count >= 1048576`, resizable BAR, `nvidia-drm.modeset=1`, Vulkan loader + NVIDIA ICD, readable kernel journal, a graphical session | `./setup.sh` step 8 checks the kernel/host items and only **warns** on RAM/swap; `./play.sh --doctor` is the read-only check; the display variables themselves are not checked by either |

#### Install

Clone the repository and run the guided installer:

```sh
git clone https://github.com/PlutoVamp/pluto-launcher.git
cd pluto-launcher
./setup.sh
```

`./setup.sh` checks and sets up eight steps without overwriting steps already complete:

1. Build tools (`git`, `curl`, `python3`, `cargo`, `rustup`, `cargo-xwin`, C toolchain).
2. Steam **Proton Experimental** (Steam is used only as the Proton source; the game is not added to Steam).
3. The view-tree Proton build (`scripts/proton-viewtree.sh`, ~10–20 minutes once per Proton update).
4. Pinned `vkd3d-proton` `71cae091` (`scripts/vkd3d-proton-master.sh`, SHA-256 verified).
5. Your Windows 10/11 `d3dcompiler_47.dll`.
6. The path to your owned game executable.
7. Building the `pluto-nvidia` runtime (`scripts/base.sh`) and installing desktop menu entries (`scripts/install-shortcut.sh`).
8. Linux host checks (`ntsync`, `vm.max_map_count`, RAM/swap, `earlyoom` vs `systemd-oomd`, resizable BAR, `nvidia-drm.modeset`, Vulkan ICD, kernel journal access).

Verify the setup without changing files:

```sh
./setup.sh --check
./play.sh --doctor
```

To update the repository and rebuild the view-tree Proton after a Steam Proton Experimental update:

```sh
./update.sh
./update.sh --vkd3d   # re-fetch pinned vkd3d-proton 71cae091 if needed
```

#### First run

1. **Start from a fresh boot.** High per-boot launch counts have triggered NVIDIA Xid 32 / Xid 69 on this driver line; reboot before your first session and reboot again if any Xid occurs.
2. **Close other GPU- and RAM-heavy apps** (browsers with video, other games, Discord). The **whole card** peaked at 94% under `nvidia-smi dmon`, including desktop processes, and the game process read 20.4 GB RSS + 4–5 GB swap on the 32 GB soak host.
3. **Launch Pluto Launcher** from your app menu (**Pluto Launcher**) or from the repository root:
   ```sh
   ./play.sh
   ```
   Running `./play.sh` with no flags inside a desktop session opens the GTK4/Adw window (`scripts/pluto-gui.sh --play`).
4. **Confirm your game path and profile** on the **Play** page (default: **Series S, 720p, RT off, DLSS off, FG off**).
5. **Choose immediate play or opt-in shader warming:**
   - **Default (`PLUTO_PRELOAD=0`):** Play launches immediately and compiles shaders as encountered (expect compile hitches in new areas).
   - **Opt-in warm:** set `PLUTO_PRELOAD=1` or run `./play.sh --warm`. A full warm processes about **86,000 pipelines** (~30 minutes on the first pass) and can be stopped at any time (preserving completed shards on stop is wired in `run.sh`; post-reboot validation is **not measured**).
6. **Stopping a hung or leftover process:** Use the launcher's stop control or run `./play.sh --stop`. For an optional MangoHud FPS/frame-time overlay (diagnostic only), run `./play.sh --hud`.

#### Where saves and logs live

All repository artifacts stay inside repo-relative folders; user runtime data stays outside the repository in standard XDG paths defined in `scripts/config.sh`.

| Data | Location | Notes |
|---|---|---|
| **Benchmark save snapshots (repo-relative)** | `bench/saves-70pct/`, `bench/saves-day/` | Pinned snapshots used by `bench/bench.sh`; created with `bench/save-snapshot.sh` |
| **Pre-benchmark save backup (repo-relative)** | `bench/saves-before/` | Automatic copy saved by `bench/bench.sh` before restoring a benchmark snapshot |
| **Benchmark & soak logs (repo-relative)** | `bench/bench-<name>.log`, `bench/bench-<name>.log.txt`, `bench/bench-<name>.log.world`, `bench/soak-<name>-console.log`, `bench/result-*.json` | Per-run logs, world frame lines, and GUI benchmark readout inputs |
| **Long-run memory logs (repo-relative)** | `bench/long-mem.txt`, `bench/long-end.txt` | Written by `bench/long-run.sh` |
| **Fault sentinel (repo-relative)** | `bench/REBOOT-REQUIRED` | Written on a driver fault; blocks further benchmark runs until reboot |
| **Live game saves (outside repo)** | `$XDG_DATA_HOME/victory/proton/pfx/drive_c/users/<user>/AppData/Local/pluto/data/<id>/saves/` | Default `$XDG_DATA_HOME` is `~/.local/share`; override prefix with `PREFIX` |
| **Launcher config (outside repo)** | `$XDG_CONFIG_HOME/pluto-launcher/config` | Default `~/.config/pluto-launcher/config`; override with `PLUTO_CONFIG` |
| **Runtime session & warm logs (outside repo)** | `$XDG_STATE_HOME/pluto-launcher/` (`play.log`, `play.raw.log`, `play.prev.log`, `play.prev.raw.log`, `warm.log`, `gui.log`) | Default `~/.local/state/pluto-launcher/`; override with `PLUTO_STATE_DIR` |
| **Stall captures (outside repo)** | `$XDG_STATE_HOME/pluto-launcher/stalls/stall-<timestamp>.{txt,dmp}` | Written by `play.sh`'s out-of-process stall watcher if frames stop for 60 s |
| **Prepared NVIDIA shader cache (outside repo)** | `$XDG_CACHE_HOME/pluto-launcher/nvidia/` | Default `~/.cache/pluto-launcher/nvidia/`; override with `PLUTO_NV_CACHE` or `__GL_SHADER_DISK_CACHE_PATH` |
| **Built runtime bases (outside repo)** | `$XDG_CACHE_HOME/victory/bases/` | Default `~/.cache/pluto/bases/`; rebuilt by `scripts/base.sh` when patches change |

#### Reporting a problem

Do not send vague FPS estimates or upload game files. Include:

1. Output of `./play.sh --doctor` and `python3 scripts/gpu-profile.py` (GPU model, driver version, kernel, Proton version, `vkd3d-proton` commit).
2. Relevant frame lines from `$XDG_STATE_HOME/pluto-launcher/play.raw.log` (or `bench/bench-<name>.log.world`).
3. Any `NVRM: Xid` or `NV_ERR` lines from `dmesg` / `journalctl -k -b`, plus whether the session started on a fresh boot.
4. Your save hash and file count (see **Section 4: How to help**), plus whether the issue is reproducible or observed once.

---

## 2. Release Notes

- **Release:** Public Alpha Candidate (`2026-12-04`, branch `nvidia-cachyos`)
- **Profile:** Xbox Series S, `720p` native, RT off, DLSS off, frame generation off (`20–25 fps` preview)
- **Reference system:** Linux (CachyOS), NVIDIA RTX 5070 (`12,227 MB` VRAM), driver `620.70.06` (open module), `32 GB` RAM, Steam Proton Experimental (`proton-viewtree`), pinned `vkd3d-proton` `71cae091`
- **Gate status at 2026-12-04:**
  - **G1a (1800 s hands-off soak): completed** — `rc 0`, `1800 s`, `0` driver faults on boot `51d3cbc5`; the same boot later faulted (Xid 69+32), so it is reported as crash-free evidence, not as a G1a pass.
  - **G0 (multi-launch fault & startup gate): PASSED 2026-12-05 under the amended method, boot `105a6716`** — 8/8 `bench.sh` cycles (`BENCH_SECS=120`, `WALK=0`, `FRAMETIMES=0`, 20 s cooldown), `boot_launch_index` 11–18 consecutive, 30–33 frame reports each, kernel cursor delta **0**, save restored. A separate unscored `play.sh` run reached the world at 50 s. The earlier boot `51d3cbc5` hit Xid 69 + Xid 32 at launch index 147; fresh boot advised.

### Measured performance (1800 s soak, reference 12 GB NVIDIA PC)

| Metric | Overall (1800 s) | Last third | Notes |
|---|---:|---:|---|
| **Frame time median** | `41.1 ms` | `35.0 ms` | Does not meet 33.3 ms (30 fps) target |
| **Frame time p95** | `68.1 ms` | `51.0 ms` |
| **1 % / 0.1 % low** | **5.8 fps / 3.3 fps** (p99 170.94 ms, p99.9 307.18 ms; 922 frames >100 ms after a 120 s warm-up) | from `bench/soak-g1a-stability-20261204Z-console.log` | Tail latency; CPU-bound |
| **FPS median** | `24.3 fps` | `not measured` | 20–25 fps preview band |
| **FPS p10** | `15.8 fps` | `not measured` | Low-end pacing during soak |
| **1% / 0.1% low FPS** | `not measured` | `not measured` | Not reported in this soak summary |
| **Preparing (CPU)** | `23.3 ms` | `not measured` | Soak **summary line**; the separate detailed preparing line reads **27.9 ms**; primary bottleneck |
| **Copy-back** | `10.6 ms` | `not measured` | Host/card copy-back stage |
| **GPU time** | `2.3 ms` | `not measured` | Card is not the frame-time bottleneck at 720p RT off |

### VRAM, host RAM, and cache footprint

| Resource | Measured figure | Requirement / implication |
|---|---|---|
| **VRAM peak** | `11,534 / 12,227 MB` (`94%`) | Whole-card dmon peak, including desktop processes; 12 GB class required; close other GPU apps before launch |
| **Host RAM (game RSS)** | `20.4 GB`; system swap peak **22,002 MB** | **32 GB RAM required** on the measured footprint; 16 GB was not tested |
| **Host swap** | `4–5 GB` on a 32 GB host | Active swap is required even on 32 GB systems |
| **Prepared shader cache** | `~8 GB` | Keep >= 8 GB free in `$XDG_CACHE_HOME/pluto-launcher/nvidia/` for a full warm (`~86,000` pipelines, `~30 min` first time) |

### What changed

- **GTK4 / Libadwaita launcher UI (`scripts/pluto-gui.sh`, `gui/app.py`):** Ships with the game picker, Series S/X profile switch, windowed/fullscreen toggle, read-only benchmark readout and an in-app shader loader on **Play**, plus a **Logs** view; the other page modules exist but are not mounted in the current 2-tab window. Software rendering (`GSK_RENDERER=cairo`, `LIBGL_ALWAYS_SOFTWARE=1`) is on by default for the launcher window so the UI does not provoke driver faults.
- **Non-blocking Play startup (`play.sh`, `gui/pages/shaders.py`):** Default `PLUTO_PRELOAD=0` launches the game immediately instead of blocking Play on cold shader compilation. Precompilation remains opt-in and cancellable via `PLUTO_PRELOAD=1` or `./play.sh --warm`; the in-app loader appears while it runs.
- **Shaders page module:** `gui/pages/shaders.py` keeps the **Play now / Stop warm** guard (enabled only while a warm runs), but the page is not mounted in the current 2-tab window.
- **Warm shard preservation (`run.sh`):** `run.sh` captures the real status of sharded warms under `set -euo pipefail` and traps `INT`/`TERM` so a stopped warm registers its shard instead of discarding it. **Registration was observed** in an unscored test (`wv1` appeared in the manifest); **reuse by the next warm is not measured** and a stop may lose the last unflushed batch.
- **Tightened launch gate:** Launch-to-gameplay verification now requires reaching the world in **`<= 90 s`** with **`max draws >= 1500`**, rejecting title-menu stalls as passes.
- **Read-only GPU profile detector (`scripts/gpu-profile.py`, `docs/gpu-profiles.md`):** Reports GPU, driver, VRAM, and conservative starting settings; explicitly marks AMD as `UNSUPPORTED`.

### Known issues (summary)

- **Resolved (G0):** 8/8 scored cycles under the amended method on boot `105a6716` (cursor delta 0). A single boot taken to launch index 147 still faulted; start from a fresh boot.
- **Still unmeasured:** reuse of a stopped warm's shard (registration validated; the next warm's reuse is not).
- **Performance / footprint:** CPU-bound at 20–25 fps (`41.1 ms` median); whole-card VRAM peak 94% (`11,534 / 12,227 MB`, dmon) and `20.4 GB` RSS + `4–5 GB` swap on the 32 GB soak host.
- **Visual / stutter reports:** black floor artifact in the gunfight (`blocker if reproduced`), cutscene drop, green mouth pixels, floor reflections, dense-traffic drop and a ~20 fps gunfight — all `CLAIMED`, none reproduced in the controlled soak; a save at each scene is needed.
- **Gameplay / visual reports (`CLAIMED`, not yet reproduced in controlled runs):** Stutter while shooting/firing (no event timestamps), face/body tone mismatch, green-textured arms, glasses flash, missing rain/puddle reflections at RT off, bright windows and beaker reflections, and paint-roller state persistence.

See **Section 3** for full severities and reproduction status.

### Explicit "Not claimed" list

This alpha explicitly does **not** claim any of the following:

- **No 30 fps target or guarantee:** This is a **20–25 fps preview** (`24.3 fps` median, `41.1 ms` median). Do not expect 30 fps pacing.
- **No ray tracing (RT):** RT is off in the alpha profile. RT paths are out of scope for this release (`not measured` for alpha play).
- **No DLSS scoring or support:** `PLUTO_DLSS` is wired in `run.sh` (`scripts/streamline.sh`) but has **never been scored** (`not measured`) and is off by default.
- **No frame generation (FG):** Frame generation is **not in the alpha**. Even when explored later, frame generation raises **shown FPS only** and does not improve the game's underlying frame time.
- **No AMD GPU support:** AMD is **UNSUPPORTED** (no AMD backend, no AMD patch stack, no AMD test rig).
- **No 10 GB VRAM card support:** 10 GB residency fits were tested only on 12 GB hardware; behaviour on an actual 10 GB card is **not measured** and is not advertised.
- **No 16 GB RAM support:** the 32 GB soak host read `20.4 GB` RSS + `4–5 GB` swap; 16 GB was not tested and the measured footprint exceeds it.
- **No Series X / 1440p alpha performance claim:** The Series X profile is selectable as an opt-in override in the GUI/CLI, but its performance on the current alpha build is **not measured**.
- **No long-history fault freedom:** G0 passed 8/8 on a fresh boot under the amended method, but boot `51d3cbc5` faulted at launch index 147 (Xid 69+32); fresh boot before a session.
- **No non-reference GPU, driver, or distro guarantees:** Hardware outside RTX 5070 12 GB / driver `620.70.06` / Linux desktop setup is **not measured**.
- **No online play, anti-cheat, or cloud-save support:** **Not measured** / untested.

---

## 3. Known-Issues List

| ID | Issue | Severity | Status | How to reproduce / evidence needed |
|---|---|---|---|---|
| **KI-01** | **NVIDIA Xid 69 (channel error) + Xid 32 on a long-lived boot** | `major` | Confirmed (bounded) | Observed twice: index 8 on 2026-12-03 and index 147 on 2026-12-04. G0 now passes 8/8 on a fresh boot `105a6716`; the fault returns on a boot with a long launch history. **Cause unknown**; a fresh boot is advice, not a validated fix. |
| **KI-02** | **Stopped-warm shard reuse unmeasured** | `major` | Registration validated; reuse `not measured` | A stopped warm now registers its shard (unscored test), but the next warm still re-checks and may re-make. Repro: stop a warm after 25 s, then run the next warm and check whether the canary reports a hit; launch-to-world itself is covered by the separate unscored `play.sh` run (world at 50 s), not by G0's 120 s idle window. |
| **KI-03** | **CPU-bound frame pacing in 20–25 fps band (below 30 fps)** | `major` | Confirmed | Repro: run default 720p Series S profile (`bench/g1-soak.sh` for 1800 s). Measured `41.1 ms` median (`24.3 fps`), `35.0 ms` last-third, `68.1 ms` p95 (`51.0 ms` last-third), `15.8 fps` p10; `preparing 23.3 ms`, `copy-back 10.6 ms`, `GPU 2.3 ms`. |
| **KI-04** | **Near-ceiling VRAM (`94%`) and high host memory (`20.4 GB` RSS + `4–5 GB` swap)** | `major` | Confirmed | Repro: 1800 s soak on 12 GB VRAM / 32 GB RAM (`11,534 / 12,227 MB` peak VRAM). Leaving browsers, Discord, or other GPU/RAM apps open can exhaust VRAM or RAM; 16 GB was not tested, and the measured footprint exceeds it. |
| **KI-05** | **Stutter while shooting / firing** | `major` | `CLAIMED, needs a save` | Reported during free play; **no event timestamps** were recorded and the magnitude is **not measured**. Needs a save right before a combat/firing sequence plus timestamped frame lines from `play.raw.log`. |
| **KI-06** | **Green-textured arms on character model** | `major` | `CLAIMED, needs a save` | `CLAIMED, needs a save`. Reported during free play (RT off); not reproduced in a controlled capture. Needs a save at the affected scene plus `play.raw.log` and `./play.sh --doctor` output. |
| **KI-07** | **Bright windows and incorrect beaker reflections** | `major` | `CLAIMED, needs a save` | `CLAIMED, needs a save`. Reported in an interior scene with RT off; not reproduced in a controlled run. Needs a save at that interior plus lighting/switch settings (`PLUTO_SHOW_SETTINGS=1`). |
| **KI-08** | **Face / body skin-tone mismatch** | `minor` | `CLAIMED, needs a save` | `CLAIMED, needs a save`. Reported on some characters during free play (RT off); not reproduced in a controlled run. Needs a save facing the affected character in consistent lighting. |
| **KI-09** | **Glasses flash artifact** | `minor` | `CLAIMED, needs a save` | `CLAIMED, needs a save`. Reported during free play; not reproduced with counters or frame dumps. Needs a save where the artifact repeats and timestamped `play.raw.log` lines. |
| **KI-10** | **Missing rain / puddle reflections (RT off)** | `minor` | `CLAIMED, needs a save` | `CLAIMED, needs a save`. Reported with RT off (rain droplets visible on surfaces without puddle reflections). Expected limitation while RT is off unless a non-RT fallback covers it; needs a save in rain to separate expected RT-off behaviour from a fallback bug. |
| **KI-11** | **Paint-roller state persists / returns unexpectedly** | `minor` | `CLAIMED, needs a save` | `CLAIMED, needs a save`. Reported during an interaction sequence; not reproduced in a controlled run. Needs a save just before the interaction. |
| **KI-12** | **First-time full shader warm takes ~30 minutes (~86,000 pipelines)** | `minor` | Confirmed (by design, opt-in) | Repro: run `./play.sh --warm` or `PLUTO_PRELOAD=1` with an empty shader cache (`~8 GB` cache target). Cancellable; normal Play skips this by default (`PLUTO_PRELOAD=0`) and compiles on demand instead. |
| **KI-13** | **Black floor artifact in the gunfight** | `blocker if reproduced` | `CLAIMED, needs a save` | Reported in free play; **not reproduced** in the controlled soak. This is alpha-blocking if it reproduces; the alpha ships only with it disclosed and unconfirmed. Needs a save at that fight plus timestamped frames. |
| **KI-14** | **Cutscene-to-gameplay frame-rate drop / stutter** | `major` | `CLAIMED, needs a save` | Reported at cutscene transitions; no timestamps. Needs a save before a cutscene and frame lines across the transition. |
| **KI-15** | **Green pixels near a character's mouth** | `minor` | `CLAIMED, needs a save` | Reported in one scene; not reproduced. Needs a save facing that character plus `play.raw.log`. |
| **KI-16** | **Floor reflections glitch** | `minor` | `CLAIMED, needs a save` | Reported at RT off; expected limitation or fallback bug, unseparated. Needs a save at the reflective surface. |
| **KI-17** | **Frame rate drops with many vehicles** | `major` | `CLAIMED, needs a save` | Reported in dense traffic; no counter evidence. Needs a save in traffic plus frame lines. |
| **KI-18** | **Gunfight drops to about 20 fps** | `major` | `CLAIMED, needs a save` | Reported during combat; no event timestamps. Needs a save before the fight and timestamped frame lines. |

---

## 4. How to Help

Reports with structured logs and exact environment info help far more than subjective impressions. **Never attach or upload game files, executables, textures, shaders, or proprietary binaries.**

### What evidence to send

1. **System and stack snapshot:**
   - Output of `./play.sh --doctor` (shows git revision, patch count, Proton version, `vkd3d-proton` commit/SHA-256 check, `d3dcompiler_47.dll` version, cache size, RAM/VRAM warnings).
   - Output of `python3 scripts/gpu-profile.py` (GPU model, NVIDIA driver version, VRAM total/used).
   - Linux kernel version (`uname -r`) and total RAM + swap.
2. **Frame lines:**
   - Copy the relevant frame-report lines (including `ms/frame`, `preparing`, `copy-back`, GPU time, and `draws/frame`) from `$XDG_STATE_HOME/pluto-launcher/play.raw.log` (or `bench/bench-<name>.log.world` for benchmark runs).
   - For stutters (especially shooting/firing), note the approximate wall-clock timestamp or seconds-into-session when the hitch happened.
3. **Kernel / driver fault lines (`dmesg` / `journalctl`):**
   - Run `journalctl -k -b --no-pager | grep -iE 'NVRM|Xid|NV_ERR|nvidia'` (or the matching `dmesg` lines) and paste every `NVRM: Xid` or `NV_ERR` line.
   - State whether the session started on a **fresh boot** and roughly how many game launches had occurred since boot.
   - If the stall watcher triggered, mention the file in `$XDG_STATE_HOME/pluto-launcher/stalls/`.
4. **Save hash (fingerprint only, not game assets):**
   - Compute a content hash and file count over your save folder (`$XDG_DATA_HOME/victory/proton/pfx/drive_c/users/<user>/AppData/Local/pluto/data/<id>/saves/`) using the same sorted-content SHA-256 method `bench/bench.sh` uses:
     ```sh
     find "<save-dir>" -type f -print0 | sort -z | xargs -0 -r cat | sha256sum | cut -c1-16
     find "<save-dir>" -type f | wc -l
     ```
   - Report the 16-character hash, file count, and a short plain-language description of the scene/action (for example: "exterior rain at dusk", "interior with glass and bright windows", "gunfight stutter at 14:22 UTC").
5. **Non-default switches (if any):**
   - State every environment override used (for example `PLUTO_PRELOAD=1`, `PLUTO_NVIDIA_RES=...`, `PLUTO_DLSS=...`), or confirm that defaults were used.

---

## 5. Red-Team Pass on the Copy

Every statement in a public alpha package that touches speed, reliability, hardware compatibility, or features can be misread as a promise. Below is the audit of risky phrasings caught and tightened in Sections 1–4.

| # | Potentially misleading / overclaiming phrasing | How a reader could misread it | Corrected wording used in Sections 1–4 |
|---|---|---|---|
| 1 | "Runs at ~25 fps and reaches 30 fps in later sections." | Reads as a near-30 fps guarantee and hides the 41.1 ms overall median and 15.8 fps p10. | "This public alpha is a **20–25 fps preview**... A fresh 1800 s soak measured **24.3 fps median** (**41.1 ms** median frame time, **35.0 ms** last-third median, **68.1 ms** p95 / **51.0 ms** last-third, **15.8 fps** p10). The 33.3 ms frame-time target is not met." |
| 2 | "Passed the 30-minute soak test, so the build is ready for long sessions." | Conflates G1a (one 1800 s soak) with G0 (launch reliability) and hides the Xid 69 + Xid 32 failure on the same boot. | "The 1800 s soak completed with **rc 0 and 0 faults**, and **G0 passed 8/8 under the amended method on boot `105a6716`** (cursor delta 0). A separate unscored run reached the world at 50 s. The earlier boot `51d3cbc5` later faulted at launch index 147; start a play session on a **fresh boot**." |
| 3 | "Works on NVIDIA RTX 20 series or newer." (present in older `README.md` text) | Implies 8 GB / 10 GB / older RTX cards are verified. | "NVIDIA **12 GB VRAM class** (RTX 5070 reference, driver `620.70.06`); other NVIDIA GPUs and driver versions are **not measured**; 10 GB cards were fit-tested only on 12 GB hardware and are **not measured** on real 10 GB cards." |
| 4 | "10 GB VRAM cards fit within budget." | Advertises 10 GB cards as supported even though no 10 GB card has been tested. | "10 GB footprint tests were run only on 12 GB hardware; real 10 GB card behaviour is **not measured** and is not advertised." |
| 5 | "Supports Series S (720p) and Series X (1440p) profiles." | Implies Series X 1440p runs at the same 20–25 fps band or was tested in this alpha soak. | "Series S 720p is the default; Series X is selectable as an opt-in override and its performance on the current alpha build is **not measured**." |
| 6 | "Includes optional DLSS and frame generation support." | Implies DLSS is validated and frame generation is shipped and improves gameplay latency/frame time. | "DLSS (`PLUTO_DLSS` via `scripts/streamline.sh`) is wired as an opt-in switch but has **never been scored** (`not measured`) and is off by default. Frame generation is **not in the alpha**; it would raise **shown FPS only**, not the game's own frame time." |
| 7 | "AMD support coming later / untested on AMD." | "Untested" invites AMD users to try it and file support issues; "coming later" implies a schedule. | "AMD is **UNSUPPORTED** (no AMD backend, patch stack, or test hardware exists in this repo)." |
| 8 | "Needs 32 GB RAM (recommended)." | "Recommended" implies 16 GB works with lower settings. | "**32 GB RAM required** (the 32 GB soak host read **20.4 GB** game RSS + **4–5 GB** swap); **16 GB was not tested** and the measured footprint exceeds it." |
| 9 | "Shader warming fixes stutter, and stopping a warm saves progress." | Claims stutter elimination (unmeasured for combat/firing) and claims the new shard-stop fix is already verified. | "Play starts immediately (`PLUTO_PRELOAD=0`) and compiles on demand (expect hitches in new areas). Opt-in warming (`~86,000` pipelines, `~30 min` first time) is cancellable; the `run.sh` shard-preservation fix for stopped warms is **unvalidated / not measured** post-reboot." |
| 10 | "Known visual bugs are minor and do not affect gameplay." | Minimises unverified reports and conflates reproduced vs claimed defects. | Every reported visual/stutter item is listed individually with an explicit severity (`major` or `minor`) and labelled **`CLAIMED, needs a save`** (and shooting/firing stutter explicitly notes **no event timestamps** and **`not measured`**). |
| 11 | "One-click install on Linux." | Overstates cross-distro compatibility when only CachyOS + specific host sysctls/driver are measured. | References `./setup.sh` (which checks Arch/CachyOS `pacman` or defers to the user's package manager) and explicitly marks non-reference distros, kernels, and drivers as **not measured**. |
| 12 | "Crash-free / steady 20–25 fps" or any promise of a future fix date. | Overclaims reliability and implies a release timeline. | Avoids all steadiness/reliability superlatives, states exact soak dispersion (`15.8 fps` p10, `68.1 ms` p95), states G0's fresh-boot bound and the launch-index-147 fault, and makes **zero** date promises. |

### Constraint verification

- **No game material:** Verified — zero game titles, character/location names, executable names, assets, offsets, or SDK text.
- **No absolute machine paths or credentials:** Verified — only repo-relative paths (`bench/...`, `scripts/...`, `gui/...`, `docs/...`) and XDG variable paths (`$XDG_CONFIG_HOME/...`, `$XDG_STATE_HOME/...`, `$XDG_DATA_HOME/...`, `$XDG_CACHE_HOME/...`).
- **No invented switches or numbers:** Verified — every switch exists in `play.sh`, `run.sh`, `setup.sh`, `update.sh`, `scripts/config.sh`, `bench/bench.sh`, or `gui/pages/shaders.py`; every performance and memory number matches the fixed input verbatim.
- **No promised dates and no forbidden claims:** Verified — zero future dates, zero 30 fps claims, and every unmeasured area is explicitly marked `not measured`.
