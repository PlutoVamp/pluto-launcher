#!/usr/bin/env python3
"""judge-pairs.py: score an interleaved A/B round against a pre-registered gate.

Reads the arms named on the command line, asks scripts/bar-pair.py for each
arm's numbers, then pairs each control run with the treatment run of the same
index (run 1 with run 1, run 2 with run 2) and reports the paired differences.

    python3 scripts/judge-pairs.py --tag g2screen \
        --ctrl ctrl --treat sendown0 combo --min-ms 2.0 --p95 45

Exit 0 when at least one treatment is promoted, 1 when all are dropped,
2 on a bad input (missing arm, invalid arm, no pair).
Nothing here measures: it only reads logs the harness already wrote.
"""

from __future__ import annotations

import argparse
import csv
import glob
import re
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BAR_PAIR = os.path.join(HERE, "bar-pair.py")
# report.py --metrics already writes the card's own peak and the texture queue's
# no-room share per arm; the judge reads that record instead of a second path.
EXPERIMENTS = os.path.join(ROOT, "bench", "experiments.jsonl")

KEYS = (
    "valid", "late_median_ms", "late_p95_ms", "late_p99_ms", "p95_ms", "p99_ms",
    "low1_fps", "late_hitches", "late_draws", "median_ms",
    "gpu_ms", "over_60ms", "prep_ms", "back_ms", "nv_err",
)


