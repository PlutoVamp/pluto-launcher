#!/usr/bin/env python3
"""nvml_join.py [<nvml-out-dir> <game-log.txt>]

Join a bench run's 5 s game stats blocks (UTC) with out-of-process NVML samples
(`nvidia-smi dmon -s pucvmet -d 1 -o DT` -> dmon.log, `--query-gpu ... -lms 500`
-> nvml_500ms.csv) and apply the pre-registered gpu-truth rule (card-bound if
utilization.gpu >= 85 % in >= 60 % of world blocks; wait-bound if <= 60 % in
>= 60 %; else mixed). Read-only on its inputs; writes decision.json into the
NVML dir. Adapted from a local GPU-truth join (
2026-12-01) so the method survives a reboot; only paths and one label changed.
With no arguments it re-runs the gpu-truth run.
"""
import re, pathlib, statistics, datetime, json, sys

OUT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "bench/gpu-truth-v082old-nvml-20261201T182440Z")
GAME = pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "bench/bench-ab-gpu-truth-v082old.log.txt")

TS = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)Z")
FT = re.compile(r"frame_times: frame times: \d+ frames, median ([\d.]+) ms")
BUSY = re.compile(r"the card about (\d+)% busy by this count")

blocks = []
last_ft = None
for line in GAME.read_text(encoding="utf-8", errors="replace").splitlines():
    m = TS.match(line)
    if not m:
        continue
    t = datetime.datetime.fromisoformat(m.group(1)).replace(tzinfo=datetime.timezone.utc)
    if (mf := FT.search(line)):
        last_ft = float(mf.group(1))
    if (mb := BUSY.search(line)):
        blocks.append({"t": t, "frame_ms": last_ft, "busy": int(mb.group(1))})

# World load proxy: the first stats block (first card-busy line) after load.
world = blocks[0]["t"]

