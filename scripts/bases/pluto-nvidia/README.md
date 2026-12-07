# pluto-nvidia's patches

`scripts/base.sh pluto-nvidia` fetches
[readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound) at
`b90bb90`, applies the patches in [`b90/`](b90/) in order, and builds it with
thin LTO for AVX2 CPUs. A changed or added patch makes it start again from a
clean checkout; the build folder is kept.

The foxhound repository is gone (2026-12-06: GitHub answers "not found"), so
`b90bb90` usually cannot be fetched any more. `scripts/base.sh` tries the
fetch, then a local mirror of the same commit, and then falls back to a
source archive: a `git archive` of that commit, taken from `PLUTO_BASE_ARCHIVE`
(a local `.tar.gz` or an https URL) or from
`~/.cache/pluto/foxhound-b90bb90.tar.gz`. The commit hash cannot be recreated
from an archive (its parent is missing), so the content is pinned by the
commit's tree hash `ebb41c4b0c53e046177066cc669a2a5f88b35f8f`, which
`base.sh` verifies before applying any patch — CI does the same, fetching
`FOXHOUND_ARCHIVE_URL` (checked against `FOXHOUND_ARCHIVE_SHA256` when set).
foxhound is GPL-3.0, so any binary release of this build must ship that
source archive together with the patches in `b90/`.

The patches in `b90/` are the whole stack reconciled onto `b90bb90` (upstream
hole packing, `PLUTO_PC_HOLES`/`PLUTO_POOL_PACK`/`PLUTO_ROOM_REAL`,
dynamic descriptor slots, plus every patch below and `79-1b4b6cd`). They are
generated against `b90bb90`, so they apply directly with no 3-way merge. The
`*.patch` files in this directory are the old `9f8838b` series, kept for
history; they are no longer applied.

