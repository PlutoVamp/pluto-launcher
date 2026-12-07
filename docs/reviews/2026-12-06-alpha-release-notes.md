# Pluto Launcher — public alpha

**A 20–25 fps preview, not a 30 fps build.** This is the first public build of
Pluto Launcher: an Xbox Series title you own, running on Linux through Proton
and an open-source compatibility layer, tuned for one NVIDIA card of the
12 GB class.

## What this build is

- 720 render / 1080 output, the title's own FSR, Series S profile.
- Ray tracing off, DLSS off, frame generation off.
- The measured default: late median **38.1 ms (26 fps)**, late p95 46.2 ms, on
  one clean 90 s run of the same runtime source in clear weather (street
  traffic is random).
- Ray tracing is an **experimental option** in the app on 10 GB+ NVIDIA
  cards. It is not verified yet (the title's RT structure pages still fail
  their check), it is slower (9-14 fps in a first play test), and it can hang
  the driver (Xid 109, context-switch timeout); the measured default keeps it off.
- On an RTX 5070 (12 GB), 32 GB RAM, CachyOS, driver 620.85.02 — the supported
  driver: the release preflight requires exactly 620.85.02, and a tester on any
  other version is refused with the version to install. Earlier rows (late
  median 38.4–44.6 ms, 1 % low 11–18 fps) were measured in rain on driver
  620.70.06; weather and traffic vary, so read these as a band, not a spec.

On frame rate it sits with the community baseline for this profile; installing
it is one command. It does not beat the baseline on ray tracing, is not tested
on 8–10 GB cards, and the 4K profile is refused on 12 GB. **Launch reliability
is the biggest open issue:** in three default runs of this build on the
supported 12 GB card, **two exhausted it** (`NV_ERR_NO_MEMORY`, once at only
84 % of the card) before finishing. Those two are not counted in the numbers
above; the clean run is. Expect occasional instability (a crash mid-run) on this build.

## What you need

- Linux, an NVIDIA card of the **12 GB class** (RTX 5070 reference). 10 GB
  cards and AMD are **not supported** in this build.
- 32 GB of RAM; 16 GB is not viable. DDR4 is fine — it is capacity, not
  memory generation, that matters. A 12 GB card is the supported class.
- Proton Experimental installed through Steam (that is all Steam is for).
- Microsoft's `d3dcompiler_47.dll`, version 10 or newer. Linux and Proton do not include it, but `setup.sh` finds a copy already on the PC.
- Your own copy of the title.

## Install from the bundle

```sh
tar -xzf pluto-launcher-*.tar.gz
cd pluto-launcher-*
./setup.sh          # finds your title, Proton and the DLL; no Rust build needed
./play.sh --doctor  # read-only check of what setup found
./setup.sh --check  # what is still missing, if anything
```

On a 21:9, 16:10 or 4:3 panel, choose **borderless (keeps aspect)** in the
launcher's Display list (or `PLUTO_DISPLAY=borderless ./play.sh`): the picture
keeps its aspect instead of being stretched. The bundle carries the prebuilt
runtime, so `setup.sh` skips Rust, cargo-xwin and the runtime-layer build. `setup.sh` offers to compile the opening shaders at
the end (~4 minutes); otherwise the first launch does it. Later launches reuse
them.

## Known issues (read before you judge it)

- **Launch reliability is not solid.** On some boots the NVIDIA driver faults
  at startup, so start a session on a fresh boot. This is the biggest open
  issue, not a rare edge. Keep the frame-rate counter off: every early crash in
  our logs had it on.
- **Memory:** about 94 % of a 12 GB card and ~20 GB of system RAM in use at the
  measured settings. Close other GPU and RAM apps, including Discord.
- **Upscaler modes that crash the title at load** are refused: native AA
  (DLSS or FSR) and FSR balanced / performance / ultra performance. DLSS
  quality, balanced, performance and ultra performance, and FSR quality, run.
- **4K output does not hold on 12 GB.** It runs for seconds, then falls to
  1–3 fps once card memory is full. Not offered as a profile.
- **HDR is not supported in this build.** The runtime never asks for an HDR
  swap chain, so Windows HDR mode reaches the title as SDR.
- **Ray tracing is experimental and not offered.** It draws, but rays miss
  structure pages.
- **Visual reports are unverified:** black-floor gunfight artifact, cutscene
  drop, green mouth pixels, floor/rain reflections, dense-traffic drop. Send a
  log (`./play.sh --report`) if you see one.

## Labels

No "stable", no 30 fps claim, no RT/DLSS/frame-generation claim, no AMD or
10 GB support. Numbers are the measured default and nothing else.

## Feedback

Run `./play.sh --report` and attach the file to an issue. It names this PC,
the settings and the last run, with your paths and account data removed.
