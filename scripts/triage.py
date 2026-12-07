#!/usr/bin/env python3
"""triage.py: say what a failed Pluto Launcher launch was and what to do.

Reads a game log, a `./play.sh --report` file and/or a kernel journal excerpt
(`journalctl -k -b -o short-iso`). Classifies every known failure into one
named finding with a cause in plain words, the matched evidence line, a fix
and a link to docs/troubleshooting.md.

The signature table is built from this repo's evidence (the gate record gates G0 and
M0, board/facts, team/lessons.md, scripts/faults.py and the launcher's own
refusal messages). Kernel/driver lines are classified by importing
scripts/faults.py, so the two tools cannot drift into different taxonomies.

    scripts/triage.py play.log --report report-<time>.txt --journal kernel.txt
    journalctl -k -b -o short-iso | scripts/triage.py play.log --journal -
    scripts/triage.py --doc            # the table in docs/troubleshooting.md
    scripts/triage.py --json ...       # same findings for a tool

Exit: 0 nothing found, 1 a finding (including "no known signature"),
2 an input could not be read. Standard library only; `python3 -I` safe.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "pluto.triage/1"
DOC_PATH = "docs/troubleshooting.md"

# The modes scripts/presets.sh refuses (F-0088): native AA through either path
# and FSR balanced/performance/ultra performance.
CRASH_MODES = frozenset({
    "dlss-dlaa", "fsr-dlaa", "fsr-balanced",
    "fsr-performance", "fsr-ultraperformance",
})
FSR_GOOD_RES = frozenset({"720-1080", "1080"})

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_SETTING_RX = re.compile(r"^\s*(PLUTO_[A-Z0-9_]+)=(\S.*?)\s*$")
# A line that looks like a failure, for the unknown fallback and to keep
# settings-only signatures from firing on a report of a healthy session.
_ROUTINE_RX = re.compile(r"^(?:\S+\s+(?:INFO|DEBUG|TRACE|WARN)\s|info:|warn:|fixme:|trace:|\s*bound\s)")
_FAILURE_RX = re.compile(
    r"\b(?:error|fatal|fail(?:ed|ure)?|crash(?:ed|es)?|assert(?:ion)?|"
    r"exception|panic|abort(?:ed)?|segfault|refus(?:ed|es)|denied|"
    r"cannot|can't|could not|not found|missing|timed out|timeout|"
    r"divide by zero|breakpoint|device removed|out of memory|"
    r"rc[=: ]?[1-9]|exit(?:ed)? (?:with )?(?:code )?[1-9])\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Input:
    kind: str          # log | report | journal | stdin
    text: str


@dataclass(frozen=True)
class Setting:
    value: str
    kind: str
    lineno: int
    raw: str


@dataclass(frozen=True)
class Signature:
    sid: str
    symptom: str
    cause: str
    fix: str
    source: str
    patterns: tuple[str, ...] = ()
    fault_classes: tuple[str, ...] = ()
    settings_rule: str = ""
    # Where evidence is looked for first. Kernel lines prefer the journal.
    find_in: tuple[str, ...] = ("log", "report", "journal")


@dataclass(frozen=True)
class Finding:
    sig: Signature
    evidence: str
    kind: str
    lineno: int


# --- the one table ---------------------------------------------------------
# Order is the order of the docs table and of the report. Every claim here
# names the fact or file that established it.
SIGNATURES: list[Signature] = [
    Signature(
        "out-of-card-memory",
        "Card memory ran full (NV_ERR_NO_MEMORY, ctxBufPoolReserve, NVKMS sysmem fallback or GspRmAlloc failed)",
        "The card's memory filled. At 4K output on a 12 GB card about 4 GB outside our own accounting grows until the card is full (F-0111); the driver then refuses allocations and the game stalls.",
        "Close other GPU programs and relaunch; Avoid 4K output on a 12 GB card until 4K is hidden (F-0111). After this the driver is in a faulted state: reboot before playing again.",
        "the gate record G0; board/facts/F-0111.md; team/lessons.md 2026-12-01; scripts/faults.py (nv-err, ctx-buf-pool, nvkms-sysmem)",
        fault_classes=("nv-err", "ctx-buf-pool", "nvkms-sysmem"),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "xid-13",
        "Xid 13: a GPU program faulted (access out of range)",
        "A GPU program made an access out of range. On record with ray tracing on and from the old unscrolled window (fixed).",
        "Play without ray tracing (no PLUTO_RT=1). If it repeats, reboot before playing again.",
        "board/facts/F-0028.md, F-0029.md; scripts/faults.py (xid-13)",
        fault_classes=("xid-13",),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "xid-31",
        "Xid 31: a GPU memory-page fault (FAULT_PDE)",
        "An MMU page fault; on record as intermittent startup spikes under card-memory pressure.",
        "Close other GPU programs; try PLUTO_VRAM_BUDGET_MB=7000. Reboot before playing again.",
        "team/lessons.md 2026-12-01; play.sh; scripts/faults.py (xid-31)",
        fault_classes=("xid-31",),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "xid-32",
        "Xid 32: invalid pushbuffer entry (startup device removal)",
        "The recurring startup device removal about 3 s after launch; seen on several boots and drivers. No guard toggle fixed it (F-0075, F-0077).",
        "The driver is in a faulted state: reboot before playing again; retrying on the same boot tends to fault again.",
        "board/facts/F-0070.md..F-0078.md; F-0075.md; F-0077.md; scripts/faults.py (xid-32)",
        fault_classes=("xid-32",),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "xid-109",
        "Xid 109: GPU hang (CTX SWITCH TIMEOUT)",
        "The GPU context did not switch; on record it left the screen black.",
        "Reboot before playing again; then try PLUTO_WATER_TILES=0.",
        "board/facts/F-0077.md; play.sh; scripts/faults.py (xid-109)",
        fault_classes=("xid-109",),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "xid-other",
        "Another GPU Xid number",
        "The driver reported a GPU error whose number has no specific entry in this repo's table.",
        "Reboot before playing again, and attach this report to an issue so this error number gets a class.",
        "scripts/faults.py (xid-69, xid-other); team/lessons.md 2026-12-01",
        fault_classes=("xid-69", "xid-other"),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "device-removed",
        "The game lost its D3D12 device (0x887A0005)",
        "The D3D12 device went away; fatal even when the kernel journal shows no Xid of its own.",
        "Reboot before playing again, and attach this report with the kernel journal (journalctl -k -b) to an issue.",
        "board/facts/F-0075.md; scripts/faults.py (device-removed)",
        fault_classes=("device-removed",),
        find_in=("log", "journal", "report"),
    ),
    Signature(
        "oom-kill",
        "The kernel OOM killer ended a process",
        "Host RAM, not card memory, ran out.",
        "Close other programs; check RAM and swap (R5, F-0069); on a small host cap RAM (I-0039).",
        "play.sh; bench/long-run.sh; board/facts/F-0069.md (R5); scripts/faults.py (oom-kill)",
        fault_classes=("oom-kill",),
        find_in=("journal", "log", "report"),
    ),
    Signature(
        "mangohud-overlay",
        "The MangoHud overlay was loaded",
        "Every fault log on record loaded the MangoHud overlay and none without it did; the mechanism is unknown (the gate record M0), so the overlay is a suspect in startup faults, not a proven cause.",
        "Run without the overlay: launch without ./play.sh --hud and with PLUTO_HUD=0. Keep it out of scored and gate runs until the M0 forward check has run.",
        "the gate record G0 and M0; docs/reviews/2026-12-05-m0-overlay-free-gate.md; play.sh",
        patterns=(r"(?-i:\bMANGOHUD\b)",),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "missing-d3dcompiler",
        "Microsoft's d3dcompiler_47.dll is missing or too old",
        "The launcher's own shaders need Microsoft's compiler next to the exe; without it the build cannot start.",
        "Run ./setup.sh, or copy d3dcompiler_47.dll from a Windows install's System32 to ~/.local/share/pluto and set D3DCOMPILER_47 to that path.",
        "scripts/base.sh; scripts/doctor.sh",
        patterns=(
            r"needs Microsoft's d3dcompiler_47\.dll",
            r"d3dcompiler_47\.dll(?: at [^\n]*)? is (?:missing|too old)",
            r"d3dcompiler_47\.dll missing",
        ),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "missing-streamline",
        "NVIDIA Streamline/DLSS files are missing",
        "DLSS was asked for but Streamline's interposer and DLSS plugins are not installed; this launch runs without DLSS.",
        "Run ./setup.sh or scripts/streamline.sh, then relaunch. Without the files use PLUTO_UPSCALER=title.",
        "run.sh (DLSS needs NVIDIA's Streamline files); scripts/streamline.sh",
        patterns=(
            r"DLSS needs NVIDIA's Streamline files",
            r"Streamline files are not in",
            r"streamline\.sh: files missing",
        ),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "missing-vkd3d",
        "vkd3d-proton master is missing",
        "The pinned vkd3d-proton build was not fetched; Proton's own build recurses on the title's BVH walks and pipelines stop being made.",
        "Reconnect and run ./setup.sh (or ./update.sh --vkd3d), then relaunch.",
        "run.sh (vkd3d-proton master is missing); scripts/vkd3d-proton-master.sh",
        patterns=(r"vkd3d-proton master is missing",),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "upscaler-crash-mode",
        "An upscaler mode that crashes the title at load is selected",
        "The title crashes at load in native AA through either path (DLSS or FSR dlaa) and in FSR balanced, performance and ultra performance (F-0088).",
        "Use dlss-quality, dlss-balanced or dlss-performance on NVIDIA, or title. The launcher refuses the crashing modes (scripts/presets.sh); the GUI hides them.",
        "board/facts/F-0088.md, F-0094.md; scripts/presets.sh (preset_crash_modes); gui/play_state.py",
        patterns=(r"crashes at load in this mode",),
        settings_rule="upscaler-crash",
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "divide-by-zero-at-load",
        "The title stopped on an integer divide by zero (exception 0xc0000094)",
        "On record this is the title's FSR upscaler path dividing by zero at load: FSR at a scene larger than 1280x720, or a crashing upscaler mode (F-0088, F-0097).",
        "Pick title, dlss-quality, dlss-balanced or dlss-performance; with FSR keep the 720-1080 profile. If none of those was selected, attach this report to an issue.",
        "board/facts/F-0088.md, F-0097.md",
        patterns=(r"unhandled exception 0xc0000094",),
        find_in=("log", "report"),
    ),
    Signature(
        "fsr-resolution",
        "The title's FSR path is used at an output larger than 1280x720",
        "The FSR path survives only a 1280x720 scene; at 1080-1440 and 4k it divides by zero at load (F-0097).",
        "Use PLUTO_RES=720-1080 or 1080 with FSR quality, or switch to DLSS quality/balanced/performance on NVIDIA; 4k on NVIDIA defaults to dlss-quality.",
        "board/facts/F-0097.md, F-0094.md; scripts/presets.sh (preset_fsr_res)",
        patterns=(r"FSR path crashes at load at this size",),
        settings_rule="fsr-resolution",
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "no-display",
        "No graphical session (DISPLAY is not set)",
        "A boot service or SSH shell has no display; the layer cannot fit a window and the title asserts at System Init.",
        "Launch from the desktop, or from a terminal inside the graphical session.",
        "run.sh (not starting: DISPLAY is not set)",
        patterns=(r"DISPLAY is not set", r"there is no graphical session"),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "no-nvidia-card",
        "No NVIDIA card, or an AMD card",
        "The launcher is tuned for one NVIDIA card; AMD support is experimental and untested.",
        "Run on the NVIDIA PC. To try AMD anyway: PLUTO_EXPERIMENTAL_AMD=1 ./play.sh (nothing is measured there); see docs/gpu-profiles.md.",
        "run.sh (no NVIDIA card found; this is an AMD card); docs/gpu-profiles.md",
        patterns=(r"no NVIDIA card found", r"this is an AMD card"),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "game-running",
        "The game, or a shader warm, is already running",
        "One game at a time: the running session or warm holds the card.",
        "Wait for it, or end it with ./play.sh --stop.",
        "run.sh (a warm or the game is already running); play.sh (the game is already running)",
        patterns=(r"a warm or the game is already running", r"the game is already running"),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "game-not-found",
        "The game was not found",
        "No game path is saved, or the saved path no longer exists.",
        "Run ./setup.sh and point it at the installed game.",
        "play.sh (Where is the game? Run ./setup.sh)",
        patterns=(r"was not found\. Where is the game", r"Where is the game\? Run \./setup\.sh"),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "save-busy",
        "A save copy or restore was refused because the game is running",
        "The title writes its saves when it closes, so a copy taken while it runs is a half-written one.",
        "Quit the game (./play.sh --stop), then rerun scripts/saves.sh backup or restore.",
        "scripts/saves.sh",
        patterns=(r"the game is running; quit it first", r"A copy is refused while the game is running"),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "feature-needs-nvidia-build",
        "PLUTO_RT or PLUTO_QUALITY was used on a build that does not have it",
        "The ray tracing and quality switches exist only in the pluto-nvidia builds.",
        "Use PLUTO_BUILD=pluto-nvidia (the default) or drop the switch; see docs/gpu-profiles.md.",
        "run.sh (PLUTO_QUALITY is for the pluto-nvidia builds; PLUTO_RT=1 is for the pluto-nvidia builds)",
        patterns=(r"is for the pluto-nvidia builds",),
        find_in=("log", "report", "journal"),
    ),
    Signature(
        "rt-needs-10gb",
        "PLUTO_RT=1 was asked for on a card under 10 GB",
        "Ray tracing needs about 0.7-1.8 GB more card memory; the launcher refuses it under 10 GB.",
        "Play without ray tracing (PLUTO_RT=0), or use a card of 10 GB or more.",
        "run.sh (PLUTO_RT=1 needs a card of 10 GB or more); docs/reviews/2026-12-05-rt-plan.md",
        patterns=(r"PLUTO_RT=1 needs a card of 10 GB or more",),
        find_in=("log", "report", "journal"),
    ),
]

_COMPILED = {
    s.sid: tuple(re.compile(p, re.IGNORECASE) for p in s.patterns)
    for s in SIGNATURES
}


# --- helpers ---------------------------------------------------------------
def home_dirs() -> tuple[str, str]:
    home = str(Path.home())
    wine = home.replace("/", "\\")
    return home, wine


def scrub(text: str) -> str:
    """One line, colour codes gone, the user's home folder shown as ~."""
    text = _ANSI.sub("", text).strip()
    home, wine = home_dirs()
    if home and home != "/":
        text = text.replace(home, "~")
    if wine and wine != "\\":
        text = text.replace(wine, "~")
    return text


