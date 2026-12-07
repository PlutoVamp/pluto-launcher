#!/usr/bin/env python3
"""Standalone post-run evidence builder for pluto-launcher (offline).

Parses an EXISTING bench/soak log, never launches a game or touches a run.
Called by scripts/evidence.sh. Writes bench/result-<name>.json and
bench/env-<name>.txt; with --bundle also a redacted bench/bundles/<name>.tar.gz.
"""
from __future__ import annotations

import argparse
import getpass
import glob
import json
import os
import re
import statistics
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

GATE_DMON_MB = 11004
GATE_NO_ROOM_PCT = 25
TAIL_LINES = 400

PROFILE = {
    "console": "Series S",
    "resolution": "720p",
    "renderer": "native",
    "dlss": "off",
    "frame_generation": "off",
    "ray_tracing": "off",
    "pluto_gpu_guards": 1,
}


def run(cmd, timeout=30):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def percentile(values, q):
    """Nearest-rank percentile of a numeric series."""
    if not values:
        return None
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, int(round((len(ordered) - 1) * q))))
    return round(ordered[k], 2)


def redact(text: str) -> str:
    home = os.path.expanduser("~")
    user = getpass.getuser()
    text = text.replace(home, "~")
    text = re.sub(r"/home/[^/\s:]+", "~", text)
    text = re.sub(r"C:\\Users\\[^\\\s:]+", r"C:\\Users\\<redacted>", text, flags=re.I)
    text = text.replace(f"{user}@", "<user>@")
    text = re.sub(rf"\b{re.escape(user)}\b", "<user>", text)
    return text


def find_artifact(root: Path, run: str, prefix: str) -> str:
    """Locate a cursor/dmon artifact by run name in the session temp dirs."""
    # Shallow only: a recursive walk of /tmp/opencode can contain full git
    # clones and take minutes. All bench runners write one directory deep.
    patterns = [
        f"/tmp/opencode/{prefix}-{run}.txt",
        f"/tmp/opencode/*/{prefix}-{run}.txt",
    ]
    for pattern in patterns:
        for hit in sorted(glob.glob(pattern)):
            return hit
    return ""


def git_info(root: Path, log_text: str):
    head = run(["git", "-C", str(root), "rev-parse", "HEAD"]).strip()
    commit_hint = ""
    m = re.search(r"pluto-nvidia-([0-9a-f]{12})", log_text)
    if m:
        commit_hint = m.group(1)
    if not commit_hint:
        # Authoritative fallback: the commit scripts/base.sh pins today.
        base_script = (root / "scripts/base.sh").read_text(errors="replace")
        m = re.search(r"commit=([0-9a-f]{40})", base_script)
        if m:
            commit_hint = m.group(1)[:12]
    base_sha = ""
    pattern = str(Path(os.path.expanduser("~")) / ".cache/pluto/bases/pluto-nvidia-*")
    for d in sorted(glob.glob(pattern)):
        if commit_hint and not os.path.basename(d).startswith(f"pluto-nvidia-{commit_hint}"):
            continue
        sha = run(["git", "-C", d, "rev-parse", "HEAD"]).strip()
        if sha:
            base_sha = sha
            break
    return head, base_sha


def report_json(log: Path, root: Path):
    out = run(["python3", "-I", str(root / "bench/report.py"), "--json", str(log)], timeout=60)
    try:
        return json.loads(out)
    except (ValueError, TypeError):
        return {}


