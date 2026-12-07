#!/usr/bin/env python3
"""Offline [PLUTO-PSO] coverage parser and pre-registered gate evaluator.

Reads [PLUTO-PSO] tumbling-window log lines, aggregates run-level PSO coverage
metrics, and evaluates the pre-registered A6/P-06 coverage gate.

Standard library only; Python 3.10+.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
import re
import sys
import tempfile
from typing import Any

MARKER = "[PLUTO-PSO]"
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

DEFAULT_RULES: dict[str, Any] = {
    "min_windows": 2,
    "min_hit_ratio": 0.995,
    "max_hit_ratio_delta": 0.005,
    "compile_budget_factor": 1.05,
    "max_steady_misses": 10,
}

_REQUIRED_INT_FIELDS = (
    "win",
    "t0",
    "t1",
    "draws",
    "pso_lookups",
    "pso_hits",
    "pso_misses",
    "compiles",
    "unique_pipelines",
    "draws_dropped",
    "draws_left_out",
    "being_made",
    "final",
)


@dataclass
class PsoWindow:
    win: int
    t0_ms: int
    t1_ms: int
    dur_ms: float
    draws: int
    lookups: int
    hits: int
    misses: int
    compiles: int
    compile_ms: float | None
    unique_pipelines: int
    draws_dropped: int
    draws_left_out: int
    being_made: int
    final: int


def _parse_nonneg_int(raw: str) -> int | None:
    try:
        val = int(raw)
    except ValueError:
        return None
    if val < 0:
        return None
    return val


def _parse_nonneg_float(raw: str) -> float | None:
    try:
        val = float(raw)
    except ValueError:
        return None
    if not math.isfinite(val) or val < 0.0:
        return None
    return val


def parse_pso_window(line: str) -> PsoWindow | None:
    """Parse a single [PLUTO-PSO] log line by key=value tokens.

    Ignores any tracing prefix before [PLUTO-PSO] and ignores unknown key=value
    tokens. Returns None if the marker is absent or any required field is
    missing/malformed. Missing or empty compile_ms is represented as None.
    """
    idx = line.find(MARKER)
    if idx == -1:
        return None

    payload = _ANSI_RE.sub("", line[idx + len(MARKER) :]).strip()
    if not payload:
        return None

    kv: dict[str, str] = {}
    for token in payload.split():
        if "=" not in token:
            continue
        key, value = token.split("=", 1)
        if key:
            kv[key] = value

    parsed_ints: dict[str, int] = {}
    for key in _REQUIRED_INT_FIELDS:
        raw = kv.get(key)
        if raw is None or raw == "":
            return None
        val = _parse_nonneg_int(raw)
        if val is None:
            return None
        parsed_ints[key] = val

    if parsed_ints["final"] not in (0, 1):
        return None

    dur_raw = kv.get("dur_ms")
    if dur_raw is None or dur_raw == "":
        return None
    dur_ms = _parse_nonneg_float(dur_raw)
    if dur_ms is None:
        return None

    compile_ms: float | None
    if "compile_ms" not in kv or kv["compile_ms"] == "":
        compile_ms = None
    else:
        compile_ms = _parse_nonneg_float(kv["compile_ms"])
        if compile_ms is None:
            return None

    return PsoWindow(
        win=parsed_ints["win"],
        t0_ms=parsed_ints["t0"],
        t1_ms=parsed_ints["t1"],
        dur_ms=dur_ms,
        draws=parsed_ints["draws"],
        lookups=parsed_ints["pso_lookups"],
        hits=parsed_ints["pso_hits"],
        misses=parsed_ints["pso_misses"],
        compiles=parsed_ints["compiles"],
        compile_ms=compile_ms,
        unique_pipelines=parsed_ints["unique_pipelines"],
        draws_dropped=parsed_ints["draws_dropped"],
        draws_left_out=parsed_ints["draws_left_out"],
        being_made=parsed_ints["being_made"],
        final=parsed_ints["final"],
    )


def parse_pso_log(path: str) -> tuple[list[PsoWindow], int]:
    """Read a log file, returning (windows sorted by win, skipped_line_count).

    Non-[PLUTO-PSO] lines are ignored. Lines containing [PLUTO-PSO] that fail
    parsing are counted in skipped_line_count.
    """
    windows: list[PsoWindow] = []
    skipped = 0
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if MARKER not in line:
                continue
            parsed = parse_pso_window(line)
            if parsed is None:
                skipped += 1
            else:
                windows.append(parsed)
    windows.sort(key=lambda w: w.win)
    return windows, skipped


def scenario_windows(
    windows: list[PsoWindow],
    t0_ms: int | None,
    t1_ms: int | None,
) -> list[PsoWindow]:
    """Keep windows overlapping [t0_ms, t1_ms]; either bound may be None.

    Tumbling windows [w.t0_ms, w.t1_ms) that merely touch a query boundary
    (e.g. w.t1_ms == t0_ms or w.t0_ms == t1_ms) do not overlap unless the
    window itself is zero-length (w.t0_ms == w.t1_ms).
    """
    kept: list[PsoWindow] = []
    for w in windows:
        if w.t0_ms == w.t1_ms:
            if t0_ms is not None and w.t0_ms < t0_ms:
                continue
            if t1_ms is not None and w.t0_ms > t1_ms:
                continue
            kept.append(w)
            continue

        if t0_ms is not None and w.t1_ms <= t0_ms:
            continue
        if t1_ms is not None and w.t0_ms >= t1_ms:
            continue
        kept.append(w)
    return kept


def aggregate(windows: list[PsoWindow]) -> dict[str, Any]:
    """Aggregate a sequence of PsoWindow records into run-level metrics."""
    ordered = sorted(windows, key=lambda w: w.win)
    if not ordered:
        return {
            "windows": 0,
            "dur_ms": 0.0,
            "draws": 0,
            "lookups": 0,
            "hits": 0,
            "misses": 0,
            "compiles": 0,
            "compile_ms": None,
            "draws_dropped": 0,
            "draws_left_out": 0,
            "being_made_max": 0,
            "unique_pipelines": 0,
            "unique_pipelines_max": 0,
            "hit_ratio": None,
            "steady_state_misses": 0,
            "has_final": False,
            "last_final": 0,
            "win_gaps": 0,
        }

    draws = sum(w.draws for w in ordered)
    lookups = sum(w.lookups for w in ordered)
    hits = sum(w.hits for w in ordered)
    misses = sum(w.misses for w in ordered)
    compiles = sum(w.compiles for w in ordered)
    dur_ms = sum(w.dur_ms for w in ordered)
    draws_dropped = sum(w.draws_dropped for w in ordered)
    draws_left_out = sum(w.draws_left_out for w in ordered)
    being_made_max = max(w.being_made for w in ordered)
    unique_pipelines = ordered[-1].unique_pipelines
    unique_pipelines_max = max(w.unique_pipelines for w in ordered)

    compile_ms: float | None
    if all(w.compile_ms is not None for w in ordered):
        compile_ms = sum(w.compile_ms for w in ordered if w.compile_ms is not None)
    else:
        compile_ms = None

    # draws_left_out is explicitly excluded from every ratio/denominator.
    hit_ratio = (hits / lookups) if lookups > 0 else None
    steady_state_misses = sum(w.misses for w in ordered[1:])
    has_final = any(w.final == 1 for w in ordered)
    last_final = ordered[-1].final
    win_gaps = sum(
        max(0, nxt.win - cur.win - 1) for cur, nxt in zip(ordered, ordered[1:])
    )

    return {
        "windows": len(ordered),
        "dur_ms": dur_ms,
        "draws": draws,
        "lookups": lookups,
        "hits": hits,
        "misses": misses,
        "compiles": compiles,
        "compile_ms": compile_ms,
        "draws_dropped": draws_dropped,
        "draws_left_out": draws_left_out,
        "being_made_max": being_made_max,
        "unique_pipelines": unique_pipelines,
        "unique_pipelines_max": unique_pipelines_max,
        "hit_ratio": hit_ratio,
        "steady_state_misses": steady_state_misses,
        "has_final": has_final,
        "last_final": last_final,
        "win_gaps": win_gaps,
    }


def gate_coverage(
    base: dict[str, Any],
    changed: dict[str, Any],
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate the pre-registered A6/P-06 PSO coverage gate."""
    cfg = dict(DEFAULT_RULES)
    if rules:
        cfg.update(rules)

    min_windows = int(cfg["min_windows"])
    min_hit_ratio = float(cfg["min_hit_ratio"])
    max_hit_ratio_delta = float(cfg["max_hit_ratio_delta"])
    compile_budget_factor = float(cfg["compile_budget_factor"])
    max_steady_misses = int(cfg["max_steady_misses"])
    eps = 1e-12

    results: dict[str, dict[str, Any]] = {}

    # 1. final: both runs must have has_final and last_final == 1; else INCONCLUSIVE
    base_final_ok = bool(base.get("has_final")) and base.get("last_final") == 1
    chg_final_ok = bool(changed.get("has_final")) and changed.get("last_final") == 1
    if base_final_ok and chg_final_ok:
        results["final"] = {
            "result": "PASS",
            "base": {"has_final": base["has_final"], "last_final": base["last_final"]},
            "changed": {
                "has_final": changed["has_final"],
                "last_final": changed["last_final"],
            },
            "detail": "final=1 present on last window of both arms",
        }
    else:
        missing = []
        if not base_final_ok:
            missing.append("base")
        if not chg_final_ok:
            missing.append("changed")
        results["final"] = {
            "result": "INCONCLUSIVE",
            "base": {
                "has_final": base.get("has_final"),
                "last_final": base.get("last_final"),
            },
            "changed": {
                "has_final": changed.get("has_final"),
                "last_final": changed.get("last_final"),
            },
            "detail": f"missing final=1 on last window ({', '.join(missing)})",
        }

    # 2. windows: at least 2 windows on each side; else INCONCLUSIVE
    base_win = int(base.get("windows", 0))
    chg_win = int(changed.get("windows", 0))
    if base_win >= min_windows and chg_win >= min_windows:
        results["windows"] = {
            "result": "PASS",
            "base": base_win,
            "changed": chg_win,
            "detail": f"both arms have >= {min_windows} windows",
        }
    else:
        results["windows"] = {
            "result": "INCONCLUSIVE",
            "base": base_win,
            "changed": chg_win,
            "detail": f"need >= {min_windows} windows per arm (base={base_win}, changed={chg_win})",
        }

    # 3. hit_ratio: both >= 0.995 and |changed - base| <= 0.005
    base_hr = base.get("hit_ratio")
    chg_hr = changed.get("hit_ratio")
    if base_hr is None or chg_hr is None:
        results["hit_ratio"] = {
            "result": "INCONCLUSIVE",
            "base": base_hr,
            "changed": chg_hr,
            "detail": "hit_ratio undefined (zero lookups on at least one arm)",
        }
    else:
        delta_hr = abs(chg_hr - base_hr)
        ok = (
            base_hr >= min_hit_ratio - eps
            and chg_hr >= min_hit_ratio - eps
            and delta_hr <= max_hit_ratio_delta + eps
        )
        results["hit_ratio"] = {
            "result": "PASS" if ok else "FAIL",
            "base": base_hr,
            "changed": chg_hr,
            "detail": (
                f"base={base_hr:.6f}, changed={chg_hr:.6f}, "
                f"|delta|={delta_hr:.6f} (min={min_hit_ratio}, max_delta={max_hit_ratio_delta})"
            ),
        }

    # 4. unique_pipelines: changed == base
    base_uniq = base.get("unique_pipelines")
    chg_uniq = changed.get("unique_pipelines")
    if base_win == 0 or chg_win == 0:
        results["unique_pipelines"] = {
            "result": "INCONCLUSIVE",
            "base": base_uniq,
            "changed": chg_uniq,
            "detail": "cannot compare unique_pipelines with zero windows",
        }
    else:
        ok = chg_uniq == base_uniq
        results["unique_pipelines"] = {
            "result": "PASS" if ok else "FAIL",
            "base": base_uniq,
            "changed": chg_uniq,
            "detail": f"base={base_uniq}, changed={chg_uniq} (must be equal)",
        }

    # 5. compile_budget: changed <= base * 1.05; None on either side -> INCONCLUSIVE
    base_cms = base.get("compile_ms")
    chg_cms = changed.get("compile_ms")
    if base_cms is None or chg_cms is None:
        results["compile_budget"] = {
            "result": "INCONCLUSIVE",
            "base": base_cms,
            "changed": chg_cms,
            "detail": "compile_ms missing on at least one window",
        }
    else:
        limit = base_cms * compile_budget_factor
        ok = chg_cms <= limit + 1e-9
        results["compile_budget"] = {
            "result": "PASS" if ok else "FAIL",
            "base": base_cms,
            "changed": chg_cms,
            "detail": (
                f"changed={chg_cms:.2f} ms vs limit={limit:.2f} ms "
                f"(base={base_cms:.2f} ms * {compile_budget_factor})"
            ),
        }

    # 6. steady_misses: changed steady_state_misses <= 10
    base_sm = int(base.get("steady_state_misses", 0))
    chg_sm = int(changed.get("steady_state_misses", 0))
    ok = chg_sm <= max_steady_misses
    results["steady_misses"] = {
        "result": "PASS" if ok else "FAIL",
        "base": base_sm,
        "changed": chg_sm,
        "detail": f"changed={chg_sm} (limit <= {max_steady_misses}; base={base_sm})",
    }

    rule_states = [r["result"] for r in results.values()]
    if "FAIL" in rule_states:
        verdict = "FAIL"
    elif "INCONCLUSIVE" in rule_states:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "PASS"

    reasons = [
        f"{name} ({info['result']}): {info['detail']}"
        for name, info in results.items()
        if info["result"] != "PASS"
    ]

    return {
        "verdict": verdict,
        "rules": results,
        "reasons": reasons,
    }


