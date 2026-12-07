#!/usr/bin/env python3
"""Offline tests for scripts/triage.py.

Synthetic log lines only: no game log, save, shader or other game material is
read or copied here. Each signature is fed a snippet written in the shape its
source describes; the docs table is checked against `--doc`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TRIAGE = ROOT / "scripts" / "triage.py"
DOC = ROOT / "docs" / "troubleshooting.md"

# One synthetic failure per signature. Settings-only signatures get a failed
# exit line too, because they must not fire on a healthy report.
CASES = {
    "out-of-card-memory":
        "2026-12-06T10:00:01+0000 host kernel: NVRM: GPU0 0000:01:00: GPUSYS: NV_ERR_NO_MEMORY",
    "xid-13":
        "2026-12-06T10:00:01+0000 host kernel: NVRM: Xid (PCI:0000:01:00): 13, pid=4100, name=title",
    "xid-31":
        "2026-12-06T10:00:01+0000 host kernel: NVRM: Xid (PCI:0000:01:00): 31, pid=4100, FAULT_PDE",
    "xid-32":
        "2026-12-06T10:00:01+0000 host kernel: NVRM: Xid (PCI:0000:01:00): 32, pid=4100, intr0 00040000",
    "xid-109":
        "2026-12-06T10:00:01+0000 host kernel: NVRM: Xid (PCI:0000:01:00): 109, pid=4100, CTX SWITCH TIMEOUT",
    "xid-other":
        "2026-12-06T10:00:01+0000 host kernel: NVRM: Xid (PCI:0000:01:00): 119, pid=4100",
    "device-removed":
        "host GPU device removed after 1 submissions sent ahead (PLUTO_RELAY=1)",
    "oom-kill":
        "2026-12-06T10:00:01+0000 host kernel: Out of memory: Killed process 4100 (title)",
    "mangohud-overlay":
        "launch: MANGOHUD=1 mANGOHUD_CONFIG=hud_compact",
    "divide-by-zero-at-load":
        "runtime: unhandled exception 0xc0000094 at title-image.dll+0x1234",
    "missing-d3dcompiler":
        "base.sh: NVIDIA needs Microsoft's d3dcompiler_47.dll, not found at {home}/.local/share/pluto/d3dcompiler_47.dll",
    "missing-streamline":
        "run.sh: DLSS needs NVIDIA's Streamline files: run ./setup.sh (or scripts/streamline.sh)",
    "missing-vkd3d":
        "run.sh: vkd3d-proton master is missing (no network?): pipelines may stop being made",
    "upscaler-crash-mode":
        "presets: PLUTO_UPSCALER=fsr-balanced: the title crashes at load in this mode (I-0045)",
    "fsr-resolution":
        "presets: PLUTO_UPSCALER=fsr-quality at PLUTO_RES=4k: the title's FSR path crashes at load at this size (I-0049)",
    "no-display":
        "run.sh: not starting: DISPLAY is not set; there is no graphical session.",
    "no-nvidia-card":
        "run.sh: no NVIDIA card found; Pluto Launcher is made for one.",
    "game-running":
        "run.sh: a warm or the game is already running: 123",
    "game-not-found":
        "play.sh: Where is the game? Run ./setup.sh,",
    "save-busy":
        "saves.sh: the game is running; quit it first (it writes its saves when it closes)",
    "feature-needs-nvidia-build":
        "run.sh: PLUTO_QUALITY is for the pluto-nvidia builds",
    "rt-needs-10gb":
        "run.sh: PLUTO_RT=1 needs a card of 10 GB or more (this one reports 8192 MB)",
}

SETTINGS_CASES = {
    "fsr-resolution": "PLUTO_UPSCALER=fsr-quality\nPLUTO_RES=4k\ngame exited rc=5\n",
    "upscaler-crash-mode": "PLUTO_UPSCALER=fsr-balanced\ngame exited rc=5\n",
}


class TriageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.home = self.dir / "home"
        self.home.mkdir()
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.home)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_triage(self, *args: str, text: str | None = None):
        return subprocess.run(
            [sys.executable, "-I", str(TRIAGE), *args],
            input=text, text=True, capture_output=True, env=self.env,
        )

    def write(self, name: str, text: str) -> str:
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def json_findings(self, text: str) -> tuple[int, dict]:
        path = self.write("case.log", text)
        proc = self.run_triage("--json", path)
        return proc.returncode, json.loads(proc.stdout)

    def test_every_signature_fires(self) -> None:
        for sid, snippet in CASES.items():
            with self.subTest(sid=sid):
                rc, doc = self.json_findings(snippet.format(home=self.home))
                ids = [f["id"] for f in doc["findings"]]
                self.assertEqual(rc, 1, doc)
                self.assertIn(sid, ids, ids)

    def test_settings_signatures_need_a_failure(self) -> None:
        for sid, text in SETTINGS_CASES.items():
            with self.subTest(sid=sid):
                rc, doc = self.json_findings(text)
                self.assertEqual(rc, 1, doc)
                self.assertIn(sid, [f["id"] for f in doc["findings"]])
                rc, doc = self.json_findings(text.replace("game exited rc=5\n", ""))
                self.assertEqual(rc, 0, doc)
                self.assertNotIn(sid, [f["id"] for f in doc["findings"]])

    def test_known_xid_does_not_fire_xid_other(self) -> None:
        rc, doc = self.json_findings(CASES["xid-13"])
        self.assertEqual(rc, 1)
        self.assertEqual([f["id"] for f in doc["findings"]], ["xid-13"])

    def test_duplicate_fault_lines_give_one_finding(self) -> None:
        text = (CASES["out-of-card-memory"] + "\n" + CASES["out-of-card-memory"] + "\n")
        rc, doc = self.json_findings(text)
        self.assertEqual(rc, 1)
        self.assertEqual([f["id"] for f in doc["findings"]], ["out-of-card-memory"])

    def test_home_is_scrubbed_in_evidence(self) -> None:
        text = CASES["missing-d3dcompiler"].format(home=self.home)
        proc = self.run_triage(self.write("dll.log", text))
        self.assertEqual(proc.returncode, 1)
        self.assertNotIn(str(self.home), proc.stdout)
        self.assertIn("~/.local/share/pluto", proc.stdout)

    def test_mangohud_missing_message_is_not_evidence(self) -> None:
        # "the overlay needs MangoHud" means it was not loaded: not a fault.
        proc = self.run_triage(self.write(
            "hud.log", "play.sh: the overlay needs MangoHud: sudo pacman -S mangohud\n"))
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertNotIn("mangohud-overlay", proc.stdout)

    def test_unknown_input_gets_fallback(self) -> None:
        proc = self.run_triage(self.write("odd.log", "ERROR something unexpected happened\n"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("no known signature", proc.stdout)
        self.assertIn("Last relevant error lines", proc.stdout)
        self.assertIn("ERROR something unexpected happened", proc.stdout)

    def test_clean_input_exits_zero(self) -> None:
        proc = self.run_triage(self.write(
            "clean.log",
            "2026-12-06T10:00:00Z INFO pluto_gpu::frame_times: frame times: 30 frames, median 40.0 ms, p95 45.0\n"))
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("nothing found", proc.stdout)

    def test_routine_warnings_are_clean(self) -> None:
        # A healthy run carries runtime WARN lines and Wine/DXVK info/warn
        # lines that say "refused", "failed" or "missing"; none is a failure.
        proc = self.run_triage(self.write("healthy.log", "\n".join([
            "2026-12-06T10:00:00Z  WARN pluto_gpu::pipeline: shader does not translate; its pipelines' draws are dropped error=converter failed",
            "2026-12-06T10:00:00Z  WARN pluto_hle::modules::kernel: a host DLL outside the host policy: refused dll=\"x.dll\"",
            "2026-12-06T10:00:00Z  INFO pluto_gpu::shadow: buffer views refused and read zeros: 1.2 per frame",
            "warn:  OpenVR: Failed to initialize OpenVR",
            "info:  OpenVR: could not open registry key, status 2",
            "  bound          x.dll: 7 hle, 79 host, 0 title, 0 missing",
        ]) + "\n"))
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("nothing found", proc.stdout)

    def test_unreadable_input_exits_two(self) -> None:
        proc = self.run_triage("--report", str(self.dir / "missing.txt"))
        self.assertEqual(proc.returncode, 2, proc.stdout)
        self.assertIn("cannot read", proc.stderr)

    def test_stdin_and_journal_inputs(self) -> None:
        proc = self.run_triage("-", text=CASES["xid-13"] + "\n")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("xid-13", proc.stdout)
        journal = self.write("kernel.txt", CASES["xid-32"] + "\n")
        proc = self.run_triage("--journal", journal)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("xid-32", proc.stdout)
        self.assertIn("journal:1", proc.stdout)

    def test_report_input(self) -> None:
        report = self.write(
            "report.txt",
            "Pluto Launcher report\n== Last session (play.log)\ndevice lost lines      0\n"
            "== Driver faults since this boot\n" + CASES["xid-109"] + "\n")
        proc = self.run_triage("--report", report)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("xid-109", proc.stdout)
        self.assertIn("report:5", proc.stdout)

    def test_json_shape(self) -> None:
        rc, doc = self.json_findings(CASES["xid-13"])
        self.assertEqual(rc, 1)
        self.assertEqual(doc["schema"], "pluto.triage/1")
        self.assertEqual(doc["status"], "findings")
        self.assertFalse(doc["unknown"])
        finding = doc["findings"][0]
        for key in ("id", "symptom", "cause", "evidence", "fix", "source", "doc"):
            self.assertIn(key, finding)
        self.assertEqual(finding["id"], "xid-13")
        self.assertEqual(finding["evidence"]["source"], "log")
        self.assertTrue(finding["doc"].endswith("#xid-13"))
        self.assertIn("error_lines", doc)

    def test_doc_matches_troubleshooting(self) -> None:
        proc = self.run_triage("--doc")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, DOC.read_text(encoding="utf-8"))
        for sid in CASES:
            self.assertIn(f'id="{sid}"', proc.stdout)

    def test_empty_file_is_clean(self) -> None:
        proc = self.run_triage(self.write("empty.log", ""))
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("nothing found", proc.stdout)


if __name__ == "__main__":
    unittest.main()
