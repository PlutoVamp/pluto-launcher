"""Offline tests for the GUI prototype. No GTK import, no game, no GPU."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GUI.parent))

from gui import builds, commands, config_table, evidence_reader, first_run, play_state, quality, warm_parser  # noqa: E402

# The UI must not carry the upstream name; assembled so this guard does not
# itself put the literal in the tree.
OLD_NAME = "vic" + "tory"


class GateTests(unittest.TestCase):
    def test_no_gpu_lock_blocks_game_and_evidence(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / ".agent-lock").write_text("NONE (no-GPU window)")
            g = commands.Gate.read(root)
            self.assertTrue(g.no_gpu)
            self.assertFalse(g.allows("play"))
            self.assertFalse(g.allows("warm"))
            self.assertFalse(g.allows("fullscreen"))
            self.assertFalse(g.allows("evidence"))
            self.assertTrue(g.allows("doctor"))
            self.assertTrue(g.allows("setup"))

    def test_sentinel_blocks_even_without_lock(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "bench").mkdir()
            (root / "bench" / "REBOOT-REQUIRED").write_text("REBOOT REQUIRED")
            g = commands.Gate.read(root)
            self.assertTrue(g.sentinel)
            self.assertFalse(g.allows("play"))
            self.assertIn("REBOOT", g.reason("play"))

    def test_allowlist_rejects_unknown_command(self):
        runner = commands.CommandRunner(repo=Path("/nonexistent"),
                                        gate=commands.Gate(lock="tester", sentinel=False))
        with self.assertRaises(ValueError):
            runner.argv("rm")

    def test_control_characters_rejected(self):
        runner = commands.CommandRunner(repo=Path("/nonexistent"),
                                        gate=commands.Gate(lock="tester", sentinel=False))
        with self.assertRaises(ValueError):
            runner.argv("evidence", "bad\nname")

    def test_setup_opens_in_a_terminal(self):
        runner = commands.CommandRunner(repo=Path("/nonexistent"),
                                        gate=commands.Gate(lock="tester", sentinel=False))
        self.assertEqual(runner.argv("setup-terminal"),
                         ["./scripts/setup-in-terminal.sh"])
        with self.assertRaises(ValueError):
            runner.argv("setup-terminal", "extra")
        source = Path(__file__).resolve().parent.parent / "pages" / "play.py"
        self.assertIn('run("setup-terminal")', source.read_text(encoding="utf-8"))


class WarmParserTests(unittest.TestCase):
    def test_states_and_eta(self):
        lines = [
            "88127 pipelines known, 8000 made before; 80127 to make",
            "12 of 80127, 30 s",
            "warm canary: cache looks good",
            "80127 made in 1800 s",
        ]
        s = warm_parser.parse(lines)
        self.assertEqual(s.status, "Shaders ready")
        self.assertEqual(s.percent, 100)
        self.assertEqual(s.notes, ["warm canary: cache looks good"])
        partial = warm_parser.parse(lines[:3])
        self.assertIn("Preparing shaders 12 of 80127", partial.status)
        self.assertEqual(partial.minutes_left, ((80127 - 12) * 30 // 12) // 60)

    def test_zero_to_make_is_ready(self):
        s = warm_parser.parse(["10 pipelines known, 10 made before; 0 to make"])
        self.assertEqual(s.status, "Shaders ready")

    def test_stream_end_without_finished(self):
        s = warm_parser.parse(["10 pipelines known, 8 made before; 2 to make", "1 of 2, 4 s"])
        self.assertFalse(s.finished)
        self.assertEqual(s.status, "Preparing shaders 1 of 2, ~0 min left")


class DisplayChoiceTests(unittest.TestCase):
    def test_display_choices_and_env(self):
        self.assertEqual([c for c, _ in play_state.DISPLAY_CHOICES],
                         ["window", "borderless", "fullscreen"])
        self.assertEqual(play_state.display_env("borderless"), {"PLUTO_DISPLAY": "borderless"})
        self.assertEqual(play_state.display_env("window"), {"PLUTO_DISPLAY": "window"})
        self.assertEqual(play_state.display_env("fullscreen"), {})
        self.assertEqual(play_state.display_env("anything-else"), {})


class EvidenceTests(unittest.TestCase):
    def test_load_result_and_env_and_vram_csv(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "bench").mkdir()
            data = {
                "run": "g0", "verdict": "FAIL",
                "profile": {"console": "Series S", "resolution": "720p",
                            "ray_tracing": "off", "frame_generation": "off"},
                "fps": {"median": 26.9, "p10": 21.4}, "ms_frame": {"median": 37.2},
                "dmon_peak_mb": 11807, "texture_no_room_pct": 96.3,
                "xid_count": 0, "nv_err_no_memory_count": 0,
                "run_dir": str(root / "session"),
            }
            (root / "bench" / "result-g0.json").write_text(json.dumps(data))
            (root / "bench" / "env-g0.txt").write_text("PLUTO_TEXTURE_MAX=2048\n")
            (root / "session").mkdir()
            (root / "session" / "vram-pmon.csv").write_text("ts_iso,pid,proc_name,role,fb_mb\n")
            ev = evidence_reader.load(root, root / "bench" / "result-g0.json")
            self.assertEqual(ev.verdict, "FAIL")
            self.assertEqual(ev.fps, "26.9 / 21.4")
            self.assertEqual(ev.peak, "11807 MB (not recorded)")
            self.assertTrue(ev.env_path.endswith("env-g0.txt"))
            self.assertTrue(ev.vram_csv.endswith("vram-pmon.csv"))

    def test_missing_vram_csv_is_not_recorded(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "bench").mkdir()
            (root / "bench" / "result-x.json").write_text(json.dumps({"run": "x"}))
            ev = evidence_reader.load(root, root / "bench" / "result-x.json")
            self.assertEqual(ev.vram_csv, "not recorded")
            self.assertEqual(ev.verdict, "not recorded")


class ConfigTests(unittest.TestCase):
    def test_validation(self):
        ok, _ = config_table.validate("PLUTO_TEXTURE_MAX", "2048")
        self.assertTrue(ok)
        for key, value in (("TOKEN_X", "x"), ("PLUTO_BAD\nX", "v"),
                           ("PLUTO_TEXTURE_MAX", "a\nb"), ("PLUTO_BACKEND;rm", "x")):
            self.assertFalse(config_table.validate(key, value)[0])

    def test_save_argv_has_no_shell_interpolation(self):
        argv = config_table.save_argv("PLUTO_TEXTURE_MAX", "2048")
        self.assertEqual(argv[:2], ["bash", "-c"])
        self.assertIn("2048", argv)

    def test_read_saved_allowlist_only(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / "config"
            cfg.write_text("PLUTO_TEXTURE_MAX=1024\nSECRET_TOKEN=hunter2\n# x\n")
            old = os.environ.get("PLUTO_CONFIG")
            os.environ["PLUTO_CONFIG"] = str(cfg)
            try:
                saved = config_table.read_saved(Path(t))
            finally:
                if old is None:
                    del os.environ["PLUTO_CONFIG"]
                else:
                    os.environ["PLUTO_CONFIG"] = old
            self.assertEqual(saved, {"PLUTO_TEXTURE_MAX": "1024"})


class SetGameTests(unittest.TestCase):
    def test_set_game_allowlisted_no_shell_interpolation(self):
        runner = commands.CommandRunner(
            repo=Path("/nonexistent"),
            gate=commands.Gate(lock="NONE (no-GPU window)", sentinel=False),
        )
        argv = runner.argv("set-game", "/tmp/example/title.exe")
        self.assertEqual(argv[:2], ["bash", "-c"])
        self.assertEqual(argv[2], '. ./scripts/config.sh && save_config GAME "$1"')
        self.assertEqual(argv[-1], "/tmp/example/title.exe")

    def test_set_game_blocked_by_reboot_sentinel(self):
        runner = commands.CommandRunner(
            repo=Path("/nonexistent"),
            gate=commands.Gate(lock="tester", sentinel=True),
        )
        self.assertFalse(runner.gate.allows("set-game"))
        with self.assertRaises(PermissionError):
            runner.argv("set-game", "/tmp/example/title.exe")

    def test_set_game_rejects_bad_arguments(self):
        runner = commands.CommandRunner(
            repo=Path("/nonexistent"),
            gate=commands.Gate(lock="NONE", sentinel=False),
        )
        with self.assertRaises(ValueError):
            runner.argv("set-game")
        with self.assertRaises(ValueError):
            runner.argv("set-game", "   ")
        with self.assertRaises(ValueError):
            runner.argv("set-game", "/a/one.exe", "/b/two.exe")
        for bad in ("/tmp/a\nb.exe", "/tmp/a\rb.exe", "/tmp/a\x00b.exe"):
            with self.assertRaises(ValueError):
                runner.argv("set-game", bad)

    def test_set_game_persists_via_config_sh_in_temp_file(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            cfg = root / "pluto-config"
            fake_exe = root / "example-game.exe"
            fake_exe.write_bytes(b"")
            runner = commands.CommandRunner(
                repo=GUI.parent,
                gate=commands.Gate(lock="NONE (no-GPU window)", sentinel=False),
            )
            proc = runner.set_game(fake_exe, env={"PLUTO_CONFIG": str(cfg)})
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(f"GAME={fake_exe}", cfg.read_text())

            sel = play_state.read_game_selection({"PLUTO_CONFIG": str(cfg)})
            self.assertEqual(sel.path, str(fake_exe))
            self.assertEqual(sel.source, "config")
            self.assertTrue(sel.exists)
            self.assertEqual(sel.display_name, "example-game.exe")


class PlayStateTests(unittest.TestCase):
    def test_game_selection_precedence_and_existence(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            cfg = root / "config"
            saved_exe = root / "saved.exe"
            env_exe = root / "env.exe"
            saved_exe.write_bytes(b"")

            unset = play_state.read_game_selection({"PLUTO_CONFIG": str(cfg)})
            self.assertEqual(unset.source, "unset")
            self.assertEqual(unset.display_name, "Select your game")
            self.assertFalse(unset.exists)

            cfg.write_text(f"GAME={saved_exe}\n")
            from_cfg = play_state.read_game_selection({"PLUTO_CONFIG": str(cfg)})
            self.assertEqual(from_cfg.source, "config")
            self.assertTrue(from_cfg.exists)
            self.assertEqual(from_cfg.path, str(saved_exe))

            from_env = play_state.read_game_selection({
                "PLUTO_CONFIG": str(cfg),
                "GAME": str(env_exe),
            })
            self.assertEqual(from_env.source, "env")
            self.assertFalse(from_env.exists)
            self.assertEqual(from_env.path, str(env_exe))

    def test_detect_profile_default_and_series_x(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / "config"
            d_default = play_state.detect_profile({"PLUTO_CONFIG": str(cfg)})
            self.assertEqual(d_default.profile_id, "series-s")
            self.assertEqual(d_default.source, "default")

            cfg.write_text("PLUTO_NVIDIA_RES=1440\n")
            d_cfg = play_state.detect_profile({"PLUTO_CONFIG": str(cfg)})
            self.assertEqual(d_cfg.profile_id, "series-x")
            self.assertEqual(d_cfg.source, "config")

            d_env = play_state.detect_profile({
                "PLUTO_CONFIG": str(cfg),
                "PLUTO_NVIDIA_RES": "1080to1440",
            })
            self.assertEqual(d_env.profile_id, "series-x")
            self.assertEqual(d_env.source, "env")
            self.assertEqual(d_env.resolution_hint, "1080to1440")

    def test_build_launch_env_never_passes_rt_or_fg(self):
        env_s = play_state.build_launch_env(series_x=False)
        self.assertEqual(env_s, {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1"})
        env_x = play_state.build_launch_env(series_x=True)
        self.assertEqual(
            env_x,
            {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1", "PLUTO_NVIDIA_RES": "1440"},
        )
        env_hud = play_state.build_launch_env(series_x=False, hud=True)
        self.assertEqual(
            env_hud,
            {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1", "PLUTO_HUD": "1"},
        )
        self.assertEqual(play_state.build_launch_env(series_x=False, rt=True),
                         {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1", "PLUTO_RT": "1"})
        tier_rt = play_state.build_launch_env(series_x=False, quality="high", rt=True)
        self.assertEqual(tier_rt.get("PLUTO_QUALITY"), "high")
        self.assertEqual(tier_rt.get("PLUTO_RT"), "1")
        env_x_hud = play_state.build_launch_env(series_x=True, hud=True)
        self.assertEqual(
            env_x_hud,
            {
                "PLUTO_GUI": "1",
                "PLUTO_NO_NOTIFY": "1",
                "PLUTO_NVIDIA_RES": "1440",
                "PLUTO_HUD": "1",
            },
        )
        for env in (env_s, env_x, env_hud, env_x_hud):
            self.assertTrue(play_state.FORBIDDEN_SILENT_ENV.isdisjoint(env.keys()))

    def test_presets_launch_env(self):
        base = {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1"}
        # The defaults add nothing, so a default launch is unchanged.
        self.assertEqual(play_state.build_launch_env(
            series_x=False, res="720-1080", upscaler="title"), base)
        self.assertEqual(play_state.build_launch_env(
            series_x=True, res="4k", upscaler="dlss-quality"),
            {**base, "PLUTO_RES": "4k", "PLUTO_UPSCALER": "dlss-quality"})
        self.assertEqual(play_state.build_launch_env(series_x=True, res="720-1080"),
                         {**base, "PLUTO_NVIDIA_RES": "1440"})
        with self.assertRaises(ValueError):
            play_state.build_launch_env(series_x=False, res="8k")
        with self.assertRaises(ValueError):
            play_state.build_launch_env(series_x=False, upscaler="xess-quality")
        # Every preset id is one scripts/presets.sh accepts.
        presets_sh = (Path(__file__).resolve().parents[2] / "scripts" / "presets.sh").read_text()
        for rid, _label, console in play_state.RES_PRESETS:
            self.assertIn(rid, presets_sh)
            self.assertIn(console, ("series-s", "series-x"))
        for mode in ("dlaa", "quality", "balanced", "performance", "ultraperformance"):
            self.assertIn(mode, presets_sh)

    def test_upscaler_choices_hide_dlss_off_nvidia(self):
        ids = lambda v: [u[0] for u in play_state.upscaler_choices(v)]
        self.assertIn("dlss-quality", ids("nvidia"))
        self.assertFalse([u for u in ids("amd") if u.startswith("dlss-")])
        self.assertIn("fsr-quality", ids("amd"))
        self.assertEqual(ids("amd")[0], "title")
        for vendor in ("nvidia", "amd"):
            self.assertFalse(set(ids(vendor)) & play_state.CRASHING_UPSCALERS)

    def test_crashing_upscalers_match_presets_sh(self):
        repo = Path(__file__).resolve().parents[2]
        out = subprocess.run(
            ["bash", "-c", '. "$0/scripts/presets.sh"; echo "$preset_crash_modes"', str(repo)],
            capture_output=True, text=True, timeout=10, check=True).stdout.split()
        self.assertEqual(set(out), set(play_state.CRASHING_UPSCALERS))
        out = subprocess.run(
            ["bash", "-c", '. "$0/scripts/presets.sh"; echo "$preset_fsr_res"', str(repo)],
            capture_output=True, text=True, timeout=10, check=True).stdout.split()
        self.assertEqual(set(out), set(play_state.FSR_RES))

    def test_measured_label_names_a_crashing_pair(self):
        label = play_state.preset_measured_label
        ok = {"1080-1440/fsr-quality": {"median_ms": 40.0, "vram_p95_mb": 9216, "faults": 0}}
        self.assertIn("crashes at load", label("1080-1440", "fsr-quality", ok))
        self.assertIn("crashes at load", label("720-1080", "fsr-performance", {}))
        self.assertEqual(label("1080", "fsr-quality", {}), "not measured yet")
        self.assertEqual(label("4k", "dlss-quality", {}), "not measured yet")

    def test_detect_gpu_vendor(self):
        import tempfile
        def card(root, n, vendor, vram=None):
            d = Path(root) / f"card{n}" / "device"; d.mkdir(parents=True)
            (Path(root) / f"card{n}-DP-1").mkdir()
            (d / "vendor").write_text(vendor + "\n")
            if vram is not None:
                (d / "mem_info_vram_total").write_text(f"{vram}\n")
        with tempfile.TemporaryDirectory() as r:
            card(r, 1, "0x1002", 536870912); card(r, 2, "0x10de")
            self.assertEqual(play_state.detect_gpu_vendor(r), "nvidia")
        with tempfile.TemporaryDirectory() as r:
            card(r, 1, "0x1002", 536870912)
            self.assertEqual(play_state.detect_gpu_vendor(r), "none")
        with tempfile.TemporaryDirectory() as r:
            card(r, 0, "0x1002", 17163091968)
            self.assertEqual(play_state.detect_gpu_vendor(r), "amd")

    def test_preset_measured_label_only_from_its_run(self):
        label = play_state.preset_measured_label
        self.assertEqual(label("4k", "title", {}), "not measured yet")
        self.assertEqual(label("4k", "title", {"4k/title": {"median_ms": "x"}}),
                         "not measured yet")
        ok = {"720-1080/title": {"median_ms": 40.0, "vram_p95_mb": 9216, "faults": 0}}
        self.assertEqual(label("720-1080", "title", ok), "25 fps median · 9.0 GB card")
        slow = {"1440/title": {"median_ms": 150.0, "vram_p95_mb": 10240, "faults": 0}}
        self.assertIn("slow", label("1440", "title", slow))
        bad = {"4k/dlss-quality": {"median_ms": 90.0, "vram_p95_mb": 11800, "faults": 0}}
        self.assertIn("not offered", label("4k", "dlss-quality", bad))
        fault = {"4k/title": {"median_ms": 30.0, "vram_p95_mb": 8000, "faults": 1}}
        self.assertIn("not offered", label("4k", "title", fault))

    def test_shader_loader_phases_and_skip_transitions(self):
        with tempfile.TemporaryDirectory() as t:
            sdir = Path(t)
            wlog = sdir / "warm.log"
            plog = sdir / "play.log"
            env = {"PLUTO_STATE_DIR": str(sdir)}
            launch_ts = 10_000.0

            # Idle: no PIDs.
            st_idle = play_state.read_shader_load_status(
                play_pid=None, warm_pid=None, launch_ts=launch_ts, env=env
            )
            self.assertFalse(st_idle.active)

            # Scanning: fresh warm.log touched at launch with no progress lines yet.
            wlog.write_text("")
            os.utime(wlog, (launch_ts + 0.5, launch_ts + 0.5))
            st_scan = play_state.read_shader_load_status(
                play_pid=1234, warm_pid=None, launch_ts=launch_ts, env=env
            )
            self.assertTrue(st_scan.active)
            self.assertTrue(st_scan.indeterminate)
            self.assertTrue(st_scan.can_skip_to_game)
            self.assertEqual(st_scan.headline, "Checking shaders…")

            # Compiling: active progress + canary note.
            wlog.write_text(
                "4000 pipelines known, 0 made before; 4000 to make\n"
                "1200 of 4000, 60 s\n"
                "warm canary: cache looks good\n"
            )
            os.utime(wlog, (launch_ts + 2.0, launch_ts + 2.0))
            st_comp = play_state.read_shader_load_status(
                play_pid=1234, warm_pid=None, launch_ts=launch_ts, env=env
            )
            self.assertTrue(st_comp.active)
            self.assertFalse(st_comp.indeterminate)
            self.assertEqual(st_comp.percent, 30)
            self.assertIn("1,200 / 4,000", st_comp.detail)
            self.assertEqual(st_comp.note, "warm canary: cache looks good")

            # Compute launch state while shaders compile: must show shader loader,
            # NOT immediately "Running".
            open_gate = commands.Gate(lock="tester", sentinel=False)
            ready_game = play_state.GameSelection(path="/tmp/game.exe", source="config", exists=True)
            lv = play_state.compute_launch_state(
                open_gate, ready_game, series_x=False, play_pid=1234, shader_load=st_comp
            )
            self.assertEqual(lv.state_code, "warming")
            self.assertEqual(lv.play_label, "Making shaders · 30%")
            self.assertEqual(lv.stop_label, "Skip shaders and play")
            self.assertTrue(lv.stop_enabled)
            self.assertFalse(lv.play_enabled)

            # Skipping shaders transitions immediately out of loader to Running.
            st_skip = play_state.read_shader_load_status(
                play_pid=1234, warm_pid=None, launch_ts=launch_ts,
                skipped_shaders=True, env=env,
            )
            self.assertFalse(st_skip.active)

            # play.log taking over after warm.log also transitions to Running.
            plog.write_text("game started\n")
            os.utime(plog, (launch_ts + 5.0, launch_ts + 5.0))
            st_takeover = play_state.read_shader_load_status(
                play_pid=1234, warm_pid=None, launch_ts=launch_ts, env=env
            )
            self.assertFalse(st_takeover.active)

            # Standalone --warm stays in warm mode: Stop names the warm (not Skip and play).
            st_warm = play_state.read_shader_load_status(
                play_pid=None, warm_pid=5678, launch_ts=launch_ts, env=env
            )
            self.assertTrue(st_warm.active)
            self.assertEqual(st_warm.mode, "warm")
            self.assertFalse(st_warm.can_skip_to_game)
            lv_warm = play_state.compute_launch_state(
                open_gate, ready_game, series_x=False, warm_pid=5678, shader_load=st_warm
            )
            self.assertEqual(lv_warm.stop_label, "Stop making shaders")

            # Finished warm.log transitions preload to Running.
            plog.unlink()
            wlog.write_text(
                "4000 pipelines known, 0 made before; 4000 to make\n"
                "4000 made in 120 s\n"
            )
            os.utime(wlog, (launch_ts + 10.0, launch_ts + 10.0))
            st_done = play_state.read_shader_load_status(
                play_pid=1234, warm_pid=None, launch_ts=launch_ts, env=env
            )
            self.assertFalse(st_done.active)

    def test_fullscreen_action_allowlisted_and_gated(self):
        blocked = commands.CommandRunner(
            repo=Path("/nonexistent"),
            gate=commands.Gate(lock="NONE (no-GPU window)", sentinel=False),
        )
        self.assertFalse(blocked.gate.allows("fullscreen"))
        with self.assertRaises(PermissionError):
            blocked.argv("fullscreen")

        open_runner = commands.CommandRunner(
            repo=Path("/nonexistent"),
            gate=commands.Gate(lock="tester", sentinel=False),
        )
        self.assertEqual(open_runner.argv("fullscreen"), ["./scripts/fullscreen.sh", "240"])

        class _FakeProc:
            def __init__(self):
                self.terminated = False
                self.signals = []

            def poll(self):
                return None

            def terminate(self):
                self.terminated = True

            def send_signal(self, sig):
                self.signals.append(sig)

        fs_proc = _FakeProc()
        play_proc = _FakeProc()
        open_runner.children["fullscreen"] = fs_proc
        open_runner.children["play"] = play_proc
        self.assertTrue(open_runner.stop_play())
        self.assertTrue(fs_proc.terminated)
        self.assertEqual(len(play_proc.signals), 1)

    def test_read_latest_benchmark_states(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            self.assertIsNone(play_state.read_latest_benchmark(root))
            bench = root / "bench"
            bench.mkdir()
            self.assertIsNone(play_state.read_latest_benchmark(root))

            old_p = bench / "result-old.json"
            old_p.write_text(json.dumps({
                "run": "old",
                "verdict": "PASS",
                "fps": {"median": 31.2, "p10": 26.0},
                "ms_frame": {"median": 32.1, "p95": 41.5},
                "dmon_peak_mb": 9836,
                "duration_s": 1800.0,
                "profile": {"console": "Series S", "resolution": "720p"},
            }))
            os.utime(old_p, (1000, 1000))

            new_p = bench / "result-new.json"
            new_p.write_text(json.dumps({
                "run": "new",
                "verdict": "FAIL",
                "fps": {"median": 22.7, "p10": 17.2},
                "ms_frame": {"median": 44.0, "p95": 62.0},
                "dmon_peak_mb": None,
                "duration_s": 884.1,
                "profile": {"console": "Series S", "resolution": "720p"},
            }))
            os.utime(new_p, (2000, 2000))

            summary = play_state.read_latest_benchmark(root)
            self.assertIsNotNone(summary)
            assert summary is not None
            self.assertEqual(summary.run, "new")
            self.assertEqual(summary.verdict, "FAIL")
            self.assertEqual(summary.fps_text, "22.7 fps")
            self.assertEqual(summary.fps_sub, "p10 17.2 fps")
            self.assertEqual(summary.ms_text, "44.0 ms")
            self.assertEqual(summary.ms_sub, "p95 62.0 ms")
            self.assertEqual(summary.vram_text, "—")
            self.assertEqual(summary.vram_sub, "not recorded")
            self.assertIn("Series S", summary.meta_footer)

            bad_p = bench / "result-zz-bad.json"
            bad_p.write_text("{not-json")
            os.utime(bad_p, (3000, 3000))
            bad_summary = play_state.read_latest_benchmark(root)
            self.assertIsNotNone(bad_summary)
            assert bad_summary is not None
            self.assertEqual(bad_summary.verdict, "UNREADABLE")
            self.assertEqual(bad_summary.fps_text, "—")

    def test_explicit_launch_states(self):
        ready_game = play_state.GameSelection(path="/tmp/game.exe", source="config", exists=True)
        missing_game = play_state.GameSelection(path="/tmp/missing.exe", source="config", exists=False)
        unset_game = play_state.GameSelection(path="", source="unset", exists=False)

        open_gate = commands.Gate(lock="tester", sentinel=False)
        no_gpu_gate = commands.Gate(lock="NONE (no-GPU window)", sentinel=False)
        reboot_gate = commands.Gate(lock="tester", sentinel=True)

        # Blocked by no-GPU lock: gate reason must be visible, choose stays enabled.
        st_held = play_state.compute_launch_state(no_gpu_gate, ready_game, series_x=False)
        self.assertEqual(st_held.state_code, "held")
        self.assertFalse(st_held.play_enabled)
        self.assertTrue(st_held.choose_enabled)
        self.assertEqual(st_held.status_detail, no_gpu_gate.reason("play"))

        # Blocked by reboot sentinel: Play and Choose both disabled, reason visible.
        st_reboot = play_state.compute_launch_state(reboot_gate, ready_game, series_x=False)
        self.assertEqual(st_reboot.state_code, "blocked")
        self.assertFalse(st_reboot.play_enabled)
        self.assertFalse(st_reboot.choose_enabled)
        self.assertIn("REBOOT", st_reboot.status_detail)

        # Running: PID shown, Stop enabled, Play/Choose/Options disabled.
        st_run = play_state.compute_launch_state(
            open_gate, ready_game, series_x=True, play_pid=4242, fullscreen=True, hud=True
        )
        self.assertEqual(st_run.state_code, "running")
        # Stop says what it stops; no PID or settings repeated to the player.
        self.assertEqual(st_run.stop_label, "Stop game")
        self.assertNotIn("4242", st_run.play_label + st_run.status_title + st_run.status_detail)
        self.assertFalse(st_run.play_enabled)
        self.assertTrue(st_run.stop_enabled)
        self.assertFalse(st_run.choose_enabled)
        self.assertFalse(st_run.options_enabled)

        # Warming: Play disabled, PID shown.
        st_warm = play_state.compute_launch_state(open_gate, ready_game, series_x=False, warm_pid=777)
        self.assertEqual(st_warm.state_code, "warming")
        self.assertFalse(st_warm.play_enabled)
        self.assertTrue(st_warm.stop_enabled)
        self.assertEqual(st_warm.stop_label, "Stop making shaders")

        # Unset and missing game paths.
        st_unset = play_state.compute_launch_state(open_gate, unset_game, series_x=False)
        self.assertEqual(st_unset.state_code, "missing-game")
        self.assertFalse(st_unset.play_enabled)
        self.assertEqual(st_unset.status_title, "Choose your game first")

        st_missing = play_state.compute_launch_state(open_gate, missing_game, series_x=False)
        self.assertEqual(st_missing.state_code, "missing-game")
        self.assertFalse(st_missing.play_enabled)
        self.assertIn("/tmp/missing.exe", st_missing.status_detail)

        # Ready (Series S default, Series X opt-in, Fullscreen + HUD).
        st_ready_s = play_state.compute_launch_state(open_gate, ready_game, series_x=False)
        self.assertEqual(st_ready_s.state_code, "ready")
        self.assertTrue(st_ready_s.play_enabled)
        self.assertTrue(st_ready_s.options_enabled)
        self.assertEqual(st_ready_s.status_title, "Ready")

        st_ready_x = play_state.compute_launch_state(
            open_gate, ready_game, series_x=True, fullscreen=True, hud=True
        )
        self.assertEqual(st_ready_x.state_code, "ready")
        self.assertTrue(st_ready_x.play_enabled)
        # The launch sentence already shows the choices; the status does not repeat them.
        self.assertEqual(st_ready_x.status_title, "Ready")

    def test_player_words_have_no_team_jargon(self):
        """What a player reads: no gate ids, lock files, WM terms or PIDs."""
        jargon = ("G1", "G2", "G4", ".agent-lock", "EWMH", "KWin", "obsidian", "PID",
                  "ORBIT", "no-GPU", "SCENE", "OPT-IN")
        game = play_state.GameSelection(path="/tmp/game.exe", source="config", exists=True)
        texts = [label for _rid, label, _c in play_state.RES_PRESETS]
        texts += [label for _uid, label in play_state.UPSCALER_PRESETS]
        for gate in (commands.Gate(lock="NONE", sentinel=False),
                     commands.Gate(lock="tester", sentinel=True),
                     commands.Gate(lock="tester", sentinel=False)):
            for pid in (None, 4242):
                st = play_state.compute_launch_state(gate, game, series_x=False, play_pid=pid)
                texts += [st.play_label, st.stop_label, st.status_title, st.status_detail]
        for text in texts:
            for word in jargon:
                self.assertNotIn(word, text, f"{word!r} in {text!r}")
        play_src = (GUI / "pages" / "play.py").read_text()
        for word in ("EWMH", "obsidian", "READY TO ORBIT", "EXPERIMENTAL / G4", "rt_switch",
                     "fg_switch", "_indexed_heading", "_chip("):
            self.assertNotIn(word, play_src)

    def test_short_folder_never_shows_home(self):
        g = play_state.GameSelection(path="/home/u/Downloads/Games/My Game/a.exe",
                                     source="config", exists=True)
        self.assertEqual(g.short_folder, "Games / My Game")
        self.assertEqual(play_state.GameSelection("/a.exe", "config", True).short_folder, "")
        self.assertEqual(play_state.GameSelection("", "unset", False).short_folder, "")

    def test_saved_profile_note(self):
        note = play_state.saved_profile_note
        self.assertEqual(note(play_state.DetectedProfile("series-s", "default", "720p")), "")
        self.assertIn("saved settings", note(play_state.DetectedProfile("series-x", "config", "1440")))
        self.assertIn("environment", note(play_state.DetectedProfile("series-x", "env", "1440")))

    def test_last_launcher_message(self):
        msg = play_state.last_launcher_message
        self.assertEqual(msg(""), "")
        self.assertEqual(msg("Gtk-WARNING: noise\nmore noise\n"), "")
        two = msg("play.sh: the game is already running.\nplay.sh: close it first.\n")
        self.assertEqual(two, "The game is already running. Close it first.")
        log = ("play.sh: making shaders\n"
               "(gtk) a warning between\n"
               "\x1b[31mplay.sh: /x/g.exe was not found. Where is the game? Run ./setup.sh,\x1b[0m\n"
               "or give its .exe: ./play.sh /path/to/it\n"
               "(gtk) unrelated\n")
        out = msg(log)
        self.assertTrue(out.startswith("/x/g.exe was not found."))
        self.assertIn("or give its .exe", out)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("unrelated", out)
        self.assertEqual(msg("run.sh: card is busy"), "Card is busy")
        self.assertLessEqual(len(msg("play.sh: " + "x" * 500)), 240)

    def test_describe_exit(self):
        d = play_state.describe_exit
        self.assertIsNone(d(None, False))
        self.assertIsNone(d(0, False))
        self.assertIsNone(d(1, True))      # the player pressed Stop
        self.assertIsNone(d(130, True))
        info = d(130, False)
        self.assertEqual(info.kind, "info")
        early = d(1, False, ran_seconds=3, message="Where is the game?")
        self.assertEqual((early.kind, early.title, early.detail),
                         ("error", "The game didn't start", "Where is the game?"))
        late = d(2, False, ran_seconds=600)
        self.assertEqual(late.title, "The game closed with an error")
        self.assertIn("code 2", late.detail)

    def test_read_play_alert(self):
        with tempfile.TemporaryDirectory() as t:
            state = Path(t) / "state"
            state.mkdir(parents=True, exist_ok=True)
            env = {"PLUTO_STATE_DIR": str(state)}
            self.assertEqual(play_state.read_play_alert(env), "")
            (state / "play-alert.txt").write_text(
                "first warning\n\033[31msecond warning\033[0m\n", encoding="utf-8")
            self.assertEqual(play_state.read_play_alert(env), "second warning")

    def test_read_log_since_offset_and_rotation(self):
        with tempfile.TemporaryDirectory() as t:
            log = Path(t) / "gui.log"
            self.assertEqual(play_state.log_size(log), 0)
            self.assertEqual(play_state.read_log_since(log, 0), "")
            log.write_text("old line\n")
            off = play_state.log_size(log)
            with log.open("a") as fh:
                fh.write("play.sh: new line\n")
            self.assertEqual(play_state.read_log_since(log, off), "play.sh: new line\n")
            log.write_text("short\n")  # rotated: smaller than the offset
            self.assertEqual(play_state.read_log_since(log, off + 100), "short\n")
        env = {"XDG_STATE_HOME": "/s"}
        self.assertEqual(play_state.gui_log_path(env), Path("/s/pluto-launcher/gui.log"))

    def test_runner_exit_code(self):
        runner = commands.CommandRunner(repo=Path("/nonexistent"),
                                        gate=commands.Gate(lock="tester", sentinel=False))
        self.assertIsNone(runner.exit_code("play"))

        class Done:
            def poll(self):
                return 3
        runner.children["play"] = Done()
        self.assertEqual(runner.exit_code("play"), 3)
        self.assertIsNone(runner.running_pid("play"))

    def test_no_upstream_name_in_play_ui_strings(self):
        for spec in play_state.PROFILES.values():
            for field in (spec.name, spec.badge, spec.resolution, spec.tag, spec.summary):
                self.assertNotIn(OLD_NAME, field.lower())
        play_src = (GUI / "pages" / "play.py").read_text()
        self.assertNotIn(OLD_NAME, play_src.lower())
        branding_src = (GUI / "branding.py").read_text()
        self.assertNotIn(OLD_NAME, branding_src.lower())

    def test_logo_theme_has_no_amber_and_only_two_player_tabs(self):
        branding_src = (GUI / "branding.py").read_text()
        window_src = (GUI.parent / "scripts" / "pluto-window.py").read_text()
        for src in (branding_src, window_src):
            for forbidden in ("#FFB020", "255,176,32", "#FFA500", "#F59E0B", "AMBER ="):
                self.assertNotIn(forbidden, src)
        # Neon-sunset palette tokens present in branding.py
        for token in ("#05030C", "#150C2B", "#E9E4FF", "#FF3FBF", "#45E6FF", "#7C4DFF"):
            self.assertIn(token, branding_src)
        app_src = (GUI / "app.py").read_text()
        self.assertIn('PLAYER_TABS = ("Play", "Logs")', app_src)
        self.assertNotIn("DoctorPage", app_src)
        self.assertNotIn("SwitchesPage", app_src)


class PlutoWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "pluto_window",
            GUI.parent / "scripts" / "pluto-window.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        cls.pw = mod

    def test_format_title_profiles_and_matchers(self):
        with tempfile.TemporaryDirectory() as t:
            cfg = Path(t) / "config"
            title_s, sx_s = self.pw.format_title({"PLUTO_CONFIG": str(cfg)})
            self.assertFalse(sx_s)
            self.assertTrue(title_s.startswith("Pluto  │  "))
            self.assertIn("SERIES S", title_s)
            self.assertIn("720→1080p", title_s)
            self.assertIn("RT OFF", title_s)
            self.assertIn("FG OFF", title_s)
            self.assertNotIn(OLD_NAME, title_s.lower())

            title_x, sx_x = self.pw.format_title({
                "PLUTO_CONFIG": str(cfg),
                "PLUTO_NVIDIA_RES": "1440",
            })
            self.assertTrue(sx_x)
            self.assertTrue(title_x.startswith("Pluto  │  "))
            self.assertIn("SERIES X", title_x)
            self.assertIn("1440p", title_x)
            self.assertIn("RT OFF", title_x)

            title_up, sx_up = self.pw.format_title({
                "PLUTO_CONFIG": str(cfg),
                "PLUTO_NVIDIA_RES": "1080to1440",
                "PLUTO_HUD": "1",
            })
            self.assertTrue(sx_up)
            self.assertIn("1080→1440p", title_up)
            self.assertIn("HUD", title_up)

    def test_format_title_reads_the_preset_switches(self):
        """PLUTO_RES, PLUTO_UPSCALER and PLUTO_RT name what runs (the RT C1
        arms of 2026-12-06 were titled 'SERIES S · 720→1080p · RT OFF')."""
        with tempfile.TemporaryDirectory() as t:
            cfg = str(Path(t) / "config")
            title, sx = self.pw.format_title({
                "PLUTO_CONFIG": cfg, "PLUTO_RES": "4k", "PLUTO_UPSCALER": "dlss-quality"})
            self.assertTrue(sx)
            self.assertIn("SERIES X", title)
            self.assertIn("4K", title)
            self.assertIn("DLSS QUALITY", title)
            title, sx = self.pw.format_title({
                "PLUTO_CONFIG": cfg, "PLUTO_RT": "1", "PLUTO_UPSCALER": "dlss-performance"})
            self.assertFalse(sx)
            self.assertIn("RT ON", title)
            self.assertIn("720→1080p", title)
            self.assertIn("DLSS PERFORMANCE", title)
            title, _ = self.pw.format_title({
                "PLUTO_CONFIG": cfg, "PLUTO_RES": "1080-1440", "PLUTO_UPSCALER": "fsr-quality",
                "PLUTO_NVIDIA_RES": "1440"})
            self.assertIn("1080→1440p", title)
            self.assertIn("FSR QUALITY", title)
            title, _ = self.pw.format_title({
                "PLUTO_CONFIG": cfg, "PLUTO_UPSCALER": "dlss-ultraperformance",
                "PLUTO_FRAMEGEN": "1"})
            self.assertIn("DLSS ULTRA PERFORMANCE", title)
            self.assertIn("FG ON", title)

    def test_wm_name_fallback_is_latin1_safe(self):
        title = "Pluto  │  SERIES X · 1080→1440p · RT OFF · FG OFF"
        fb = self.pw.wm_name_fallback(title)
        fb.encode("latin-1")  # must never raise UnicodeEncodeError
        self.assertTrue(fb.startswith("Pluto  |  "))
        self.assertIn("1080->1440p", fb)

    def test_color_scheme_tokens_and_caching(self):
        with tempfile.TemporaryDirectory() as t:
            cache = Path(t)
            path_s = self.pw.ensure_color_scheme(series_x=False, cache_dir=cache)
            path_x = self.pw.ensure_color_scheme(series_x=True, cache_dir=cache)
            text_s = path_s.read_text(encoding="utf-8")
            text_x = path_x.read_text(encoding="utf-8")
            self.assertIn("activeBackground=10,6,24", text_s)
            self.assertIn("activeForeground=233,228,255", text_s)
            self.assertIn("DecorationFocus=255,63,191", text_s)
            self.assertIn("DecorationFocus=69,230,255", text_x)
            self.assertNotIn(OLD_NAME, text_s.lower())

    def test_multi_size_icon_data_packs_expected_frames(self):
        raw = self.pw.icon_data(sizes=(16, 32))
        expected = (2 + 16 * 16) + (2 + 32 * 32)
        self.assertEqual(len(raw), expected)
        self.assertEqual(raw[:2], [16, 16])
        offset_32 = 2 + 16 * 16
        self.assertEqual(raw[offset_32:offset_32 + 2], [32, 32])

    def test_is_game_window_rejects_launcher_and_desktop_apps(self):
        # Must NEVER match the Pluto Launcher window or terminals/editors/browsers.
        self.assertFalse(self.pw.is_game_window("Pluto Launcher", ("io.github.pluto.launcher.gui", "Pluto Launcher")))
        self.assertFalse(self.pw.is_game_window("Pluto — pluto-launcher", ("konsole", "konsole")))
        self.assertFalse(self.pw.is_game_window("pluto-launcher - T3 Code", ("t3-code", "Electron")))
        self.assertFalse(self.pw.is_game_window("Americas - Firefox", ("firefox", "Navigator")))

        # Must match Wine .exe windows, pre-rename game title, and tagged pluto-game.
        self.assertTrue(self.pw.is_game_window("Americas", ("title.exe", "title.exe")))
        self.assertTrue(self.pw.is_game_window("Americas", None))
        self.assertTrue(self.pw.is_game_window("Untitled", ("example.exe", "example.exe")))
        self.assertTrue(self.pw.is_game_window("Pluto  │  SERIES S · 720→1080p · RT OFF · FG OFF", ("pluto-game", "Pluto")))
        # The window-title patch names it "Pluto Launcher • <console>": still the game.
        self.assertTrue(self.pw.is_game_window("Pluto Launcher • SERIES S", ("pluto-game", "Pluto")))

    def test_play_sh_suppresses_desktop_notifications_by_default(self):
        play_sh = (GUI.parent / "play.sh").read_text()
        self.assertIn("pluto_notify()", play_sh)
        self.assertIn('PLUTO_NO_NOTIFY:-1', play_sh)


class FirstRunTests(unittest.TestCase):
    """The first-run screen's logic: find a copy, read the doctor, count updates."""

    DOCTOR = (
        "Pluto Launcher: doctor\n"
        "\n"
        "Launcher\n"
        "  OK    checkout: main @ abc1234 (41 active Pluto patches)\n"
        "  OK    no game process currently running\n"
        "  FAIL  GAME not configured or missing (unset; run ./setup.sh)\n"
        "\n"
        "Runtime stack\n"
        "  OK    Proton: /opt/Proton (experimental-11.0)\n"
        "  WARN  external vkd3d-proton not installed at /x (using Proton's bundled copy)\n"
        "  FAIL  d3dcompiler_47.dll missing at /x (run ./setup.sh or set D3DCOMPILER_47)\n"
        "\n"
        "Summary: 2 fail(s), 1 warning(s)\n"
    )

    def test_candidates_under_the_players_own_folders(self):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            for name in ("Downloads", "Desktop", "Documents"):
                (home / name).mkdir()
            deep = home / "Downloads" / "Dump" / "Game"
            deep.mkdir(parents=True)
            (deep / first_run.GAME_EXE).write_bytes(b"fake")
            (home / "Desktop" / "Other").mkdir()
            (home / "Desktop" / "Other" / first_run.GAME_EXE).write_bytes(b"fake")
            # Too deep to be a dump, and hidden: neither is a candidate.
            too_deep = home / "Documents" / "a" / "b" / "c" / "d"
            too_deep.mkdir(parents=True)
            (too_deep / first_run.GAME_EXE).write_bytes(b"fake")
            hidden = home / "Downloads" / ".hidden"
            hidden.mkdir()
            (hidden / first_run.GAME_EXE).write_bytes(b"fake")

            roots = first_run.search_roots({"HOME": str(home)})
            self.assertEqual([p.name for p in roots], ["Downloads", "Desktop", "Documents"])
            found = first_run.find_game_candidates(roots)
            self.assertEqual([p.name for p in found], [first_run.GAME_EXE, first_run.GAME_EXE])
            # Shallowest first: Desktop / Other, then Downloads / Dump / Game.
            self.assertEqual(found[0].parent.name, "Other")
            self.assertEqual(found[1].parent.parent.name, "Dump")

    def test_candidates_are_bounded_and_shallowest_first(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "shallow").mkdir()
            (root / "shallow" / first_run.GAME_EXE).write_bytes(b"fake")
            for name in ("a", "b", "c"):
                (root / "nest" / name).mkdir(parents=True)
                (root / "nest" / name / first_run.GAME_EXE).write_bytes(b"fake")
            everything = first_run.find_game_candidates([root])
            self.assertEqual(len(everything), 4)
            self.assertEqual(everything[0].parent.name, "shallow")
            limited = first_run.find_game_candidates([root], limit=2)
            self.assertEqual(len(limited), 2)
            self.assertFalse(any(p.stat().st_size > 4 for p in everything))

    def test_doctor_output_is_read_without_new_thresholds(self):
        report = first_run.summarize_doctor_output(self.DOCTOR)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.fails), 2)
        self.assertEqual(len(report.warns), 1)
        self.assertIn("2 things", first_run.requirements_sentence(report))
        lines = first_run.requirement_lines(report)
        self.assertTrue(lines[0].startswith("GAME"))
        self.assertTrue(lines[1].startswith("d3dcompiler_47.dll"))
        self.assertIn("vkd3d", lines[2])

        # Before a copy is chosen the "GAME" line is not the player's problem.
        no_game = first_run.summarize_doctor_output(self.DOCTOR, ignore_game=True)
        self.assertEqual(len(no_game.fails), 1)
        self.assertIn("1 thing is still missing", first_run.requirements_sentence(no_game))

        clean = ("  OK    game exe: /games/game_scarlett_master.exe\n"
                 "  OK    Proton: /opt/Proton\n")
        done = first_run.summarize_doctor_output(clean)
        self.assertTrue(done.ok)
        self.assertEqual(done.checked, 2)
        self.assertEqual(done.warns, ())
        self.assertEqual(first_run.requirements_sentence(done),
                         "Everything the game needs is on this PC.")
        self.assertEqual(first_run.requirement_lines(done), ())

        # The first-run wizard groups the same lines into three steps.
        chosen = first_run.summarize_doctor_output(self.DOCTOR, ignore_game=True)
        steps = first_run.setup_steps(chosen, game_chosen=True)
        self.assertEqual([s.key for s in steps], ["game", "runtime", "pc"])
        self.assertTrue(steps[0].ok)
        self.assertFalse(steps[1].ok)
        self.assertEqual(steps[1].command, "./setup.sh")
        self.assertTrue(steps[2].ok)  # a WARN is a note, not a missing step
        unset = first_run.setup_steps(first_run.summarize_doctor_output(self.DOCTOR),
                                      game_chosen=False)
        self.assertFalse(unset[0].ok)
        self.assertIn("folder", unset[0].hint)
        clean = first_run.setup_steps(
            first_run.summarize_doctor_output("  OK    game exe: /g\n  OK    Proton: /p\n"),
            game_chosen=True)
        self.assertTrue(all(step.ok for step in clean))
        self.assertFalse(any(step.command for step in clean))

        warn_only = first_run.summarize_doctor_output("  WARN  RAM: 9 / 32 GB free\n")
        self.assertTrue(warn_only.ok)
        self.assertIn("1 note", first_run.requirements_sentence(warn_only))

        # The doctor's "here lacks ..." notes describe the shell that ran it;
        # run.sh sets those at launch, so the first-run screen leaves them out.
        shell = ("  WARN  RAM: 9 / 32 GB free\n"
                 "  WARN  DXVK_CONFIG here lacks dxgi.maxDeviceMemory=10240 (run.sh adds it at launch)\n")
        self.assertEqual(len(first_run.summarize_doctor_output(
            shell, ignore_shell_only=True).warns), 1)
        self.assertEqual(len(first_run.summarize_doctor_output(shell).warns), 2)

    def test_update_count_and_words(self):
        self.assertEqual(first_run.parse_commits_behind("0\n"), 0)
        self.assertEqual(first_run.parse_commits_behind("  12 \n"), 12)
        self.assertIsNone(first_run.parse_commits_behind("fatal: no upstream configured"))
        self.assertIn("up to date", first_run.update_sentence(0))
        self.assertIn("1 new change", first_run.update_sentence(1))
        self.assertIn("12 new changes", first_run.update_sentence(12))
        self.assertIn("unless you update it", first_run.update_sentence(3))
        self.assertIn("copy still works", first_run.update_sentence(None, failed=True))
        self.assertIn("Couldn't read", first_run.update_sentence(None))

    def test_update_and_saves_commands_are_allowlisted_and_fixed(self):
        runner = commands.CommandRunner(repo=Path("/nonexistent"),
                                        gate=commands.Gate(lock="NONE", sentinel=False))
        self.assertEqual(runner.argv("saves-backup"), ["./scripts/saves.sh", "backup"])
        self.assertEqual(runner.argv("fetch"), ["git", "fetch", "--quiet"])
        self.assertEqual(runner.argv("commits-behind"),
                         ["git", "rev-list", "--count", "HEAD..@{upstream}"])
        for action in ("saves-backup", "fetch", "commits-behind"):
            with self.assertRaises(ValueError):
                runner.argv(action, "extra")
        # A look at the project's own repository is not a game or GPU action.
        self.assertTrue(runner.gate.allows("fetch"))
        process = commands.ALLOWED["commits-behind"]
        self.assertNotIn("bash", process)
        self.assertNotIn("-c", process)

    def test_save_backups_are_listed_newest_first(self):
        with tempfile.TemporaryDirectory() as t:
            state = Path(t)
            self.assertEqual(first_run.read_save_backups(state), [])
            self.assertEqual(first_run.latest_save_backup(state), "")
            root = state / "saves"
            for name in ("20261205T225600Z", "20261205T230000Z-2", "20261205T225900Z"):
                (root / name).mkdir(parents=True)
            (root / "not-a-backup").mkdir()
            (root / "20261205T225800Z").write_text("a file, not a copy")
            self.assertEqual(first_run.read_save_backups(state),
                             ["20261205T230000Z-2", "20261205T225900Z", "20261205T225600Z"])
            self.assertEqual(first_run.latest_save_backup(state), "2026-12-05 23:00 UTC")
            self.assertEqual(first_run.save_backup_label("20261205T225600Z"),
                             "2026-12-05 22:56 UTC")
            self.assertEqual(first_run.save_backup_label("nope"), "")

    def test_first_run_page_wording(self):
        src = (GUI / "pages" / "welcome.py").read_text()
        self.assertIn("nothing is uploaded", src.lower())
        self.assertIn("play.sh --doctor", src)
        self.assertNotIn(OLD_NAME, src.lower())