def short(text: str, limit: int = 300) -> str:
    text = scrub(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def load_faults():
    """scripts/faults.py, loaded by path so `python3 -I` still works."""
    path = ROOT / "scripts" / "faults.py"
    spec = importlib.util.spec_from_file_location("_pluto_faults", path)
    if spec is None or spec.loader is None:
        raise OSError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    # dataclasses looks its module up in sys.modules while the module executes
    # (Python 3.14), so register it first as a normal import would.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def parse_settings(inputs: dict[str, Input]) -> dict[str, Setting]:
    out: dict[str, Setting] = {}
    for kind in ("log", "report", "journal"):
        inp = inputs.get(kind)
        if inp is None:
            continue
        for lineno, line in enumerate(inp.text.splitlines(), 1):
            m = _SETTING_RX.match(_ANSI.sub("", line))
            if m:
                out[m.group(1)] = Setting(m.group(2), kind, lineno, line.strip())
    return out


INPUTS_ORDER = ("log", "report", "journal")


def evidence_order(sig: Signature) -> list[str]:
    order = [k for k in sig.find_in if k in INPUTS_ORDER]
    return order + [k for k in INPUTS_ORDER if k not in order]


# --- settings-derived signatures ------------------------------------------
def rule_upscaler_crash(settings: dict[str, Setting]) -> Setting | None:
    up = settings.get("PLUTO_UPSCALER")
    if up is not None and up.value in CRASH_MODES:
        return up
    mode = settings.get("PLUTO_DLSS_MODE")
    if mode is None:
        return None
    if settings.get("PLUTO_DLSS", Setting("", "", 0, "")).value == "1" and mode.value == "dlaa":
        return mode
    if settings.get("PLUTO_FSR_PATH", Setting("", "", 0, "")).value == "1" \
            and mode.value in {"dlaa", "balanced", "performance", "ultraperformance"}:
        return mode
    return None


def rule_fsr_resolution(settings: dict[str, Setting]) -> Setting | None:
    res = settings.get("PLUTO_RES")
    if res is None or res.value in FSR_GOOD_RES:
        return None
    fsr = settings.get("PLUTO_FSR_PATH")
    up = settings.get("PLUTO_UPSCALER")
    if (fsr is not None and fsr.value == "1") or (up is not None and up.value.startswith("fsr-")):
        return res
    return None


SETTINGS_RULES = {
    "upscaler-crash": rule_upscaler_crash,
    "fsr-resolution": rule_fsr_resolution,
}


# --- matching --------------------------------------------------------------
def match_signature(
    sig: Signature,
    inputs: dict[str, Input],
    fault_map: dict[str, tuple[str, int, str]],
    settings: dict[str, Setting],
    failure_seen: bool,
) -> Finding | None:
    if sig.fault_classes:
        for cid in sig.fault_classes:
            hit = fault_map.get(cid)
            if hit is not None:
                kind, lineno, raw = hit
                return Finding(sig, short(raw), kind, lineno)
    for rx in _COMPILED[sig.sid]:
        for kind in evidence_order(sig):
            inp = inputs.get(kind)
            if inp is None:
                continue
            for lineno, line in enumerate(inp.text.splitlines(), 1):
                if rx.search(_ANSI.sub("", line)):
                    return Finding(sig, short(line), kind, lineno)
    if sig.settings_rule and failure_seen:
        rule = SETTINGS_RULES.get(sig.settings_rule)
        hit = rule(settings) if rule is not None else None
        if hit is not None:
            return Finding(sig, short(hit.raw), hit.kind, hit.lineno)
    return None


def error_lines(inputs: dict[str, Input], limit: int = 10) -> list[tuple[str, int, str]]:
    found: list[tuple[str, int, str]] = []
    for kind in ("log", "journal", "report"):
        inp = inputs.get(kind)
        if inp is None:
            continue
        for lineno, line in enumerate(inp.text.splitlines(), 1):
            clean = _ANSI.sub("", line)
            # Runtime INFO/DEBUG/TRACE/WARN lines and Wine warn/fixme/trace
            # lines are routine, even when they say "refused" or "missing"
            # (a healthy run has thousands, e.g. shaders that do not
            # translate); only errors, panics, crashes and exits count.
            if _ROUTINE_RX.search(clean):
                continue
            if _FAILURE_RX.search(clean):
                found.append((kind, lineno, short(clean)))
    return found[-limit:]


def analyze(inputs: dict[str, Input]) -> tuple[list[Finding], list[tuple[str, int, str]], bool]:
    faults = load_faults()
    fault_map: dict[str, tuple[str, int, str]] = {}
    # The journal is the original for kernel lines; a log or report copy is
    # only used when the journal was not given.
    for kind in ("journal", "log", "report"):
        inp = inputs.get(kind)
        if inp is None:
            continue
        res = faults.analyze("", inp.text)
        for hit in res["hits"]:
            cid = hit.cls.cid
            if cid and cid not in fault_map:
                fault_map[cid] = (kind, hit.lineno, hit.raw)
    settings = parse_settings(inputs)
    errs = error_lines(inputs)
    failure_seen = bool(errs)
    findings: list[Finding] = []
    for sig in SIGNATURES:
        f = match_signature(sig, inputs, fault_map, settings, failure_seen)
        if f is not None:
            findings.append(f)
    return findings, errs, failure_seen


# --- output ----------------------------------------------------------------
def doc_text() -> str:
    def cell(text: str) -> str:
        return " ".join(text.split())

    head = f"""# Troubleshooting

One command classifies a failed launch:

    scripts/triage.py play.log --report report-<time>.txt --journal kernel.txt

The table is generated from the signature table in `scripts/triage.py`
(`--doc` prints this file), and a test fails if the two drift. Each row names
the fact or file its signature came from. Exit codes: 0 nothing found, 1 a
finding, 2 an input could not be read.

| Symptom | Cause | Fix | Source |
|---|---|---|---|
"""
    rows = [
        f'| <a id="{s.sid}"></a>{cell(s.symptom)} | {cell(s.cause)} | {cell(s.fix)} | {cell(s.source)} |'
        for s in SIGNATURES
    ]
    return head + "\n".join(rows) + "\n"


def print_human(findings: list[Finding], inputs: dict[str, Input],
                errs: list[tuple[str, int, str]]) -> None:
    lines = sum(len(inp.text.splitlines()) for inp in inputs.values())
    kinds = ", ".join(inputs)
    if findings:
        print(f"Pluto triage: {len(findings)} finding{'s' if len(findings) != 1 else ''} "
              f"({kinds}; {lines} lines read)")
        for i, f in enumerate(findings, 1):
            print(f"\n{i}. {f.sig.sid}: {f.sig.symptom}")
            print(f"   cause:    {f.sig.cause}")
            where = f"{f.kind}:{f.lineno}" if f.lineno else f.kind
            print(f"   evidence: {where}: {f.evidence}")
            print(f"   fix:      {f.sig.fix}")
            print(f"   source:   {f.sig.source}")
            print(f"   docs:     {DOC_PATH}#{f.sig.sid}")
        return
    if errs:
        print(f"Pluto triage: no known signature ({kinds}; {lines} lines read)")
        print("   cause:    The failure did not match any signature built from this repo's evidence.")
        print("   fix:      Read the error lines below; if they do not explain it, attach this report to an issue.")
        print(f"   evidence: {errs[-1][0]}:{errs[-1][1]}: {errs[-1][2]}")
        print(f"   docs:     {DOC_PATH}")
        print("\n   Last relevant error lines:")
        for kind, lineno, text in errs:
            print(f"     {kind}:{lineno}: {text}")
        return
    print(f"Pluto triage: nothing found ({kinds}; {lines} lines read)")
    print("   no signature matched and no error-looking line was seen.")


def to_json(findings: list[Finding], inputs: dict[str, Input],
            errs: list[tuple[str, int, str]], unknown: bool) -> str:
    return json.dumps({
        "schema": SCHEMA,
        "status": "findings" if findings else "unknown" if unknown else "clean",
        "inputs": [{"kind": k, "lines": len(i.text.splitlines())}
                   for k, i in inputs.items()],
        "findings": [{
            "id": f.sig.sid,
            "symptom": f.sig.symptom,
            "cause": f.sig.cause,
            "evidence": {"source": f.kind, "line": f.lineno, "text": f.evidence},
            "fix": f.sig.fix,
            "source": f.sig.source,
            "doc": f"{DOC_PATH}#{f.sig.sid}",
        } for f in findings],
        "unknown": unknown,
        "error_lines": [{"source": k, "line": n, "text": t} for k, n, t in errs],
    }, indent=2, sort_keys=True)


# --- input -----------------------------------------------------------------
def read_one(path: str, label: str, stdin_state: list[bool]) -> Input:
    if path == "-":
        if stdin_state[0]:
            raise OSError("stdin was asked for twice")
        if sys.stdin.isatty():
            raise OSError(f"{label}: give a file, or pipe one in on stdin")
        stdin_state[0] = True
        return Input(label, sys.stdin.read())
    try:
        return Input(label, Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError as e:
        raise OSError(f"{label}: cannot read {path}: {e}") from e


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("log", nargs="?", help="game log (play.log), or - for stdin")
    p.add_argument("--report", help="a ./play.sh --report file")
    p.add_argument("--journal", help="kernel journal excerpt file, or - for stdin")
    p.add_argument("--json", action="store_true", help=f"machine-readable output, schema {SCHEMA}")
    p.add_argument("--doc", action="store_true", help=f"print {DOC_PATH} and exit")
    a = p.parse_args(argv)

    if a.doc:
        sys.stdout.write(doc_text())
        return 0

    stdin_state = [False]
    inputs: dict[str, Input] = {}
    try:
        if a.log:
            inputs["log"] = read_one(a.log, "log", stdin_state)
        if a.report:
            inputs["report"] = read_one(a.report, "report", stdin_state)
        if a.journal:
            inputs["journal"] = read_one(a.journal, "journal", stdin_state)
        if not inputs:
            if sys.stdin.isatty():
                p.error("give a game log, --report FILE or --journal FILE (or pipe one in)")
            stdin_state[0] = True
            inputs["log"] = Input("stdin", sys.stdin.read())
    except OSError as e:
        print(f"triage.py: {e}", file=sys.stderr)
        return 2

    try:
        findings, errs, _ = analyze(inputs)
    except OSError as e:
        print(f"triage.py: {e}", file=sys.stderr)
        return 2

    unknown = not findings and bool(errs)
    if a.json:
        print(to_json(findings, inputs, errs, unknown))
    else:
        print_human(findings, inputs, errs)
    return 1 if findings or unknown else 0


if __name__ == "__main__":
    raise SystemExit(main())
