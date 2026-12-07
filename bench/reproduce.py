#!/usr/bin/env python3
"""reproduce.py RECORD.json [--check] [--json] [--root DIR] [--self-test]

Every published number becomes one command. Reads a measurement record —
schema pluto.evidence/2, i.e. the bench/fixtures/*.json shape or the
window.EVIDENCE wrapper evidence.js — and prints, WITHOUT running anything:

  * the base pin / build the record was measured on, checked against the
    pins today's scripts/base.sh writes;
  * the env the arm ran with: the record's own switch list when it has one
    (runs[].env, else release.env), plus the `pluto launch manifest:` line
    from the log the record names (resolved through the runners' file
    naming), with every key that differs between the two flagged;
  * the exact shell command(s) that would re-run the measurement with
    today's runners, in the form the runners take them;
  * a warning when the current tree's base pin, launcher rev or a runner
    file differs from what the record names (hash or git rev, whatever the
    record holds).

Where the record format lacks what a part needs — today's pluto.evidence/2
carries no env, no base NAME (release.commit is one commit shared by a
family of bases) and no file hashes — the output says so plainly instead of
guessing, and lists the fields the contract would need to add.

  --check      offline verification: the record passes evidence-export.py's
               own check(), every file it names exists (and matches, where
               the record holds a hash), the manifest (if any) matches the
               record's env, and the numbers that survive in the run's own
               log/console agree. Exit 0 ok / 1 mismatch / 2 unusable
               record; one changed value in a copy must fail.
  --json       one JSON object, schema pluto.reproduce/1.
  --self-test  the repo's fixtures (a good record passes --check, a copy
               with one changed value fails, a record with no manifest-
               bearing log still prints a command and says the env is the
               record's only), plus synthetic manifest drift/match cases.

Pure offline, standard library only; nothing is launched, built or written
outside the self-test's own temp files.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RECORD_SCHEMA = "pluto.evidence/2"
OUT_SCHEMA = "pluto.reproduce/1"
# The evidence.js wrapper: the assignment starts on its own line (the file's
# header comment also mentions window.EVIDENCE, mid-line, and must not match).
WRAPPER_RE = re.compile(r"^[ \t]*window\.EVIDENCE\s*=\s*(\{.*\})\s*;?\s*\Z",
                        re.S | re.M)
# scripts/base.sh's case arms: "<names>)" then "commit=<40 hex>".
ARM_RE = re.compile(r"^\s*([A-Za-z0-9_.|\*-]+)\)\s*$")
COMMIT_RE = re.compile(r"^\s*commit=([0-9a-f]{40})")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
# Per-run files the runners write themselves (bench.sh:226 and its stall
# dump): forwarding the ORIGINAL run's values would aim a new run at the
# old run's key files, so they stay with the runner.
RUNNER_OWNED_KEYS = ("PLUTO_INPUT_FILE", "PLUTO_KEYS_FILE", "PLUTO_STALL_DUMP_FILE")
# evidence.py's own measures (bench/evidence.py:147,153,167), reused so a
# cross-check compares exactly what the collector read.
RE_CARD_PEAK = re.compile(r"card memory\s+\d+ MB before -> (\d+) of \d+ MB at most")
RE_NO_ROOM = re.compile(r"no room (\d+) of (\d+) looks")
RE_CENSUS = re.compile(r"(\d+) MB of our use of (\d+) MB named by none of these")
# The soak runner pins these (bench/g1-soak.sh:90-92); a record whose
# declared profile contradicts them was not made by it as pinned.
SOAK_PIN_PROFILE = {"dlss": "off", "ray_tracing": "off", "pluto_gpu_guards": "1"}


def _load_module(path: Path, name: str):
    """Import a sibling script; the hyphen in evidence-export.py defeats a
    plain import, and this keeps both imports off sys.path."""
    try:
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def rel(path, root: Path) -> str:
    """Repo-relative for display; absolute only when outside the repo."""
    try:
        return str(Path(path).relative_to(root))
    except ValueError:
        return str(path)


def sha256_file(path: Path) -> str:
    out = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            out.update(chunk)
    return out.hexdigest()


def git_head(root: Path):
    """Current HEAD, read only when there is a rev to compare against."""
    try:
        r = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError):
        return None


def load_record(path: Path):
    """(doc or None, error or None): a pluto.evidence/2 JSON file, or the
    window.EVIDENCE = {...}; wrapper evidence-export writes for the page."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return None, f"cannot read the record: {e}"
    m = WRAPPER_RE.search(text)
    if m:
        text = m.group(1)
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as e:
        return None, f"the record is not valid JSON ({e})"
    if not isinstance(doc, dict):
        return None, "the record is not a JSON object"
    return doc, None


def parse_base_pins(text: str) -> dict[str, str]:
    """base name -> pinned commit, read out of scripts/base.sh's case arms.

    Parsing (rather than hardcoding) keeps the comparison true as the tree
    moves on; scripts/base.sh is the single source of the pins.
    """
    pins: dict[str, str] = {}
    names: list[str] = []
    for line in text.splitlines():
        if line.strip() == ";;":
            names = []
            continue
        m = ARM_RE.match(line)
        if m:
            names = [n for n in m.group(1).split("|") if NAME_RE.match(n)]
            continue
        m = COMMIT_RE.match(line)
        if m and names:
            for n in names:
                pins[n] = m.group(1)
    return pins


def commit_matches(a: str, b: str) -> bool:
    """Prefix compare: records hold 12-hex hints, base.sh pins 40-hex."""
    a, b = (a or "").lower(), (b or "").lower()
    return bool(a) and bool(b) and (b.startswith(a) or a.startswith(b))


