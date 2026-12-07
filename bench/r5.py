#!/usr/bin/env python3
"""R5 gate scorer: bounded host memory growth over the 1800 s soak.

R5 (pre-registered, docs/reviews/2026-12-02-release-path.md) says, for the cold
soak and the consecutive warm soak:

  * named_by_none_mb(t) and VmRSS/VmSwap sampled at <= 10 s over 0..1800 s;
  * B0 = median named_by_none_mb over [290, 310] s, end = median over
    [1780, 1800] s;
  * B0 <= 1024 MB; warm B_warm_0 <= B0 + 128 MB;
  * named_by_none_mb growth 300 -> 1800 s <= 256 MB;
  * VmRSS growth 300 -> 1800 s <= 512 MB;
  * tail OLS slope 1200 -> 1800 s: named <= 0.10 MB/s, VmRSS <= 0.20 MB/s;
  * VmSwap growth 0 -> 1800 s <= 64 MB;
  * 0 NV_ERR_NO_MEMORY;
  * no sample gap > 30 s, no spike > 512 MB above B0 after 300 s.

The named_by_none_mb series comes from the layer's own log line
("N MB of our use of M MB named by none of these", printed about every 5 s).
The RSS series comes from bench/r5-sample.sh.

Usage:
  bench/r5.py --log <game log> --samples <csv> [--json]
  bench/r5.py --self-test

Exit 0 = PASS, 1 = FAIL, 2 = bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from datetime import datetime, timezone

B0_MAX_MB = 1024.0
WARM_DELTA_MB = 128.0
STEADY_NAMED_MB = 256.0
STEADY_RSS_MB = 512.0
TAIL_NAMED_MBPS = 0.10
TAIL_RSS_MBPS = 0.20
SWAP_MB = 64.0
SPIKE_MB = 512.0
GAP_S = 30.0

BASE_WINDOW = (290.0, 310.0)
END_WINDOW = (1780.0, 1800.0)
STEADY_WINDOW = (300.0, 1800.0)
TAIL_WINDOW = (1200.0, 1800.0)

ANSI = re.compile(r"\x1b\[[0-9;]*m")
CENSUS = re.compile(r"(\d+) MB of our use of (\d+) MB named by none of these")
STAMP = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)")


def parse_stamp(text: str) -> float:
    """An ISO-8601 UTC stamp as epoch seconds (fractional seconds kept).

    Python 3.10's fromisoformat accepts only 3 or 6 fractional digits, so a
    stamp like ``…:17.0Z`` would raise there and silently drop the line.
    Normalise the fraction first; the tools must behave the same on the
    release runner as on a newer local Python.
    """
    text = text.replace("Z", "+00:00")
    m = re.search(r"\.(\d+)(?=\+|$)", text)
    if m and len(m.group(1)) not in (3, 6):
        frac = (m.group(1) + "000000")[:6]
        text = text[:m.start(1)] + frac + text[m.end(1):]
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def parse_census(log_text: str) -> list[tuple[float, float]]:
    """(t, named_by_none_mb) for every census line that carries a timestamp."""
    out: list[tuple[float, float]] = []
    for raw in log_text.splitlines():
        line = ANSI.sub("", raw)
        stamp = STAMP.search(line)
        m = CENSUS.search(line)
        if not stamp or not m:
            continue
        try:
            # group(1) is *our* use ("326 MB of our use of 893 MB named by
            # none of these"); group(2) is the whole pool the card counts as
            # named by none (~8.4 GB), which is dmon's fb figure, not the
            # layer's own memory. The summary writer and the R5 gate both use
            # group(1), so taking group(2) silently scored the pool instead.
            out.append((parse_stamp(stamp.group(1)), float(m.group(1))))
        except ValueError:
            continue
    return out


def run_start(text: str) -> float | None:
    """Epoch of the earliest stamped line: the run's own start.

    The first census trails the launch by a few seconds (a loader hook logs
    first), so anchoring the windows to the first census would shift every
    window by that gap. Both series are normalised to this one t0.
    """
    first = None
    for raw in text.splitlines():
        m = STAMP.search(ANSI.sub("", raw))
        if not m:
            continue
        try:
            t = parse_stamp(m.group(1))
        except ValueError:
            continue
        if first is None or t < first:
            first = t
    return first


def parse_samples(text: str) -> list[tuple[float, float, float]]:
    """(t_epoch, rss_kb, swap_kb) rows from r5-sample.sh; a header is skipped."""
    out: list[tuple[float, float, float]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(",")
        if len(parts) < 3:
            continue
        try:
            out.append((float(parts[0]), float(parts[1]), float(parts[2])))
        except ValueError:
            continue    # the "t_epoch,rss_kb,swap_kb,pss_kb" header
    return out


def median_between(series: list[tuple[float, float]], lo: float, hi: float) -> float | None:
    vals = [v for t, v in series if lo <= t <= hi]
    return statistics.median(vals) if vals else None


def ols_slope(series: list[tuple[float, float]], lo: float, hi: float) -> float | None:
    """Least-squares slope in units per second over [lo, hi]; None if < 2 points."""
    pts = [(t, v) for t, v in series if lo <= t <= hi]
    if len(pts) < 2:
        return None
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    mv = sum(v for _, v in pts) / n
    num = sum((t - mt) * (v - mv) for t, v in pts)
    den = sum((t - mt) ** 2 for t, _ in pts)
    return num / den if den else None


def max_gap(series: list[tuple[float, float]]) -> float:
    ts = sorted(t for t, _ in series)
    return max((b - a for a, b in zip(ts, ts[1:])), default=0.0)


def score(
    census: list[tuple[float, float]],
    samples: list[tuple[float, float, float]],
    warm: bool = False,
    b0_reference: float | None = None,
    t0: float | None = None,
) -> dict:
    """Apply every R5 threshold; return the numbers and a list of failures.

    `t0` is the run's start (see `run_start`). Omitted, it falls back to the
    first sample in the series, which is what the offline callers use.
    """
    census = [(t, v) for t, v in census]
    if not census:
        return {"pass": False, "failures": ["no census samples"], "metrics": {}}
    if t0 is None:
        t0 = min([t for t, _ in census] + [t for t, _, _ in samples] if samples else [t for t, _ in census])
    rel_census = [(t - t0, v) for t, v in census]
    rel_rss = [(t - t0, rss / 1024.0) for t, rss, _ in samples]
    rel_swap = [(t - t0, swap / 1024.0) for t, _, swap in samples]

    b0 = median_between(rel_census, *BASE_WINDOW)
    end_named = median_between(rel_census, *END_WINDOW)
    rss_base = median_between(rel_rss, *BASE_WINDOW)
    rss_end = median_between(rel_rss, *END_WINDOW)
    swap_first = rel_swap[0][1] if rel_swap else None
    swap_max = max((v for _, v in rel_swap), default=None)
    tail_named = ols_slope(rel_census, *TAIL_WINDOW)
    tail_rss = ols_slope(rel_rss, *TAIL_WINDOW)
    after = [(t, v) for t, v in rel_census if t >= STEADY_WINDOW[0]]
    spike = (max((v for _, v in after), default=None) - b0) if after and b0 is not None else None
    gap = max(max_gap(rel_census), max_gap(rel_rss) if rel_rss else 0.0)

    m = {
        "b0_mb": b0,
        "end_mb": end_named,
        "steady_named_mb": (end_named - b0) if None not in (b0, end_named) else None,
        "rss_b0_mb": rss_base,
        "rss_end_mb": rss_end,
        "steady_rss_mb": (rss_end - rss_base) if None not in (rss_base, rss_end) else None,
        "tail_named_mbps": tail_named,
        "tail_rss_mbps": tail_rss,
        "swap_growth_mb": (swap_max - swap_first) if None not in (swap_first, swap_max) else None,
        "max_spike_mb": spike,
        "max_gap_s": gap,
    }

    fails: list[str] = []
    if b0 is None:
        fails.append("no named_by_none_mb samples in [290, 310] s")
    elif b0 > B0_MAX_MB:
        fails.append(f"B0 {b0:.0f} MB > {B0_MAX_MB:.0f} MB")
    if warm and b0 is not None and b0_reference is not None and b0 > b0_reference + WARM_DELTA_MB:
        fails.append(f"warm B0 {b0:.0f} MB > cold B0 + {WARM_DELTA_MB:.0f} MB")
    if m["steady_named_mb"] is None:
        fails.append("no named_by_none_mb samples in [1780, 1800] s")
    elif m["steady_named_mb"] > STEADY_NAMED_MB:
        fails.append(f"named growth {m['steady_named_mb']:.0f} MB > {STEADY_NAMED_MB:.0f} MB")
    if m["steady_rss_mb"] is None:
        fails.append("no VmRSS samples in [290, 310] s / [1780, 1800] s")
    elif m["steady_rss_mb"] > STEADY_RSS_MB:
        fails.append(f"VmRSS growth {m['steady_rss_mb']:.0f} MB > {STEADY_RSS_MB:.0f} MB")
    if tail_named is None:
        fails.append("no named_by_none_mb samples in the tail window")
    elif tail_named > TAIL_NAMED_MBPS:
        fails.append(f"named tail slope {tail_named:.3f} MB/s > {TAIL_NAMED_MBPS:.2f} MB/s")
    if tail_rss is None:
        fails.append("no VmRSS samples in the tail window")
    elif tail_rss > TAIL_RSS_MBPS:
        fails.append(f"VmRSS tail slope {tail_rss:.3f} MB/s > {TAIL_RSS_MBPS:.2f} MB/s")
    if m["swap_growth_mb"] is None:
        fails.append("no VmSwap samples")
    elif m["swap_growth_mb"] > SWAP_MB:
        fails.append(f"VmSwap growth {m['swap_growth_mb']:.0f} MB > {SWAP_MB:.0f} MB")
    if spike is not None and spike > SPIKE_MB:
        fails.append(f"spike {spike:.0f} MB above B0 > {SPIKE_MB:.0f} MB")
    if gap > GAP_S:
        fails.append(f"sample gap {gap:.0f} s > {GAP_S:.0f} s")

    return {"pass": not fails, "failures": fails, "metrics": m}


def _series(seconds: int = 1800, step: int = 5, named_mbps: float = 0.05,
            rss_mbps: float = 0.10, base: float = 900.0,
            epoch: float = 1_766_000_000.0) -> tuple[list, list]:
    """Synthetic soak: a linear named_by_none_mb series and a matching RSS CSV.

    Both use the same epoch clock, as the real log and bench/r5-sample.sh do.
    """
    census, samples = [], []
    for t in range(0, seconds + 1, step):
        census.append((epoch + t, base + named_mbps * t))
        samples.append((epoch + float(t), (2000.0 + rss_mbps * t) * 1024.0, 0.0))
    return census, samples


def self_test() -> int:
    ok = 0

    def expect(name: str, result: dict, want: bool) -> None:
        nonlocal ok
        if result["pass"] is want:
            ok += 1
        else:
            print(f"FAIL: {name}: pass={result['pass']} want={want}: {result['failures']}", file=sys.stderr)

    # A slow, decelerating-enough leak passes every threshold.
    c, s = _series(named_mbps=0.05, rss_mbps=0.10)
    expect("slow growth passes", score(c, s), True)
    # The measured 0.9 MB/s / ~1.4 GB growth must fail.
    c, s = _series(named_mbps=0.9, rss_mbps=0.9)
    expect("observed 0.9 MB/s fails", score(c, s), False)
    # A gap in the named series is a fail even when growth is slow.
    c, s = _series()
    epoch = c[0][0]
    c = [(t, v) for t, v in c if not 400 <= t - epoch <= 500]
    expect("100 s gap fails", score(c, s), False)
    # A transient 600 MB spike after 300 s fails even if it comes back down.
    c, s = _series()
    epoch = c[0][0]
    c = [(t, v + (600.0 if t - epoch == 600 else 0.0)) for t, v in c]
    expect("600 MB spike fails", score(c, s), False)
    # A warm soak more than 128 MB above the cold baseline fails.
    c, s = _series()
    r = score(c, s, warm=True, b0_reference=700.0)
    expect("warm baseline above cold+128 fails", r, False)
    # Parsing: the real log form (ANSI + timestamp + census) round-trips, and
    # it must read OUR use (the first number), not the pool it sits in.
    row = ("\x1b[2m2026-12-02T22:52:08.523181Z\x1b[0m INFO pluto_gpu::host: "
           "330 MB of our use of 865 MB named by none of these")
    parsed = parse_census(row)
    if len(parsed) == 1 and parsed[0][1] == 330.0:
        ok += 1
    else:
        print(f"FAIL: census parse {parsed} (want 330.0 = our use, not 865.0 = the pool)",
              file=sys.stderr)
    # Parsing: a CSV header is skipped and rows are read.
    rows = parse_samples("t_epoch,rss_kb,swap_kb,pss_kb\n1766000000,1048576,0,900000\n1766000005,1050624,4,900100\n")
    if len(rows) == 2 and rows[1][1] == 1050624.0:
        ok += 1
    else:
        print(f"FAIL: sample parse {rows}", file=sys.stderr)

    # The windows are anchored to the run's start (the first stamped line),
    # not to the first census: a loader hook logs ~6.5 s before it on a real
    # run. Move the boundary and B0 must move too.
    text = ("2026-12-02T18:16:17.000Z  INFO hooks: hook applied\n"
            "2026-12-02T18:16:23.500Z  INFO host: 326 MB of our use of 893 MB named by none of these")
    first = run_start(text)
    if first is not None and abs(first - parse_stamp("2026-12-02T18:16:17.000Z")) < 1e-6:
        ok += 1
    else:
        print(f"FAIL: run_start {first} is not the earliest stamped line", file=sys.stderr)

    c = [(1_766_000_000.0 + t, 100.0 if t < 296 else 0.0) for t in range(0, 1801, 5)]
    s = [(1_766_000_000.0 + float(t), 2_048_000.0, 0.0) for t in range(0, 1801, 5)]
    anchored = score(c, s)["metrics"]["b0_mb"]
    shifted = score(c, s, t0=1_766_000_000.0 - 6.5)["metrics"]["b0_mb"]
    if (anchored, shifted) == (0.0, 100.0):
        ok += 1
    else:
        print(f"FAIL: t0 anchoring: first-census {anchored}, run-start {shifted} (want 0.0 and 100.0)",
              file=sys.stderr)
    print(f"r5.py: self-test {ok}/9")
    return 0 if ok == 9 else 1


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Score the R5 memory gate from a soak log.")
    ap.add_argument("--log", help="game log (or a file with the census lines)")
    ap.add_argument("--samples", help="CSV from bench/r5-sample.sh")
    ap.add_argument("--cold-b0", type=float, default=None,
                    help="cold-soak B0 in MB (needed to judge a warm soak)")
    ap.add_argument("--warm", action="store_true", help="this is the warm soak")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)

    if a.self_test:
        return self_test()
    if not a.log or not a.samples:
        ap.error("--log and --samples are required (or --self-test)")

    try:
        text = open(a.log, errors="replace").read()
        census = parse_census(text)
        samples = parse_samples(open(a.samples, errors="replace").read())
    except OSError as e:
        print(f"r5.py: {e}", file=sys.stderr)
        return 2
    if not census:
        print("r5.py: no census lines with timestamps in the log", file=sys.stderr)
        return 2

    r = score(census, samples, warm=a.warm, b0_reference=a.cold_b0, t0=run_start(text))
    if a.json:
        print(json.dumps(r, indent=2, default=lambda x: None if x is None else round(x, 3)))
    else:
        m = r["metrics"]
        for k, v in m.items():
            print(f"{k:20s} {'' if v is None else f'{v:.2f}'}")
        print("PASS" if r["pass"] else "FAIL")
        for f in r["failures"]:
            print(f"  - {f}")
    return 0 if r["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
