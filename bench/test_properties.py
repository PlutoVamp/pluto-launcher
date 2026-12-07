#!/usr/bin/env python3
"""Property tests for the invariants the release tooling relies on.

The bugs fixed on 2026-12-02/03 each broke an invariant that was never written
down. This file writes them down and hunts for counterexamples with fixed seeds,
so a run is reproducible. No GPU, no game, no network; stdlib only.

    python3 bench/test_properties.py

Each test states the property in its docstring. A failure prints the seed and
the smallest input that broke it, so it can be replayed.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import os
import random
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED = int(os.environ.get("PROPERTY_SEED", "20261203"))  # PROPERTY_SEED=n replays another hunt
CASES = 300


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


soak = load("soak_under_test", ROOT / "soak.py")
r5 = load("r5_under_test", ROOT / "bench" / "r5.py")
profiles = load("profiles_under_test", ROOT / "profiles.py")
export = load("export_under_test", ROOT / "bench" / "evidence-export.py")
grade = load("grade_under_test", ROOT / "bench" / "grade_experiment.py")


class LabelMatching(unittest.TestCase):
    """A control label that prefixes a treatment must not fold into it.

    lessons.md: never use a control preset whose name is a prefix of the
    treatment's (`v082old` vs `v082old_wr`) without bounded token matching. The
    matcher treats letters, digits and underscore as token characters, so the
    underscore in the preset names is what keeps the two arms apart.
    """

    TOKEN = re.compile(r"[A-Za-z0-9_]")

    def test_matches_exactly_where_a_bounded_token_occurs(self):
        rng = random.Random(SEED + 9)
        separators = ["", "-", "_", ".", " ", "x", "1", "(", "/"]
        needles = ["v082old", "cap1024", "g2", "ab-1", "x", "R5"]
        for _ in range(500):
            needle = rng.choice(needles)
            left, right = rng.choice(separators), rng.choice(separators)
            label = f"{left}{needle}{right}"
            want = ((left == "" or not self.TOKEN.match(left[-1]))
                    and (right == "" or not self.TOKEN.match(right[0])))
            self.assertEqual(grade._label_matches(label, needle), want, repr(label))

    def test_a_control_does_not_match_a_longer_treatment_on_a_token_boundary(self):
        for tail in ("_wr", "_bar768", "_g1b", "2", "x", "_", "0"):
            self.assertFalse(
                grade._label_matches(f"ab-g2-v082old{tail}", "v082old"),
                f"v082old must not match ab-g2-v082old{tail}",
            )

    def test_the_hyphen_hazard_from_the_lesson_is_still_real(self):
        # The lesson's workaround is the underscore; the hazard itself is why
        # the rule exists. If this ever stops matching, the workaround is
        # obsolete -- not the invariant.
        self.assertTrue(grade._label_matches("ab-g2-v082old-bar768", "v082old"))


OLD_PREFIX = "VICT" + "ORY_"


class CrossToolContracts(unittest.TestCase):
    """A setting or key one tool emits must be one the next tool consumes.

    The 2026-12-03 bug: profiles.py emitted PLUTO_CARD_ROOM_FOR_TARGETS_MB and
    run.sh never mapped it, so the tier's main setting was silently ignored.
    The same shape exists between soak.py's memory block and the exporter.
    """

    def test_every_profile_env_key_reaches_the_runtime_unmapped(self):
        """A key emitted by profiles.py must reach the runtime unchanged.

        The 2026-12-03 bug was an alias layer that mapped only some names and
        silently dropped the rest. That layer is gone; every PLUTO_* variable
        is inherited by the runtime, so the contract is: public prefix, and no
        remapping that could drop a key.
        """
        cfg = json.loads((ROOT / "profiles.json").read_text())
        launcher = (ROOT / "run.sh").read_text() + (ROOT / "scripts" / "config.sh").read_text()
        self.assertNotIn("pluto_aliases", launcher, "an alias layer could drop a key")
        for profile in cfg["profiles"]:
            for key in profile["env"]:
                self.assertTrue(key.startswith("PLUTO_"), f"{key} must use the public prefix")
                self.assertNotIn(OLD_PREFIX, key, f"{key} still uses the old prefix")

    def test_summary_parsers_ignore_the_r7_lines(self):
        text = ("name: x\nrc: 0\nseconds: 1800\n"
                "driver: 620.70.06\ngpu: NVIDIA GeForce RTX 5070, 12227 MiB\nkernel: 7.3.4-1-cachyos\n"
                "no_room: 343/343 (100%)\nnamed_by_none_mb: 326 -> 2014\n")
        import tempfile as _tf
        with _tf.TemporaryDirectory() as d:
            path = Path(d) / "summary.txt"
            path.write_text(text)
            s = soak.parse_summary(path)
        self.assertEqual((s["name"], s["seconds"], s["named_end_mb"]), ("x", 1800, 2014))
        e = export.summary_fields(text)
        self.assertEqual((e["name"], e["seconds"], e["named_end_mb"]), ("x", 1800, 2014))

    def test_soak_memory_has_every_key_the_exporter_requires(self):
        src = (ROOT / "bench" / "evidence-export.py").read_text()
        required = []
        for line in src.splitlines():
            line = line.strip()
            if line.startswith('for k in ("warmup_s"'):
                required = [x.strip().strip(",").strip('"') for x in line.split("(")[1].split(")")[0].split(",")]
        self.assertTrue(required, "the exporter's required keys were not found")
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "g.log"
            log.write_text(
                "2026-12-02T18:00:00Z 326 MB of our use of 900 MB named by none of these\n"
                "2026-12-02T18:25:00Z 1800 MB of our use of 4000 MB named by none of these\n"
            )
            mem = soak.analyze_soak(log, None, None)["memory"]
        for key in required:
            self.assertIn(key, mem, f"soak.py memory block lacks {key}")


class CensusParse(unittest.TestCase):
    """Both scorers read the layer's own memory, never the pool it sits in."""

    def test_both_parsers_read_the_first_number(self):
        rng = random.Random(SEED)
        for _ in range(CASES):
            named = rng.randint(0, 99_999)
            pool = rng.randint(named, 200_000)
            colour = rng.choice(["", "\x1b[2m", "\x1b[32m", "\x1b[1;33m"])
            reset = "\x1b[0m" if colour else ""
            line = (
                f"{colour}2026-12-02T19:31:33.170550Z{reset}  INFO pluto_gpu::host: "
                f"the card's memory by kind: 288 MB host copies; "
                f"{named} MB of our use of {pool} MB named by none of these "
                f"(includes ReBAR upload staging/scratch on NVIDIA)"
            )
            points, _frames, _warn = soak.parse_game_log(self._write(line))
            parsed = r5.parse_census(line)
            self.assertEqual([p["named_mb"] for p in points], [named], line)
            self.assertEqual([v for _t, v in parsed], [float(named)], line)

    def _write(self, line: str) -> Path:
        fh = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        fh.write(line + "\n")
        fh.close()
        self.addCleanup(Path(fh.name).unlink)
        return Path(fh.name)


