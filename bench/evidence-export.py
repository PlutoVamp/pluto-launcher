#!/usr/bin/env python3
"""Turn one release's measurements into `evidence.js` for the Evidence app.

The contract is docs/reviews/2026-12-02-pluto-evidence-contract.md (schema
`pluto.evidence/2`); the fixtures in bench/fixtures/ are the shape.

Inputs, all optional except the summary:

  --summary  <soak>/summary.txt      name, rc, seconds, dmon peak, kernel errors,
                                     no_room, named_by_none_mb
  --report   bench/result-*.json     ms median/p10/p95, fps, frame_reports,
                                     hitches over 60 ms
  --gates    gates.json              the hand-written gate rows (id/title/status/
                                     measured/bound/detail)
  --memory   soak.json               bench/soak.py --log ... (the whole result, or
                                     just its "memory" block). NOT bench/r5.py:
                                     r5 supplies the R5 gate row's status.
  --release  release.json            name/commit/driver/kernel/gpu/profile
  --out      evidence.js             default: evidence.js

Usage:
  bench/evidence-export.py --summary S --report R --gates G --out evidence.js
  bench/evidence-export.py --self-test

The output is `window.EVIDENCE = {...};` so the page opens from file:// with no
server (see the contract, D-offline).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

VERDICTS = ("pass", "fail", "not_judged", "retired")


def summary_fields(text: str) -> dict:
    """The key/value lines bench/g1-soak.sh writes into summary.txt."""
    out = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip()
    # "343/343 (100%)" -> count, percent
    m = re.match(r"(\d+)/(\d+)\s*\(([\d.]+)%\)", out.get("no_room", ""))
    census = re.match(r"(\d+)\s*->\s*(\d+)", out.get("named_by_none_mb", ""))
    return {
        "name": out.get("name"),
        "rc": int(out["rc"]) if out.get("rc", "").lstrip("-").isdigit() else None,
        "seconds": int(out["seconds"]) if out.get("seconds", "").isdigit() else None,
        "vram_peak_mb": int(out["dmon fb peak MB"]) if out.get("dmon fb peak MB", "").isdigit() else None,
        "kernel_errors": int(out["kernel error lines"]) if out.get("kernel error lines", "").isdigit() else None,
        "no_room": f"{m.group(1)}/{m.group(2)}" if m else None,
        "no_room_pct": float(m.group(3)) if m else None,
        "named_start_mb": int(census.group(1)) if census else None,
        "named_end_mb": int(census.group(2)) if census else None,
    }


def derive_verdict(gates: list) -> str:
    """D2: any fail -> FAIL; empty or any not_judged -> NOT JUDGED; else PASS."""
    st = [g.get("status") for g in gates]
    if "fail" in st:
        return "FAIL"
    if not st or "not_judged" in st:
        return "NOT JUDGED"
    return "PASS"


def as_gates(doc):
    """The gate rows, from a bare array or a {"gates": [...]} file.

    The template in docs/reviews carries a schema line and a note so a human can
    read it; derive_verdict only wants the rows.
    """
    if isinstance(doc, dict) and isinstance(doc.get("gates"), list):
        return doc["gates"]
    return doc


def as_memory(doc):
    """The memory block, from either bench/soak.py's whole result or the block.

    bench/r5.py's JSON is a different thing (thresholds, no points) and is
    refused by check(); it belongs in the hand-written R5 gate row.
    """
    if isinstance(doc, dict) and isinstance(doc.get("memory"), dict):
        return doc["memory"]
    return doc


def build(summary: dict, report: dict | None, gates: list, memory: dict | None,
          release: dict, known_limits: list) -> dict:
    report = report or {}
    ms = report.get("ms_frame") or {}
    fr = report.get("frametimes") or {}
    samples = report.get("frame_reports") or 0
    over = fr.get("hitches_over_60ms_after_warmup")
    perf = {
        "median_ms": ms.get("median"),
        "p10_ms": ms.get("p10"),
        "p95_ms": ms.get("p95"),
        "over_threshold_ms": 60,
        "over_threshold_count": over,
        "samples": samples,
        "target_ms": 33.3,
        "target_met": bool(ms.get("median") is not None and ms["median"] <= 33.3),
    }
    run = {
        "name": summary.get("name"),
        "seconds": summary.get("seconds"),
        "rc": summary.get("rc"),
        "fps_median": (report.get("fps") or {}).get("median"),
        "ms_median": ms.get("median"),
        "vram_peak_mb": summary.get("vram_peak_mb"),
        "no_room": summary.get("no_room"),
        "no_room_pct": summary.get("no_room_pct"),
        "kernel_errors": summary.get("kernel_errors"),
        "named_start_mb": summary.get("named_start_mb"),
        "named_end_mb": summary.get("named_end_mb"),
        "verdict": "pass" if (summary.get("rc") == 0 and not summary.get("kernel_errors")) else "fail",
        "log": f"{summary.get('name')}.out",
    }
    verdict = derive_verdict(gates)
    # The page's memory block judges the named series alone. R5 also checks
    # B_0, VmRSS, VmSwap and spikes, so when a gate row exists it is the
    # authority: the block must not show green under a red R5.
    if isinstance(memory, dict) and memory.get("points") is not None:
        r5 = next((g for g in gates if g.get("id") == "R5"), None)
        if r5 is not None:
            memory["verdict"] = {"pass": "pass", "fail": "fail"}.get(r5.get("status"), "not_judged")
    reason = next((g.get("detail") or f"{g.get('id')}: failed"
                   for g in gates if g.get("status") == "fail"),
                  "all gates that ran passed") if verdict == "FAIL" else None
    return {
        "schema": "pluto.evidence/2",
        "generated_at": release.pop("generated_at", None),
        "release": release,
        "verdict": verdict,
        "verdict_reason": reason,
        "gates": gates,
        "perf": perf,
        "runs": [run],
        "memory": memory or {},
        "known_limits": known_limits,
    }


def check(doc: dict) -> list:
    """The contract's hard requirements, as a list of complaints."""
    bad = []
    for k in ("schema", "release", "verdict", "gates", "perf", "runs", "memory", "known_limits"):
        if k not in doc:
            bad.append(f"missing {k}")
    if doc.get("schema") != "pluto.evidence/2":
        bad.append("schema is not pluto.evidence/2")
    for g in doc.get("gates", []):
        if g.get("status") not in VERDICTS:
            bad.append(f"gate {g.get('id')}: bad status {g.get('status')!r}")
        if "id" not in g or "title" not in g:
            bad.append(f"gate {g.get('id')}: missing id/title")
    for r in doc.get("runs", []):
        for k in ("name", "seconds", "rc", "verdict", "log"):
            if r.get(k) is None:
                bad.append(f"run {r.get('name')}: missing {k}")
    mem = doc.get("memory") or {}
    for k in ("warmup_s", "steady_start_s", "baseline_mb", "points"):
        if k not in mem:
            bad.append(f"memory: missing {k}")
    if doc.get("verdict") != derive_verdict(doc.get("gates", [])):
        bad.append("verdict disagrees with the gates")
    return bad


