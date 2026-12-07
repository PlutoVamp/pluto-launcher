"""Offline unit tests for bench/arm_compare.py.

Run from repo root:
    python3 -m unittest bench.test_arm_compare

When real repo artifacts ``bench/bench-bundle-release2.{log,log.txt}`` or
``bench/bench-i0080-1.{log,log.txt}`` exist on disk, the acceptance tests
validate directly against them; otherwise they validate against exact-format
fixtures derived from host.rs, bench.sh, report.py, and EVIDENCE.md.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from bench import arm_compare as ac

REPO_BENCH = Path(__file__).resolve().parent


def _bundle_release2_fixture() -> tuple[list[str], list[str]]:
    console = [
        "run.sh: Pluto build: NVIDIA",
        "pluto_launch_manifest build=pluto-nvidia backend=pluto-nvidia boot_id=a550c0eb driver=620.85.02 kernel=7.3.6-3-cachyos prepared_sha256=00cf8fca1234567890abcdef1234567890abcdef1234567890abcdef12345678 commit=d94273d",
        "bench.sh: save fingerprint c365664ce8ed986c (15 files)",
        "bench.sh: bundle-release2 boot_launch_index=2",
        "== bundle-release2: world at 42s",
        "== performance (14 frame reports over 66 s)",
        "  fps                   25.9 median, 21.6 low (p10), 21.6 worst 5 s",
        "  ms/frame              38.5   30 fps = 33.3",
        "  preparing (CPU)       26.1 ms",
        "    copies              14.3 ms, 40 MB",
        "    textures            1.6 ms, 24 MB",
        "  on the GPU            1.1 ms",
        "  copying back          6.8 ms, 11 MB",
        "  card queue busy       89 % of the time something of ours queued   submitting thread waited 1.5 ms/frame for the card",
        "== memory",
        "  card memory           1332 MB before -> 11006 of 12227 MB at most (90 %)",
        "  RAM free              19353 MB before -> 2592 MB at least; swap in use 17959 MB at most",
        "  driver errors         0",
    ]
    runtime: list[str] = []
    # 113 1-second intervals covering pre-skip + 66 s measured window (with ANSI codes)
    # 20 world reports (6 skipped + 14 measured over 66 s)
    for sec in range(113):
        mm, ss = divmod(sec, 60)
        ts = f"2026-12-07T00:{22 + mm:02d}:{ss:02d}.100000Z"
        # Asking values centered in 7-8 ms band (median 7.5 ms)
        asking = 6.2 + (sec % 27) * 0.1
        runtime.append(
            f"\x1b[2m{ts}\x1b[0m  \x1b[32mINFO\x1b[0m pluto_gpu::host: "
            f"texture refreshes per frame, all threads: {asking + 4.3:.1f} ms, "
            f"of them 0.0 ms waiting for a texture another thread is refreshing, "
            f"{asking:.1f} ms asking the write watch and the guards, "
            f"0.0 ms waiting for title memory to hold still (the runtime remapping it); "
            f"the rest is reading, hashing and detiling"
        )
        runtime.append(
            f"{ts}  INFO pluto_gpu::frame_times: "
            f"frame times: 26 frames, median 38.1 ms, p95 46.2, p99 54.0, longest 61.2; 2 over 50 ms, 0 over 100 ms"
        )
        runtime.append(
            f"{ts}  INFO pluto_gpu::host: "
            f"preparing per frame, the submitting thread: 26.1 ms in its submissions: "
            f"2.4 asking the write watch (0.3 of them finding what to ask), "
            f"0.8 putting the title's bytes under flights' writes, 15.9 in the lists' steps"
        )
        runtime.append(
            f"{ts}  INFO pluto_gpu::host: "
            f"our passes over copies in the card's memory per frame: "
            f"60 hash passes over 64 pieces after ranges were sent up "
            f"(PLUTO_CARD_REHASH_RUNS=1 joins them: now on), 165 compare passes; "
            f"47826.1 MB declared written in write-combined memory left on the card (PLUTO_WC_NO_BACK); "
            f"CPU sides in memory of our own: 829 MB alive (PLUTO_CARD_CPU_HEAP)"
        )
        runtime.append(
            f"{ts}  INFO pluto_gpu::host: "
            f"the card's clock per frame: nothing of ours queued 4.2 ms "
            f"(the card about 89% busy by this count), 1.0 ms of that while the submitting thread was working, "
            f"the rest while the title had not submitted; "
            f"the submitting thread stood waiting for the card 1.5 ms"
        )
    # 20 5-second world reports: 6 skipped (sec 17..42) + 14 measured (sec 47..113, span = 66 s)
    report_secs = [17, 22, 27, 32, 37, 42] + [47 + int(round(i * 66 / 13)) for i in range(14)]
    for sec in report_secs:
        mm, ss = divmod(sec, 60)
        ts = f"2026-12-07T00:{22 + mm:02d}:{ss:02d}.200000Z"
        runtime.append(
            f"\x1b[2m{ts}\x1b[0m  \x1b[32mINFO\x1b[0m pluto_gpu::host: "
            f"25.9 fps, 38.5 ms/frame (26.1 preparing: copies 14.3 ms 40.0 MB, "
            f"textures 1.6 ms 24.0 MB; 1.1 on the GPU; 6.8 copying back 11.0 MB: "
            f"card copy-back 6.5 ms, hand copy-back 0.3 ms, card fetch wait 1.2 ms), "
            f"7420 draws/frame, dropped 1757 without a host pipeline (0 being made)"
        )
    runtime.sort()
    return console, runtime


def _i0080_1_fixture() -> tuple[list[str], list[str]]:
    console = [
        "pluto_launch_manifest build=pluto-nvidia boot_id=a550c0eb driver=620.85.02 kernel=7.3.6-3-cachyos prepared_sha256=00cf8fca1234567890abcdef1234567890abcdef1234567890abcdef12345678 commit=d94273d",
        "bench.sh: i0080-1 boot_launch_index=3",
        "== i0080-1: world at 0s",
        "!! i0080-1 is VOID: no frame report in bench/bench-i0080-1.log.txt (the title never rendered)",
        "== memory",
        "  card memory           1360 MB before -> 10918 of 12227 MB at most (89 %)",
        "  RAM free              19159 MB before -> 2751 MB at least; swap in use 20368 MB at most",
        "  driver errors         4",
        "Kernel line: 2026-12-07T00:18:22-0800 kernel: NVRM: GPU at PCI:0000:01:00: _memdescAllocInternal: NV_ERR_NO_MEMORY (0x00000051) @ mem_desc.c:1196 via system_mem.c:555",
        "bench.sh: !! FAULT: 4 driver/kernel fault line(s) during 'i0080-1'; this arm is not a row",
    ]
    runtime = [
        "\x1b[2m2026-12-07T00:18:10.000000Z\x1b[0m  INFO pluto_gpu::host: host D3D12 device ready",
        "\x1b[2m2026-12-07T00:18:22.500000Z\x1b[0m  WARN pluto_gpu::host: no upload buffer",
    ]
    return console, runtime


class TestArmCompare(unittest.TestCase):
    def test_1_bundle_release2_acceptance(self) -> None:
        real_con = REPO_BENCH / "bench-bundle-release2.log"
        real_rt = REPO_BENCH / "bench-bundle-release2.log.txt"
        report = REPO_BENCH / "fixtures" / "arm-report-bundle-release2.txt"
        if real_con.is_file() and real_rt.is_file() and report.is_file():
            con = ac.read_clean_lines(report) + ac.read_clean_lines(real_con)
            rt = ac.read_clean_lines(real_rt)
        else:
            con, rt = _bundle_release2_fixture()

        rec = ac.analyse_arm("bundle-release2", "clear", con, rt)
        self.assertEqual(rec["verdict"], "CLEAN")
        self.assertEqual(rec["frames"]["fps_median"], 25.9)
        self.assertEqual(rec["frames"]["ms_frame_median"], 38.5)
        self.assertEqual(rec["breakdown"]["preparing_ms"], 26.1)
        self.assertEqual(rec["breakdown"]["copies_ms"], 14.3)
        self.assertEqual(round(rec["breakdown"]["copies_mb"]), 40)
        self.assertEqual(rec["breakdown"]["textures_ms"], 1.6)
        self.assertEqual(round(rec["breakdown"]["textures_mb"]), 24)
        self.assertEqual(rec["breakdown"]["gpu_ms"], 1.1)
        self.assertEqual(rec["breakdown"]["copy_back_ms"], 6.8)
        self.assertEqual(round(rec["breakdown"]["copy_back_mb"]), 11)
        self.assertEqual(rec["breakdown"]["card_queue_wait_ms"], 1.5)

        rw = rec["counters"]["refresh_waits_asking_ms"]
        self.assertEqual(rw["intervals"], 113)
        self.assertIsNotNone(rw["median"])
        self.assertTrue(7.0 <= rw["median"] <= 8.0, f"expected 7-8 ms, got {rw['median']}")
        self.assertIsNotNone(rw["p95"])

    def test_2_i0080_1_fault_void(self) -> None:
        real_con = REPO_BENCH / "bench-i0080-1.log"
        real_rt = REPO_BENCH / "bench-i0080-1.log.txt"
        report = REPO_BENCH / "fixtures" / "arm-report-i0080-1.txt"
        if (real_con.is_file() or real_rt.is_file()) and report.is_file():
            con = ac.read_clean_lines(report) + ac.read_clean_lines(real_con if real_con.is_file() else None)
            rt = ac.read_clean_lines(real_rt if real_rt.is_file() else None)
        else:
            con, rt = _i0080_1_fixture()

        rec = ac.analyse_arm("i0080-1", "clear", con, rt)
        self.assertIn(rec["verdict"], ("FAULT", "VOID"))
        self.assertEqual(rec["verdict"], "FAULT")
        self.assertEqual(rec["memory"]["card_peak_mb"], 10965)
        self.assertEqual(rec["memory"]["card_total_mb"], 12227)
        self.assertEqual(rec["memory"]["driver_errors"], 4)
        self.assertTrue(
            any("NV_ERR_NO_MEMORY" in line for line in rec["memory"]["kernel_fault_lines"]),
            f"expected kernel fault line, got {rec['memory']['kernel_fault_lines']!r}",
        )
        # Also confirm VOID is captured in verdict_reasons
        self.assertTrue(
            any("FAULT" in r or "fault line" in r for r in rec["verdict_reasons"]),
            f"expected FAULT reason, got {rec['verdict_reasons']!r}",
        )

    def test_3_missing_fields_are_null_never_zero(self) -> None:
        rec = ac.analyse_arm("empty-arm", "rain", [], [])
        self.assertEqual(rec["verdict"], "VOID")
        for key in (
            "boot_id",
            "nvidia_driver",
            "kernel",
            "build",
            "prepared_sha",
            "launcher_commit",
            "start_utc",
            "end_utc",
        ):
            self.assertIsNone(rec["conditions"][key], f"conditions.{key} must be None")
        for key, val in rec["frames"].items():
            self.assertIsNone(val, f"frames.{key} must be None")
        for key, val in rec["breakdown"].items():
            self.assertIsNone(val, f"breakdown.{key} must be None")
        for cname, cobj in rec["counters"].items():
            for sub, val in cobj.items():
                self.assertIsNone(val, f"counters.{cname}.{sub} must be None")
        for key in (
            "card_before_mb",
            "card_peak_mb",
            "card_total_mb",
            "ram_free_min_mb",
            "swap_peak_mb",
            "driver_errors",
        ):
            self.assertIsNone(rec["memory"][key], f"memory.{key} must be None")

    def test_4_compare_refuses_mismatch_and_force_prints_not_comparable(self) -> None:
        con, rt = _bundle_release2_fixture()
        arm_a = ac.analyse_arm("arm-a", "clear", con, rt)
        arm_b = ac.analyse_arm("arm-b", "clear", con, rt)
        # Clean comparable pair succeeds
        rc, text = ac.format_comparison(arm_a, arm_b, metric="late_median")
        self.assertEqual(rc, 0)
        self.assertIn("8.8-9.8 ms", text)
        self.assertNotIn("NOT COMPARABLE", text)

        # Different boot_id refuses; --force prints NOT COMPARABLE
        arm_diff_boot = json.loads(json.dumps(arm_b))
        arm_diff_boot["conditions"]["boot_id"] = "deadbeef"
        rc_refuse, msg = ac.format_comparison(arm_a, arm_diff_boot)
        self.assertNotEqual(rc_refuse, 0)
        self.assertIn("boot_id", msg)

        rc_force, text_force = ac.format_comparison(arm_a, arm_diff_boot, force=True)
        self.assertEqual(rc_force, 0)
        self.assertTrue(text_force.startswith("NOT COMPARABLE"))
        self.assertIn("boot_id", text_force)

        # Different weather refuses; --force prints NOT COMPARABLE
        arm_rain = ac.analyse_arm("arm-rain", "rain", con, rt)
        rc_w, msg_w = ac.format_comparison(arm_a, arm_rain)
        self.assertNotEqual(rc_w, 0)
        self.assertIn("weather", msg_w)

        rc_wf, text_wf = ac.format_comparison(arm_a, arm_rain, force=True)
        self.assertEqual(rc_wf, 0)
        self.assertTrue(text_wf.startswith("NOT COMPARABLE"))

        # FAULT/VOID arm is NEVER a row, even with --force
        con_f, rt_f = _i0080_1_fixture()
        arm_fault = ac.analyse_arm("i0080-1", "clear", con_f, rt_f)
        rc_f, msg_f = ac.format_comparison(arm_a, arm_fault, force=True)
        self.assertNotEqual(rc_f, 0)
        self.assertIn("never a row", msg_f)

    def test_5_cli_requires_weather_and_supports_jsonl_and_compare(self) -> None:
        con, rt = _bundle_release2_fixture()
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            log_p = d / "bench-sample.log"
            txt_p = d / "bench-sample.log.txt"
            jsonl_p = d / "arms.jsonl"
            log_p.write_text("\n".join(con) + "\n", encoding="utf-8")
            txt_p.write_text("\n".join(rt) + "\n", encoding="utf-8")

            # Missing --weather is an error (no default)
            err = io.StringIO()
            with redirect_stderr(err):
                rc = ac.main([str(log_p)])
            self.assertNotEqual(rc, 0)
            self.assertIn("--weather", err.getvalue())

            # Valid analyse + --jsonl
            out = io.StringIO()
            with redirect_stdout(out):
                rc = ac.main([str(log_p), "--weather", "clear", "--jsonl", str(jsonl_p)])
            self.assertEqual(rc, 0)
            obj = json.loads(out.getvalue())
            self.assertEqual(obj["conditions"]["weather"], "clear")
            self.assertEqual(obj["frames"]["fps_median"], 25.9)
            lines = jsonl_p.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            self.assertEqual(json.loads(lines[0])["frames"]["ms_frame_median"], 38.5)

            # CLI compare mode on two JSON files
            a_json = d / "A.json"
            b_json = d / "B.json"
            a_json.write_text(json.dumps(obj), encoding="utf-8")
            obj_b = json.loads(json.dumps(obj))
            obj_b["conditions"]["arm_name"] = "sample-b"
            obj_b["frames"]["late_median"] = 27.5
            b_json.write_text(json.dumps(obj_b), encoding="utf-8")

            cmp_out = io.StringIO()
            with redirect_stdout(cmp_out):
                rc = ac.main([str(a_json), str(b_json), "--metric", "late_median"])
            self.assertEqual(rc, 0)
            self.assertIn("ABOVE noise floor", cmp_out.getvalue())
            self.assertIn("-11.00 ms", cmp_out.getvalue())


if __name__ == "__main__":
    unittest.main()
