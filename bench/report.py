#!/usr/bin/env python3
"""report.py <bench-NAME.log.txt> [--skip N]

What a bench run measured, from the layer's log (colours taken out): the
frame rate and where a frame's time goes, the shaders and pipelines (made,
from the cache, missing), the queues (textures, submissions) and the card's
memory. bench.sh runs it at the end of a run; it also reads older logs.

The window measured: the frame reports in the world (more than 1,500 draws)
from the seventh on, about 30 s after the world is drawn, to the last; lines
of the log are counted in it by their time.
"""
import argparse
import bisect
import csv
import json
import math
import os
import random
import re
import statistics as st
import sys
import tempfile
import unittest
from datetime import datetime, timezone

TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)Z")
# Game logs stamp UTC with a trailing Z; `journalctl -o short-iso` stamps
# local time with an offset (-0800 or -08:00). Both are kept timezone-aware
# so lines from the two logs compare correctly on any host.
TS_ANY = re.compile(
    r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)(Z|[+-]\d\d:?\d\d)?")
# Kernel-log faults and the driver's early-warning line. A trimmed
# ctxBufPoolReserve precedes NV_ERR_NO_MEMORY, so it is counted separately.
DRIVER_ERROR = re.compile(
    r"NV_ERR_NO_MEMORY|NV_ERR_STATE_IN_USE|GspRmAlloc failed|Xid|"
    r"device removed|DEVICE_REMOVED|GPU HUNG|GPU hung|unhandled exception")
CTX_TRIM = re.compile(r"ctxBufPoolReserve")
NV_NO_MEMORY = re.compile(r"NV_ERR_NO_MEMORY")
# Pluto P-03 watched driver warning class: NVIDIA VA-space assertions
# (nvAssertFailedNoLog) and NVKMS GEM allocation failures near VRAM ceiling.
P03_ASSERT = re.compile(r"nvAssertFailedNoLog", re.IGNORECASE)
P03_GEM = re.compile(
    r"(?:NVKMS|nvidia-modeset|nv_drm)[^\n]*(?:GEM|alloc[^\n]*fail|Out of memory)|"
    r"GEM[^\n]*(?:alloc[^\n]*fail|failed)",
    re.IGNORECASE,
)
P03_WARN = re.compile(
    r"nvAssertFailedNoLog|"
    r"(?:NVKMS|nvidia-modeset|nv_drm)[^\n]*(?:GEM|alloc[^\n]*fail|Out of memory)|"
    r"GEM[^\n]*(?:alloc[^\n]*fail|failed)",
    re.IGNORECASE,
)
P03_WARN_VRAM_PCT_THRESHOLD = 93.0
P03_ASSERT_WINDOW_S = 60.0
P03_ASSERT_BURST_MIN = 3
P03_HARD_STOP_WARN_MIN = 10
DEFAULT_VRAM_TOTAL_MB = 12227.0
CARD_PEAK = re.compile(r"card memory \d+ MB before -> (\d+) of \d+ MB at most")
# bench.sh prints `== memory` and the shader-cache table AFTER it invokes
# report.py. These lines are therefore only available to a post-hoc score or
# the g1stress arm-end hook, never to bench.sh's own report call.
RAM_LINE = re.compile(r"RAM free\s+(\d+) MB before -> (\d+) MB at least;\s*"
                      r"swap in use\s+(\d+) MB at most")
CARD_LINE = re.compile(r"card memory\s+(\d+) MB before -> (\d+)"
                       r"(?:\s+of\s+(\d+) MB at most)?(?:\s+\((\d+) %\))?")
DRV_LINE = re.compile(r"driver errors\s+(\d+)")
DRIVER_CACHE_LINE = re.compile(r"^\s*driver\s+(\d+) -> (\d+) \(([+-]?\d+)\)", re.M)


def stamp(line):
    m = TS.match(line)
    return datetime.fromisoformat(m.group(1)).timestamp() if m else None


def any_stamp(line):
    """Absolute epoch seconds from a game-log line (UTC, `Z`) or a journalctl
    short-iso kernel line (local time with an offset). A stamp with neither
    is taken as local time, like nvidia-smi's (vram_stamp)."""
    m = TS_ANY.match(line)
    if not m:
        return None
    when, zone = m.group(1), m.group(2)
    if zone == "Z":
        zone = "+00:00"
    elif zone and ":" not in zone:
        zone = zone[:3] + ":" + zone[3:]
    return datetime.fromisoformat(when + (zone or "")).timestamp()


def vram_stamp(text):
    """Stamp from `nvidia-smi --query-gpu=timestamp,...` (no timezone).

    nvidia-smi writes `2026/11/30 07:09:12.529` (slashes, milliseconds);
    older captures and hand-made CSVs use dashes or `T`. The fraction is
    dropped: samples are seconds apart, so it changes no gap or peak.
    """
    text = text.strip().split(".", 1)[0]
    for pattern in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
                    "%Y/%m/%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, pattern).timestamp()
        except ValueError:
            pass
    return None


def parse_vram_csv(path):
    """Read a timestamped `nvidia-smi ... -l N` memory log as (ts, used_mb)."""
    rows = []
    with open(path, encoding="utf-8", errors="replace", newline="") as fh:
        for r in csv.reader(fh):
            if len(r) < 2:
                continue
            t = vram_stamp(r[0])
            v = num(r"([0-9]+)", r[1], int)
            if t is not None and v is not None:
                rows.append((t, v))
    return rows


def first_stamp(lines):
    """Timestamp of the first stamped line, or None."""
    for l in lines:
        t = any_stamp(l)
        if t is not None:
            return t
    return None


def _vram_pct_at(ts, sorted_vram_rows, total_mb, fallback_pct):
    """VRAM utilization (%) near `ts`, or run-peak fallback when timestamps do not overlap.

    Uses the nearest nvidia-smi sample within +/- 60 s when timestamped VRAM
    rows overlap the kernel log epoch; otherwise falls back to `fallback_pct`
    (peak VRAM % from vram_rows, CARD_PEAK, or console log). Returns None if
    VRAM is completely unrecorded.
    """
    if sorted_vram_rows and total_mb and total_mb > 0:
        times = [row_t for row_t, _ in sorted_vram_rows]
        idx = bisect.bisect_left(times, ts)
        best_gap = None
        best_mb = None
        for cand in (idx - 1, idx):
            if 0 <= cand < len(sorted_vram_rows):
                gap = abs(sorted_vram_rows[cand][0] - ts)
                if best_gap is None or gap < best_gap:
                    best_gap = gap
                    best_mb = sorted_vram_rows[cand][1]
        if best_gap is not None and best_gap <= P03_ASSERT_WINDOW_S:
            return (float(best_mb) / float(total_mb)) * 100.0
    return fallback_pct


def _has_p03_assert_burst(
    assert_times,
    sorted_vram_rows,
    total_mb,
    fallback_pct,
    window_s=P03_ASSERT_WINDOW_S,
    min_count=P03_ASSERT_BURST_MIN,
    vram_pct_threshold=P03_WARN_VRAM_PCT_THRESHOLD,
):
    """True if >= `min_count` stamped nvAssertFailedNoLog events fall in any `window_s`
    sliding window while VRAM utilization is >= `vram_pct_threshold`.

    Undated lines are excluded before calling this helper so missing timestamps
    are never silently placed inside a burst window.
    """
    high_vram_ts = []
    for ts in sorted(assert_times):
        pct_val = _vram_pct_at(ts, sorted_vram_rows, total_mb, fallback_pct)
        if pct_val is not None and pct_val >= vram_pct_threshold:
            high_vram_ts.append(ts)
    left = 0
    for right, t_r in enumerate(high_vram_ts):
        while t_r - high_vram_ts[left] > window_s:
            left += 1
        if right - left + 1 >= min_count:
            return True
    return False


