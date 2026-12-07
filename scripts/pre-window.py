#!/usr/bin/env python3
"""pre-window.py: per-arm numbers over a time window, for scene-matched reads.

The moving scene diverges after the 155 s character switch, so the late third of
two arms is often two different places (2026-12-04: a 9,329-draw gym against a
3,163-draw alley). The window before the switch starts from the same restored
save in every arm; it is the only part of a 360 s arm that can be paired.

    python3 scripts/pre-window.py ab-split1-ctrl ab-split1-sendown0
    python3 scripts/pre-window.py --from 30 --to 150 ab-g2screen-*
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import statistics
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

LINE = re.compile(
    r"^(\S+Z).*?([\d.]+) fps, ([\d.]+) ms/frame \(([\d.]+) preparing: copies ([\d.]+) ms ([\d.]+) MB, "
    r"textures ([\d.]+) ms [\d.]+ MB; ([\d.]+) on the GPU; ([\d.]+) copying back .*?(\d+) draws/frame",
    re.M,
)


def rows(label: str) -> list[tuple[float, float, float, float, float, int]]:
    path = os.path.join(ROOT, "bench", f"bench-{label}.log")
    text = re.sub(r"\x1b\[[0-9;]*m", "", open(path, errors="replace").read())
    found = LINE.findall(text)
    if not found:
        return []
    t0 = datetime.fromisoformat(found[0][0].replace("Z", "+00:00"))
    out = []
    for m in found:
        at = (datetime.fromisoformat(m[0].replace("Z", "+00:00")) - t0).total_seconds()
        out.append((at, float(m[2]), float(m[3]), float(m[8]), int(m[9])))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("arms", nargs="+")
    ap.add_argument("--from", dest="lo", type=float, default=30.0)
    ap.add_argument("--to", dest="hi", type=float, default=150.0)
    args = ap.parse_args()
    names: list[str] = []
    for a in args.arms:
        names.extend(os.path.basename(p)[len("bench-"):-len(".log")] for p in sorted(glob.glob(os.path.join(ROOT, "bench", f"bench-{a}.log"))))
    print(f"window {args.lo:.0f}-{args.hi:.0f}s  (pre-switch: every arm starts from the same save)")
    print(f"{'arm':30} {'n':>2} {'median':>7} {'p95':>6} {'prep':>6} {'back':>6} {'draws':>6}")
    for name in names:
        r = [x for x in rows(name) if args.lo <= x[0] < args.hi]
        if len(r) < 3:
            print(f"{name:30} {len(r):>2}   too few reports in the window")
            continue
        ms = [x[1] for x in r]
        p95 = sorted(ms)[min(len(ms) - 1, int(len(ms) * 0.95))]
        print(
            f"{name:30} {len(r):>2} {statistics.median(ms):7.1f} {p95:6.1f} "
            f"{statistics.median(x[2] for x in r):6.1f} {statistics.median(x[3] for x in r):6.1f} "
            f"{statistics.median(x[4] for x in r):6.0f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