def self_test() -> int:
    ok = 0

    def want(cond, what):
        nonlocal ok
        if cond:
            ok += 1
        else:
            print(f"FAIL: {what}", file=sys.stderr)

    s = summary_fields("name: soak1e\nrc: 0\nseconds: 1800\ndmon fb peak MB: 11553\n"
                       "kernel error lines: 0\nno_room: 343/343 (100%)\n"
                       "named_by_none_mb: 326 -> 2014\n")
    want(s["name"] == "soak1e" and s["seconds"] == 1800, "summary parse")
    want(s["no_room_pct"] == 100.0 and s["named_end_mb"] == 2014, "no_room/census parse")

    gates = [{"id": "R5", "title": "memory", "status": "fail", "detail": "1688 vs 256"},
             {"id": "R0", "title": "pre", "status": "pass"}]
    want(derive_verdict(gates) == "FAIL", "derive FAIL")
    want(derive_verdict([]) == "NOT JUDGED", "derive empty")
    want(derive_verdict([{"status": "not_judged"}]) == "NOT JUDGED", "derive not_judged")
    want(derive_verdict([{"status": "pass"}, {"status": "retired"}]) == "PASS", "retired ignored")

    doc = build(s, {"ms_frame": {"median": 43.8, "p10": 6.7, "p95": 71.2},
                    "frametimes": {"hitches_over_60ms_after_warmup": 101},
                    "frame_reports": 348, "fps": {"median": 22.9}},
                gates, {"warmup_s": 300, "steady_start_s": 300, "baseline_mb": 326,
                        "points": [{"t_s": 0, "named_mb": 326}]},
                {"name": "a", "commit": "b", "driver": "c", "kernel": "d", "gpu": "e",
                 "profile": {}}, ["x"])
    want(doc["perf"]["over_threshold_count"] == 101, "over-60 count carried")
    want(doc["perf"]["target_met"] is False, "target_met false at 43.8 ms")
    want(doc["verdict"] == "FAIL" and "1688" in (doc["verdict_reason"] or ""), "verdict reason")
    want(doc["memory"]["verdict"] == "fail", "the memory block follows the R5 gate row")
    want(check(doc) == [], f"check() clean: {check(doc)}")
    want(as_memory({"memory": {"baseline_mb": 326}}) == {"baseline_mb": 326},
         "a whole soak.py result yields its memory block")
    want(as_memory({"baseline_mb": 326}) == {"baseline_mb": 326},
         "a bare memory block is left alone")
    want(as_gates({"gates": [{"id": "R0"}]}) == [{"id": "R0"}],
         "a gates file with a schema line yields its rows")
    want(as_gates([{"id": "R0"}]) == [{"id": "R0"}],
         "a bare gates array is left alone")

    bad = json.loads(json.dumps(doc))
    bad["verdict"] = "PASS"
    want(any("disagrees" in b for b in check(bad)), "check catches a lying verdict")

    print(f"evidence-export: self-test {ok}/16")
    return 0 if ok == 16 else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Write evidence.js for the Evidence app.")
    ap.add_argument("--summary")
    ap.add_argument("--report")
    ap.add_argument("--gates")
    ap.add_argument("--memory")
    ap.add_argument("--release")
    ap.add_argument("--limits")
    ap.add_argument("--out", default="evidence.js")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if not a.summary:
        ap.error("--summary is required (or --self-test)")

    def load(path, default):
        return json.loads(Path(path).read_text()) if path else default

    summary = summary_fields(Path(a.summary).read_text())
    doc = build(summary, load(a.report, None), as_gates(load(a.gates, [])),
                as_memory(load(a.memory, None)),
                load(a.release, {"name": summary.get("name")}), load(a.limits, []))
    bad = check(doc)
    if bad:
        print("evidence-export: refusing to write:", file=sys.stderr)
        for b in bad:
            print(f"  - {b}", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.write_text("window.EVIDENCE = " + json.dumps(doc, indent=2) + ";\n")
    print(f"evidence-export: wrote {out} (verdict {doc['verdict']}, {len(doc['gates'])} gates)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