| Patch | What it fixes or adds | On by default | Source |
|---|---|---|---|
| `01-null-library-blob` | an empty pipeline library is asked for with a null pointer, which vkd3d-proton accepts | yes | BrayanOfficiel/VIctory-linux |
| `02-network-functions` | `WSAConnectByList`, which Wine lacks, fails cleanly instead of crashing | yes | BrayanOfficiel/VIctory-linux |
| `03-one-return-block` | every translated shader returns from one block, which vkd3d-proton's dxil-spirv can structure | yes | BrayanOfficiel/VIctory-linux (ported by hand) |
| `09-skip-in-release` | diagnostics-only bookkeeping kept out of release builds | yes | BrayanOfficiel/VIctory-linux |
| `10-scripted-sticks` | scripted keys move the sticks even with a pad connected (the benchmarks use this) | yes | BrayanOfficiel/VIctory-linux |
| `11-alias-source-held` | a texture is held alive while another is copied from it (it could be freed mid-copy: wrong textures on faces) | yes | fxceless #1336 via BrayanOfficiel (ported by hand) |
| `12-mimalloc` | the runtime's own memory from mimalloc instead of Wine's heap | no: `PLUTO_BASE_FEATURES=mimalloc` builds it separately | VIctory-NVIDIA pull request 11 |
| `13-fivenine-known-placeholders` | the runtime remembers the memory reservations it makes; Wine can't answer the question that was asked ~10,000 times a frame | yes | FiveNine/victory-proton `473d815` |
| `14-absent-cache` | uncommitted memory regions remembered instead of asked of Wine again (75,000+ questions a second) | yes; `PLUTO_ABSENT_CACHE=0` turns it off | kroeeee-eeee via FiveNine/victory-proton `f5c30ef` |
| `16-dsp-convolution` | the audio chip's convolution streams play: phone calls, videos on the in-game phone, TVs and radios in the world were silent | yes | Marvisak/VIctory pull request 3332 (thebigredder), on 2483 (kais7654) and 240 (Quat3rnion), not merged there yet |
| `17-title-watchdog-hook` | the title's own watchdog no longer ends the game on purpose (a write to address 0 from its watchdog thread, ~30 s into a stall such as a long load or pipeline compile under Wine: the "crash" ~30 s after loading the porch save, about half the runs) | yes (`PLUTO_NO_WATCHDOG=1`, which run.sh sets; it checks the build's hash and the exact bytes first) | VIctory-7900XTX patch 05, as this repository carried it for that base |
| `19-wine-memcmp` | the program's own `memcmp`, 16 bytes a step with SSE2, under Wine: Wine's C runtime (the `vcruntime140.dll` Proton puts in the prefix is Wine's) compares 8 bytes a step, and the threads comparing host copies of title memory with what the title wrote spent 6.7 % of the process's time in it there; on Windows the C runtime's own is called, as before | yes (only under Wine) | DoubleGhosty/cool_fox `d78b9eb` |
| `20-passes-hot-texspk-cap` | two switches, both off unless set: `PLUTO_PASSES_HOT=<us>` wakes the threads that spread a submission's refreshes at its start and keeps an idle one awake that long for the next pass; `PLUTO_TEXSPK_PASS_MS=<ms>` caps a frame's passes over textures picked by index (slots left wait a frame). Its author: 39.4 -> 47.0 fps with the cap at 8, longest walking frame 525 -> 145 ms with `PASSES_HOT=1` (RTX 4090, Windows) | no (switches) | [foxhound pull request 13](https://github.com/readmet3xt-lab/foxhound/pull/13) by Dastano, open there |
| `22-woken-waits` | `PLUTO_WOKEN_WAITS=1`: waits for the end of a change of mapping sleep on the counter (`WaitOnAddress`, woken by the change) instead of a `Sleep(0)`/`Sleep(1)` loop, and the caption thread sleeps until there is a text (it looked every 100 ms). Off unless set | no (switch) | [zocram4cc/victory-linux-perf](https://github.com/zocram4cc/victory-linux-perf) `61b2d80` (the hunk at the start of a remap by hand: foxhound has no lock-hold timer) |
| `23-long-session-memory` | three leaks of long play, from foxhound's own later releases: the unused bytes of placed views cleared (`PLUTO_PLACED_NORMAL`; the title leaves stack garbage there, so nearly every view was a new shape kept for the run: here 564 -> 135,878 shapes in 3 minutes standing; foxhound: all 4,194,304 in 20 minutes, then 5.6 million table entries never let go, 3 GB more every 20 minutes, frame time doubled); host lists' preludes (an allocator and a list, ~2.9 MB of the driver's memory each) pooled and given back at reset, at most 256 kept (`PLUTO_PRELUDE_POOL`; here 13 -> 436 in 3 minutes; foxhound: 1,140 in 25 minutes); a texture let go is marked unused, so the looks for textures to let go pass it by (foxhound issue 12: a look 3 ms after a minute, 14 ms after 30). The memory line counts preludes alive | yes (each `=0` off) | [readmet3xt-lab/foxhound](https://github.com/readmet3xt-lab/foxhound) pre.3 `b364baa` (descriptor.rs) and pre.4 `3d52ac8` (host.rs, list.rs, resource.rs; its card choice and `PASSES_HOT` hunks left out) |
| `25-shared-shadow-locks` | the 8 list threads no longer queue on one lock for host copies of title buffers: `shadow::exact()`/`loose()` hits take a shared lock, the sweep of kept copies runs only when the map has doubled (it ran on every miss, ~2,700 kept), host buffers and windows are made outside the lock (here the list threads spent 16 % of their samples in Mutex lock/unlock; upstream, 12 GB NVIDIA: waits 20.5 % -> 0-3 % and 11-16 % -> 0-1 %). Also `PLUTO_MAP_SAME=1` (off): a page asked to show what it shows already is not mapped again | yes (MAP_SAME off) | [CreepyTobi/VIctory-NVIDIA-Linux](https://github.com/CreepyTobi/VIctory-NVIDIA-Linux) `929b171`, port of Belobug/VIctory-Belobug-AMD #443 |
| `26-release-thread` | D3D12 objects retired after a submission are released on a thread of their own (`pluto-release`), not on the submitting thread (each is a Vulkan free under vkd3d-proton) | yes (`PLUTO_RELEASE_THREAD=0` off) | CreepyTobi `4285f50`, port of Marvisak/VIctory `3e10052c` |
| `27-small-fixes` | a big compare's first slice was never compared (subtraction wrapped; fxceless #1407); the host heap behind a descriptor heap is returned without the pending lock once made (Belobug #27) | yes | CreepyTobi `515e7ec`, `472f082` |
| `28-card-floor-holes` | NVIDIA's budget on Linux is own use plus physically free memory, but the room test counted free space inside texture blocks (680-1,144 MB a run) as free card memory: the card filled to 0 MB free and `NV_ERR_NO_MEMORY` broke the desktop. `PLUTO_CARD_FREE_MB=512` keeps a floor (no new texture room, no new 64 MB blocks, no card buffer copies under it); `PLUTO_POOL_HOLES=1` puts textures into free block space when there is no room (at most 256 a pass). Run 3: no NV_ERR, no Xid | yes (`=0` off each) | this repository; finding as fxceless/victory-fork `2eade68` |
| `29-placed-fills` | `PLUTO_PLACED_FILLS=1`: a fill of upload memory behind a title copy "at its place" in a list reads from the CPU snapshot captured at `Placed::prepare` (avoiding races with later title CPU writes) instead of refusing the card's steps and waiting for the flight (3-pair A/B: flight wait 12.9 -> 1.4 ms, submit wait ~12.6 -> ~1.7 ms/frame, worst 5 s +2.1 to +2.5 fps) | yes, by run.sh | this repository (diagnosis 2026-11-27; prepare snapshot fix & A/B 2026-11-28) |
| `30-twin-exact` | `PLUTO_TWIN_EXACT=1`: raw twins of buffer views that start on 4 bytes but not 16 made exact instead of null (250-850 null twins a frame; a tree-culling pass read zeros, whole trees dropped for single frames) | yes, by run.sh | crashbashash/VIctory-proton `c871a79`, `91291ff` |
| `31-spans-no-null` | placed views at address 0 (placeholders) no longer make the one before them stale nor take the `placed` lock (`PLUTO_SPANS_ZERO=1`: as before) | yes | crossducking/RAZDA4A-XEN `f8bbae3` (`Spans::note`) |
| `32-queue-interleave` | `PLUTO_QUEUE_INTERLEAVE=1`: rechecks of textures already up and new texture slots served in turns, not all rechecks first (9-19k unchanged rechecks per 5 s while new ones waited) | yes, by run.sh | crossducking/RAZDA4A-XEN `f8bbae3` (`in_order`) |
| `33-xmem-page-numbers` | page numbers kept in the title's 21 bits wrap instead of being cut after ~124 GiB of allocations in a session (could alias a live page) | yes | trustno1-coder/VIctory-NVIDIA `108a897` (from avatarmanz #316) |
| `34-address-hash-words` | the address hash takes 8 bytes a round, not 1 (44 -> 6 ns a lookup for a 32-byte key; 12 maps on the list path) | yes | zocram4cc/victory-linux-perf `1874987` |
| `35-send-copied-find` | `PLUTO_SEND_COPIED_FIND=1`: card copies a title buffer copy touches found by start address, not by a scan of all | yes, by run.sh | Kemerd/VIctory-NVIDIA-RT `84d94c5` |
| `36-pipeline-wait-backlog` | `PLUTO_PIPELINE_WAIT_ONCE=1`: no repeat wait for a pipeline that cannot be made inside the frame; `PLUTO_PIPELINE_WAIT_BACKLOG=n`: skip repeat waits while more than `n` are queued; both rules spare a pipeline's first use so one-shot passes are not dropped | no (opt-in; `run.sh` leaves off) | Kemerd/VIctory-NVIDIA-RT `27a2cc8`, `109f2c8` (first-use guard added here) |
| `37-refresh-probe` | `PLUTO_REFRESH_PROBE_US=<us>`: small refresh flushes done on the submitting thread instead of waking the helpers and waiting for them | yes, by run.sh (300) | Kemerd/VIctory-NVIDIA-RT `d47ba06` (`lean::spread`, ported by hand) |
| `38-under-parts` | `PLUTO_UNDER_PARTS=1`: merges read only the 4 KiB parts the write journal marks written | yes, by run.sh | Kemerd/VIctory-NVIDIA-RT `d06b7ab`, `8b40230` (ported by hand) |
| `39-stall-dump` | `PLUTO_STALL_DUMP_S=<s>`: once frames have begun, none begun for that long writes one minidump of every thread (`PLUTO_STALL_DUMP_FILE`), for the picture that freezes with the title running on (bench.sh sets 20) | no (switch; the benches set it) | this repository |
| `40-warm-canary-fingerprint` | mixes `PLUTO_VKD3D_VERSION` and `PLUTO_PROTON_VERSION` into `known::fingerprint()` (probed in a short-lived child so the parent `warm` process holds no Vulkan context and never shifts NVIDIA GLCache slots); probes up to 20 "done" pipelines (`PLUTO_WARM_CANARY`, threshold `PLUTO_WARM_CANARY_MS=15`) and drops the fingerprint from `warm-done.txt` if half or more miss the driver cache | yes (`PLUTO_WARM_CANARY=0` disables canary) | this repository |
| `41-shader-openworld-opt` | open-world shader streaming fixes: deduplicates `ID3D12RootSignature` by `(device, blob)` (`PLUTO_ROOT_SIG_CACHE=0` off), defers `StorePipeline` instead of blocking draw threads while `host-pipelines.bin` serialises, and throttles mid-burst saves to 120 s (normal saves run on `drained()`) | yes (`PLUTO_ROOT_SIG_CACHE=0` disables root-sig cache) | this repository |
| `42-placed-fill-snapshot-kept` | patch 29 fix: when the same list is placed twice in one submission, the replaced `prepare` snapshot is kept until `batch.fill()` instead of freed while a resolved fill still points into it (use after free) | no (bug fix) | this repository |
| `43-warm-threads-one-slot` | warm: `PLUTO_WARM_THREADS=n` makes pipelines on n threads in one process (one NVIDIA cache slot, the one the game reads), canary samples warm-made pipelines and confirms a miss with a second sample, a failed fingerprint child is an error, the parent starts Wine's desktop first so children get slot 1, `warm slots:` report | opt-in threads | this repository |
| `44-pipeline-hitch-log` | `PLUTO_PIPELINE_HITCH_MS=16`: logs every draw-time pipeline wait and pipeline make at or over the limit (asked by a draw, drawn in an earlier run) | opt-in | this repository |
| `45-rt-skin-skip` | `PLUTO_RT_SKIN=0`: skips ray-tracing-only `CSComputeSkinning*` dispatches (~600/frame) when `PLUTO_BVH_BUILDER` is off (keeps draw skinning `CS_PedStandardSkinning*` / `computeclothSkinning`) | opt-in | edsuuu/VI-BR-PORT via advantyx/VIctyx `b25591f` |
| `46-card-cpu-heap` | `PLUTO_CARD_CPU_HEAP=1`: keeps card buffer copies' CPU sides in pageable `VirtualAlloc` memory instead of pinned D3D12 `WRITE_BACK` L0 buffers (cuts `/dev/nvidiactl` pinned RAM and desktop swap) | opt-in | RAZDA4A-XEN `76b58130` via advantyx/VIctyx `7f5497c` |
| `47-water-tiles-skip` | `PLUTO_WATER_TILES=0`: skips the two widened water volumetric tile shaders (`5dc3b25986622949`, `6f225b641c5b0708`) on 32-lane hosts (eliminates 50–3,448 ms night GPU stalls and Xid 109 hangs without re-warming) | opt-in | this repository (after protonida / fxceless) |
| `48-vram-census-and-reserves` | 5 s VRAM & pinned-RAM census line (`FIRST_BUDGET`, `loose_bytes()`, ReBAR breakdown, `PLUTO_BUDGET_PROBE=1` across compute/graphics/mesh PSOs), plus opt-in `PLUTO_CARD_ROOM_FOR_TARGETS_REARM_MB` and `PLUTO_CARD_ROOM_FOR_BUFFERS_SETTLE_MS` reserve bounds | census yes; reserves by run.sh | this repository |
| `51-land-helper` | `PLUTO_LAND_HELPER=1`: hands `land()` (~240 host list resets, ~11.7 ms/frame) from the limiting async submit thread to the existing `pluto-late-wait` helper when `PLUTO_RELAY` is on (numbers 49–50 reserved for future translator re-warm batch) | opt-in | this repository |
| `68-avx2-detile` | `PLUTO_AVX2_DETILE=1`: tiled textures detiled with AVX2/SSE2 micro-tile kernels and a pool of up to 5 workers for subresources >= 2 MiB (upstream reports 1.4-3.2x on >= 4 MiB); unset keeps the old walk unchanged | opt-in | VIctory-NVIDIA-Hybrid #44 (`b911a025`, from Vice-Tay `447dbb1f`), ported by OpenCode |
| `69-word-runs-unaligned` | `PLUTO_WORD_RUNS_UNALIGNED=1`: shadow-copy compares at unaligned starts use AVX2 instead of the scalar dword walk (same runs, tested at every alignment) | opt-in | VIctory-NVIDIA-Hybrid #46 (`90da1942`, from Vice-Tay `db28bb8`+`c289a95`), read-side kernel only |
| `70-library-store-later` | `PLUTO_LIBRARY_STORE_LATER=1`: pipeline workers queue `StorePipeline` (up to 256, deduped by name; past that, patch 41's inline path) and the next library save stores them; `wineserver -k` loses what is still queued | opt-in | cool_fox `PLUTO_LIBRARY_STORE_LATER` (VIctory-NVIDIA #1692), on patch 41, ported by OpenCode |
| `71-watch-texture-recheck` | `PLUTO_WATCH_TEXTURE_RECHECK=1`: when `kernel_written()` sees CPU write-watch hits, notifies `descriptor::host::remapped()` per contiguous written page run (`wake_ranges`) so textures picked by index recheck immediately instead of waiting out blind `RECHECK_FRAMES` | opt-in | this repository (`Victory-Native` item 5 idea; upstream `remapped` hook), ported by OpenCode |
| `72-texture-recycle` | `PLUTO_TEXTURE_RECYCLE=1`: same-shape placed `ID3D12Resource` recycled from an idle pool instead of destroyed+recreated; gates reuse on `references()==1` and `after_sub <= submissions().1`; trims the pool at `REST=2500 ms`; targets ~43 % of churned `heap_textures` bytes (Q42 profile); live speedup UNVERIFIED | opt-in | this repository |
| `73-frame-pacing-hle` | `PLUTO_DISPLAY_120HZ=1`: adds a 4K 120 Hz entry to the title's `IDXGIOutput` mode list (default: 4K 60 Hz only), enabling 40/120 fps-class frame intervals on titles that query for a 120 Hz output; `PLUTO_DISPLAY_REFRESH` still takes precedence; `pace_interval()` warns if any `PLUTO_FRAME_INTERVAL_*` override is faster than the title's own requested interval | opt-in | this repository |
| `74-switch-value-parsing` | `value_is_on()` trims ASCII whitespace and treats `""`/`0`/`false`/`off` (case-insensitive) as off; non-UTF-8 stays on via `var_os`; no script or preset sets a `PLUTO_*` variable empty, and no `switch::on` hot path is uncached (all init or `OnceLock`) | yes (config semantics only; no new switch) | this repository (drafter 08:13, Codex non-author review 00:23: APPROVE / PARK until after benches) |
| `76-ambient-alpha-once` | reads `PLUTO_AMBIENT_SPECULAR_ALPHA` in a `OnceLock<bool>` instead of on every ambient dispatch (`draw.rs`); behaviour unchanged, no shader and no VRAM effect | yes (no switch; pure cache) | this repository (drafter hot-path audit, 08:40) |
| `77a`–`77e` `rdna2-bcpack-test-shader` | test-only wiring of vendored Strata `rdna2` (GFX10 decode + DXIL→SPIR-V 1.6) and `bcpack-rs` at pinned `2d6333b` (with data tables) into the built tree; adds `apps/pluto/src/bin/test_shader.rs` for Lockhart-then-Anaconda SGD5 validation with optional `spirv-val` / `--spirv-out`; split into five ordered patches to stay under the asset-size policy; no runtime path, no title writes, no default-ON switch | n/a — diagnostic binary only | this repository |
| `78-host-signature` | per-thread signature cache in `draw.rs` so indirect executions stop queueing on the one shared table: `PLUTO_HOST_SIGNATURE_CACHE=1` via `OnceLock<bool>` literal `"1"`; with it unset the original `MADE.lock()` body is unchanged. Fixes the stale-repo-root `dd9c159` by entering the real build tree as a base patch | opt-in (`PLUTO_HOST_SIGNATURE_CACHE=1`), default OFF | this repository |

Patches written directly in `b90/` (no 9f8838b-era number):

| Patch | What it does |
|---|---|
| `b90/16-tracy-profiling` | Tracy zones for present, submit, the texture pass, the descriptor mirror, shadow refresh, upload and write-watch, behind the default-OFF `tracy` feature; the client starts lazily (never in `DllMain`) and is never shut down, so Wine cannot deadlock at exit. Captures are non-scored diagnostics (`docs/tracy.md`) | no: `PLUTO_BASE_FEATURES=tracy` builds it in `target-tracy/` | this repository (OpenCode, 2026-12-02) |
| `b90/17-pluto-bw-told-memory` | `[PLUTO-BW]` per-window traffic line (`PLUTO_PLUTO_BW=1`) plus `PLUTO_TOLD_MEMORY_MB=<dedicated>,<shared>` to change the memory split the adapter description reports to the title; `told_*` reports the value actually told, and the override is default-OFF with a malformed/unset fallback to the console profile | opt-in (`PLUTO_PLUTO_BW=1`, `PLUTO_TOLD_MEMORY_MB=…`); unset is byte-identical | this repository (OpenCode, 2026-12-02; gate in `docs/reviews/2026-12-02-neon4-task-a4-brief.md` §4.4) |
| `b90/18-window-title` | Rebrands the game window caption: `Pluto Launcher • <console>` instead of the title's own text plus `VIctory`; the fps/ms/draws suffix stays. Cosmetic, no switch | yes (cosmetic) | this repository (OpenCode, 2026-12-02) |
| `b90/19-null-uav-raw` | a refused structured or raw buffer UAV was nulled typed (`R32_UINT`) while the translated shader reads untyped buffers through raw handles: the null now follows the view kind (`R32_TYPELESS` + `RAW` when the title's view is structured or raw), matching the host's raw view and the translator's raw reads | no (bug fix) | larp `32c7a37` (linux-test `7430003`); this repository's offline proof F-0129 |
| `b90/20-cgroup-pressure` | `PLUTO_CGROUP_PRESSURE=1` (off by default): reads the process's cgroup v2 `memory.max`/`current`/`swap.current` through Wine's `Z:` drive and feeds `residency`, so a 16 GiB cgroup under a 32 GiB host is pressure at 90 % of the cap (cleared at 85 %) instead of never; the host path is unchanged when the cgroup has no limit or the switch is off | no (switch) | this repository, I-0078; probe 2026-12-06 |
| `b90/21-null-uav-check` | `PLUTO_NULL_UAV_CHECK=1` (diagnostics builds, off by default): logs a null unordered buffer view whose written kind (typed or raw) differs from the title view's; a construction check for `b90/19`, not the D3D12 debug layer's GPU-based validation (absent under vkd3d-proton 3.2.0: `D3D12GetDebugInterface` returns 0x887A002D) | no (switch) | this repository, F-0129 and F-0130 |
| `b90/22-null-uav-expected` | `PLUTO_NULL_UAV_CHECK=1` (diagnostics builds, off): records the kind of each null actually written per heap slot and, at draw bind time, compares it with the kind the shader's used-resource entry expects (a structured buffer has a stride and translated shaders read it raw). Logs `null UAV kind check checked=N mismatches=M`; a per-draw signal, not the missing GPU-based validation. Structured buffers only: raw byte buffers have stride 0 and stay out | no (switch) | this repository, F-0129/F-0130/F-0132 |
| `opt-in/null-uav-raw/01-null-uav-raw` | the null of an unordered buffer view follows the title's kind, not always typed `R32_UINT`: raw (`R32_TYPELESS` + the raw flag) where the title's view is raw or structured — the host makes its own view of a structured buffer raw, and translated shaders read untyped buffers as raw bytes, so a typed null under a raw access is the mismatch GPU-based validation reports; typed where the title's view is typed. On this base's own target the raw twins are off (NVIDIA caps view heaps at 1,000,000 views; twins need 4,194,304), so raw picks read the title's slots in place and can hit the null | opt-in build `PLUTO_BUILD=pluto-nvidia-nulluav` (no switch: a bug fix) until I-0069's arm passes, then into `b90/` | gamingwithhomie/larp `32c7a37` (GPL-3.0-or-later), read as data and written here in our own words |
| `opt-in/wavelds/01-wave32-lds-disjoint` | the pure half-mask / affine-over-half / cross-lane-poison core of the static LDS disjointness proof (9 tests). **REJECTED 2026-12-07**: the independent review found the proof unsound (see the folder's `REJECTED.md`); I-0074 was already dropped (F-0137/F-0138) and the build was removed, so this is a record only | not buildable (`pluto-nvidia-wavelds` removed) | this repository, I-0074/F-0134, soundness review 2026-12-07 |
| `opt-in/wavelds/02-wave32-lds-adapter` | the IR adapter and the `lds_ok`/`split_lds` hook for that proof: per-value affine evaluation, 2D/3D group=64 tid seeding, guard-derived halves, LDS spans; its gate accepted 0/7 (F-0138) and the 2026-12-07 soundness review **REJECTED** it (unsound transfer rules, DS decoding and guard evaluation; the accepted-race counterexamples are in the review). DROPPED and not buildable; kept as the record | not buildable (`pluto-nvidia-wavelds` removed) | this repository, I-0074/F-0135/F-0138, soundness review 2026-12-07 |
| `opt-in/mem-attrib/01-mem-attrib` | `PLUTO_MEM_ATTRIB=1`: one INFO line every 5 s beside the census that attributes the card's memory the system accounts to this process — `IDXGIAdapter3::QueryVideoMemoryInfo` LOCAL and NON_LOCAL budget+use raw (no `PLUTO_VRAM_BUDGET_MB` cap), what our census names, and the difference ("outside our census": vkd3d-proton's own, the present images, DLSS/Streamline's, the driver's per-context buffers) — plus a second line naming the sizes our layer knows of those suspects (the swap chain's present images, the DLSS upscaling's render/output sizes and output texture). Logging only, no allocation changes; off, byte-identical; on, one pair of adapter queries every 5 s | opt-in (`PLUTO_MEM_ATTRIB=1`), default OFF | this repository |

There is no base patch `75`: that number is the launcher-side
`scripts/doctor.sh` guardrail patch in `docs/reviews/2026-11-29-doctor-guardrails/`.

`opt-in/18-ray-walk-limit.patch` (not applied: `scripts/base.sh` reads only
this folder's own `*.patch`): loops that walk ray-tracing structures stop
after 1,024 steps instead of 4,096, as FiveNine/victory-proton `2baa1dd`
(ported by hand); rays sent into broken structures held their whole wave
(RT there: cinematic 10.6 -> 13.6 fps, world 15.9 -> 19.4). It changes the
shader translator, so every cached shader is translated again and the
pipelines want a new `./play.sh --warm`: for ray-tracing work, copy it up a
folder.

Patch 15 (the light stand-in's magenta guard, from itzwayago/VIctory-Tux
`c4c755a`) is gone: VIctory-NVIDIA `826ba15` has the same line and one more
for the bluer kind. Patches 04-08 of the base's other builds aren't needed here: this build has
its own frame-rate patch, scripted-key file (`PLUTO_KEYS_FILE`) and crash
reports.

## Making a new patch

Work in a scratch checkout with patches 01 to N already applied, then save
only your change:

```sh
C=~/.cache/pluto/bases/pluto-nvidia-b90bb90c8a6c
git -C "$C" worktree add --detach /tmp/wt HEAD
cd /tmp/wt && for p in ~/path/to/scripts/bases/pluto-nvidia/*.patch; do git apply "$p"; done
git commit -qam base        # a local commit, so the next diff is only yours
# ... edit ...
git diff > ~/path/to/scripts/bases/pluto-nvidia/17-what-it-does.patch
cd / && git -C "$C" worktree remove --force /tmp/wt
```

Then `scripts/base.sh pluto-nvidia` applies all of them and builds.