class BuildSessionsTests(unittest.TestCase):
    """Per-build readout from this PC's own play logs."""

    LOG = (
        "run.sh: Pluto build: NVIDIA\n"
        "\x1b[2m2026-12-05T20:08:13Z\x1b[0m INFO x: frame times: 30 frames, median 40.0 ms, p95 45.0, p99 50.0\n"
        "2026-12-05T20:08:14Z INFO x: frame times: 10 frames, median 60.0 ms, p95 80.0, p99 90.0\n"
    )

    def test_frame_weighted_median_matches_report_sh(self):
        session = builds.parse_session(self.LOG)
        self.assertIsNotNone(session)
        self.assertEqual(session.build_id, "pluto-nvidia")
        self.assertAlmostEqual(session.median_ms, 40.0)
        self.assertEqual(session.frames, 40)
        self.assertAlmostEqual(session.fps, 25.0)
        self.assertEqual(builds.frame_weighted_median([(30, 40.0), (10, 60.0)]), 40.0)
        self.assertEqual(builds.frame_weighted_median([(1, 10.0), (1, 20.0)]), 15.0)
        self.assertIsNone(builds.frame_weighted_median([]))

    def test_build_label_maps_back_to_the_base_name(self):
        cases = {
            "NVIDIA": "pluto-nvidia",
            "NVIDIA (g1b)": "pluto-nvidia-g1b",
            "NVIDIA (sandbar)": "pluto-nvidia-sandbar",
            "Protonida": "protonida",
            "pluto-nvidia": "pluto-nvidia",
            "NVIDIA (v082)": "pluto-nvidia-v082",
        }
        for label, build_id in cases.items():
            self.assertEqual(builds.build_id_for_label(label), build_id)
        self.assertEqual(builds.build_id_for_label("NVIDIA (features tracy)"), "pluto-nvidia")
        self.assertEqual(
            builds.build_id_for_label(
                "pluto-nvidia (features tracy) (PLUTO_BACKEND=pluto-nvidia; build=NVIDIA)"),
            "pluto-nvidia")

    def test_a_session_without_a_build_line_is_not_attributed(self):
        no_build = ("2026-12-05T20:08:13Z INFO x: frame times: 30 frames, "
                    "median 40.0 ms, p95 45.0\n")
        self.assertIsNone(builds.parse_session(no_build))
        self.assertIsNone(builds.parse_session("run.sh: Pluto build: NVIDIA\n"))

    def test_sessions_and_builds_on_disk(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            state = root / "state"
            state.mkdir()
            (state / "play.log").write_text(self.LOG)
            (state / "play.prev.log").write_text(
                "run.sh: Pluto build: Protonida\n"
                "2026-12-05T19:00:00Z INFO x: frame times: 10 frames, median 50.0 ms, p95 60.0\n")
            sessions = builds.read_sessions(state)
            self.assertEqual([s.build_id for s in sessions], ["pluto-nvidia", "protonida"])

            cache = root / "cache"
            exe_dir = cache / "bases" / "pluto-nvidia-0123456789ab" / "target" / \
                "x86_64-pc-windows-msvc" / "release"
            exe_dir.mkdir(parents=True)
            (exe_dir / "pluto.exe").write_bytes(b"")
            (cache / "bases" / "protonida-abcdefabcdef").mkdir(parents=True)
            (cache / "bases" / "unrelated-0123456789ab").mkdir()
            rows = builds.read_build_rows(cache, sessions + [builds.parse_session(
                "run.sh: Pluto build: NVIDIA (g1b)\n"
                "2026-12-05T18:00:00Z INFO x: frame times: 5 frames, median 30.0 ms, p95 40.0\n")])
            by_id = {row.build_id: row for row in rows}
            self.assertEqual(set(by_id), {"pluto-nvidia", "protonida", "pluto-nvidia-g1b"})
            self.assertTrue(by_id["pluto-nvidia"].built)
            self.assertEqual(by_id["pluto-nvidia"].sessions, 1)
            self.assertAlmostEqual(by_id["pluto-nvidia"].median_ms, 40.0)
            self.assertFalse(by_id["protonida"].built)
            self.assertEqual(by_id["protonida"].sessions, 1)
            self.assertFalse(by_id["pluto-nvidia-g1b"].built)
            self.assertEqual(by_id["pluto-nvidia-g1b"].fps_text, "33 fps median")
            self.assertIn("1 session", by_id["pluto-nvidia"].sessions_text)

            empty = builds.read_build_rows(root / "nothing", [])
            self.assertEqual(empty, [])

    def test_view_is_labelled_as_own_sessions(self):
        logs_src = (GUI / "pages" / "logs.py").read_text()
        self.assertIn("not a benchmark", logs_src)
        self.assertIn("builds.read_build_rows", logs_src)
        app_src = (GUI / "app.py").read_text()
        self.assertIn("WelcomePage", app_src)
        self.assertIn('"Welcome" if self._first_run else "Play"', app_src)


class QualityTests(unittest.TestCase):
    """The Play page's quality choice: tier values come from scripts/presets.sh."""
    REPO = GUI.parent

    def test_tier_values_from_presets(self):
        tv = lambda tier, vendor="nvidia": quality.tier_values(self.REPO, tier, 12227, vendor)
        self.assertEqual(tv("minimum"), quality.TierValues("720-1080", "dlss-performance"))
        self.assertEqual(tv("low"), quality.TierValues("720-1080", "dlss-balanced"))
        self.assertEqual(tv("medium"), quality.TierValues("720-1080", "title"))
        self.assertEqual(tv("high"), quality.TierValues("720-1080", "title"))
        self.assertEqual(tv("ultra"), quality.TierValues("1080-1440", "dlss-quality"))
        self.assertEqual(tv("ultra", "amd").upscaler, "title")
        # Off NVIDIA only FSR quality survives (I-0045).
        self.assertEqual(tv("minimum", "amd").upscaler, "fsr-quality")
        self.assertEqual(tv("low", "amd").upscaler, "fsr-quality")

    def test_auto_tier(self):
        self.assertEqual(quality.auto_tier(self.REPO, 12227), "high")
        self.assertEqual(quality.auto_tier(self.REPO, 16000), "ultra")
        self.assertIsNone(quality.auto_tier(self.REPO, None))

    def test_tier_need_mb(self):
        self.assertEqual(quality.tier_need_mb(self.REPO, "high"), 11000)
        self.assertEqual(quality.tier_need_mb(self.REPO, "minimum"), 4000)

    def test_note_auto(self):
        self.assertEqual(quality.quality_note("high", True, 11000, 12227),
                         "High: for 11 GB cards and up. This PC has 12 GB.")

    def test_note_tier_above_card(self):
        note = quality.quality_note("ultra", False, 15000, 12227)
        for word in ("15 GB", "12 GB", "meant for"):
            self.assertIn(word, note)

    def test_note_unknown_card(self):
        self.assertEqual(quality.quality_note(None, True, 0, None),
                         "Auto keeps today's values; this PC's card memory is unknown.")

    def test_choice_after_change(self):
        tier = quality.TierValues("720-1080", "fsr-balanced")
        self.assertEqual(quality.choice_after_change("low", "720-1080", "fsr-balanced", tier), "low")
        self.assertEqual(quality.choice_after_change("low", "720-1080", "title", tier), "custom")
        self.assertEqual(quality.choice_after_change("auto", "1440", "title", None), "custom")
        self.assertEqual(quality.choice_after_change("custom", "1440", "title", tier), "custom")

    def test_load_choices_rejects_bad_values(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "gui-choices"
            self.assertEqual(quality.load_choices(path), {})
            path.write_text("QUALITY=insane\nRES=720-1080\nUPSCALER=fsr-x\x00\n"
                            "PLUTO_QUALITY=high\n")
            self.assertEqual(quality.load_choices(path), {"RES": "720-1080"})

    def test_save_choices_round_trip_and_no_pluto_keys(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "sub" / "gui-choices"
            saved = {"QUALITY": "custom", "RES": "1440", "UPSCALER": "dlss-quality"}
            quality.save_choices(path, saved)
            self.assertEqual(quality.load_choices(path), saved)
            self.assertNotIn("PLUTO_", path.read_text())
            with self.assertRaises(ValueError):
                quality.save_choices(path, {"QUALITY": "bogus"})

    def test_choices_path_honours_override(self):
        old = os.environ.get("PLUTO_GUI_CHOICES")
        os.environ["PLUTO_GUI_CHOICES"] = "/tmp/x-choices"
        try:
            self.assertEqual(quality.choices_path(), Path("/tmp/x-choices"))
        finally:
            if old is None:
                os.environ.pop("PLUTO_GUI_CHOICES")
            else:
                os.environ["PLUTO_GUI_CHOICES"] = old

    def test_launch_env_quality(self):
        base = {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1"}
        # Auto sends nothing: run.sh's own default applies, and builds that
        # refuse an explicit tier are not stopped.
        self.assertEqual(play_state.build_launch_env(
            series_x=False, res="1440", upscaler="dlss-quality", quality="auto"), base)
        self.assertEqual(play_state.build_launch_env(
            series_x=True, res="1440", quality="low"), {**base, "PLUTO_QUALITY": "low"})
        self.assertEqual(play_state.build_launch_env(
            series_x=False, res="1440", upscaler="dlss-quality", quality="custom"),
            {**base, "PLUTO_QUALITY": "off", "PLUTO_RES": "1440",
             "PLUTO_UPSCALER": "dlss-quality"})
        with self.assertRaises(ValueError):
            play_state.build_launch_env(series_x=False, quality="bogus")


if __name__ == "__main__":
    unittest.main(verbosity=2)