def parse_g1(
    lines,
    kernel_lines=None,
    stalls=None,
    vram_rows=None,
    console_mem=None,
    vram_total_mb=DEFAULT_VRAM_TOTAL_MB,
):
    """G1 stress-gate metrics, from whatever of the three logs was supplied.

    `lines` is the game log; `vram_rows` is a timestamped nvidia-smi CSV;
    `kernel_lines` is a journalctl/plain kernel log; `stalls` comes from
    parse_stalls(). Missing inputs give None (printed as "not recorded"), so a
    short run never fakes a pass.

    `time_to_first_driver_error_s` counts from the run's first log line, not
    from the first measured frame: an arm that dies before seven in-world
    reports still records its fault instead of reporting "none".
    """
    vram_rows = vram_rows or []
    kernel_lines = kernel_lines or []
    out = {
        "stalls_over_2s": None,
        "stalls_over_2s_longest_s": None,
        "time_to_first_driver_error_s": None,
        "vram_peak_mb": None,
        "vram_minutes_over_11004": None,
        "ctxBufPoolReserve_trims": 0,
        "p03_warn_count": 0,
        "p03_warn_void": False,
        "p03_hard_stop": False,
        "no_room_pct": None,
    }
    if stalls is not None:
        out["stalls_over_2s"] = stalls.get("stalls_over_2s")
        out["stalls_over_2s_longest_s"] = stalls.get("stalls_over_2s_longest_s")
    base = first_stamp(lines) or first_stamp(kernel_lines)
    err_times = []
    for src in (kernel_lines, lines):
        for l in src:
            if not DRIVER_ERROR.search(l):
                continue
            t = any_stamp(l)
            if t is not None and base is not None and t >= base:
                err_times.append(t - base)
    if err_times:
        out["time_to_first_driver_error_s"] = round(min(err_times), 1)
    # A whole-round kernel log may hold an earlier arm's trim; only lines from
    # this run's first stamp (or undated lines) count.
    trims = 0
    for src in (kernel_lines, lines):
        for l in src:
            if not CTX_TRIM.search(l):
                continue
            t = any_stamp(l)
            if t is not None and base is not None and t < base:
                continue
            trims += 1
    out["ctxBufPoolReserve_trims"] = trims
    nv_no_mem = 0
    for src in (kernel_lines, lines):
        for l in src:
            if not NV_NO_MEMORY.search(l):
                continue
            t = any_stamp(l)
            if t is not None and base is not None and t < base:
                continue
            nv_no_mem += 1
    # Count Pluto P-03 VA-space assertions and NVKMS GEM allocation failures
    # with the same run-start timestamp guard used for ctxBufPoolReserve.
    # Undated lines still count toward p03_warn_count and GEM failures, but
    # are never silently treated as falling inside the 60 s assert burst window.
    p03_warns = 0
    p03_gem_failures = 0
    p03_assert_times = []
    for src in (kernel_lines, lines):
        for l in src:
            if not P03_WARN.search(l):
                continue
            t = any_stamp(l)
            if t is not None and base is not None and t < base:
                continue
            p03_warns += 1
            if P03_GEM.search(l):
                p03_gem_failures += 1
            if P03_ASSERT.search(l) and t is not None:
                p03_assert_times.append(t)
    out["p03_warn_count"] = p03_warns
    peak = max((v for _, v in vram_rows), default=None)
    if peak is None:
        vals = [num(CARD_PEAK.pattern, l, int) for l in lines]
        vals = [v for v in vals if v is not None]
        peak = max(vals) if vals else None
    out["vram_peak_mb"] = peak
    samples = sorted(vram_rows) if vram_rows else []
    eff_vram_peak_mb = (
        peak
        if peak is not None
        else (console_mem.get("console_vram_peak_mb") if console_mem else None)
    )
    eff_vram_total_mb = (
        (console_mem.get("console_vram_total_mb") if console_mem else None)
        or vram_total_mb
    )
    fallback_vram_pct = derive_vram_peak_pct(
        eff_vram_peak_mb, mem=console_mem, vram_total_mb=vram_total_mb
    )
    out["p03_warn_void"] = bool(
        p03_gem_failures > 0
        or _has_p03_assert_burst(
            p03_assert_times, samples, eff_vram_total_mb, fallback_vram_pct
        )
    )
    out["p03_hard_stop"] = bool(
        p03_warns >= P03_HARD_STOP_WARN_MIN or trims > 0 or nv_no_mem > 0
    )
    if samples:
        gaps = [b[0] - a[0] for a, b in zip(samples, samples[1:])
                if 0 < b[0] - a[0] < 120]
        step = st.median(gaps) if gaps else 5.0
        over = 0.0
        for i, (t, v) in enumerate(samples):
            if v > 11004:
                gap = samples[i + 1][0] - t if i + 1 < len(samples) else step
                over += gap if 0 < gap < 120 else step
        out["vram_minutes_over_11004"] = round(over / 60.0, 2)
    room = [l for l in lines if "the texture queue's room:" in l]
    if room:
        out["no_room_pct"] = round(100.0 * sum("no room" in l for l in room) / len(room), 2)
    return out


def num(rx, line, cast=float):
    m = re.search(rx, line)
    return cast(m.group(1)) if m else None


def med(v):
    return st.median(v) if v else float("nan")


def pct(v, p):
    """The p-th percentile (0-100) of v, by nearest rank."""
    if not v:
        return float("nan")
    s = sorted(v)
    return s[min(len(s) - 1, max(0, round(p / 100 * (len(s) - 1))))]


def row(label, value, note=""):
    print(f"  {label:<22}{value}{('   ' + note) if note else ''}")


def parse_log(path, skip=6):
    """Parse a bench log into structured metrics (or None if too short)."""
    lines = open(path, errors="replace").read().splitlines()
    fps_lines = [(i, l) for i, l in enumerate(lines) if " fps, " in l and "draws/frame" in l]
    big = [(i, l) for i, l in fps_lines if (num(r"(\d+) draws/frame", l, int) or 0) > 1500]
    if len(big) <= skip:
        return None
    first_i = big[skip][0]
    world = [l for i, l in fps_lines if i >= first_i]
    t0, t1 = stamp(lines[first_i]), stamp(world[-1])
    if t0 is None or t1 is None:
        return None
    inside = [l for l in lines if (t := stamp(l)) is not None and t0 <= t <= t1]
    before = [l for l in lines[:first_i]]
    secs = max(t1 - t0, 1.0)

    def series(rx, src=world, cast=float):
        return [v for l in src if (v := num(rx, l, cast)) is not None]

    fps = series(r"([0-9.]+) fps,")
    gpu = series(r"; ([0-9.]+) on the GPU")
    pm = r"made=(\d+) loaded=(\d+) started_early=(\d+)"
    pw = [tuple(map(int, m.groups())) for l in inside if (m := re.search(pm, l))]
    pb = [tuple(map(int, m.groups())) for l in before if (m := re.search(pm, l))]
    made_measured = (pw[-1][0] - (pb[-1][0] if pb else 0)) if pw else None
    tw = series(r"(\d+) waiting, \d+ passed over")

    room = [l for l in inside if "the texture queue's room:" in l]
    no_room_pct = round(100.0 * sum("no room" in l for l in room) / len(room), 2) if room else None

    def clean(v):
        return None if (isinstance(v, float) and math.isnan(v)) else v

    preparing_ms = clean(round(med(series(r"[(]([0-9.]+) preparing")), 2))
    copy_back_ms = clean(round(med(series(r"([0-9.]+) copying back")), 2))
    cpu_work_ms = (
        round(preparing_ms + copy_back_ms, 2)
        if (preparing_ms is not None and copy_back_ms is not None)
        else None
    )

    return {
        "log": str(path),
        "reports": len(world),
        "secs": round(secs, 1),
        "fps_median": clean(round(med(fps), 2)) if fps else None,
        "fps_p10": clean(round(pct(fps, 10), 2)) if fps else None,
        "fps_min": clean(round(min(fps), 2)) if fps else None,
        "ms_frame_median": clean(round(med(series(r"([0-9.]+) ms/frame")), 2)),
        "preparing_ms": preparing_ms,
        "copies_ms": clean(round(med(series(r"copies ([0-9.]+) ms")), 2)),
        "textures_ms": clean(round(med(series(r"textures ([0-9.]+) ms")), 2)),
        "gpu_ms": clean(round(med(gpu), 2)) if gpu else None,
        "gpu_spikes": sum(1 for g in gpu if g > 60),
        "copy_back_ms": copy_back_ms,
        "cpu_work_ms": cpu_work_ms,
        "textures_waiting_median": clean(round(med(tw), 1)) if tw else None,
        "no_room_pct": no_room_pct,
        "pipelines_made_measured": made_measured,
        "fps_series": fps,
    }


def paired_ci(csv_paths, resamples=2000, seed=20261130):
    """95% bootstrap CI of the median across paired arm CSVs (G0 method).

    Each CSV contributes one arm; resample arms with replacement, then take
    the mean of their per-arm medians. Requires >= 2 arms. No GPU involved.
    """
    if len(csv_paths) < 2:
        return None
    rng = random.Random(seed)
    meds = []
    for path in csv_paths:
        ft = parse_frametimes(path)
        if not ft or not ft.get("ft_median_ms"):
            return None
        meds.append(ft["ft_median_ms"])
    boot = []
    n = len(meds)
    for _ in range(resamples):
        sample = [meds[rng.randrange(n)] for _ in range(n)]
        boot.append(sum(sample) / n)
    boot.sort()
    lo = boot[int(0.025 * (len(boot) - 1))]
    hi = boot[int(0.975 * (len(boot) - 1))]
    return {
        "arms": len(csv_paths),
        "median_ms": round(sum(meds) / n, 2),
        "ci95_low_ms": round(lo, 2),
        "ci95_high_ms": round(hi, 2),
    }


