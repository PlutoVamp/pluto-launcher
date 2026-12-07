#!/usr/bin/env python3
"""Read-only GPU/VRAM profile for PC users.

    scripts/gpu-profile.py
    scripts/gpu-profile.py --json

Detects NVIDIA or AMD, prints the card/driver/VRAM and a conservative launch
profile. It never launches, benches or changes a setting. The profile is a
recommendation, not a measurement.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path


def run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def nvidia() -> dict | None:
    out = run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,utilization.gpu,memory.used",
               "--format=csv,noheader,nounits"])
    if not out:
        return None
    parts = [p.strip() for p in out.splitlines()[0].split(",")]
    if len(parts) < 5:
        return None
    try:
        return {"vendor": "nvidia", "name": parts[0], "vram_mb": int(float(parts[1])),
                "driver": parts[2], "gpu_util_pct": int(float(parts[3])),
                "vram_used_mb": int(float(parts[4])), "source": "nvidia-smi"}
    except ValueError:
        return None


def amd_sysfs() -> dict | None:
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        dev = card / "device"
        try:
            vendor = (dev / "vendor").read_text().strip()
            if vendor != "0x1002":
                continue
            total = int((dev / "mem_info_vram_total").read_text().strip()) // (1024 * 1024)
            used = int((dev / "mem_info_vram_used").read_text().strip()) // (1024 * 1024)
            return {"vendor": "amd", "name": "AMD GPU", "vram_mb": total,
                    "driver": "", "gpu_util_pct": None, "vram_used_mb": used,
                    "source": "sysfs"}
        except (OSError, ValueError):
            continue
    return None


def amd_cli() -> dict | None:
    out = run(["rocm-smi", "--showproductname", "--showmeminfo", "vram", "--json"])
    if out:
        try:
            data = json.loads(out)
            for key, row in data.items():
                if not isinstance(row, dict):
                    continue
                total = row.get("VRAM Total Memory (B)")
                used = row.get("VRAM Total Used Memory (B)")
                if total:
                    return {"vendor": "amd", "name": str(key), "vram_mb": int(total) // (1024 * 1024),
                            "driver": "", "gpu_util_pct": None,
                            "vram_used_mb": int(used) // (1024 * 1024) if used else None,
                            "source": "rocm-smi"}
        except (ValueError, TypeError):
            pass
    out = run(["amd-smi", "static", "--json"])
    if out:
        try:
            data = json.loads(out)
            gpu = (data.get("gpu") or [{}])[0]
            return {"vendor": "amd", "name": gpu.get("market_name") or "AMD GPU",
                    "vram_mb": int(gpu.get("vram", {}).get("size", 0)) // (1024 * 1024),
                    "driver": "", "gpu_util_pct": None, "vram_used_mb": None,
                    "source": "amd-smi"}
        except (ValueError, TypeError, AttributeError):
            pass
    return None


def profile(vram_mb: int) -> dict:
    if vram_mb < 8000:
        return {"name": "low-vram", "resolution": "1280x720", "texture_max": 512,
                "vram_budget_mb": max(4096, vram_mb - 1500), "rt": "off", "fg": "off",
                "note": "below the 8 GB floor used for the current profiles; expect limits"}
    if vram_mb < 10000:
        return {"name": "8gb", "resolution": "1280x720", "texture_max": 1024,
                "vram_budget_mb": 6500, "rt": "off", "fg": "off",
                "note": "8 GB class; keep the sampler under ~7.5 GB"}
    if vram_mb < 12000:
        return {"name": "10gb", "resolution": "1280x720", "texture_max": 1024,
                "vram_budget_mb": 7500, "rt": "off", "fg": "off",
                "note": "10 GB target; level-camera SSIM still required"}
    if vram_mb < 16000:
        return {"name": "12gb", "resolution": "1280x720", "texture_max": 1024,
                "vram_budget_mb": 7500, "rt": "off", "fg": "off",
                "note": "current reference card; 1440p is opt-in"}
    return {"name": "16gb+", "resolution": "2560x1440", "texture_max": 2048,
            "vram_budget_mb": 12000, "rt": "experimental", "fg": "off",
            "note": "1440p with ray tracing is not promoted by default"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    gpu = nvidia() or amd_cli() or amd_sysfs()
    if gpu is None:
        print("gpu-profile: no NVIDIA or AMD GPU detected", flush=True)
        return 1
    gpu["profile"] = profile(int(gpu["vram_mb"]))
    gpu["support"] = ("nvidia: measured line" if gpu["vendor"] == "nvidia"
                      else "amd: unsupported; needs a separate backend variant and a test rig")
    if args.json:
        print(json.dumps(gpu, indent=2))
    else:
        p = gpu["profile"]
        print(f"{gpu['vendor']}: {gpu['name']}  {gpu['vram_mb']} MB  driver={gpu['driver'] or '?'}")
        print(f"now: {gpu.get('vram_used_mb')} MB used, GPU {gpu.get('gpu_util_pct')}%")
        print(f"profile: {p['name']}  {p['resolution']}  texture_max={p['texture_max']}  "
              f"vram_budget_mb={p['vram_budget_mb']}  rt={p['rt']}  fg={p['fg']}")
        print(f"note: {p['note']}")
        print(f"support: {gpu['support']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
