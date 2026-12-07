#!/usr/bin/env python3
"""blackcheck.py <png> [--regions] [--ref <png>] [--json] [--size 640x360]

Default (no --regions): prints "<mean 0-255> <share of near-black pixels %>"
and exits 1 when the picture is black (mean under 10 and over 90 % of the
pixels under 16): a hung card or a game that draws nothing. bench.sh asks
after every screenshot and stops the run on two black ones in a row.

With --regions: scans 16x16 RGB cells for localized dark/red blobs (exit 0
always unless the whole frame is black).
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import tempfile
import unittest

from PIL import Image, ImageStat

CELL = 16
TILE_COLS = 16
TILE_ROWS = 9


def whole_frame(img: Image.Image) -> tuple[float, float]:
    gray = img.convert("L")
    gray.thumbnail((320, 180))
    mean = ImageStat.Stat(gray).mean[0]
    hist = gray.histogram()
    dark = sum(hist[:16]) * 100.0 / max(1, sum(hist))
    return mean, dark


def cell_masks(img: Image.Image, width: int, height: int) -> tuple[set[tuple[int, int]], set[tuple[int, int]], int, int]:
    rgb = img.convert("RGB").resize((width, height))
    px = rgb.load()
    cols = width // CELL
    rows = height // CELL
    dark_cells: set[tuple[int, int]] = set()
    red_cells: set[tuple[int, int]] = set()
    n_px = CELL * CELL
    for cy in range(rows):
        y0 = cy * CELL
        for cx in range(cols):
            x0 = cx * CELL
            sr = sg = sb = 0
            for y in range(y0, y0 + CELL):
                for x in range(x0, x0 + CELL):
                    r, g, b = px[x, y]
                    sr += r
                    sg += g
                    sb += b
            r = sr / n_px
            g = sg / n_px
            b = sb / n_px
            lum = (r + g + b) / 3.0
            mx = max(r, g, b)
            mn = min(r, g, b)
            sat = (mx - mn) / mx if mx > 0 else 0.0
            if lum < 24.0:
                dark_cells.add((cx, cy))
            if r > 50.0 and r > 1.5 * g and b < 0.9 * r and sat > 0.45:
                red_cells.add((cx, cy))
    return dark_cells, red_cells, cols, rows


def connected_blobs(cells: set[tuple[int, int]], total_area: int, min_pct: float) -> list[dict]:
    seen: set[tuple[int, int]] = set()
    blobs: list[dict] = []
    for start in sorted(cells):
        if start in seen:
            continue
        q = collections.deque([start])
        seen.add(start)
        comp: list[tuple[int, int]] = []
        while q:
            cx, cy = q.popleft()
            comp.append((cx, cy))
            for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
                if (nx, ny) in cells and (nx, ny) not in seen:
                    seen.add((nx, ny))
                    q.append((nx, ny))
        area_pct = len(comp) * (CELL * CELL) * 100.0 / max(1, total_area)
        if area_pct >= min_pct:
            xs = [c[0] for c in comp]
            ys = [c[1] for c in comp]
            blobs.append({
                "x": min(xs) * CELL,
                "y": min(ys) * CELL,
                "w": (max(xs) - min(xs) + 1) * CELL,
                "h": (max(ys) - min(ys) + 1) * CELL,
                "area_pct": round(area_pct, 2),
                "_cells": comp,
            })
    return blobs


def laplacian_variance(img: Image.Image, size: tuple[int, int] = (320, 180)) -> float:
    """4-neighbor discrete Laplacian variance on grayscale image (Pluto sharpness proxy)."""
    w, h = size
    gray = img.convert("L").resize((w, h))
    data = list(gray.getdata())
    if w < 3 or h < 3:
        return 0.0
    total = 0.0
    total_sq = 0.0
    count = (w - 2) * (h - 2)
    for y in range(1, h - 1):
        row_off = y * w
        up_off = row_off - w
        dn_off = row_off + w
        for x in range(1, w - 1):
            c = data[row_off + x]
            lap = (
                data[up_off + x]
                + data[dn_off + x]
                + data[row_off + x - 1]
                + data[row_off + x + 1]
                - 4 * c
            )
            total += lap
            total_sq += lap * lap
    mean_lap = total / count
    return max(0.0, (total_sq / count) - (mean_lap * mean_lap))


def tile_grid_metrics(
    img: Image.Image,
    width: int,
    height: int,
    ref_img: Image.Image | None = None,
) -> dict:
    """Pluto 16x9 tile grid: dark tiles (luma < 8), red tiles (R > 2.2*max(G,B) and R > 60),
    and Laplacian-variance sharpness ratio against an optional reference frame."""
    rgb = img.convert("RGB").resize((width, height))
    px = rgb.load()
    total_tiles = TILE_COLS * TILE_ROWS
    dark_tiles = 0
    red_tiles = 0
    for ty in range(TILE_ROWS):
        y0 = (ty * height) // TILE_ROWS
        y1 = ((ty + 1) * height) // TILE_ROWS
        for tx in range(TILE_COLS):
            x0 = (tx * width) // TILE_COLS
            x1 = ((tx + 1) * width) // TILE_COLS
            n_px = max(1, (x1 - x0) * (y1 - y0))
            sr = sg = sb = 0
            for y in range(y0, y1):
                for x in range(x0, x1):
                    r, g, b = px[x, y]
                    sr += r
                    sg += g
                    sb += b
            r = sr / n_px
            g = sg / n_px
            b = sb / n_px
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            if luma < 8.0:
                dark_tiles += 1
            if r > 60.0 and r > 2.2 * max(g, b):
                red_tiles += 1
    lap_var = laplacian_variance(img)
    lap_ratio = None
    if ref_img is not None:
        ref_var = laplacian_variance(ref_img)
        if ref_var > 1e-6:
            lap_ratio = round(lap_var / ref_var, 4)
    return {
        "tile_grid": f"{TILE_COLS}x{TILE_ROWS}",
        "tile_dark_pct": round(100.0 * dark_tiles / total_tiles, 2),
        "tile_red_pct": round(100.0 * red_tiles / total_tiles, 2),
        "laplacian_var": round(lap_var, 2),
        "laplacian_var_ratio": lap_ratio,
    }


def parse_size(raw: str) -> tuple[int, int]:
    parts = raw.lower().split("x")
    if len(parts) != 2:
        raise argparse.ArgumentTypeError(f"invalid --size {raw!r}, expected WxH")
    return int(parts[0]), int(parts[1])


def main() -> int:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("png", nargs="?")
    ap.add_argument("--regions", action="store_true")
    ap.add_argument("--ref")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--size", type=parse_size, default=(640, 360))
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()

    if a.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(_BlackcheckSelfTest)
        res = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if res.wasSuccessful() else 1

    if not a.png:
        ap.error("png is required unless --self-test is passed")

    img = Image.open(a.png)
    mean, dark = whole_frame(img)
    is_black = mean < 10 and dark > 90
    if not a.regions or is_black:
        print(f"{mean:.1f} {dark:.0f}")
        return 1 if is_black else 0

    width, height = a.size
    total_area = width * height
    ref_img = Image.open(a.ref) if a.ref else None
    dark_cells, red_cells, _, _ = cell_masks(img, width, height)
    dark_blobs = connected_blobs(dark_cells, total_area, 1.0)
    red_blobs = connected_blobs(red_cells, total_area, 0.5)
    tiles = tile_grid_metrics(img, width, height, ref_img=ref_img)

    dark_max = max((b["area_pct"] for b in dark_blobs), default=0.0)
    red_max = max((b["area_pct"] for b in red_blobs), default=0.0)

    if ref_img is not None:
        ref_dark, ref_red, _, _ = cell_masks(ref_img, width, height)
        new_dark_cells = sum(1 for b in dark_blobs for c in b["_cells"] if c not in ref_dark)
        new_red_cells = sum(1 for b in red_blobs for c in b["_cells"] if c not in ref_red)
        new_dark = round(new_dark_cells * (CELL * CELL) * 100.0 / max(1, total_area), 2)
        new_red = round(new_red_cells * (CELL * CELL) * 100.0 / max(1, total_area), 2)
    else:
        new_dark = round(sum(b["area_pct"] for b in dark_blobs), 2)
        new_red = round(sum(b["area_pct"] for b in red_blobs), 2)

    if a.json:
        clean_dark = [{k: v for k, v in b.items() if k != "_cells"} for b in dark_blobs]
        clean_red = [{k: v for k, v in b.items() if k != "_cells"} for b in red_blobs]
        print(json.dumps({
            "shot": os.path.basename(a.png),
            "mean": round(mean, 1),
            "dark_pct": round(dark),
            "dark_blobs": clean_dark,
            "red_blobs": clean_red,
            "dark_max_pct": round(dark_max, 2),
            "red_max_pct": round(red_max, 2),
            "new_dark_pct": new_dark,
            "new_red_pct": new_red,
            "tile_grid": tiles["tile_grid"],
            "tile_dark_pct": tiles["tile_dark_pct"],
            "tile_red_pct": tiles["tile_red_pct"],
            "laplacian_var": tiles["laplacian_var"],
            "laplacian_var_ratio": tiles["laplacian_var_ratio"],
        }))
    else:
        lap_note = (
            f" lapratio {tiles['laplacian_var_ratio']:.3f}"
            if tiles["laplacian_var_ratio"] is not None
            else ""
        )
        print(
            f"{mean:.1f} {dark:.0f} "
            f"darkblobs {len(dark_blobs)} darkmax {dark_max:.1f} "
            f"redblobs {len(red_blobs)} redmax {red_max:.1f} "
            f"newdark {new_dark:.1f} newred {new_red:.1f} "
            f"tiledark {tiles['tile_dark_pct']:.1f} tilered {tiles['tile_red_pct']:.1f}"
            f"{lap_note}"
        )
    return 0


class _BlackcheckSelfTest(unittest.TestCase):
    @staticmethod
    def _make_checkerboard(width: int = 640, height: int = 360) -> Image.Image:
        img = Image.new("RGB", (width, height), (120, 120, 120))
        px = img.load()
        for y in range(height):
            for x in range(width):
                v = 180 if ((x // 4 + y // 4) % 2 == 0) else 80
                px[x, y] = (v, v, v)
        return img

    @staticmethod
    def _paint_tile(img: Image.Image, tx: int, ty: int, rgb: tuple[int, int, int]) -> None:
        w, h = img.size
        x0 = (tx * w) // TILE_COLS
        x1 = ((tx + 1) * w) // TILE_COLS
        y0 = (ty * h) // TILE_ROWS
        y1 = ((ty + 1) * h) // TILE_ROWS
        px = img.load()
        for y in range(y0, y1):
            for x in range(x0, x1):
                px[x, y] = rgb

    def test_synthetic_png_tile_grid_and_exit_codes(self) -> None:
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as td:
            black_p = os.path.join(td, "black.png")
            ref_p = os.path.join(td, "ref.png")
            defect_p = os.path.join(td, "defect.png")
            blur_p = os.path.join(td, "blur.png")

            Image.new("RGB", (640, 360), (0, 0, 0)).save(black_p)

            ref_img = self._make_checkerboard()
            ref_img.save(ref_p)

            def_img = self._make_checkerboard()
            for tx in range(4):
                self._paint_tile(def_img, tx, 0, (2, 2, 2))
            for tx in range(3):
                self._paint_tile(def_img, tx, 1, (220, 20, 20))
            def_img.save(defect_p)

            Image.new("RGB", (640, 360), (130, 130, 130)).save(blur_p)

            def run_cli(*cli_args: str) -> tuple[int, str]:
                old_argv = sys.argv
                try:
                    sys.argv = ["blackcheck.py", *cli_args]
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = main()
                    return rc, buf.getvalue().strip()
                finally:
                    sys.argv = old_argv

            rc_blk, _ = run_cli(black_p)
            self.assertEqual(rc_blk, 1)
            rc_blk_reg, _ = run_cli(black_p, "--regions", "--json")
            self.assertEqual(rc_blk_reg, 1)

            rc_ref, out_ref = run_cli(ref_p, "--regions", "--ref", ref_p, "--json")
            self.assertEqual(rc_ref, 0)
            data_ref = json.loads(out_ref)
            self.assertEqual(data_ref["tile_grid"], "16x9")
            self.assertEqual(data_ref["tile_dark_pct"], 0.0)
            self.assertEqual(data_ref["tile_red_pct"], 0.0)
            self.assertEqual(data_ref["laplacian_var_ratio"], 1.0)

            rc_def, out_def = run_cli(defect_p, "--regions", "--ref", ref_p, "--json")
            self.assertEqual(rc_def, 0)
            data_def = json.loads(out_def)
            self.assertEqual(data_def["tile_dark_pct"], round(400.0 / 144.0, 2))
            self.assertEqual(data_def["tile_red_pct"], round(300.0 / 144.0, 2))
            self.assertIn("dark_blobs", data_def)
            self.assertIn("red_blobs", data_def)

            rc_blur, out_blur = run_cli(blur_p, "--regions", "--ref", ref_p, "--json")
            self.assertEqual(rc_blur, 0)
            data_blur = json.loads(out_blur)
            self.assertIsNotNone(data_blur["laplacian_var_ratio"])
            self.assertLess(data_blur["laplacian_var_ratio"], 0.05)


if __name__ == "__main__":
    sys.exit(main())
