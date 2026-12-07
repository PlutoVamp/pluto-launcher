#!/usr/bin/env python3
"""Compare two g1-soak runs on the figures the BAR arm pre-registered.

Reads each run's game log (bench/bench-<name>.log) and the soak dir's
dmon/summary, and prints peak fb, the census's BAR figure, frame times and
no_room. Numbers only; it never decides a verdict.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def parse(name):
    log = ROOT / "bench" / f"bench-{name}.log"
    out = {"name": name}
    # An arm bench.sh marked INVALID (the card hung, or the picture went black)
    # or VOID (nothing rendered) is not a measurement of its setting. Say so in
    # the table instead of letting a frozen run read as a fast one.
    console = ROOT / "bench" / f"bench-ab-{name}-console.log"
    out["valid"] = 1
    if console.exists():
        ctxt = console.read_bytes().decode("utf-8", "replace")
        if re.search(r"INVALID", ctxt):
            out["valid"] = 0
            out["invalid_why"] = "INVALID in the console log (hang or black)"
        elif re.search(r"is SHORT", ctxt):
            out["valid"] = 0
            out["invalid_why"] = "SHORT (the title ended before the arm did)"
        elif re.search(r"is VOID", ctxt):
            out["valid"] = 0
            out["invalid_why"] = "VOID (nothing rendered)"
    if not log.exists():
        out["error"] = f"no {log}"
        return out
    # A handful of reports is not an arm (the title suspended early); say so even
    # when there is no console log to carry bench.sh's own SHORT line.
    body = log.read_bytes().decode("utf-8", "replace")
    if len(re.findall(r"\d+ fps, \d", body)) < 20:
        out["valid"] = 0
        out["invalid_why"] = "too few frame reports to be an arm"
    txt = log.read_bytes().decode("utf-8", "replace")

    fb, bar1 = [], []
    dmon = Path(f"/tmp/opencode/g1-soak-{name}/dmon.txt")
    for cand in (dmon, ROOT / "bench" / f".." / "bench" / "out" / name / "dmon.txt"):
        if cand.exists():
            dмон = None
            for line in cand.read_text().splitlines():
                p = line.split()
                if len(p) >= 3 and p[0].isdigit():
                    fb.append(int(p[1]))
                    bar1.append(int(p[2]))
            break
    out["fb_peak"] = max(fb) if fb else None
    if out["fb_peak"] is None:
        # ab.sh runs print their own peak instead of keeping dmon's series.
        m = re.search(r"card memory\s+\d+ MB before -> (\d+) of \d+ MB at most", txt)
        if m:
            out["fb_peak"] = int(m.group(1))
    # dmon's third column is BAR1 use: the aperture the title-memory windows
    # land in when they live in card memory (`nvidia-smi -q -d MEMORY`).
    out["bar1_peak"] = max(bar1) if bar1 else None

    used, bar, blocks, unnamed = [], [], [], []
    for m in re.finditer(
        r"by kind: \d+ MB host copies.*?, \d+ MB other host textures.*?, "
        r"(\d+) MB texture blocks \((\d+) MB of them free\).*?, \d+ MB staging.*?, "
        r"\d+ MB card sides.*?, \d+ MB windows on the card, (\d+) MB windows in mapped.*?; "
        r"(-?\d+) MB of our use of (\d+) MB", txt):
        blocks.append(int(m.group(1)))
        bar.append(int(m.group(3)))
        unnamed.append(int(m.group(4)))
        used.append(int(m.group(5)))
    for key, series in (("used_peak", used), ("bar_peak", bar),
                        ("blocks_peak", blocks), ("unnamed_peak", unnamed)):
        out[key] = max(series) if series else None

    frames = [(float(a), float(b)) for a, b in
              re.findall(r"(\d+\.\d+) fps, (\d+\.\d+) ms/frame", txt)]
    # The frame line's own split: where the time goes, and how many draws the
    # scene asked for (a scene change shows up here before it shows in ms).
    parts = re.findall(
        r"([\d.]+) preparing: copies ([\d.]+) ms ([\d.]+) MB, textures ([\d.]+) ms ([\d.]+) MB; "
        r"([\d.]+) on the GPU; ([\d.]+) copying back .*?card fetch wait ([\d.]+) ms\), "
        r"(\d+) draws/frame", txt)
    if parts:
        tail = parts[len(parts) * 2 // 3:]
        def med(vals):
            vals = sorted(vals)
            return round(vals[len(vals) // 2], 1)
        out["prep_ms"] = med([float(x[0]) for x in tail])
        # The copy phase on its own: the serial work the submit thread does for
        # title memory, in milliseconds and megabytes, so a copy-side lever can
        # be judged on its own numbers rather than the frame's.
        out["copies_ms"] = med([float(x[1]) for x in tail])
        out["copies_mb"] = med([float(x[2]) for x in tail])
        out["tex_ms"] = med([float(x[3]) for x in tail])
        out["tex_mb"] = med([float(x[4]) for x in tail])
        out["gpu_ms"] = med([float(x[5]) for x in tail])
        out["back_ms"] = med([float(x[6]) for x in tail])
        out["fetch_wait_ms"] = med([float(x[7]) for x in tail])
        out["draws"] = int(tail[-1][8])
        # Draws over the same late window the median covers: a pair whose arms
        # did very different amounts of work is not a pair (2026-12-04: four
        # identical arms ranged 4,777-8,558 late draws, and the late median
        # tracked them at r=0.93).
        out["late_draws"] = int(med([int(x[8]) for x in tail]))
    ms = [f[1] for f in frames]
    if ms:
        ms_sorted = sorted(ms)
        out["frames"] = len(ms)
        out["median_ms"] = round(ms_sorted[len(ms_sorted) // 2], 1)
        out["p95_ms"] = round(ms_sorted[int(len(ms_sorted) * 0.95)], 1)
        out["p99_ms"] = round(ms_sorted[min(len(ms_sorted) - 1, int(len(ms_sorted) * 0.99))], 1)
        # 1 % low as fps: the smoothness gate states it in fps, not ms.
        out["low1_fps"] = round(1000.0 / ms_sorted[min(len(ms_sorted) - 1, int(len(ms_sorted) * 0.99))], 1)
        out["over_60ms"] = sum(1 for v in ms if v > 60)
        # The late window is the last third IN TIME (file order), not the slowest
        # third of the sorted list: the sorted slice describes the slow population,
        # which for a bimodal run is the stall itself and made every "late median"
        # read as the stall's median (found 2026-12-04).
        late = ms[len(ms) * 2 // 3:]
        out["late_median_ms"] = round(sorted(late)[len(late) // 2], 1)
        out["late_p95_ms"] = round(sorted(late)[min(len(late) - 1, int(len(late) * 0.95))], 1)
        out["late_p99_ms"] = round(sorted(late)[min(len(late) - 1, int(len(late) * 0.99))], 1)
        # A hitch after warm-up is a fail even when the median passes, so the
        # late window counts its own >100 ms frames instead of hiding them in
        # an average.
        out["late_hitches"] = sum(1 for v in late if v > 100)

    # Counted counters: work the layer numbers itself, not wall-clock samples of
    # the frame. They move far less than the frame median does (2026-12-08), so
    # they can judge a lever the frame-time floor cannot.
    thin = [(float(m.group(2)), int(m.group(1))) for m in re.finditer(
        r"list calls translated by threads of ours per frame \(PLUTO_THIN\): (\d+) in ([\d.]+) ms", txt)]
    if thin:
        tail = thin[len(thin) * 2 // 3:]
        out["list_ms"] = round(sorted(x[0] for x in tail)[len(tail) // 2], 1)
        out["list_calls"] = int(sorted(x[1] for x in tail)[len(tail) // 2])
        # Per call, not per frame: the total follows the scene's draw count, the
        # cost of one call does not.
        out["list_us"] = round(out["list_ms"] * 1000.0 / out["list_calls"], 2) if out["list_calls"] else None
    land = re.findall(r"landed per frame: (\d+) pieces.*?of their (\d+) pages of 4 KiB (\d+) with a new byte \(([\d.]+) MB\)", txt)
    if land:
        tail = land[len(land) * 2 // 3:]
        out["land_pages"] = int(sorted(int(x[1]) for x in tail)[len(tail) // 2])
        out["land_new_mb"] = round(sorted(float(x[3]) for x in tail)[len(tail) // 2], 1)
    rooms = re.findall(r"the texture queue's room:.*?(\d+) of (\d+) textures", txt)
    no_room = re.findall(r"no_room[=: ]+(\d+)/(\d+)", txt)
    if no_room:
        out["no_room"] = no_room[-1]
    out["nv_err"] = txt.count("NV_ERR_NO_MEMORY")
    return out


def main():
    names = sys.argv[1:]
    if not names:
        print("usage: bar-pair.py <control-run> <arm-run>", file=sys.stderr)
        return 2
    rows = [parse(n) for n in names]
    keys = ["valid", "fb_peak", "bar1_peak", "used_peak", "blocks_peak", "bar_peak", "unnamed_peak",
            "median_ms", "late_median_ms", "late_p95_ms", "late_p99_ms", "p95_ms", "p99_ms",
            "low1_fps", "over_60ms", "late_hitches", "frames",
            "prep_ms", "copies_ms", "copies_mb", "tex_ms", "tex_mb",
            "gpu_ms", "back_ms", "fetch_wait_ms", "draws", "late_draws",
            "list_ms", "list_calls", "list_us", "land_pages", "land_new_mb", "nv_err"]
    width = max(len(k) for k in keys) + 1
    print("".ljust(width) + "".join(r["name"].rjust(12) for r in rows))
    for k in keys:
        print(k.ljust(width) + "".join(str(r.get(k, "-")).rjust(12) for r in rows))
    for r in rows:
        if "error" in r:
            print(f"{r['name']}: {r['error']}", file=sys.stderr)
        if r.get("valid") == 0:
            print(f"{r['name']}: NOT A MEASUREMENT - {r.get('invalid_why','')}; "
                  f"exclude it from the gate", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
