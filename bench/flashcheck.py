#!/usr/bin/env python3
"""flashcheck.py <shot-a.png> <shot-b.png> [<shot-c.png> ...] [--out <png>]

Screenshots taken a second or so apart with the camera standing still
(bench.sh's burst after each look of the look around): what changes between
them while nothing should is a flash (trees flashing colours, a texture
swapped for a stand-in and back). Moving things (the sea, people, cars,
leaves in the wind) change too, but softly and spread out; a flash is a
large jump in colour over a block.

Prints one line per pair: "<a> <b> flash <share of 16x16 blocks %>
stand-in <share of magenta/purple pixels in b %>" and, with --out, writes
the last frame darkened with the flashing blocks in red (for a look).
Exits 0 always: it reports, bench.sh decides nothing from it.

Stand-ins: the light stand-in's magenta and the "purple" of textures not
there yet; a share above ~0.5 % of the picture is worth a look.
"""
import sys

from PIL import Image, ImageChops, ImageDraw

W, H = 640, 360  # compared at this size: noise and sub-pixel shimmer gone
BLOCK = int(__import__("os").environ.get("FLASH_BLOCK", "8"))  # pixels at W x H (16 at 1280, 32 at 2560)
JUMP = int(__import__("os").environ.get("FLASH_JUMP", "70"))  # mean colour jump in a block (0-255)


def load(path):
    return Image.open(path).convert("RGB").resize((W, H), Image.BILINEAR)


def purple_share(img):
    px = img.get_flattened_data() if hasattr(img, "get_flattened_data") else img.getdata()
    n = 0
    for r, g, b in px:
        # Magenta to violet, saturated, not dark: r and b well above g.
        if r > 90 and b > 90 and g < 0.55 * min(r, b) and abs(r - b) < 120:
            n += 1
    return 100.0 * n / (W * H)


def flash_blocks(a, b):
    diff = ImageChops.difference(a, b).convert("L")  # mean of channels
    blocks = []
    for y in range(0, H, BLOCK):
        for x in range(0, W, BLOCK):
            box = diff.crop((x, y, x + BLOCK, y + BLOCK))
            hist = box.histogram()
            mean = sum(i * c for i, c in enumerate(hist)) / (BLOCK * BLOCK)
            if mean >= JUMP:
                blocks.append((x, y))
    total = (W // BLOCK) * (H // BLOCK)
    return blocks, 100.0 * len(blocks) / total


def main() -> int:
    args = sys.argv[1:]
    out = None
    if "--out" in args:
        i = args.index("--out")
        out = args[i + 1]
        del args[i : i + 2]
    if len(args) < 2:
        print(__doc__.strip().splitlines()[0], file=sys.stderr)
        return 2
    imgs = [load(p) for p in args]
    marked = set()
    for (pa, a), (pb, b) in zip(zip(args, imgs), zip(args[1:], imgs[1:])):
        blocks, share = flash_blocks(a, b)
        marked.update(blocks)
        name = lambda p: p.rsplit("/", 1)[-1]
        print(f"{name(pa)} {name(pb)} flash {share:.2f} % stand-in {purple_share(b):.2f} %")
    if out:
        base = Image.open(args[-1]).convert("RGB")
        sx, sy = base.width / W, base.height / H
        base = base.point(lambda v: v * 6 // 10)
        draw = ImageDraw.Draw(base)
        for x, y in marked:
            draw.rectangle(
                (x * sx, y * sy, (x + BLOCK) * sx - 1, (y + BLOCK) * sy - 1),
                outline=(255, 0, 0),
                width=3,
            )
        base.save(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
