#!/usr/bin/env python3
"""faults.py: classify GPU/driver fault lines in a kernel journal excerpt.

Reads a kernel journal excerpt (a file, or stdin: e.g. `journalctl -k -b |
scripts/faults.py -`) plus an optional game log (`--game-log`), classifies
every fault line into this project's taxonomy (the gate record gate G0,
board/facts, team/lessons.md and the runners' fault regexes), prints one
next action per fault line, a summary (counts per class, first/last
timestamps) and a verdict — CLEAN, FAULT (a fault with no kernel driver
line here: game-log device removal or the OOM killer) or REBOOT-REQUIRED
(a kernel driver fault: the boot is faulted; stop GPU work, write
bench/REBOOT-REQUIRED, file the fact; never reboot proactively).

docs/faults.md describes the same classes in words; `--self-test` checks
both stay in step. Offline only: reads files, runs nothing.
Standard library only; Python 3.10+.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "pluto.faults/1"


def _xid(n: str = r"\d+") -> str:
    """The driver's kernel form: 'NVRM: Xid (PCI:0000:01:00): 13, pid=...'
    (the number is captured). A bare 'Xid' without this prefix (an arm name
    like ab-xid32-diag) is not a fault: a bare-Xid regex once wrote a
    false sentinel (F-0076)."""
    return rf"NVRM: Xid\s+(?:\([^)]*\):)?\s*({n})\b"


# ONE table: (class id, regex, what established it, meaning, next action,
# faults the boot). Order matters: per-number Xid classes before xid-other.
@dataclass(frozen=True)
class FaultClass:
    cid: str
    rx: str
    fact: str
    meaning: str
    action: str
    boot: bool


CLASSES: list[FaultClass] = [
    FaultClass("xid-13", _xid("13"), "F-0028, F-0029",
               "A GPU program faulted (an access out of range); on record from the launcher's unscrolled window (fixed) and with ray tracing on.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact. If the pid is the game with RT on: play without RT (play.sh).", True),
    FaultClass("xid-31", _xid("31"), "team/lessons.md 2026-12-01; play.sh",
               "A GPU memory-page (MMU) fault; on record as intermittent startup spikes under card-memory pressure.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact. Next run: close other GPU apps; PLUTO_VRAM_BUDGET_MB=7000 (play.sh).", True),
    FaultClass("xid-32", _xid("32"), "F-0070..F-0078; F-0072",
               "PBENTRY: invalid pushbuffer entry (intr0 00040000); the recurring startup device removal, ~3 s after launch.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact. No guard toggles: startup-safe and descriptor-heap-off are closed (F-0075, F-0077); wait for the owner's reboot.", True),
    FaultClass("xid-69", _xid("69"), "the gate record G0 caveat; F-0068",
               "On record once, together with Xid 32, at launch index 147 on boot 51d3cbc5; no solo occurrence yet.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact with the raw line.", True),
    FaultClass("xid-109", _xid("109"), "F-0077; play.sh",
               "CTX SWITCH TIMEOUT: a GPU hang; on record it left the screen black and dropped the nodh gate's first cycle.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact. Next owner-approved run: PLUTO_WATER_TILES=0 (play.sh).", True),
    FaultClass("xid-other", _xid(), "play.sh default arm",
               "An Xid number with no entry in this repo's table yet.",
               "Stop GPU work, write bench/REBOOT-REQUIRED; file the fact with the raw line so this number gets a class.", True),
    FaultClass("nv-err", r"NV_ERR\w*|GspRmAlloc failed", "ab.sh:48-49,879 (no fact yet)",
               "The driver failed an allocation: card memory full (NV_ERR_NO_MEMORY), or the leaked-TSG cascade (NV_ERR_STATE_IN_USE / GspRmAlloc failed) that follows it.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact. If the card ran full first: close other GPU apps; PLUTO_WINDOWS_BAR_MB=0 (play.sh).", True),
    FaultClass("nvkms-sysmem", r"Failed to allocate NVKMS video memory", "ab.sh:875-879; test-launcher.sh:357 (no fact yet)",
               "NVKMS could not allocate video memory and fell back to system memory; five such lines came 20 min before a startup Xid 32, so the runners count it fatal.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact.", True),
    FaultClass("ctx-buf-pool", r"ctxBufPoolReserve", "the gate record G0; team/lessons.md 2026-12-01",
               "The driver's context-buffer pool reserve failed; part of every fault regex this repo uses.",
               "Stop GPU work, write bench/REBOOT-REQUIRED, file the fact.", True),
    FaultClass("device-removed", r"host GPU device removed|device removed: 0x887A0005|DXGI_ERROR_DEVICE_REMOVED|host GPU failure", "F-0075; I-0043",
               "The game lost its D3D12 device (0x887A0005); fatal even when the kernel log shows no Xid of its own.",
               "Stop the session and write the sentinel too (I-0043); re-read the kernel journal for the Xid over the right time window (F-0075 missed one with a UTC window against local stamps).", False),
    FaultClass("oom-kill", r"out of memory: killed|oom-kill|systemd-oomd.*killed", "play.sh:376-383; bench/long-run.sh:49; F-0069 (R5)",
               "The kernel OOM killer or systemd-oomd ended a process for RAM; a host-memory event, not a driver fault.",
               "No GPU sentinel. Close other apps; check RAM and swap (R5, F-0069); cap RAM on small hosts (I-0039).", False),
]
_COMPILED = [(c, re.compile(c.rx, re.IGNORECASE)) for c in CLASSES]

VERDICT_HELP = {
    "CLEAN": "no fault line in this excerpt",
    "NO-INPUT": "the excerpt was empty: nothing was checked, this is not CLEAN",
    "FAULT": "fault, but no kernel driver fault line in this excerpt: stop per the class action",
    "REBOOT-REQUIRED": "kernel driver fault: the boot is faulted; stop GPU work, write bench/REBOOT-REQUIRED, file the fact; never reboot proactively (the gate record speed rules)",
}

# --- timestamps: journalctl -o short-iso, and the no-year syslog form ------
_ISO_TS = re.compile(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)")
_SYSLOG_TS = re.compile(r"^([A-Z][a-z]{2}) +(\d{1,2}) (\d{2}):(\d{2}):(\d{2}) ")
_MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def _parse_iso(s: str) -> datetime | None:
    """One ISO 8601 stamp, or None. Naive stamps read as UTC."""
    s = s.strip().replace("Z", "+00:00")
    if re.search(r"[+-]\d{4}$", s):
        s = s[:-2] + ":" + s[-2:]
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse_ts(line: str) -> datetime | None:
    """The stamp at the front of a journal line, or None."""
    m = _ISO_TS.match(line)
    if m:
        return _parse_iso(m.group(1))
    m = _SYSLOG_TS.match(line)
    if m and m.group(1) in _MONTHS:  # 'Dec 06 10:00:01': no year, no zone
        # journalctl's short form prints local time: read it as local, not
        # UTC, or a --since cursor (UTC) lands hours off. -o short-iso
        # carries the offset and needs no guess.
        try:
            g = m.groups()
            return datetime(datetime.now().year, _MONTHS[g[0]],
                            int(g[1]), int(g[2]), int(g[3]), int(g[4])).astimezone()
        except ValueError:
            return None
    return None


def iso(ts: datetime | None) -> str | None:
    return None if ts is None else ts.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class Hit:
    source: str
    lineno: int
    cls: FaultClass
    ts: datetime | None
    num: str | None
    raw: str


def analyze(journal: str, game: str, since: datetime | None = None) -> dict:
    """Classify both texts; a line with no readable stamp is never hidden."""
    hits: list[Hit] = []
    first = last = None
    nlines = 0
    for source, text in (("kernel", journal), ("game", game)):
        for lineno, raw in enumerate(text.splitlines(), 1):
            nlines += 1
            ts = parse_ts(raw)
            if ts is not None:
                first = ts if first is None or ts < first else first
                last = ts if last is None or ts > last else last
                if since is not None and ts < since:
                    continue
            for cls, rx in _COMPILED:
                m = rx.search(raw)
                if m:
                    hits.append(Hit(source, lineno, cls, ts,
                                    m.group(1) if m.groups() else None, raw[:200]))
                    break
    counts: dict[str, int] = {}
    for h in hits:
        counts[h.cls.cid] = counts.get(h.cls.cid, 0) + 1
    # An empty excerpt proves nothing: it is never CLEAN.
    verdict = ("REBOOT-REQUIRED" if any(h.cls.boot for h in hits)
               else "FAULT" if hits else "CLEAN" if nlines else "NO-INPUT")
    fts = [h.ts for h in hits if h.ts is not None]
    return {"verdict": verdict, "counts": counts, "hits": hits, "lines": nlines,
            "span": (first, last),
            "fault_span": (min(fts), max(fts)) if fts else (None, None)}


def print_text(res: dict) -> None:
    for h in res["hits"]:
        num = f" xid={h.num}" if h.num else ""
        print(f"{h.source}:{h.lineno} [{h.cls.cid}] ({h.cls.fact}){num} {h.raw}")
        print(f"    next: {h.cls.action}")
    n = len(res["hits"])
    print(f"\nSummary: {n} fault line{'s' if n != 1 else ''} in {res['lines']} lines read")
    if res["counts"]:
        print("  counts: " + ", ".join(f"{c} {res['counts'][c]}" for c in sorted(res["counts"])))
    fs, sp = res["fault_span"], res["span"]
    print(f"  fault times: {iso(fs[0]) or 'not recorded'} .. {iso(fs[1]) or 'not recorded'}")
    print(f"  excerpt times: {iso(sp[0]) or 'not recorded'} .. {iso(sp[1]) or 'not recorded'}")
    print(f"  verdict: {res['verdict']} — {VERDICT_HELP[res['verdict']]}")


def to_json(res: dict, since: datetime | None) -> str:
    return json.dumps({
        "schema": SCHEMA, "verdict": res["verdict"], "since": iso(since),
        "lines": res["lines"], "counts": res["counts"],
        "excerpt_span": [iso(res["span"][0]), iso(res["span"][1])],
        "fault_span": [iso(res["fault_span"][0]), iso(res["fault_span"][1])],
        "faults": [{"source": h.source, "line": h.lineno, "class": h.cls.cid,
                    "xid": int(h.num) if h.num else None, "timestamp": iso(h.ts),
                    "fact": h.cls.fact, "text": h.raw, "action": h.cls.action}
                   for h in res["hits"]],
    }, indent=2, sort_keys=True)


def read_text(path: str | None) -> str:
    if path in (None, ""):
        return ""
    if path == "-":
        if sys.stdin.isatty():
            sys.exit("faults.py: give a journal file or pipe one in "
                     "(e.g. journalctl -k -b | scripts/faults.py -)")
        return sys.stdin.read()
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        sys.exit(f"faults.py: cannot read {path}: {e}")


# --- self-test: synthetic lines in the shape the facts describe ------------
def self_test() -> int:
    checks = 0
    k = "\n".join([
        "2026-12-06T10:00:01+0000 plutohost kernel: NVRM: Xid (PCI:0000:01:00): 13, pid=4100, name=title-main, Graphics Exception on GPC 2: 3D HEIGHT CT Violation",
        "2026-12-06T10:05:02+0000 plutohost kernel: NVRM: Xid (PCI:0000:01:00): 31, pid=4100, name=title-main, channel 0x0000002c, FAULT_PDE",
        "2026-12-06T10:10:03+0000 plutohost kernel: NVRM: Xid (PCI:0000:01:00): 32, pid=4100, name=title-main, channel 0x0000002e intr0 00040000",
        "2026-12-06T10:15:04+0000 plutohost kernel: NVRM: Xid (PCI:0000:01:00): 69, pid=4100, name=title-main",
        "2026-12-06T10:20:05+0000 plutohost kernel: NVRM: Xid (PCI:0000:01:00): 109, pid=4100, name=title-main, CTX SWITCH TIMEOUT, Info 0x20c00d",
        "2026-12-06T10:25:06+0000 plutohost kernel: NVRM: Xid (PCI:0000:01:00): 119, pid=4100, name=title-main",
        "2026-12-06T10:30:07+0000 plutohost kernel: NVRM: GPU0 0000:01:00: GPUSYS: NV_ERR_NO_MEMORY",
        "2026-12-06T10:35:08+0000 plutohost kernel: NVRM: GspRmAlloc failed (client): NV_ERR_STATE_IN_USE",
        "2026-12-06T10:40:09+0000 plutohost kernel: nvidia-drm: Failed to allocate NVKMS video memory for GEM object, trying to fall back to sysmem",
        "2026-12-06T10:45:10+0000 plutohost kernel: NVRM: ctxBufPoolReserve failed for channel 0x0000002e",
        "2026-12-06T10:50:11+0000 plutohost kernel: Out of memory: Killed process 4100 (title-main) score-adj 500",
        "2026-12-06T10:51:12+0000 plutohost kernel: random: crng init done",
        "arm label written by the round: ab-xid32-diag cycle 3 rc=0",
        "2026-12-06T10:52:13+0000 plutohost kernel: usb 1-4: new high-speed USB device",
    ])
    g = ("2026-12-06T10:10:04+00:00 pluto-host: host GPU device removed after 1 submissions "
         "sent ahead (PLUTO_RELAY=1) of 1 lists; device removed: 0x887A0005")
    res = analyze(k, g)
    got = [h.cls.cid for h in res["hits"]]
    assert got == ["xid-13", "xid-31", "xid-32", "xid-69", "xid-109", "xid-other",
                   "nv-err", "nv-err", "nvkms-sysmem", "ctx-buf-pool", "oom-kill",
                   "device-removed"], f"class order: {got}"
    assert res["hits"][2].num == "32", "known Xid number not captured"
    assert res["hits"][5].num == "119", "unknown Xid number not captured"
    assert res["verdict"] == "REBOOT-REQUIRED", res["verdict"]
    checks += 4
    # a bare Xid in an arm name is not a fault (F-0076 false sentinel)
    empty = analyze("", "")
    assert empty["verdict"] == "NO-INPUT", empty["verdict"]
    res2 = analyze("ab-xid32-diag cycle 3 rc=0", "")
    assert res2["verdict"] == "CLEAN" and not res2["hits"]
    checks += 1
    # clean excerpt, including the no-year syslog stamp form
    res3 = analyze("2026-12-06T11:00:00+00:00 plutohost kernel: EXT4-fs (nvme0n1p2): mounted filesystem\n"
                   "Dec 06 11:00:01 plutohost kernel: random: crng init done", "")
    assert res3["verdict"] == "CLEAN" and res3["span"][0] is not None
    checks += 1
    # game-log-only device removal, and the OOM killer, are FAULT, not CLEAN
    assert analyze("", g)["verdict"] == "FAULT"
    assert analyze("Dec 06 11:05:00 plutohost kernel: Out of memory: Killed process 4100 (title-main)", "")["verdict"] == "FAULT"
    checks += 2
    # --since keeps only the window's faults
    res4 = analyze(k, "", since=_parse_iso("2026-12-06T10:45:00Z"))
    assert [h.cls.cid for h in res4["hits"]] == ["ctx-buf-pool", "oom-kill"], \
        f"since window: {[h.cls.cid for h in res4['hits']]}"
    checks += 1
    # json round trip
    doc = json.loads(to_json(res, None))
    assert doc["schema"] == SCHEMA and doc["verdict"] == "REBOOT-REQUIRED"
    assert doc["counts"]["xid-32"] == 1
    assert doc["faults"][2]["xid"] == 32 and doc["faults"][5]["xid"] == 119
    checks += 1
    # docs/faults.md must name every class in the table
    words = (ROOT / "docs" / "faults.md").read_text(encoding="utf-8")
    for cls, _ in _COMPILED:
        assert cls.cid in words, f"{cls.cid} missing from docs/faults.md"
        checks += 1
    print(f"self-test: {checks} checks OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("journal", nargs="?",
                   help="kernel journal excerpt file (e.g. journalctl -k -b output), or - for stdin")
    p.add_argument("--game-log", help="optional game log file; its device-removed lines count as faults")
    p.add_argument("--since", help="ISO 8601 time: ignore timestamped lines older than this")
    p.add_argument("--json", action="store_true", help=f"machine-readable output, schema {SCHEMA}")
    p.add_argument("--self-test", action="store_true", help="run the built-in synthetic checks and exit")
    a = p.parse_args(argv)
    if a.self_test:
        try:
            return self_test()
        except AssertionError as e:
            print(f"faults.py: self-test FAILED: {e}", file=sys.stderr)
            return 2
    since = _parse_iso(a.since) if a.since else None
    if a.since and since is None:
        sys.exit(f"faults.py: --since must be an ISO 8601 time, got {a.since!r}")
    if not a.journal and sys.stdin.isatty():
        sys.exit("faults.py: give an excerpt file, or pipe one in with - "
                 "(e.g. journalctl -k -b -o short-iso | scripts/faults.py -)")
    game = read_text(a.game_log)
    journal = read_text(a.journal if a.journal else "-")
    res = analyze(journal, game, since)
    if a.json:
        print(to_json(res, since))
    else:
        print_text(res)
    return {"CLEAN": 0, "NO-INPUT": 2}.get(res["verdict"], 1)


if __name__ == "__main__":
    raise SystemExit(main())