def read_frametime_values(csv_path):
    """Every positive per-frame time (ms) in a MangoHud or plain CSV, in order."""
    values = []
    with open(csv_path, encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh)
        ft_col = None
        for r in reader:
            if not r:
                continue
            lowered = [c.strip().lower() for c in r]
            if ft_col is None:
                if "frametime" in lowered:
                    ft_col = lowered.index("frametime")
                continue
            if ft_col < len(r):
                try:
                    v = float(r[ft_col])
                except ValueError:
                    continue
                if math.isfinite(v) and v > 0.0:
                    values.append(v)
    return values


def parse_stalls(csv_path):
    """G1 stalls: frames over 2 s, count and longest, from the same CSV.

    Unlike the G0 statistics this keeps frames of 10 s and more: the freezes
    this gate is for are multi-second, and dropping them would hide the worst
    stall. A CSV with no frame rows gives None ("not recorded").
    """
    values = read_frametime_values(csv_path)
    if not values:
        return None
    stalls = [v for v in values if v > 2000.0]
    return {
        "stalls_over_2s": len(stalls),
        "stalls_over_2s_longest_s": round(max(stalls, default=0.0) / 1000.0, 2),
    }


def parse_frametimes(csv_path, warmup_s=120.0):
    """Parse per-frame frametimes (ms) from a MangoHud or plain CSV file.

    G0 metrics: share of frames over 34 ms, and hitches over 100 ms in the
    steady part of a run (the first `warmup_s` seconds are excluded by
    accumulated frame time, since MangoHud has no separate time column).
    """
    # A row of 10 s or more is a freeze (or a bogus row); the G0 percentiles
    # stay comparable with earlier rounds, parse_stalls counts those rows.
    frametimes = [v for v in read_frametime_values(csv_path) if v < 10000.0]
    if not frametimes:
        return None
    p50 = med(frametimes)
    p95 = pct(frametimes, 95)
    p99 = pct(frametimes, 99)
    p999 = pct(frametimes, 99.9)
    steady, elapsed = [], 0.0
    for ft in frametimes:
        elapsed += ft / 1000.0
        if elapsed >= warmup_s:
            steady.append(ft)
    steady_p99 = pct(steady, 99)
    return {
        "csv": str(csv_path),
        "frames": len(frametimes),
        "ft_median_ms": round(p50, 2),
        "ft_p95_ms": round(p95, 2),
        "ft_p99_ms": round(p99, 2),
        "ft_p999_ms": round(p999, 2),
        "ft_max_ms": round(max(frametimes), 2),
        "fps_1pct_low": round(1000.0 / p99, 2) if p99 > 0 else None,
        "fps_01pct_low": round(1000.0 / p999, 2) if p999 > 0 else None,
        "warmup_s": warmup_s,
        "frames_after_warmup": len(steady),
        "pct_frames_over_34ms": round(
            100.0 * sum(1 for ft in frametimes if ft > 34.0) / len(frametimes), 2),
        "hitches_over_50ms_after_warmup": sum(1 for ft in steady if ft > 50.0),
        "hitches_over_60ms_after_warmup": sum(1 for ft in steady if ft > 60.0),
        "hitches_over_100ms_after_warmup": sum(1 for ft in steady if ft > 100.0),
        "fps_1pct_low_after_warmup": (
            round(1000.0 / steady_p99, 2) if steady_p99 > 0 else None),
    }


def print_g1(g1):
    """The G1 stress-gate block (text mode). Missing inputs say so."""
    print("== G1 stress gate")

    def shown(v, unit=""):
        return "not recorded" if v is None else f"{v}{unit}"

    row("stalls over 2 s", shown(g1["stalls_over_2s"]),
        f"longest {shown(g1['stalls_over_2s_longest_s'], ' s')}")
    row("first driver error", shown(g1["time_to_first_driver_error_s"], " s"),
        "seconds after the run's first log line; none = no fault seen")
    row("VRAM peak", shown(g1["vram_peak_mb"], " MB"), "gate: <= 11004 MB")
    row("VRAM over 11004", shown(g1["vram_minutes_over_11004"], " min"))
    row("ctxBufPoolReserve", str(g1["ctxBufPoolReserve_trims"]),
        "early warning before NV_ERR")
    print(
        f"  P-03 warnings: {g1['p03_warn_count']} "
        f"(void={int(bool(g1.get('p03_warn_void')))}, "
        f"hard={int(bool(g1.get('p03_hard_stop')))})"
    )
    row("no room", shown(g1["no_room_pct"], " %"), "gate: < 25 %")


def derive_vram_peak_pct(vram_peak_mb, mem=None, vram_total_mb=DEFAULT_VRAM_TOTAL_MB):
    """Derive Pluto VRAM peak percentage from peak MB and console/default total."""
    mem = mem or {}
    if vram_peak_mb is None:
        pct_val = mem.get("console_vram_peak_pct")
        return round(float(pct_val), 2) if pct_val is not None else None
    total = mem.get("console_vram_total_mb") or vram_total_mb
    if not total or total <= 0:
        return None
    return round((float(vram_peak_mb) / float(total)) * 100.0, 2)


def shown(v, unit=""):
    """A value for a text row; missing inputs say so instead of faking a pass."""
    return "not recorded" if v is None else f"{v}{unit}"


def parse_console(path):
    """Peak RAM/swap and the card line from bench.sh's console log.

    `bench.sh` prints `== memory` after it runs report.py, so this is only
    usable post-hoc (or from the g1stress arm-end hook). Returns None when
    there is no file or no memory line, so `memory` stays out of the JSON.
    The console card line is a separate `console_*` field: the nvidia-smi CSV
    remains the source of `g1.vram_peak_mb`.
    """
    if not path or not os.path.isfile(path):
        return None
    with open(path, errors="replace") as fh:
        text = fh.read()
    out = {
        "ram_before_mb": None,
        "ram_low_mb": None,
        "ram_peak_used_mb": None,
        "swap_peak_mb": None,
        "console_vram_before_mb": None,
        "console_vram_peak_mb": None,
        "console_vram_total_mb": None,
        "console_vram_peak_pct": None,
        "console_driver_errors": None,
        "driver_cache_growth_mb": None,
    }
    found = False
    if m := RAM_LINE.search(text):
        before, low, swap = (int(x) for x in m.groups())
        out["ram_before_mb"], out["swap_peak_mb"] = before, swap
        # 999999 is bench.sh's "no sample was taken" initial value.
        if 0 < low < 999999:
            out["ram_low_mb"] = low
            if before > 0:
                out["ram_peak_used_mb"] = before - low
        found = True
    if m := CARD_LINE.search(text):
        out["console_vram_before_mb"] = int(m.group(1))
        out["console_vram_peak_mb"] = int(m.group(2))
        out["console_vram_total_mb"] = int(m.group(3)) if m.group(3) else None
        out["console_vram_peak_pct"] = int(m.group(4)) if m.group(4) else None
        found = True
    if m := DRV_LINE.search(text):
        out["console_driver_errors"] = int(m.group(1))
        found = True
    if m := DRIVER_CACHE_LINE.search(text):
        out["driver_cache_growth_mb"] = int(m.group(3))
        found = True
    return out if found else None


def print_memory(mem):
    """Text form of the optional console-memory block."""
    print("== memory (console)")
    row("peak RAM used", shown(mem["ram_peak_used_mb"], " MB"),
        f"{shown(mem['ram_low_mb'], ' MB')} free at least, from "
        f"{shown(mem['ram_before_mb'], ' MB')}")
    row("peak swap", shown(mem["swap_peak_mb"], " MB"))
    row("card (console)", shown(mem["console_vram_peak_mb"], " MB"),
        f"peak of {shown(mem['console_vram_total_mb'], ' MB')} "
        f"({shown(mem['console_vram_peak_pct'], ' %')})")
    row("driver errors", shown(mem["console_driver_errors"]))
    n = mem["console_driver_errors"]
    if isinstance(n, int) and n > 0:
        # Fail closed: a driver error makes the arm a FAULT, not a row
        # (F-0146). bench.sh writes the sentinel and exits 4 on the same
        # count; this line keeps the report from ever reading as a clean arm.
        row("arm verdict", f"FAULT: driver errors {n}; not a row")
        print(f"report.py: FAULT: driver errors {n}; this arm is not a row", file=sys.stderr)


