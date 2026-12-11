# Known issues — alpha

The state of the current build: what it does not do yet, and what has been
reported. If the game **failed to start**, the driver **faulted**, or a launch
exited with an error, that is not here — see `troubleshooting.md`, which maps
symptom to cause and fix.

Check this page before filing. Attach the archive from `./play.sh --report`
either way.

Last updated 2026-12-08, against `v0.3.0-alpha`.

## NVIDIA 620.x mapping bug (desktop hang)

On the 620.x driver a failed GPU mapping insert (`intermapRegisterDmaMapping:
Failed to insert new mapping node`, then `gpu_vaspace.c` asserts) leaves the
driver's mapping table corrupted, and the desktop can hang or the card stop
responding. It fires when the card is at its ceiling. NVIDIA PR #1542 fixes
the corruption; CachyOS package PR #2249 carries it, and until a driver with
the fix ships, keep the card under the wall (the launcher's 7,200 MB budget
does) and reboot if the kernel log shows those lines. Windows users are
unaffected; this is the Linux open kernel module.

## Limits of this build

| | Status |
|---|---|
| **20–25 fps at the default profile** (38–45 ms median) | By design and labelled. The 33.3 ms target is 10.3 ms away; this is not a regression report |
| **4K output** | Offered, but does not hold on a 12 GB card: 1–3 fps once card memory fills. Use the 1080 or 1440 preset instead |
| **Ray tracing** | Opt-in preview on the hardware DXR path, and measured: 27.5 fps / 35.2 ms in-world median in a 150 s arm with 0 faults, real reflections and shadows, 0 missing structure pages. Two of the title's seven ray-tracing shaders still fall back to their own walk; the arms that ended in an Xid are the older software path. Off by default, and it needs the `pluto-nvidia-rt` build |
| **Native AA, FSR balanced / performance / ultra performance** | Crash the title at load. The launcher refuses them and the GUI hides them |
| **AMD** | Unsupported. There is no AMD test machine; nothing is claimed |
| **10 GB cards** | The footprint now fits (sampler p95 9.8 / 10.1 GB, stand-ins 0.00 %), but the profile has not been soak-tested on real 10 GB hardware |
| **Frame generation** | In this build: DLSS Frame Generation at 2×, 3× and 4× (`PLUTO_FRAMEGEN`, `PLUTO_FRAMEGEN_FRAMES`), measured at 47–50 shown fps from a 17–18 fps base. Requires an RTX 50 card for 3× and 4× |

## Reported, not reproduced

Each of these is a player report we have not reproduced on a save. A screenshot
plus where it happened is what turns one into a fix.

| Report | Note |
|---|---|
| Face and body tone, green-textured arms, glasses flashing | Visual |
| Floor, rain and puddle reflections absent; bright windows | Some of these are ray-tracing leave-outs by design, not defects |
| Black floor artifact in gunfights | Seen once. Treated as a blocker if it reproduces — report it first |
| Stutter and frame drops downtown, in dense traffic | Say where and when; a moving-camera run with numbers helps |
| Card memory near 94 %, host RAM plus swap around 20 GB on a 32 GB machine | Measured shape of the build, not necessarily a defect |

## Labels

No build so far may be called stable, 30 fps, or RT/DLSS/frame-generation
ready, and AMD and 10 GB support are not claimed. Any frame figure a release
note gives is the late median of a level-camera run on the reference machine,
and nothing else.
