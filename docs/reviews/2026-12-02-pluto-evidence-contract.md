# Pluto Evidence — the data contract for the app (v2, 2026-12-02)

Purpose unchanged: one page per release that shows the numbers **and the gate
that judged them**. The app reads one data file and renders it; it owns no
numbers of its own.

v2 folds in a second review. Decisions are numbered so the build can cite them.

## Deliverables (vanilla, no build step)

```
index.html   app.js   style.css   evidence.js   test.js
fixture-fail.json      fixture-pass.json
```

- **No Vite, no React, no bundler.** Discard the starter.
- `evidence.js` is the data: it assigns `window.EVIDENCE = { ... }`. A `.js`
  wrapper, not a `.json` fetch, because `fetch('./evidence.json')` fails from
  `file://` (CORS) and double-click-on-a-download must work.
- The logo is an **inline `<svg>`** in `index.html`; no external image, so the
  "nothing loaded from outside" test is trivially true.
- `runs[].log` renders as **plain text**, never a link.

## Schema `pluto.evidence/2`

The authoritative examples are the two fixtures:

- `bench/fixtures/fixture-fail.json` — real `release-soak1e` numbers, verdict FAIL.
- `bench/fixtures/fixture-pass.json` — hypothetical pass, same shape.

They are the schema. Copy their keys exactly; do not add fields.

### Additions over v1 (all from the review)

| Decision | Change |
|---|---|
| **D1** verdict | top level `verdict` (`PASS` \| `FAIL` \| `NOT JUDGED`). |
| **D2** derivation | FAIL if **any** gate is `fail`; else NOT JUDGED if `gates` is empty **or any** gate is `not_judged`; else PASS. `retired` gates are ignored. `perf.target_met: false` does **not** change the verdict — it prints a banner (D6). If the JSON `verdict` and the derived verdict disagree, render **FAIL** (fail-safe) and say so. |
| **D3** gate detail | optional `measured`, `unit`, `bound`, `bound_unit` so columns align without parsing `detail`. `status` is one of `pass` / `fail` / `not_judged` / `retired`. |
| **D4** memory window | `warmup_s`, `steady_start_s`, `baseline_mb` — the chart must not hardcode 300. |
| **D5** gate order | sort by the number in the id, then the letter: `R0, R1a, R1b, R1, R2 … R8, R10`. Not a string sort. |
| **D6** limits | the sentence about the frame target is built from `perf.target_ms`; never the literal "33.3". |
| **D7** threshold | `perf.over_threshold_ms` (60) + `perf.over_threshold_count` (101); the label is built from the field, the key no longer carries the number. |
| **D8** grouping | `over_threshold_ms` + `samples` — all counts are plain integers, formatted for display only. |
| **D9** env strip | `release.*` and `generated_at` render as one strip **under the verdict band**: name, commit, driver, kernel, GPU, profile (console/resolution/output/RT/FG/cap). |
| **D10** runs table | columns: name, seconds, rc, fps, ms, VRAM peak, no_room, kernel errors, `named_start_mb → named_end_mb`, verdict, log (text). |
| **D11** number format | `Intl.NumberFormat("en-US")`: `1,688`, `11,553`; `43.8` keeps one decimal as given. Tests compare against the formatter's output, not literals. |
| **D12** chart axes | tick labels are derived from the data (min/max/target); they are exempt from the "no hardcoded numbers" rule because they are computed. |
| **D13** degenerate | `memory.points.length < 2` → draw no chart, keep the numbers and the table. `gates.length === 0` → NOT JUDGED. Zero x-span → no chart. |
| **D14** no hardcoded figures | the test renders twice with one value changed and asserts the page changes. |

### One refusal

`target_met: false` must **not** force FAIL. The release gates are about
stability and honesty; the 33.3 ms target is a disclosed limit. A release that
passes its gates with 43.8 ms is a PASS **with a banner** — pretending otherwise
would make the gate meaningless, and hiding it would be dishonest.

## Screens (unchanged order)

1. **Verdict band** — verdict word, `verdict_reason`, and the target banner when
   `target_met` is false.
2. **Environment strip** (D9).
3. **Gate table** — id, title, status, measured vs bound. FAIL rows show the
   measured value next to the bound.
4. **Frame time** — median / p10 / p95 / over-threshold count / samples, with
   `target_ms` drawn as a line.
5. **Memory** — the `points` SVG, the steady band from `steady_start_s`, the
   delta, the bound, the verdict.
6. **Runs** (D10).
7. **Known limits** — as written.

## Acceptance tests (`node test.js`, no browser)

Load each fixture with a stubbed `window`, call `render(evidence)`, assert on the
returned HTML string.

Fail fixture:

1. renders `FAIL`;
2. the R5 row contains `1,688` and `256`;
3. the page contains the sentence built from `target_ms`: "33.3 ms is not met";
4. the R2 row contains "not judged".

Pass fixture:

5. renders `PASS`, no FAIL styling anywhere;
6. R5 row contains `180` and `256`.

Both:

7. `gates.length` rows, in D5 order;
8. no `src=`/`href=` outside `./`, `#`, `data:` (D-offline);
9. `memory.points = []` renders without a chart and without throwing;
10. `memory.points` with one point renders, no `NaN` in the output;
11. `gates = []` renders NOT JUDGED;
12. rendering twice with one changed number produces different output (D14);
13. a `retired` gate renders without a status colour and does not affect the
    verdict (D2).

## What we supply with the handoff

- The two fixtures (paths above) — they are the schema.
- The gate list is inside the fail fixture (R0–R8, all eleven rows).
- The verdict reason text for the fail fixture: "R5 failed: 1,688 MB of
  host memory growth against a 256 MB bound."
- Nothing else: no repo access is needed to build this.

## Out of scope, again

- No game assets, no title screenshots, no SDK text.
- No comparison with another project's numbers.
- No colour that implies "pass" for anything not measured.