def paired_ab(arms, metric_rules=None, min_secs=480):
    """Decide an alternating A/B from (label, report.py --json summary) pairs.

    Pairs are consecutive: (0,1), (2,3), (4,5); d = B - A. Pure function: no
    files, no GPU, no environment. Rules are the pre-registered D2
    zero-regression bounds (fps >= -1.0, 1% low >= -2.0 with -1..-2 only a
    soft flag, preparing and copy-back <= +1.0 ms). A raw `made=` count is
    NOT an invalidator on this build: arm 1 of C made 2034 pipelines with a
    flat driver cache; only a one-sided burden with a matching spike/hitch
    difference drops a pair.
    """
    rules = metric_rules or {
        "fps": {"unit": "fps",
                "pass": lambda d: d >= -1.0 - 1e-9,
                "fail": lambda d: d < -1.0 - 1e-9},
        "low1": {"unit": "fps",
                 "pass": lambda d: d >= -2.0 - 1e-9,
                 "soft": lambda d: -2.0 - 1e-9 <= d < -1.0 - 1e-9,
                 "fail": lambda d: d < -2.0 - 1e-9},
        "preparing": {"unit": "ms",
                      "pass": lambda d: d <= 1.0 + 1e-9,
                      "fail": lambda d: d > 1.0 + 1e-9},
        "copyback": {"unit": "ms",
                     "pass": lambda d: d <= 1.0 + 1e-9,
                     "fail": lambda d: d > 1.0 + 1e-9},
    }

    def value(s, metric):
        if not isinstance(s, dict) or "error" in s:
            return None
        if metric == "fps":
            return s.get("fps_median")
        if metric == "low1":
            ft = s.get("frametimes") or {}
            a = ft.get("fps_1pct_low_after_warmup")
            return a if a is not None else ft.get("fps_1pct_low")
        if metric == "preparing":
            return s.get("preparing_ms")
        if metric == "copyback":
            return s.get("copy_back_ms")
        return None

    def context(s, *path):
        cur = s if isinstance(s, dict) else None
        for p in path:
            cur = cur.get(p) if isinstance(cur, dict) else None
        return cur

    swap_vals = [context(s, "memory", "swap_peak_mb") for _, s in arms]
    known = [v for v in swap_vals if v is not None]
    swap_med = st.median(known) if known else None
    g1_seen = any(isinstance(s.get("g1"), dict) for _, s in arms if isinstance(s, dict))
    diff_rows, dropped = [], []
    for pair_i, i in enumerate(range(0, len(arms) - 1, 2), 1):
        (la, sa), (lb, sb) = arms[i], arms[i + 1]
        reasons = []
        for label, s in ((la, sa), (lb, sb)):
            if not isinstance(s, dict) or "error" in s:
                reasons.append(f"{label} has no measured reports")
                continue
            if min_secs and (s.get("secs") or 0) < min_secs:
                reasons.append(f"{label} arm shorter than {min_secs} s")
            growth = context(s, "memory", "driver_cache_growth_mb")
            if growth is not None and growth > 100:
                reasons.append(f"{label} driver cache grew +{growth} MB")
            if g1_seen:
                g1 = s.get("g1") or {}
                if g1.get("ctxBufPoolReserve_trims", 0) or g1.get("time_to_first_driver_error_s") is not None:
                    reasons.append(f"{label} driver fault in g1")
            sw = context(s, "memory", "swap_peak_mb")
            if swap_med is not None and sw is not None and sw > swap_med + 2048:
                reasons.append(f"{label} swap {sw} MB > median + 2048")
        ma = sa.get("pipelines_made_measured") if isinstance(sa, dict) else None
        mb = sb.get("pipelines_made_measured") if isinstance(sb, dict) else None
        if isinstance(ma, int) and isinstance(mb, int) and min(ma, mb) > 0:
            if abs(ma - mb) > 2 * min(ma, mb):
                a_sp = sa.get("gpu_spikes") or 0
                b_sp = sb.get("gpu_spikes") or 0
                a_h = (sa.get("frametimes") or {}).get("hitches_over_100ms_after_warmup") or 0
                b_h = (sb.get("frametimes") or {}).get("hitches_over_100ms_after_warmup") or 0
                if abs(a_sp - b_sp) + abs(a_h - b_h) >= 2:
                    reasons.append(f"one-sided pipeline burden {ma} vs {mb} with a spike/hitch difference")
        if reasons:
            dropped.append({"pair": pair_i, "reason": "; ".join(reasons)})
            continue
        diff_rows.append({
            m: (value(sb, m) - value(sa, m)
                if value(sa, m) is not None and value(sb, m) is not None else None)
            for m in rules
        })

    metrics = {}
    for metric, rule in rules.items():
        diffs = [r[metric] for r in diff_rows]
        present = [d for d in diffs if d is not None]
        if not present or len(present) < len(diffs):
            verdict, middle = "undecided", None
        else:
            middle = round(st.median(present), 3)
            # The decision is on the median diff, not the worst pair: open-world
            # noise makes a single pair able to breach a bound without a signal.
            if rule["fail"](middle):
                verdict = "fail"
            elif rule.get("soft") and rule["soft"](middle):
                verdict = "soft"
            elif rule["pass"](middle):
                verdict = "pass"
            else:
                verdict = "undecided"
        metrics[metric] = {"diffs": diffs, "median": middle,
                           "verdict": verdict, "unit": rule["unit"]}

    underpowered = len(diff_rows) < 3
    if not diff_rows:
        overall = "INCONCLUSIVE"
    elif any(m["verdict"] == "fail" for m in metrics.values()):
        overall = "FAIL"
    elif any(m["verdict"] == "undecided" for m in metrics.values()):
        overall = "INCONCLUSIVE"
    elif underpowered and any(m["verdict"] == "soft" for m in metrics.values()):
        overall = "INCONCLUSIVE"
    else:
        overall = "PASS"

    ctx = {}
    for name, path in (("fps_p10", ("fps_p10",)),
                       ("ms_frame", ("ms_frame_median",)),
                       ("gpu_ms", ("gpu_ms",)),
                       ("textures_waiting", ("textures_waiting_median",)),
                       ("ram_low_mb", ("memory", "ram_low_mb")),
                       ("swap_peak_mb", ("memory", "swap_peak_mb")),
                       ("vram_peak_mb", ("g1", "vram_peak_mb"))):
        vals = [context(s, *path) for _, s in arms]
        ctx[name] = vals if any(v is not None for v in vals) else [None] * len(arms)
    # A plain ab.sh round has no --kernel-log, so g1 is absent: fall back to
    # the console's card line rather than reporting an absent VRAM peak.
    if not any(v is not None for v in ctx["vram_peak_mb"]):
        ctx["vram_peak_mb"] = [context(s, "memory", "console_vram_peak_mb") for _, s in arms]

    return {
        "arm_pairs": [[la, lb] for (la, _), (lb, _) in zip(arms[0::2], arms[1::2])],
        "pairs_used": len(diff_rows),
        "dropped": dropped,
        "underpowered": underpowered,
        "driver_fault_check": "per-arm g1" if g1_seen else "round-guard+journal only",
        "metrics": metrics,
        "context": ctx,
        "verdict": overall,
    }


def parse_flash(path):
    """Parse flash-<label>.txt lines: '<a> <b> flash X % stand-in Y %'."""
    if not path or not os.path.isfile(path):
        return None
    rows = []
    with open(path, errors="replace") as fh:
        for line in fh:
            m = re.search(r"(\S+)\s+(\S+)\s+flash\s+([0-9.]+)\s+%\s+stand-in\s+([0-9.]+)\s+%", line)
            if m:
                rows.append({
                    "a": m.group(1),
                    "b": m.group(2),
                    "flash_pct": float(m.group(3)),
                    "standin_pct": float(m.group(4)),
                })
    if not rows:
        return None
    return {
        "pairs": len(rows),
        "flash_max_pct": max(r["flash_pct"] for r in rows),
        "standin_max_pct": max(r["standin_pct"] for r in rows),
        "pairs_over_1pct": sum(1 for r in rows if r["flash_pct"] >= 1.0),
        "rows": rows,
    }


def parse_flicker(path):
    """Parse flicker-<label>.txt: '<video> frames N flashes M blocks K worst x,y (n)'."""
    if not path or not os.path.isfile(path):
        return None
    with open(path, errors="replace") as fh:
        text = fh.read()
    m = re.search(r"frames\s+(\d+)\s+flashes\s+(\d+)\s+blocks\s+(\d+)\s+worst\s+(\S+)\s+\((\d+)\)", text)
    if not m:
        return None
    return {
        "frames": int(m.group(1)),
        "flashes": int(m.group(2)),
        "blocks": int(m.group(3)),
        "worst": m.group(4),
        "worst_count": int(m.group(5)),
    }


def _blob_overlaps(a, b):
    return (a["x"] < b["x"] + b["w"] and a["x"] + a["w"] > b["x"]
            and a["y"] < b["y"] + b["h"] and a["y"] + a["h"] > b["y"])


def _shot_label(shot_name):
    base = os.path.basename(shot_name)
    stem = os.path.splitext(base)[0]
    m = re.search(r"-(look\d+)", stem)
    return m.group(1) if m else "default"


