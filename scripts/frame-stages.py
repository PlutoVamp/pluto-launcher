#!/usr/bin/env python3
"""frame-stages.py: where a frame's time goes, from an arm's own log.

`bar-pair.py` compares arms on the headline numbers. This one opens the frame
report up: the total, the GPU's share, copy-back, and the preparing bucket's own
sub-terms (write watch, bytes under flights, the lists' steps and the texture
refreshes inside them), plus the submission wait for the card.

    scripts/frame-stages.py ab-barmem-bar512 ab-barmem-bar1024
    scripts/frame-stages.py --self-test

Medians over every per-frame line the log holds, so the numbers do not depend on
which second of the run you looked at. `--late 120` restricts to the last 120 s.
"""
from __future__ import annotations

import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ANSI = re.compile(r"\x1b\[[0-9;]*m")

# (key, label, pattern) — the first group is the number, commas allowed.
FIELDS = [
    ("frame_ms", "frame", r"([\d.]+) ms/frame \("),
    ("gpu_ms", "on the GPU", r"([\d.]+) on the GPU"),
    ("back_ms", "copying back", r"([\d.]+) copying back"),
    ("prep_ms", "preparing (total)", r"preparing per frame, the submitting thread: ([\d.]+) ms"),
    ("watch_ms", "  write watch", r"([\d.]+) asking the write watch"),
    ("flights_ms", "  bytes under flights", r"([\d.]+) putting the title's bytes under flights"),
    ("lists_ms", "  lists' steps", r"([\d.]+) in the lists' steps"),
    ("refresh_ms", "    refreshes", r"refreshes ([\d.]+) in \d+ flushes"),
    ("copies_ms", "    copies+fills", r"copies and fills ([\d.]+)"),
    ("cardcopy_ms", "  copies in card memory", r"([\d.]+) for copies in the card's memory"),
    ("send_ms", "  sending the lists", r"([\d.]+) sending the lists"),
    ("cardwait_ms", "waiting for the card", r"([\d.]+) ms waiting for the card in them"),
    ("bufcopies", "buffer copies/frame", r"title buffer copies recorded per frame: ([\d,]+)"),
    ("refresh_n", "refreshes per frame", r"refreshes [\d.]+ in \d+ flushes of ([\d,]+)"),
    ("noop_n", "  of which copy nothing", r"([\d,]+) of them known to copy nothing"),
]


def strip_ansi(text: str) -> str:
    return ANSI.sub("", text)


def values(text: str, pattern: str) -> list[float]:
    return [float(m.group(1).replace(",", "")) for m in re.finditer(pattern, text)]


def late_slice(text: str, seconds: int) -> str:
    """Keep only the lines stamped within `seconds` of the last one."""
    stamped = re.findall(r"(\d\d):(\d\d):(\d\d)\.\d+", text)
    if not stamped:
        return text
    h, m, s = map(int, stamped[-1])
    end = h * 3600 + m * 60 + s
    out = []
    for line in text.splitlines():
        m2 = re.search(r"(\d\d):(\d\d):(\d\d)\.\d+", line)
        if not m2:
            out.append(line)
            continue
        hh, mm, ss = map(int, m2.groups())
        if end - (hh * 3600 + mm * 60 + ss) <= seconds:
            out.append(line)
    return "\n".join(out)


def onset(text: str) -> tuple[float | None, int]:
    """Seconds from the first frame report to the first sustained (two in a row)
    'on the GPU' >= 30 ms. None means censored: it never happened in the arm.

    This is the pre-registered metric for the clock-identity round: a late-window
    percentile cannot tell 'never stalled' from 'stalled late'.
    """
    stamps, gpu = [], []
    for line in text.splitlines():
        m = re.search(r"(\d\d):(\d\d):(\d\d)\.\d+.*?([\d.]+) on the GPU", line)
        if not m:
            continue
        h, mi, s = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        stamps.append(h * 3600 + mi * 60 + s)
        gpu.append(float(m.group(4)))
    if len(gpu) < 2:
        return None, len(gpu)
    for i in range(len(gpu) - 1):
        if gpu[i] >= 30.0 and gpu[i + 1] >= 30.0:
            return float(stamps[i] - stamps[0]), len(gpu)
    return None, len(gpu)