def _format_aggregate(agg: dict[str, Any], skipped: int | None = None) -> str:
    hr = "None" if agg["hit_ratio"] is None else f"{agg['hit_ratio']:.6f}"
    cms = "None" if agg["compile_ms"] is None else f"{agg['compile_ms']:.2f}"
    lines = [
        f"windows: {agg['windows']} (gaps={agg['win_gaps']}, has_final={agg['has_final']}, last_final={agg['last_final']})",
        f"dur_ms: {agg['dur_ms']:.1f}",
        f"draws: {agg['draws']} (dropped={agg['draws_dropped']}, left_out={agg['draws_left_out']})",
        f"pso: lookups={agg['lookups']} hits={agg['hits']} misses={agg['misses']} hit_ratio={hr}",
        f"steady_state_misses: {agg['steady_state_misses']}",
        f"compiles: {agg['compiles']} compile_ms={cms} being_made_max={agg['being_made_max']}",
        f"unique_pipelines: {agg['unique_pipelines']} (max={agg['unique_pipelines_max']})",
    ]
    if skipped is not None:
        lines.append(f"skipped_lines: {skipped}")
    return "\n".join(lines)


def _format_gate(gate: dict[str, Any]) -> str:
    lines = [f"verdict: {gate['verdict']}"]
    for name, info in gate["rules"].items():
        lines.append(f"  {name}: {info['result']} — {info['detail']}")
    if gate["reasons"]:
        lines.append("reasons:")
        for reason in gate["reasons"]:
            lines.append(f"  - {reason}")
    return "\n".join(lines)


