#!/usr/bin/env python3
"""presets-measured.py: one finished preset arm -> one row in
bench/presets-measured.json, the file gui/play_state.py and site/build.py read.

    bench/presets-measured.py --res 1440 --upscaler dlss-quality \
        --label ab-preset-1440dlssq \
        --vram-csv /tmp/opencode/gpu-preset1440.csv

Row, keyed "<PLUTO_RES>/<PLUTO_UPSCALER>" exactly as scripts/presets.sh names
the preset:

    median_ms      the arm's median `ms/frame` world reports, from report.py's
                   own parse_log() (the same number its `--json` prints)
    vram_p95_mb    the sampler's fb_mb p95 over the arm's own frame-report
                   window, by judge-pairs.py's rule (nearest rank, >=10 rows)
    faults         fault lines in the arm's game log (report.py's DRIVER_ERROR)
                   and the console's per-arm `driver errors` kernel count,
                   whichever is higher; 0 means neither saw one
    label, ts_utc  the run label, and the arm log's first timestamp (UTC)

The arm's files, all written by the harness for one label:

    --log          bench/bench-<label>.log.txt  (stripped game log; bench.sh
                   writes it after every run, and report.py reads it)
    --console-log  bench/bench-ab-<label>-console.log  (ab.sh's tee; its
                   `driver errors N` line is the per-arm kernel fault count)
    --vram-csv     bench/vram-<label>.csv  or the round's gpu-sampler.sh CSV
                   (`utc,fb_mb,...`, the same one judge-pairs.py joins)

The row is recomputed from those files, not copied from experiments.jsonl: an
arm that faulted never gets an experiments row (ab.sh stops the round before
report.py --jsonl), so its fault count and card p95 would be lost there.

A missing or unusable input exits 2 and writes nothing. Existing rows for
other presets are kept. Never commit: the user commits.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# The arm's own parser and fault regex: one definition of a frame report and
# of a driver fault, not a second copy that can drift.
sys.path.insert(0, str(HERE))
import report  # noqa: E402

RES_PRESETS = ("720-1080", "1080", "1080-1440", "1440", "4k")
UPSCALE_MODES = ("dlaa", "quality", "balanced", "performance", "ultraperformance")
# A frame-report line as judge-pairs.py's arm_window() finds it, timestamp
# included, so the sampler rows can be cut to this arm.
FRAME_REPORT = re.compile(r"^(\S+Z).*?[\d.]+ fps, [\d.]+ ms/frame", re.M)
DRIVER_ERRORS_LINE = re.compile(r"driver errors\s+(\d+)")
# judge-pairs.py drops an arm whose window holds fewer sampler rows.
MIN_SAMPLES = 10


def fail(message: str) -> "None":
    print(f"presets-measured.py: {message}", file=sys.stderr)
    raise SystemExit(2)


def read_text(path: Path, what: str) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        fail(f"no {what} at {path}: {exc}")


def upscaler_ids() -> tuple[str, ...]:
    return ("title",) + tuple(f"dlss-{m}" for m in UPSCALE_MODES) + tuple(
        f"fsr-{m}" for m in UPSCALE_MODES)


def resolve_upscaler(res: str, upscaler: str) -> str:
    """The upscaler that actually runs, as scripts/presets.sh applies it.

    `title` at 1080 and at 4k is the title's FidelityFX path at a named scale:
    1080 goes through fsr-quality, 4k through dlss-quality (I-0045, I-0049:
    native AA crashes, and the FSR path crashes at a 2560x1440 scene).
    Keying the row by the request would file a run under a preset it did not
    use, so the key is what ran.
    """
    if upscaler == "title":
        if res == "1080":
            return "fsr-quality"
        if res == "4k":
            return "dlss-quality"
    return upscaler


def arm_window(text: str) -> tuple[str, str] | None:
    """The arm's first and last frame-report timestamps, as written.

    Kept as strings on purpose: judge-pairs.py's sampler() cuts the CSV with
    the same string comparison, and its p95 is the number the gates were read
    from. Parsing to epoch would move a row that lands on the first report's
    second into the window and change the rank.
    """
    stamps = [m.group(1) for m in FRAME_REPORT.finditer(text)]
    return (stamps[0], stamps[-1]) if stamps else None


def read_sampler(path: Path) -> list[tuple[str, int]]:
    """(utc, fb_mb) rows from gpu-sampler.sh's CSV; its header is skipped."""
    rows: list[tuple[str, int]] = []
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as fh:
            for row in csv.reader(fh):
                if len(row) >= 2 and row[1].strip().isdigit():
                    rows.append((row[0].strip(), int(row[1].strip())))
    except OSError as exc:
        fail(f"no card sampler CSV at {path}: {exc}")
    return rows