def stages(name: str, late: int | None) -> dict:
    log = ROOT / "bench" / f"bench-{name}.log"
    if not log.exists():
        raise SystemExit(f"frame-stages: no {log}")
    text = strip_ansi(log.read_bytes().decode("utf-8", "replace"))
    if late:
        text = late_slice(text, late)
    row = {"name": name}
    for key, _label, pattern in FIELDS:
        vals = values(text, pattern)
        row[key] = statistics.median(vals) if vals else None
    row["onset_s"], row["samples"] = onset(strip_ansi(log.read_bytes().decode("utf-8", "replace")))
    return row


def show(rows: list[dict]) -> None:
    keys = [k for k, _l, _p in FIELDS]
    width = max(len(label) for _k, label, _p in FIELDS) + 1
    print("".ljust(width) + "".join(r["name"][-12:].rjust(13) for r in rows))
    for key, label, _p in FIELDS:
        cells = []
        for r in rows:
            v = r[key]
            cells.append("-".rjust(13) if v is None else f"{v:13.1f}")
        print(label.ljust(width) + "".join(cells))
    # The gate metric for the clock-identity round.
    for r in rows:
        if r.get("onset_s") is None:
            print(f"\n{r['name']}: onset never (censored at {r['samples']} samples)")
        else:
            s = int(r["onset_s"])
            print(f"\n{r['name']}: onset {s // 60}m{s % 60:02d}s after the first report")
    # The one ratio worth printing: how much of preparing is the refresh walk.
    for r in rows:
        if r["prep_ms"] and r["refresh_ms"]:
            share = 100.0 * r["refresh_ms"] / r["prep_ms"]
            noop = f", {r['noop_n']:.0f} of {r['refresh_n']:.0f} copy nothing" if r["refresh_n"] else ""
            print(f"\n{r['name']}: refreshes are {share:.0f}% of preparing{noop}")


def self_test() -> int:
    sample = """
2026-12-03T15:19:51.000000Z  INFO pluto_gpu::host: 24.0 fps, 41.6 ms/frame (23.0 preparing: copies 12.0 ms 30.0 MB; 1.8 on the GPU; 9.0 copying back)
2026-12-03T15:19:51.000001Z  INFO pluto_gpu::host: preparing per frame, the submitting thread: 20.3 ms in its submissions: 2.3 asking the write watch, 1.5 putting the title's bytes under flights' writes, 11.4 in the lists' steps (refreshes 7.4 in 30 flushes of 7301, 6434 of them known to copy nothing; copies and fills 1.3), 1.2 for copies in the card's memory, 0.1 sending the lists
2026-12-03T15:19:51.000002Z  INFO pluto_gpu::host: title buffer copies recorded per frame: 10, of them 0 continue the one before
2026-12-03T15:19:51.000003Z  INFO pluto_gpu::host: submissions sent ahead per frame: 20.3 in 1.0 settles, 1.6 ms waiting for the card in them
"""
    text = strip_ansi(sample)
    got = {key: (values(text, pat) or [None])[0] for key, _l, pat in FIELDS}
    assert got["frame_ms"] == 41.6, got["frame_ms"]
    assert got["gpu_ms"] == 1.8
    assert got["prep_ms"] == 20.3
    assert got["lists_ms"] == 11.4
    assert got["refresh_ms"] == 7.4
    assert got["refresh_n"] == 7301
    assert got["noop_n"] == 6434
    assert got["bufcopies"] == 10
    assert got["cardwait_ms"] == 1.6
    assert got["back_ms"] == 9.0
    # The late slice keeps only what is inside its window; with one stamp it
    # keeps everything, so this checks the parser rather than the clock.
    assert late_slice(text, 120)
    # One 1.8 ms sample: censored. Two 30+ ms samples in a row: onset at the first.
    assert onset(text)[0] is None, onset(text)
    slow = sample.replace("1.8 on the GPU", "31.0 on the GPU")
    assert onset(slow)[0] is None, "one slow sample is not sustained"
    assert onset(slow + "\n" + slow)[0] == 0.0, "two in a row is onset at the first"
    print("self-test: ok")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        return self_test()
    late = None
    names = []
    i = 0
    while i < len(argv):
        if argv[i] == "--late":
            late = int(argv[i + 1])
            i += 2
            continue
        names.append(argv[i])
        i += 1
    if not names:
        print(__doc__, file=sys.stderr)
        return 2
    show([stages(n, late) for n in names])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