def resolve_run_log(root: Path, record_dir: Path, named, run_name):
    """(path or None, how). The name the record holds first. The alias
    bridge covers exactly one spelling gap: evidence-export writes
    runs[].log as <name>.out (build(): f"{name}.out") while bench.sh writes
    bench-<name>.log, so <name>.out is mapped onto the runners' file. Any
    other spelling that is not on disk stays missing — a record that names
    a file that does not exist must fail --check, not be healed."""
    if named:
        p = Path(str(named))
        if p.is_absolute():
            if p.is_file():
                return p, "named"
        else:
            for base in (record_dir, root, root / "bench", Path.cwd()):
                if (base / p).is_file():
                    return base / p, "named"
        if str(named) != f"{run_name}.out":
            return None, None
    for cand in (root / "bench" / f"bench-{run_name}.log",
                 root / "bench" / f"bench-{run_name}.log.txt"):
        if cand.is_file():
            return cand, "alias"
    return None, None


def resolve_console(root: Path, run_name):
    """The console capture beside an arm: g1-soak.sh's soak-<name> form or
    ab.sh's bench-ab-<name> form."""
    for c in (root / "bench" / f"soak-{run_name}-console.log",
              root / "bench" / f"bench-ab-{run_name}-console.log"):
        if c.is_file():
            return c
    return None


def record_env(doc: dict, run: dict):
    """(env dict or None, source). pluto.evidence/2 today carries no env;
    runs[].env and release.env are the fields it would need, supported here
    so the tool is ready the day they exist."""
    env = run.get("env")
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}, "runs[].env"
    release = doc.get("release") or {}
    env = release.get("env")
    if isinstance(env, dict):
        return {str(k): str(v) for k, v in env.items()}, "release.env"
    return None, None


def env_diffs(env: dict, manifest: dict, mc) -> list:
    """Both directions, because 'matches' means neither side hides a key:
    a record value the launch never saw, a launched value that differs, and
    (informational) switches the launch carried that the record omits."""
    out = []
    menv = manifest.get("env") or {}
    for k in sorted(env):
        want = mc.clean(env[k])
        got = menv.get(k)
        if got is None:
            out.append({"key": k, "kind": "absent_from_launch",
                        "record": want, "launched": None})
        elif str(got) != want:
            out.append({"key": k, "kind": "differs",
                        "record": want, "launched": str(got)})
    for k in sorted(set(menv) - set(env)):
        out.append({"key": k, "kind": "launch_only",
                    "record": None, "launched": str(menv[k])})
    return out


def env_args(env, manifest):
    """The VAR=value words for a command, and where they came from.

    A record env is taken verbatim. Without one, the launch manifest is
    the arm's own env: its per-run generated key files are dropped (a new
    run must write its own) and a non-default build becomes PLUTO_BUILD,
    the spelling the runners take.
    """
    if env is not None:
        words = [f"{k}={env[k]}" for k in sorted(env)]
        build = (manifest or {}).get("build")
        if manifest and build and str(build) != "pluto-nvidia" and "PLUTO_BUILD" not in env:
            words.append(f"PLUTO_BUILD={build}")
        return words, "the record's own env"
    if manifest is None:
        return [], None
    menv = {str(k): str(v) for k, v in (manifest.get("env") or {}).items()}
    for k in RUNNER_OWNED_KEYS:
        menv.pop(k, None)
    build = manifest.get("build")
    if build and str(build) != "pluto-nvidia" and "PLUTO_BUILD" not in menv:
        menv["PLUTO_BUILD"] = str(build)
    return ([f"{k}={menv[k]}" for k in sorted(menv)],
            "the launch manifest in the run's log (per-run key files left to the runner)")


def build_commands(doc, run, root, manifest, console, env, env_source):
    """The command list for one run, in the form today's runners take them.
    A record that names its own command or runner is obeyed; otherwise the
    window shape (runs[].seconds) and the on-disk console capture pick the
    runner, and the arm's switches ride as VAR=value args, the form bench.sh
    itself exports."""
    name = str(run.get("name") or "run")
    secs = run.get("seconds")
    words, switches_from = env_args(env, manifest)
    args = " ".join(words)
    cmds = []

    explicit = run.get("command") or (doc.get("release") or {}).get("command")
    if explicit:
        return [{"cmd": str(explicit), "runner": None,
                 "why": "the record names this command itself",
                 "switches_from": "the record"}]

    runner = run.get("runner")
    if runner:
        cmds.append({"cmd": f"bench/{runner} {name}" + (f" {args}" if args else ""),
                     "runner": f"bench/{runner}",
                     "why": "runs[].runner names it; switches ride as VAR=value "
                            "args, the form bench.sh takes",
                     "switches_from": switches_from,
                     "runner_path": str(root / "bench" / str(runner))})

    profile = (doc.get("release") or {}).get("profile") or {}
    clashes = [k for k, v in SOAK_PIN_PROFILE.items()
               if k in profile and str(profile[k]).lower() != v]
    soak_shape = console is not None or (isinstance(secs, int) and secs >= 900)
    if not runner and soak_shape and not clashes:
        prefix = f"G1_SOAK_SECS={secs} " if (isinstance(secs, int) and secs != 1800) else ""
        why = (f"runs[].seconds is {secs}, a soak window" if secs is not None
               else "the run's shape says a soak")
        if console is not None:
            why += (f", and {rel(console, root)} — the soak runner's own console "
                    "capture — sits beside the log")
        else:
            why += "; no console capture found, so the runner is inferred from the window alone"
        why += "; the record does not name its runner"
        cmds.append({"cmd": f"{prefix}bench/g1-soak.sh {name}" + (f" {args}" if args else ""),
                     "runner": "bench/g1-soak.sh", "why": why,
                     "switches_from": switches_from})
    # A profile that contradicts the soak runner's pins keeps it off the
    # list; the warning for that lives in the run report, not the command.

    prefix = ""
    if (isinstance(secs, int) and secs != 150
            and not any(w.startswith("BENCH_SECS=") for w in words)):
        prefix = f"BENCH_SECS={secs} "
    why = ("the same in-world window through bench.sh alone (bench.sh reads "
           "BENCH_SECS from its environment; ab.sh uses exactly this form)")
    if secs is None:
        why = "bench.sh alone (the record does not say how long the window was)"
    cmds.append({"cmd": f"{prefix}bench/bench.sh {name}" + (f" {args}" if args else ""),
                 "runner": "bench/bench.sh", "why": why,
                 "switches_from": switches_from})
    return [c for c in cmds if c.get("cmd")]


