# Benchmarks

Scripts that run the game hands-off and measure it. Everything they write
(logs, screenshots, key files) stays in this folder and is not committed.

**Before a run:** close other games and Discord, and leave the game window
alone and focused (the screenshot is of the active window). For a diagnosis,
RenderDoc is available but never inside a scored arm (see Diagnostics below).

## `bench.sh`: one run

```sh
./bench.sh <name> [VAR=value ...]
./bench.sh base
./bench.sh mi PLUTO_BASE_FEATURES=mimalloc
```

Starts the game through `../play.sh`, presses Enter through the menus until
the world is drawn, plays 150 s, closes the game and reports, about 4
minutes in all. In the world, the same every run (`BENCH_WALK=0` stands
still):

- **20 s:** looks around, four turns to the right with a screenshot after
  each (`shot-<name>-look1..4.png`), then turns back.
- **62 s:** stays on the spot and turns, twice a full turn each way with
  looks up and down, so people, cars and storefronts stream in but the
  camera cannot drift. `BENCH_WALK=2` is the old walk out and back past
  the store: cars parked at random there block a leg, the next leg no
  longer undoes it (one run ended inside the store), and runs drift apart.
  People and passing cars are random either way: alternate the settings
  and run each at least twice (noise is about 2 fps).
- Screenshots also at `BENCH_SHOTS` seconds into the world (default `5 15`:
  the first load). Always of the game's window, brought to the front first.

`report.py` then reads the log (it also reads older ones:
`./report.py bench-<name>.log.txt`, `--json` for machine-readable output, or
`--frametimes <mangohud.csv>` for per-frame 1% / 0.1% lows; set
`BENCH_FRAMETIMES=1` in `bench.sh` to capture a `no_display` MangoHud CSV into
`ft-<name>/`). Measured from about 30 s into the world:

| Section | What it shows |
|---|---|
| performance | fps (median, p10, worst 5 s), ms/frame against 33.3 for 30 fps, preparing (copies, textures), GPU, copying back, how busy the card's queue is, time lost waiting for card memory to be mapped |
| shaders and pipelines | shaders from the cache or translated this run, pipelines made or loaded, made while measured, being made, met for the first time, draws dropped, shaders that do not translate, pipeline kinds the layer cannot make |
| shader caches | growth of the driver's, Pluto's (shaders, pipelines) and vkd3d-proton's caches during the run: work a warm cache would have saved |
| queues | textures waiting for the card, the upload queue, whether the card had room for new textures, the submission queue |
| memory | the most card memory taken, the least RAM free, swap, the NVIDIA driver's errors |

Files: `bench-<name>.log` (raw), `.log.txt` (no colours), `.log.world` (the
frame reports measured) and the shots.

**A fault is not a row.** After the report, `bench.sh` counts the runners' full
fault class (`Xid`, `NV_ERR`, `device removed`, `ctxBufPoolReserve`,
`GspRmAlloc failed`, `NVKMS video memory`) in the kernel journal since the arm
started. Any line makes the arm a FAULT: it writes `bench/REBOOT-REQUIRED` and
exits 4 (`ab.sh` reads that as "stop the round"). `report.py` prints the same
verdict and sets `verdict: FAULT` in its JSON when the console log's
`driver errors` is above zero. Offline test: `bench/test-arm-faults.sh`.
`RUN=...` runs another launcher; `PLUTO_GAME=...` another game path.

**Noise:** in the parking lot two runs of the same settings differ by up to
about 2 fps (traffic and people are random, and the in-game time of day
changes the scene). Alternate the settings with control runs, and believe
only differences larger than that.

**Weather is not controlled.** A session keeps or advances the title's weather;
rain adds fog, spray and wet surfaces, and the same scene in rain is not the
same arm as in daylight. A crashed arm leaves no end shot, so the 5 s shot is
the one that always names the weather: classify each arm from
`shot-<name>-5.png` (or `shot-<name>-end.png` when the arm finished), and never
pair or compare arms of different weather. The low-spec runner takes that 5 s
shot for this reason. Record the weather beside any frame-time row; a row with
no shot has no weather and cannot be re-used in a pair.

## Diagnostics (never scored)

RenderDoc and Tracy are diagnosis tools, not measurement. A capture changes
frame timing, so never use one for a gate, an A/B, a promotion or a score row,
and never feed capture output to `report.py` or `grade_experiment.py`.

