/* evidence.js — the data for this page: window.EVIDENCE = {...}.
 *
 * Schema pluto.evidence/2. This copy is generated from
 * bench/fixtures/fixture-fail.json (release-soak1e, 2026-12-02) so the page
 * can be opened and tested before a new release exists. Replace it with a
 * real export: bench/evidence-export.py --summary ... --report ... --gates ...
 * --memory ... --release ... --out evidence.js
 */
window.EVIDENCE = {
  "schema": "pluto.evidence/2",
  "generated_at": "2026-12-02T18:47:00Z",
  "release": {
    "name": "community-alpha",
    "commit": "b90bb90c8a6c",
    "driver": "620.70.06",
    "kernel": "7.3.4",
    "gpu": "RTX 5070 12 GB",
    "profile": {
      "console": "Series S",
      "resolution": "1280x720",
      "output": "1920x1080",
      "ray_tracing": "off",
      "frame_generation": "off",
      "fps_cap": 30
    }
  },
  "gates": [
    {
      "id": "R0",
      "title": "Preconditions",
      "status": "pass",
      "detail": "lock NONE; no REBOOT-REQUIRED; driver 620.70.06; idle 1462 MB"
    },
    {
      "id": "R1a",
      "title": "No device or runtime fault",
      "status": "pass",
      "measured": 0,
      "unit": "faults",
      "bound": 0,
      "bound_unit": "faults",
      "detail": "0 Xid, 0 PBENTRY, 0 assert"
    },
    {
      "id": "R1b",
      "title": "Zero allocation failures",
      "status": "pass",
      "measured": 0,
      "unit": "0x51 lines",
      "bound": 0,
      "bound_unit": "0x51 lines",
      "detail": "cold soak only"
    },
    {
      "id": "R1",
      "title": "1800 s cold + warm soak",
      "status": "pass",
      "measured": 1800,
      "unit": "s",
      "detail": "cold soak ran to 1800 s, clean exit"
    },
    {
      "id": "R2",
      "title": "Three consecutive starts",
      "status": "not_judged",
      "detail": "not run for this release"
    },
    {
      "id": "R3",
      "title": "Performance reported",
      "status": "pass",
      "detail": "absolute median/p10/p95/>60 ms published"
    },
    {
      "id": "R4",
      "title": "Packaging (retired)",
      "status": "retired",
      "detail": "folded into R8 and the README"
    },
    {
      "id": "R5",
      "title": "Bounded host memory growth",
      "status": "fail",
      "measured": 1688,
      "unit": "MB",
      "bound": 256,
      "bound_unit": "MB",
      "detail": "steady 300-1800 s; tail 0.94 MB/s vs 0.10"
    },
    {
      "id": "R6",
      "title": "Both saves load",
      "status": "not_judged",
      "detail": "not run for this release"
    },
    {
      "id": "R7",
      "title": "Driver pin",
      "status": "pass",
      "detail": "620.70.06 in kernel module and Vulkan ICD"
    },
    {
      "id": "R8",
      "title": "Reproducible build",
      "status": "not_judged",
      "detail": "second clean build not run"
    }
  ],
  "perf": {
    "median_ms": 43.8,
    "p10_ms": 6.7,
    "p95_ms": 71.2,
    "over_threshold_ms": 60,
    "over_threshold_count": 101,
    "samples": 348,
    "target_ms": 33.3,
    "target_met": false
  },
  "runs": [
    {
      "name": "release-soak1e",
      "seconds": 1800,
      "rc": 0,
      "fps_median": 22.9,
      "ms_median": 43.8,
      "vram_peak_mb": 11553,
      "no_room": "343/343",
      "no_room_pct": 100,
      "kernel_errors": 0,
      "named_start_mb": 326,
      "named_end_mb": 2014,
      "verdict": "fail",
      "log": "release-soak1e.out"
    }
  ],
  "memory": {
    "run": "release-soak1e",
    "warmup_s": 300,
    "steady_start_s": 300,
    "baseline_mb": 326,
    "steady_cap_mb": 256,
    "bound_mbps": 0.1,
    "points": [
      {
        "t_s": 0,
        "named_mb": 326
      },
      {
        "t_s": 300,
        "named_mb": 712
      },
      {
        "t_s": 600,
        "named_mb": 1010
      },
      {
        "t_s": 900,
        "named_mb": 1302
      },
      {
        "t_s": 1200,
        "named_mb": 1490
      },
      {
        "t_s": 1500,
        "named_mb": 1840
      },
      {
        "t_s": 1800,
        "named_mb": 2014
      }
    ],
    "steady_delta_mb": 1688,
    "tail_mbps": 0.94,
    "verdict": "fail"
  },
  "known_limits": [
    "33.3 ms is not met: 43.8 ms median in a desktop session.",
    "12 GB VRAM is the floor; no_room is 100 % at 11.5 GB peak.",
    "System memory grows about 1.7 GB per 30 minutes until the leak is fixed."
  ]
};
