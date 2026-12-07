#!/usr/bin/env python3
"""compare_buckets.py <base.log.world ...> -- <cand.log.world ...>

Compare bench logs by draws/frame bucket. Same CLI shape as bench/compare.py:
base logs, '--', candidate logs. Accepts .log.world, .log.txt or .log paths;
for .log.txt/.log it reads the sibling .log.world. The first 6 frame reports
of each run are skipped, as in bench/report.py::parse_log.

Prints, for each draws bucket (<4k, 4-6k, 6-8k, 8k+), the count and median
ms/frame, preparing ms and copying-back ms for base and candidate, plus the
candidate-minus-base difference.
"""
import argparse
import re
import statistics as st
import sys
from pathlib import Path

SKIP = 6
LINE = re.compile(
    r"([0-9.]+) fps, ([0-9.]+) ms/frame \(([0-9.]+) preparing:.*?; [0-9.]+ on the GPU; "
    r"([0-9.]+) copying back .*?\), ([0-9]+) draws/frame"
)
BUCKETS = [
    ("<4k", lambda d: d < 4000),
    ("4-6k", lambda d: 4000 <= d < 6000),
    ("6-8k", lambda d: 6000 <= d < 8000),
    ("8k+", lambda d: d >= 8000),
]


def world_path(path):
    p = Path(path)
    if p.name.endswith(".log.world"):
        return p
    for suffix in (".log.txt", ".log"):
        if p.name.endswith(suffix):
            return p.with_name(p.name[: -len(suffix)] + ".log.world")
    return p.with_name(p.name + ".log.world")


def load(path):
    """Return {bucket: {metric: [values]}} for one run."""
    p = world_path(path)
    rows = []
    with p.open(errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m:
                fps, ms, prep, back, draws = m.groups()
                rows.append((float(ms), float(prep), float(back), int(draws)))
    rows = rows[SKIP:]
    out = {name: {"ms": [], "prep": [], "back": []} for name, _ in BUCKETS}
    for ms, prep, back, draws in rows:
        for name, test in BUCKETS:
            if test(draws):
                out[name]["ms"].append(ms)
                out[name]["prep"].append(prep)
                out[name]["back"].append(back)
                break
    return out, len(rows)


def med(v):
    return st.median(v) if v else float("nan")


def fmt(v):
    return f"{v:7.2f}" if v == v else "    n/a"


def summarize(paths, label):
    per_bucket = {name: {"ms": [], "prep": [], "back": []} for name, _ in BUCKETS}
    counts = []
    for p in paths:
        data, n = load(p)
        counts.append(n)
        for name in data:
            for metric in data[name]:
                if data[name][metric]:
                    per_bucket[name][metric].append(med(data[name][metric]))
    print(f"{label}: {len(paths)} run(s), {counts} usable reports per run")
    return per_bucket


def main():
    # argparse consumes a bare '--', so split sys.argv ourselves, as compare.py does.
    argv = sys.argv[1:]
    if "--" not in argv:
        print("error: separate base and candidate logs with '--'", file=sys.stderr)
        raise SystemExit(2)
    i = argv.index("--")
    base, cand = argv[:i], argv[i + 1 :]
    if not base or not cand:
        print("error: both sides of '--' need at least one log", file=sys.stderr)
        raise SystemExit(2)
    b, c = summarize(base, "base"), summarize(cand, "cand")
    print()
    print(f"{'bucket':>6} {'n(b/c)':>9} {'ms b':>7} {'ms c':>7} {'delta':>7} | "
          f"{'prep b':>7} {'prep c':>7} {'delta':>7} | {'back b':>7} {'back c':>7} {'delta':>7}")
    for name, _ in BUCKETS:
        nb, nc = len(b[name]["ms"]), len(c[name]["ms"])
        bm, cm = med(b[name]["ms"]), med(c[name]["ms"])
        bp, cp = med(b[name]["prep"]), med(c[name]["prep"])
        bb, cb = med(b[name]["back"]), med(c[name]["back"])
        print(f"{name:>6} {f'{nb}/{nc}':>9} {fmt(bm)} {fmt(cm)} {fmt(cm-bm)} | "
              f"{fmt(bp)} {fmt(cp)} {fmt(cp-bp)} | {fmt(bb)} {fmt(cb)} {fmt(cb-bb)}")


if __name__ == "__main__":
    main()