- **RenderDoc 1.46** is installed (`renderdoccmd`, `qrenderdoc`). The scored
  harness keeps its implicit Vulkan layer out (`run.sh:349`;
  `scripts/doctor.sh` checks it), so a capture needs an explicit opt-in outside
  the scored arm: launch with `ENABLE_VULKAN_RENDERDOC_CAPTURE=1` (add
  `VKD3D_CONFIG=force_host_cached` only when testing the host-cached path) and
  capture one frame with `renderdoccmd`. Keep every capture file outside the
  repo. Use it for the real texture-size distribution behind a cap estimate, or
  for a specific visual defect after VRAM headroom is confirmed.
- **Tracy 0.15** is installed (`tracy-capture`, `tracy-profiler`) and wired
  behind the default-OFF `tracy` feature.
  `PLUTO_BASE_FEATURES=tracy ./play.sh` builds and runs it from
  `target-tracy/`; with the variable unset the plain build has no Tracy code.
  The log then says `Pluto build: pluto-nvidia (features tracy)`, so the arm
  is visible in `bench-*.log`.
  `bench.sh` takes the same variable, but a tracy-build run is only for the
  overhead gate in `../docs/tracy.md` and never a score row.

Full contracts and the pre-registered gate: `../docs/renderdoc.md`,
`../docs/tracy.md`.

## `ab.sh`: every optional setting, one at a time

```sh
./ab.sh                        # base, t3072, woken, tnw0, mi, nobar, noport (~30 minutes)
./ab.sh base woken base woken  # only those, alternated (a repeat is ab-base2, ...)
AB_TAG=round2 ./ab.sh base old # group under ab-round2-* without overwriting prior runs
```

Existing `bench-ab-*.log` files are never overwritten: numbering continues past
the highest existing run. Compare two sets of logs with a bootstrap 95 %
confidence interval and automatic outlier screening:

```sh
./compare.py bench-ab-base*.log.txt -- bench-ab-woken*.log.txt
```

| Name | What it changes |
|---|---|
| `base` | nothing: the default |
| `woken` | patch 22 on (`PLUTO_WOKEN_WAITS=1`) |
| `tnw0` | textures read while their upload is written (`PLUTO_TEXTURE_NO_WAIT=0`) |
| `mi` | the mimalloc build (patch 12) |
| `nobar` | game memory windows back in RAM (`PLUTO_WINDOWS_BAR_MB=0`) |
| `noport` | renderer port 1 off (`PLUTO_PORT_CONSTANTS=0`) |
| `t3072` | room for render targets 3072 MB as before (`PLUTO_CARD_ROOM_FOR_TARGETS_MB=3072`) |

Compare each against `base` from the same session: scenes and the shader
cache differ between days. Settings measured and rejected are listed at the
end of `ab.sh`.

## `long-run.sh`: play, with a memory log

```sh
./long-run.sh
```

Starts `../play.sh` and records RAM, swap and VRAM every 30 s in
`long-mem.txt` while you play. When the game ends (a crash, or you close
it), `long-end.txt` gets the exit code and any kernel lines about the GPU or
running out of memory.

## `pso_coverage.py`: offline PSO windows

`python3 bench/pso_coverage.py --self-test`
`python3 bench/pso_coverage.py --log bench-<name>.log.txt [--t0 MS --t1 MS] [--json]`
`python3 bench/pso_coverage.py --base <ctl.log> --changed <trt.log> [--json]`

Parses `[PLUTO-PSO]` tumbling-window lines and applies the pre-registered A6 /
P-06 coverage gate (design: `docs/reviews/2026-12-02-a6-pso-coverage-design.md`
§1/§3/§5). Pure offline, standard library only. The gate prints PASS / FAIL /
INCONCLUSIVE; the exit code is 0 in all three modes, so read the JSON or text.
The emitter is the layer's side (`PLUTO_PSO_WINDOW`), not this script.

## `vram_curve.py`: offline card-memory burn-down

`python3 bench/vram_curve.py bench-<name>.log[.txt] [--factor 3 --margin 5] [--json] [--svg out.svg]`

