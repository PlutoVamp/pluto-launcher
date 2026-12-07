#!/usr/bin/env python3
"""clear-memory-fault.py: record a clearance for a memory-only card fault.

Owner rule (2026-12-06): a fault made only of out-of-card-memory lines
(NV_ERR_NO_MEMORY, ctxBufPoolReserve, NVKMS falling back to system memory),
with no Xid, an idle card and no game running, may be cleared by an agent
instead of waiting for the owner. Xid, device-lost and every other class
stay the owner's call (a reboot or the owner's own FAULTS-CLEARED).

It reads this boot's kernel journal after the last recorded clearance (the
same window as scripts/config.sh kernel_journal_for_preflight), classifies
it with scripts/faults.py and, when every fault line is memory-only, writes
bench/FAULTS-CLEARED (boot, since=now, by=<agent> memory-only) and moves a
bench/REBOOT-REQUIRED aside. --check only says what it would do.

--retire moves a sentinel aside that no longer blocks by the rule "blocked
until the boot id changes or bench/FAULTS-CLEARED records a clearance": one
written before this boot, or one older than an owner clearance (by=owner...)
recorded for this boot. Nothing else; no runner reads the clearance itself.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEMORY_CLASSES = {"nv-err", "ctx-buf-pool", "nvkms-sysmem"}


def memory_only(faults: list[dict]) -> tuple[bool, str]:
    """(eligible, why) for a faults.py `faults` list."""
    if not faults:
        return False, "no fault line to clear"
    for f in faults:
        cls, text = f.get("class", ""), f.get("text", "")
        if f.get("xid") not in (None, "None", ""):
            return False, f"an Xid line ({f.get('xid')}): the owner's call"
        if cls not in MEMORY_CLASSES:
            return False, f"class {cls!r} is not memory-only: the owner's call"
        if cls == "nv-err" and "NV_ERR_NO_MEMORY" not in text:
            return False, "an NV_ERR line that is not NV_ERR_NO_MEMORY: the owner's call"
    return True, f"{len(faults)} memory-only line(s)"


# A sentinel naming any of these came from a game-log or device fault, not
# only the kernel's memory lines: never an agent's to clear.
OWNER_MARKERS = ("xid", "device removed", "device_removed", "0x887a0005",
                 "host gpu failure", "device lost", "device_lost")


def sentinel_blocks(text: str) -> str | None:
    low = text.lower()
    for m in OWNER_MARKERS:
        if m in low:
            return f"bench/REBOOT-REQUIRED names {m!r}: the owner's call"
    return None


def boot_time() -> float:
    for line in Path("/proc/stat").read_text().splitlines():
        if line.startswith("btime "):
            return float(line.split()[1])
    raise SystemExit("clear-memory-fault: no btime in /proc/stat; not retiring")


def parse_utc(text: str) -> float | None:
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=dt.timezone.utc).timestamp()
        except ValueError:
            pass
    return None


def retire_reason(sent_mtime: float, btime: float, cleared: str, boot: str) -> str | None:
    """Why a sentinel written at sent_mtime no longer blocks, or None."""
    if sent_mtime < btime:
        return "written before this boot"
    kv = dict(l.split("=", 1) for l in cleared.splitlines() if "=" in l)
    since = parse_utc(kv.get("since", "").strip())
    if (kv.get("by", "").startswith("owner") and kv.get("boot", "").strip() == boot
            and since is not None and since >= sent_mtime):
        return f"the owner's clearance on this boot since {kv['since'].strip()}"
    return None


def retire(check: bool) -> int:
    sentinel = ROOT / "bench/REBOOT-REQUIRED"
    if not sentinel.exists():
        print("clear-memory-fault: no bench/REBOOT-REQUIRED to retire")
        return 0
    cleared_p = ROOT / "bench/FAULTS-CLEARED"
    cleared = cleared_p.read_text(encoding="utf-8", errors="replace") if cleared_p.exists() else ""
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    why = retire_reason(sentinel.stat().st_mtime, boot_time(), cleared, boot)
    if not why:
        print("clear-memory-fault: not retiring: the sentinel is from this boot and no "
              "owner clearance (by=owner, this boot, since after it) is recorded")
        return 1
    idle, state = card_idle(ROOT)
    if not idle:
        print(f"clear-memory-fault: not retiring: {state}")
        return 1
    if check:
        print(f"clear-memory-fault: would retire the sentinel ({why}; {state})")
        return 0
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    sentinel.rename(ROOT / f"bench/REBOOT-REQUIRED.retired-{stamp}")
    print(f"clear-memory-fault: retired the sentinel ({why}; {state})")
    return 0


def journal_since_clearance(root: Path) -> str:
    out = subprocess.run(
        ["bash", "-c", '. "$1/scripts/config.sh"; kernel_journal_for_preflight', "_", str(root)],
        capture_output=True, text=True, check=False)
    return out.stdout


def classify(journal: str, root: Path) -> list[dict]:
    out = subprocess.run([sys.executable, "-I", str(root / "scripts/faults.py"), "--json", "-"],
                         input=journal, capture_output=True, text=True, check=False)
    try:
        return json.loads(out.stdout).get("faults", [])
    except json.JSONDecodeError:
        raise SystemExit("clear-memory-fault: faults.py gave no JSON; not clearing")


def card_idle(root: Path) -> tuple[bool, str]:
    pids = subprocess.run(["bash", "-c", '. "$1/scripts/config.sh"; game_pids', "_", str(root)],
                          capture_output=True, text=True, check=False).stdout.strip()
    if pids:
        return False, "the game is running"
    smi = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,pstate", "--format=csv,noheader"],
                         capture_output=True, text=True, check=False)
    if smi.returncode != 0 or not smi.stdout.strip():
        return False, "nvidia-smi does not answer: the card may be stuck"
    return True, f"card answers ({smi.stdout.strip()})"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--agent", default="user")
    ap.add_argument("--check", action="store_true", help="say what would happen; write nothing")
    ap.add_argument("--retire", action="store_true",
                    help="move aside a sentinel from an earlier boot or older than an owner clearance")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return 0 if unittest.main(argv=[sys.argv[0]], exit=False).result.wasSuccessful() else 1
    if a.retire:
        return retire(a.check)

    sentinel = ROOT / "bench/REBOOT-REQUIRED"
    if sentinel.exists():
        why_not = sentinel_blocks(sentinel.read_text(encoding="utf-8", errors="replace"))
        if why_not:
            print(f"clear-memory-fault: not clearing: {why_not}")
            return 1
    # The cutoff is taken BEFORE the journal is read, to the microsecond: a
    # line that lands after the read is after the cutoff too, so the next
    # preflight still sees it; and a cutoff inside the fault's own second does
    # not re-read the cleared lines.
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    faults = classify(journal_since_clearance(ROOT), ROOT)
    ok, why = memory_only(faults)
    if not ok:
        print(f"clear-memory-fault: not clearing: {why}")
        return 1
    idle, state = card_idle(ROOT)
    if not idle:
        print(f"clear-memory-fault: not clearing: {state}")
        return 1
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    classes = ",".join(sorted({f["class"] for f in faults}))
    body = (f"boot={boot}\nsince={now}\nby={a.agent} memory-only clearance "
            f"({why}; {classes}; {state}), owner rule 2026-12-06\n")
    if a.check:
        print(f"clear-memory-fault: would clear ({why}; {state})\n{body}", end="")
        return 0
    # A bench may have rewritten the sentinel since it was read above: read it
    # again so an owner-only marker is never moved aside uninspected.
    if sentinel.exists():
        late = sentinel_blocks(sentinel.read_text(encoding="utf-8", errors="replace"))
        if late:
            print(f"clear-memory-fault: not clearing: {late}")
            return 1
    (ROOT / "bench/FAULTS-CLEARED").write_text(body, encoding="utf-8")
    if sentinel.exists():
        sentinel.rename(ROOT / f"bench/REBOOT-REQUIRED.cleared-{now.replace(':', '')}")
    print(f"clear-memory-fault: cleared ({why}; {state}); bench/FAULTS-CLEARED since {now}")
    return 0


class Tests(unittest.TestCase):
    def test_retire_rules(self) -> None:
        b, t = "boot-a", parse_utc("2026-12-06T17:45:55Z")
        self.assertEqual(retire_reason(t, t + 60, "", b), "written before this boot")
        self.assertIsNone(retire_reason(t, t - 60, "", b))
        own = f"boot={b}\nsince=2026-12-06T18:00:00Z\nby=owner (asked)\n"
        self.assertTrue(retire_reason(t, t - 60, own, b))
        self.assertIsNone(retire_reason(t, t - 60, own.replace("by=owner", "by=agent"), b))
        self.assertIsNone(retire_reason(t, t - 60, own.replace(b, "boot-b"), b))
        old = own.replace("18:00:00Z", "17:00:00Z")
        self.assertIsNone(retire_reason(t, t - 60, old, b))
        self.assertTrue(retire_reason(t, t - 60, own.replace("00:00Z", "00:00.123456Z"), b))

    def f(self, cls: str, text: str = "", xid: str | None = None) -> dict:
        return {"class": cls, "text": text, "xid": xid}

    def test_oom_only_clears(self) -> None:
        ok, _ = memory_only([self.f("nv-err", "Out of memory [NV_ERR_NO_MEMORY]"),
                             self.f("ctx-buf-pool"), self.f("nvkms-sysmem")])
        self.assertTrue(ok)

    def test_xid_never(self) -> None:
        self.assertFalse(memory_only([self.f("xid-109", xid="109")])[0])
        self.assertFalse(memory_only([self.f("nv-err", "NV_ERR_NO_MEMORY", xid="32")])[0])

    def test_other_nv_err_never(self) -> None:
        self.assertFalse(memory_only([self.f("nv-err", "NV_ERR_INVALID_STATE")])[0])

    def test_other_class_never(self) -> None:
        self.assertFalse(memory_only([self.f("device-removed")])[0])

    def test_nothing_to_clear(self) -> None:
        self.assertFalse(memory_only([])[0])

    def test_sentinel_with_device_fault_blocks(self) -> None:
        self.assertTrue(sentinel_blocks("HARD STOP\nruntime=host GPU failure 0x887A0005"))
        self.assertTrue(sentinel_blocks("NVRM: Xid (PCI:0000:01:00): 109"))
        self.assertIsNone(sentinel_blocks("HARD STOP\nNV_ERR_NO_MEMORY ctxBufPoolReserve"))

    def test_window_tool_exists(self) -> None:
        with tempfile.TemporaryDirectory():
            self.assertTrue((ROOT / "scripts/faults.py").exists())


if __name__ == "__main__":
    sys.exit(main())
