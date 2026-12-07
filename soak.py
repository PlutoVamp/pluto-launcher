#!/usr/bin/env python3
"""Pluto soak analyzer (stdlib only, no third-party packages, no network).

Reads game.log, nvidia-smi dmon output, and summary.txt to emit the JSON blocks
consumed by the Pluto Evidence page.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import statistics
import sys
import tempfile
from typing import Any


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
ISO_TS_RE = re.compile(
    r"^\s*\[?(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\]?"
)
CENSUS_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s+MB\s+of\s+our\s+use\s+of\s+(\d+(?:\.\d+)?)\s+MB\s+named\s+by\s+none\s+of\s+these",
    re.IGNORECASE,
)
FRAME_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*fps,\s*(\d+(?:\.\d+)?)\s*ms/frame",
    re.IGNORECASE,
)
NO_ROOM_RE = re.compile(r"(\d+/\d+)(?:\s*\(\s*(\d+(?:\.\d+)?)\s*%\s*\))?")
ARROW_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:->|→)\s*(\d+(?:\.\d+)?)")

WARMUP_S = 300
STEADY_CAP_MB = 256
BOUND_MBPS = 0.10
OVER_THRESHOLD_MS = 60
TARGET_MS = 33.3
HOLE_GAP_THRESHOLD_S = 30.0
SUMMARY_DISAGREE_PCT = 0.05


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def parse_timestamp(line: str) -> datetime | None:
    match = ISO_TS_RE.match(line)
    if not match:
        return None
    raw = match.group(1).replace(" ", "T")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    # Python 3.10 accepts only 3 or 6 fractional digits (see bench/r5.py).
    frac = re.search(r"\.(\d+)(?=\+|$)", raw)
    if frac and len(frac.group(1)) not in (3, 6):
        raw = raw[:frac.start(1)] + (frac.group(1) + "000000")[:6] + raw[frac.end(1):]
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def clean_num(value: float) -> int | float:
    if abs(value - round(value)) < 1e-9:
        return int(round(value))
    return round(value, 2)


def nearest_rank(sorted_values: list[float], percentile: float) -> float:
    n = len(sorted_values)
    rank = math.ceil((percentile / 100.0) * n)
    idx = max(0, min(n - 1, rank - 1))
    return round(sorted_values[idx], 1)


def ols_slope(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 2:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0.0:
        return None
    numer = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return numer / denom


def disagrees_by_more_than_5pct(raw_val: int | float, summary_val: int | float) -> bool:
    denom = max(abs(float(raw_val)), abs(float(summary_val)))
    if denom == 0.0:
        return False
    return (abs(float(raw_val) - float(summary_val)) / denom) > SUMMARY_DISAGREE_PCT


def parse_summary(path: Path | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if path is None or not path.exists():
        return out
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = strip_ansi(raw_line).strip()
        if not line or ":" not in line:
            continue
        key, val = line.split(":", 1)
        k = key.strip().lower()
        v = val.strip()
        if k == "name":
            out["name"] = v
        elif k == "rc":
            try:
                out["rc"] = int(v)
            except ValueError:
                pass
        elif k == "seconds":
            try:
                out["seconds"] = int(float(v))
            except ValueError:
                pass
        elif k == "dmon fb peak mb":
            try:
                out["vram_peak_mb"] = int(float(v))
            except ValueError:
                pass
        elif k == "kernel error lines":
            try:
                out["kernel_errors"] = int(v)
            except ValueError:
                pass
        elif k == "no_room":
            m = NO_ROOM_RE.search(v)
            if m:
                out["no_room"] = m.group(1)
                if m.group(2) is not None:
                    out["no_room_pct"] = round(float(m.group(2)), 1)
                else:
                    num, den = m.group(1).split("/", 1)
                    den_i = int(den)
                    out["no_room_pct"] = round((int(num) / den_i) * 100.0, 1) if den_i > 0 else None
        elif k == "named_by_none_mb":
            m = ARROW_RE.search(v)
            if m:
                out["named_start_mb"] = clean_num(float(m.group(1)))
                out["named_end_mb"] = clean_num(float(m.group(2)))
    return out


def parse_dmon(path: Path | None) -> tuple[int | None, list[str]]:
    warnings: list[str] = []
    if path is None or not path.exists():
        return None, warnings
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    # Skip the two nvidia-smi dmon header lines (and any leading/repeated '#' headers)
    data_lines = lines[2:] if len(lines) >= 2 else []
    values: list[int] = []
    for raw_line in data_lines:
        line = strip_ansi(raw_line).strip()
        if not line or line.startswith("#"):
            continue
        cols = line.split()
        if len(cols) < 2:
            continue
        try:
            values.append(int(float(cols[1])))
        except ValueError:
            continue
    if not values:
        warnings.append("no dmon samples")
        return None, warnings
    return max(values), warnings


def parse_game_log(
    path: Path | None,
) -> tuple[list[dict[str, int | float]], list[tuple[float | None, float]], list[str]]:
    warnings: list[str] = []
    if path is None or not path.exists():
        return [], [], warnings

    raw_census: list[tuple[datetime, float]] = []
    raw_frames: list[tuple[datetime | None, float]] = []
    earliest_ts: datetime | None = None
    skipped_census_no_ts = 0

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = strip_ansi(raw_line)
        ts = parse_timestamp(line)
        if ts is not None and (earliest_ts is None or ts < earliest_ts):
            earliest_ts = ts

        census_match = CENSUS_RE.search(line)
        if census_match:
            if ts is None:
                skipped_census_no_ts += 1
            else:
                raw_census.append((ts, float(census_match.group(1))))

        frame_match = FRAME_RE.search(line)
        if frame_match:
            raw_frames.append((ts, float(frame_match.group(2))))

    if skipped_census_no_ts > 0:
        warnings.append(
            f"skipped {skipped_census_no_ts} census line(s) missing ISO-8601 timestamp"
        )

    points: list[dict[str, int | float]] = []
    if raw_census and earliest_ts is not None:
        raw_census.sort(key=lambda item: item[0])
        for ts, named_mb in raw_census:
            t_s = (ts - earliest_ts).total_seconds()
            points.append({"t_s": clean_num(t_s), "named_mb": clean_num(named_mb)})

        for prev, curr in zip(points, points[1:]):
            gap = float(curr["t_s"]) - float(prev["t_s"])
            if gap > HOLE_GAP_THRESHOLD_S:
                warnings.append(
                    f"census gap of {clean_num(gap)} s between {prev['t_s']} s and {curr['t_s']} s"
                )

    frames: list[tuple[float | None, float]] = []
    for ts, ms in raw_frames:
        t_s = (ts - earliest_ts).total_seconds() if (ts is not None and earliest_ts is not None) else None
        frames.append((t_s, ms))

    return points, frames, warnings


def analyze_soak(
    log_path: Path | None = None,
    dmon_path: Path | None = None,
    summary_path: Path | None = None,
) -> dict[str, Any]:
    warnings: list[str] = []

    summary = parse_summary(summary_path)
    dmon_peak, dmon_warnings = parse_dmon(dmon_path)
    warnings.extend(dmon_warnings)

    points, frames, log_warnings = parse_game_log(log_path)
    warnings.extend(log_warnings)

    # All frame time metrics strictly cover the steady window (after 300 s); no mixing
    if not frames:
        median_ms = None
        p10_ms = None
        p95_ms = None
        over_count = None
        samples = None
        target_met: bool | None = None
        warnings.append("no frame time lines")
    else:
        steady_ms = sorted(ms for t_s, ms in frames if t_s is not None and t_s > WARMUP_S)
        if not steady_ms:
            median_ms = None
            p10_ms = None
            p95_ms = None
            over_count = None
            samples = None
            target_met = None
            warnings.append("no steady-window frame time lines after 300 s")
        else:
            median_ms = nearest_rank(steady_ms, 50.0)
            p10_ms = nearest_rank(steady_ms, 10.0)
            p95_ms = nearest_rank(steady_ms, 95.0)
            over_count = sum(1 for ms in steady_ms if ms > OVER_THRESHOLD_MS)
            samples = len(steady_ms)
            target_met = bool(median_ms <= TARGET_MS)

    # Memory window metrics (absolute windows; short runs emit null + warning, never rescaled)
    baseline_mb: int | float | None = None
    steady_delta_mb: int | float | None = None
    tail_mbps: float | None = None
    verdict: str | None = None

    if not points:
        warnings.append("no census lines")
    else:
        baseline_vals = [float(p["named_mb"]) for p in points if 290.0 <= float(p["t_s"]) <= 310.0]
        end_vals = [float(p["named_mb"]) for p in points if 1780.0 <= float(p["t_s"]) <= 1800.0]
        tail_pairs = [(float(p["t_s"]), float(p["named_mb"])) for p in points if 1200.0 <= float(p["t_s"]) <= 1800.0]

        if baseline_vals:
            baseline_raw = float(statistics.median(baseline_vals))
            baseline_mb = clean_num(baseline_raw)
        else:
            baseline_raw = None
            warnings.append("no census points in baseline window [290, 310] s")

        if end_vals:
            end_raw = float(statistics.median(end_vals))
        else:
            end_raw = None
            warnings.append("no census points in end window [1780, 1800] s")

        if baseline_raw is not None and end_raw is not None:
            steady_delta_raw = end_raw - baseline_raw
            steady_delta_mb = clean_num(steady_delta_raw)
        else:
            steady_delta_raw = None

        raw_slope = ols_slope([t for t, _ in tail_pairs], [y for _, y in tail_pairs])
        if raw_slope is not None:
            tail_mbps = round(raw_slope, 2)
        else:
            warnings.append("insufficient census points in tail window [1200, 1800] s")

        if (steady_delta_raw is not None and steady_delta_raw > STEADY_CAP_MB) or (
            raw_slope is not None and raw_slope > BOUND_MBPS
        ):
            verdict = "fail"
        elif steady_delta_raw is not None and raw_slope is not None:
            verdict = "pass"
        else:
            verdict = None

    # Raw files win over summary.txt; warn when disagreement exceeds 5%
    summary_vram = summary.get("vram_peak_mb")
    if dmon_peak is not None:
        vram_peak = dmon_peak
        if summary_vram is not None and disagrees_by_more_than_5pct(dmon_peak, summary_vram):
            warnings.append(
                f"vram_peak_mb disagrees with summary.txt by >5% (raw {dmon_peak} vs summary {summary_vram})"
            )
    else:
        vram_peak = summary_vram
        if vram_peak is None and dmon_path is None:
            warnings.append("no dmon data")

    summary_start = summary.get("named_start_mb")
    summary_end = summary.get("named_end_mb")
    if points:
        named_start = points[0]["named_mb"]
        named_end = points[-1]["named_mb"]
        if summary_start is not None and disagrees_by_more_than_5pct(named_start, summary_start):
            warnings.append(
                f"named_start_mb disagrees with summary.txt by >5% (raw {named_start} vs summary {summary_start})"
            )
        if summary_end is not None and disagrees_by_more_than_5pct(named_end, summary_end):
            warnings.append(
                f"named_end_mb disagrees with summary.txt by >5% (raw {named_end} vs summary {summary_end})"
            )
    else:
        named_start = summary_start
        named_end = summary_end

    result: dict[str, Any] = {
        "run": {
            "name": summary.get("name"),
            "seconds": summary.get("seconds"),
            "rc": summary.get("rc"),
            "vram_peak_mb": vram_peak,
            "kernel_errors": summary.get("kernel_errors"),
            "no_room": summary.get("no_room"),
            "no_room_pct": summary.get("no_room_pct"),
            "named_start_mb": named_start,
            "named_end_mb": named_end,
        },
        "perf": {
            "median_ms": median_ms,
            "p10_ms": p10_ms,
            "p95_ms": p95_ms,
            "over_threshold_ms": OVER_THRESHOLD_MS,
            "over_threshold_count": over_count,
            "samples": samples,
            "target_ms": TARGET_MS,
            "target_met": target_met,
        },
        "memory": {
            "warmup_s": WARMUP_S,
            "steady_start_s": WARMUP_S,
            "baseline_mb": baseline_mb,
            "steady_cap_mb": STEADY_CAP_MB,
            "bound_mbps": BOUND_MBPS,
            "points": points,
            "steady_delta_mb": steady_delta_mb,
            "tail_mbps": tail_mbps,
            "verdict": verdict,
        },
        "warnings": warnings,
    }
    return result


def _write_synthetic_soak(
    directory: Path,
    rate_mbps: float,
    *,
    duration_s: int = 1800,
    hole_range: tuple[int, int] | None = None,
    with_ansi: bool = False,
    add_missing_ts_line: bool = False,
    omit_census: bool = False,
    summary_vram_override: int | None = None,
    summary_end_override: int | None = None,
) -> tuple[Path, Path, Path]:
    base_time = datetime(2026, 12, 2, 18, 0, 0, tzinfo=timezone.utc)
    log_path = directory / "game.log"
    dmon_path = directory / "dmon.txt"
    summary_path = directory / "summary.txt"

    log_lines: list[str] = []
    if add_missing_ts_line:
        log_lines.append("999 MB of our use of 1200 MB named by none of these")

    last_named = 326.0
    for t in range(0, duration_s + 1, 5):
        if hole_range and hole_range[0] < t < hole_range[1]:
            continue
        stamp = (base_time + timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Baseline stays 326 MB during warmup [0, 300], then grows linearly at rate_mbps
        if t <= 300:
            named = 326.0
        else:
            named = 326.0 + (t - 300) * rate_mbps
        last_named = named
        total = named + 120.0
        if not omit_census:
            census_text = (
                f"{stamp} {named:.1f} MB of our use of {total:.1f} MB named by none of these"
            )
            if with_ansi:
                census_text = f"\x1b[32m{stamp}\x1b[0m \x1b[1;33m{named:.1f} MB of our use of {total:.1f} MB named by none of these\x1b[0m"
            log_lines.append(census_text)

        # Warmup frames intentionally slow (95 ms) to prove steady-window stats exclude warmup
        if t <= 300:
            ms = 95.0
        elif t % 100 == 0:
            ms = 68.4
        else:
            ms = 28.5
        fps = round(1000.0 / ms, 1)
        frame_text = f"{stamp} perf: {fps} fps, {ms:.1f} ms/frame"
        if with_ansi:
            frame_text = f"\x1b[36m{frame_text}\x1b[0m"
        log_lines.append(frame_text)

    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    dmon_path.write_text(
        "# gpu    fb  bar1  ccpm\n"
        "# Idx    MB    MB    MB\n"
        "    0  9420   128     0\n"
        "    0 11553   128     0\n"
        "    0 10880   128     0\n",
        encoding="utf-8",
    )

    summ_vram = summary_vram_override if summary_vram_override is not None else 11553
    summ_end = summary_end_override if summary_end_override is not None else int(round(last_named))
    summary_path.write_text(
        f"name: synthetic-soak\n"
        f"rc: 0\n"
        f"seconds: {duration_s}\n"
        f"dmon fb peak MB: {summ_vram}\n"
        f"kernel error lines: 0\n"
        f"no_room: 343/343 (100%)\n"
        f"named_by_none_mb: 326 -> {summ_end}\n",
        encoding="utf-8",
    )
    return log_path, dmon_path, summary_path


def run_self_test() -> int:
    passed = 0
    total = 0

    def check(name: str, fn) -> None:
        nonlocal passed, total
        total += 1
        try:
            fn()
            passed += 1
        except AssertionError as exc:
            print(f"FAIL [{name}]: {exc}", file=sys.stderr)

    with tempfile.TemporaryDirectory(prefix="pluto-soak-test-") as tmp:
        root = Path(tmp)

        def test_slow_leak_pass() -> None:
            d = root / "slow"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(d, rate_mbps=0.05)
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert res["memory"]["verdict"] == "pass", f"expected pass, got {res['memory']}"
            assert res["memory"]["baseline_mb"] == 326, f"got {res['memory']['baseline_mb']}"
            assert res["memory"]["steady_delta_mb"] == 74.5, f"got {res['memory']['steady_delta_mb']}"
            assert abs(res["memory"]["tail_mbps"] - 0.05) <= 0.01
            assert res["run"]["vram_peak_mb"] == 11553
            assert res["run"]["no_room"] == "343/343"
            assert res["run"]["no_room_pct"] == 100.0
            # All perf stats strictly after 300 s (305..1800 step 5 = 300 samples, no 95 ms warmup frames!)
            assert res["perf"]["samples"] == 300, f"got {res['perf']['samples']}"
            assert res["perf"]["p95_ms"] == 28.5 or res["perf"]["p95_ms"] == 68.4
            assert res["perf"]["p95_ms"] < 90.0, f"warmup 95 ms leaked into p95: {res['perf']}"
            assert res["perf"]["target_met"] is True
            assert res["perf"]["over_threshold_count"] == 15, f"got {res['perf']['over_threshold_count']}"
            assert res["warnings"] == [], f"unexpected warnings: {res['warnings']}"

        def test_fast_leak_fail() -> None:
            d = root / "fast"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(d, rate_mbps=0.9)
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert res["memory"]["verdict"] == "fail", f"expected fail, got {res['memory']}"
            assert res["memory"]["steady_delta_mb"] == 1341, f"got {res['memory']['steady_delta_mb']}"
            assert abs(res["memory"]["tail_mbps"] - 0.9) <= 0.02

        def test_hole_detection() -> None:
            d = root / "hole"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(d, rate_mbps=0.05, hole_range=(400, 500))
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert any("gap" in w and "100" in w for w in res["warnings"]), (
                f"expected 100 s hole warning, got {res['warnings']}"
            )
            # Also verify 35 s gap triggers the 30 s hole threshold
            d2 = root / "hole35"
            d2.mkdir()
            log_p2, dmon_p2, sum_p2 = _write_synthetic_soak(d2, rate_mbps=0.05, hole_range=(400, 435))
            res2 = analyze_soak(log_p2, dmon_p2, sum_p2)
            assert any("gap" in w and "35" in w for w in res2["warnings"]), (
                f"expected 35 s hole warning, got {res2['warnings']}"
            )

        def test_ansi_and_missing_timestamp() -> None:
            d = root / "ansi"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(
                d, rate_mbps=0.05, with_ansi=True, add_missing_ts_line=True
            )
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert res["memory"]["verdict"] == "pass"
            assert res["memory"]["baseline_mb"] == 326
            assert any("missing ISO-8601 timestamp" in w for w in res["warnings"]), res["warnings"]

        def test_missing_census_not_zero() -> None:
            d = root / "nocensus"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(d, rate_mbps=0.05, omit_census=True)
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert res["memory"]["points"] == []
            assert res["memory"]["baseline_mb"] is None
            assert res["memory"]["steady_delta_mb"] is None
            assert res["memory"]["tail_mbps"] is None
            assert res["memory"]["verdict"] is None
            assert "no census lines" in res["warnings"], res["warnings"]

        def test_short_run_absolute_windows() -> None:
            d = root / "short"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(d, rate_mbps=0.05, duration_s=900)
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert res["memory"]["baseline_mb"] == 326
            assert res["memory"]["steady_delta_mb"] is None
            assert res["memory"]["tail_mbps"] is None
            assert res["memory"]["verdict"] is None
            assert any("[1780, 1800]" in w for w in res["warnings"]), res["warnings"]

        def test_raw_wins_and_warns_over_5pct() -> None:
            d = root / "disagree"
            d.mkdir()
            log_p, dmon_p, sum_p = _write_synthetic_soak(
                d,
                rate_mbps=0.05,
                summary_vram_override=9000,
                summary_end_override=100,
            )
            res = analyze_soak(log_p, dmon_p, sum_p)
            assert res["run"]["vram_peak_mb"] == 11553, "raw dmon must win over summary.txt"
            assert res["run"]["named_end_mb"] == 401, "raw census end must win over summary.txt"
            assert any("vram_peak_mb disagrees" in w for w in res["warnings"]), res["warnings"]
            assert any("named_end_mb disagrees" in w for w in res["warnings"]), res["warnings"]

        check("slow leak 0.05 MB/s -> pass (steady-only perf)", test_slow_leak_pass)
        check("measured 0.9 MB/s leak -> fail", test_fast_leak_fail)
        check("100 s and 35 s holes detected (>30 s threshold)", test_hole_detection)
        check("ANSI stripped and missing timestamp skipped", test_ansi_and_missing_timestamp)
        check("missing census emits null and warning", test_missing_census_not_zero)
        check("short run keeps absolute windows (null + warning)", test_short_run_absolute_windows)
        check("raw files win and warn on >5% disagreement with summary.txt", test_raw_wins_and_warns_over_5pct)

    print(f"soak.py: self-test {passed}/{total}")
    return 0 if passed == total else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze Pluto soak logs and output JSON.")
    parser.add_argument("--log", type=Path, default=None, help="Path to game.log")
    parser.add_argument("--dmon", type=Path, default=None, help="Path to nvidia-smi dmon output")
    parser.add_argument("--summary", type=Path, default=None, help="Path to summary.txt")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests")
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    result = analyze_soak(args.log, args.dmon, args.summary)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