Turns the ~5 s card-memory census lines (patch 48, "the card's memory by
kind: … budget N MB") into a per-run burn-down table beside the frame reports
`report.py` reads, and finds the CLIFF: the first window whose frame time is
over `--factor` times the run's earlier median while the card's use is within
`--margin` % of the budget — the point where the budget fills and frame time
collapses. Reads coloured raw logs too; pure offline, standard library only.
`--self-test` covers synthetic runs and, when their logs are on disk, that the
cliff lands where F-0089/F-0090 say it did.

## `manifest_check.py`: what an arm really launched

Every game launch prints one `pluto launch manifest:` line (schema
`pluto.launch/1`: build, backend, the exe's basename, and every exported
`PLUTO_`/`VK_`/`VKD3D_`/`DXVK_`/`__GL_`/`WINEDLLOVERRIDES`/`PROTON_`
variable, sorted, `$HOME` written as `~`) just before the hand-over, so it
lands in `bench-<name>.log.txt` beside the frame reports. After a round,
check an arm's log against the profile it declared:

    python3 bench/manifest_check.py bench-ab-<label>.log.txt \
        --expect PLUTO_TEXTURE_MAX=0 --expect build=pluto-nvidia
    python3 bench/manifest_check.py bench-<name>.log.txt --env-file <round>/env.txt

`KEY=VAL` compares the manifest's own `build`/`backend`/`exe` fields or any
launched environment name; `--env-file` takes a round's `env.txt` (the
runners' `env | grep -E ... | sort` dump) and compares only the lines whose
keys look like switches, with an explicit `--expect` winning over the same
key in the file. Expected values get the same `$HOME` -> `~` rewrite the
manifest applies. Prints MATCH / DRIFT (each differing key, expected vs
launched, and keys expected but absent) / NO MANIFEST; exit 0/1/2. `--json`
emits schema `pluto.manifest_check/1`; `--self-test` covers synthetic logs.

## `reproduce.py`: one command per published number

    python3 bench/reproduce.py bench/fixtures/fixture-fail.json
    python3 bench/reproduce.py <record>.json --check

Prints, without running anything, what it would take to re-run the
measurement behind a `pluto.evidence/2` record with today's runners: the
base pin it was measured on (checked against `scripts/base.sh`'s pins,
with a warning when the tree has moved on), the env — the record's own
switch list when it has one, plus the `pluto launch manifest:` line from
the log it names, every differing key flagged — and the exact runner
command(s) in the form the runners take them (`bench/g1-soak.sh <name>`,
`BENCH_SECS=<n> bench/bench.sh <name> VAR=value ...`), switches taken from
the record's env or the manifest's (per-run key files stay with the
runner). `--check` verifies the record offline: evidence-export.py's own
`check()`, every file it names (hashed where the record holds a hash),
manifest vs env, and the numbers that survive in the run's own
log/console; exit 0 ok / 1 mismatch / 2 unusable, and one changed value in
a copy must fail. `--json` emits schema `pluto.reproduce/1`; `--self-test`
covers the fixtures, a tampered copy, and records with and without a
manifest-bearing log. Where the record format lacks a field the command
needs (today: no env, no base name, no hashes), the output says so and
lists the fields the contract would need to add, instead of guessing.

## A round's first arm is not a control

On 2026-12-03 arm 1 of a four-arm round ran **251.7 ms** with 204 ms on the GPU
while arms 2-4 ran **36.8-49.6 ms**; the BAR round's arm 1 froze at 303 s and the
clock round's arm 1 stalled at 4m01s. Whatever the cause (cold caches, first
launch after a build, the driver's first residency pass), the first arm of a
round is systematically different.

So: `AB_WARMUP_SECS=60 ./ab.sh ctrl refresh ctrl refresh` runs one short
throwaway arm first and then measures. Without it, discard arm 1 and compare the
rest — either way, never compare a treatment against the first arm of a round.

## A static tail voids an arm

A character switch can land the character in traffic or water (F-0020), and a
death leaves a respawn screen that measures nothing. After every arm:

    scripts/scene-motion.py <arm> [<arm> ...]

prints mean|diff| between the fixed-time screenshots. A tail under 1.0 means the
camera did not move: the arm is VOID, not a slow run.

## `round_check.py`: one verdict for a finished A/B pair

    bench/round_check.py CTRL.log.txt [CTRL2 ...] -- TREAT.log.txt [TREAT2 ...]
    bench/round_check.py --round DIR --control SUBSTR --treatment SUBSTR

Offline. Reuses `report.py` (the world rule), `compare.py` (outlier screening,
bootstrap CI), `scripts/scene-motion.py` (STATIC TAIL) and `scripts/faults.py`,
ignoring a round's warm-up arm, and prints ONE verdict with reasons plus a
drafted `scripts/board.py add-fact` line (never run). VOID when any run is not a
valid world arm, a scene-motion tail is static, or a fault line is in the round's
kernel excerpt; PASS only when the treatment's median frame time improves by
more than the ~9 ms instrument floor (the gate record; the gate record: 8.8–9.8 ms), the
bootstrap 95 % CI excludes zero, and p95 does not get worse; DROP otherwise.
`cpu_work_ms` and hitches print as context (G2 asks for those too). Exit code
0/1/2 = PASS/DROP/VOID; `--json` emits schema `pluto.round_check/1`, `--floor-ms`
overrides the floor, `--self-test` covers synthetic pairs and the real rounds on
disk.

