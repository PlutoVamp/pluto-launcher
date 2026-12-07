#!/usr/bin/env python3
"""compare.py <base.log.txt ...> -- <cand.log.txt ...>

Compare two sets of bench.sh logs (control vs candidate) with medians, IQR,
outlier screening, and a deterministic bootstrap 95 % confidence interval.

Examples:
    ./compare.py bench-ab-base*.log.txt -- bench-ab-pfill*.log.txt
    ./compare.py --json base1.log.txt base2.log.txt -- cand1.log.txt cand2.log.txt
"""
import argparse
import json
import random
import statistics as st
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report  # noqa: E402


def split_groups(argv):
    """Split positional args around '--' into (base_logs, cand_logs)."""
    if "--" not in argv:
        raise ValueError("separate base and candidate logs with '--'")
    idx = argv.index("--")
    base, cand = argv[:idx], argv[idx + 1 :]
    if not base or not cand:
        raise ValueError("both sides of '--' need at least one log file")
    return base, cand


def iqr(vals):
    if len(vals) < 2:
        return 0.0
    return report.pct(vals, 75) - report.pct(vals, 25)


def bootstrap_diff_ci(base_vals, cand_vals, resamples=5000, seed=0):
    """Bootstrap 95 % CI for median(cand) - median(base)."""
    if not base_vals or not cand_vals:
        return None
    rng = random.Random(seed)
    nb, nc = len(base_vals), len(cand_vals)
    diffs = []
    for _ in range(resamples):
        sb = [base_vals[rng.randrange(nb)] for _ in range(nb)]
        sc = [cand_vals[rng.randrange(nc)] for _ in range(nc)]
        diffs.append(st.median(sc) - st.median(sb))
    diffs.sort()
    lo = diffs[int(0.025 * (resamples - 1))]
    hi = diffs[int(0.975 * (resamples - 1))]
    return (round(lo, 3), round(hi, 3))


def is_outlier(summary, min_fps=5.0, max_gpu_spikes=3):
    """Flag cold-cache or severely spiked runs."""
    reasons = []
    if summary["fps_median"] is None:
        reasons.append("no fps")
    elif summary["fps_median"] < min_fps:
        reasons.append(f"cold/stalled fps={summary['fps_median']:.1f}")
    if summary.get("gpu_spikes", 0) > max_gpu_spikes:
        reasons.append(f"gpu_spikes={summary['gpu_spikes']}")
    if summary.get("reports", 0) < 5:
        reasons.append(f"short ({summary.get('reports', 0)} reports)")
    return reasons


def find_frametime_csv(log_path):
    """Find a sibling MangoHud CSV for bench-<name>.log.txt (ft-<name>/*.csv or bench-<name>.csv)."""
    p = Path(log_path)
    name = p.name
    for suffix in (".log.txt", ".log"):
        if name.endswith(suffix):
            stem = name[: -len(suffix)]
            break
    else:
        stem = p.stem
    sibling = p.parent / f"{stem}.csv"
    if sibling.is_file():
        return sibling
    if stem.startswith("bench-"):
        ft_dir = p.parent / f"ft-{stem[len('bench-'):]}"
        if ft_dir.is_dir():
            csvs = sorted(ft_dir.glob("*.csv"), key=lambda x: x.stat().st_mtime, reverse=True)
            if csvs:
                return csvs[0]
    return None


def load_group(paths, skip, keep_outliers):
    kept = []
    dropped = []
    for p in paths:
        s = report.parse_log(p, skip=skip)
        if s is None:
            dropped.append((str(p), ["no world frame reports"]))
            continue
        reasons = is_outlier(s)
        if reasons and not keep_outliers:
            dropped.append((str(p), reasons))
            continue
        ft_csv = find_frametime_csv(p)
        if ft_csv is not None:
            ft = report.parse_frametimes(ft_csv)
            if ft is not None:
                s["fps_1pct_low"] = ft["fps_1pct_low"]
                s["ft_p99_ms"] = ft["ft_p99_ms"]
        kept.append(s)
    return kept, dropped