def _make_line(
    *,
    win: int,
    t0: int,
    t1: int,
    dur_ms: float = 60000.0,
    draws: int = 50000,
    pso_lookups: int = 50000,
    pso_hits: int = 50000,
    pso_misses: int = 0,
    compiles: int = 0,
    compile_ms: float | None = 200.0,
    unique_pipelines: int = 1420,
    draws_dropped: int = 0,
    draws_left_out: int = 375,
    being_made: int = 0,
    final: int = 0,
    prefix: str = "2026-12-02T10:00:00Z INFO victory_gpu::pipeline: ",
    extra: str = "",
    reordered: bool = False,
) -> str:
    parts = [
        f"win={win}",
        f"t0={t0}",
        f"t1={t1}",
        f"dur_ms={dur_ms:.1f}",
        f"draws={draws}",
        f"pso_lookups={pso_lookups}",
        f"pso_hits={pso_hits}",
        f"pso_misses={pso_misses}",
        f"compiles={compiles}",
    ]
    if compile_ms is not None:
        parts.append(f"compile_ms={compile_ms:.1f}")
    parts.extend(
        [
            f"unique_pipelines={unique_pipelines}",
            f"draws_dropped={draws_dropped}",
            f"draws_left_out={draws_left_out}",
            f"being_made={being_made}",
            f"final={final}",
        ]
    )
    if reordered:
        parts = list(reversed(parts))
    if extra:
        parts.append(extra)
    return f"{prefix}{MARKER} {' '.join(parts)}"


