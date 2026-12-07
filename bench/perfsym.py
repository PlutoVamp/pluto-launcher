#!/usr/bin/env python3
"""perfsym.py — symbolize a read-only perf capture of pluto.exe, offline.

Usage
-----
  perfsym.py perf-NAME.data [--image pluto.exe] [--top 20] [--thread NAME]
            [--symbolizer /usr/bin/llvm-symbolizer] [--map symbols.txt]
            [--json] [--input-text perf_script.txt]

The capture is read with `perf script -i FILE -F comm,tid,ip,sym,dso
--no-demangle`; nothing is recorded and no GPU/game process is touched.
Samples whose instruction pointer lies inside the PE image (default base
0x140000000, 16 MiB span, matching bench/perf-summary.py under Wine) are
resolved to Rust functions with llvm-symbolizer --obj=IMAGE
--functions=linkage --inlines. A cargo-xwin PE is usually stripped and may
have no PDB beside it: when symbolization returns "??", the script falls
back, in order, to a --map file, to nm -n --defined-only, to objdump -t,
to the name perf recorded, and finally to a labelled raw offset. Unresolved
image addresses are counted and reported explicitly instead of being hidden.

All other samples (the title's own code in anonymous mappings, Wine's unix
side, the NVIDIA driver, libc) keep perf's DSO/symbol names.

--input-text reads an already produced `perf script`-style text file (or
"-" for stdin), so the parser and reporting can be tested without a real
perf.data capture. Stdlib only; LLVM tools are invoked as subprocesses.
"""
from __future__ import annotations

import argparse
import bisect
import collections
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_BASE = 0x140000000
DEFAULT_SPAN = 0x01000000  # base + 16 MiB; same window as perf-summary.py
DEFAULT_SYMBOLIZER = "llvm-symbolizer"
CHUNK = 4096  # addresses per llvm-symbolizer invocation
MAX_SYMBOL_DISTANCE = 0x200000  # do not attribute an IP >2 MiB past the symbol start

# Fields of `perf script -F comm,tid,ip,sym,dso`; comm may contain spaces and
# the symbol itself may contain parentheses. An optional timestamp field is
# accepted between tid and ip (for hand-written fixtures with time included).
SAMPLE_RE = re.compile(
    r"^\s*(?P<head>.*?)\s+(?P<tid>\d+)\s+"
    r"(?:(?P<time>[0-9]+(?:[.:][0-9]+)+)\s+)?"
    r"(?P<ip>(?:0x)?[0-9a-fA-F]+)\s+"
    r"(?P<sym>.*?)\s*\((?P<dso>[^)]*)\)\s*$"
)


@dataclass
class Sample:
    comm: str
    tid: int
    ip: int
    sym: str
    dso: str


@dataclass
class FuncInfo:
    symbol: str
    group: str
    inline_chain: List[str] = field(default_factory=list)
    file_line: str = ""
    source: str = "raw"
    resolved: bool = False
    ips: int = 1


def short_fn(fn: str, limit: int = 110) -> str:
    """Group Rust symbols by a stable name: drop generic args and the hash."""
    s = re.sub(r"<[^<>]*>", "", fn)
    s = re.sub(r"<[^<>]*>", "", s)
    s = re.sub(r"::h[0-9a-fA-F]{16}$", "", s)
    return (s or "?")[:limit]


def parse_int(text: str) -> int:
    return int(text, 16 if text.lower().startswith("0x") else 10)


# ---------------------------------------------------------------------------
# Sample acquisition / parsing
# ---------------------------------------------------------------------------

def perf_script(data: str, perf: str) -> str:
    cmd = [perf, "script", "-i", data, "-F", "comm,tid,ip,sym,dso",
           "--no-demangle"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              errors="replace")
    except FileNotFoundError:
        raise SystemExit(f"perfsym: perf not found at {perf!r} (try --perf)")
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip()
        raise SystemExit(f"perfsym: perf script failed (rc={proc.returncode}): {msg[:500]}")
    return proc.stdout