def summarize_metric(base_runs, cand_runs, key, resamples, seed):
    bv = [r[key] for r in base_runs if r.get(key) is not None]
    cv = [r[key] for r in cand_runs if r.get(key) is not None]
    if not bv or not cv:
        return None
    bmed = st.median(bv)
    cmed = st.median(cv)
    diff = cmed - bmed
    pct_diff = (diff / bmed * 100.0) if bmed else 0.0
    ci = bootstrap_diff_ci(bv, cv, resamples=resamples, seed=seed)
    return {
        "base_median": round(bmed, 2),
        "base_iqr": round(iqr(bv), 2),
        "cand_median": round(cmed, 2),
        "cand_iqr": round(iqr(cv), 2),
        "diff": round(diff, 2),
        "pct": round(pct_diff, 1),
        "ci95": ci,
        "significant": bool(ci and (ci[0] > 0 or ci[1] < 0)),
    }


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--skip", type=int, default=6, help="world frame reports skipped at start")
    ap.add_argument("--resamples", type=int, default=5000, help="bootstrap iterations")
    ap.add_argument("--seed", type=int, default=0, help="bootstrap RNG seed")
    ap.add_argument("--keep-outliers", action="store_true", help="include flagged outlier runs")
    ap.add_argument("--json", action="store_true", help="emit comparison as JSON")

    # Separate flags before the positional logs / '--'.
    opts = []
    rest = []
    i = 0
    while i < len(raw):
        tok = raw[i]
        if tok == "--":
            rest.extend(raw[i:])
            break
        if tok in ("--skip", "--resamples", "--seed"):
            opts.extend(raw[i : i + 2])
            i += 2
            continue
        if tok in ("--keep-outliers", "--json", "-h", "--help"):
            opts.append(tok)
            i += 1
            continue
        rest.append(tok)
        i += 1

    args = ap.parse_args(opts)
    try:
        base_paths, cand_paths = split_groups(rest)
    except ValueError as exc:
        ap.error(str(exc))

    base_runs, base_dropped = load_group(base_paths, args.skip, args.keep_outliers)
    cand_runs, cand_dropped = load_group(cand_paths, args.skip, args.keep_outliers)

    metrics_spec = [
        ("fps_median", "fps", "higher"),
        ("fps_1pct_low", "1% low fps", "higher"),
        ("ft_p99_ms", "p99 frametime ms", "lower"),
        ("ms_frame_median", "ms/frame", "lower"),
        ("preparing_ms", "preparing ms", "lower"),
        ("gpu_ms", "GPU ms", "lower"),
        ("copy_back_ms", "copy back ms", "lower"),
        ("textures_waiting_median", "textures waiting", "lower"),
    ]
    results = {}
    for key, _label, _dir in metrics_spec:
        results[key] = summarize_metric(base_runs, cand_runs, key, args.resamples, args.seed)

    # Also compute a pooled per-report fps bootstrap CI when run counts are small.
    base_fps_all = [x for r in base_runs for x in r.get("fps_series", [])]
    cand_fps_all = [x for r in cand_runs for x in r.get("fps_series", [])]
    pooled_ci = bootstrap_diff_ci(base_fps_all, cand_fps_all, resamples=args.resamples, seed=args.seed)

    payload = {
        "base_count": len(base_runs),
        "cand_count": len(cand_runs),
        "base_dropped": base_dropped,
        "cand_dropped": cand_dropped,
        "low_n_warning": min(len(base_runs), len(cand_runs)) < 5,
        "metrics": results,
        "pooled_fps_ci95": pooled_ci,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(f"== compare: {len(base_runs)} base vs {len(cand_runs)} candidate runs")
    for side, dropped in (("base", base_dropped), ("cand", cand_dropped)):
        for path, reasons in dropped:
            print(f"  dropped ({side}): {Path(path).name} ({', '.join(reasons)})")
    if not base_runs or not cand_runs:
        print("  not enough valid runs to compare")
        return 1
    if payload["low_n_warning"]:
        print("  note: fewer than 5 runs per side; treat run-level 95% CI with caution")
    print(f"  {'metric':<18} {'base (IQR)':>18} {'cand (IQR)':>18} {'delta':>18} {'95% CI':>22}")
    for key, label, _dir in metrics_spec:
        m = results[key]
        if not m:
            continue
        ci = f"[{m['ci95'][0]:+.2f}, {m['ci95'][1]:+.2f}]" if m["ci95"] else "n/a"
        star = " *" if m["significant"] else ""
        btxt = f"{m['base_median']:.2f} ({m['base_iqr']:.2f})"
        ctxt = f"{m['cand_median']:.2f} ({m['cand_iqr']:.2f})"
        dtxt = f"{m['diff']:+.2f} ({m['pct']:+.1f}%)"
        print(f"  {label:<18} {btxt:>18} {ctxt:>18} {dtxt:>18} {ci:>22}{star}")
    if pooled_ci:
        print(
            f"  pooled 5 s fps reports ({len(base_fps_all)} vs {len(cand_fps_all)}): "
            f"95% CI [{pooled_ci[0]:+.2f}, {pooled_ci[1]:+.2f}] fps"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