class ClockInvariance(unittest.TestCase):
    """Moving every timestamp by the same amount changes no metric.

    This is the invariant the t0 fix restored: the windows are anchored to the
    run's start, so the absolute epoch must not matter.
    """

    def test_r5_metrics_do_not_depend_on_the_epoch(self):
        rng = random.Random(SEED + 1)
        for _ in range(50):
            shift = rng.uniform(-10_000, 10_000)
            c, s = r5._series(named_mbps=rng.uniform(0.0, 0.12), rss_mbps=rng.uniform(0.0, 0.2))
            c2 = [(t + shift, v) for t, v in c]
            s2 = [(t + shift, r, w) for t, r, w in s]
            a, b = r5.score(c, s), r5.score(c2, s2)
            for key in ("b0_mb", "steady_named_mb", "tail_named_mbps", "steady_rss_mb", "tail_rss_mbps"):
                self.assertAlmostEqual(a["metrics"][key], b["metrics"][key], places=6, msg=(key, shift))
            self.assertEqual(a["pass"], b["pass"])

    def test_soak_metrics_do_not_depend_on_the_epoch(self):
        rng = random.Random(SEED + 2)
        for _ in range(20):
            shift = rng.choice([-1, 1]) * rng.randint(1, 86_400)
            a = soak.analyze_soak(self._log(0), self._dmon(), self._summary())
            b = soak.analyze_soak(self._log(shift), self._dmon(), self._summary())
            for key in ("baseline_mb", "steady_delta_mb", "tail_mbps", "verdict"):
                self.assertEqual(a["memory"][key], b["memory"][key], (key, shift))

    def _log(self, shift: int) -> Path:
        from datetime import datetime, timedelta, timezone
        base = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc) + timedelta(seconds=shift)
        lines = []
        for t in range(0, 1801, 5):
            stamp = (base + timedelta(seconds=t)).strftime("%Y-%m-%dT%H:%M:%SZ")
            lines.append(f"{stamp} {326 + max(0, t - 300) * 0.05:.1f} MB of our use of 900 MB named by none of these")
        fh = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        fh.write("\n".join(lines) + "\n")
        fh.close()
        self.addCleanup(Path(fh.name).unlink)
        return Path(fh.name)

    def _dmon(self) -> Path:
        fh = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        fh.write("# gpu fb\n# Idx MB\n 0 11553\n")
        fh.close()
        self.addCleanup(Path(fh.name).unlink)
        return Path(fh.name)

    def _summary(self) -> Path:
        fh = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        fh.write("name: prop\nrc: 0\nseconds: 1800\ndmon fb peak MB: 11553\n"
                 "kernel error lines: 0\nno_room: 343/343 (100%)\n"
                 "named_by_none_mb: 326 -> 1001\n")
        fh.close()
        self.addCleanup(Path(fh.name).unlink)
        return Path(fh.name)


