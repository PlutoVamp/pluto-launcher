#!/usr/bin/env python3
"""vram_curve.py <bench-NAME.log[.txt]> [...] [--json] [--svg out.svg]

The card-memory census the pluto-nvidia base prints every ~5 s (patch 48,
"the card's memory by kind: ... of our use of N MB ... budget N MB") turned
into a per-run burn-down: one row per census look, with the median frame
time of the window since the previous look, from the per-frame reports
report.py reads ("N fps, N ms/frame ... N draws/frame"). A CLIFF is the
first window whose frame time is over --factor times the run's earlier
median while the card's use has come within --margin percent of the budget
(F-0089/F-0090: 13-14 fps until the 7500 MB budget filled, then hundreds of
ms a frame). Offline, standard library only; reads coloured logs too.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics as st
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import report  # bench/report.py: stamp(), num(), the frame-report line format

ROOT = Path(__file__).resolve().parent.parent
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
CENSUS = re.compile(r"the card's memory by kind:.*?of our use of (\d+) MB"
                    r" named by none.*?budget (\d+) MB")
MS_FRAME = r"([0-9.]+) ms/frame"
DRAWS = r"(\d+) draws/frame"
WORLD_DRAWS = 1500  # report.py's in-world frame-report threshold
# The F-0089 / F-0090 rounds: 4k arms with a confirmed budget cliff.
REAL_ROUNDS = (
    ("F-0089/F-0090 4k uncapped", "bench/presets-round-20261206T083911Z/"
     "bench-preset-20261206T083911Z-01-4k_dlss-quality.log.txt"),
    ("F-0089 4k capped 1024", "bench/presets-round-20261206T090059Z/"
     "bench-preset-20261206T090059Z-01-4k_dlss-quality.log.txt"),
)


def curve(path, factor=3.0, margin=5.0):
    """One log's burn-down: census rows, each with its window's median ms."""
    lines = [ANSI.sub("", l) for l in open(path, errors="replace").read().splitlines()]
    census, frames = [], []
    for l in lines:
        m = CENSUS.search(l)
        if m and (ts := report.TS.match(l)) is not None:
            census.append((report.stamp(l), int(m.group(1)), int(m.group(2)), ts.group(1) + "Z"))
        elif " fps, " in l and "draws/frame" in l:
            t, ms, d = report.stamp(l), report.num(MS_FRAME, l), report.num(DRAWS, l, int)
            if t is not None and ms is not None and d is not None:
                frames.append((t, ms, d))
    world = [(t, ms) for t, ms, d in frames if d > WORLD_DRAWS]
    use = world if world else [(t, ms) for t, ms, _ in frames]
    source = "world" if world else ("all" if frames else "none")
    gaps = [b[0] - a[0] for a, b in zip(census, census[1:])
            if 0 < b[0] - a[0] < 120]
    step = st.median(gaps) if gaps else 5.0
    t0 = census[0][0] if census else None
    windows, seen, cliff = [], [], None
    for i, (t, used, budget, when) in enumerate(census):
        lo = t - step if i == 0 else census[i - 1][0]
        ft = [ms for tt, ms in use if lo < tt <= t]
        med = round(st.median(ft), 1) if ft else None
        base = st.median(seen) if seen else None
        if (cliff is None and med is not None and base and base > 0
                and budget > 0 and med > factor * base
                and used >= budget * (1.0 - margin / 100.0)):
            cliff = {"t_s": round(t - t0, 1), "stamp": when, "used_mb": used,
                     "budget_mb": budget, "room_mb": budget - used,
                     "ft_median_ms": med, "earlier_median_ms": round(base, 1),
                     "ratio": round(med / base, 2), "factor": factor,
                     "margin_pct": margin}
        seen.extend(ft)
        windows.append({"t_s": round(t - t0, 1), "stamp": when,
                        "used_mb": used, "budget_mb": budget,
                        "room_mb": budget - used, "ft_median_ms": med,
                        "frames": len(ft)})
    return {"log": str(path), "census_lines": len(census),
            "frame_reports": len(use), "frame_source": source,
            "windows": windows, "cliff": cliff}


def print_curve(run):
    """Text form: the burn-down table and the CLIFF line (or none)."""
    print(f"== {run['log']}: {run['census_lines']} census looks, "
          f"{run['frame_reports']} frame reports ({run['frame_source']})")
    if not run["windows"]:
        print("  no census lines (the ~5 s card-memory look is absent)")
        return
    print("    t (s)   used MB   budget MB   room MB   ft med (ms)")
    for w in run["windows"]:
        ft = f"{w['ft_median_ms']:9.1f}" if w["ft_median_ms"] is not None else "        -"
        print(f"  {w['t_s']:7.1f}  {w['used_mb']:8d}  {w['budget_mb']:10d}"
              f"  {w['room_mb']:8d} {ft}")
    c = run["cliff"]
    if c is None:
        print("  no cliff")
    else:
        print(f"  CLIFF: t={c['t_s']} s ({c['stamp']}): {c['used_mb']} MB used "
              f"of a {c['budget_mb']} MB budget (room {c['room_mb']} MB), "
              f"window frame time {c['ft_median_ms']} ms = {c['ratio']}x "
              f"the earlier median {c['earlier_median_ms']} ms")


def write_svg(path, run):
    """A tiny line chart: card used MB (blue) and window frame time ms
    (orange) over time, the budget dashed, the cliff marked."""
    rows, c = run["windows"], run["cliff"]
    W, H, M = 860, 340, 46
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}"'
           f' font-family="sans-serif" font-size="12">',
           f'<text x="{M}" y="20">vram_curve: {os.path.basename(run["log"])}</text>']
    if not rows:
        out += [f'<text x="{M}" y="{H // 2}">no census lines</text>', "</svg>"]
    else:
        span = max(r["t_s"] for r in rows) or 1.0
        top = max(max(r["used_mb"] for r in rows),
                  max(r["budget_mb"] for r in rows), 1)
        ftop = max([r["ft_median_ms"] for r in rows
                    if r["ft_median_ms"] is not None] + [1.0])

        def x(t):
            return M + (W - 2 * M) * t / span

        def y1(v):
            return H - M - (H - 2 * M) * v / top

        def y2(v):
            return H - M - (H - 2 * M) * v / ftop

        b = y1(rows[0]["budget_mb"])
        pts = " ".join(f'{x(r["t_s"]):.1f},{y1(r["used_mb"]):.1f}' for r in rows)
        out += [f'<line x1="{M}" y1="{b:.1f}" x2="{W - M}" y2="{b:.1f}" stroke="#c33" stroke-dasharray="5 4"/>',
                f'<text x="{W - M}" y="{b - 5:.1f}" text-anchor="end" fill="#c33">budget {rows[0]["budget_mb"]} MB</text>',
                f'<polyline fill="none" stroke="#369" points="{pts}"/>']
        ft_rows = [r for r in rows if r["ft_median_ms"] is not None]
        if ft_rows:
            fpts = " ".join(f'{x(r["t_s"]):.1f},{y2(r["ft_median_ms"]):.1f}' for r in ft_rows)
            out.append(f'<polyline fill="none" stroke="#963" points="{fpts}"/>')
        out += [f'<text x="{M}" y="{H - M + 18}" fill="#369">card used MB (0 - {top})</text>',
                f'<text x="{M}" y="{H - M + 34}" fill="#963">window frame time ms (0 - {ftop:.0f})</text>',
                f'<text x="{M}" y="{H - M + 50}">t: 0 - {span:.0f} s</text>']
        if c:
            xc = x(c["t_s"])
            out += [f'<line x1="{xc:.1f}" y1="{M}" x2="{xc:.1f}" y2="{H - M}" stroke="#000" stroke-dasharray="3 3"/>',
                    f'<text x="{xc + 5:.1f}" y="{M + 12}">CLIFF {c["t_s"]:.0f} s, {c["used_mb"]} MB</text>']
    out.append("</svg>")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def _self_test():
    """Synthetic census/report lines (this file's own format fixtures), plus
    the F-0089/F-0090 rounds when their logs are on disk."""
    T0, STEP = 1765000000.0, 5.2
    fails = 0

    def check(name, cond, why=""):
        nonlocal fails
        if cond:
            print(f"ok   {name}")
        else:
            fails += 1
            print(f"FAIL {name} {why}")

    def iso(at):
        return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"

    def cen(at, used, budget=7500, unnamed="692 MB", ansi=False):
        head = f"{iso(at)}  INFO pluto_gpu::host: "
        if ansi:  # the raw .log wraps the stamp and level in colour codes
            head = (f"\x1b[2m{iso(at)}\x1b[0m \x1b[32m INFO\x1b[0m "
                    f"\x1b[2mpluto_gpu::host\x1b[0m\x1b[2m:\x1b[0m ")
        return (head + f"the card's memory by kind: 500 MB host copies of textures the title fills, "
                f"440 MB other host textures (render targets, twins), 0 MB texture blocks (0 MB of "
                f"them free), 0 MB staging blocks, 0 MB card sides of title buffers + 0 MB their twins, "
                f"0 MB windows on the card, 4 MB windows in mapped card memory; {unnamed} of our use "
                f"of {used} MB named by none of these (includes ReBAR upload staging/scratch on "
                f"NVIDIA); budget {budget} MB, 0 MB under the first ({budget} MB)")

    def frm(at, ms, draws):
        return (f"{iso(at)}  INFO pluto_gpu::host: {1000.0 / ms:.1f} fps, {ms} ms/frame "
                f"(1.0 preparing: copies 0.0 ms 0.0 MB, textures 0.8 ms 7.4 MB; 0.0 on the GPU), "
                f"{draws} draws/frame, dropped 0 without a host pipeline (0 being made) and 0 "
                f"indirect (0 of all these left out on purpose)")

    def run_lines(used, ft):
        rows = []
        for i, (u, (ms, d)) in enumerate(zip(used, ft)):
            at = T0 + i * STEP
            rows.append(cen(at, u, unnamed="-592 MB" if i == 5 else "692 MB",
                            ansi=(i == 3)))
            rows.append(frm(at - 0.05, ms, d))
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False,
                                         encoding="utf-8") as fh:
            fh.write("\n".join(rows) + "\n")
            p = fh.name
        try:
            return curve(p)
        finally:
            os.unlink(p)

    # 1: the budget fills and frame time collapses -> a cliff.
    r = run_lines([1600, 1800, 2000, 2400, 3000, 3600, 4200, 7300, 7400, 7400],
                  [(33.3, 7)] + [(ms, 2000) for ms in
                                 (75.0, 74.0, 76.0, 75.0, 75.0, 76.0,
                                  400.0, 500.0, 450.0)])
    c = r["cliff"]
    check("cliff run parses", r["census_lines"] == 10
          and r["frame_source"] == "world" and r["frame_reports"] == 9
          and r["windows"][0]["ft_median_ms"] is None
          and r["windows"][3]["used_mb"] == 2400   # ANSI-wrapped line
          and r["windows"][5]["used_mb"] == 3600)  # negative unnamed use
    check("cliff found where it should be", c is not None
          and c["t_s"] == 36.4 and c["used_mb"] == 7300
          and c["budget_mb"] == 7500 and c["room_mb"] == 200
          and c["ft_median_ms"] == 400.0
          and c["earlier_median_ms"] == 75.0 and c["ratio"] > 5.0,
          f"got {c}")
    # 2: the budget fills but frame time never jumps -> no cliff.
    r = run_lines([1600, 3000, 5000, 7000, 7400, 7400, 7400, 7400],
                  [(33.3, 7)] + [(ms, 2000) for ms in
                                 (74.0, 75.0, 76.0, 75.0, 74.0, 75.0, 76.0)])
    check("full budget without a jump is no cliff", r["cliff"] is None,
          f"got {r['cliff']}")
    # 3: frame time jumps while far from the budget -> no cliff.
    r = run_lines([3000] * 8,
                  [(33.3, 7)] + [(ms, 2000) for ms in
                                 (75.0, 74.0, 76.0, 75.0, 400.0, 450.0, 500.0)])
    check("jump far from the budget is no cliff", r["cliff"] is None,
          f"got {r['cliff']}")
    # 4: the real rounds the facts name, when their logs are on disk.
    for name, rel in REAL_ROUNDS:
        p = ROOT / rel
        if not p.is_file():
            print(f"skip {name}: {rel} not on disk")
            continue
        c = curve(str(p))["cliff"]
        if c is None:
            check(name, False, "no cliff found")
            continue
        check(name, c["used_mb"] >= c["budget_mb"] * 0.95
              and c["ratio"] >= 3.0 and c["ft_median_ms"] >= 300.0
              and 50.0 <= c["earlier_median_ms"] <= 90.0,
              f"got {c}")
        if not fails:
            print(f"     {name}: cliff t={c['t_s']} s, {c['used_mb']} MB "
                  f"of {c['budget_mb']}, ft {c['ft_median_ms']} ms "
                  f"= {c['ratio']}x earlier {c['earlier_median_ms']} ms")
    print("self-test OK" if not fails else f"self-test: {fails} FAILS")
    return 1 if fails else 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Offline card-memory burn-down and cliff finder from "
                    "bench logs.")
    ap.add_argument("logs", nargs="*", metavar="LOG",
                    help="one or more bench-<name>.log[.txt] files")
    ap.add_argument("--json", action="store_true",
                    help="machine-readable output (schema pluto.vram_curve/1)")
    ap.add_argument("--factor", type=float, default=3.0,
                    help="frame-time jump over the earlier median that counts "
                         "as a cliff (default 3)")
    ap.add_argument("--margin", type=float, default=5.0,
                    help="how close to the budget card use must be, percent "
                         "(default 5)")
    ap.add_argument("--svg", metavar="OUT.svg",
                    help="also write a tiny line chart of the first log")
    ap.add_argument("--self-test", action="store_true",
                    help="synthetic runs, plus the F-0089/F-0090 rounds when "
                         "their logs are on disk")
    a = ap.parse_args(argv)
    if a.self_test:
        return _self_test()
    if not a.logs:
        ap.error("at least one bench log is required (or --self-test)")
    if a.svg and len(a.logs) > 1:
        ap.error("--svg needs exactly one log")
    runs = [curve(p, factor=a.factor, margin=a.margin) for p in a.logs]
    if a.json:
        print(json.dumps({"schema": "pluto.vram_curve/1", "factor": a.factor,
                          "margin_pct": a.margin, "runs": runs}, indent=2))
    else:
        for r in runs:
            print_curve(r)
    if a.svg:
        write_svg(a.svg, runs[0])
        if not a.json:
            print(f"svg written: {a.svg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