def crosscheck_numbers(doc, run, root, log_path, console_path):
    """Best-effort: re-derive the record's numbers from the run's own
    surviving artifacts, with evidence.py's own patterns. A number whose
    source is gone is NOT-CHECKED, never failed: absence is not evidence."""
    out = []
    name = str(run.get("name") or "run")

    def add(field, record_value, artifact_value, status, source):
        out.append({"run": name, "field": field,
                    "record": None if record_value is None else str(record_value),
                    "artifact": artifact_value, "status": status, "source": source})

    console_text = console_path.read_text(errors="replace") if console_path else ""
    m = RE_NO_ROOM.search(console_text) if console_text else None
    rec = run.get("no_room")
    if rec is not None and m:
        art = f"{m.group(1)}/{m.group(2)}"
        add("no_room", rec, f"console 'no room {art} looks'",
            "OK" if str(rec) == art else "MISMATCH", rel(console_path, root))
    elif rec is not None:
        add("no_room", rec, None, "NOT-CHECKED",
            "no console capture on disk to re-read it from")

    if log_path is not None:
        try:
            log_text = log_path.read_text(errors="replace")
        except OSError:
            log_text = ""
        pairs = RE_CENSUS.findall(log_text)
    else:
        pairs = []
    if pairs:
        first, last = pairs[0][0], pairs[-1][0]
        for field in ("named_start_mb", "named_end_mb"):
            rec = run.get(field)
            if rec is not None:
                want = first if field == "named_start_mb" else last
                add(field, rec, f"log census first/last '{first} MB'..'{last} MB'",
                    "OK" if str(rec) == want else "MISMATCH", rel(log_path, root))
        memory = doc.get("memory") or {}
        if not memory.get("run") or memory.get("run") == name:
            rec = memory.get("baseline_mb")
            if rec is not None:
                add("memory.baseline_mb", rec, f"first census '{first} MB'",
                    "OK" if str(rec) == first else "MISMATCH", rel(log_path, root))
    else:
        for field in ("named_start_mb", "named_end_mb"):
            if run.get(field) is not None:
                add(field, run[field], None, "NOT-CHECKED",
                    "no census lines in the log on disk (or no log at all)")

    gone = [f for f in ("rc", "seconds", "fps_median", "ms_median", "kernel_errors")
            if run.get(f) is not None]
    if gone:
        add(",".join(gone), None, None, "NOT-CHECKED",
            "their sources (the soak's summary/dmon/kernel artifacts under /tmp) "
            "live outside the repo and are usually gone")
    rec = run.get("vram_peak_mb")
    if rec is not None:
        m = RE_CARD_PEAK.search(console_text) if console_text else None
        if m:
            add("vram_peak_mb", rec, None, "NOT-CHECKED",
                f"the console's card-memory line ('{m.group(0)}') is bench.sh's "
                "sampler, not the dmon peak the record holds; the dmon artifact "
                "is gone, so they are not compared")
        else:
            add("vram_peak_mb", rec, None, "NOT-CHECKED",
                "the dmon artifact that measured it is gone; nothing surviving "
                "re-measures the same thing")
    return out


def file_hash_entries(doc, run, log_path, root):
    """Hash checks for the files the record names, when it holds hashes."""
    entries = []
    want = run.get("log_sha256")
    if want and log_path is not None:
        got = sha256_file(log_path)
        entries.append({"file": rel(log_path, root), "want": str(want).lower(),
                        "got": got, "ok": got == str(want).lower()})
    for path_s, val in (doc.get("files") or {}).items():
        want = val.get("sha256") if isinstance(val, dict) else val
        if not want:
            continue
        p = Path(str(path_s))
        if not p.is_absolute():
            p = root / p
        if not p.is_file():
            entries.append({"file": rel(p, root), "want": str(want).lower(),
                            "got": None, "ok": False})
        else:
            got = sha256_file(p)
            entries.append({"file": rel(p, root), "want": str(want).lower(),
                            "got": got, "ok": got == str(want).lower()})
    return entries


def _verdict_display(doc, export):
    """The header's verdict: stated when the record states one (D1),
    derived from the gates when it predates the field."""
    if doc.get("verdict") is not None:
        return str(doc["verdict"])
    if export is not None and isinstance(doc.get("gates"), list):
        return f"not stated; derived {export.derive_verdict(doc['gates'])} from the gates"
    return "not stated"