def parse_perf_script(text: str) -> Tuple[List[Sample], int]:
    """Return (samples, n_unparsed_lines)."""
    samples: List[Sample] = []
    skipped = 0
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = SAMPLE_RE.match(line)
        if not m:
            skipped += 1
            continue
        head = m.group("head").strip().split()
        if len(head) > 1 and head[-1].isdigit():  # optional pid before tid
            head.pop()
        comm = " ".join(head) if head else "?"
        tid = int(m.group("tid"))
        ip = int(m.group("ip"), 16)
        sym = m.group("sym").strip()
        dso = m.group("dso").strip()
        samples.append(Sample(comm, tid, ip, sym, dso))
    return samples, skipped


# ---------------------------------------------------------------------------
# Symbol resolution
# ---------------------------------------------------------------------------

class SymbolResolver:
    """Resolve image IPs to names from several sources, best first."""

    def __init__(self, exe: Optional[str], symbolizer: str, base: int,
                 span: int, map_path: Optional[str], nm: str,
                 objdump: str, warnings: List[str]):
        self.exe = exe
        self.base = base
        self.hi = base + span
        self.symbolizer = symbolizer
        self.warnings = warnings
        self.counts = collections.Counter()
        self.from_llvm: Dict[int, FuncInfo] = {}
        self.map_entries: List[Tuple[int, str]] = []
        self.nm_entries: List[Tuple[int, str]] = []
        self.objdump_entries: List[Tuple[int, str]] = []

        if exe and not os.path.isfile(exe):
            warnings.append(f"--image not found: {exe}; image addresses stay raw")
            self.exe = None
        if map_path:
            self.map_entries = self._read_map(map_path)
        if self.exe and not self.map_entries:
            self.nm_entries = self._read_nm(self.exe, nm)
        if self.exe and not self.map_entries and not self.nm_entries:
            self.objdump_entries = self._read_objdump(self.exe, objdump)


    def is_image(self, ip: int) -> bool:
        return self.base <= ip < self.hi

    # -- llvm-symbolizer ----------------------------------------------------
    def llvm_batch(self, ips: Sequence[int], exe: str) -> Dict[int, FuncInfo]:
        path = self.symbolizer
        if not (os.path.isfile(path) and os.access(path, os.X_OK)):
            path = shutil.which(path) or ""
        if not path:
            self.warnings.append(
                f"symbolizer {self.symbolizer!r} not found; using fallbacks")
            return {}
        result: Dict[int, FuncInfo] = {}
        cmd = [path, f"--obj={exe}", "--functions=linkage", "--inlines",
               "--output-style=LLVM"]
        for start in range(0, len(ips), CHUNK):
            chunk = list(ips[start:start + CHUNK])
            try:
                proc = subprocess.run(
                    cmd,
                    input="".join(f"0x{ip:x}\n" for ip in chunk),
                    capture_output=True, text=True, errors="replace")
            except OSError as exc:
                self.warnings.append(f"llvm-symbolizer failed: {exc}")
                break
            if proc.returncode != 0:
                self.warnings.append(
                    f"llvm-symbolizer rc={proc.returncode}: "
                    f"{(proc.stderr or '').strip()[:200]}")
                break
            blocks = proc.stdout.split("\n\n")
            if len(blocks) < len(chunk):
                self.warnings.append(
                    "llvm-symbolizer returned fewer blocks than addresses; "
                    "treating the rest as unresolved")
            for ip, block in zip(chunk, blocks):
                lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
                fns = [lines[i] for i in range(0, len(lines), 2)]
                if not fns or fns[0] in ("", "??"):
                    continue
                result[ip] = FuncInfo(
                    symbol=fns[0], group=short_fn(fns[0]),
                    inline_chain=fns,
                    file_line=lines[1] if len(lines) > 1 else "",
                    source="llvm-symbolizer", resolved=True)
        return result

    # -- --map file ---------------------------------------------------------
    def _read_map(self, path: str) -> List[Tuple[int, str]]:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                raw = fh.readlines()
        except OSError as exc:
            self.warnings.append(f"--map not readable: {exc}")
            return []
        entries: List[Tuple[int, str]] = []
        for line in raw:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            tok = parts[0]
            if tok.lower().startswith("0x"):
                val = int(tok, 16)
            elif re.fullmatch(r"[0-9a-fA-F]+", tok):
                val = int(tok, 16)
            else:
                continue
            # Values below the image base are read as RVAs, absolute values
            # as virtual addresses.
            entries.append((val if val >= self.base else self.base + val,
                            parts[1].strip()))
        if entries:
            self.warnings.append(
                f"--map: loaded {len(entries)} address/name pairs")
        else:
            self.warnings.append(f"--map: {path} had no usable entries")
        return sorted(entries)

    # -- nm / objdump -------------------------------------------------------
    def _read_nm(self, exe: str, nm: str) -> List[Tuple[int, str]]:
        try:
            proc = subprocess.run([nm, "-n", "--defined-only", exe],
                                  capture_output=True, text=True,
                                  errors="replace")
        except OSError as exc:
            self.warnings.append(f"nm unavailable: {exc}")
            return []
        if proc.returncode != 0 or "no symbols" in proc.stderr.lower():
            return []
        entries: List[Tuple[int, str]] = []
        for line in proc.stdout.splitlines():
            m = re.match(r"^\s*([0-9a-fA-F]+)\s+(\S)\s+(.+?)\s*$", line)
            if not m:
                continue
            val = int(m.group(1), 16)
            entries.append((val if val >= self.base else self.base + val,
                            m.group(3)))
        if entries:
            self.warnings.append(f"nm: loaded {len(entries)} defined symbols")
        return sorted(entries)

    def _read_objdump(self, exe: str, objdump: str) -> List[Tuple[int, str]]:
        try:
            proc = subprocess.run([objdump, "-t", exe], capture_output=True,
                                  text=True, errors="replace")
        except OSError as exc:
            self.warnings.append(f"objdump unavailable: {exc}")
            return []
        if proc.returncode != 0 or "no symbols" in proc.stdout.lower():
            return []
        entries: List[Tuple[int, str]] = []
        for line in proc.stdout.splitlines():
            m = re.match(r"^\s*([0-9a-fA-F]+)\s+\S+\s+\S+\s+"
                         r"[0-9a-fA-F]+\s+(.+?)\s*$", line)
            if not m:
                continue
            val = int(m.group(1), 16)
            entries.append((val if val >= self.base else self.base + val,
                            m.group(2)))
        if entries:
            self.warnings.append(
                f"objdump: loaded {len(entries)} symbols from the COFF table")
        return sorted(entries)

    @staticmethod
    def _lookup(entries: List[Tuple[int, str]], ip: int) -> Optional[str]:
        if not entries:
            return None
        addrs = [a for a, _ in entries]
        i = bisect.bisect_right(addrs, ip) - 1
        if i < 0 or ip - addrs[i] > MAX_SYMBOL_DISTANCE:
            return None
        return entries[i][1]

    # -- top-level ----------------------------------------------------------
    def resolve_all(self, samples: Sequence[Sample]) -> Dict[int, FuncInfo]:
        image_ips = sorted({s.ip for s in samples if self.is_image(s.ip)})
        if self.exe and image_ips:
            self.from_llvm = self.llvm_batch(image_ips, self.exe)
            if (not self.from_llvm and not self.map_entries
                    and not self.nm_entries and not self.objdump_entries):
                self.warnings.append(
                    "no PDB via llvm-symbolizer and no COFF symbols via "
                    "nm/objdump (this PE is stripped); pass --map with "
                    "ADDRESS NAME lines if you have one")
        resolved: Dict[int, FuncInfo] = {}
        perf_names = {s.ip: s.sym for s in samples
                      if s.sym and s.sym != "[unknown]"}
        for ip in image_ips:
            if ip in self.from_llvm:
                info = self.from_llvm[ip]
                self.counts["llvm-symbolizer"] += 1
            else:
                name = (self._lookup(self.map_entries, ip) or
                        self._lookup(self.nm_entries, ip) or
                        self._lookup(self.objdump_entries, ip))
                if name:
                    src = ("map" if self.map_entries else
                           "nm" if self.nm_entries else "objdump")
                    info = FuncInfo(symbol=name, group=short_fn(name),
                                    source=src, resolved=True)
                    self.counts[src] += 1
                elif perf_names.get(ip):
                    name = perf_names[ip]
                    info = FuncInfo(symbol=name, group=short_fn(name),
                                    source="perf", resolved=True)
                    self.counts["perf"] += 1
                else:
                    rva = ip - self.base
                    info = FuncInfo(
                        symbol=f"pluto+0x{rva:x}",
                        group=f"pluto+0x{rva:x}",
                        source="raw-unresolved", resolved=False)
                    self.counts["raw-unresolved"] += 1
            resolved[ip] = info
        if self.counts["raw-unresolved"]:
            self.warnings.append(
                f"{self.counts['raw-unresolved']} of {len(image_ips)} distinct PE "
                "image addresses unresolved (no PDB/COFF symbols or no --map match); "
                "shown as pluto+0xRVA")
        return resolved

    def info_for(self, sample: Sample,
                 resolved: Dict[int, FuncInfo]) -> FuncInfo:
        if self.is_image(sample.ip) and sample.ip in resolved:
            return resolved[sample.ip]
        if self.is_image(sample.ip):
            rva = sample.ip - self.base
            return FuncInfo(symbol=f"pluto+0x{rva:x}",
                            group=f"pluto+0x{rva:x}",
                            source="raw-unresolved", resolved=False)
        base = sample.dso.rsplit("/", 1)[-1]
        if (base in ("[unknown]", "//anon", "[anon]", "") or
                base.startswith(("memfd", "perf-"))):
            return FuncInfo(symbol="title / unmapped code",
                            group="title / unmapped code", source="dso",
                            resolved=False)
        sym = sample.sym if sample.sym and sample.sym != "[unknown]" else "?"
        return FuncInfo(symbol=f"{base}  {sym}",
                        group=f"{base}  {short_fn(sym)}", source="perf",
                        resolved=sym != "?")


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def top_functions(samples: Sequence[Sample], resolver: SymbolResolver,
                  resolved: Dict[int, FuncInfo], top: int) -> List[dict]:
    counter: Dict[str, FuncInfo] = {}
    counts = collections.Counter()
    for s in samples:
        info = resolver.info_for(s, resolved)
        counts[info.group] += 1
        if info.group not in counter:
            counter[info.group] = info
        else:
            counter[info.group].ips += 1
    total = len(samples) or 1
    rows = []
    for group, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]:
        info = counter[group]
        rows.append({
            "symbol": info.symbol,
            "group": group,
            "count": n,
            "pct": round(n * 100.0 / total, 2),
            "source": info.source,
            "resolved": info.resolved,
            "inline_chain": info.inline_chain,
            "file_line": info.file_line,
            "unique_ips": info.ips,
        })
    return rows


