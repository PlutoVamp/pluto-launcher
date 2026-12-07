#!/usr/bin/env python3
"""Offline tests for bench/presets-measured.py.

Fixtures are built in a temporary directory: a stripped arm log, its console
log and a gpu-sampler CSV. No real log, GPU, game or repo file is touched,
and the results file always lands in the temporary directory.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("presets-measured.py")
LABEL = "ab-preset-fixture"
# Six reports before the measured window (report.py skips six) and four in it;
# their median is 43.0 ms, so 1000 / 43.0 is the frame rate a consumer shows.
MEDIANS = [60.0] * 6 + [40.0, 42.0, 44.0, 46.0]


def write_arm(td: str, *, faults: int = 0) -> dict[str, Path]:
    """One arm's three harness files under `td`."""
    root = Path(td)
    log = root / f"bench-{LABEL}.log.txt"
    lines = ["2026-12-05T11:59:30.000000Z  INFO game start"]
    for i, ms in enumerate(MEDIANS):
        stamp = f"2026-12-05T12:00:{i * 5:02d}.000000Z"
        lines.append(
            f"{stamp}  INFO 23.5 fps, {ms:.1f} ms/frame "
            "(20.0 preparing: copies 6.0 ms 18 MB, textures 4.0 ms 12 MB; "
            "2.0 on the GPU; 9.0 copying back 22 MB), 5000 draws/frame "
            "(0 being made), dropped 0 without, 0 waiting, 0 passed over")
    if faults:
        lines.append("2026-12-05T12:00:47.000000Z ERROR host GPU device removed")
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    console = root / f"bench-ab-{LABEL}-console.log"
    console.write_text(
        f"bench.sh: {LABEL} boot_launch_index=3\n"
        "== memory\n"
        "  card memory           900 MB before -> 1019 of 12227 MB at most (8 %)\n"
        f"  driver errors         {faults}\n", encoding="utf-8")

    # 20 one-second rows inside the frame-report window (12:00:00-12:00:19),
    # plus rows before and after that must not reach the p95.
    vram = root / f"vram-{LABEL}.csv"
    rows = ["utc,fb_mb,power_w",
            "2026-12-05T11:59:59Z,99999,0"]
    for i in range(20):
        rows.append(f"2026-12-05T12:00:{i:02d}Z,{1000 + i},0")
    rows.append("2026-12-05T12:01:00Z,99999,0")
    vram.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return {"log": log, "console": console, "vram": vram}


def arm_args(files: dict[str, Path], *, res: str, upscaler: str,
             out: Path, vram: Path | None = None,
             label: str = LABEL) -> list[str]:
    return ["--res", res, "--upscaler", upscaler, "--label", label,
            "--log", str(files["log"]),
            "--console-log", str(files["console"]),
            "--vram-csv", str(vram or files["vram"]),
            "--out", str(out)]


class PresetsMeasuredTest(unittest.TestCase):
    def run_script(self, td: str, args: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=td,
                              text=True, capture_output=True, check=False)

    def test_clean_arm_gives_the_exact_row(self):
        with tempfile.TemporaryDirectory() as td:
            files = write_arm(td)
            out = Path(td) / "presets-measured.json"
            run = self.run_script(td, arm_args(files, res="720-1080",
                                               upscaler="title", out=out))
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(out.read_text()), {
                "720-1080/title": {
                    "median_ms": 43.0,
                    "vram_p95_mb": 1019.0,
                    "faults": 0,
                    "label": LABEL,
                    "ts_utc": "2026-12-05T11:59:30Z",
                },
            })

    def test_arm_with_a_fault_reports_faults(self):
        with tempfile.TemporaryDirectory() as td:
            files = write_arm(td, faults=2)
            out = Path(td) / "presets-measured.json"
            run = self.run_script(td, arm_args(files, res="720-1080",
                                               upscaler="title", out=out))
            self.assertEqual(run.returncode, 0, run.stderr)
            row = json.loads(out.read_text())["720-1080/title"]
            self.assertGreater(row["faults"], 0, row)

    def test_missing_vram_sample_exits_2_and_leaves_the_file(self):
        with tempfile.TemporaryDirectory() as td:
            files = write_arm(td)
            out = Path(td) / "presets-measured.json"
            kept = {"1440/title": {"median_ms": 41.0, "vram_p95_mb": 9000.0,
                                   "faults": 0, "label": "earlier",
                                   "ts_utc": "2026-12-05T10:00:00Z"}}
            out.write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
            before = out.read_bytes()
            # Only three rows fall inside the arm's window: not a p95.
            thin = Path(td) / "thin.csv"
            thin.write_text("utc,fb_mb\n"
                            "2026-12-05T12:00:00Z,1000\n"
                            "2026-12-05T12:00:01Z,1001\n"
                            "2026-12-05T12:00:02Z,1002\n", encoding="utf-8")
            run = self.run_script(td, arm_args(files, res="720-1080",
                                               upscaler="title", out=out,
                                               vram=thin))
            self.assertEqual(run.returncode, 2, run.stdout)
            self.assertIn("p95", run.stderr)
            self.assertEqual(out.read_bytes(), before)

    def test_second_preset_keeps_the_first_row(self):
        with tempfile.TemporaryDirectory() as td:
            files = write_arm(td)
            out = Path(td) / "presets-measured.json"
            first = self.run_script(td, arm_args(files, res="720-1080",
                                                 upscaler="title", out=out))
            self.assertEqual(first.returncode, 0, first.stderr)
            second = self.run_script(td, arm_args(files, res="1440",
                                                  upscaler="title", out=out))
            self.assertEqual(second.returncode, 0, second.stderr)
            data = json.loads(out.read_text())
            self.assertEqual(sorted(data), ["1440/title", "720-1080/title"])
            self.assertEqual(data["720-1080/title"], {
                "median_ms": 43.0,
                "vram_p95_mb": 1019.0,
                "faults": 0,
                "label": LABEL,
                "ts_utc": "2026-12-05T11:59:30Z",
            })

    def test_trials_file_keys_rows_by_round_label(self):
        with tempfile.TemporaryDirectory() as td:
            files = write_arm(td)
            out = Path(td) / "presets-trials.json"
            control = self.run_script(td, arm_args(files, res="720-1080",
                                                  upscaler="dlss-quality",
                                                  out=out, label="fg-control"))
            self.assertEqual(control.returncode, 0, control.stderr)
            treatment = self.run_script(td, arm_args(files, res="720-1080",
                                                    upscaler="dlss-quality",
                                                    out=out, label="fg-treatment"))
            self.assertEqual(treatment.returncode, 0, treatment.stderr)
            data = json.loads(out.read_text())
            # The label is part of a trials key, so the treatment round does
            # not overwrite the control round of the same preset.
            self.assertEqual(sorted(data),
                             ["720-1080/dlss-quality:fg-control",
                              "720-1080/dlss-quality:fg-treatment"])
            # The release-table key stays bare when the file is not the
            # trials file.
            rel = Path(td) / "presets-measured.json"
            bare = self.run_script(td, arm_args(files, res="720-1080",
                                               upscaler="dlss-quality",
                                               out=rel, label="fg-control"))
            self.assertEqual(bare.returncode, 0, bare.stderr)
            self.assertEqual(sorted(json.loads(rel.read_text())),
                             ["720-1080/dlss-quality"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