class TierSelection(unittest.TestCase):
    """The tier is the highest floor the card meets; nothing else decides it."""

    def test_highest_floor_not_above_vram_wins(self):
        cfg = json.loads((ROOT / "profiles.json").read_text())
        floors = [(p["name"], p["min_vram_mb"]) for p in cfg["profiles"]]
        rng = random.Random(SEED + 3)
        for _ in range(CASES):
            vram = rng.randint(1, 32_768)
            got = profiles.detect_profile(cfg, vram_mb=vram, ram_gb=32)
            eligible = [p for p in floors if vram >= p[1]]
            want = max(eligible, key=lambda p: p[1])  # first listed on a tie
            self.assertEqual(got["name"], want[0], (vram, floors))

    def test_low_ram_never_changes_the_tier(self):
        cfg = json.loads((ROOT / "profiles.json").read_text())
        rng = random.Random(SEED + 4)
        for _ in range(CASES):
            vram = rng.randint(1, 32_768)
            high = profiles.detect_profile(cfg, vram_mb=vram, ram_gb=64)
            low = profiles.detect_profile(cfg, vram_mb=vram, ram_gb=rng.randint(1, 31))
            self.assertEqual(high["name"], low["name"], vram)
            self.assertIn(profiles.LOW_RAM_WARNING, low["warnings"])


class VerdictDerivation(unittest.TestCase):
    """Any fail -> FAIL; empty or any not_judged -> NOT JUDGED; else PASS."""

    def test_exhaustive_status_combinations(self):
        statuses = ("pass", "fail", "not_judged", "retired")
        for size in (0, 1, 2, 3):
            for combo in itertools.product(statuses, repeat=size):
                gates = [{"id": f"R{i}", "status": s} for i, s in enumerate(combo)]
                if "fail" in combo:
                    want = "FAIL"
                elif not combo or "not_judged" in combo:
                    want = "NOT JUDGED"
                else:
                    want = "PASS"
                self.assertEqual(export.derive_verdict(gates), want, combo)

    def test_a_bad_status_is_refused(self):
        doc = {
            "schema": "pluto.evidence/2",
            "release": {}, "verdict": "PASS",
            "gates": [{"id": "R0", "title": "t", "status": "splendid"}],
            "perf": {}, "runs": [], "memory": {}, "known_limits": [],
        }
        self.assertTrue(any("bad status" in b for b in export.check(doc)))


class MemoryGateMonotonicity(unittest.TestCase):
    """Breaking any single R5 bound makes the gate fail; nothing hides it."""

    def test_a_spike_fails_wherever_it_lands_after_warmup(self):
        rng = random.Random(SEED + 5)
        for _ in range(40):
            at = rng.randint(301, 1700)
            c, s = r5._series(named_mbps=0.01, rss_mbps=0.01)
            epoch = c[0][0]
            c = [(t, v + (600.0 if abs(t - epoch - at) < 2.5 else 0.0)) for t, v in c]
            self.assertFalse(r5.score(c, s)["pass"], at)

    def test_a_gap_fails_wherever_it_is(self):
        rng = random.Random(SEED + 6)
        for _ in range(40):
            start = rng.randint(60, 1500)
            c, s = r5._series(named_mbps=0.01, rss_mbps=0.01)
            epoch = c[0][0]
            c = [(t, v) for t, v in c if not start <= t - epoch <= start + 60]
            self.assertFalse(r5.score(c, s)["pass"], start)

    def test_any_leak_above_the_bound_fails(self):
        rng = random.Random(SEED + 7)
        for _ in range(40):
            rate = rng.uniform(0.101, 1.0)
            c, s = r5._series(named_mbps=rate, rss_mbps=0.01)
            self.assertFalse(r5.score(c, s)["pass"], rate)


class EvidenceDocument(unittest.TestCase):
    """A built document is always self-consistent, and a lying verdict is caught."""

    def test_build_then_check_is_clean(self):
        rng = random.Random(SEED + 8)
        statuses = ("pass", "fail", "not_judged", "retired")
        summary = {"name": "prop", "seconds": 1800, "rc": 0, "kernel_errors": 0,
                   "vram_peak_mb": 11553, "no_room": "343/343", "no_room_pct": 100.0,
                   "named_start_mb": 326, "named_end_mb": 1892}
        memory = {"warmup_s": 300, "steady_start_s": 300, "baseline_mb": 1829,
                  "points": [{"t_s": 0, "named_mb": 326}]}
        for _ in range(100):
            gates = [{"id": f"R{i}", "title": "t", "status": rng.choice(statuses)}
                     for i in range(rng.randint(0, 5))]
            doc = export.build(summary, None, gates, dict(memory), {"name": "r"}, [])
            self.assertEqual(export.check(doc), [], gates)
            doc["verdict"] = "PASS" if doc["verdict"] != "PASS" else "FAIL"
            self.assertTrue(export.check(doc), "a flipped verdict must be refused")


if __name__ == "__main__":
    unittest.main(verbosity=2)