def collect(root: Path, run_name: str, log: Path, dmon_override: str, cursor_override: str):
    text = log.read_text(errors="replace")
    low = text.lower()
    console_path = root / "bench" / f"console-{run_name}.txt"
    console = console_path.read_text(errors="replace") if console_path.exists() else ""

    rep = report_json(log, root)
    fps_series = [float(x) for x in rep.get("fps_series", []) if isinstance(x, (int, float))]
    ms_series = [float(x) for x in re.findall(r"([0-9.]+)\s+ms/frame", text)]

    fps = {
        "median": rep.get("fps_median") or percentile(fps_series, 0.5),
        "p10": rep.get("fps_p10") or percentile(fps_series, 0.10),
        "p95": percentile(fps_series, 0.95),
        "p99": percentile(fps_series, 0.99),
    }
    ms = {
        "median": rep.get("ms_frame_median") or percentile(ms_series, 0.5),
        "p10": percentile(ms_series, 0.10),
        "p95": percentile(ms_series, 0.95),
        "p99": percentile(ms_series, 0.99),
    }

    # dmon peak: prefer a saved dmon log, fall back to the console card line.
    dmon_path = dmon_override or find_artifact(root, run_name, "dmon")
    peak, peak_source = None, "unavailable"
    if dmon_path and Path(dmon_path).exists():
        dtext = Path(dmon_path).read_text(errors="replace")
        vals = []
        for line in dtext.splitlines()[2:]:
            cols = line.split()
            if len(cols) > 1 and cols[1].isdigit():
                vals.append(int(cols[1]))
        if vals:
            peak, peak_source = max(vals), f"dmon:{dmon_path}"
    if peak is None:
        m = re.search(r"card memory\s+\d+ MB before -> (\d+) of \d+ MB at most", console)
        if m:
            peak, peak_source = int(m.group(1)), "console:card-memory-at-most"

    # Texture room: prefer the console's N-of-M summary; else count raw room lines.
    room, room_source, room_pct = None, "unavailable", None
    m = re.search(r"no room (\d+) of (\d+) looks", console)
    if m:
        n, d = int(m.group(1)), int(m.group(2))
        room, room_source = f"{n}/{d}", "console"
        room_pct = round(100 * n / d, 1) if d else None
    else:
        room_lines = re.findall(r"the texture queue's room: ([^\n]+)", text)
        refused = [r for r in room_lines if "no room" in r]
        if room_lines:
            n, d = len(refused), len(room_lines)
            room, room_source = f"{n}/{d}", "raw-log:room-lines"
            room_pct = round(100 * n / d, 1)

    # Census: "N MB of our use of M MB named by none of these".
    pairs = [(int(a), int(b)) for a, b in re.findall(
        r"(\d+) MB of our use of (\d+) MB named by none of these", text)]
    census = {
        "named_by_none_mb": f"{pairs[0][0]} -> {pairs[-1][0]}" if pairs else None,
        "our_use_mb": f"{pairs[0][1]} -> {pairs[-1][1]}" if pairs else None,
    }

    # Kernel counters since the saved cursor (read-only journalctl).
    cursor = cursor_override or find_artifact(root, run_name, "cursor")
    if cursor and Path(cursor).exists():
        cursor = Path(cursor).read_text(errors="replace").strip()
    xid = nv_err = None
    if cursor:
        j = run(["journalctl", "-k", "--utc", "--cursor", cursor, "--no-pager", "-n", "2000"], timeout=30)
        xid, nv_err = len(re.findall(r"Xid", j, re.I)), len(re.findall(r"NV_ERR_NO_MEMORY", j, re.I))

    head, base_sha = git_info(root, text)
    invalid = ("INVALID" in console or "no world frame reports" in console or not rep.get("reports"))
    missing = []
    if peak is None:
        missing.append("dmon_peak_mb")
    if room_pct is None:
        missing.append("texture_no_room_pct")
    if xid is None or nv_err is None:
        missing.append("kernel_counts")
    gate_fail = (
        (peak is not None and peak > GATE_DMON_MB)
        or (room_pct is not None and room_pct >= GATE_NO_ROOM_PCT)
        or (xid or 0) > 0
        or (nv_err or 0) > 0
        or bool(re.search(r"device removed|0x887A0005", console + text))
    )
    secs = rep.get("secs") or 0
    # Fail closed: an unproven gate is not a PASS.
    verdict = "INVALID" if invalid else ("FAIL" if gate_fail or missing else "PASS")

    # Backend taken from the run log first (the invoking shell of this
    # offline post-run tool is not the arm's shell), env as a fallback.
    backend_log = re.search(r"PLUTO_BACKEND=(\w+)", text + console)
    backend = backend_log.group(1) if backend_log else os.environ.get("PLUTO_BACKEND", "pluto-nvidia")
    return {
        "run": run_name,
        "log": str(log),
        "git_head": head,
        "base_sha": base_sha,
        "backend": backend,
        "profile": PROFILE,
        "duration_s": secs,
        "full_1800s": secs >= 1700,
        "frame_reports": rep.get("reports"),
        "fps": fps,
        "ms_frame": ms,
        "dmon_peak_mb": peak,
        "dmon_peak_source": peak_source,
        "texture_no_room": room,
        "texture_no_room_pct": room_pct,
        "no_room_source": room_source,
        "census": census,
        "xid_count": xid,
        "nv_err_no_memory_count": nv_err,
        "cursor": cursor or None,
        "gates": {"dmon_peak_mb_max": GATE_DMON_MB, "no_room_pct_max": GATE_NO_ROOM_PCT},
        "missing_gates": missing,
        "verdict": verdict,
        "note": "Verdict uses G1 VRAM/stability gates; fps is reported, not gated (G2 is separate).",
    }


def write_env(root: Path, run_name: str):
    keys = sorted(k for k in os.environ
                  if k.startswith(("PLUTO_", "PLUTO_", "VKD3D_", "PROTON_")) or k == "VRAM_BUDGET_MB")
    path = root / "bench" / f"env-{run_name}.txt"
    lines = [
        f"# environment snapshot for {run_name} (post-run, invoking shell)",
        "# paths and user names redacted; values are the caller's env, not a capture taken during the run",
    ]
    lines += [f"{k}={redact(os.environ[k])}" for k in keys]
    path.write_text("\n".join(lines) + "\n")
    return path


def make_bundle(root: Path, run_name: str, log: Path, result_path: Path, env_path: Path):
    out_dir = root / "bench" / "bundles"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{run_name}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        tail = Path(log).read_text(errors="replace").splitlines()[-TAIL_LINES:]
        (t / f"{run_name}-log-tail.txt").write_text("\n".join(redact(x) for x in tail) + "\n")
        with tarfile.open(out, "w:gz") as tf:
            for p in (result_path, env_path, t / f"{run_name}-log-tail.txt"):
                tf.add(p, arcname=p.name)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run_name")
    ap.add_argument("log")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--bundle", action="store_true")
    ap.add_argument("--dmon")
    ap.add_argument("--cursor")
    args = ap.parse_args()

    root, log = Path(args.root).resolve(), Path(args.log)
    if not log.is_file():
        print(f"evidence: no such log: {log}", file=sys.stderr)
        return 2

    data = collect(root, args.run_name, log, args.dmon or "", args.cursor or "")
    result_path = root / "bench" / f"result-{args.run_name}.json"
    result_path.write_text(json.dumps(data, indent=2) + "\n")
    env_path = write_env(root, args.run_name)
    print(f"evidence: {result_path.name} verdict={data['verdict']} "
          f"dmon_peak={data['dmon_peak_mb']}MB no_room={data['texture_no_room_pct']}%")

    if args.bundle:
        bundle = make_bundle(root, args.run_name, log, result_path, env_path)
        print(f"evidence: bundle {bundle}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
