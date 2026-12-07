#!/usr/bin/env python3
"""manifest_check.py LOG [--expect KEY=VAL ...] [--env-file env.txt] [--json] [--self-test]

Checks a game log's `pluto launch manifest:` line (schema pluto.launch/1,
printed by run.sh and scripts/native-run.sh just before the hand-over)
against the profile an A/B arm declared, so an arm's log can prove it ran
the settings it claims. Pure offline, standard library only.

The manifest names the build, the backend, the exe's basename and every
exported PLUTO_/VK_/VKD3D_/DXVK_/__GL_/WINEDLLOVERRIDES/PROTON_ variable,
with any $HOME inside a value written as `~`; expected values (--expect or
the KEY=VAL lines of --env-file) get the same rewrite before comparing, so a
declared $HOME path matches the launched `~` one.

  KEY=VAL    KEY is one of build/backend/exe (the manifest's own fields) or
             an environment variable name, compared against the manifest's
             env object; a key that is absent from the launch is a drift.
  --env-file A round's env.txt (the runners' `env | grep -E ... | sort`
             dump): only lines whose key looks like a switch (the same
             prefixes as the manifest) are taken as expectations; an
             explicit --expect pair wins over the same key in the file.

Prints MATCH / DRIFT (each differing key, expected vs launched, and keys
expected but absent) / NO MANIFEST; exit 0/1/2. `--json` emits schema
pluto.manifest_check/1. `--self-test` covers synthetic logs.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

MANIFEST_PREFIX = "pluto launch manifest: "
SCHEMA = "pluto.launch/1"
# bench.sh strips exactly this form before report.py sees the log; the same
# strip is applied here so a raw coloured log reads the same as a .log.txt.
ANSI_M = re.compile(r"\x1b\[[0-9;]*m")
SWITCH_RE = re.compile(r"^(PLUTO_|VK_|VKD3D_|DXVK_|__GL_|WINEDLLOVERRIDES$|PROTON_)")
TOP_KEYS = ("build", "backend", "exe")


def clean(value: str) -> str:
    """$HOME -> ~ (the manifest's rule, applied to expected values too)."""
    home = os.environ.get("HOME", "")
    return value.replace(home, "~") if home and home in value else value


def read_manifest(path: str):
    """(manifest dict or None, manifest lines seen, error or None)."""
    count = 0
    last = None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = ANSI_M.sub("", line).rstrip("\r\n")
                if line.startswith(MANIFEST_PREFIX):
                    count += 1
                    last = line[len(MANIFEST_PREFIX):]
    except OSError as e:
        return None, 0, f"cannot read the log: {e}"
    if count == 0:
        return None, 0, "no 'pluto launch manifest:' line in the log"
    try:
        obj = json.loads(last)
    except json.JSONDecodeError as e:
        return None, count, f"the manifest line is not valid JSON ({e})"
    if not isinstance(obj, dict) or obj.get("schema") != SCHEMA:
        return None, count, "the manifest line is not schema pluto.launch/1"
    if not isinstance(obj.get("env"), dict):
        return None, count, "the manifest has no env object"
    return obj, count, None


def load_expect_pairs(pairs, env_file):
    """(expect dict, count of env-file switch keys) from --expect/--env-file.

    The env file is read first, so an explicit --expect pair wins over the
    same key in the file.
    """
    expect: dict[str, str] = {}
    switches = 0
    if env_file:
        try:
            with open(env_file, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, val = line.split("=", 1)
                    if not SWITCH_RE.match(key):
                        continue
                    expect[key] = clean(val)
                    switches += 1
        except OSError as e:
            raise ValueError(f"cannot read the env file: {e}") from e
    for pair in pairs or []:
        key, sep, val = pair.partition("=")
        if not sep or not key:
            raise ValueError(f"--expect needs KEY=VAL (got '{pair}')")
        if key not in TOP_KEYS and not SWITCH_RE.match(key):
            raise ValueError(
                f"--expect key '{key}' is neither build/backend/exe nor a "
                "switch-looking environment name")
        expect[key] = clean(val)
    return expect, switches


def compare(manifest: dict, expect: dict[str, str]):
    """Differences: each {key, expected, launched, absent}."""
    diffs = []
    env = manifest.get("env", {})
    for key in sorted(expect):
        want = expect[key]
        got = manifest.get(key) if key in TOP_KEYS else env.get(key)
        if got is None:
            diffs.append({"key": key, "expected": want, "launched": None,
                          "absent": True})
        elif str(got) != want:
            diffs.append({"key": key, "expected": want, "launched": str(got),
                          "absent": False})
    return diffs


def plain_output(log: str, manifest, count: int, expect: dict[str, str],
                 env_switches: int, diffs):
    if manifest is None:
        return f"NO MANIFEST {log}"
    head = (f"manifest pluto.launch/1, build={manifest.get('build')} "
            f"backend={manifest.get('backend')} exe={manifest.get('exe')}, "
            f"{len(manifest.get('env', {}))} switches")
    if count > 1:
        head += f" ({count} manifest lines; the last one read)"
    n = len(expect)
    if n == 0 and env_switches == 0:
        return f"MATCH {log}: {head}; no expectations given"
    where = f"{n} from --expect" + (f", {env_switches} from the env file"
                                    if env_switches else "")
    if not diffs:
        return f"MATCH {log}: {head}; {n} expectations met ({where})"
    out = [f"DRIFT {log}: {len(diffs)} of {n} expectations differ ({where})"]
    for d in diffs:
        if d["absent"]:
            out.append(f"  {d['key']}: expected '{d['expected']}', "
                       "absent from the launch")
        else:
            out.append(f"  {d['key']}: expected '{d['expected']}', "
                       f"launched '{d['launched']}'")
    return "\n".join(out)


def json_output(log: str, manifest, count: int, expect: dict[str, str],
                env_switches: int, diffs, error=None):
    out = {
        "schema": "pluto.manifest_check/1",
        "log": log,
        "verdict": ("NO_MANIFEST" if manifest is None
                    else "DRIFT" if diffs else "MATCH"),
        "manifest_lines": count,
        "expectations": len(expect),
        "env_file_switches": env_switches,
    }
    if manifest is None:
        out["reason"] = error
    else:
        out["manifest"] = manifest
    if diffs:
        out["differences"] = diffs
    return json.dumps(out, separators=(",", ":"))


def run(path: str, expect_pairs, env_file: str, as_json: bool):
    """Verdict string (or JSON line); exit code 0 MATCH, 1 DRIFT, 2 none."""
    manifest, count, error = read_manifest(path)
    try:
        expect, env_switches = load_expect_pairs(expect_pairs, env_file)
    except ValueError as e:
        return f"NO MANIFEST {path}: {e}", 2
    diffs = compare(manifest, expect) if manifest is not None else []
    if as_json:
        text = json_output(path, manifest, count, expect, env_switches,
                           diffs, error)
    else:
        text = plain_output(path, manifest, count, expect, env_switches, diffs)
        if manifest is None and error:
            text += f": {error}"
    return text, 2 if manifest is None else (1 if diffs else 0)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Check a game log's launch manifest line against the "
                    "profile an arm declared.")
    ap.add_argument("log", nargs="?", help="a game log (.log or .log.txt)")
    ap.add_argument("--expect", action="append", default=[], metavar="KEY=VAL",
                    help="expected value (repeatable): build/backend/exe or "
                         "an environment variable name")
    ap.add_argument("--env-file", metavar="env.txt",
                    help="a round's env.txt; its switch-looking KEY=VAL "
                         "lines become expectations")
    ap.add_argument("--json", action="store_true",
                    help="one JSON line, schema pluto.manifest_check/1")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()

    if a.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(
            _ManifestCheckSelfTest)
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1

    if not a.log:
        ap.error("log is required unless --self-test is passed")
    text, rc = run(a.log, a.expect, a.env_file, a.json)
    print(text)
    return rc


class _ManifestCheckSelfTest(unittest.TestCase):
    """Synthetic logs: the manifest, drifts, ANSI colours, env files, JSON."""

    def _log(self, td: str, lines, name: str = "arm.log.txt") -> str:
        path = os.path.join(td, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return path

    def _manifest(self, build="pluto-nvidia", backend="pluto-nvidia",
                  exe="pluto.exe", env=None, extra=None) -> str:
        obj = {"schema": SCHEMA, "build": build, "backend": backend,
               "exe": exe, "env": dict(env or {})}
        if extra:
            obj.update(extra)
        return MANIFEST_PREFIX + json.dumps(obj, separators=(",", ":"))

    def _cli(self, *args) -> tuple[int, str]:
        old_argv = sys.argv
        try:
            sys.argv = ["manifest_check.py", *args]
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main()
            return rc, buf.getvalue().strip()
        finally:
            sys.argv = old_argv

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = self._td.name
        self._home = os.environ.get("HOME")
        os.environ["HOME"] = "/home/tester"
        self.addCleanup(self._restore_home)

    def _restore_home(self):
        if self._home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._home

    def test_match(self):
        log = self._log(self.td, [
            "2026-12-06T01:00:00.000000Z  INFO 20.0 fps, 50.0 ms/frame",
            self._manifest(env={"PLUTO_TEXTURE_MAX": "999",
                                "WINEDLLOVERRIDES": "d3dcompiler_47=n,b"}),
        ])
        rc, out = self._cli(log, "--expect", "PLUTO_TEXTURE_MAX=999",
                            "--expect", "build=pluto-nvidia")
        self.assertEqual(rc, 0)
        self.assertIn("MATCH", out)

    def test_no_expectations_still_reports_the_manifest(self):
        log = self._log(self.td, [self._manifest()])
        rc, out = self._cli(log)
        self.assertEqual(rc, 0)
        self.assertIn("MATCH", out)
        self.assertIn("no expectations given", out)

    def test_drift_value_and_absent(self):
        log = self._log(self.td, [self._manifest(env={
            "PLUTO_TEXTURE_MAX": "1024"})])
        rc, out = self._cli(log, "--expect", "PLUTO_TEXTURE_MAX=0",
                            "--expect", "PLUTO_SEND_WB=1")
        self.assertEqual(rc, 1)
        self.assertIn("DRIFT", out)
        self.assertIn("PLUTO_TEXTURE_MAX: expected '0', launched '1024'", out)
        self.assertIn("PLUTO_SEND_WB: expected '1', absent from the launch",
                      out)

    def test_top_level_fields(self):
        log = self._log(self.td, [self._manifest(backend="native-vulkan",
                                                 exe="fake-native")])
        rc, out = self._cli(log, "--expect", "backend=native-vulkan",
                            "--expect", "exe=fake-native")
        self.assertEqual(rc, 0)
        rc, out = self._cli(log, "--expect", "exe=other.exe")
        self.assertEqual(rc, 1)
        self.assertIn("exe: expected 'other.exe', launched 'fake-native'",
                      out)

    def test_no_manifest(self):
        log = self._log(self.td, ["20.0 fps, 50.0 ms/frame"])
        rc, out = self._cli(log, "--expect", "PLUTO_THIN=1")
        self.assertEqual(rc, 2)
        self.assertIn("NO MANIFEST", out)

    def test_missing_log(self):
        rc, out = self._cli(os.path.join(self.td, "not-there.log"))
        self.assertEqual(rc, 2)
        self.assertIn("NO MANIFEST", out)
        self.assertIn("cannot read", out)

    def test_broken_json_is_no_manifest(self):
        log = self._log(self.td, [MANIFEST_PREFIX + "{not json"])
        rc, out = self._cli(log)
        self.assertEqual(rc, 2)
        self.assertIn("not valid JSON", out)

    def test_wrong_schema_is_no_manifest(self):
        log = self._log(self.td, [self._manifest(extra={"schema":
                                                        "other/1"})])
        rc, out = self._cli(log)
        self.assertEqual(rc, 2)
        self.assertIn("not schema pluto.launch/1", out)

    def test_ansi_and_last_line_wins(self):
        log = self._log(self.td, [
            "\x1b[31mred frame line\x1b[0m",
            self._manifest(env={"PLUTO_TEXTURE_MAX": "1"}),
            self._manifest(env={"PLUTO_TEXTURE_MAX": "2"}),
        ])
        rc, out = self._cli(log, "--expect", "PLUTO_TEXTURE_MAX=2")
        self.assertEqual(rc, 0)
        rc, out = self._cli(log, "--expect", "PLUTO_TEXTURE_MAX=1")
        self.assertEqual(rc, 1)

    def test_env_file_only_switch_keys_compared(self):
        log = self._log(self.td, [self._manifest(env={
            "PLUTO_VRAM_BUDGET_MB": "7500",
            "PLUTO_NV_CACHE": "~/.cache/pluto-launcher/nvidia-x",
        })])
        env = self._log(self.td, [
            "boot=abc123",
            "VICTORY_PROFILE=g1b",
            "PLUTO_VRAM_BUDGET_MB=7500",
            f"PLUTO_NV_CACHE=/home/tester/.cache/pluto-launcher/nvidia-x",
            "# PLUTO_COMMENTED_OUT=1",
        ], name="env.txt")
        rc, out = self._cli(log, "--env-file", env)
        self.assertEqual(rc, 0)
        self.assertIn("2 from the env file", out)
        # The declared $HOME path matches the manifest's ~ form, not a drift.
        rc, out = self._cli(log, "--env-file", env,
                            "--expect", "PLUTO_VRAM_BUDGET_MB=6600")
        self.assertEqual(rc, 1)
        self.assertIn("PLUTO_VRAM_BUDGET_MB: expected '6600', "
                      "launched '7500'", out)

    def test_env_file_missing(self):
        log = self._log(self.td, [self._manifest()])
        rc, out = self._cli(log, "--env-file",
                            os.path.join(self.td, "nope.txt"))
        self.assertEqual(rc, 2)
        self.assertIn("cannot read the env file", out)

    def test_expect_rejects_non_switch_key(self):
        log = self._log(self.td, [self._manifest()])
        rc, out = self._cli(log, "--expect", "WHATEVER=1")
        self.assertEqual(rc, 2)
        self.assertIn("neither build/backend/exe", out)

    def test_json_output(self):
        log = self._log(self.td, [self._manifest(env={
            "PLUTO_TEXTURE_MAX": "1024"})])
        rc, out = self._cli(log, "--json", "--expect", "PLUTO_TEXTURE_MAX=0")
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertEqual(data["schema"], "pluto.manifest_check/1")
        self.assertEqual(data["verdict"], "DRIFT")
        self.assertEqual(data["manifest"]["env"]["PLUTO_TEXTURE_MAX"], "1024")
        self.assertEqual(data["differences"][0]["expected"], "0")
        self.assertEqual(data["differences"][0]["launched"], "1024")
        rc, out = self._cli(log, "--json")
        data = json.loads(out)
        self.assertEqual(data["verdict"], "MATCH")
        rc, out = self._cli(self._log(self.td, ["no line"]), "--json")
        data = json.loads(out)
        self.assertEqual(data["verdict"], "NO_MANIFEST")
        self.assertEqual(data["manifest_lines"], 0)

    def test_home_cleaning_of_expect_values(self):
        log = self._log(self.td, [self._manifest(env={
            "PLUTO_CACHE_DIR": "~/.cache/x"})])
        rc, out = self._cli(
            log, "--expect", "PLUTO_CACHE_DIR=/home/tester/.cache/x")
        self.assertEqual(rc, 0)
        self.assertIn("MATCH", out)


if __name__ == "__main__":
    sys.exit(main())