def build_report(doc, root: Path, record_path: Path, mc, export, with_check: bool):
    """Everything both renderers print; one structure so --json and the
    plain text cannot drift apart."""
    record_dir = record_path.parent
    release = doc.get("release") or {}
    warnings: list[str] = []
    missing: list[str] = []
    if doc.get("schema") != RECORD_SCHEMA:
        warnings.append(f"the record's schema is {doc.get('schema')!r}, not "
                        f"{RECORD_SCHEMA}: field names and the export check assume /2")

    base_text = ""
    try:
        base_text = (root / "scripts" / "base.sh").read_text(errors="replace")
    except OSError:
        warnings.append("scripts/base.sh is unreadable: today's base pins cannot be checked")
    pins = parse_base_pins(base_text) if base_text else {}
    commit = release.get("commit")
    matching = sorted(n for n, c in pins.items()
                     if commit_matches(str(commit or ""), c)) if commit else []
    named_base = release.get("base") or release.get("build")
    if commit and not matching:
        warnings.append(f"today's scripts/base.sh pins no base at {commit} "
                        f"(pinned now: {', '.join(sorted(pins)) or 'none'})")
    if not named_base and len(matching) != 1:
        missing.append("release.base: the base NAME — release.commit "
                       f"({commit}) is shared by {len(matching)} bases"
                       if commit and matching else
                       "release.base: the base the arm ran (release.commit "
                       "names no pinnable commit at all)")
    launcher_commit = (release.get("launcher_commit") or release.get("runner_commit")
                       or release.get("git_head"))
    head = git_head(root) if launcher_commit else None
    if launcher_commit and head and not commit_matches(str(launcher_commit), head):
        warnings.append(f"the record was made at launcher rev {launcher_commit}; "
                        f"this tree is at {head}")

    runs_out = []
    for run in (doc.get("runs") or []):
        if not isinstance(run, dict):
            continue
        name = str(run.get("name") or "run")
        log_named = run.get("log")
        log_path, how = resolve_run_log(root, record_dir, log_named, name)
        manifest, manifest_source = None, None
        if log_path is not None:
            obj, _count, _err = mc.read_manifest(str(log_path))
            manifest, manifest_source = obj, (rel(log_path, root) if obj else None)
        env, env_source = record_env(doc, run)
        diffs = env_diffs(env, manifest, mc) if (env is not None and manifest) else []
        console = resolve_console(root, name)

        runner = run.get("runner")
        if runner and not (root / "bench" / str(runner)).is_file():
            warnings.append(f"runs[{name}].runner bench/{runner} does not exist in this tree")
        if log_named and log_path is None:
            warnings.append(f"runs[{name}].log {log_named!r} is on no disk path tried "
                            f"(the record's folder, the repo root, bench/, bench-<name>.log(.txt))")
        if env is not None and manifest is None and log_path is not None:
            warnings.append(f"runs[{name}] declares an env but its log carries no launch "
                            "manifest, so the declaration cannot be confirmed")
        profile = release.get("profile") or {}
        clashes = [k for k, v in SOAK_PIN_PROFILE.items()
                   if k in profile and str(profile[k]).lower() != v]
        if clashes and not runner:
            warnings.append(f"runs[{name}]: the record's profile contradicts the soak "
                            f"runner's pinned switches ({', '.join(clashes)}); "
                            "bench/g1-soak.sh is not offered for this run")

        commands = build_commands(doc, run, root, manifest, console, env, env_source)

        if env is None and manifest is None:
            note = ("no manifest-bearing log; the env is the record's only source — "
                    "and the record holds none")
        elif env is None:
            note = ("the record carries no env of its own; the manifest below is the "
                    "only env evidence this record's files hold")
        elif manifest is None:
            note = "no launch manifest in the log; the env above is the record's only source"
        else:
            drifts = [d for d in diffs if d["kind"] != "launch_only"]
            extras = [d for d in diffs if d["kind"] == "launch_only"]
            if drifts:
                note = f"record vs manifest: {len(drifts)} key(s) differ"
            elif extras:
                note = (f"record vs manifest: no differences; {len(extras)} launched "
                        "switch(es) the record does not list (informational)")
            else:
                note = "record vs manifest: no differences"

        runs_out.append({
            "name": name, "log_named": log_named,
            "log_resolved": rel(log_path, root) if log_path else None,
            "log_how": how, "console": rel(console, root) if console else None,
            "runner_file": (f"bench/{runner}" if runner else None),
            "runner_exists": ((root / "bench" / str(runner)).is_file() if runner else None),
            "manifest": manifest, "manifest_source": manifest_source,
            "record_env": env, "env_source": env_source,
            "differences": diffs, "env_note": note,
            "commands": commands,
            "numbers": crosscheck_numbers(doc, run, root, log_path, console),
            "hashes": file_hash_entries(doc, run, log_path, root),
        })
        if env is None and manifest is None and not run.get("command"):
            missing.append(f"runs[{name}].env (or runs[{name}].manifest): the arm's "
                           "exported switches — the pluto launch manifest line already "
                           "records exactly this")
        if not run.get("runner") and not run.get("command"):
            missing.append(f"runs[{name}].runner + its BENCH_* scene settings "
                           "(BENCH_WALK, BENCH_FULLSCREEN, BENCH_SHOTS_EVERY, ...): "
                           "runs[].seconds says how long, not which scene played")
        if not (run.get("log_sha256") or doc.get("files")):
            missing.append(f"runs[{name}].log_sha256 (a hash per named file): without "
                           "one, a changed number inside the record cannot be caught offline")
    if not launcher_commit:
        missing.append("release.launcher_commit: the launcher tree's rev that ran the "
                       "arm, so a moved runner can be warned about")

    report = {
        "schema": OUT_SCHEMA,
        "record": rel(record_path, root),
        "record_schema": doc.get("schema"),
        "generated_at": doc.get("generated_at"),
        "verdict": doc.get("verdict"),
        "verdict_display": _verdict_display(doc, export),
        "base": {
            "commit": commit, "commit_field": "release.commit",
            "pinned_today_by": matching,
            "pin_commit": pins.get(matching[0]) if matching else None,
            "named_base": named_base,
            "launcher_commit": launcher_commit, "current_head": head,
        },
        "release": {
            "name": release.get("name"), "driver": release.get("driver"),
            "kernel": release.get("kernel"), "gpu": release.get("gpu"),
            "profile": release.get("profile") or {},
        },
        "runs": runs_out,
        "warnings": warnings,
        "missing_fields": missing,
    }
    if with_check:
        report["check"] = run_check(doc, root, runs_out, export)
    return report