def build_report(samples: Sequence[Sample], resolver: SymbolResolver,
                 resolved: Dict[int, FuncInfo], top: int,
                 source: dict, warnings: List[str]) -> dict:
    threads = collections.defaultdict(list)
    for s in samples:
        threads[s.comm].append(s)
    total = len(samples)
    thread_rows = []
    for comm, group in sorted(threads.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        thread_rows.append({
            "name": comm,
            "tids": sorted({s.tid for s in group}),
            "samples": len(group),
            "pct_of_total": round(len(group) * 100.0 / (total or 1), 2),
            "functions": top_functions(group, resolver, resolved, top),
        })
    return {
        "source": source,
        "image": resolver.exe,
        "image_base": f"0x{resolver.base:x}",
        "image_span": f"0x{resolver.hi - resolver.base:x}",
        "symbolizer": resolver.symbolizer,
        "total_samples": total,
        "image_samples": sum(1 for s in samples if resolver.is_image(s.ip)),
        "symbol_counts": dict(sorted(resolver.counts.items())),
        "warnings": warnings,
        "overall": {"functions": top_functions(samples, resolver, resolved, top)},
        "threads": thread_rows,
    }


def print_report(report: dict) -> None:
    print(f"== {report['total_samples']} samples "
          f"({report['image_samples']} in the PE image) "
          f"from {report['source']['kind']}: {report['source']['path']}")
    if report["image"]:
        print(f"== image: {report['image']} (base {report['image_base']})")
        sc = report["symbol_counts"]
        detail = ", ".join(f"{k}={v}" for k, v in sc.items()) or "none"
        print(f"== image symbol sources: {detail}")
    for w in report["warnings"]:
        print(f"!! {w}")
    print(f"== top {len(report['overall']['functions'])} functions (all threads)")
    for row in report["overall"]["functions"]:
        print(f"  {row['count']:6d}  {row['pct']:5.1f}%  {row['group']}"
              + ("" if row["resolved"] else "   [UNRESOLVED]"))
    for th in report["threads"]:
        print(f"== thread {th['name']}: {th['samples']} samples "
              f"({th['pct_of_total']:.1f}% of all)")
        for row in th["functions"]:
            print(f"  {row['count']:6d}  {row['pct']:5.1f}% of thread  "
                  f"{row['group']}"
                  + ("" if row["resolved"] else "   [UNRESOLVED]"))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data", nargs="?", help="perf-*.data capture (read-only)")
    ap.add_argument("--image", help="path to pluto.exe (for PE symbolization)")
    ap.add_argument("--symbolizer", default=DEFAULT_SYMBOLIZER,
                    help=f"llvm-symbolizer path (default {DEFAULT_SYMBOLIZER})")
    ap.add_argument("--perf", default="perf", help="perf binary (default perf)")
    ap.add_argument("--nm", default="nm", help="nm binary (default nm)")
    ap.add_argument("--objdump", default="objdump",
                    help="objdump binary (default objdump)")
    ap.add_argument("--map", dest="map_path",
                    help="text map of ADDRESS NAME lines (RVA or absolute VA)")
    ap.add_argument("--top", type=int, default=20,
                    help="functions per thread (default 20)")
    ap.add_argument("--thread", help="only this thread name (substring) or tid")
    ap.add_argument("--image-base", default=hex(DEFAULT_BASE),
                    help="PE preferred base (default 0x140000000)")
    ap.add_argument("--image-span", default=hex(DEFAULT_SPAN),
                    help="PE image size to accept as ours (default 0x1000000)")
    ap.add_argument("--input-text",
                    help="read perf-script text from a file instead of a capture "
                         " ('-' for stdin); for offline testing")
    ap.add_argument("--json", action="store_true", help="emit JSON only")
    args = ap.parse_args(argv)

    if bool(args.data) == bool(args.input_text):
        ap.error("give exactly one of DATA and --input-text")
    if args.top < 1:
        ap.error("--top must be >= 1")
    try:
        base = parse_int(args.image_base)
        span = parse_int(args.image_span)
    except ValueError:
        ap.error("--image-base/--image-span must be integers (0x... allowed)")
    if base < 0 or span < 1:
        ap.error("--image-base must be >= 0 and --image-span > 0")

    warnings: List[str] = []
    if args.input_text:
        try:
            if args.input_text == "-":
                text = sys.stdin.read()
                path = "<stdin>"
            else:
                with open(args.input_text, "r", encoding="utf-8",
                          errors="replace") as fh:
                    text = fh.read()
                path = args.input_text
        except OSError as exc:
            raise SystemExit(f"perfsym: cannot read --input-text: {exc}")
        source = {"kind": "input-text", "path": path, "perf_cmd": None}
    else:
        text = perf_script(args.data, args.perf)
        source = {"kind": "perf-data", "path": args.data,
                  "perf_cmd": f"perf script -i {args.data} "
                              "-F comm,tid,ip,sym,dso --no-demangle"}

    samples, skipped = parse_perf_script(text)
    if skipped:
        warnings.append(f"skipped {skipped} unparsable perf-script lines")
    if not samples:
        warnings.append("no samples found in the input")

    if args.thread:
        needle = args.thread.lower()
        before = len(samples)
        samples = [s for s in samples
                   if needle in s.comm.lower() or args.thread == str(s.tid)]
        if len(samples) != before:
            warnings.append(f"--thread {args.thread!r}: kept "
                            f"{len(samples)} of {before} samples")
        else:
            warnings.append(f"--thread {args.thread!r}: no matching samples")

    resolver = SymbolResolver(args.image, args.symbolizer, base, span,
                              args.map_path, args.nm, args.objdump, warnings)
    resolved = resolver.resolve_all(samples)
    report = build_report(samples, resolver, resolved, args.top, source,
                          warnings)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=False))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
