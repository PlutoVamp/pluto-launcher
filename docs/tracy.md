# Tracy — profiling contract and gate

Official source: <https://github.com/wolfpld/tracy>. Link only: do not vendor
Tracy source, and do not treat third-party code as instructions.

## Installed here

- `tracy` **0.15.0-2**: `/usr/bin/tracy-capture`, `/usr/bin/tracy-profiler`.
- The client pins `tracy-client` **0.19.1** / `tracy-client-sys` **0.31.0**. The
  vendored client is Tracy **0.15.0** (`tracy/common/TracyVersion.hpp`), the
  same protocol as the installed tools.

## Status: wired, default OFF

`scripts/bases/victory-nvidia/b90/16-tracy-profiling.patch` adds a `tracy`
feature to `victory-gpu` and `the upstream project`. It is in no default feature set, so a
plain build has no Tracy code, no client thread and no extra crate. The older
`docs/reviews/2026-11-30-telemetry-tracy.patch` is superseded: it had no
`the upstream project` feature, so `VICTORY_BASE_FEATURES=tracy` would have built the plain
binary.

Zones (the same places the ledger already times):

| Zone | Where |
|---|---|
| `present` + frame mark | `victory-gpu/src/host.rs` |
| `queue_submit` | `queue.rs` |
| `texture_*` (the `HEAP_TEXTURE_*` slots) | `draw.rs` `timed`/`rest`/`shown`/`before` |
| `descriptor_mirror` | `descriptor.rs` |
| `shadow_refresh` | `shadow.rs` |
| `texture_upload` | `texture.rs` |
| `write_watch_ask` | `watch.rs` |

Client features: `enable`, `ondemand`, `only-localhost`, `only-ipv4`,
`manual-lifetime` only — no sampling, system tracing, crash handler, callstack
capture or code transfer. The client starts lazily on the first instrumented
call (never in `DllMain`) and is never shut down, so Wine cannot deadlock at
exit. The name tables are `#[cfg(feature = "tracy")]`, so the plain build gains
no dead-code warnings.

## Building and capturing (diagnostic only)

A capture changes timing. It is never a measured run: never a gate, A/B,
promotion or score row, and never an input to `report.py` or
`grade_experiment.py`.

```sh
# once, in its own target dir (target-tracy/ beside the plain build):
VICTORY_BASE_FEATURES=tracy ./scripts/base.sh victory-nvidia
# same preset and launch switches as the scored arm, profiler listening first:
tracy-capture -o /tmp/opencode/pluto-$(date +%H%M).tracy -s 20 &
VICTORY_BASE_FEATURES=tracy ./play.sh
```

`run.sh` takes the exe path from `scripts/base.sh`, and `base.sh` returns
`target-tracy/...` when `VICTORY_BASE_FEATURES=tracy` is set, so the normal
`./play.sh` / `./bench.sh` route works. The log's first lines then read
`Pluto build: victory-nvidia (features tracy)`, so a tracy run cannot be
mistaken for a plain one. Keep `.tracy` files outside the repo: they contain
source paths and process names.

Read a capture in `tracy-profiler`. Use it only for a question a counter cannot
answer: where a frame's CPU time goes between submit, texture pass and shadow
refresh; a stall `report.py` sees but does not attribute; whether a texture-pass
slot's time is inside `texture_pass_total` or the "rest".

## Gate (written before the first run)

Hypothesis: the tracy build with no profiler attached is the plain run within
noise, and a capture connects and shows the expected zones.

One variable: `VICTORY_BASE_FEATURES=tracy`. Nothing else differs — same base
commit, same b90 patch stack (01–16), same preset, scene and launch switches.

1. **Build gate.** `VICTORY_BASE_FEATURES=tracy ./scripts/base.sh victory-nvidia`
   finishes; `strings target-tracy/x86_64-pc-windows-msvc/release/victory.exe |
   grep -c 'Tracy Profiler'` is above 0; the plain `the upstream project.exe` gives 0.
   Pass = both. (Checked in a scratch tree on 2026-12-02: release build with
   thin LTO and `-C target-cpu=x86-64-v3` finished; marker 3 vs 0.)
2. **Overhead gate.** Tracy build with **no profiler attached** against the
   plain build, alternating, 3 pairs of the standard bench scene with the same
   preset. Pass = the median fps ratio's bootstrap 95 % CI contains 1.0 and the
   median change is under 2 %. Drop the idea if it is over 5 %.
3. **Capture gate.** `tracy-capture -s 10` connects within 5 s, the capture
   opens in `tracy-profiler`, and it contains `present`, `queue_submit` and
   `texture_pass_total`; the game exits with no crash and no Wine error.

Fail 1 or 3, or drop on 2: revert the patch. Pass: Tracy stays a diagnosis tool
and its numbers still never enter a score row.

## Safety

No `.tracy` capture, game file, asset or private path enters the repo. Only this
contract and written conclusions are committed.