def run_check(doc, root, runs_out, export):
    """The offline verification block. unusable beats mismatch: a record
    that fails its own contract cannot be judged on files at all."""
    problems: list[str] = []
    unusable: list[str] = []
    era_note = None
    if export is None:
        unusable.append("bench/evidence-export.py could not be imported, so its "
                        "check() — the contract — could not run")
        complaints = []
    else:
        complaints = export.check(doc)
        # The app fixtures predate D1's top-level verdict: their verdict is
        # derived from the gates, not stated, and check() was written for
        # build()'s output. Tolerate exactly that era gap — and keep the
        # net for what the record DOES state: the memory block's verdict
        # follows the R5 gate row (evidence-export build()'s own rule), so
        # a changed gate status or memory verdict is still caught.
        if "verdict" not in doc and isinstance(doc.get("gates"), list):
            era_note = (f"the record predates the top-level verdict (D1); derived "
                        f"{export.derive_verdict(doc['gates'])} from the gates")
            complaints = [c for c in complaints
                          if c not in ("missing verdict",
                                       "verdict disagrees with the gates")]
            r5 = next((g for g in doc["gates"]
                       if isinstance(g, dict) and g.get("id") == "R5"), None)
            mem_v = (doc.get("memory") or {}).get("verdict")
            if r5 is not None and mem_v is not None:
                want = {"pass": "pass", "fail": "fail"}.get(r5.get("status"), "not_judged")
                if mem_v != want:
                    complaints.append(
                        f"memory.verdict {mem_v!r} disagrees with the R5 gate "
                        f"status {r5.get('status')!r}")
        unusable += complaints
    for r in runs_out:
        name = r["name"]
        if r["log_named"] and r["log_resolved"] is None:
            problems.append(f"runs[{name}].log {r['log_named']!r}: no such file "
                            "(and no bench-<name>.log(.txt) alias)")
        if r["runner_file"] and not r["runner_exists"]:
            problems.append(f"runs[{name}].runner {r['runner_file']} does not "
                            "exist in this tree")
        for d in r["differences"]:
            if d["kind"] == "absent_from_launch":
                problems.append(f"runs[{name}] env {d['key']}: declared "
                                f"'{d['record']}' but absent from the launch manifest")
            elif d["kind"] == "differs":
                problems.append(f"runs[{name}] env {d['key']}: record "
                                f"'{d['record']}' vs launched '{d['launched']}'")
        for n in r["numbers"]:
            if n["status"] == "MISMATCH":
                problems.append(f"runs[{name}].{n['field']}: record "
                                f"{n['record']} vs artifact {n['artifact']}")
        for h in r["hashes"]:
            if not h["ok"]:
                problems.append(f"hash mismatch for {h['file']}: record "
                                f"{h['want']}, file {h['got']}")
    verdict = "UNUSABLE" if unusable else ("MISMATCH" if problems else "OK")
    return {"contract": complaints, "era_note": era_note, "problems": problems,
            "files": [{"run": r["name"], "named": r["log_named"],
                       "resolved": r["log_resolved"], "how": r["log_how"]}
                      for r in runs_out],
            "verdict": verdict, "exit": {"OK": 0, "MISMATCH": 1, "UNUSABLE": 2}[verdict]}


def render_plain(rep, root) -> str:
    L = []
    L.append(f"reproduce: {rep['record']} — schema {rep['record_schema']}, "
             f"generated {rep.get('generated_at')}, verdict {rep.get('verdict_display')}")
    L.append("  (this tool runs nothing; the commands below are printed, not executed)")
    b = rep["base"]
    L.append("")
    L.append("base / build")
    if b["commit"]:
        if b["pinned_today_by"]:
            L.append(f"  {b['commit_field']} {b['commit']} — pinned today by "
                     f"{', '.join(b['pinned_today_by'])} ({b['pin_commit']})")
            if not b["named_base"] and len(b["pinned_today_by"]) > 1:
                L.append(f"  the record does not name the base itself: which of those "
                         f"{len(b['pinned_today_by'])} builds ran is not in the record")
        else:
            L.append(f"  {b['commit_field']} {b['commit']} — no base in today's "
                     "scripts/base.sh pins that commit (see warnings)")
    else:
        L.append("  the record holds no base pin at all (release.commit is absent)")
    if b["named_base"]:
        L.append(f"  release.base names: {b['named_base']}")
    L.append(f"  launcher rev: {b['launcher_commit'] or 'not in the record'}"
             + (f" (this tree: {b['current_head']})" if b["current_head"] else ""))
    r = rep["release"]
    strip = "; ".join(f"{k} {v}" for k, v in (
        ("release", r["name"]), ("driver", r["driver"]),
        ("kernel", r["kernel"]), ("gpu", r["gpu"])) if v)
    L.append(f"  {strip or 'release: not in the record'}")
    prof = ", ".join(f"{k}={v}" for k, v in sorted(r["profile"].items()))
    if prof:
        L.append(f"  profile: {prof}")
    for run in rep["runs"]:
        L.append("")
        L.append(f"run {run['name']}")
        if run["record_env"] is not None:
            env = ", ".join(f"{k}={run['record_env'][k]}" for k in sorted(run["record_env"]))
            L.append(f"  env ({run['env_source']}): {env}")
        else:
            L.append("  env: the record carries no env of its own "
                     f"({rep['record_schema']} has no switch list)")
        if run["log_named"]:
            if run["log_resolved"]:
                how = ("as named" if run["log_how"] == "named"
                       else "the runners' bench-<name>.log form")
                L.append(f"  log named: {run['log_named']} -> {run['log_resolved']} ({how})")
            else:
                L.append(f"  log named: {run['log_named']} — not on disk under that "
                         "name or any runner form (bench-<name>.log, bench-<name>.log.txt)")
        if run["manifest"] is not None:
            m = run["manifest"]
            L.append(f"  launch manifest ({run['manifest_source']}): build={m.get('build')} "
                    f"backend={m.get('backend')} exe={m.get('exe')}, "
                    f"{len(m.get('env') or {})} switches")
        elif run["log_resolved"]:
            L.append(f"  launch manifest: none in {run['log_resolved']}")
        L.append(f"  {run['env_note']}")
        for d in run["differences"]:
            if d["kind"] == "launch_only":
                L.append(f"    launched but not declared in the record: {d['key']}={d['launched']}")
            elif d["kind"] == "absent_from_launch":
                L.append(f"    {d['key']}: declared '{d['record']}', absent from the launch")
            else:
                L.append(f"    {d['key']}: record '{d['record']}', launched '{d['launched']}'")
        L.append("  commands (today's runners, from the repo root; NOT executed):")
        for i, c in enumerate(run["commands"], 1):
            L.append(f"    {i}) {c['cmd']}")
            L.append(f"       why: {c['why']}")
            if c["switches_from"]:
                L.append(f"       switches from: {c['switches_from']}")
            else:
                L.append("       arm switches: UNKNOWN from this record "
                         "(no env, no manifest, no VAR=value list)")
        if run["log_resolved"]:
            L.append("  note: bench.sh truncates bench-<name>.log(.txt): re-running under "
                     "the same name overwrites the log this record points at — copy it "
                     "aside first if the original evidence must stay")
    L.append("")
    L.append("warnings")
    if rep["warnings"]:
        for w in rep["warnings"]:
            L.append(f"  - {w}")
    else:
        L.append("  none: the pin the record names is still today's, and every runner "
                 "file it names exists (the record holds no hashes, so only presence "
                 "could be verified)")
    if rep["missing_fields"]:
        L.append("")
        L.append(f"fields {rep['record_schema']} would need to rebuild the command exactly")
        for f in rep["missing_fields"]:
            L.append(f"  - {f}")
    return "\n".join(L)


