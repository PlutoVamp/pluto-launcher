#!/usr/bin/env python3
"""flickercheck.py <video> [--out <prefix>]

A few seconds of video with the camera standing still (bench.sh records it
at each look of the look around with BENCH_VIDEO=1). A flash is a block whose
colour jumps for a frame or two and comes back (A -> B -> A): trees flashing
colours, a texture swapped for a stand-in and back. What moves (people, the
sea, leaves in the wind, boats) changes smoothly or goes on changing, so it
is not counted.

Prints: "<video> frames <n> flashes <events> blocks <n> worst <block> (<n>)".
With --out, writes <prefix>-flash.png (the frame most flashed, darkened,
flashing blocks in red) and <prefix>-flashframe.png (the flashed frame
itself at full size, for a look at what showed).
"""
import os
import subprocess
import sys

import numpy as np
from PIL import Image

W, H = 640, 360
BLOCK = int(os.environ.get("FLICKER_BLOCK", "4"))  # 16 px at 2560
JUMP = float(os.environ.get("FLICKER_JUMP", "50"))  # mean colour jump 0-255
BACK = float(os.environ.get("FLICKER_BACK", "0.35"))  # came back within this share
SPAN = int(os.environ.get("FLICKER_SPAN", "3"))  # frames the flash may last


def frames(path):
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-vf", f"scale={W}:{H}",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    n = len(raw) // (W * H * 3)
    full = np.frombuffer(raw[: n * W * H * 3], np.uint8).reshape(n, H, W, 3)
    # The game draws ~20 frames a second, the video has 60: keep each new
    # picture once.
    keep = [0]
    for i in range(1, n):
        if np.abs(full[i].astype(np.int16) - full[keep[-1]]).mean() > 0.4:
            keep.append(i)
    return full[keep], np.array(keep)


def blocks(f):
    h, w = H // BLOCK, W // BLOCK
    return f[: h * BLOCK, : w * BLOCK].reshape(h, BLOCK, w, BLOCK, 3).astype(np.float32).mean(axis=(1, 3))


def main() -> int:
    args = sys.argv[1:]
    out = None
    if "--out" in args:
        i = args.index("--out")
        out = args[i + 1]
        del args[i : i + 2]
    path = args[0]
    fr, idx = frames(path)
    b = np.stack([blocks(f) for f in fr])  # t, by, bx, 3
    count = np.zeros(b.shape[1:3], np.int32)
    best_t, best_n = 0, 0
    for t in range(1, len(b) - 1):
        jump = np.abs(b[t] - b[t - 1]).mean(axis=2)
        hit = np.zeros_like(count, bool)
        for s in range(1, SPAN + 1):
            if t + s >= len(b):
                break
            back = np.abs(b[t + s] - b[t - 1]).mean(axis=2)
            hit |= (jump > JUMP) & (back < BACK * jump)
        count += hit
        if hit.sum() > best_n:
            best_t, best_n = t, int(hit.sum())
    events = int(count.sum())
    nblocks = int((count > 0).sum())
    wy, wx = np.unravel_index(count.argmax(), count.shape)
    print(f"{os.path.basename(path)} frames {len(b)} flashes {events} blocks {nblocks} "
          f"worst {wx * BLOCK * 4},{wy * BLOCK * 4} ({count.max()})")
    if out and events:
        f = Image.fromarray(fr[best_t])
        f.save(f"{out}-flashframe.png")
        img = Image.fromarray((fr[best_t - 1].astype(np.float32) * 0.6).astype(np.uint8)).resize((W * 2, H * 2))
        px = img.load()
        for y, x in zip(*np.nonzero(count)):
            for dx in range(BLOCK * 2):
                for dy in (0, BLOCK * 2 - 1):
                    px[x * BLOCK * 2 + dx, y * BLOCK * 2 + dy] = (255, 0, 0)
                    px[x * BLOCK * 2 + dy, y * BLOCK * 2 + dx] = (255, 0, 0)
        img.save(f"{out}-flash.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
