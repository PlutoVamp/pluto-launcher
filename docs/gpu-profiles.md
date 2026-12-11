# PC GPU profiles and AMD status

`scripts/gpu-profile.py` is the read-only detector. It never launches or changes
a setting; it prints the card, driver, VRAM, current use and a conservative
profile. `--json` is for the GUI or a future controller.

## Current support

- **NVIDIA:** the measured line. `pluto-nvidia` / `protonida`, RT off, no
  DLSS by default.
- **AMD:** **not supported yet.** There is no AMD variant, no AMD
  patch stack under `scripts/bases/`, and no AMD test machine. Do not present
  it as working or enable it by default.

## VRAM matrix (recommendation, not a measurement)

| VRAM class | Resolution | Texture max | VRAM budget | RT / FG | Note |
|---|---|---:|---:|---|---|
| < 8 GB | 720p | 512 | card − 1.5 GB | off / off | below the current profile floor; expect limits |
| 8 GB | 720p | 1024 | 6,500 MB | off / off | keep sampler under ~7.5 GB |
| 10 GB | 720p | 1024 | 7,500 MB | off / off | the target card; level-camera SSIM still required |
| 12 GB | 720p | 1024 | 7,500 MB | off / off | current reference card; 1440p opt-in (launcher/presets: texture slab 2,800 MB, card windows 512 MB, stream budget 3,000 MB) |
| 16 GB+ | 1440p | 2048 | 12,000 MB | experimental / off | 1440p with ray tracing is not promoted by default |

The numbers are starting points. The only accepted bound is the measured
sampler median/p95 on the user's card, not a single peak and not `no_room_pct`.

## GPU usage for PC users

- NVIDIA: `nvidia-smi` / `scripts/gpu-sampler.sh` / `scripts/gpu-counters.py`.
- AMD: `rocm-smi` or `amd-smi` (`--showmeminfo vram`, `--showuse`). The current
  sampler and counter join are NVIDIA-specific; they need an AMD branch before
  they can be evidence.
- The launcher/HUD can show GPU utilization, VRAM used and frame time, but a
  HUD is diagnostic, never a scored measurement.

## Adding AMD

AMD is a **separate backend variant**, not an edit to the NVIDIA patch stack:

1. Add an AMD variant with its own upstream, patches and
   cache suffix; do not silently fall back to `pluto-nvidia`.
2. Provide an AMD patch stack under `scripts/bases/` (upstream + AMD-specific
   changes), or a tested native Vulkan drop-in.
3. Replace NVIDIA-only pieces: NVAPI/DLSS/Streamline, NVIDIA shader-cache paths,
   NVIDIA-specific patches, and `nvidia-smi` telemetry. Use FSR/FSR3 where
   applicable, not DLSS.
4. Add AMD telemetry: `rocm-smi`/`amd-smi` sampler, VRAM and GPU-use counters.
5. Validate on real AMD hardware with the same gates: 720p, RT off, 30 fps,
   save pinned, one variable, `c t t c`, pass/drop written first.

Until steps 1–5 exist and are measured, AMD is `UNSUPPORTED`, not “probably
works”. The clean-room, asset-policy and one-GPU-job rules apply unchanged.

## External AMD forks (reference, not a drop-in)

`lobomfz/VIctory-xmem` and its `rdna2-3` branch are the strongest public AMD
line: RX 7900 XT / 6900 XT, about 30 fps at 2560x1440. They are **not a test we
can run here** and not a patch we can apply:

- The branch's own README says it does not run on NVIDIA or Intel cards: its
  gains come from a patched Mesa/RADV driver plus a rewritten unified-memory
  page mover, built and used only for that title.
- Their memory model (a page the card reads gets a card copy and keeps its RAM
  place; batched moves; copies removed without copying back) replaces the
  RADV kernel path. There is no NVIDIA equivalent in that tree.
- Our `pluto-nvidia` stack already carries the vendor-independent startup
  work that branch records: worker count is two thirds of the logical
  processors, and a prepared pipeline is not fsynced one file at a time.
- What is worth reading for behaviour only: their bounded, resumable pre-title
  warm (prepare the opening set, continue where it stopped, skip once warm),
  pinning the driver's pipeline-cache key across rebuilds, and moving the
  texture pass onto its own thread.

Use them as evidence for what an AMD backend must eventually do, never as code
to copy into this tree.