def render_check(rep) -> str:
    c = rep["check"]
    L = [f"reproduce --check: {rep['record']}"]
    L.append("  contract (bench/evidence-export.py check): "
             + ("OK" if not c["contract"] else f"{len(c['contract'])} complaint(s):"))
    if not c["contract"] and c.get("era_note"):
        L.append(f"    ({c['era_note']})")
    for x in c["contract"]:
        L.append(f"    - {x}")
    L.append("  files:")
    for f in c["files"]:
        if f["resolved"]:
            how = "as named" if f["how"] == "named" else "alias bench-<name>.log"
            L.append(f"    runs[{f['run']}].log {f['named']!r} -> {f['resolved']} ({how}) — exists")
        else:
            L.append(f"    runs[{f['run']}].log {f['named']!r} — MISSING "
                     "(no file of that name; the <name>.out alias found no bench-<name>.log)")
    for run in rep["runs"]:
        if run["runner_file"]:
            L.append(f"    runs[{run['name']}].runner {run['runner_file']} — "
                     + ("exists" if run["runner_exists"] else "MISSING"))
    L.append("  manifest vs env:")
    for run in rep["runs"]:
        drifts = [d for d in run["differences"] if d["kind"] != "launch_only"]
        if run["record_env"] is None and run["manifest"] is None:
            L.append(f"    runs[{run['name']}]: no manifest, no env in the record — "
                     "nothing to compare")
        elif not drifts and (run["record_env"] is not None or run["manifest"] is not None):
            L.append(f"    runs[{run['name']}]: "
                     + (run["env_note"] if "no differences" in run["env_note"]
                        else "nothing to compare" if run["manifest"] is None
                        else "no differences"))
        else:
            L.append(f"    runs[{run['name']}]: DRIFT")
            for d in drifts:
                L.append(f"      {d['key']}: record '{d['record']}' vs launched '{d['launched']}'")
    L.append("  numbers vs the run's own artifacts (best effort):")
    any_numbers = False
    for run in rep["runs"]:
        for n in run["numbers"]:
            any_numbers = True
            if n["status"] == "OK":
                L.append(f"    runs[{n['run']}].{n['field']}: {n['record']} == "
                        f"{n['artifact']} — OK ({n['source']})")
            elif n["status"] == "MISMATCH":
                L.append(f"    runs[{n['run']}].{n['field']}: {n['record']} vs "
                        f"{n['artifact']} — MISMATCH ({n['source']})")
            else:
                L.append(f"    runs[{n['run']}].{n['field']}: NOT-CHECKED — {n['source']}")
    if not any_numbers:
        L.append("    nothing on disk to re-derive from")
    pin_note = ("matches today's scripts/base.sh ("
                + ", ".join(rep["base"]["pinned_today_by"]) + ")"
                if rep["base"]["pinned_today_by"]
                else "no matching pin today")
    L.append(f"  base pin (informational): {pin_note}")
    hashes = [h for run in rep["runs"] for h in run["hashes"]]
    if hashes:
        L.append("  hashes: " + "; ".join(
            f"{h['file']} {'OK' if h['ok'] else 'MISMATCH'}" for h in hashes))
    else:
        L.append("  hashes: the record holds none — a changed number inside it cannot "
                 "be caught offline")
    if rep["warnings"]:
        L.append("  warnings:")
        for w in rep["warnings"]:
            L.append(f"    - {w}")
    L.append(f"  VERDICT: {c['verdict']} (exit {c['exit']})")
    return "\n".join(L)