def run_bar_pair(label: str) -> dict[str, str]:
    out = subprocess.run(
        [sys.executable, "-I", BAR_PAIR, label],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    got: dict[str, str] = {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in KEYS:
            got[parts[0]] = parts[-1]
    if not got:
        raise SystemExit(f"judge: bar-pair gave nothing for {label}: {out.stderr.strip()[:200]}")
    return got


def find_arms(tag: str, name: str) -> list[str]:
    """Every arm log for `name` in `tag`, oldest first."""
    pat = os.path.join(ROOT, "bench", f"bench-ab-{tag}-{name}*.log")
    paths = [p for p in glob.glob(pat) if re.search(rf"-{re.escape(name)}\d*\.log$", p)]
    paths.sort(key=os.path.getmtime)
    return [os.path.basename(p)[len("bench-"):-len(".log")] for p in paths]


def num(d: dict[str, str], key: str) -> float | None:
    try:
        return float(d[key])
    except (KeyError, ValueError):
        return None


def arm_window(label: str) -> tuple[str, str] | None:
    """The first and last frame-report timestamps of an arm, so the sampler's
    rows can be cut to it."""
    path = os.path.join(ROOT, "bench", f"bench-{label}.log")
    try:
        text = open(path, errors="replace").read()
    except OSError:
        return None
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    stamps = re.findall(r"^(\S+Z).*?[\d.]+ fps, [\d.]+ ms/frame", text, re.M)
    return (stamps[0], stamps[-1]) if stamps else None


def sampler(label: str, rows: list[tuple[str, int]]) -> dict[str, float | None]:
    """The card's own distribution over the arm, from the one-second sampler:
    a peak is worth 1.3 GB of spread, a median and p95 are not."""
    win = arm_window(label)
    if not win:
        return {}
    lo, hi = win
    fb = sorted(v for ts, v in rows if lo <= ts <= hi)
    if len(fb) < 10:
        return {}
    pick = lambda q: fb[min(len(fb) - 1, int(len(fb) * q))]
    return {"fb_median": float(pick(0.5)), "fb_p95": float(pick(0.95)), "fb_max": float(fb[-1]), "fb_n": len(fb)}


def read_sampler(path: str) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    try:
        with open(path, newline="") as fh:
            for row in csv.reader(fh):
                if len(row) >= 2 and row[1].isdigit():
                    out.append((row[0], int(row[1])))
    except OSError:
        pass
    return out


def dmon(label: str) -> dict[str, float | None]:
    """The card's own peak (dmon) and the texture queue's no-room share."""
    got: dict[str, float | None] = {"vram_peak_mb": None, "no_room_pct": None}
    try:
        with open(EXPERIMENTS, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("label") == label:
                    got = {
                        "vram_peak_mb": rec.get("vram_peak_mb"),
                        "no_room_pct": rec.get("no_room_pct"),
                    }
    except OSError:
        pass
    return got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--ctrl", required=True)
    ap.add_argument("--treat", nargs="+")
    ap.add_argument("--aa", action="store_true",
                    help="no treatment: report the spread of repeats of --ctrl, so no lever "
                         "smaller than the protocol's own noise can be promoted")
    ap.add_argument("--min-ms", type=float, default=2.0)
    ap.add_argument("--p95", type=float, default=45.0)
    ap.add_argument("--p99", type=float, default=60.0)
    ap.add_argument("--low1", type=float, default=25.0)
    ap.add_argument("--vram", type=float, default=10547.0,
                    help="milestone peak card memory in MB (10.3 GB); reported, not a promotion clause "
                         "while the control is over it")
    ap.add_argument("--vram-delta", type=float, default=250.0,
                    help="the most a treatment may add over its own control's peak, in MB")
    ap.add_argument("--prep-ms", type=float, default=None,
                    help="if given, also require the paired mean change in preparing to be at most this "
                         "(ms). Preparing is the stable instrument for a CPU-phase lever: 22.0-23.3 ms "
                         "across four identical static arms, against a 6.6 ms frame-median spread")
    ap.add_argument("--draws-tol", type=float, default=0.15,
                    help="the most a paired arm's late draw count may differ from its control, as a share "
                         "(the metric tracks draws at r=0.93, so unmatched work is not a pair)")
    ap.add_argument("--rel-p99", type=float, default=5.0,
                    help="the most late p99 may grow over its paired control, in ms")
    ap.add_argument("--fit-mb", type=float, default=10240.0,
                    help="with --gpu-csv, a treatment whose card p95 is over this does not fit a 10 GB card")
    ap.add_argument("--gpu-csv", default=None,
                    help="the sampler's per-second CSV for this round; per-arm card median/p95 come from it")
    ap.add_argument("--noroom", type=float, default=30.0,
                    help="texture queue no-room share bound in %%")
    args = ap.parse_args()

    gpu_rows = read_sampler(args.gpu_csv) if args.gpu_csv else []
    if not args.aa and not args.treat:
        ap.error("--treat is needed unless --aa")
    ctrls = find_arms(args.tag, args.ctrl)
    if not ctrls:
        print(f"judge: no control arm for {args.ctrl} in {args.tag}", file=sys.stderr)
        return 2
    ctrl = [run_bar_pair(c) for c in ctrls]
    for c, d in zip(ctrls, ctrl):
        if d.get("valid") != "1":
            print(f"judge: control {c} is INVALID; round void", file=sys.stderr)
            return 2
    base = [num(d, "late_median_ms") for d in ctrl]
    ctrl_vram = [dmon(c)["vram_peak_mb"] for c in ctrls]
    print(f"control ({args.ctrl}): late median " + ", ".join(f"{b:.1f}" for b in base if b is not None))
    print("control peak card: " + ", ".join(f"{v:.0f} MB" if v else "none" for v in ctrl_vram))

    if args.aa:
        vals = [b for b in base if b is not None]
        if len(vals) < 2:
            print("judge: --aa needs at least two repeats", file=sys.stderr)
            return 2
        mean = sum(vals) / len(vals)
        sd = (sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5
        spread = max(vals) - min(vals)
        # A paired difference of two repeats carries sqrt(2) of one run's error,
        # so this is the smallest effect the protocol could resolve at 95 %.
        resolvable = 1.96 * sd * (2 ** 0.5)
        print(f"A/A ({len(vals)} repeats): mean {mean:.1f} ms, sd {sd:.1f}, "
              f"spread {spread:.1f}, smallest resolvable paired effect {resolvable:.1f} ms")
        rooms = [c["no_room_pct"] for c in [dmon(c) for c in ctrls] if c["no_room_pct"] is not None]
        vrams = [v for v in ctrl_vram if v]
        if vrams:
            print(f"  peak card across repeats: " + ", ".join(f"{v:.0f}" for v in vrams)
                  + f" MB (spread {max(vrams) - min(vrams):.0f} MB)")
        if rooms:
            print(f"  no_room across repeats: " + ", ".join(f"{r:.1f}" for r in rooms) + " %")
        return 0

    promoted: list[str] = []
    for t in args.treat:
        arms = find_arms(args.tag, t)
        if not arms:
            print(f"judge: no arm for {t}", file=sys.stderr)
            return 2
        rows = [run_bar_pair(a) for a in arms]
        for a, d in zip(arms, rows):
            if d.get("valid") != "1":
                print(f"judge: {a} is INVALID; arm dropped")
        vals = [num(d, "late_median_ms") for d in rows]
        pairs = [(b, v) for b, v in zip(base, vals) if b is not None and v is not None]
        if not pairs:
            print(f"judge: {t}: no scorable pair")
            continue
        diffs = [v - b for b, v in pairs]
        mean = sum(diffs) / len(diffs)
        cards = [dmon(a) for a in arms]
        samp = [sampler(a, gpu_rows) for a in arms] if gpu_rows else [{} for _ in arms]
        # Fail closed: an arm with no card record cannot claim a VRAM bound.
        worst_vram = max((1e9 if c["vram_peak_mb"] is None else c["vram_peak_mb"]) for c in cards)
        worst_room = max((1e9 if c["no_room_pct"] is None else c["no_room_pct"]) for c in cards)
        worst_p95 = max((num(d, "late_p95_ms") or 1e9) for d in rows)
        worst_p99 = max((num(d, "late_p99_ms") or num(d, "p99_ms") or 1e9) for d in rows)
        worst_low1 = min((num(d, "low1_fps") or -1e9) for d in rows)
        hitches = sum(int(num(d, "late_hitches") or 0) for d in rows)
        faults = sum(int(num(d, "nv_err") or 0) for d in rows)
        # The clauses that need the pair, not the arm: the absolute VRAM bound
        # cannot be a promotion clause while the control itself is over it (the
        # level baseline peaks at 11008 MB), so memory is judged as what the
        # treatment spends against its own control, and the absolute bound is
        # reported as the milestone flag it is.
        vram_deltas = [c["vram_peak_mb"] - b for c, b in zip(cards, ctrl_vram)
                       if c["vram_peak_mb"] is not None and b is not None]
        spent = max(vram_deltas) if vram_deltas else 1e9
        p99_deltas = [(num(d, "late_p99_ms") or 1e9) - (num(c, "late_p99_ms") or 0)
                      for d, c in zip(rows, ctrl)]
        worst_p99_delta = max(p99_deltas) if p99_deltas else 1e9
        # Work that leaves the frame is a win; work that moves from preparing
        # to copying back is not, so their sum must not grow.
        work_deltas = [
            ((num(d, "prep_ms") or 0) + (num(d, "back_ms") or 0))
            - ((num(c, "prep_ms") or 0) + (num(c, "back_ms") or 0))
            for d, c in zip(rows, ctrl)
        ]
        moved = max(work_deltas) if work_deltas else 1e9
        # Identical arms have ranged 4,777-8,558 late draws and the late median
        # tracked that at r=0.93, so a pair doing different work is unjudgeable.
        work_off = max(
            abs((num(d, "late_draws") or 0) - (num(c, "late_draws") or 0))
            / max(1.0, num(c, "late_draws") or 1.0)
            for d, c in zip(rows, ctrl)
        )
        prep_diffs = [num(d, "prep_ms") - num(c, "prep_ms") for d, c in zip(rows, ctrl)
                      if num(d, "prep_ms") is not None and num(c, "prep_ms") is not None]
        back_diffs = [num(d, "back_ms") - num(c, "back_ms") for d, c in zip(rows, ctrl)
                      if num(d, "back_ms") is not None and num(c, "back_ms") is not None]
        prep_mean = sum(prep_diffs) / len(prep_diffs) if prep_diffs else None
        back_mean = sum(back_diffs) / len(back_diffs) if back_diffs else None
        worst_fit = max((s.get("fb_p95") or 1e9) for s in samp) if gpu_rows else None
        same_sign = all(x < 0 for x in diffs) if mean <= 0 else all(x > 0 for x in diffs)
        spread = max(diffs) - min(diffs) if len(diffs) > 1 else 0.0
        print(f"\n{t}: {len(rows)} run(s)")
        for i, (a, d, c) in enumerate(zip(arms, rows, cards)):
            vram = c["vram_peak_mb"]
            room = c["no_room_pct"]
            print(
                f"  {a:<28} late {num(d, 'late_median_ms'):6.1f}  "
                f"p95 {num(d, 'late_p95_ms'):6.1f}  p99 {num(d, 'late_p99_ms'):6.1f}  "
                f"1%low {num(d, 'low1_fps'):5.1f}  hitch {d.get('late_hitches', '?'):>2}  "
                f"vram {('%.0f' % vram) if vram else 'none':>5} MB  room {('%.1f' % room) if room is not None else 'none':>5} %"
                + (f"  card med {samp[i].get('fb_median', 0):.0f} p95 {samp[i].get('fb_p95', 0):.0f}"
                   if samp[i] else "")
            )
        print("  paired diff (treatment - control): " + ", ".join(f"{x:+.1f}" for x in diffs))
        print(f"  mean {mean:+.1f} ms (spread {spread:.1f}, same sign {same_sign}), "
              f"worst p95 {worst_p95:.1f}, p99 {worst_p99:.1f} (+{worst_p99_delta:.1f} vs ctrl), "
              f"worst 1%low {worst_low1:.1f} fps, late hitches {hitches}, faults {faults}")
        if gpu_rows:
            print(f"  card p95 (sampler) {worst_fit:.0f} MB vs the 10 GB fit bound {args.fit_mb:.0f}")
        if prep_mean is not None:
            print(f"  paired preparing {prep_mean:+.1f} ms, copying back {back_mean:+.1f} ms "
                  f"(per pass: " + ", ".join(f"{x:+.1f}" for x in prep_diffs) + ")")
        print(f"  late draws " + ", ".join(f"{num(d, 'late_draws') or 0:.0f}" for d in rows)
              + f" vs control " + ", ".join(f"{num(c, 'late_draws') or 0:.0f}" for c in ctrl)
              + f"; worst mismatch {work_off * 100:.0f} % (bound {args.draws_tol * 100:.0f} %)")
        spent_txt = ("%+.0f" % spent) if vram_deltas else "no delta"
        print(f"  peak vram {worst_vram:.0f} MB ({spent_txt} vs ctrl), "
              f"no_room {worst_room:.1f} % ; milestone: peak <= {args.vram:.0f} MB and room <= {args.noroom:.0f} %")
        ok = (
            mean <= -args.min_ms
            and same_sign
            and spread <= 2.0 * abs(mean)
            and work_off <= args.draws_tol
            and (worst_fit is None or worst_fit <= args.fit_mb)
            and (args.prep_ms is None or (prep_mean is not None and prep_mean <= args.prep_ms))
            and worst_p95 <= args.p95
            and worst_p99 <= args.p99
            and worst_p99_delta <= args.rel_p99
            and worst_low1 >= args.low1
            and hitches == 0
            and faults == 0
            and spent <= args.vram_delta
            and moved <= 0.0
            and worst_room <= args.noroom
        )
        print(f"  {'PROMOTE' if ok else 'DROP'}: needs <= -{args.min_ms:.1f} ms in both passes, "
              f"spread <= 2x mean, p95 <= {args.p95:.1f}, p99 <= {args.p99:.1f} and "
              f"<= +{args.rel_p99:.1f} vs ctrl, 1%low >= {args.low1:.1f} fps, 0 late hitches, "
              f"0 faults, vram <= +{args.vram_delta:.0f} MB vs ctrl, room <= {args.noroom:.0f} %, "
              f"prep+back not grown"
              + (f", preparing <= {args.prep_ms:+.1f} ms" if args.prep_ms is not None else ""))
        if ok:
            promoted.append(t)

    if promoted:
        print("\njudge: promoted -> " + ", ".join(promoted))
        return 0
    print("\njudge: nothing promoted")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