def dmon_rows():
    rows = []
    for line in (OUT / "dmon.log").read_text().splitlines():
        p = line.split()
        if len(p) < 24 or not re.fullmatch(r"\d{8}", p[0]):
            continue
        t = datetime.datetime.strptime(p[0] + " " + p[1], "%Y%m%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        num = {}
        for key, idx in [("pwr",3),("sm",6),("mem",7),("mclk",12),("pclk",13),("pviol",14),("tviol",15),("fb",16),("bar1",17),("rxpci",22),("txpci",23)]:
            try: num[key] = float(p[idx])
            except ValueError: num[key] = None
        rows.append((t, num))
    return rows

def nvml_rows():
    rows = []
    for line in (OUT / "nvml_500ms.csv").read_text().splitlines()[1:]:
        p = [x.strip() for x in line.split(",")]
        if len(p) < 10 or not p[0]:
            continue
        t = datetime.datetime.strptime(p[0], "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=datetime.timezone.utc)
        def f(x):
            try: return float(x)
            except ValueError: return None
        rows.append((t, {"util_gpu": f(p[1]), "util_mem": f(p[2]), "pwr": f(p[6]), "gclk": f(p[7]), "mclk": f(p[8])}))
    return rows

dmon, nvml = dmon_rows(), nvml_rows()
print(f"clock_ref: {(OUT/'clock_ref.txt').read_text().strip()}")
print(f"dmon first/last UTC: {dmon[0][0].time()} / {dmon[-1][0].time()}")
print(f"nvml first/last UTC: {nvml[0][0].time()} / {nvml[-1][0].time()}")
print(f"world proxy (first frame report) UTC: {world.time()} ; exclusion ends {(world+datetime.timedelta(seconds=60)).time()}")

def between(rows, lo, hi):
    return [v for t, v in rows if lo < t <= hi]

def mean(vals):
    vals = [v for v in vals if v is not None]
    return statistics.mean(vals) if vals else None

decided = []
for i, b in enumerate(blocks):
    if i == 0:
        continue
    lo, hi = blocks[i-1]["t"], b["t"]
    if hi <= world + datetime.timedelta(seconds=60) or b["busy"] < 60:
        continue
    d, n = between(dmon, lo, hi), between(nvml, lo, hi)
    if not d or not n:
        continue
    rec = {
        "t": str(hi.time()), "frame_ms": b["frame_ms"], "busy": b["busy"],
        "util_gpu": mean([r["util_gpu"] for r in n]),
        "sm": mean([r["sm"] for r in d]), "mem": mean([r["mem"] for r in d]),
        "pwr_dmon": mean([r["pwr"] for r in d]), "pwr_nvml": mean([r["pwr"] for r in n]),
        "pclk": mean([r["pclk"] for r in d]), "mclk": mean([r["mclk"] for r in d]),
        "fb": mean([r["fb"] for r in d]), "bar1": mean([r["bar1"] for r in d]),
        "rxpci": mean([r["rxpci"] for r in d]), "txpci": mean([r["txpci"] for r in d]),
        "pviol": mean([r["pviol"] for r in d]), "tviol": mean([r["tviol"] for r in d]),
        "gclk_nvml": mean([r["gclk"] for r in n]),
    }
    decided.append(rec)

N = len(decided)
ge85 = sum(1 for r in decided if r["util_gpu"] is not None and r["util_gpu"] >= 85)
le60 = sum(1 for r in decided if r["util_gpu"] is not None and r["util_gpu"] <= 60)
print(f"\nblocks total={len(blocks)} world blocks after exclusion+busy filter N={N}  n>=85%={ge85}  n<=60%={le60}")
if N and ge85 / N >= 0.60: verdict = "CARD-BOUND"
elif N and le60 / N >= 0.60: verdict = "CPU/WAIT-BOUND"
else: verdict = "MIXED"
print(f"PRE-REGISTERED VERDICT: {verdict}")

def pct(vals, q):
    vals = sorted(v for v in vals if v is not None)
    if not vals: return None
    k = (len(vals)-1)*q
    lo, hi = int(k), min(int(k)+1, len(vals)-1)
    return vals[lo] + (vals[hi]-vals[lo])*(k-lo)

metrics = ["frame_ms","busy","util_gpu","sm","mem","pwr_dmon","pwr_nvml","pclk","mclk","fb","bar1","rxpci","txpci","pviol","tviol","gclk_nvml"]
print("\n| metric | p50 | p90 |")
print("|---|---:|---:|")
for m in metrics:
    vals = [r[m] for r in decided]
    p50, p90 = pct(vals, .5), pct(vals, .9)
    print(f"| {m} | {p50:.2f} | {p90:.2f} |" if p50 is not None else f"| {m} | n/a | n/a |")

if verdict == "CARD-BOUND":
    pwr = pct([r["pwr_nvml"] for r in decided], .5)
    rxp = pct([r["rxpci"] for r in decided], .5)
    print(f"\nsub-class inputs: median pwr_nvml={pwr} W, median rxpci={rxp} MB/s")
    if pwr >= 150: print("sub-class: shader/VRAM-compute bound (pwr >=150 W)")
    elif pwr < 125 and rxp >= 1000: print("sub-class: VRAM -> system-memory paging over PCIe (GB/s rxpci)")
    elif pwr < 125 and 140 <= rxp <= 300: print("sub-class: low occupancy / many tiny dispatches (rxpci 140-300 MB/s) — INFERRED from AMD")
    elif 125 <= pwr <= 150: print("sub-class: unclear (125-150 W); report numbers only")
    else: print("sub-class: no bucket matched; report numbers only")

(OUT / "decision.json").write_text(json.dumps({
    "verdict": verdict, "N": N, "ge85": ge85, "le60": le60,
    "world_utc": str(world), "p50": {m: pct([r[m] for r in decided], .5) for m in metrics},
    "p90": {m: pct([r[m] for r in decided], .9) for m in metrics},
}, indent=2))
