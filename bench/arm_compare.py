#!/usr/bin/env python3
r"""bench/arm_compare.py — CPU-only GPU arm analyser and A/B comparator.

Parses one pluto-launcher benchmark arm into a structured JSON record (stdout;
optional ``--jsonl`` append), or compares two arm JSON records against the
measured frame-time noise floor (8.8-9.8 ms, the gate record) and per-counter deltas.
Stdlib only, Python 3.10+. Does not modify bench.sh or report.py.

Log-line formats parsed (cited to repo sources)
-----------------------------------------------
All inputs are stripped of ANSI SGR escape sequences (``\x1b\[[0-9;]*m``,
matching ``bench/bench.sh:622``) before regex matching.

1. Runtime log (``bench/bench-<name>.log.txt``):
   - UTC timestamp prefix (``bench/report.py:27,31``):
     ``^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z``
   - 5-second frame report (``crates/pluto-gpu/src/host.rs:11099-11107``):
     ``{fps:.1} fps, {ms:.1} ms/frame ({cpu:.1} preparing: copies {copy_ms:.1} ms {copy_mb:.1} MB, textures {texture_ms:.1} ms {texture_mb:.1} MB; {gpu:.1} on the GPU; {back_ms:.1} copying back {back_mb:.1} MB: ...), {draws:.0} draws/frame``
     World window selection matches ``bench/report.py:340-351``: frame reports
     with ``draws/frame > 1500``, starting at index ``--skip`` (default 6).
   - 1-second frame-time percentiles (``host.rs:10633``):
     ``frame times: {N} frames, median {p50:.1} ms, p95 {p95:.1}, p99 {p99:.1}, longest {max:.1}; {o50} over 50 ms, {o100} over 100 ms``
   - 1-second card clock (``host.rs:931-933``):
     ``the card's clock per frame: nothing of ours queued {idle:.1} ms (the card about {busy:.0}% busy by this count), ... the submitting thread stood waiting for the card {stood:.1} ms``
   - 1-second texture refresh waits, REFRESH_WAITS[1] (``host.rs:10783-10785``):
     ``texture refreshes per frame, all threads: {all:.1} ms, of them {own:.1} ms waiting for a texture another thread is refreshing, {asking:.1} ms asking the write watch and the guards, ...``
     Reported over all occurrences in the runtime log (primary ``median``/``p95``/
     ``intervals``) and also restricted to the measured world window
     (``window_median``/``window_p95``/``window_intervals``).
   - 1-second submitting-thread split (``host.rs:9065-9072``):
     ``preparing per frame, the submitting thread: {all:.1} ms in its submissions: {ask:.1} asking the write watch ({find:.1} of them finding what to ask), ...``
   - 1-second card copy passes (``host.rs:10769-10770``):
     ``our passes over copies in the card's memory per frame: {passes:.0} hash passes over {pieces:.0} pieces after ranges were sent up (...), {compares:.0} compare passes;``

2. Console log (``bench/bench-<name>.log``):
   - Arm header (``bench/bench.sh:623``):
     ``== <name>: world at <secs>s``
   - Save fingerprint & launch index (``bench/bench.sh:254,277``):
     ``bench.sh: save fingerprint <hex> (<N> files)``
     ``bench.sh: <name> boot_launch_index=<N>``
   - Memory block (``bench/bench.sh:675-682``, ``bench/report.py:63-67``):
     ``card memory <before> MB before -> <peak> of <total> MB at most (<pct> %)``
     ``RAM free <before> MB before -> <low> MB at least; swap in use <swap> MB at most``
     ``driver errors <N>``
   - Fail-closed fault/void markers (``bench/bench.sh:113,131-133,628,637,646``,
     ``bench/report.py:35-37,622``):
     ``Xid|NV_ERR|device removed|DEVICE_REMOVED|ctxBufPoolReserve|GspRmAlloc failed|NVKMS video memory|GPU HUNG|GPU hung|unhandled exception``
     plus ``VOID``, ``SHORT``, ``INVALID``, ``FROZEN at``, ``BLACK twice``.

Ambiguity & missing-field policy
--------------------------------
- Missing or unparsed fields are always ``null`` (``None``), never ``0``.
- Metadata lines emitted by ``scripts/config.sh`` (``pluto_launch_manifest``)
  are parsed conservatively for explicit ``key=value`` pairs (``boot_id``/``boot``,
  ``driver``/``nvidia_driver``, ``kernel``, ``build``, ``prepared_sha256``/
  ``prepared``, ``commit``/``launcher_commit``). If a key is absent or ambiguous
  in the logs, the field is emitted as ``null``.
- ``late_median``, ``late_p95``, and ``late_p99`` are computed as the median of
  the per-second ``frame times:`` lines inside the measured world window
  (``t0 <= t <= t1``). If no ``frame times:`` lines appear in that window (and
  no MangoHud summary line is present in the console log), they are emitted as
  ``null`` rather than fabricated from 5-second averages.
- ``weather`` is operator-supplied from ``shot-<name>-5.png`` and is required
  in arm-analysis mode; omitting ``--weather`` exits with an error.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics as st
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Measured frame-time instrument floor from the gate record ("~8.8-9.8 ms").
NOISE_FLOOR_LOW_MS = 8.8
NOISE_FLOOR_HIGH_MS = 9.8
DRAW_MATCH_MAX_PCT = 15.0

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# Timestamps (bench/report.py:27-32)
TS_UTC_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z")
TS_ANY_RE = re.compile(
    r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)(Z|[+-]\d\d:?\d\d)?"
)

# Runtime log lines (crates/pluto-gpu/src/host.rs)
FPS_LINE_RE = re.compile(
    r"(?P<fps>[0-9.]+) fps,\s*(?P<ms>[0-9.]+) ms/frame\s*"
    r"\((?P<prep>[0-9.]+) preparing:\s*"
    r"copies (?P<copies_ms>[0-9.]+) ms (?P<copies_mb>[0-9.]+) MB,\s*"
    r"textures (?P<tex_ms>[0-9.]+) ms (?P<tex_mb>[0-9.]+) MB;\s*"
    r"(?P<gpu>[0-9.]+) on the GPU;\s*"
    r"(?P<back_ms>[0-9.]+) copying back (?P<back_mb>[0-9.]+) MB"
    r"[^)]*\),\s*(?P<draws>\d+) draws/frame"
)
# Simpler fallback matching report.py:340,356-391 (e.g. test fixtures without MBs)
FPS_FALLBACK_RE = re.compile(r"(?P<fps>[0-9.]+) fps,\s*(?P<ms>[0-9.]+) ms/frame")
DRAWS_RE = re.compile(r"(\d+) draws/frame")

FRAME_TIMES_RE = re.compile(
    r"frame times:\s*(?P<frames>\d+) frames,\s*"
    r"median (?P<median>[0-9.]+) ms,\s*"
    r"p95 (?P<p95>[0-9.]+),\s*"
    r"p99 (?P<p99>[0-9.]+),\s*"
    r"longest (?P<longest>[0-9.]+)"
)
CARD_CLOCK_RE = re.compile(
    r"the card's clock per frame:.*?"
    r"the card about (?P<busy>[0-9.]+)% busy.*?"
    r"the submitting thread stood waiting for the card (?P<wait>[0-9.]+) ms"
)
REFRESH_WAITS_RE = re.compile(
    r"texture refreshes per frame, all threads:\s*(?P<all>[0-9.]+) ms,\s*"
    r"of them (?P<own>[0-9.]+) ms waiting for a texture another thread is refreshing,\s*"
    r"(?P<asking>[0-9.]+) ms asking the write watch and the guards"
)
SUBMIT_SPLIT_RE = re.compile(
    r"preparing per frame, the submitting thread:\s*(?P<all>[0-9.]+) ms in its submissions:\s*"
    r"(?P<asking>[0-9.]+) asking the write watch\s*"
    r"\((?P<finding>[0-9.]+) of them finding what to ask\)"
)
CARD_PASSES_RE = re.compile(
    r"our passes over copies in the card's memory per frame:\s*"
    r"(?P<hashes>[0-9.]+) hash passes over (?P<pieces>[0-9.]+) pieces after ranges were sent up"
    r".*?,\s*(?P<compares>[0-9.]+) compare passes;"
)

# Console report block lines (bench/bench.sh & bench/report.py)
WORLD_AT_RE = re.compile(r"^==\s+(?P<name>\S+):\s+world at\s+(?P<secs>\d+)s")
REPORT_HDR_RE = re.compile(
    r"^==\s+performance\s+\((?P<reports>\d+) frame reports over (?P<secs>[0-9.]+) s\)"
)
CONSOLE_FPS_RE = re.compile(r"^\s*fps\s+(?P<fps>[0-9.]+) median")
CONSOLE_MS_RE = re.compile(r"^\s*ms/frame\s+(?P<ms>[0-9.]+)")
CONSOLE_PREP_RE = re.compile(r"^\s*preparing \(CPU\)\s+(?P<ms>[0-9.]+) ms")
CONSOLE_COPIES_RE = re.compile(r"^\s*copies\s+(?P<ms>[0-9.]+) ms,\s*(?P<mb>[0-9.]+) MB")
CONSOLE_TEX_RE = re.compile(r"^\s*textures\s+(?P<ms>[0-9.]+) ms,\s*(?P<mb>[0-9.]+) MB")
CONSOLE_GPU_RE = re.compile(r"^\s*on the GPU\s+(?P<ms>[0-9.]+) ms")
CONSOLE_BACK_RE = re.compile(r"^\s*copying back\s+(?P<ms>[0-9.]+) ms,\s*(?P<mb>[0-9.]+) MB")
CONSOLE_QUEUE_RE = re.compile(
    r"^\s*card queue busy\s+(?P<busy>[0-9.]+) %.*?"
    r"submitting thread waited (?P<wait>[0-9.]+) ms/frame for the card"
)
CONSOLE_FT_RE = re.compile(
    r"^\s*frametime\s+(?P<p50>[0-9.]+) ms median,\s*(?P<p95>[0-9.]+) ms p95"
)
CONSOLE_LOW1_RE = re.compile(
    r"^\s*1% / 0\.1% lows\s+(?P<low1>[0-9.]+) fps \(p99 (?P<p99>[0-9.]+) ms\)"
)

# Memory lines (bench/report.py:63-67)
RAM_LINE_RE = re.compile(
    r"RAM free\s+(\d+) MB before -> (\d+) MB at least;\s*"
    r"swap in use\s+(\d+) MB at most"
)
CARD_LINE_RE = re.compile(
    r"card memory\s+(\d+) MB before -> (\d+)"
    r"(?:\s+of\s+(\d+) MB at most)?(?:\s+\((\d+) %\))?"
)
DRV_LINE_RE = re.compile(r"driver errors\s+(\d+)")
SAVE_SIG_RE = re.compile(r"bench\.sh:\s+save fingerprint\s+([0-9a-fA-F]+)")
LAUNCH_IDX_RE = re.compile(r"bench\.sh:\s+(\S+)\s+boot_launch_index=(\d+)")

# Fault & void classifiers (bench/bench.sh:113,131-133,628-648 & bench/report.py:35-37)
KERNEL_FAULT_RE = re.compile(
    r"NV_ERR_NO_MEMORY|NV_ERR_STATE_IN_USE|NV_ERR\b|GspRmAlloc failed|\bXid\b|"
    r"ctxBufPoolReserve|NVKMS video memory|device removed|DEVICE_REMOVED|"
    r"GPU HUNG|GPU hung|unhandled exception"
)
BENCH_WRAPPER_RE = re.compile(
    r"^(?:bench\.sh:\s*(?:refusing to launch|\(a driver fault class|!!\s*FAULT:|!!\s*\S+REBOOT-REQUIRED)|"
    r"report\.py:\s*FAULT:|HARD STOP:)"
)
BENCH_FAULT_BANNER_RE = re.compile(
    r"bench\.sh:\s*!!\s*FAULT:|report\.py:\s*FAULT:|arm verdict\s+FAULT:"
)
KERNEL_LINE_PREFIX_RE = re.compile(r"^\s*Kernel line:\s*(.+)$")
VOID_MARKER_RE = re.compile(
    r"(?:!!\s+\S+\s+is\s+(?:VOID|SHORT):|!!\s+\S+\s+INVALID:|"
    r"FROZEN at \d+s:|BLACK twice:|timeout \(no world\)|"
    r"no world frame reports to measure)"
)

# Condition metadata extractors (conservative; ambiguous/absent -> null)
KV_RE = re.compile(r"\b([a-zA-Z0-9_.-]+)=([^\s,;\"']+)")
BUILD_BANNER_RE = re.compile(r"run\.sh:\s+Pluto build:\s+(.+?)(?:\s+\(|$)")
AFTER_BOOT_RE = re.compile(r"\bafter boot\s+([0-9a-fA-F-]{8,36})\b")
BOOT_PLAIN_RE = re.compile(r"\bboot(?:\s+id)?[:=\s]+([0-9a-fA-F-]{8,36})\b", re.I)
DRIVER_PLAIN_RE = re.compile(
    r"\b(?:nvidia[-_ ]?driver|driver)[:=\s]+(\d{3}\.\d+(?:\.\d+)*)\b", re.I
)
KERNEL_PLAIN_RE = re.compile(
    r"\bkernel[:=\s]+(\d+\.\d+\.\d+[^\s,;]*)\b", re.I
)
COMMIT_PLAIN_RE = re.compile(
    r"\b(?:launcher_commit|launcher_sha|git_commit|commit|bundle)[:=\s]+([0-9a-fA-F]{7,40})\b"
)


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def read_clean_lines(path: Path | None) -> list[str]:
    if path is None or not path.is_file():
        return []
    raw = path.read_text(encoding="utf-8", errors="replace")
    return [strip_ansi(line) for line in raw.splitlines()]


def parse_utc_stamp(line: str) -> tuple[float, str] | None:
    m = TS_UTC_RE.match(line)
    if not m:
        return None
    iso = m.group(1) + "Z"
    try:
        dt = datetime.fromisoformat(m.group(1) + "+00:00")
    except ValueError:
        return None
    return dt.timestamp(), iso


def parse_any_stamp(line: str) -> float | None:
    m = TS_ANY_RE.match(line)
    if not m:
        return None
    when, zone = m.group(1), m.group(2)
    if zone == "Z":
        zone = "+00:00"
    elif zone and ":" not in zone:
        zone = zone[:3] + ":" + zone[3:]
    try:
        return datetime.fromisoformat(when + (zone or "")).timestamp()
    except ValueError:
        return None


def _round_or_none(val: float | None, digits: int = 2) -> float | None:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    return round(val, digits)


def _median(vals: list[float]) -> float | None:
    return st.median(vals) if vals else None


def _pct(vals: list[float], p: float) -> float | None:
    """Nearest-rank percentile matching bench/report.py:325-330."""
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, round(p / 100.0 * (len(s) - 1))))
    return s[idx]


def _counter_summary(vals: list[float], digits: int = 2) -> dict[str, Any]:
    if not vals:
        return {"median": None, "p95": None, "intervals": None}
    return {
        "median": _round_or_none(_median(vals), digits),
        "p95": _round_or_none(_pct(vals, 95.0), digits),
        "intervals": len(vals),
    }


def _looks_like_console_log(lines: list[str]) -> bool:
    for line in lines:
        if (
            line.startswith("== ")
            or "bench.sh:" in line
            or CARD_LINE_RE.search(line)
            or DRV_LINE_RE.search(line)
            or VOID_MARKER_RE.search(line)
        ):
            return True
    return False


def _looks_like_runtime_log(lines: list[str]) -> bool:
    for line in lines:
        if (
            TS_UTC_RE.match(line)
            or "pluto_gpu::" in line
            or (" fps, " in line and "draws/frame" in line)
            or "texture refreshes per frame" in line
        ):
            return True
    return False


def resolve_arm_paths(
    target: str | None,
    console_override: str | None,
    runtime_override: str | None,
) -> tuple[str, Path | None, Path | None]:
    """Resolve (arm_name, console_log_path, runtime_log_path)."""
    console_p = Path(console_override) if console_override else None
    runtime_p = Path(runtime_override) if runtime_override else None
    arm_name: str | None = None

    if target:
        p = Path(target)
        s = str(target)
        if s.endswith(".log.txt"):
            runtime_p = runtime_p or p
            sib = Path(s[:-4])  # strip .txt -> .log
            if console_p is None and sib.is_file():
                console_p = sib
            stem = p.name[:-8]
        elif s.endswith(".log"):
            console_p = console_p or p
            sib = Path(s + ".txt")
            if runtime_p is None and sib.is_file():
                runtime_p = sib
            stem = p.name[:-4]
        else:
            # Bare arm name (e.g. bundle-release2) or prefix (bench/bench-bundle-release2)
            base = p if p.name.startswith("bench-") else p.parent / f"bench-{p.name}"
            if not (base.parent.exists() and (Path(f"{base}.log").exists() or Path(f"{base}.log.txt").exists())):
                alt = Path("bench") / f"bench-{p.name}"
                if Path(f"{alt}.log").exists() or Path(f"{alt}.log.txt").exists():
                    base = alt
            if console_p is None and Path(f"{base}.log").is_file():
                console_p = Path(f"{base}.log")
            if runtime_p is None and Path(f"{base}.log.txt").is_file():
                runtime_p = Path(f"{base}.log.txt")
            stem = base.name
        arm_name = stem[len("bench-"):] if stem.startswith("bench-") else stem

    if arm_name is None:
        ref = console_p or runtime_p
        if ref is not None:
            name = ref.name
            for suf in (".log.txt", ".log"):
                if name.endswith(suf):
                    name = name[:-len(suf)]
                    break
            arm_name = name[len("bench-"):] if name.startswith("bench-") else name
        else:
            arm_name = "unknown"

    return arm_name, console_p, runtime_p


def extract_conditions(
    arm_name: str,
    weather: str,
    console_lines: list[str],
    runtime_lines: list[str],
    start_utc: str | None,
    end_utc: str | None,
) -> dict[str, Any]:
    cond: dict[str, Any] = {
        "arm_name": arm_name,
        "boot_id": None,
        "nvidia_driver": None,
        "kernel": None,
        "build": None,
        "prepared_sha": None,
        "launcher_commit": None,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "weather": weather,
        "save_fingerprint": None,
        "boot_launch_index": None,
    }

    def scan_lines(lines: list[str]) -> None:
        for line in lines:
            if m := WORLD_AT_RE.match(line):
                cond["arm_name"] = m.group("name")
            if cond["save_fingerprint"] is None and (m := SAVE_SIG_RE.search(line)):
                cond["save_fingerprint"] = m.group(1)
            if cond["boot_launch_index"] is None and (m := LAUNCH_IDX_RE.search(line)):
                cond["boot_launch_index"] = int(m.group(2))

            # Explicit key=value tokens (e.g. pluto_launch_manifest or show-settings)
            kvs = dict(KV_RE.findall(line))
            if kvs:
                if cond["boot_id"] is None:
                    for k in ("boot_id", "boot"):
                        if k in kvs and re.fullmatch(r"[0-9a-fA-F-]{8,36}", kvs[k]):
                            cond["boot_id"] = kvs[k]
                            break
                if cond["nvidia_driver"] is None:
                    for k in ("nvidia_driver", "driver"):
                        if k in kvs and re.fullmatch(r"\d{3}\.\d+(?:\.\d+)*", kvs[k]):
                            cond["nvidia_driver"] = kvs[k]
                            break
                if cond["kernel"] is None and "kernel" in kvs:
                    if re.match(r"^\d+\.\d+\.\d+", kvs["kernel"]):
                        cond["kernel"] = kvs["kernel"]
                if cond["build"] is None:
                    for k in ("PLUTO_BUILD", "build"):
                        if k in kvs and kvs[k]:
                            cond["build"] = kvs[k]
                            break
                if cond["prepared_sha"] is None:
                    for k in ("prepared_sha256", "prepared_sha", "prepared"):
                        if k in kvs and re.fullmatch(r"[0-9a-fA-F]{7,64}", kvs[k]):
                            cond["prepared_sha"] = kvs[k]
                            break
                if cond["launcher_commit"] is None:
                    for k in ("launcher_commit", "launcher_sha", "git_commit", "commit"):
                        if k in kvs and re.fullmatch(r"[0-9a-fA-F]{7,40}", kvs[k]):
                            cond["launcher_commit"] = kvs[k]
                            break

            # Fallback plain-text patterns (sentinel / run.sh / summary headers)
            if cond["build"] is None and (m := BUILD_BANNER_RE.search(line)):
                cond["build"] = m.group(1).strip()
            if cond["boot_id"] is None:
                m = AFTER_BOOT_RE.search(line) or BOOT_PLAIN_RE.search(line)
                if m and re.fullmatch(r"[0-9a-fA-F-]{8,36}", m.group(1)):
                    cond["boot_id"] = m.group(1)
            if cond["nvidia_driver"] is None and (m := DRIVER_PLAIN_RE.search(line)):
                cond["nvidia_driver"] = m.group(1)
            if cond["kernel"] is None and (m := KERNEL_PLAIN_RE.search(line)):
                cond["kernel"] = m.group(1)
            if cond["launcher_commit"] is None and (m := COMMIT_PLAIN_RE.search(line)):
                cond["launcher_commit"] = m.group(1)

    scan_lines(console_lines)
    scan_lines(runtime_lines)
    return cond


def extract_kernel_faults(
    console_lines: list[str],
    runtime_lines: list[str],
    kernel_lines: list[str],
    t_start: float | None,
    t_end: float | None,
) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(text: str) -> None:
        cleaned = text.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)

    # Dedicated kernel log filtered to the arm window when timestamps exist.
    for line in kernel_lines:
        if not KERNEL_FAULT_RE.search(line):
            continue
        ts = parse_any_stamp(line)
        if ts is not None and t_start is not None and ts < t_start - 1.0:
            continue
        if ts is not None and t_end is not None and ts > t_end + 5.0:
            continue
        add(line)

    # Console & runtime logs (including sentinel-style "Kernel line: ...")
    for src in (console_lines, runtime_lines):
        for line in src:
            if m := KERNEL_LINE_PREFIX_RE.match(line):
                inner = m.group(1).strip()
                if KERNEL_FAULT_RE.search(inner):
                    add(inner)
                continue
            if BENCH_WRAPPER_RE.match(line):
                continue
            if KERNEL_FAULT_RE.search(line):
                add(line)

    return found


def analyse_arm(
    arm_name: str,
    weather: str,
    console_lines: list[str],
    runtime_lines: list[str],
    kernel_lines: list[str] | None = None,
    skip: int = 4,
) -> dict[str, Any]:
    """Analyse one benchmark arm and return the structured JSON dictionary."""
    kernel_lines = kernel_lines or []

    # Avoid double-counting if caller only has one combined file or bench.sh's
    # raw .log + stripped .log.txt pair.
    eff_console = console_lines
    eff_runtime = runtime_lines
    if not eff_runtime and _looks_like_runtime_log(console_lines):
        eff_runtime = console_lines
    if not eff_console and _looks_like_console_log(runtime_lines):
        eff_console = runtime_lines

    # Arm UTC start/end from runtime log timestamps (fallback to console timestamps)
    stamps = [s for l in eff_runtime if (s := parse_utc_stamp(l)) is not None]
    if not stamps:
        stamps = [s for l in eff_console if (s := parse_utc_stamp(l)) is not None]
    t_start = stamps[0][0] if stamps else None
    t_end = stamps[-1][0] if stamps else None
    start_utc = stamps[0][1] if stamps else None
    end_utc = stamps[-1][1] if stamps else None

    conditions = extract_conditions(
        arm_name=arm_name,
        weather=weather,
        console_lines=eff_console,
        runtime_lines=eff_runtime,
        start_utc=start_utc,
        end_utc=end_utc,
    )

    # --- Measured world window (identical rule to bench/report.py:340-351) ---
    fps_lines = [
        (i, l) for i, l in enumerate(eff_runtime) if " fps, " in l and "draws/frame" in l
    ]
    big = [
        (i, l)
        for i, l in fps_lines
        if (m := DRAWS_RE.search(l)) is not None and int(m.group(1)) > 1500
    ]

    world_lines: list[str] = []
    inside_lines: list[str] = []
    window_secs: float | None = None
    if len(big) > skip:
        first_i = big[skip][0]
        world_lines = [l for i, l in fps_lines if i >= first_i]
        ts0 = parse_utc_stamp(eff_runtime[first_i])
        ts1 = parse_utc_stamp(world_lines[-1])
        if ts0 is not None and ts1 is not None:
            t0, t1 = ts0[0], ts1[0]
            window_secs = round(max(t1 - t0, 1.0), 1)
            inside_lines = [
                l
                for l in eff_runtime
                if (s := parse_utc_stamp(l)) is not None and t0 <= s[0] <= t1
            ]
        else:
            # Undated runtime lines: slice from first_i onward.
            inside_lines = eff_runtime[first_i:]

    # --- Parse world frame reports ---
    fps_vals: list[float] = []
    ms_vals: list[float] = []
    draws_vals: list[float] = []
    prep_vals: list[float] = []
    copies_ms_vals: list[float] = []
    copies_mb_vals: list[float] = []
    tex_ms_vals: list[float] = []
    tex_mb_vals: list[float] = []
    gpu_vals: list[float] = []
    back_ms_vals: list[float] = []
    back_mb_vals: list[float] = []

    for line in world_lines:
        m = FPS_LINE_RE.search(line)
        if m:
            fps_vals.append(float(m.group("fps")))
            ms_vals.append(float(m.group("ms")))
            prep_vals.append(float(m.group("prep")))
            copies_ms_vals.append(float(m.group("copies_ms")))
            copies_mb_vals.append(float(m.group("copies_mb")))
            tex_ms_vals.append(float(m.group("tex_ms")))
            tex_mb_vals.append(float(m.group("tex_mb")))
            gpu_vals.append(float(m.group("gpu")))
            back_ms_vals.append(float(m.group("back_ms")))
            back_mb_vals.append(float(m.group("back_mb")))
            draws_vals.append(float(m.group("draws")))
            continue
        mf = FPS_FALLBACK_RE.search(line)
        if mf:
            fps_vals.append(float(mf.group("fps")))
            ms_vals.append(float(mf.group("ms")))
        if md := DRAWS_RE.search(line):
            draws_vals.append(float(md.group(1)))
        if mp := re.search(r"\(([0-9.]+) preparing", line):
            prep_vals.append(float(mp.group(1)))
        if mc := re.search(r"copies ([0-9.]+) ms(?: ([0-9.]+) MB)?", line):
            copies_ms_vals.append(float(mc.group(1)))
            if mc.group(2) is not None:
                copies_mb_vals.append(float(mc.group(2)))
        if mt := re.search(r"textures ([0-9.]+) ms(?: ([0-9.]+) MB)?", line):
            tex_ms_vals.append(float(mt.group(1)))
            if mt.group(2) is not None:
                tex_mb_vals.append(float(mt.group(2)))
        if mg := re.search(r"; ([0-9.]+) on the GPU", line):
            gpu_vals.append(float(mg.group(1)))
        if mb := re.search(r"([0-9.]+) copying back(?: ([0-9.]+) MB)?", line):
            back_ms_vals.append(float(mb.group(1)))
            if mb.group(2) is not None:
                back_mb_vals.append(float(mb.group(2)))

    # --- 1-second frame_times & card_clock inside measured window ---
    ft_med_vals: list[float] = []
    ft_p95_vals: list[float] = []
    ft_p99_vals: list[float] = []
    queue_wait_vals: list[float] = []
    queue_busy_vals: list[float] = []
    for line in inside_lines:
        if m := FRAME_TIMES_RE.search(line):
            ft_med_vals.append(float(m.group("median")))
            ft_p95_vals.append(float(m.group("p95")))
            ft_p99_vals.append(float(m.group("p99")))
        if m := CARD_CLOCK_RE.search(line):
            queue_busy_vals.append(float(m.group("busy")))
            queue_wait_vals.append(float(m.group("wait")))

    # --- Counters (REFRESH_WAITS[1], submit split, card passes) ---
    rw_all_asking: list[float] = []
    rw_win_asking: list[float] = []
    sub_ask_vals: list[float] = []
    sub_find_vals: list[float] = []
    hash_pass_vals: list[float] = []
    cmp_pass_vals: list[float] = []

    for line in eff_runtime:
        if m := REFRESH_WAITS_RE.search(line):
            rw_all_asking.append(float(m.group("asking")))

    counter_src = inside_lines if inside_lines else eff_runtime
    for line in inside_lines:
        if m := REFRESH_WAITS_RE.search(line):
            rw_win_asking.append(float(m.group("asking")))
    for line in counter_src:
        if m := SUBMIT_SPLIT_RE.search(line):
            sub_ask_vals.append(float(m.group("asking")))
            sub_find_vals.append(float(m.group("finding")))
        if m := CARD_PASSES_RE.search(line):
            hash_pass_vals.append(float(m.group("hashes")))
            cmp_pass_vals.append(float(m.group("compares")))

    # --- Console report-block fallbacks (when runtime log is partial or absent) ---
    con_reports: int | None = None
    con_secs: float | None = None
    con_fps: float | None = None
    con_ms: float | None = None
    con_prep: float | None = None
    con_copies_ms: float | None = None
    con_copies_mb: float | None = None
    con_tex_ms: float | None = None
    con_tex_mb: float | None = None
    con_gpu: float | None = None
    con_back_ms: float | None = None
    con_back_mb: float | None = None
    con_queue_wait: float | None = None
    con_queue_busy: float | None = None
    con_ft_p50: float | None = None
    con_ft_p95: float | None = None
    con_ft_p99: float | None = None
    con_low1: float | None = None

    card_before: int | None = None
    card_peak: int | None = None
    card_total: int | None = None
    ram_free_min: int | None = None
    swap_peak: int | None = None
    driver_errors: int | None = None
    console_fault_banner = False
    console_void_reasons: list[str] = []

    for line in eff_console:
        if m := REPORT_HDR_RE.match(line):
            con_reports = int(m.group("reports"))
            con_secs = float(m.group("secs"))
        elif m := CONSOLE_FPS_RE.match(line):
            con_fps = float(m.group("fps"))
        elif m := CONSOLE_MS_RE.match(line):
            con_ms = float(m.group("ms"))
        elif m := CONSOLE_PREP_RE.match(line):
            con_prep = float(m.group("ms"))
        elif m := CONSOLE_COPIES_RE.match(line):
            con_copies_ms = float(m.group("ms"))
            con_copies_mb = float(m.group("mb"))
        elif m := CONSOLE_TEX_RE.match(line):
            con_tex_ms = float(m.group("ms"))
            con_tex_mb = float(m.group("mb"))
        elif m := CONSOLE_GPU_RE.match(line):
            con_gpu = float(m.group("ms"))
        elif m := CONSOLE_BACK_RE.match(line):
            con_back_ms = float(m.group("ms"))
            con_back_mb = float(m.group("mb"))
        elif m := CONSOLE_QUEUE_RE.match(line):
            con_queue_busy = float(m.group("busy"))
            con_queue_wait = float(m.group("wait"))
        elif m := CONSOLE_FT_RE.match(line):
            con_ft_p50 = float(m.group("p50"))
            con_ft_p95 = float(m.group("p95"))
        elif m := CONSOLE_LOW1_RE.match(line):
            con_low1 = float(m.group("low1"))
            con_ft_p99 = float(m.group("p99"))

        if m := CARD_LINE_RE.search(line):
            card_before = int(m.group(1))
            card_peak = int(m.group(2))
            if m.group(3):
                card_total = int(m.group(3))
        if m := RAM_LINE_RE.search(line):
            low = int(m.group(2))
            swap_peak = int(m.group(3))
            # 999999 is bench.sh's "no sample was taken" sentinel (report.py:586).
            if 0 < low < 999999:
                ram_free_min = low
        if m := DRV_LINE_RE.search(line):
            driver_errors = int(m.group(1))
        if BENCH_FAULT_BANNER_RE.search(line):
            console_fault_banner = True
        if VOID_MARKER_RE.search(line):
            console_void_reasons.append(line.strip())

    # Assemble frames block
    fps_median = con_fps if con_fps is not None else (_round_or_none(_median(fps_vals), 1) if fps_vals else None)
    ms_frame_median = con_ms if con_ms is not None else (_round_or_none(_median(ms_vals), 1) if ms_vals else None)
    # The late row is the world reports' own ms values after --skip (report.py's
    # 5 s reports), not the 1 s frame_times: F-0145's published 38.1/46.2 use
    # this definition, and mixing the two was the first version's defect.
    late_pool = list(ms_vals)
    if con_reports and len(big) >= con_reports:
        # The report block says which reports it measured (14 over 66 s); the
        # runtime log can carry more at the edges (warm-up, crash window).
        # Take its window, then the warm-up skip, so the late row matches.
        pool: list[float] = []
        for _, line in big[-con_reports:]:
            m = FPS_LINE_RE.search(line) or FPS_FALLBACK_RE.search(line)
            if m:
                pool.append(float(m.group("ms")))
        if pool:
            late_pool = pool[skip:]
    late_median = _round_or_none(_median(late_pool), 1) if late_pool else con_ft_p50
    late_p95 = _round_or_none(_pct(late_pool, 95.0), 1) if late_pool else con_ft_p95
    late_p99 = _round_or_none(_pct(late_pool, 99.0), 1) if late_pool else con_ft_p99
    if con_low1 is not None:
        low_1pct_fps = round(con_low1, 2)
    else:
        # No measured 1 % low in these logs; 1000/p99 is not that number.
        low_1pct_fps = None
    draws_median = _round_or_none(_median(draws_vals), 1) if draws_vals else None
    reports_count = con_reports if con_reports is not None else (len(world_lines) if world_lines else None)
    secs_val = window_secs if window_secs is not None else con_secs

    frames = {
        "fps_median": fps_median,
        "ms_frame_median": ms_frame_median,
        "late_median": late_median,
        "late_p95": late_p95,
        "late_p99": late_p99,
        "low_1pct_fps": low_1pct_fps,
        "draws_median": draws_median,
        "reports": reports_count,
        "secs": secs_val,
    }

    # Assemble breakdown block
    preparing_ms = con_prep if con_prep is not None else (_round_or_none(_median(prep_vals), 1) if prep_vals else None)
    copies_ms = con_copies_ms if con_copies_ms is not None else (_round_or_none(_median(copies_ms_vals), 1) if copies_ms_vals else None)
    copies_mb = con_copies_mb if con_copies_mb is not None else (_round_or_none(_median(copies_mb_vals), 1) if copies_mb_vals else None)
    textures_ms = con_tex_ms if con_tex_ms is not None else (_round_or_none(_median(tex_ms_vals), 1) if tex_ms_vals else None)
    textures_mb = con_tex_mb if con_tex_mb is not None else (_round_or_none(_median(tex_mb_vals), 1) if tex_mb_vals else None)
    gpu_ms = con_gpu if con_gpu is not None else (_round_or_none(_median(gpu_vals), 1) if gpu_vals else None)
    copy_back_ms = con_back_ms if con_back_ms is not None else (_round_or_none(_median(back_ms_vals), 1) if back_ms_vals else None)
    copy_back_mb = con_back_mb if con_back_mb is not None else (_round_or_none(_median(back_mb_vals), 1) if back_mb_vals else None)
    card_queue_wait_ms = (
        con_queue_wait if con_queue_wait is not None
        else (_round_or_none(_median(queue_wait_vals), 1) if queue_wait_vals else None)
    )
    card_queue_busy_pct = (
        con_queue_busy if con_queue_busy is not None
        else (_round_or_none(_median(queue_busy_vals), 0) if queue_busy_vals else None)
    )
    cpu_work_ms = (
        round(preparing_ms + copy_back_ms, 2)
        if preparing_ms is not None and copy_back_ms is not None
        else None
    )

    breakdown = {
        "preparing_ms": preparing_ms,
        "copies_ms": copies_ms,
        "copies_mb": copies_mb,
        "textures_ms": textures_ms,
        "textures_mb": textures_mb,
        "gpu_ms": gpu_ms,
        "copy_back_ms": copy_back_ms,
        "copy_back_mb": copy_back_mb,
        "card_queue_wait_ms": card_queue_wait_ms,
        "card_queue_busy_pct": card_queue_busy_pct,
        "cpu_work_ms": cpu_work_ms,
    }

    # Assemble counters block
    rw_summary = _counter_summary(rw_all_asking, digits=2)
    rw_win_summary = _counter_summary(rw_win_asking, digits=2)
    rw_summary["window_median"] = rw_win_summary["median"]
    rw_summary["window_p95"] = rw_win_summary["p95"]
    rw_summary["window_intervals"] = rw_win_summary["intervals"]

    counters = {
        "refresh_waits_asking_ms": rw_summary,
        "submit_asking_watch_ms": _counter_summary(sub_ask_vals, digits=2),
        "submit_finding_what_to_ask_ms": _counter_summary(sub_find_vals, digits=2),
        "hash_passes": _counter_summary(hash_pass_vals, digits=1),
        "compare_passes": _counter_summary(cmp_pass_vals, digits=1),
    }

    # Kernel faults & memory block
    kernel_fault_lines = extract_kernel_faults(
        eff_console, eff_runtime, kernel_lines, t_start, t_end
    )
    memory = {
        "card_before_mb": card_before,
        "card_peak_mb": card_peak,
        "card_total_mb": card_total,
        "ram_free_min_mb": ram_free_min,
        "swap_peak_mb": swap_peak,
        "driver_errors": driver_errors,
        "kernel_fault_lines": kernel_fault_lines,
    }

    # Verdict (fail-closed per bench.sh:113-136,627-648 & report.py:618-623,1110)
    fault_reasons: list[str] = []
    void_reasons: list[str] = list(console_void_reasons)

    if driver_errors is not None and driver_errors > 0:
        fault_reasons.append(f"driver_errors={driver_errors}")
    if kernel_fault_lines:
        fault_reasons.append(f"{len(kernel_fault_lines)} kernel/driver fault line(s)")
    if console_fault_banner:
        fault_reasons.append("bench/report FAULT banner present")

    if reports_count is None or reports_count == 0:
        void_reasons.append("no measured world frame reports")
    if driver_errors is None and not fault_reasons:
        void_reasons.append("driver_errors missing (fail-closed)")

    if fault_reasons:
        verdict = "FAULT"
        reasons = fault_reasons + void_reasons
    elif void_reasons:
        verdict = "VOID"
        reasons = void_reasons
    else:
        verdict = "CLEAN"
        reasons = ["0 driver errors, 0 kernel fault lines, valid world frame reports"]

    return {
        "conditions": conditions,
        "frames": frames,
        "breakdown": breakdown,
        "counters": counters,
        "memory": memory,
        "verdict": verdict,
        "verdict_reasons": reasons,
    }


def _get_metric(arm: dict[str, Any], metric: str) -> tuple[float | None, str]:
    """Return (value, unit) for a named comparison metric."""
    frames = arm.get("frames") or {}
    bd = arm.get("breakdown") or {}
    mapping: dict[str, tuple[dict[str, Any], str, str]] = {
        "late_median": (frames, "late_median", "ms"),
        "ms_frame_median": (frames, "ms_frame_median", "ms"),
        "late_p95": (frames, "late_p95", "ms"),
        "late_p99": (frames, "late_p99", "ms"),
        "fps_median": (frames, "fps_median", "fps"),
        "low_1pct_fps": (frames, "low_1pct_fps", "fps"),
        "preparing_ms": (bd, "preparing_ms", "ms"),
        "copies_ms": (bd, "copies_ms", "ms"),
        "textures_ms": (bd, "textures_ms", "ms"),
        "gpu_ms": (bd, "gpu_ms", "ms"),
        "copy_back_ms": (bd, "copy_back_ms", "ms"),
        "card_queue_wait_ms": (bd, "card_queue_wait_ms", "ms"),
    }
    if metric not in mapping:
        raise ValueError(f"unknown metric {metric!r}; choose from {', '.join(sorted(mapping))}")
    section, key, unit = mapping[metric]
    return section.get(key), unit


def check_comparable(a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    """Return list of comparability mismatches between two arm records."""
    ca = a.get("conditions") or {}
    cb = b.get("conditions") or {}
    mismatches: list[str] = []

    def cmp_field(key: str, label: str, required: bool = False, ci: bool = False) -> None:
        va = ca.get(key)
        vb = cb.get(key)
        if ci:
            na = va.strip().lower() if isinstance(va, str) else va
            nb = vb.strip().lower() if isinstance(vb, str) else vb
        else:
            na, nb = va, vb
        if required and (na is None or nb is None):
            mismatches.append(f"{label} missing ({va!r} vs {vb!r})")
        elif (na is not None or nb is not None) and na != nb:
            mismatches.append(f"{label} differs ({va!r} vs {vb!r})")

    cmp_field("boot_id", "boot_id")
    cmp_field("nvidia_driver", "nvidia_driver")
    cmp_field("build", "build")
    cmp_field("prepared_sha", "prepared_sha")
    cmp_field("weather", "weather", required=True, ci=True)
    return mismatches


def format_comparison(
    a: dict[str, Any],
    b: dict[str, Any],
    metric: str = "late_median",
    force: bool = False,
) -> tuple[int, str]:
    """Compare arm A and arm B. Returns (exit_code, formatted_text)."""
    va_verdict = a.get("verdict")
    vb_verdict = b.get("verdict")
    name_a = (a.get("conditions") or {}).get("arm_name") or "A"
    name_b = (b.get("conditions") or {}).get("arm_name") or "B"

    # A FAULT/VOID arm is never a row (even under --force).
    bad: list[str] = []
    if va_verdict != "CLEAN":
        bad.append(f"{name_a} is {va_verdict} ({'; '.join(a.get('verdict_reasons') or [])})")
    if vb_verdict != "CLEAN":
        bad.append(f"{name_b} is {vb_verdict} ({'; '.join(b.get('verdict_reasons') or [])})")
    if bad:
        return 3, "REFUSED: a FAULT/VOID arm is never a row: " + " | ".join(bad)

    mismatches = check_comparable(a, b)
    if mismatches and not force:
        return 2, "REFUSED: arms are not comparable: " + "; ".join(mismatches)

    val_a, unit = _get_metric(a, metric)
    val_b, _ = _get_metric(b, metric)
    delta = (val_b - val_a) if (val_a is not None and val_b is not None) else None

    lines: list[str] = []
    if mismatches:
        lines.append("NOT COMPARABLE: " + "; ".join(mismatches))
    lines.append(f"== arm compare: {name_a} (A) -> {name_b} (B)  [metric: {metric}]")

    def fmt(v: float | int | None, u: str = "") -> str:
        if v is None:
            return "null"
        return f"{v:.2f}{(' ' + u) if u else ''}" if isinstance(v, float) else f"{v}{(' ' + u) if u else ''}"

    def fmt_delta(d: float | None, u: str = "") -> str:
        if d is None:
            return "n/a"
        return f"{d:+.2f}{(' ' + u) if u else ''}"

    lines.append(
        f"  primary ({metric}): A={fmt(val_a, unit)}  B={fmt(val_b, unit)}  "
        f"delta={fmt_delta(delta, unit)}"
    )
    lines.append(
        f"  noise floor (the gate record): {NOISE_FLOOR_LOW_MS:.1f}-{NOISE_FLOOR_HIGH_MS:.1f} ms"
    )
    if delta is None:
        lines.append("  floor judgement: n/a (metric missing in A or B)")
    elif unit == "ms" and metric in ("late_median", "ms_frame_median", "late_p95", "late_p99"):
        mag = abs(delta)
        if mag > NOISE_FLOOR_HIGH_MS:
            judgement = f"ABOVE noise floor (|{delta:+.2f}| > {NOISE_FLOOR_HIGH_MS:.1f} ms)"
        elif mag >= NOISE_FLOOR_LOW_MS:
            judgement = f"AT noise floor ({NOISE_FLOOR_LOW_MS:.1f}-{NOISE_FLOOR_HIGH_MS:.1f} ms; inconclusive on frame time)"
        else:
            judgement = f"BELOW noise floor (|{delta:+.2f}| < {NOISE_FLOOR_LOW_MS:.1f} ms; judge on counted counters)"
        lines.append(f"  floor judgement: {judgement}")
    else:
        lines.append(
            f"  floor judgement: counter/rate metric ({unit}); frame-time floor is "
            f"{NOISE_FLOOR_LOW_MS:.1f}-{NOISE_FLOOR_HIGH_MS:.1f} ms"
        )

    # Draw-count balance check (the gate record: <= 15%)
    da = (a.get("frames") or {}).get("draws_median")
    db = (b.get("frames") or {}).get("draws_median")
    if da and db:
        diff_pct = abs(db - da) * 100.0 / min(da, db)
        flag = "  !! >15% draw mismatch (the gate record)" if diff_pct > DRAW_MATCH_MAX_PCT else ""
        lines.append(f"  draws/frame: A={da:.0f}  B={db:.0f}  diff={diff_pct:.1f}%{flag}")

    # Per-counter table
    lines.append("== per-counter deltas (B - A)")
    rows: list[tuple[str, float | int | None, float | int | None, str]] = [
        ("fps_median", (a.get("frames") or {}).get("fps_median"), (b.get("frames") or {}).get("fps_median"), "fps"),
        ("ms_frame_median", (a.get("frames") or {}).get("ms_frame_median"), (b.get("frames") or {}).get("ms_frame_median"), "ms"),
        ("late_median", (a.get("frames") or {}).get("late_median"), (b.get("frames") or {}).get("late_median"), "ms"),
        ("late_p95", (a.get("frames") or {}).get("late_p95"), (b.get("frames") or {}).get("late_p95"), "ms"),
        ("late_p99", (a.get("frames") or {}).get("late_p99"), (b.get("frames") or {}).get("late_p99"), "ms"),
        ("low_1pct_fps", (a.get("frames") or {}).get("low_1pct_fps"), (b.get("frames") or {}).get("low_1pct_fps"), "fps"),
        ("preparing_ms", (a.get("breakdown") or {}).get("preparing_ms"), (b.get("breakdown") or {}).get("preparing_ms"), "ms"),
        ("copies_ms", (a.get("breakdown") or {}).get("copies_ms"), (b.get("breakdown") or {}).get("copies_ms"), "ms"),
        ("copies_mb", (a.get("breakdown") or {}).get("copies_mb"), (b.get("breakdown") or {}).get("copies_mb"), "MB"),
        ("textures_ms", (a.get("breakdown") or {}).get("textures_ms"), (b.get("breakdown") or {}).get("textures_ms"), "ms"),
        ("textures_mb", (a.get("breakdown") or {}).get("textures_mb"), (b.get("breakdown") or {}).get("textures_mb"), "MB"),
        ("gpu_ms", (a.get("breakdown") or {}).get("gpu_ms"), (b.get("breakdown") or {}).get("gpu_ms"), "ms"),
        ("copy_back_ms", (a.get("breakdown") or {}).get("copy_back_ms"), (b.get("breakdown") or {}).get("copy_back_ms"), "ms"),
        ("copy_back_mb", (a.get("breakdown") or {}).get("copy_back_mb"), (b.get("breakdown") or {}).get("copy_back_mb"), "MB"),
        ("card_queue_wait_ms", (a.get("breakdown") or {}).get("card_queue_wait_ms"), (b.get("breakdown") or {}).get("card_queue_wait_ms"), "ms"),
        (
            "REFRESH_WAITS[1] med",
            ((a.get("counters") or {}).get("refresh_waits_asking_ms") or {}).get("median"),
            ((b.get("counters") or {}).get("refresh_waits_asking_ms") or {}).get("median"),
            "ms",
        ),
        (
            "REFRESH_WAITS[1] p95",
            ((a.get("counters") or {}).get("refresh_waits_asking_ms") or {}).get("p95"),
            ((b.get("counters") or {}).get("refresh_waits_asking_ms") or {}).get("p95"),
            "ms",
        ),
        (
            "submit_ask_watch med",
            ((a.get("counters") or {}).get("submit_asking_watch_ms") or {}).get("median"),
            ((b.get("counters") or {}).get("submit_asking_watch_ms") or {}).get("median"),
            "ms",
        ),
        (
            "submit_find_ask med",
            ((a.get("counters") or {}).get("submit_finding_what_to_ask_ms") or {}).get("median"),
            ((b.get("counters") or {}).get("submit_finding_what_to_ask_ms") or {}).get("median"),
            "ms",
        ),
        (
            "hash_passes med",
            ((a.get("counters") or {}).get("hash_passes") or {}).get("median"),
            ((b.get("counters") or {}).get("hash_passes") or {}).get("median"),
            "/f",
        ),
        (
            "compare_passes med",
            ((a.get("counters") or {}).get("compare_passes") or {}).get("median"),
            ((b.get("counters") or {}).get("compare_passes") or {}).get("median"),
            "/f",
        ),
        ("card_peak_mb", (a.get("memory") or {}).get("card_peak_mb"), (b.get("memory") or {}).get("card_peak_mb"), "MB"),
        ("ram_free_min_mb", (a.get("memory") or {}).get("ram_free_min_mb"), (b.get("memory") or {}).get("ram_free_min_mb"), "MB"),
        ("swap_peak_mb", (a.get("memory") or {}).get("swap_peak_mb"), (b.get("memory") or {}).get("swap_peak_mb"), "MB"),
    ]
    for label, x, y, u in rows:
        d = (float(y) - float(x)) if (x is not None and y is not None) else None
        lines.append(f"  {label:<22} A={fmt(x, u):<12} B={fmt(y, u):<12} delta={fmt_delta(d, u)}")

    return 0, "\n".join(lines)


def _is_json_compare(positionals: list[str]) -> bool:
    return len(positionals) == 2 and all(
        p.endswith((".json", ".jsonl")) for p in positionals
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Analyse a single pluto-launcher GPU arm or compare two arm JSON files."
    )
    ap.add_argument(
        "inputs",
        nargs="*",
        help="Arm name/log path (analyse mode), or A.json B.json (compare mode).",
    )
    ap.add_argument(
        "--weather",
        help="Required in analyse mode: weather observed in shot-<name>-5.png (no default).",
    )
    ap.add_argument("--console-log", help="Explicit bench-<name>.log console report path.")
    ap.add_argument(
        "--report-log",
        help="The runner's stdout/file holding bench.sh's report block (== memory, "
        "driver errors, save fingerprint), when it is not beside the runtime log.",
    )
    ap.add_argument("--runtime-log", help="Explicit bench-<name>.log.txt runtime log path.")
    ap.add_argument("--kernel-log", help="Optional journalctl/kernel log for fault extraction.")
    ap.add_argument("--skip", type=int, default=4, help="World reports skipped (default 4, F-0145's late row).")
    ap.add_argument("--jsonl", help="Append the arm JSON object as one line to FILE.")
    ap.add_argument(
        "--metric",
        default="late_median",
        help="Primary metric in compare mode (default: late_median).",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="In compare mode, print table prefixed NOT COMPARABLE when conditions differ.",
    )
    args = ap.parse_args(argv)

    # Compare mode: arm_compare.py A.json B.json [--metric ...] [--force]
    if _is_json_compare(args.inputs):
        try:
            a = json.loads(Path(args.inputs[0]).read_text(encoding="utf-8"))
            b = json.loads(Path(args.inputs[1]).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"arm_compare.py: cannot read arm JSON: {exc}", file=sys.stderr)
            return 2
        try:
            rc, text = format_comparison(a, b, metric=args.metric, force=args.force)
        except ValueError as exc:
            print(f"arm_compare.py: {exc}", file=sys.stderr)
            return 2
        stream = sys.stdout if rc == 0 else sys.stderr
        print(text, file=stream)
        return rc

    # Analyse mode
    if not args.inputs and not args.console_log and not args.runtime_log:
        ap.error("provide an arm name/log path (analyse) or A.json B.json (compare)")
    if len(args.inputs) > 2:
        ap.error("expected at most two input paths")

    if not args.weather or not args.weather.strip():
        print(
            "arm_compare.py: error: --weather is required in analyse mode "
            "(read from shot-<name>-5.png; no default)",
            file=sys.stderr,
        )
        return 2

    console_arg = args.console_log
    runtime_arg = args.runtime_log
    target: str | None = None
    if len(args.inputs) == 1:
        target = args.inputs[0]
    elif len(args.inputs) == 2:
        for p in args.inputs:
            if p.endswith(".log.txt"):
                runtime_arg = runtime_arg or p
            else:
                console_arg = console_arg or p
        target = console_arg or runtime_arg

    arm_name, console_p, runtime_p = resolve_arm_paths(target, console_arg, runtime_arg)
    if (console_p is None or not console_p.is_file()) and (
        runtime_p is None or not runtime_p.is_file()
    ):
        print(
            f"arm_compare.py: no readable log files found for {target or arm_name!r}",
            file=sys.stderr,
        )
        return 2

    console_lines = read_clean_lines(console_p)
    if args.report_log:
        # bench.sh's report block goes to the runner's stdout, not to the game
        # log beside the arm; this lets the caller name that file explicitly.
        report_lines = read_clean_lines(Path(args.report_log))
        if report_lines:
            console_lines = report_lines + console_lines
    runtime_lines = read_clean_lines(runtime_p)
    kernel_lines = read_clean_lines(Path(args.kernel_log)) if args.kernel_log else []

    record = analyse_arm(
        arm_name=arm_name,
        weather=args.weather.strip(),
        console_lines=console_lines,
        runtime_lines=runtime_lines,
        kernel_lines=kernel_lines,
        skip=args.skip,
    )

    if args.jsonl:
        out_p = Path(args.jsonl)
        if out_p.parent:
            out_p.parent.mkdir(parents=True, exist_ok=True)
        with out_p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
