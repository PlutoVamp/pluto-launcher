#!/usr/bin/env python3
"""Deterministic paired A/B grader for bench/experiments.jsonl."""

from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import re
import statistics
import sys
import tempfile
import unittest
from typing import Any


def _cpu_work(row: dict[str, Any]) -> float | None:
    if row.get("cpu_work_ms") is not None:
        return float(row["cpu_work_ms"])
    prep = row.get("preparing_ms")
    cb = row.get("copy_back_ms")
    if prep is not None and cb is not None:
        return round(float(prep) + float(cb), 4)
    return None


def _median_num(rows: list[dict[str, Any]], key: str, getter=None) -> float | None:
    vals: list[float] = []
    for r in rows:
        v = getter(r) if getter else r.get(key)
        if v is not None:
            vals.append(float(v))
    return statistics.median(vals) if vals else None


def load_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _flag_true(row: dict[str, Any], key: str) -> bool:
    """Interpret an optional boolean/int Pluto gate flag, defaulting to False for legacy rows."""
    val = row.get(key)
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes")
    return False


def _label_matches(label: str, needle: str) -> bool:
    """Match an arm label by bounded token so prefixes, digits and suffixes do not collide."""
    if not needle:
        return False
    return re.search(
        rf"(?<![A-Za-z0-9_]){re.escape(needle)}(?=$|[^A-Za-z0-9_])", label
    ) is not None