def vram_p95(rows: list[tuple[str, int]],
             window: tuple[str, str]) -> float | None:
    """fb_mb p95 inside the arm's window by judge-pairs.py's nearest-rank rule."""
    lo, hi = window
    fb = sorted(value for stamp, value in rows if lo <= stamp <= hi)
    if len(fb) < MIN_SAMPLES:
        return None
    return float(fb[min(len(fb) - 1, int(len(fb) * 0.95))])


def median_ms(log_path: Path) -> float | None:
    """The arm's median `ms/frame`, exactly as report.py --json reports it."""
    summary = report.parse_log(str(log_path))
    if summary is None:
        return None
    value = summary.get("ms_frame_median")
    return float(value) if value is not None else None


def fault_count(log_text: str, console_text: str) -> int | None:
    """Faults seen in this arm: its game log, or its console's kernel count.

    A device removal can appear in the game log without a kernel Xid (F-0075),
    and a kernel Xid can close the run before the game logs anything, so the
    higher of the two is the arm's count. A console log with no `driver errors`
    line did not reach bench.sh's memory block: the arm never finished.
    """
    log_lines = sum(1 for line in log_text.splitlines()
                    if report.DRIVER_ERROR.search(line))
    match = DRIVER_ERRORS_LINE.search(console_text)
    if match is None:
        return None
    return max(log_lines, int(match.group(1)))


def arm_ts(text: str) -> str | None:
    """The arm's first timestamp, as the file names and notes use UTC."""
    for line in text.splitlines():
        stamp = report.any_stamp(line)
        if stamp is not None:
            return datetime.fromtimestamp(
                stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def upsert(path: Path, key: str, row: dict) -> None:
    """Write the row without losing other presets; never leave half a file."""
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            fail(f"{path} is not readable JSON ({exc}); not overwriting it")
        if not isinstance(data, dict):
            fail(f"{path} is not a JSON object; not overwriting it")
    data[key] = row
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".presets-measured.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp_name, path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        fail(f"cannot write {path}: {exc}")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="Record one finished preset arm in bench/presets-measured.json.")
    ap.add_argument("--res", required=True, choices=RES_PRESETS,
                    help="PLUTO_RES value the arm ran")
    ap.add_argument("--upscaler", required=True,
                    help="PLUTO_UPSCALER value the arm ran: " + ", ".join(upscaler_ids()))
    ap.add_argument("--label", required=True, help="the arm's bench label")
    ap.add_argument("--log", type=Path,
                    help="default bench/bench-<label>.log.txt")
    ap.add_argument("--console-log", type=Path,
                    help="default bench/bench-ab-<label>-console.log")
    ap.add_argument("--vram-csv", type=Path,
                    help="the sampler CSV covering this arm; default bench/vram-<label>.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "bench" / "presets-measured.json",
                    help="results file (default bench/presets-measured.json; "
                         "presets-trials.json keys each row by its round label too)")
    args = ap.parse_args(argv)

    upscaler = args.upscaler.strip()
    if upscaler not in upscaler_ids():
        fail(f"--upscaler={upscaler} is not one of " + ", ".join(upscaler_ids()))
    effective = resolve_upscaler(args.res, upscaler)
    if effective != upscaler:
        print(f"presets-measured.py: PLUTO_RES={args.res} with the title's own "
              f"upscaler runs {effective}; keying the row by what ran",
              file=sys.stderr)

    label = args.label
    log_path = args.log or HERE / f"bench-{label}.log.txt"
    console_path = args.console_log or HERE / f"bench-ab-{label}-console.log"
    vram_path = args.vram_csv or HERE / f"vram-{label}.csv"

    log_text = read_text(log_path, "game log")
    console_text = read_text(console_path, "console log")

    window = arm_window(log_text)
    if window is None:
        fail(f"{log_path} has no frame-report line; the arm measured nothing")
    rows = read_sampler(vram_path)
    p95 = vram_p95(rows, window)
    if p95 is None:
        fail(f"{vram_path} has fewer than {MIN_SAMPLES} sampler rows inside "
             f"{log_path.name}'s window; no card p95 for this arm")
    median = median_ms(log_path)
    if median is None:
        fail(f"{log_path} has no world frame reports to measure")
    faults = fault_count(log_text, console_text)
    if faults is None:
        fail(f"{console_path} has no 'driver errors' line; the arm did not finish")
    ts = arm_ts(log_text)
    if ts is None:
        fail(f"{log_path} has no timestamped line; no run time for the arm")

    key = f"{args.res}/{effective}"
    # The trials file holds one row per round: the round label is part of the
    # key, so a control and a treatment round of the same preset both survive
    # (the second upsert no longer overwrites the first). The release table's
    # keys stay bare.
    if args.out.name == "presets-trials.json":
        key += f":{label}"
    row = {
        "median_ms": median,
        "vram_p95_mb": p95,
        "faults": faults,
        "label": label,
        "ts_utc": ts,
    }
    upsert(args.out, key, row)
    print(f"presets-measured: {key} <- {label}: median {median:.1f} ms, "
          f"card p95 {p95:.0f} MB, {faults} fault(s) -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
