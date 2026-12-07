#!/usr/bin/env python3
"""gpu-counters.py: join an arm's frame reports to the GPU sampler's CSV.

    scripts/gpu-counters.py bench/bench-moves1.log /tmp/moves1.csv

Prints the onset (first sustained >= 30 ms "on the GPU"), and fb / BAR1 / power
from the sampler 60 s before it and at it, plus mean and p95 power over the
whole arm. fb and BAR1 are the counter pair the CPU logs cannot show
(2026-12-03: every CPU counter was flat at onset while the card wait jumped);
power is the discriminator between shader-bound and PCIe/paging-bound work.
"""
from __future__ import annotations

import csv
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path


def frame_rows(path: Path) -> list[tuple[float, float]]:
    text = re.sub(r"\x1b\[[0-9;]*m", "", path.read_bytes().decode("utf-8", "replace"))
    rows = []
    for line in text.splitlines():
        m = re.search(r"(\d\d):(\d\d):(\d\d)\.\d+.*?([\d.]+) on the GPU", line)
        if m:
            h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
            rows.append((h * 3600 + mi * 60 + s, float(m.group(4))))
    return rows


def onset(rows: list[tuple[float, float]]) -> float | None:
    for i in range(len(rows) - 1):
        if rows[i][1] >= 30.0 and rows[i + 1][1] >= 30.0:
            return rows[i][0] - rows[0][0]
    return None


def samples(path: Path) -> list[tuple[float, float, float, float]]:
    out = []
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                t = datetime.strptime(row["utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except (KeyError, ValueError):
                continue
            def number(key: str, default: float = 0.0) -> float:
                try:
                    return float(row.get(key, default))
                except (TypeError, ValueError):
                    return default
            out.append((t.timestamp(), number("fb_mb"), number("bar1_mb"), number("power_w")))
    return out


def at(samples_: list[tuple[float, float, float, float]], wall: float) -> tuple[float, float, float]:
    if not samples_:
        return (float("nan"),) * 3
    best = min(samples_, key=lambda s: abs(s[0] - wall))
    return (best[1], best[2], best[3])


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    log, csv_path = Path(argv[0]), Path(argv[1])
    rows = frame_rows(log)
    if len(rows) < 4:
        print(f"{log.name}: too few frame reports")
        return 2
    on = onset(rows)
    start_wall = None
    m = re.search(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", log.read_bytes().decode("utf-8", "replace"))
    if m:
        start_wall = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    s = samples(csv_path)
    power = sorted(x[3] for x in s)
    mean_w = statistics.fmean(power) if power else float("nan")
    p95_w = power[int(0.95 * (len(power) - 1))] if power else float("nan")
    print(f"{log.name}: ~{mean_w:.0f} W mean, {p95_w:.0f} W p95 ({len(s)} samples)")
    if on is None:
        print(f"{log.name}: onset never (censored); samples {len(s)}")
        return 0
    if start_wall is None or not s:
        print(f"{log.name}: onset {on:.0f}s; no sampler rows to join")
        return 0
    # the frame report clock is the log's own; the sampler is UTC wall clock
    wall_on = start_wall + on
    fb_b, bar_b, pwr_b = at(s, wall_on - 60)
    fb_a, bar_a, pwr_a = at(s, wall_on)
    print(f"{log.name}: onset {on/60:.1f} min | fb {fb_b:.0f} -> {fb_a:.0f} MB | "
          f"BAR1 {bar_b:.0f} -> {bar_a:.0f} MB | power {pwr_b:.0f} -> {pwr_a:.0f} W")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