def grade_experiment(
    rows: list[dict[str, Any]],
    control_substr: str,
    treatment_substr: str,
    gate: str,
    vram_total_mb: float = 12227.0,
    reboot_sentinel: pathlib.Path | None = None,
    strict: bool = False,
    exact: bool = False,
    pre_registered: bool = False,
) -> dict[str, Any]:
    """Score matched control vs treatment arms against G2 or G1b gates.

    `exact` uses full-label equality (authoritative for a pre-registered gate).
    `pre_registered` adds the p95/hitch/cap-compression conditions that the
    generic G2 default does not enforce. Both are opt-in so archived commands
    keep scoring the same way.
    """
    if exact:
        ctrl = [r for r in rows if str(r.get("label", "")) == control_substr]
        trt = [r for r in rows if str(r.get("label", "")) == treatment_substr]
    else:
        ctrl = [r for r in rows if _label_matches(str(r.get("label", "")), control_substr)]
        trt = [r for r in rows if _label_matches(str(r.get("label", "")), treatment_substr)]
    warnings: list[str] = []
    matched = ctrl + trt
    p03_warn_void_count = sum(1 for r in matched if _flag_true(r, "p03_warn_void"))
    p03_hard_stop_count = sum(1 for r in matched if _flag_true(r, "p03_hard_stop"))

    if reboot_sentinel is not None and reboot_sentinel.exists():
        return {
            "gate": gate,
            "gate_result": "ABORT_INFRA",
            "exit_code": 2,
            "reason": f"reboot sentinel present: {reboot_sentinel}",
            "control_arms": len(ctrl),
            "treatment_arms": len(trt),
            "p03_warn_void_count": p03_warn_void_count,
            "p03_hard_stop_count": p03_hard_stop_count,
            "warnings": warnings,
        }

    if not ctrl or not trt:
        return {
            "gate": gate,
            "gate_result": "REJECT",
            "exit_code": 1,
            "reason": f"missing arms (control={len(ctrl)}, treatment={len(trt)})",
            "control_arms": len(ctrl),
            "treatment_arms": len(trt),
            "p03_warn_void_count": p03_warn_void_count,
            "p03_hard_stop_count": p03_hard_stop_count,
            "warnings": warnings,
        }

    if len(ctrl) < 2 or len(trt) < 2:
        warnings.append(f"fewer than 2 arms on a side (control={len(ctrl)}, treatment={len(trt)})")

    for r in matched:
        err = r.get("driver_errors")
        if err is None:
            msg = f"driver_errors is null in {r.get('label')}"
            if strict:
                return {
                    "gate": gate,
                    "gate_result": "ABORT_INFRA",
                    "exit_code": 2,
                    "reason": msg,
                    "control_arms": len(ctrl),
                    "treatment_arms": len(trt),
                    "p03_warn_void_count": p03_warn_void_count,
                    "p03_hard_stop_count": p03_hard_stop_count,
                    "warnings": warnings,
                }
            warnings.append(msg)
        elif int(err) > 0:
            return {
                "gate": gate,
                "gate_result": "ABORT_INFRA",
                "exit_code": 2,
                "reason": f"driver_errors={err} in {r.get('label')}",
                "control_arms": len(ctrl),
                "treatment_arms": len(trt),
                "p03_warn_void_count": p03_warn_void_count,
                "p03_hard_stop_count": p03_hard_stop_count,
                "warnings": warnings,
            }

    # Pluto P-03 warning-class gating is active only in --pre-registered mode
    # so archived commands remain directly comparable.
    voided_arms: list[dict[str, Any]] = []
    if pre_registered:
        hard_stop_labels = [str(r.get("label")) for r in matched if _flag_true(r, "p03_hard_stop")]
        if hard_stop_labels:
            return {
                "gate": gate,
                "gate_result": "ABORT_INFRA",
                "exit_code": 2,
                "reason": f"p03_hard_stop in {', '.join(hard_stop_labels)}",
                "control": control_substr,
                "treatment": treatment_substr,
                "control_arms": len(ctrl),
                "treatment_arms": len(trt),
                "p03_warn_void_count": p03_warn_void_count,
                "p03_hard_stop_count": p03_hard_stop_count,
                "voided_arms": voided_arms,
                "exact_labels": exact,
                "pre_registered": pre_registered,
                "warnings": warnings,
            }
        valid_ctrl: list[dict[str, Any]] = []
        valid_trt: list[dict[str, Any]] = []
        for side, group, target in (("control", ctrl, valid_ctrl), ("treatment", trt, valid_trt)):
            for r in group:
                if _flag_true(r, "p03_warn_void"):
                    entry = {"side": side, "label": r.get("label"), "reason": "p03_warn_void"}
                    voided_arms.append(entry)
                    warnings.append(f"voided {side} arm {r.get('label')}: p03_warn_void")
                else:
                    target.append(r)
    else:
        valid_ctrl = ctrl
        valid_trt = trt

    c_cpu = _median_num(valid_ctrl, "cpu_work_ms", _cpu_work)
    t_cpu = _median_num(valid_trt, "cpu_work_ms", _cpu_work)
    c_hitch = _median_num(valid_ctrl, "hitches_gt_50ms")
    t_hitch = _median_num(valid_trt, "hitches_gt_50ms")
    c_vram = _median_num(valid_ctrl, "vram_peak_mb")
    t_vram = _median_num(valid_trt, "vram_peak_mb")
    c_noroom = _median_num(valid_ctrl, "no_room_pct")
    t_noroom = _median_num(valid_trt, "no_room_pct")
    c_p95 = _median_num(valid_ctrl, "frame_p95_ms")
    t_p95 = _median_num(valid_trt, "frame_p95_ms")
    c_pct34 = _median_num(valid_ctrl, "pct_over_34ms")
    t_pct34 = _median_num(valid_trt, "pct_over_34ms")
    c_hitch100 = _median_num(valid_ctrl, "hitch_count_100ms")
    t_hitch100 = _median_num(valid_trt, "hitch_count_100ms")

    cpu_delta = round(t_cpu - c_cpu, 4) if (t_cpu is not None and c_cpu is not None) else None
    vram_pct = round((t_vram / vram_total_mb) * 100.0, 2) if t_vram is not None else None

    if pre_registered and voided_arms:
        if not valid_ctrl or not valid_trt:
            result, code = "INCONCLUSIVE", 2
            reason = (
                f"p03_warn_void left zero valid arms "
                f"(control={len(valid_ctrl)}/{len(ctrl)}, treatment={len(valid_trt)}/{len(trt)})"
            )
        else:
            result, code = "VOID_DRIVER_WARN", 1
            reason = (
                f"p03_warn_void excluded {len(voided_arms)} arm(s): "
                f"{', '.join(str(v['label']) for v in voided_arms)}"
            )
    else:
        if t_vram is None or c_vram is None:
            msg = "vram_peak_mb missing on one or both sides"
            if strict:
                return {
                    "gate": gate,
                    "gate_result": "REJECT",
                    "exit_code": 1,
                    "reason": msg,
                    "control_arms": len(ctrl),
                    "treatment_arms": len(trt),
                    "p03_warn_void_count": p03_warn_void_count,
                    "p03_hard_stop_count": p03_hard_stop_count,
                    "warnings": warnings,
                }
            warnings.append(msg)

        if gate == "g2":
            if cpu_delta is None or c_cpu is None:
                result, code, reason = "REJECT", 1, "missing cpu_work_ms"
            else:
                hitch_ok = (
                    t_hitch is None
                    or c_hitch is None
                    or t_hitch <= max(c_hitch + 1.0, c_hitch * 1.10)
                )
                vram_ok = t_vram is None or c_vram is None or t_vram <= c_vram + 150.0
                pct_gain = (cpu_delta / c_cpu) * 100.0 if c_cpu > 0 else 0.0
                if (cpu_delta <= -1.0 or pct_gain <= -3.0) and hitch_ok and vram_ok:
                    result, code, reason = "PROMOTE", 0, "G2 cpu_work_ms improved with non-regressing hitches/VRAM"
                elif -1.0 < cpu_delta <= -0.5 and hitch_ok and vram_ok:
                    result, code, reason = "KEEP_BEHIND_FLAG", 0, "marginal G2 cpu_work_ms win (-0.5 to -1.0 ms)"
                else:
                    result, code, reason = "REJECT", 1, "G2 gate not met (cpu_work_ms, hitches, or VRAM regressed)"
                if pre_registered and result in ("PROMOTE", "KEEP_BEHIND_FLAG"):
                    p95_delta = round(t_p95 - c_p95, 4) if (t_p95 is not None and c_p95 is not None) else None
                    pct34_delta = round(t_pct34 - c_pct34, 4) if (t_pct34 is not None and c_pct34 is not None) else None
                    # Pluto pre-registered gate: guard against capped 33.3 ms p50
                    # hiding p95, >34 ms share, or 50/100 ms hitch regressions.
                    if (
                        p95_delta is None
                        or pct34_delta is None
                        or p95_delta > 2.5
                        or pct34_delta > 1.0
                        or (c_hitch is not None and t_hitch is not None and t_hitch > c_hitch * 1.10)
                        or (c_hitch100 is not None and t_hitch100 is not None and t_hitch100 > c_hitch100)
                    ):
                        result, code = "REJECT", 1
                        reason = "pre-registered gate: p95 / pct_over_34 / hitches regressed or missing"
        elif gate == "g1b":
            vram_ok = vram_pct is not None and vram_pct < 90.0
            noroom_ok = t_noroom is not None and t_noroom < 5.0
            cpu_ok = cpu_delta is not None and cpu_delta <= 0.5
            if vram_ok and noroom_ok and cpu_ok:
                result, code, reason = "PROMOTE", 0, "G1b VRAM <90%, no_room <5%, cpu_work_ms non-regressing"
            else:
                result, code, reason = "REJECT", 1, "G1b gate not met"
        else:
            raise ValueError(f"unsupported gate: {gate}")

    return {
        "ts_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "gate": gate,
        "gate_result": result,
        "exit_code": code,
        "reason": reason,
        "control": control_substr,
        "treatment": treatment_substr,
        "control_arms": len(ctrl),
        "treatment_arms": len(trt),
        "valid_control_arms": len(valid_ctrl),
        "valid_treatment_arms": len(valid_trt),
        "p03_warn_void_count": p03_warn_void_count,
        "p03_hard_stop_count": p03_hard_stop_count,
        "voided_arms": voided_arms,
        "control_cpu_work_ms": c_cpu,
        "treatment_cpu_work_ms": t_cpu,
        "cpu_work_delta_ms": cpu_delta,
        "control_hitches_gt_50ms": c_hitch,
        "treatment_hitches_gt_50ms": t_hitch,
        "control_vram_peak_mb": c_vram,
        "treatment_vram_peak_mb": t_vram,
        "treatment_vram_peak_pct": vram_pct,
        "control_no_room_pct": c_noroom,
        "treatment_no_room_pct": t_noroom,
        "control_frame_p95_ms": c_p95,
        "treatment_frame_p95_ms": t_p95,
        "frame_p95_delta_ms": round(t_p95 - c_p95, 4) if (t_p95 is not None and c_p95 is not None) else None,
        "control_pct_over_34ms": c_pct34,
        "treatment_pct_over_34ms": t_pct34,
        "control_hitch_count_100ms": c_hitch100,
        "treatment_hitch_count_100ms": t_hitch100,
        "exact_labels": exact,
        "pre_registered": pre_registered,
        "warnings": warnings,
    }