def main(argv: list[str]) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(
        description="Print the command that would re-run a published "
                    "measurement; never run it.")
    ap.add_argument("record", nargs="?", help="a pluto.evidence/2 record "
                    "(JSON or the evidence.js wrapper)")
    ap.add_argument("--check", action="store_true",
                    help="offline verification; exit 0 ok / 1 mismatch / 2 unusable")
    ap.add_argument("--json", action="store_true",
                    help=f"one JSON object, schema {OUT_SCHEMA}")
    ap.add_argument("--root", default=str(here.parent),
                    help="the repo root (default: this script's parent)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)

    if a.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(_ReproduceSelfTest)
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1
    if not a.record:
        ap.error("RECORD.json is required (or --self-test)")

    root = Path(a.root).resolve()
    record_path = Path(a.record)
    if not record_path.is_absolute():
        record_path = (Path.cwd() / record_path)
    mc = _load_module(here / "manifest_check.py", "pluto_manifest_check")
    export = _load_module(here / "evidence-export.py", "pluto_evidence_export")
    if mc is None:
        print("reproduce: bench/manifest_check.py could not be imported", file=sys.stderr)
        return 2

    doc, err = load_record(record_path)
    if err is not None:
        print(f"reproduce: {a.record}: {err}")
        return 2
    if not isinstance(doc.get("release"), dict) and not isinstance(doc.get("runs"), list):
        print(f"reproduce: {a.record}: no 'release' and no 'runs' — nothing to reproduce")
        return 2

    rep = build_report(doc, root, record_path, mc, export, with_check=a.check)
    if a.json:
        print(json.dumps(rep, indent=2))
    elif a.check:
        print(render_check(rep))
    else:
        print(render_plain(rep, root))
    if a.check:
        return rep["check"]["exit"]
    return 0


class _ReproduceSelfTest(unittest.TestCase):
    """Offline, on the repo's own fixtures and synthetic records: a good
    record passes --check, one changed value fails, a record with no
    manifest-bearing log still gets its command, and manifest drift is
    flagged. Nothing here launches anything."""

    ROOT = Path(__file__).resolve().parent.parent
    FIX_FAIL = ROOT / "bench" / "fixtures" / "fixture-fail.json"
    FIX_PASS = ROOT / "bench" / "fixtures" / "fixture-pass.json"

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.td = Path(self._td.name)

    def _cli(self, *args) -> tuple[int, str]:
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main([str(x) for x in args])
        return rc, buf.getvalue()

    def _copy(self, src: Path, name="rec.json", **changes) -> Path:
        doc = json.loads(src.read_text())
        for k, v in changes.items():
            if k == "gate":
                for g in doc["gates"]:
                    if g["id"] == v[0]:
                        g["status"] = v[1]
            else:
                doc[k] = v
        p = self.td / name
        p.write_text(json.dumps(doc, indent=1))
        return p

    def _synth_log(self, env, build="pluto-nvidia-g1b", name="arm.log.txt") -> Path:
        obj = {"schema": "pluto.launch/1", "build": build, "backend": "pluto-nvidia",
               "exe": "pluto.exe", "env": dict(env)}
        p = self.td / name
        p.write_text("1.0 fps, 50.0 ms/frame\npluto launch manifest: "
                     + json.dumps(obj, separators=(",", ":")) + "\n")
        return p

    def _synth_record(self, log_name, env=None, commit=None, name="synth.json") -> Path:
        doc = json.loads(self.FIX_FAIL.read_text())
        doc["runs"][0]["log"] = log_name
        if env is not None:
            doc["runs"][0]["env"] = env
        if commit:
            doc["release"]["commit"] = commit
        p = self.td / name
        p.write_text(json.dumps(doc, indent=1))
        return p

    def test_load_json_and_wrapper(self):
        doc, err = load_record(self.FIX_FAIL)
        self.assertIsNone(err)
        self.assertEqual(doc["schema"], "pluto.evidence/2")
        wrap = self.td / "wrap.js"
        wrap.write_text("/* comment */\nwindow.EVIDENCE = "
                        + json.dumps(doc) + ";\n")
        doc2, err2 = load_record(wrap)
        self.assertIsNone(err2)
        self.assertEqual(doc2["runs"][0]["name"], doc["runs"][0]["name"])
        rc, out = self._cli(wrap)
        self.assertEqual(rc, 0)
        self.assertIn("bench/bench.sh", out)

    def test_base_pins_parsed(self):
        pins = parse_base_pins((self.ROOT / "scripts" / "base.sh").read_text())
        self.assertGreaterEqual(len(pins), 4)
        self.assertIn("pluto-nvidia", pins)
        self.assertIn("protonida", pins)
        for commit in pins.values():
            self.assertRegex(commit, r"^[0-9a-f]{40}$")

    def test_good_fixture_passes_check(self):
        if not (self.ROOT / "bench" / "bench-release-soak1e.log").is_file():
            self.skipTest("the fixture's log artifacts are not on disk "
                          "(bench/ logs are untracked)")
        rc, out = self._cli(self.FIX_FAIL, "--check")
        self.assertEqual(rc, 0, out)
        self.assertIn("VERDICT: OK (exit 0)", out)
        self.assertIn("'release-soak1e.out' -> bench/bench-release-soak1e.log "
                      "(alias bench-<name>.log)", out)

    def test_tampered_verdict_is_unusable(self):
        rec = self._copy(self.FIX_FAIL, verdict="PASS")
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 2, out)
        self.assertIn("UNUSABLE", out)

    def test_tampered_gate_status_is_unusable(self):
        rec = self._copy(self.FIX_FAIL, gate=("R5", "pass"))
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 2, out)

    def test_tampered_log_name_is_mismatch(self):
        doc = json.loads(self.FIX_FAIL.read_text())
        doc["runs"][0]["log"] = "gone.out"
        rec = self.td / "gone.json"
        rec.write_text(json.dumps(doc))
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 1, out)
        self.assertIn("MISSING", out)

    def test_tampered_number_is_mismatch(self):
        console = self.ROOT / "bench" / "soak-release-soak1e-console.log"
        if not console.is_file():
            self.skipTest("the fixture's console capture is not on disk")
        doc = json.loads(self.FIX_FAIL.read_text())
        doc["runs"][0]["no_room"] = "1/343"
        rec = self.td / "num.json"
        rec.write_text(json.dumps(doc))
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 1, out)
        self.assertIn("MISMATCH", out)

    def test_no_manifest_prints_command_and_record_only_env(self):
        rc, out = self._cli(self.FIX_PASS)
        self.assertEqual(rc, 0, out)
        self.assertIn("bench/bench.sh fixture-cold", out)
        self.assertIn("the record's only source", out)
        self.assertIn("arm switches: UNKNOWN from this record", out)
        self.assertIn("not executed", out)

    def test_manifest_drift_flagged_and_check_fails(self):
        log = self._synth_log({"PLUTO_TEXTURE_MAX": "1024", "PLUTO_SEND_WB": "1",
                               "PLUTO_INPUT_FILE": "Z:\\old\\keys.txt",
                               "PLUTO_KEYS_FILE": "Z:\\old\\keys.txt"})
        rec = self._synth_record(log.name, env={"PLUTO_TEXTURE_MAX": "0"})
        rc, out = self._cli(rec)
        self.assertEqual(rc, 0, out)
        self.assertIn("PLUTO_TEXTURE_MAX: record '0', launched '1024'", out)
        self.assertIn("launched but not declared in the record: PLUTO_SEND_WB=1", out)
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 1, out)
        self.assertIn("PLUTO_TEXTURE_MAX: record '0' vs launched '1024'", out)

    def test_manifest_match_passes_and_command_carries_switches(self):
        log = self._synth_log({"PLUTO_TEXTURE_MAX": "1024", "PLUTO_SEND_WB": "1",
                               "PLUTO_INPUT_FILE": "Z:\\old\\keys.txt",
                               "PLUTO_KEYS_FILE": "Z:\\old\\keys.txt"})
        rec = self._synth_record(log.name,
                                 env={"PLUTO_TEXTURE_MAX": "1024",
                                      "PLUTO_SEND_WB": "1"},
                                 name="match.json")
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 0, out)
        rc, out = self._cli(rec)
        self.assertIn("PLUTO_BUILD=pluto-nvidia-g1b", out)
        self.assertIn("PLUTO_SEND_WB=1", out)
        # printed as env evidence, but never inside a command line
        self.assertIn("launched but not declared in the record: PLUTO_INPUT_FILE", out)
        cmd_lines = [l for l in out.splitlines() if l.strip().startswith(("1)", "2)"))]
        self.assertTrue(cmd_lines)
        for line in cmd_lines:
            self.assertNotIn("PLUTO_INPUT_FILE", line)
            self.assertNotIn("PLUTO_KEYS_FILE", line)
        self.assertIn("record vs manifest: no differences", out)

    def test_unknown_commit_warns(self):
        rec = self._synth_record("gone.out", commit="deadbeefdead")
        rc, out = self._cli(rec)
        self.assertEqual(rc, 0, out)
        self.assertIn("no base in today's scripts/base.sh pins that commit", out)

    def test_named_missing_runner_warns_and_fails_check(self):
        rec = self._synth_record("gone.out", name="runner.json")
        doc = json.loads(rec.read_text())
        doc["runs"][0]["runner"] = "no-such-runner.sh"
        rec.write_text(json.dumps(doc))
        rc, out = self._cli(rec)
        self.assertIn("does not exist in this tree", out)
        rc, out = self._cli(rec, "--check")
        self.assertEqual(rc, 1, out)  # the missing log, and the missing runner file

    def test_unloadable_records(self):
        junk = self.td / "junk.json"
        junk.write_text("this is not json")
        self.assertEqual(self._cli(junk)[0], 2)
        self.assertEqual(self._cli(junk, "--check")[0], 2)
        arr = self.td / "arr.json"
        arr.write_text("[1, 2]")
        self.assertEqual(self._cli(arr, "--check")[0], 2)

    def test_json_output(self):
        rc, out = self._cli(self.FIX_PASS, "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["schema"], "pluto.reproduce/1")
        rc, out = self._cli(self.FIX_PASS, "--check", "--json")
        self.assertEqual(rc, 1)
        data = json.loads(out)
        self.assertEqual(data["check"]["exit"], 1)
        self.assertEqual(data["check"]["verdict"], "MISMATCH")

    def test_crosscheck_matches_the_real_fixture(self):
        console = self.ROOT / "bench" / "soak-release-soak1e-console.log"
        logtxt = (self.ROOT / "bench" / "bench-release-soak1e.log.txt")
        if not (console.is_file() and logtxt.is_file()):
            self.skipTest("the fixture's artifacts are not on disk")
        doc = json.loads(self.FIX_FAIL.read_text())
        numbers = crosscheck_numbers(doc, doc["runs"][0], self.ROOT, logtxt, console)
        by_field = {n["field"]: n for n in numbers}
        self.assertEqual(by_field["no_room"]["status"], "OK")
        self.assertEqual(by_field["named_start_mb"]["status"], "OK")
        self.assertEqual(by_field["named_end_mb"]["status"], "OK")
        self.assertEqual(by_field["memory.baseline_mb"]["status"], "OK")
        self.assertEqual(by_field["vram_peak_mb"]["status"], "NOT-CHECKED")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
