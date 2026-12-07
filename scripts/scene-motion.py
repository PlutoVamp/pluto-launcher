#!/usr/bin/env python3
"""scene-motion.py: did the camera actually move in an arm?

A character switch can drop the character in traffic or water, and a run can die
there - on a respawn screen the camera does not move and the late window measures
nothing. The test setup already writes screenshots at fixed times, so this compares
consecutive ones and flags a static tail.

    scripts/scene-motion.py ab-clock-bar1528 ab-clock-bar15282
    scripts/scene-motion.py --self-test

`mean|diff|` is the mean absolute difference over the RGB channels, 0-255. A
moving camera gives tens; a frozen or menu frame gives a fraction of one. The
default "static" line is 1.0; --static sets another.
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    from PIL import Image, ImageChops
except ImportError:  # pragma: no cover
    print("scene-motion: needs Pillow (python3 -c 'import PIL')", file=sys.stderr)
    raise SystemExit(2)

ROOT = Path(__file__).resolve().parent.parent
# The fixed times bench.sh writes into the world, in order.
TIMES = ("t50", "t110", "t170", "t230", "t290")


def mean_diff(a: Path, b: Path) -> float:
    ia, ib = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    if ia.size != ib.size:
        return float("nan")
    hist = ImageChops.difference(ia, ib).convert("L").histogram()
    total = sum(hist)
    return sum(i * c for i, c in enumerate(hist)) / total if total else 0.0


def arm(name: str, static: float) -> int:
    shots = ROOT / "bench"
    pairs, missing = [], []
    for before, after in zip(TIMES, TIMES[1:]):
        a = shots / f"shot-{name}-{before}.png"
        b = shots / f"shot-{name}-{after}.png"
        if a.exists() and b.exists():
            pairs.append((before, after, mean_diff(a, b)))
        else:
            missing.append(before if not a.exists() else after)
    if not pairs:
        print(f"{name}: no fixed-time screenshots ({', '.join(missing)})")
        return 2
    tail = pairs[-1][2]
    state = "STATIC TAIL" if tail < static else "moving"
    print(f"{name}: " + "  ".join(f"{b}->{a} {d:5.1f}" for b, a, d in pairs)
          + f"   tail {tail:5.1f}  {state}")
    return 0 if tail >= static else 1


def self_test() -> int:
    import tempfile
    a = Image.new("RGB", (8, 8), (10, 10, 10))
    b = Image.new("RGB", (8, 8), (200, 200, 200))
    tmp = Path(tempfile.mkdtemp()) / "x.png"
    b.save(tmp)
    assert mean_diff(tmp, tmp) == 0.0
    a.save(tmp.with_name("y.png"))
    assert mean_diff(tmp, tmp.with_name("y.png")) == 190.0
    print("self-test: ok")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        return self_test()
    static = 1.0
    names = []
    i = 0
    while i < len(argv):
        if argv[i] == "--static":
            static = float(argv[i + 1])
            i += 2
            continue
        names.append(argv[i])
        i += 1
    if not names:
        print(__doc__, file=sys.stderr)
        return 2
    return max(arm(n, static) for n in names)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
