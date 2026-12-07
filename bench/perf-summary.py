#!/usr/bin/env python3
"""perf-summary.py <perf.data> <pluto.exe> [--top N]

Where the game's processor time goes, from a `perf record -e cycles:u` of
its processes (bench.sh BENCH_PERF=1). Samples in pluto.exe (the layer, at
its preferred base 0x140000000 under Wine) are named from its .pdb with
llvm-symbolizer; samples in the title's own code are counted as "title";
Linux libraries (Wine's unix side, the NVIDIA driver, libc) keep perf's
names. Prints the top functions overall, then per thread name.
"""
import argparse
import collections
import re
import subprocess

TEXT_LO, TEXT_HI = 0x140001000, 0x141000000


def symbolize(exe, ips):
    """Function names for pluto.exe addresses, by llvm-symbolizer (reads
    the .pdb beside the exe)."""
    if not ips:
        return {}
    ips = sorted(ips)
    out = subprocess.run(
        ["llvm-symbolizer", "--obj", exe, "--functions=short", "--no-inlines", "--output-style=GNU"],
        input="".join(f"0x{ip:x}\n" for ip in ips), capture_output=True, text=True,
    ).stdout.splitlines()
    # GNU style: two lines per address (function, file:line).
    names = {}
    for ip, fn in zip(ips, out[0::2]):
        names[ip] = fn.strip() if fn.strip() not in ("", "??") else f"pluto+0x{ip - 0x140000000:x}"
    return names


def short(fn):
    """A Rust path without its generic arguments and hash, to group by."""
    fn = re.sub(r"<[^<>]*>", "", fn)
    fn = re.sub(r"<[^<>]*>", "", fn)
    fn = re.sub(r"::h[0-9a-f]{16}$", "", fn)
    return fn[:110]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("exe")
    ap.add_argument("--top", type=int, default=25)
    a = ap.parse_args()
    lines = subprocess.run(
        ["perf", "script", "-i", a.data, "-F", "comm,tid,ip,sym,dso", "--no-demangle"],
        capture_output=True, text=True, errors="replace",
    ).stdout.splitlines()
    rx = re.compile(r"^\s*(?P<comm>.+?)\s+(?P<tid>\d+)\s+(?P<ip>[0-9a-f]+)\s+(?P<sym>.*?)\s*\((?P<dso>[^)]*)\)\s*$")
    samples, ours = [], set()
    for l in lines:
        m = rx.match(l)
        if not m:
            continue
        ip = int(m["ip"], 16)
        samples.append((m["comm"].strip(), ip, m["sym"], m["dso"]))
        if TEXT_LO <= ip < TEXT_HI:
            ours.add(ip)
    names = symbolize(a.exe, ours)

    def where(ip, sym, dso):
        if TEXT_LO <= ip < TEXT_HI:
            return "pluto  " + short(names.get(ip, "?"))
        base = dso.rsplit("/", 1)[-1]
        # The title's code runs from anonymous memory: perf names it after
        # the JIT map it looks for (perf-<pid>.map).
        if base in ("[unknown]", "//anon", "[anon]", "") or base.startswith(("memfd", "perf-")):
            return "title / unmapped code"
        s = sym if sym and sym != "[unknown]" else "?"
        return f"{base}  {short(s)}"

    total = len(samples)
    if not total:
        print("no samples")
        return
    by_fn = collections.Counter(where(ip, s, d) for _, ip, s, d in samples)
    print(f"== {total} samples: top functions (all threads)")
    for fn, n in by_fn.most_common(a.top):
        print(f"  {n * 100 / total:5.1f} %  {fn}")
    by_thread = collections.Counter(c for c, *_ in samples)
    print("== by thread name")
    for comm, n in by_thread.most_common(12):
        top = collections.Counter(where(ip, s, d) for c, ip, s, d in samples if c == comm).most_common(3)
        print(f"  {n * 100 / total:5.1f} %  {comm}: " + "; ".join(f"{k} {v * 100 / n:.0f}%" for k, v in top))


if __name__ == "__main__":
    main()