def parse_regions(path):
    """Parse regions-<label>.jsonl emitted by `blackcheck.py --regions --json`."""
    if not path or not os.path.isfile(path):
        return None
    rows = []
    with open(path, errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    if not rows:
        return None
    by_label = {}
    for row_obj in rows:
        by_label.setdefault(_shot_label(row_obj.get("shot", "")), []).append(row_obj)
    persistent = 0
    for group in by_label.values():
        for prev, curr in zip(group, group[1:]):
            for key in ("dark_blobs", "red_blobs"):
                for b in curr.get(key, []):
                    if any(_blob_overlaps(b, p) for p in prev.get(key, [])):
                        persistent += 1
    return {
        "shots": len(rows),
        "dark_max_pct": max((r.get("dark_max_pct", 0.0) for r in rows), default=0.0),
        "red_max_pct": max((r.get("red_max_pct", 0.0) for r in rows), default=0.0),
        "persistent_blobs": persistent,
        "new_dark_max_pct": max((r.get("new_dark_pct", 0.0) for r in rows), default=0.0),
        "new_red_max_pct": max((r.get("new_red_pct", 0.0) for r in rows), default=0.0),
    }


def parse_g1b(regions_log=None, flash_log=None, flicker_log=None):
    """Combine G1b picture detectors into an additive summary block."""
    regions = parse_regions(regions_log)
    flash = parse_flash(flash_log)
    flicker = parse_flicker(flicker_log)
    if regions is None and flash is None and flicker is None:
        return None
    flags = []
    if flash is not None:
        if flash["standin_max_pct"] > 0.5:
            flags.append("standin_over_0.5pct")
        if flash["flash_max_pct"] >= 1.0:
            flags.append("flash_over_1pct")
    if regions is not None:
        if regions["dark_max_pct"] >= 1.5:
            flags.append("dark_blob_over_1.5pct")
        if regions["red_max_pct"] >= 0.8:
            flags.append("red_blob_over_0.8pct")
    if flicker is not None and flicker["flashes"] > 0:
        flags.append("flicker_detected")
    persistent = regions["persistent_blobs"] if regions is not None else 0
    if persistent > 0 or len(flags) >= 2:
        verdict = "picture-flagged"
    elif len(flags) == 1:
        verdict = "picture-look"
    else:
        verdict = "picture-clean"
    return {
        "regions": regions,
        "flash": flash,
        "flicker": flicker,
        "flags": flags,
        "persistent_blobs": persistent,
        "verdict": verdict,
    }


def print_g1b(g1b):
    """Text block for G1b picture detectors."""
    print("== G1b picture")
    row("verdict", g1b["verdict"], f"flags={','.join(g1b['flags']) or 'none'}")
    if g1b["regions"] is not None:
        r = g1b["regions"]
        row("regions", f"{r['shots']} shots, dark max {r['dark_max_pct']:.1f} %, red max {r['red_max_pct']:.1f} %",
            f"persistent blobs: {r['persistent_blobs']}")
    if g1b["flash"] is not None:
        f = g1b["flash"]
        row("flash/stand-in", f"flash max {f['flash_max_pct']:.2f} %, stand-in max {f['standin_max_pct']:.2f} %",
            f"{f['pairs']} pairs")
    if g1b["flicker"] is not None:
        fl = g1b["flicker"]
        row("flicker", f"{fl['flashes']} flashes, {fl['blocks']} blocks", f"worst {fl['worst']} ({fl['worst_count']})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log", nargs="?")
    ap.add_argument("--skip", type=int, default=6, help="world frame reports left out at the start")
    ap.add_argument("--frametimes", help="optional MangoHud per-frame CSV for 1%% / 0.1%% lows")
    ap.add_argument("--warmup", type=float, default=120.0,
                    help="seconds of frame time excluded from G0 hitch counts (default 120)")
    ap.add_argument("--ci", nargs="+", metavar="CSV",
                    help="G0 95%% CI of the median across >=2 paired arm CSVs")
    ap.add_argument("--vram-csv",
                    help="timestamped nvidia-smi memory.used CSV for the G1 VRAM gate")
    ap.add_argument("--kernel-log",
                    help="journalctl/plain kernel log for G1 driver errors and ctxBufPoolReserve")
    ap.add_argument("--console-log",
                    help="bench.sh console log (== memory block), for post-hoc peak RAM/swap")
    ap.add_argument("--g1b", action="store_true",
                    help="include G1b picture detector summary (requires --regions/--flash/--flicker logs)")
    ap.add_argument("--regions-log", help="regions-<label>.jsonl from blackcheck.py --regions --json")
    ap.add_argument("--flash-log", help="flash-<label>.txt from flashcheck.py")
    ap.add_argument("--flicker-log", help="flicker-<label>.txt from flickercheck.py")
    ap.add_argument("--ab", nargs="+", metavar="JSON",
                    help="A/B decision from report.py --json score files in run order")
    ap.add_argument("--ab-labels", nargs=2, metavar=("A", "B"),
                    help="expected A/B arm labels for --ab (default: from score filenames)")
    ap.add_argument("--min-secs", type=int, default=480,
                    help="minimum arm duration in seconds for --ab (default: 480)")
    ap.add_argument("--json", action="store_true", help="emit summary metrics as JSON")
    ap.add_argument("--metrics", action="store_true",
                    help="emit METRIC key=value lines for autoresearch scoring")
    ap.add_argument("--jsonl", metavar="FILE",
                    help="append one compact JSONL experiment record to FILE")
    ap.add_argument("--label", help="optional arm label for --jsonl")
    ap.add_argument("--vram-total-mb", type=float, default=DEFAULT_VRAM_TOTAL_MB,
                    help="total VRAM in MB for derived vram_peak_pct (default 12227)")
    ap.add_argument("--self-test", action="store_true",
                    help="run offline Pluto scoring-path unit tests")
    a = ap.parse_args()

    if a.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(_ReportSelfTest)
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1

    if a.ci:
        ci = paired_ci(a.ci)
        if ci is None:
            print("report.py: --ci needs >=2 parseable frametime CSVs", file=sys.stderr)
            return 2
        print(json.dumps(ci, indent=2))
        return 0

    if a.ab:
        def arm_label(path):
            base = os.path.basename(path)
            if base.startswith("score-"):
                base = base[len("score-"):]
            if base.endswith(".json"):
                base = base[:-len(".json")]
            return base

        def canon(label):
            # Repeats of the same arm are labelled old2/new3 (trailing repeat
            # number), or 02aa/02bb when a pair index is used to keep the
            # score files in interleaved lexical order. Strip both.
            return re.sub(r"^\d+", "", re.sub(r"\d+$", "", label))

        labels = [arm_label(p) for p in a.ab]
        expected = [canon(x) for x in (a.ab_labels or labels[:2])]
        if len(labels) < 2 or len(labels) % 2:
            print("report.py: --ab needs an even number of score JSONs (>=2)", file=sys.stderr)
            return 2
        if expected[0] == expected[1]:
            print("report.py: --ab needs two distinct arm labels", file=sys.stderr)
            return 2
        if (any(canon(x) != expected[0] for x in labels[0::2])
                or any(canon(x) != expected[1] for x in labels[1::2])):
            print(f"report.py: --ab arms must alternate {expected[0]}/{expected[1]}: {labels}",
                  file=sys.stderr)
            return 2
        arms = []
        for path, label in zip(a.ab, labels):
            try:
                with open(path, errors="replace") as fh:
                    arms.append((label, json.load(fh)))
            except (OSError, ValueError) as e:
                print(f"report.py: --ab cannot read {path}: {e}", file=sys.stderr)
                return 2
        result = paired_ab(arms, min_secs=a.min_secs)
        print(json.dumps(result, indent=2))
        if a.metrics:
            for k, v in result.get("median_deltas", {}).items():
                if v is not None:
                    print(f"METRIC delta_{k}={v}")
        return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}[result["verdict"]]

    if not a.log:
        ap.error("log is required unless --ci or --ab is used")

    ft = parse_frametimes(a.frametimes, warmup_s=a.warmup) if a.frametimes else None
    mem = parse_console(a.console_log)
    # The G1 block is opt-in through its own flags, so an existing invocation
    # (log, --skip, --frametimes, --ci) prints exactly what it printed before.
    g1 = None
    if a.vram_csv is not None or a.kernel_log is not None:
        raw = open(a.log, errors="replace").read().splitlines()
        vram_rows = parse_vram_csv(a.vram_csv) if a.vram_csv else []
        kernel_lines = open(a.kernel_log, errors="replace").read().splitlines() if a.kernel_log else []
        stalls = parse_stalls(a.frametimes) if a.frametimes else None
        g1 = parse_g1(
            raw,
            kernel_lines,
            stalls,
            vram_rows,
            console_mem=mem,
            vram_total_mb=a.vram_total_mb,
        )
    g1b = parse_g1b(a.regions_log, a.flash_log, a.flicker_log) if a.g1b else None

    def build_summary():
        summary = parse_log(a.log, skip=a.skip)
        if summary is None:
            summary = {"log": a.log, "error": "no world frame reports to measure"}
        if ft is not None:
            summary["frametimes"] = ft
        if g1 is not None:
            summary["g1"] = g1
        if g1b is not None:
            summary["g1b"] = g1b
        if mem is not None:
            summary["memory"] = mem
        # Pluto A1 cap-aware and P-03 fields surfaced at top level for --json,
        # --metrics, and --jsonl while preserving all legacy fields.
        ft_s = ft or {}
        low_1pct = (
            ft_s.get("fps_1pct_low_after_warmup")
            if ft_s.get("fps_1pct_low_after_warmup") is not None
            else ft_s.get("fps_1pct_low")
        )
        vram_peak_mb = (
            g1.get("vram_peak_mb")
            if (g1 is not None and g1.get("vram_peak_mb") is not None)
            else (mem.get("console_vram_peak_mb") if mem is not None else None)
        )
        summary["pct_over_34ms"] = ft_s.get("pct_frames_over_34ms")
        summary["hitch_count_100ms"] = ft_s.get("hitches_over_100ms_after_warmup")
        summary["low_1pct_fps"] = low_1pct
        summary["vram_peak_pct"] = derive_vram_peak_pct(
            vram_peak_mb, mem=mem, vram_total_mb=a.vram_total_mb
        )
        summary["p03_warn_count"] = g1.get("p03_warn_count") if g1 is not None else None
        summary["p03_warn_void"] = g1.get("p03_warn_void") if g1 is not None else None
        summary["p03_hard_stop"] = g1.get("p03_hard_stop") if g1 is not None else None
        return summary

    def experiment_record(summary):
        ft_s = summary.get("frametimes") or {}
        g1_s = summary.get("g1") or {}
        mem_s = summary.get("memory") or {}
        return {
            "ts_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "label": a.label or os.path.basename(a.log),
            "log": a.log,
            "secs": summary.get("secs"),
            "fps_median": summary.get("fps_median"),
            "frame_p50_ms": ft_s.get("ft_median_ms") if ft_s else summary.get("ms_frame_median"),
            "frame_p95_ms": ft_s.get("ft_p95_ms"),
            "frame_p99_ms": ft_s.get("ft_p99_ms"),
            "hitches_gt_50ms": ft_s.get("hitches_over_50ms_after_warmup"),
            "pct_over_34ms": summary.get("pct_over_34ms"),
            "hitch_count_100ms": summary.get("hitch_count_100ms"),
            "low_1pct_fps": summary.get("low_1pct_fps"),
            "preparing_ms": summary.get("preparing_ms"),
            "copy_back_ms": summary.get("copy_back_ms"),
            "cpu_work_ms": summary.get("cpu_work_ms"),
            "vram_peak_mb": (
                g1_s.get("vram_peak_mb")
                if g1_s.get("vram_peak_mb") is not None
                else mem_s.get("console_vram_peak_mb")
            ),
            "vram_peak_pct": summary.get("vram_peak_pct"),
            "no_room_pct": (
                g1_s.get("no_room_pct")
                if g1_s.get("no_room_pct") is not None
                else summary.get("no_room_pct")
            ),
            "driver_errors": mem_s.get("console_driver_errors"),
            "p03_warn_count": summary.get("p03_warn_count"),
            "p03_warn_void": summary.get("p03_warn_void"),
            "p03_hard_stop": summary.get("p03_hard_stop"),
        }
        _derr = rec.get("driver_errors")
        rec["verdict"] = ("FAULT" if isinstance(_derr, int) and _derr > 0
                          else "UNKNOWN" if _derr is None else "OK")

    if a.json or a.metrics or a.jsonl:
        summary = build_summary()
        rec = experiment_record(summary)
        if a.console_log and (rec.get("vram_peak_mb") is None or rec.get("driver_errors") is None):
            print("report.py: warning: console log missing vram_peak_mb or driver_errors", file=sys.stderr)
        if a.jsonl:
            parent = os.path.dirname(os.path.abspath(a.jsonl))
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(a.jsonl, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        if a.json:
            print(json.dumps(summary, indent=2))
        if a.metrics:
            for key in ("frame_p50_ms", "frame_p95_ms", "frame_p99_ms", "hitches_gt_50ms",
                        "pct_over_34ms", "hitch_count_100ms", "low_1pct_fps",
                        "preparing_ms", "copy_back_ms", "cpu_work_ms",
                        "vram_peak_mb", "vram_peak_pct", "no_room_pct", "p03_warn_count",
                        "p03_warn_void", "p03_hard_stop"):
                val = rec.get(key)
                if val is not None:
                    out_val = int(val) if isinstance(val, bool) else val
                    print(f"METRIC {key}={out_val}")
        if a.json or (a.metrics and not a.jsonl):
            return
        if a.jsonl and not a.json:
            return

    lines = open(a.log, errors="replace").read().splitlines()
    fps_lines = [(i, l) for i, l in enumerate(lines) if " fps, " in l and "draws/frame" in l]
    big = [(i, l) for i, l in fps_lines if (num(r"(\d+) draws/frame", l, int) or 0) > 1500]
    if len(big) <= a.skip:
        print("  no world frame reports to measure")
        if g1 is not None:
            print_g1(g1)
        if g1b is not None:
            print_g1b(g1b)
        if mem is not None:
            print_memory(mem)
        return
    first_i = big[a.skip][0]
    world = [l for i, l in fps_lines if i >= first_i]
    t0, t1 = stamp(lines[first_i]), stamp(world[-1])
    inside = [l for l in lines if (t := stamp(l)) is not None and t0 <= t <= t1]
    before = [l for l in lines[:first_i]]
    secs = max(t1 - t0, 1.0)

    def series(rx, src=world, cast=float):
        return [v for l in src if (v := num(rx, l, cast)) is not None]

    def last(rx, src, cast=float):
        for l in reversed(src):
            if (v := num(rx, l, cast)) is not None:
                return v
        return None

    # -- Performance ---------------------------------------------------
    print(f"== performance ({len(world)} frame reports over {secs:.0f} s)")
    fps = series(r"([0-9.]+) fps,")
    row("fps", f"{med(fps):.1f} median, {pct(fps, 10):.1f} low (p10), {min(fps):.1f} worst 5 s")
    row("ms/frame", f"{med(series(r'([0-9.]+) ms/frame')):.1f}", "30 fps = 33.3")
    row("preparing (CPU)", f"{med(series(r'[(]([0-9.]+) preparing')):.1f} ms")
    row("  copies", f"{med(series(r'copies ([0-9.]+) ms')):.1f} ms, {med(series(r'copies [0-9.]+ ms ([0-9.]+) MB')):.0f} MB")
    row("  textures", f"{med(series(r'textures ([0-9.]+) ms')):.1f} ms, {med(series(r'textures [0-9.]+ ms ([0-9.]+) MB')):.0f} MB")
    gpu = series(r'; ([0-9.]+) on the GPU')
    spikes = sum(1 for g in gpu if g > 60)
    row("on the GPU", f"{med(gpu):.1f} ms", f"SPIKES: {spikes} reports over 60 ms (an event in the scene; compare with care)" if spikes else "")
    row("copying back", f"{med(series(r'([0-9.]+) copying back')):.1f} ms, {med(series(r'copying back ([0-9.]+) MB')):.0f} MB")
    busy = series(r"the card about ([0-9]+)% busy", inside)
    stood = series(r"the submitting thread stood waiting for the card ([0-9.]+) ms", inside)
    if busy:
        row("card queue busy", f"{med(busy):.0f} % of the time something of ours queued", f"submitting thread waited {med(stood):.1f} ms/frame for the card")
    w_before = last(r"until it is mapped .*?: \d+ times, ([0-9.]+) ms", before) or 0.0
    w_after = last(r"until it is mapped .*?: \d+ times, ([0-9.]+) ms", inside)
    if w_after is not None:
        row("card memory waits", f"{(w_after - w_before) / (secs * max(med(fps), 1)):.1f} ms/frame",
            f"{w_after - w_before:.0f} ms in the window (memory being mapped)")

    # -- Shaders and pipelines ----------------------------------------
    print("== shaders and pipelines")
    hm = r"hits=(\d+) misses=(\d+)"
    def hits(src):
        for l in reversed(src):
            if m := re.search(hm, l):
                return int(m.group(1)), int(m.group(2))
        return None
    hb, hw, ha = hits(before), hits(inside), hits(lines)
    if ha:
        new_in = (hw[1] - (hb[1] if hb else 0)) if hw else 0
        row("shader cache", f"{ha[0]} from the cache, {ha[1]} translated this run",
            f"{new_in} translated while measured" if hw else "")
    pm = r"made=(\d+) loaded=(\d+) started_early=(\d+)"
    pa = [tuple(map(int, m.groups())) for l in lines if (m := re.search(pm, l))]
    pw = [tuple(map(int, m.groups())) for l in inside if (m := re.search(pm, l))]
    if pa:
        made, loaded, early = pa[-1]
        row("host pipelines", f"{made} made, {loaded} loaded from the cache, {early} started early")
        if pw:
            pb = [tuple(map(int, m.groups())) for l in before if (m := re.search(pm, l))]
            b0 = pb[-1][0] if pb else 0
            row("  made while measured", f"{pw[-1][0] - b0}", "each a possible hitch")
    making = series(r"\((\d+) being made")
    row("being made", f"{med(making):.0f} median, {max(making, default=0):.0f} most", "pipelines compiling; their draws wait")
    first_binds = sum(1 for l in inside if "first bind pipeline=" in l)
    row("first binds", f"{first_binds} while measured", "pipelines met for the first time")
    row("draws dropped", f"{med(series(r'dropped ([0-9]+) without')):.0f}/frame without a host pipeline, "
        f"{med(series(r'[(]([0-9]+) of all these left out on purpose')):.0f} left out on purpose (ray tracing)")
    untr = sorted({m.group(1) for l in lines if "does not translate" in l and (m := re.search(r"hash=([0-9a-f]+)", l))})
    if untr:
        wave = any("wave64" in l for l in lines if "does not translate" in l)
        row("untranslatable", f"{len(untr)} shaders: {', '.join(untr)}", "wave64 programs, no wave32 lowering" if wave else "")
    slots = {}
    for l in lines:
        if "pipeline creation method that is not implemented" in l and (m := re.search(r"slot=(0x[0-9a-f]+) calls=(\d+)", l)):
            slots[m.group(1)] = max(slots.get(m.group(1), 0), int(m.group(2)))
    if slots:
        row("unmade pipelines", ", ".join(f"method {s}: {c} calls" for s, c in sorted(slots.items())),
            "the title goes without them")
    ffx = sorted({m.group(1) for l in lines if (m := re.search(r"FAILED hr=\S+ for '([^']+)'", l))})
    if ffx:
        row("title's own fallbacks", f"{len(ffx)} FSR passes the title builds again (its prebuilt ones are refused)")

    # -- Queues --------------------------------------------------------
    print("== queues")
    tw = series(r"(\d+) waiting, \d+ passed over")
    row("textures waiting", f"{med(tw):.0f} median, {max(tw, default=0):.0f} most", "not on the card yet: grey, old or black stand-ins")
    q = [l for l in inside if "textures picked by index, the queue:" in l]
    if q:
        due = [num(r"(\d+) of them due", l, int) for l in q]
        age = [num(r"written (\d+) frames ago", l, int) for l in q]
        queue_mem = [num(r"(\d+) waiting for their memory", l, int) for l in q]
        row("upload queue", f"{med([d for d in due if d is not None]):.0f} due, oldest {max([x for x in age if x is not None], default=0)} frames, "
            f"{max([x for x in queue_mem if x is not None], default=0)} at most waiting for memory")
    room = [l for l in inside if "the texture queue's room:" in l]
    if room:
        full = sum("no room" in l for l in room)
        l = room[-1]
        row("texture room", f"no room {full} of {len(room)} looks",
            f"last: {num(r'([0-9]+) MB in use', l, int)} MB in use + {num(r'([0-9]+) MB kept for render targets', l, int)} MB kept for targets "
            f"against {num(r'line of ([0-9]+) MB', l, int)} MB")
    sub = [l for l in inside if "PLUTO_ASYNC_SUBMIT" in l]
    if sub:
        inline = series(r"([0-9.]+) in the line when one was added", sub)
        most = max(series(r"\(at most (\d+)\)", sub, int), default=0)
        row("submission queue", f"{med(inline):.1f} in line median, {most} most")

    # -- Ray tracing (title memory by address) --------------------------
    # Shaders that walk ray-tracing structures read title memory by raw
    # address; a page with no copy on the card reads zeros (a broken walk,
    # a black picture). Only printed when the run has such shaders.
    by_addr = [l for l in inside if "title memory by address:" in l and " pages (" in l]
    nocopy_warns = sum(1 for l in lines if "shaders touched pages that had no copy" in l)
    if by_addr or nocopy_warns:
        print("== ray tracing (title memory by address)")
        l = by_addr[-1] if by_addr else ""
        if l:
            row("structure memory", f"{num(r'([0-9]+) pages [(]', l, int)} pages ({num(r'pages [(]([0-9]+) MB[)]', l, int)} MB), "
                f"{num(r'([0-9]+) copies in all', l, int)} copies")
            build = series(r"(\d+) that build", by_addr)
            read = series(r"(\d+) dispatches that read", by_addr)
            row("dispatches", f"{med(read):.0f}/frame read by address, {med(build):.0f}/frame build structures")
        miss = series(r"([0-9.]+) pages that had no copy", by_addr)
        down = series(r"([0-9.]+) pages turned down", by_addr)
        if miss:
            row("pages missing", f"{med(miss):.0f}/frame had no copy, {med(down):.0f}/frame turned down",
                "read as zeros: wrong or black ray-traced light")
        made = [num(r"made=(\d+)", x, int) for x in lines if "pages that had no copy (those" in x]
        held = [num(r"held=(\d+)", x, int) for x in lines if "pages that had no copy (those" in x]
        if nocopy_warns:
            row("no-copy warnings", f"{nocopy_warns} in the run",
                f"pages made at most {max([m for m in made if m is not None], default=0)} at a time, "
                f"{max([h for h in held if h is not None], default=0)} held at most")

    # -- Warnings while measured --------------------------------------
    kinds = {}
    for l in inside:
        if " WARN " in l or " ERROR " in l:
            k = re.sub(r"^\S+\s+", "", l)
            k = re.sub(r"(slot|so_far|hash|start|len|frame|calls|first_level)=\S+", r"\1=…", k)
            k = re.sub(r"\d+", "N", k)[:110]
            kinds[k] = kinds.get(k, 0) + 1
    if kinds:
        print("== warnings while measured")
        for k, n in sorted(kinds.items(), key=lambda x: -x[1])[:6]:
            print(f"  {n:5}  {k}")

    if ft is not None:
        print(f"== frametimes ({ft['frames']} frames, MangoHud CSV)")
        row("frametime", f"{ft['ft_median_ms']:.2f} ms median, {ft['ft_p95_ms']:.2f} ms p95, {ft['ft_max_ms']:.1f} ms worst")
        row("1% / 0.1% lows", f"{ft['fps_1pct_low']:.1f} fps (p99 {ft['ft_p99_ms']:.2f} ms), {ft['fps_01pct_low']:.1f} fps (p99.9 {ft['ft_p999_ms']:.2f} ms)")
        row("G0 frame budget",
            f"{ft['pct_frames_over_34ms']:.2f}% frames >34 ms; "
            f"{ft['hitches_over_100ms_after_warmup']} frames >100 ms after {a.warmup:g}s warm-up",
            ("1% low in the steady part: n/a (run shorter than the warm-up)"
             if ft['fps_1pct_low_after_warmup'] is None
             else f"1% low in the steady part: {ft['fps_1pct_low_after_warmup']} fps"))

    if g1 is not None:
        print_g1(g1)
    if g1b is not None:
        print_g1b(g1b)
    if mem is not None:
        print_memory(mem)


class _ReportSelfTest(unittest.TestCase):
    def test_p03_warn_count_and_timestamp_guard(self):
        game_lines = [
            "2026-12-02T07:10:00.000Z startup",
            "2026-12-02T07:11:00.000Z world",
        ]
        kernel_lines = [
            "2026-12-02T07:05:00+0000 kernel: NVRM: nvAssertFailedNoLog: stale pre-run",
            "2026-12-02T07:10:30+0000 kernel: NVRM: nvAssertFailedNoLog: VA space assert 1",
            "2026-12-02T07:10:45+0000 kernel: nvidia-modeset: ERROR: GPU:0: Failed to allocate GEM object",
            "2026-12-02T07:10:50+0000 kernel: NVRM: nvAssertFailedNoLog: VA space assert 2",
        ]
        g1 = parse_g1(game_lines, kernel_lines=kernel_lines, vram_rows=[(100.0, 11000)])
        self.assertEqual(g1["p03_warn_count"], 3)
        self.assertEqual(g1["vram_peak_mb"], 11000)

    def test_cap_aware_metrics_in_json_metrics_and_jsonl(self):
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as td:
            log_p = os.path.join(td, "bench.log.txt")
            ft_p = os.path.join(td, "ft.csv")
            kern_p = os.path.join(td, "kern.log")
            cons_p = os.path.join(td, "console.log")
            jsonl_p = os.path.join(td, "exp.jsonl")

            log_lines = [
                f"2026-12-02T07:10:{i:02d}.000Z 25.0 fps, 40.0 ms/frame (22.0 preparing, copies 9.0 ms, textures 3.0 ms; 4.0 on the GPU, 8.0 copying back) 2000 draws/frame"
                for i in range(10)
            ]
            with open(log_p, "w", encoding="utf-8") as fh:
                fh.write("\n".join(log_lines) + "\n")

            with open(ft_p, "w", encoding="utf-8") as fh:
                fh.write("frametime\n")
                for v in (33.0, 33.0, 33.0, 33.0, 33.0, 35.0, 40.0, 55.0, 120.0, 150.0):
                    fh.write(f"{v}\n")

            with open(kern_p, "w", encoding="utf-8") as fh:
                fh.write("2026-12-02T07:10:05+0000 kernel: NVRM: nvAssertFailedNoLog: VA space\n")
                fh.write("2026-12-02T07:10:06+0000 kernel: NVKMS: GEM allocation failed\n")

            with open(cons_p, "w", encoding="utf-8") as fh:
                fh.write("card memory 1200 MB before -> 11004 of 12227 MB at most (90 %)\n")
                fh.write("driver errors 0\n")

            old_argv = sys.argv
            try:
                sys.argv = [
                    "report.py", log_p,
                    "--skip", "1",
                    "--frametimes", ft_p,
                    "--warmup", "0.1",
                    "--kernel-log", kern_p,
                    "--console-log", cons_p,
                    "--json", "--metrics", "--jsonl", jsonl_p,
                    "--label", "pluto-test",
                ]
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = main()
                self.assertIn(rc, (None, 0))
            finally:
                sys.argv = old_argv

            out_text = buf.getvalue()
            metric_lines = [l for l in out_text.splitlines() if l.startswith("METRIC ")]
            json_text = "\n".join(l for l in out_text.splitlines() if not l.startswith("METRIC "))
            summary = json.loads(json_text)
            rec = json.loads(open(jsonl_p, encoding="utf-8").read().strip())
            metrics_map = dict(l[len("METRIC "):].split("=", 1) for l in metric_lines)

            for key in ("pct_over_34ms", "hitch_count_100ms", "low_1pct_fps", "vram_peak_pct", "p03_warn_count"):
                self.assertIsNotNone(summary.get(key), f"missing in JSON: {key}")
                self.assertIsNotNone(rec.get(key), f"missing in JSONL: {key}")
                self.assertIn(key, metrics_map, f"missing in --metrics: {key}")

            self.assertEqual(rec["pct_over_34ms"], 50.0)
            self.assertEqual(rec["hitch_count_100ms"], 2)
            self.assertEqual(rec["vram_peak_pct"], 90.0)
            self.assertEqual(rec["p03_warn_count"], 2)
            self.assertEqual(rec["vram_peak_mb"], 11004)
            self.assertEqual(rec["driver_errors"], 0)
            self.assertIn("frametimes", summary)
            self.assertIn("g1", summary)
            self.assertIs(summary["p03_warn_void"], True)
            self.assertIs(summary["p03_hard_stop"], False)
            self.assertIs(rec["p03_warn_void"], True)
            self.assertIs(rec["p03_hard_stop"], False)
            self.assertEqual(metrics_map["p03_warn_void"], "1")
            self.assertEqual(metrics_map["p03_hard_stop"], "0")

    def test_driver_error_verdict(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as fh:
            fh.write("driver errors 2\n")
            bad_p = fh.name
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as fh:
            fh.write("driver errors 0\n")
            ok_p = fh.name
        self.addCleanup(os.unlink, bad_p)
        self.addCleanup(os.unlink, ok_p)
        mem = parse_console(bad_p)
        self.assertEqual(mem["console_driver_errors"], 2)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            print_memory(mem)
        self.assertIn("FAULT", out.getvalue())
        self.assertIn("not a row", out.getvalue())
        self.assertIn("FAULT", err.getvalue())

        ok = parse_console(ok_p)
        out = io.StringIO()
        with redirect_stdout(out):
            print_memory(ok)
        self.assertNotIn("FAULT", out.getvalue())

    def test_p03_gem_assert_window_and_hard_stop_classification(self):
        import io
        from contextlib import redirect_stdout

        game_lines = ["2026-12-02T07:10:00.000Z startup"]
        t0 = any_stamp(game_lines[0])
        vram_94_mb = 11494  # 94.00% of 12227 MB
        vram_90_mb = 11004  # 90.00% of 12227 MB

        # (a) One NVKMS GEM failure at 94% VRAM voids the arm.
        g_gem = parse_g1(
            game_lines,
            kernel_lines=["2026-12-02T07:10:15+0000 kernel: NVKMS: GEM allocation failed"],
            vram_rows=[(t0 + 15.0, vram_94_mb)],
        )
        self.assertEqual(g_gem["p03_warn_count"], 1)
        self.assertTrue(g_gem["p03_warn_void"])
        self.assertFalse(g_gem["p03_hard_stop"])

        # (b1) 3 nvAssertFailedNoLog within 60 s at 94% VRAM voids the arm.
        g_burst = parse_g1(
            game_lines,
            kernel_lines=[
                "2026-12-02T07:10:10+0000 kernel: NVRM: nvAssertFailedNoLog: va 1",
                "2026-12-02T07:10:40+0000 kernel: NVRM: nvAssertFailedNoLog: va 2",
                "2026-12-02T07:11:05+0000 kernel: NVRM: nvAssertFailedNoLog: va 3",
            ],
            vram_rows=[(t0 + 10.0, vram_94_mb), (t0 + 65.0, vram_94_mb)],
        )
        self.assertEqual(g_burst["p03_warn_count"], 3)
        self.assertTrue(g_burst["p03_warn_void"])
        self.assertFalse(g_burst["p03_hard_stop"])

        # Text row emits exact Pluto P-03 warning summary line.
        buf = io.StringIO()
        with redirect_stdout(buf):
            print_g1(g_burst)
        self.assertIn("P-03 warnings: 3 (void=1, hard=0)", buf.getvalue())

        # (b2) 3 asserts spread over 200 s at 94% VRAM does NOT void.
        g_spread = parse_g1(
            game_lines,
            kernel_lines=[
                "2026-12-02T07:10:10+0000 kernel: NVRM: nvAssertFailedNoLog: va 1",
                "2026-12-02T07:11:50+0000 kernel: NVRM: nvAssertFailedNoLog: va 2",
                "2026-12-02T07:13:30+0000 kernel: NVRM: nvAssertFailedNoLog: va 3",
            ],
            vram_rows=[(t0 + 10.0, vram_94_mb), (t0 + 110.0, vram_94_mb), (t0 + 210.0, vram_94_mb)],
        )
        self.assertEqual(g_spread["p03_warn_count"], 3)
        self.assertFalse(g_spread["p03_warn_void"])
        self.assertFalse(g_spread["p03_hard_stop"])

        # Same 60 s burst below 93% VRAM does NOT void.
        g_low_vram = parse_g1(
            game_lines,
            kernel_lines=[
                "2026-12-02T07:10:10+0000 kernel: NVRM: nvAssertFailedNoLog: va 1",
                "2026-12-02T07:10:20+0000 kernel: NVRM: nvAssertFailedNoLog: va 2",
                "2026-12-02T07:10:30+0000 kernel: NVRM: nvAssertFailedNoLog: va 3",
            ],
            vram_rows=[(t0 + 20.0, vram_90_mb)],
        )
        self.assertFalse(g_low_vram["p03_warn_void"])

        # Undated assert lines increment count but are never treated as inside the 60 s window.
        g_undated = parse_g1(
            game_lines,
            kernel_lines=[
                "kernel: NVRM: nvAssertFailedNoLog: undated 1",
                "kernel: NVRM: nvAssertFailedNoLog: undated 2",
                "kernel: NVRM: nvAssertFailedNoLog: undated 3",
            ],
            vram_rows=[(t0 + 20.0, vram_94_mb)],
        )
        self.assertEqual(g_undated["p03_warn_count"], 3)
        self.assertFalse(g_undated["p03_warn_void"])

        # (c) 10 asserts, ctxBufPoolReserve trim, or NV_ERR_NO_MEMORY triggers p03_hard_stop.
        g_ten = parse_g1(
            game_lines,
            kernel_lines=[
                f"2026-12-02T07:{10 + i:02d}:00+0000 kernel: NVRM: nvAssertFailedNoLog: n={i}"
                for i in range(10)
            ],
            vram_rows=[(t0 + 20.0, vram_90_mb)],
        )
        self.assertEqual(g_ten["p03_warn_count"], 10)
        self.assertTrue(g_ten["p03_hard_stop"])

        g_trim = parse_g1(
            game_lines,
            kernel_lines=["2026-12-02T07:10:15+0000 kernel: NVRM: ctxBufPoolReserve trim"],
            vram_rows=[(t0 + 15.0, vram_90_mb)],
        )
        self.assertEqual(g_trim["ctxBufPoolReserve_trims"], 1)
        self.assertTrue(g_trim["p03_hard_stop"])

        g_oom = parse_g1(
            game_lines,
            kernel_lines=["2026-12-02T07:10:15+0000 kernel: NVRM: NV_ERR_NO_MEMORY"],
            vram_rows=[(t0 + 15.0, vram_90_mb)],
        )
        self.assertTrue(g_oom["p03_hard_stop"])


if __name__ == "__main__":
    sys.exit(main())