def _parse_lines(lines: list[str]) -> tuple[list[PsoWindow], int]:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tmp:
        tmp.write("\n".join(lines) + "\n")
        tmp_path = tmp.name
    try:
        return parse_pso_log(tmp_path)
    finally:
        os.unlink(tmp_path)


def _run_self_test() -> int:
    # Base fixture from spec §4:
    # Win 1 (warmup): 50,000 lookups, 100 misses, compile_ms 2,800
    # Win 2 (steady): 50,000 lookups, 0 misses, compile_ms 200
    # Totals: lookups 100,000, hits 99,900 (0.999), unique 1,420, compile_ms 3,000,
    # steady_state_misses 0, draws_left_out 750, final=1 on last window.
    base_lines = [
        _make_line(
            win=1,
            t0=1000,
            t1=61000,
            pso_lookups=50000,
            pso_hits=49900,
            pso_misses=100,
            compiles=100,
            compile_ms=2800.0,
            unique_pipelines=1420,
            draws_left_out=375,
            final=0,
        ),
        _make_line(
            win=2,
            t0=61000,
            t1=121000,
            pso_lookups=50000,
            pso_hits=50000,
            pso_misses=0,
            compiles=0,
            compile_ms=200.0,
            unique_pipelines=1420,
            draws_left_out=375,
            final=1,
        ),
    ]
    base_wins, base_skipped = _parse_lines(base_lines)
    if base_skipped != 0 or len(base_wins) != 2:
        print("FAIL base_setup")
        return 1
    base_agg = aggregate(base_wins)
    if not (
        base_agg["lookups"] == 100000
        and base_agg["hits"] == 99900
        and abs(base_agg["hit_ratio"] - 0.999) < 1e-12
        and base_agg["unique_pipelines"] == 1420
        and base_agg["compile_ms"] == 3000.0
        and base_agg["steady_state_misses"] == 0
        and base_agg["draws_left_out"] == 750
        and base_agg["has_final"] is True
        and base_agg["last_final"] == 1
    ):
        print("FAIL base_aggregate")
        return 1

    fixtures: list[tuple[str, Any]] = []

    def check_1_identical() -> bool:
        wins, skipped = _parse_lines(base_lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return skipped == 0 and res["verdict"] == "PASS" and not res["reasons"]

    def check_2_hit_ratio_fail() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49000,
                pso_misses=1000,
                compiles=1000,
                compile_ms=2800.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=0,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=200.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=1,
            ),
        ]
        wins, _ = _parse_lines(lines)
        agg = aggregate(wins)
        res = gate_coverage(base_agg, agg)
        return (
            abs(agg["hit_ratio"] - 0.990) < 1e-12
            and res["verdict"] == "FAIL"
            and res["rules"]["hit_ratio"]["result"] == "FAIL"
        )

    def check_3_unique_pipelines_fail() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49900,
                pso_misses=100,
                compiles=100,
                compile_ms=2800.0,
                unique_pipelines=1380,
                draws_left_out=375,
                final=0,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=200.0,
                unique_pipelines=1380,
                draws_left_out=375,
                final=1,
            ),
        ]
        wins, _ = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return (
            res["verdict"] == "FAIL"
            and res["rules"]["unique_pipelines"]["result"] == "FAIL"
        )

    def check_4_compile_budget_fail() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49900,
                pso_misses=100,
                compiles=100,
                compile_ms=3800.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=0,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=200.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=1,
            ),
        ]
        wins, _ = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return (
            res["verdict"] == "FAIL"
            and res["rules"]["compile_budget"]["result"] == "FAIL"
        )

    def check_5_compile_ms_absent() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49900,
                pso_misses=100,
                compiles=100,
                compile_ms=None,
                unique_pipelines=1420,
                draws_left_out=375,
                final=0,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=None,
                unique_pipelines=1420,
                draws_left_out=375,
                final=1,
                extra="compile_ms=",
            ),
        ]
        wins, skipped = _parse_lines(lines)
        agg = aggregate(wins)
        res = gate_coverage(base_agg, agg)
        return (
            skipped == 0
            and agg["compile_ms"] is None
            and res["verdict"] == "INCONCLUSIVE"
            and res["rules"]["compile_budget"]["result"] == "INCONCLUSIVE"
        )

    def check_6_malformed_line_skipped() -> bool:
        lines = [
            "2026-12-02T10:00:00Z INFO unrelated tracing line",
            base_lines[0],
            "2026-12-02T10:00:30Z WARN [PLUTO-PSO] win=99 pso_lookups=NOT_AN_INT",
            base_lines[1],
        ]
        wins, skipped = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return len(wins) == 2 and skipped == 1 and res["verdict"] == "PASS"

    def check_7_draws_left_out_ignored() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49900,
                pso_misses=100,
                compiles=100,
                compile_ms=2800.0,
                unique_pipelines=1420,
                draws_left_out=450,
                final=0,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=200.0,
                unique_pipelines=1420,
                draws_left_out=450,
                final=1,
            ),
        ]
        wins, _ = _parse_lines(lines)
        agg = aggregate(wins)
        res = gate_coverage(base_agg, agg)
        return (
            agg["draws_left_out"] == 900
            and abs(agg["hit_ratio"] - 0.999) < 1e-12
            and res["verdict"] == "PASS"
        )

    def check_8_missing_final() -> bool:
        lines = [
            base_lines[0],
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=200.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=0,
            ),
        ]
        wins, _ = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return (
            res["verdict"] == "INCONCLUSIVE"
            and res["rules"]["final"]["result"] == "INCONCLUSIVE"
        )

    def check_9_single_window() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=100000,
                pso_hits=99900,
                pso_misses=100,
                compiles=100,
                compile_ms=3000.0,
                unique_pipelines=1420,
                draws_left_out=750,
                final=1,
            ),
        ]
        wins, _ = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return (
            res["verdict"] == "INCONCLUSIVE"
            and res["rules"]["windows"]["result"] == "INCONCLUSIVE"
        )

    def check_10_unknown_token_and_key_order() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49900,
                pso_misses=100,
                compiles=100,
                compile_ms=2800.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=0,
                extra="foo=1 bar=baz",
                reordered=True,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=50000,
                pso_misses=0,
                compiles=0,
                compile_ms=200.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=1,
                extra="foo=1",
                reordered=True,
            ),
        ]
        wins, skipped = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        return len(wins) == 2 and skipped == 0 and res["verdict"] == "PASS"

    def check_11_steady_misses_and_scenario_filter() -> bool:
        lines = [
            _make_line(
                win=1,
                t0=1000,
                t1=61000,
                pso_lookups=50000,
                pso_hits=49900,
                pso_misses=100,
                compiles=100,
                compile_ms=2800.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=0,
            ),
            _make_line(
                win=2,
                t0=61000,
                t1=121000,
                pso_lookups=50000,
                pso_hits=49985,
                pso_misses=15,
                compiles=15,
                compile_ms=200.0,
                unique_pipelines=1420,
                draws_left_out=375,
                final=1,
            ),
        ]
        wins, _ = _parse_lines(lines)
        res = gate_coverage(base_agg, aggregate(wins))
        w2_only = scenario_windows(wins, 61000, 121000)
        return (
            res["verdict"] == "FAIL"
            and res["rules"]["steady_misses"]["result"] == "FAIL"
            and len(w2_only) == 1
            and w2_only[0].win == 2
        )

    fixtures = [
        ("fixture_1_identical_pass", check_1_identical),
        ("fixture_2_hit_ratio_fail", check_2_hit_ratio_fail),
        ("fixture_3_unique_pipelines_fail", check_3_unique_pipelines_fail),
        ("fixture_4_compile_budget_fail", check_4_compile_budget_fail),
        ("fixture_5_compile_ms_absent_inconclusive", check_5_compile_ms_absent),
        ("fixture_6_malformed_line_skipped", check_6_malformed_line_skipped),
        ("fixture_7_draws_left_out_pass", check_7_draws_left_out_ignored),
        ("fixture_8_missing_final_inconclusive", check_8_missing_final),
        ("fixture_9_single_window_inconclusive", check_9_single_window),
        ("fixture_10_unknown_token_ignored", check_10_unknown_token_and_key_order),
        (
            "fixture_11_steady_misses_and_scenario_window",
            check_11_steady_misses_and_scenario_filter,
        ),
    ]

    for name, fn in fixtures:
        try:
            passed = bool(fn())
        except Exception as exc:
            print(f"FAIL {name}: {exc}")
            return 1
        if not passed:
            print(f"FAIL {name}")
            return 1

    print(f"OK ({len(fixtures)}/{len(fixtures)} fixtures passed)")
    return 0


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline [PLUTO-PSO] coverage log parser and gate evaluator."
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run built-in fixture verification suite and exit.",
    )
    parser.add_argument(
        "--log",
        type=str,
        default=None,
        help="Parse and aggregate a single log file.",
    )
    parser.add_argument(
        "--base",
        type=str,
        default=None,
        help="Baseline log file for gate comparison (pair with --changed).",
    )
    parser.add_argument(
        "--changed",
        type=str,
        default=None,
        help="Changed log file for gate comparison (pair with --base).",
    )
    parser.add_argument(
        "--t0",
        type=int,
        default=None,
        metavar="MS",
        help="Optional scenario start bound (epoch ms).",
    )
    parser.add_argument(
        "--t1",
        type=int,
        default=None,
        metavar="MS",
        help="Optional scenario end bound (epoch ms).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit output as JSON.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    modes = sum(
        [
            bool(args.self_test),
            args.log is not None,
            args.base is not None or args.changed is not None,
        ]
    )
    if modes != 1:
        parser.error("choose exactly one mode: --self-test, --log, or --base/--changed")

    if args.self_test:
        return _run_self_test()

    if args.log is not None:
        wins, skipped = parse_pso_log(args.log)
        wins = scenario_windows(wins, args.t0, args.t1)
        agg = aggregate(wins)
        if args.as_json:
            out = dict(agg)
            out["skipped_lines"] = skipped
            print(json.dumps(out, indent=2, sort_keys=True))
        else:
            print(_format_aggregate(agg, skipped=skipped))
        return 0

    if args.base is None or args.changed is None:
        parser.error("--base and --changed must both be provided")

    base_wins, base_skipped = parse_pso_log(args.base)
    chg_wins, chg_skipped = parse_pso_log(args.changed)
    base_wins = scenario_windows(base_wins, args.t0, args.t1)
    chg_wins = scenario_windows(chg_wins, args.t0, args.t1)
    base_agg = aggregate(base_wins)
    chg_agg = aggregate(chg_wins)
    gate = gate_coverage(base_agg, chg_agg)

    if args.as_json:
        print(json.dumps(gate, indent=2, sort_keys=True))
    else:
        print(_format_gate(gate))
        if base_skipped or chg_skipped:
            print(f"skipped_lines: base={base_skipped} changed={chg_skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
