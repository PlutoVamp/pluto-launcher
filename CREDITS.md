# Credits

Pluto Launcher is other people's work with a little on top. Everything here is
GPL-3.0-or-later, as every project it takes from. No original title files,
binaries or NVIDIA/Microsoft files are in it: the builds are made from the
pinned public commits below, with the patches in `scripts/bases/`.

The runtime is GPL-3.0 open source, built by applying this repository's patches
to the GPL-3.0 sources below, so the patched tree and every binary built from it
are derivative works and stay GPL-3.0. What the project claims about original title
material, and what enforces it, is in the README and `docs/asset-policy.md`.

## The layer and the Linux port

- **[Marvisak/VIctory](https://github.com/Marvisak/VIctory)** and its
  contributors: the original project. Our first tests ran on it, and the
  runtime we build (foxhound, below) descends from its loader, runtime,
  Direct3D 12 back end and shader recompiler.
- **[BrayanOfficiel/VIctory-linux](https://github.com/BrayanOfficiel/VIctory-linux)**:
  where this repository started. Running VIctory under Proton (`run.sh`,
  `scripts/proton-run.sh`, `scripts/base.sh`, the view-tree Wine server),
  and the Proton patches 01-11 under `scripts/bases/`.

## Builds run here

| Build (`PLUTO_BUILD`) | From | Pinned at |
|---|---|---|
| `pluto-nvidia` (default on NVIDIA) | [readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound), the layer VIctory-NVIDIA was built on | `b90bb90` (since 2026-11-29; `9f8838b` from 2026-11-27 until then) |
| (the base before, no longer built) | [trustno1-coder/VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA) | `959dcaf` (main; was `c437b05`) |
| `protonida` (to try) | [deynesdev/Protonida](https://github.com/deynesdev/Protonida): VIctory for Linux and Wine on NVIDIA cards, with its own ports from many forks (its README names them) | `9432774` |

The readmet3xt-lab/foxhound repository is gone (2026-12-06), so its pinned
commit `b90bb90` cannot be fetched. The `pluto-nvidia` builds are made from
a source archive instead — a `git archive` of that commit — which
`scripts/base.sh` takes from `PLUTO_BASE_ARCHIVE` or
`~/.cache/pluto/foxhound-b90bb90.tar.gz`, and CI from the
`FOXHOUND_ARCHIVE_URL` repository variable. The archive's content is verified
against the commit's tree hash, `ebb41c4b0c53e046177066cc669a2a5f88b35f8f`
(the commit hash itself needs its missing parent). foxhound is GPL-3.0, so a
binary release of this build must ship that source archive alongside the
patches in `scripts/bases/pluto-nvidia/b90/`.

VIctory-NVIDIA came from [fxceless/victory-fork](https://github.com/fxceless/victory-fork),
[avatarmanz/VIctory-7900XTX](https://github.com/avatarmanz/VIctory-7900XTX),
[Belobug/VIctory-Belobug-AMD](https://github.com/Belobug/VIctory-Belobug-AMD),
[DexNom/VIctory](https://github.com/DexNom/VIctory), CGBJ's cool_fox (no longer on
GitHub) and the others its README names.

## pluto-nvidia's patches (`scripts/bases/pluto-nvidia/`)

The numbers below are the original series, whose files sit in
`scripts/bases/pluto-nvidia/` and are kept for history. The series applied
today is the reconciled one in `scripts/bases/pluto-nvidia/b90/`, made against
`b90bb90`; its README lists what each patch does and where it came from.

| Patch | What | Source |
|---|---|---|
| 01, 02, 09, 10 | Proton fixes (null pipeline library blob, Wine's missing `WSAConnectByList`, release-build gates, scripted sticks) | BrayanOfficiel/VIctory-linux, as they are |
| 03 | one return block per shader, which dxil-spirv can structure | BrayanOfficiel/VIctory-linux, ported by hand |
| 11 | an aliased texture held alive while it is copied | fxceless/victory-fork #1336 via BrayanOfficiel/VIctory-linux, ported by hand |
| 12 | mimalloc for the runtime's own allocations (`PLUTO_BASE_FEATURES=mimalloc`, opt-in) | [VIctory-NVIDIA pull request 11](https://github.com/trustno1-coder/VIctory-NVIDIA/pull/11) (not merged there) |
| 13 | the title's placeholder reservations known where Wine cannot tell | [FiveNine/victory-proton](https://github.com/FiveNine/victory-proton) `473d815` |
| 14 | uncommitted regions remembered instead of asked of Wine again (`PLUTO_ABSENT_CACHE=0`: off) | kroeeee-eeee's Linux fork ([kroeeee-eeee/VIctory-Linux-Proton-Wine-7900XT-XTX](https://github.com/kroeeee-eeee/VIctory-Linux-Proton-Wine-7900XT-XTX)), as merged in FiveNine/victory-proton `f5c30ef` |
| 15 | (dropped 2026-11-27) the light stand-in ignored magenta left in its probes' memory; VIctory-NVIDIA `826ba15` has the same line plus one more | [itzwayago/VIctory-Tux](https://github.com/itzwayago/VIctory-Tux) `c4c755a` |
| 16 | the audio chip's convolution streams: phone calls, phone videos, TVs and radios | [Marvisak/VIctory pull request 3332](https://github.com/Marvisak/VIctory/pull/3332) by thebigredder, on 2483 (kais7654) and 240 (Quat3rnion); open there |
| 17 | the title's own watchdog (a write to address 0 after a thread stalls ~30 s) ends the process: the hook that stops it, checked against the build hash and exact bytes first | ported from this repository's former victory-7900xtx patch 05, itself from [avatarmanz/VIctory-7900XTX](https://github.com/avatarmanz/VIctory-7900XTX) |
| 18 (`opt-in/`, not applied) | the ray-tracing walk limit (`2baa1dd`); not applied by default because it changes the shader translator, so every cached shader would be translated again | [FiveNine/victory-proton](https://github.com/FiveNine/victory-proton) `2baa1dd` |
| 19 | the program's own SSE2 `memcmp` under Wine, whose C runtime compares 8 bytes a step | [DoubleGhosty/cool_fox](https://github.com/DoubleGhosty/cool_fox) `d78b9eb` (from its Linux/Proton pull request 71 by Hasusmogus) |
| 20 | refresh helpers kept awake through a submission (`PLUTO_PASSES_HOT`) and a cap on a frame's texture passes (`PLUTO_TEXSPK_PASS_MS`), both off unless set | [readmet3xt-lab/foxhound pull request 13](https://github.com/readmet3xt-lab/foxhound/pull/13) by Dastano (open there) |
| 22 | woken waits for changes of mapping and the caption thread (`PLUTO_WOKEN_WAITS=1`, off unless set) | [zocram4cc/victory-linux-perf](https://github.com/zocram4cc/victory-linux-perf) `61b2d80` |
| 23 | long-play leaks: placed views' unused bytes cleared, host lists' preludes pooled, idle textures passed by | [readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound) pre.3 `b364baa` and pre.4 `3d52ac8` |
| 25 | shared locks for host copies of title buffers, the sweep of kept copies only when the map has doubled (`PLUTO_MAP_SAME=1` opt-in) | [CreepyTobi/VIctory-NVIDIA-Linux](https://github.com/CreepyTobi/VIctory-NVIDIA-Linux) `929b171`, port of Belobug/VIctory-Belobug-AMD #443 |
| 26 | retired D3D12 objects released on a thread of their own (`PLUTO_RELEASE_THREAD=0`: off) | CreepyTobi `4285f50`, port of Marvisak/VIctory `3e10052c` |
| 27 | a big compare's first slice compared; the host heap returned without the pending lock | CreepyTobi `515e7ec`, `472f082` (fxceless #1407, Belobug #27) |
| 28 | a floor of free card memory (`PLUTO_CARD_FREE_MB`) and textures put into free space of the texture blocks (`PLUTO_POOL_HOLES`) | this repository (diagnosis 2026-11-27); the finding that the room test counts free space inside blocks follows fxceless/victory-fork `2eade68` |
| 29, 39 | placed fills; a minidump of every thread when the picture freezes | this repository |
| 30 | exact raw twins of views on 4 bytes | crashbashash/VIctory-proton `c871a79`, `91291ff` |
| 31, 32 | placeholder views left out of the spans; rechecks and new textures in turns | [crossducking/RAZDA4A-XEN](https://github.com/crossducking/RAZDA4A-XEN) `f8bbae3` |
| 33 | page numbers wrapped in 21 bits | trustno1-coder/VIctory-NVIDIA `108a897` (avatarmanz #316) |
| 34 | the address hash 8 bytes a round | zocram4cc/victory-linux-perf `1874987` |
| 35-38 | copies found by address, pipeline waits skipped, refreshes on the submitting thread, merges by written parts | [Kemerd/VIctory-NVIDIA-RT](https://github.com/Kemerd/VIctory-NVIDIA-RT) `84d94c5`, `27a2cc8`, `109f2c8`, `d47ba06`, `d06b7ab`, `8b40230` |

`opt-in/null-uav-raw/01-null-uav-raw` (build `pluto-nvidia-nulluav`; the null of an unordered buffer view, made raw where the title's view is raw or structured) follows [gamingwithhomie/larp](https://github.com/gamingwithhomie/larp) `32c7a37` (GPL-3.0-or-later), read as data and written here in our own words.

Additional opt-in GPL-3.0-or-later adaptations (all default-OFF, gated, tested):

- **[larpcity/larp](https://github.com/larpcity/larp)** (GPL-3.0-or-later): DXR Tier 1.1 inline `RayQuery` emission and verified console BVH-walk site substitution, gated behind `PLUTO_RT_RAY_QUERY=1`, and two-plane HDR10 `PresentX` plane swap with linear BT.2020/PQ UI compositing, gated behind `PLUTO_HDR=1`.
- **[DekompileDisDih/larp-xmem](https://github.com/DekompileDisDih/larp-xmem)** (GPL-3.0-or-later): frame-scoped wall-clock upload-ahead mip pacing  gated behind `PLUTO_MIPS_PACING_MS`; scoped enhanced global barrier-group translation/dedup and `sync_cache` (`0x418`) vs `sync_wait` (`0x420`) vtable split, gated behind `PLUTO_BARRIER_GROUPS_SCOPED=1` and `PLUTO_SYNC_CACHE_SKIP=1`.
- **[DexNom/VIctory](https://github.com/DexNom/VIctory)** & **[Leslie-d-a/VIctory-NVIDIA-HWRT](https://github.com/Leslie-d-a/VIctory-NVIDIA-HWRT)** (GPL-3.0-or-later): 24-24-16 quantized static BLAS vertex decoding and meshlet winding-flip handling , and the 1440p 4K-legacy-UI settings trampoline + 94 MiB UI pool sizing , gated behind `PLUTO_1440P_LEGACY_UI=1`, rewritten here as our own.

Settings taken from elsewhere (in `run.sh` and `play.sh`):

- VIctory-NVIDIA's `play-nvidia.ps1` switches, and `PLUTO_WINDOWS_BAR_MB`
  from its [pull request 6](https://github.com/trustno1-coder/VIctory-NVIDIA/pull/6).
- Thin LTO and `target-cpu=x86-64-v3` for the build, as
  [deynesdev/Protonida](https://github.com/deynesdev/Protonida) builds
  (upstream VIctory #3011); its guard timings as an opt-in comparison
  (`play.sh`).
- The vkd3d-proton settings for NVIDIA's 620 driver compared in
  `play.sh`, as [itzwayago/VIctory-Tux](https://github.com/itzwayago/VIctory-Tux) runs them.

Fixes that came in with VIctory-NVIDIA `959dcaf` (2026-11-27), from its
authors: `47747d6` (dynamic descriptor slots released only to the host heap
that allocated them), `80c70b7` (the submitting thread's helpers at its
priority), `6726920` (BC7 rotation only in modes 4 and 5) and `826ba15`
(drops violet and magenta probe garbage in the ambient stand-in).

Looked at and not taken (2026-11-27):

- [FiveNine/victory-proton](https://github.com/FiveNine/victory-proton): its
  ray-tracing big-structure and fault-cap fixes need earlier commits of its
  own; its huge-page helper fixes a per-submission cost that only amdgpu has.
- [Marukooh/VIctory-Linux](https://github.com/Marukooh/VIctory-Linux): its Wine
  write-watch patches (its README: one "do not use with this title yet", one
  "measured neutral"; a third is the same idea as the view-tree server).
- [stellarr-studio/kelvaroq](https://github.com/stellarr-studio/kelvaroq): its
  "native DXR" is a README claim only; its ray-tracing patch is the same
  emulated node test.
- [brcly/TuxBox](https://github.com/brcly/TuxBox) and
  [RickyDivjakovski/Revenge](https://github.com/RickyDivjakovski/Revenge): by
  their own READMEs, no retail title is playable.

## Tried before and since removed

The previous build, `victory-corgi-next`
([corgansm/victory-corgi](https://github.com/corgansm/victory-corgi) `99fab93`, 16.1 fps
here), carried local patches from Belobug/VIctory-Belobug-AMD,
fxceless/victory-fork (and its list of pipelines that lost NVIDIA cards),
[Kumquat7/VIctory-Fork-exe](https://github.com/Kumquat7/VIctory-Fork-exe) and
[kyouma-vi/rtx-vi](https://github.com/kyouma-vi/rtx-vi), and Marvisak/VIctory pull
requests 2143, 1766 and 2031. It and the AMD builds of BrayanOfficiel's
launcher (victory-corgi, VIctory-7900XTX, Belobug, klbf-lab, victory-fork,
[Draesia/victory-drae](https://github.com/Draesia/victory-drae)) were removed on 2026-11-27:
NVIDIA is the measured line (AMD is an experimental opt-in, never run on an AMD card). They are in this repository's history
.

## Tools

- [ValveSoftware/Proton](https://github.com/ValveSoftware/Proton): Proton Experimental, installed through Steam.
- [ValveSoftware/wine](https://github.com/ValveSoftware/wine): Proton's Wine; `scripts/proton-viewtree.sh`
  builds its server with BrayanOfficiel's view-tree patch.
- [HansKristian-Work/vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton): Direct3D 12 on Vulkan (its master
  build, through `scripts/vkd3d-proton-master.sh`), and
  [doitsujin/dxvk](https://github.com/doitsujin/dxvk) as Proton ships it.
- [rust-cross/cargo-xwin](https://github.com/rust-cross/cargo-xwin): builds the Windows programs on Linux.
- [microsoft/mimalloc](https://github.com/microsoft/mimalloc): the allocator of the opt-in mimalloc build.
- [NVIDIA-RTX/Streamline](https://github.com/NVIDIA-RTX/Streamline) `v2.14.16`: DLSS and DLSS Frame Generation
  (`PLUTO_DLSS`, `PLUTO_FRAMEGEN`), fetched from NVIDIA by `scripts/streamline.sh` under NVIDIA's licence;
  none of it is in this repository. [jp7677/dxvk-nvapi](https://github.com/jp7677/dxvk-nvapi), as Proton
  ships it, carries the calls to the driver.