class _SelfTest(unittest.TestCase):
    def test_g2_promote(self) -> None:
        rows = [
            {"label": "ctrl-1", "preparing_ms": 25.0, "copy_back_ms": 7.0, "hitches_gt_50ms": 300, "vram_peak_mb": 11000, "driver_errors": 0},
            {"label": "ctrl-2", "preparing_ms": 25.2, "copy_back_ms": 7.0, "hitches_gt_50ms": 310, "vram_peak_mb": 11050, "driver_errors": 0},
            {"label": "trt-1", "cpu_work_ms": 29.8, "hitches_gt_50ms": 295, "vram_peak_mb": 11020, "driver_errors": 0},
            {"label": "trt-2", "cpu_work_ms": 30.0, "hitches_gt_50ms": 305, "vram_peak_mb": 11040, "driver_errors": 0},
        ]
        res = grade_experiment(rows, "ctrl", "trt", "g2")
        self.assertEqual(res["gate_result"], "PROMOTE")
        self.assertEqual(res["exit_code"], 0)

    def test_g2_keep_behind_flag(self) -> None:
        rows = [
            {"label": "ctrl-1", "cpu_work_ms": 32.0, "hitches_gt_50ms": 200, "vram_peak_mb": 10000, "driver_errors": 0},
            {"label": "ctrl-2", "cpu_work_ms": 32.0, "hitches_gt_50ms": 200, "vram_peak_mb": 10000, "driver_errors": 0},
            {"label": "trt-1", "cpu_work_ms": 31.3, "hitches_gt_50ms": 200, "vram_peak_mb": 10000, "driver_errors": 0},
            {"label": "trt-2", "cpu_work_ms": 31.3, "hitches_gt_50ms": 200, "vram_peak_mb": 10000, "driver_errors": 0},
        ]
        res = grade_experiment(rows, "ctrl", "trt", "g2")
        self.assertEqual(res["gate_result"], "KEEP_BEHIND_FLAG")

    def test_abort_on_driver_error_and_sentinel(self) -> None:
        rows = [
            {"label": "ctrl-1", "cpu_work_ms": 32.0, "driver_errors": 0},
            {"label": "trt-1", "cpu_work_ms": 30.0, "driver_errors": 2},
        ]
        self.assertEqual(grade_experiment(rows, "ctrl", "trt", "g2")["gate_result"], "ABORT_INFRA")
        with tempfile.TemporaryDirectory() as td:
            sentinel = pathlib.Path(td) / "REBOOT-REQUIRED"
            sentinel.write_text("Xid 32", encoding="utf-8")
            self.assertEqual(
                grade_experiment(rows[:1] + [{"label": "trt-1", "cpu_work_ms": 30.0, "driver_errors": 0}], "ctrl", "trt", "g2", reboot_sentinel=sentinel)["gate_result"],
                "ABORT_INFRA",
            )

    def test_g1b_promote_and_reject(self) -> None:
        rows = [
            {"label": "ctrl-1", "cpu_work_ms": 32.0, "vram_peak_mb": 11500, "no_room_pct": 90.0, "driver_errors": 0},
            {"label": "ctrl-2", "cpu_work_ms": 32.0, "vram_peak_mb": 11500, "no_room_pct": 90.0, "driver_errors": 0},
            {"label": "trt-1", "cpu_work_ms": 32.2, "vram_peak_mb": 9500, "no_room_pct": 1.0, "driver_errors": 0},
            {"label": "trt-2", "cpu_work_ms": 32.2, "vram_peak_mb": 9600, "no_room_pct": 2.0, "driver_errors": 0},
        ]
        self.assertEqual(grade_experiment(rows, "ctrl", "trt", "g1b")["gate_result"], "PROMOTE")
        rows[2]["no_room_pct"] = 10.0
        rows[3]["no_room_pct"] = 10.0
        self.assertEqual(grade_experiment(rows, "ctrl", "trt", "g1b")["gate_result"], "REJECT")

    def test_prefix_label_no_collision(self) -> None:
        rows = [
            {"label": "ab-g2-wr-v082old", "cpu_work_ms": 27.9, "hitches_gt_50ms": 272, "vram_peak_mb": 11474, "driver_errors": 0},
            {"label": "ab-g2-wr-v082old_wr", "cpu_work_ms": 33.4, "hitches_gt_50ms": 495, "vram_peak_mb": 10207, "driver_errors": 0},
        ]
        res = grade_experiment(rows, "g2-wr-v082old", "g2-wr-v082old_wr", "g2")
        self.assertEqual(res["gate_result"], "REJECT")
        self.assertEqual(res["control_arms"], 1)
        self.assertEqual(res["treatment_arms"], 1)
        self.assertEqual(res["control_cpu_work_ms"], 27.9)
        self.assertEqual(res["treatment_cpu_work_ms"], 33.4)
        self.assertEqual(res["cpu_work_delta_ms"], 5.5)

    def test_digit_suffix_and_exact_no_collision(self) -> None:
        rows = [
            {"label": "ab-g2-cap1024", "cpu_work_ms": 30.0, "hitches_gt_50ms": 100, "vram_peak_mb": 10500, "driver_errors": 0},
            {"label": "ab-g2-cap10242", "cpu_work_ms": 25.0, "hitches_gt_50ms": 90, "vram_peak_mb": 10500, "driver_errors": 0},
            {"label": "ab-g2-cap1024_2", "cpu_work_ms": 25.0, "hitches_gt_50ms": 90, "vram_peak_mb": 10500, "driver_errors": 0},
            {"label": "ab-g2-cap1024-2", "cpu_work_ms": 26.0, "hitches_gt_50ms": 90, "vram_peak_mb": 10500, "driver_errors": 0},
        ]
        res_bounded = grade_experiment(rows, "cap1024", "cap10242", "g2")
        self.assertEqual(res_bounded["treatment_arms"], 1)
        self.assertEqual(res_bounded["control_arms"], 2)
        res_exact = grade_experiment(rows, "ab-g2-cap1024", "ab-g2-cap1024-2", "g2", exact=True)
        self.assertTrue(res_exact["exact_labels"])
        self.assertEqual(res_exact["control_arms"], 1)
        self.assertEqual(res_exact["treatment_arms"], 1)
        self.assertEqual(res_exact["control_cpu_work_ms"], 30.0)
        self.assertEqual(res_exact["treatment_cpu_work_ms"], 26.0)
        self.assertEqual(res_exact["gate_result"], "PROMOTE")

    def test_pre_registered_rejects_capped_p50_worse_p95_or_hitches(self) -> None:
        base_rows = [
            {"label": "ctrl-a", "frame_p50_ms": 33.3, "frame_p95_ms": 35.0, "pct_over_34ms": 2.0, "cpu_work_ms": 32.0, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
            {"label": "ctrl-b", "frame_p50_ms": 33.3, "frame_p95_ms": 35.2, "pct_over_34ms": 2.1, "cpu_work_ms": 32.2, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
            {"label": "trt-a", "frame_p50_ms": 33.3, "frame_p95_ms": 34.8, "pct_over_34ms": 1.8, "cpu_work_ms": 30.5, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
            {"label": "trt-b", "frame_p50_ms": 33.3, "frame_p95_ms": 34.9, "pct_over_34ms": 1.9, "cpu_work_ms": 30.6, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
        ]
        ok = grade_experiment(base_rows, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(ok["gate_result"], "PROMOTE")
        self.assertEqual(ok["exit_code"], 0)

        bad_p95 = [dict(r) for r in base_rows]
        bad_p95[2]["frame_p95_ms"] = 39.0
        bad_p95[3]["frame_p95_ms"] = 39.2
        res_p95 = grade_experiment(bad_p95, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_p95["gate_result"], "REJECT")
        self.assertEqual(res_p95["exit_code"], 1)

        bad_h50 = [dict(r) for r in base_rows]
        bad_h50[2]["hitches_gt_50ms"] = 12
        bad_h50[3]["hitches_gt_50ms"] = 12
        res_h50 = grade_experiment(bad_h50, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_h50["gate_result"], "REJECT")
        self.assertEqual(res_h50["exit_code"], 1)

        bad_h100 = [dict(r) for r in base_rows]
        bad_h100[2]["hitch_count_100ms"] = 3
        bad_h100[3]["hitch_count_100ms"] = 3
        res_h100 = grade_experiment(bad_h100, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_h100["gate_result"], "REJECT")
        self.assertEqual(res_h100["exit_code"], 1)

    def test_zero_matched_rows_fails_loud(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout

        rows = [
            {"label": "ab-g2-cap1024", "cpu_work_ms": 30.0, "driver_errors": 0},
        ]
        res_empty = grade_experiment([], "ctrl", "trt", "g2", exact=True)
        self.assertEqual(res_empty["gate_result"], "REJECT")
        self.assertEqual(res_empty["exit_code"], 1)
        self.assertIn("missing arms", res_empty["reason"])

        with tempfile.TemporaryDirectory() as td:
            jp = pathlib.Path(td) / "exp.jsonl"
            jp.write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
            old_argv = sys.argv
            try:
                sys.argv = [
                    "grade_experiment.py", "--jsonl", str(jp),
                    "--control", "cap1024", "--treatment", "missing",
                    "--exact", "--pre-registered",
                ]
                out_buf, err_buf = io.StringIO(), io.StringIO()
                with redirect_stdout(out_buf), redirect_stderr(err_buf):
                    rc = main()
            finally:
                sys.argv = old_argv
            self.assertEqual(rc, 1)
            self.assertIn("missing arms", err_buf.getvalue())
            self.assertIn("GATE_RESULT: REJECT", out_buf.getvalue())

    def test_p03_pre_registered_hard_stop_void_and_legacy_compat(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout

        # (d) Legacy rows lacking P-03 fields grade identically with or without --pre-registered.
        legacy_rows = [
            {"label": "ctrl-1", "frame_p50_ms": 33.3, "frame_p95_ms": 35.0, "pct_over_34ms": 2.0, "cpu_work_ms": 32.0, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
            {"label": "ctrl-2", "frame_p50_ms": 33.3, "frame_p95_ms": 35.2, "pct_over_34ms": 2.1, "cpu_work_ms": 32.2, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
            {"label": "trt-1", "frame_p50_ms": 33.3, "frame_p95_ms": 34.8, "pct_over_34ms": 1.8, "cpu_work_ms": 30.0, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
            {"label": "trt-2", "frame_p50_ms": 33.3, "frame_p95_ms": 34.9, "pct_over_34ms": 1.9, "cpu_work_ms": 30.2, "hitches_gt_50ms": 10, "hitch_count_100ms": 1, "vram_peak_mb": 10400, "driver_errors": 0},
        ]
        res_legacy = grade_experiment(legacy_rows, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_legacy["gate_result"], "PROMOTE")
        self.assertEqual(res_legacy["exit_code"], 0)
        self.assertEqual(res_legacy["p03_warn_void_count"], 0)
        self.assertEqual(res_legacy["p03_hard_stop_count"], 0)

        # Default-OFF: without --pre-registered, P-03 flags are counted but do not reject/abort.
        flagged_rows = [dict(r) for r in legacy_rows]
        flagged_rows[2]["p03_warn_void"] = True
        flagged_rows[3]["p03_hard_stop"] = True
        res_default = grade_experiment(flagged_rows, "ctrl", "trt", "g2", pre_registered=False)
        self.assertEqual(res_default["gate_result"], "PROMOTE")
        self.assertEqual(res_default["exit_code"], 0)
        self.assertEqual(res_default["p03_warn_void_count"], 1)
        self.assertEqual(res_default["p03_hard_stop_count"], 1)

        # (c) Under --pre-registered, any p03_hard_stop -> ABORT_INFRA (exit 2).
        res_hard = grade_experiment(flagged_rows, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_hard["gate_result"], "ABORT_INFRA")
        self.assertEqual(res_hard["exit_code"], 2)
        self.assertEqual(res_hard["p03_hard_stop_count"], 1)

        # (e1) Partial VOID on treatment excludes voided arm from treatment medians,
        # leaves control medians unchanged, and yields VOID_DRIVER_WARN (exit 1).
        partial_void = [dict(r) for r in legacy_rows]
        partial_void[2]["cpu_work_ms"] = 20.0
        partial_void[2]["p03_warn_void"] = True
        res_void = grade_experiment(partial_void, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_void["gate_result"], "VOID_DRIVER_WARN")
        self.assertEqual(res_void["exit_code"], 1)
        self.assertEqual(res_void["control_cpu_work_ms"], 32.1)
        self.assertEqual(res_void["treatment_cpu_work_ms"], 30.2)
        self.assertEqual(res_void["p03_warn_void_count"], 1)
        self.assertEqual(len(res_void["voided_arms"]), 1)
        self.assertEqual(res_void["voided_arms"][0]["label"], "trt-1")

        # (e2) VOID of every arm on one side leaves the other side's medians unchanged
        # and yields INCONCLUSIVE (exit 2).
        all_trt_void = [dict(r) for r in legacy_rows]
        all_trt_void[2]["p03_warn_void"] = True
        all_trt_void[3]["p03_warn_void"] = True
        res_inc = grade_experiment(all_trt_void, "ctrl", "trt", "g2", pre_registered=True)
        self.assertEqual(res_inc["gate_result"], "INCONCLUSIVE")
        self.assertEqual(res_inc["exit_code"], 2)
        self.assertEqual(res_inc["control_cpu_work_ms"], 32.1)
        self.assertIsNone(res_inc["treatment_cpu_work_ms"])
        self.assertEqual(res_inc["p03_warn_void_count"], 2)

        # CLI stderr includes both P-03 counts on VOID_DRIVER_WARN.
        with tempfile.TemporaryDirectory() as td:
            jp = pathlib.Path(td) / "exp.jsonl"
            jp.write_text("\n".join(json.dumps(r) for r in partial_void) + "\n", encoding="utf-8")
            old_argv = sys.argv
            try:
                sys.argv = [
                    "grade_experiment.py", "--jsonl", str(jp),
                    "--control", "ctrl", "--treatment", "trt",
                    "--pre-registered",
                ]
                out_buf, err_buf = io.StringIO(), io.StringIO()
                with redirect_stdout(out_buf), redirect_stderr(err_buf):
                    rc = main()
            finally:
                sys.argv = old_argv
            self.assertEqual(rc, 1)
            self.assertIn("p03_warn_void_count=1", err_buf.getvalue())
            self.assertIn("p03_hard_stop_count=0", err_buf.getvalue())
            self.assertIn("GATE_RESULT: VOID_DRIVER_WARN", out_buf.getvalue())


def main() -> int:
    ap = argparse.ArgumentParser(description="Grade paired A/B experiments from experiments.jsonl.")
    ap.add_argument("--jsonl", type=pathlib.Path, default=pathlib.Path("bench/experiments.jsonl"))
    ap.add_argument("--control", help="Control label substring")
    ap.add_argument("--treatment", help="Treatment label substring")
    ap.add_argument("--gate", choices=["g2", "g1b"], default="g2")
    ap.add_argument("--vram-total-mb", type=float, default=12227.0)
    ap.add_argument("--reboot-sentinel", type=pathlib.Path, default=pathlib.Path("bench/REBOOT-REQUIRED"))
    ap.add_argument("--append-grade", type=pathlib.Path, help="Append JSON result to path")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--exact", action="store_true",
                    help="match --control/--treatment by full label equality instead of a bounded token")
    ap.add_argument("--pre-registered", action="store_true",
                    help="enforce the p95 / pct_over_34 / hitch conditions on top of the generic G2 gate")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(_SelfTest)
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1

    if not args.control or not args.treatment:
        ap.error("--control and --treatment are required unless --self-test is passed")

    rows = load_jsonl(args.jsonl)
    summary = grade_experiment(
        rows=rows,
        control_substr=args.control,
        treatment_substr=args.treatment,
        gate=args.gate,
        vram_total_mb=args.vram_total_mb,
        reboot_sentinel=args.reboot_sentinel,
        strict=args.strict,
        exact=args.exact,
        pre_registered=args.pre_registered,
    )
    if (
        summary.get("control_arms") == 0
        or summary.get("treatment_arms") == 0
        or summary.get("gate_result") in ("ABORT_INFRA", "VOID_DRIVER_WARN", "INCONCLUSIVE")
    ):
        print(
            f"grade_experiment.py: error: {summary['reason']} "
            f"(p03_warn_void_count={summary.get('p03_warn_void_count', 0)}, "
            f"p03_hard_stop_count={summary.get('p03_hard_stop_count', 0)})",
            file=sys.stderr,
        )
    print(json.dumps(summary, indent=2))
    print(f"GATE_RESULT: {summary['gate_result']}")

    if args.append_grade is not None:
        args.append_grade.parent.mkdir(parents=True, exist_ok=True)
        with args.append_grade.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(summary) + "\n")

    return int(summary["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
