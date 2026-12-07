#!/usr/bin/env python3
"""Sanitize bench/experiments.jsonl and build the static Pluto Launcher site."""

from __future__ import annotations

import argparse
import html
import json
import pathlib
import re
import shutil
import sys
from typing import Any

ALLOWLIST_FIELDS = (
    "ts_utc",
    "label",
    "secs",
    "fps_median",
    "frame_p50_ms",
    "frame_p95_ms",
    "frame_p99_ms",
    "hitches_gt_50ms",
    "preparing_ms",
    "copy_back_ms",
    "cpu_work_ms",
    "vram_peak_mb",
    "no_room_pct",
    "driver_errors",
)

FORBIDDEN_PATTERNS = (
    re.compile(r"/home/", re.IGNORECASE),
    re.compile(r"bench/bench-"),
    re.compile(r"\.log\.txt\b"),
)


def classify_run(label: str) -> tuple[str, str, str]:
    """Return (category, verdict_text, pill_class) from a sanitized arm label."""
    if label.endswith("_wr") or label.endswith("_wm") or "_bar768" in label:
        return ("rejected", "REJECTED", "pill-rejected")
    if "v082new" in label:
        return ("active", "REBASE TEST", "pill-open")
    if "gpu-truth" in label or "stepd-perf" in label:
        return ("active", "DIAGNOSTIC", "pill-muted")
    return ("control", "CONTROL", "pill-closed")


def sanitize_ledger(jsonl_path: pathlib.Path) -> list[dict[str, Any]]:
    """Read bench/experiments.jsonl and emit strictly allowlisted public rows."""
    rows: list[dict[str, Any]] = []
    if not jsonl_path.exists():
        return rows
    for raw in jsonl_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        src = json.loads(line)
        item: dict[str, Any] = {}
        for key in ALLOWLIST_FIELDS:
            if key in src:
                item[key] = src[key]
        label = str(item.get("label", ""))
        cat, verdict, pill = classify_run(label)
        item["category"] = cat
        item["verdict"] = verdict
        item["pill_class"] = pill
        rows.append(item)
    return rows


def fmt_num(val: Any, decimals: int = 1) -> str:
    if val is None:
        return "—"
    if isinstance(val, int):
        return f"{val:,}"
    if isinstance(val, float):
        return f"{val:,.{decimals}f}"
    return html.escape(str(val))


def render_preview_rows(rows: list[dict[str, Any]], limit: int = 5) -> str:
    out: list[str] = []
    for r in reversed(rows[-limit:]):
        out.append(
            "<tr>"
            f"<td class=\"mono\">{html.escape(str(r.get('ts_utc', '')))}</td>"
            f"<td class=\"mono\">{html.escape(str(r.get('label', '')))}</td>"
            f"<td><span class=\"pill {r['pill_class']}\">{r['verdict']}</span></td>"
            f"<td class=\"num\">{fmt_num(r.get('secs'), 1)}</td>"
            f"<td class=\"num\">{fmt_num(r.get('fps_median'), 2)}</td>"
            f"<td class=\"num\">{fmt_num(r.get('frame_p50_ms'), 2)}</td>"
            f"<td class=\"num\">{fmt_num(r.get('frame_p95_ms'), 2)}</td>"
            f"<td class=\"num\">{fmt_num(r.get('vram_peak_mb'), 0)}</td>"
            "</tr>"
        )
    return "\n        ".join(out)


def render_ledger_rows(rows: list[dict[str, Any]]) -> str:
    out: list[str] = []
    for r in reversed(rows):
        ts = html.escape(str(r.get("ts_utc", "")))
        lbl = html.escape(str(r.get("label", "")))
        out.append(
            f"<tr data-category=\"{r['category']}\">"
            f"<td class=\"mono\" data-val=\"{ts}\">{ts}</td>"
            f"<td class=\"mono\" data-val=\"{lbl}\">{lbl}</td>"
            f"<td data-val=\"{r['verdict']}\"><span class=\"pill {r['pill_class']}\">{r['verdict']}</span></td>"
            f"<td class=\"num\" data-val=\"{r.get('secs') or 0}\">{fmt_num(r.get('secs'), 1)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('fps_median') or 0}\">{fmt_num(r.get('fps_median'), 2)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('frame_p50_ms') or 0}\">{fmt_num(r.get('frame_p50_ms'), 2)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('frame_p95_ms') or 0}\">{fmt_num(r.get('frame_p95_ms'), 2)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('hitches_gt_50ms') or 0}\">{fmt_num(r.get('hitches_gt_50ms'), 0)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('preparing_ms') or 0}\">{fmt_num(r.get('preparing_ms'), 2)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('copy_back_ms') or 0}\">{fmt_num(r.get('copy_back_ms'), 2)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('vram_peak_mb') or 0}\">{fmt_num(r.get('vram_peak_mb'), 0)}</td>"
            f"<td class=\"num\" data-val=\"{r.get('no_room_pct') or 0}\">{fmt_num(r.get('no_room_pct'), 1)}</td>"
            "</tr>"
        )
    return "\n        ".join(out)


def render_ledger_svg(rows: list[dict[str, Any]], band: tuple[float, float]) -> str:
    """Build-time inline SVG comparing sanitized arms against 30 fps target."""
    row_h = 26
    top_pad = 32
    bot_pad = 30
    left_x = 240
    chart_w = 560
    max_fps = 35.0
    width = 1040
    height = top_pad + len(rows) * row_h + bot_pad

    def x_pos(fps: float) -> float:
        clamped = max(0.0, min(max_fps, fps))
        return left_x + (clamped / max_fps) * chart_w

    x30 = x_pos(30.0)
    x_ctrl_lo = x_pos(band[0])
    x_ctrl_hi = x_pos(band[1])

    parts = [
        f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Sanitized FPS comparison chart">',
        '<style>'
        '.ax { stroke: var(--hairline); stroke-width: 1; }'
        '.band { fill: var(--surface-alt); }'
        '.tgt { stroke: var(--accent); stroke-width: 1.5; stroke-dasharray: 4 3; }'
        '.lbl { fill: var(--ink); font-family: "JetBrains Mono", "Fira Code", monospace; font-size: 11px; }'
        '.mut { fill: var(--ink-muted); font-family: "JetBrains Mono", "Fira Code", monospace; font-size: 10px; }'
        '.dot-ctrl { fill: var(--status-closed); }'
        '.dot-rej { fill: var(--status-rejected); }'
        '.dot-act { fill: var(--status-open); }'
        '</style>',
        f'<rect class="band" x="{x_ctrl_lo:.1f}" y="{top_pad - 6}" width="{x_ctrl_hi - x_ctrl_lo:.1f}" height="{len(rows) * row_h + 6}"/>',
    ]

    for tick in (0, 10, 20, 25, 30, 35):
        xt = x_pos(float(tick))
        parts.append(f'<line class="ax" x1="{xt:.1f}" y1="{top_pad - 6}" x2="{xt:.1f}" y2="{height - bot_pad}"/>')
        parts.append(f'<text class="mut" x="{xt:.1f}" y="{height - 10}" text-anchor="middle">{tick} fps</text>')

    parts.append(f'<line class="tgt" x1="{x30:.1f}" y1="{top_pad - 12}" x2="{x30:.1f}" y2="{height - bot_pad}"/>')
    parts.append(f'<text class="mut" x="{x30 + 4:.1f}" y="{top_pad - 16}">30 fps target (33.3 ms)</text>')

    for idx, r in enumerate(reversed(rows)):
        y = top_pad + idx * row_h + 12
        fps = float(r.get("fps_median") or 0.0)
        p95 = float(r.get("frame_p95_ms") or 0.0)
        p95_fps = (1000.0 / p95) if p95 > 0 else 0.0
        xf = x_pos(fps)
        xw = x_pos(p95_fps)
        dot_cls = "dot-rej" if r["category"] == "rejected" else ("dot-ctrl" if r["category"] == "control" else "dot-act")
        lbl = html.escape(str(r.get("label", "")))
        parts.append(f'<text class="lbl" x="12" y="{y + 4}">{lbl}</text>')
        parts.append(f'<line class="ax" x1="{xw:.1f}" y1="{y}" x2="{xf:.1f}" y2="{y}"/>')
        parts.append(f'<circle class="{dot_cls}" cx="{xf:.1f}" cy="{y}" r="4.5"/>')
        parts.append(
            f'<text class="mut" x="{left_x + chart_w + 18}" y="{y + 4}">'
            f'{fps:.2f} fps  |  p50 {fmt_num(r.get("frame_p50_ms"), 1)} ms  |  {r["verdict"]}'
            '</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


PILL_CLASSES = {
    "closed": "pill-closed",
    "open": "pill-open",
    "rejected": "pill-rejected",
    "muted": "pill-muted",
}


def render_gates(status: dict[str, Any]) -> str:
    """The Overview's gate table, from site/data/status.json."""
    out: list[str] = []
    for g in status.get("gates", []):
        pill = PILL_CLASSES.get(str(g.get("pill", "")))
        if pill is None:
            raise ValueError(f"status.json: unknown pill {g.get('pill')!r}")
        out.append(
            "<tr>"
            f"<td><strong>{html.escape(str(g.get('id', '')))}</strong> {html.escape(str(g.get('name', '')))}"
            f"<br><span class=\"muted\">{html.escape(str(g.get('goal', '')))}</span></td>"
            f"<td><span class=\"pill {pill}\">{html.escape(str(g.get('status', '')))}</span></td>"
            f"<td>{html.escape(str(g.get('detail', '')))}"
            f"<br><span class=\"mono muted\">{html.escape(str(g.get('source', '')))}</span></td>"
            "</tr>"
        )
    return "\n        ".join(out)


def render_frame_rows(status: dict[str, Any]) -> str:
    out: list[str] = []
    for label, value, note in status.get("frame", {}).get("rows", []):
        out.append(
            f"<li><span class=\"readout-label\">{html.escape(label)}</span>"
            f"<span class=\"readout-val\">{html.escape(value)}"
            f"{' <span class=\"muted\">(' + html.escape(note) + ')</span>' if note else ''}</span></li>"
        )
    return "\n        ".join(out)


def render_rejected_rows(status: dict[str, Any]) -> str:
    out: list[str] = []
    for lever, reason in status.get("rejected", []):
        out.append(
            f"<tr><td class=\"mono\">{html.escape(lever)}</td>"
            "<td><span class=\"pill pill-rejected\">REJECTED</span></td>"
            f"<td>{html.escape(reason)}</td></tr>"
        )
    return "\n        ".join(out)


STATUS_PILLS = {
    "shipped": ("SHIPPED", "pill-closed"),
    "opt-in": ("OPT-IN", "pill-open"),
    "experimental": ("EXPERIMENTAL", "pill-rejected"),
    "planned": ("PLANNED", "pill-muted"),
}


def preset_measured(key: str, results: dict[str, Any]) -> str:
    """A preset's number, only from its own measured run (spec:
    docs/reviews/2026-12-05-presets-spec.md); the same rule as the GUI."""
    if not key:
        return "—"
    row = results.get(key)
    if not isinstance(row, dict):
        return "not measured yet"
    try:
        median = float(row["median_ms"])
        vram = float(row["vram_p95_mb"])
        faults = int(row["faults"])
    except (KeyError, TypeError, ValueError):
        return "not measured yet"
    if faults or vram > 11468.8:
        return "failed its run: not offered"
    slow = " · slow" if median > 50 else ""
    return f"{1000.0 / median:.0f} fps median · {vram / 1024:.1f} GB card{slow}"


def render_capabilities(caps: dict[str, Any], results: dict[str, Any]) -> str:
    out: list[str] = []
    for group in caps.get("groups", []):
        rows: list[str] = []
        for r in group.get("rows", []):
            status = str(r.get("status", ""))
            if status not in STATUS_PILLS:
                raise ValueError(f"capabilities.json: unknown status {status!r}")
            text, pill = STATUS_PILLS[status]
            rows.append(
                "<tr>"
                f"<td>{html.escape(str(r.get('name', '')))}</td>"
                f"<td><span class=\"pill {pill}\">{text}</span></td>"
                f"<td class=\"mono\">{html.escape(str(r.get('how', '')))}</td>"
                f"<td class=\"mono muted\">{html.escape(str(r.get('proof', '')) or '—')}</td>"
                f"<td>{html.escape(preset_measured(str(r.get('preset', '')), results))}</td>"
                "</tr>"
            )
        out.append(
            '<section class="section">\n'
            f"  <h2>{html.escape(str(group.get('title', '')))}</h2>\n"
            '  <div class="table-wrap"><table>\n'
            "    <thead><tr><th>Capability</th><th>Status</th><th>How</th>"
            "<th>Backed by</th><th>Measured here</th></tr></thead>\n"
            "    <tbody>\n      " + "\n      ".join(rows) + "\n    </tbody>\n"
            "  </table></div>\n</section>"
        )
    return "\n".join(out)


def check_no_leaks(dist_dir: pathlib.Path, ledger_json: pathlib.Path) -> None:
    targets = [ledger_json, *dist_dir.rglob("*.html"), *dist_dir.rglob("*.js")]
    for path in targets:
        text = path.read_text(encoding="utf-8")
        for pat in FORBIDDEN_PATTERNS:
            m = pat.search(text)
            if m:
                raise RuntimeError(f"Leak check failed in {path}: matched {pat.pattern!r} ({m.group(0)!r})")


def build_site(base: str) -> None:
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    site_dir = repo_root / "site"
    tpl_dir = site_dir / "templates"
    dist_dir = site_dir / "dist"
    data_dir = site_dir / "data"

    base_clean = base.rstrip("/")
    if base_clean == ".":
        base_clean = ""

    rows = sanitize_ledger(repo_root / "bench" / "experiments.jsonl")
    data_dir.mkdir(parents=True, exist_ok=True)
    ledger_json = data_dir / "public-ledger.json"
    ledger_json.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")

    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    dist_dir.mkdir(parents=True)
    shutil.copytree(site_dir / "assets", dist_dir / "assets")

    base_tpl = (tpl_dir / "base.html").read_text(encoding="utf-8")
    caps = json.loads((data_dir / "capabilities.json").read_text(encoding="utf-8"))
    status = json.loads((data_dir / "status.json").read_text(encoding="utf-8"))
    # One mark for the app and the site: the repository's own, not a copy.
    shutil.copyfile(repo_root / "pluto-launcher.png", dist_dir / "assets" / "pluto-launcher.png")
    measured_path = repo_root / "bench" / "presets-measured.json"
    try:
        measured = json.loads(measured_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        measured = {}
    if not isinstance(measured, dict):
        measured = {}

    band = status.get("control_band", {})
    band_lo, band_hi = float(band["lo"]), float(band["hi"])

    # The owner's donation link (status.json "support"), rendered only when a
    # URL is set: one source for the nav, the footer and the overview button.
    support = status.get("support") or {}
    support_url = str(support.get("url") or "").strip()
    support_label = str(support.get("label") or "Support the project")
    if support_url:
        link = html.escape(support_url, quote=True)
        text = html.escape(support_label)
        support_nav = (
            f'<a class="support-link" href="{link}" target="_blank" '
            f'rel="noopener">{text}</a>'
        )
        support_footer = (
            f'<p class="support-footer"><strong>{text}</strong>: '
            f'<a href="{link}" target="_blank" rel="noopener">{link}</a></p>'
        )
        support_cta = (
            f'<a class="btn btn-support" href="{link}" target="_blank" '
            f'rel="noopener">{text}</a>'
        )
    else:
        support_nav = support_footer = support_cta = ""

    # The public alpha download. A draft release is not downloadable: the link
    # is only useful once the owner publishes, but it is harmless before.
    download = status.get("download") or {}
    download_url = str(download.get("url") or "").strip()
    if download_url:
        download_cta = (
            f'<a class="btn btn-primary" href="{html.escape(download_url, quote=True)}" '
            f'target="_blank" rel="noopener">{html.escape(str(download.get("label") or "Download"))}</a>'
        )
    else:
        download_cta = ""

    pages = (
        ("index.html", dist_dir / "index.html", "Overview", "home", ""),
        ("capabilities.html", dist_dir / "capabilities" / "index.html", "Capabilities", "caps", ""),
        ("architecture.html", dist_dir / "architecture" / "index.html", "Architecture & Setup", "arch", ""),
        (
            "ledger.html",
            dist_dir / "ledger" / "index.html",
            "Experiment Ledger",
            "ledger",
            f'<script src="{base_clean}/assets/ledger-filter.js" defer></script>',
        ),
    )

    replacements = {
        "{{TOTAL_RUNS}}": str(len(rows)),
        "{{PREVIEW_ROWS}}": render_preview_rows(rows, limit=5),
        "{{LEDGER_ROWS}}": render_ledger_rows(rows),
        "{{LEDGER_SVG}}": render_ledger_svg(rows, (band_lo, band_hi)),
        "{{CAPS_SECTIONS}}": render_capabilities(caps, measured),
        "{{GATE_ROWS}}": render_gates(status),
        "{{FRAME_ROWS}}": render_frame_rows(status),
        "{{REJECTED_ROWS}}": render_rejected_rows(status),
        "{{SUPPORT_CTA}}": support_cta,
        "{{DOWNLOAD_CTA}}": download_cta,
    }
    # Plain values from status.json, for the template's own sentences.
    alpha = status.get("alpha", {})
    for key, value in (
        ("ALPHA_LABEL", alpha.get("label", "")),
        ("ALPHA_PROFILE", alpha.get("profile", "")),
        ("ALPHA_SOAK", alpha.get("soak", "")),
        ("ALPHA_SOAK_SOURCE", alpha.get("soak_source", "")),
        ("ALPHA_CAVEAT", alpha.get("caveat", "")),
        ("ALPHA_CAVEAT_SOURCE", alpha.get("caveat_source", "")),
        ("TESTBED", status.get("testbed", "")),
        ("TESTBED_SOURCE", status.get("testbed_source", "")),
        ("STATUS_AS_OF", status.get("as_of", "")),
        ("BAND_LABEL", band.get("label", "")),
        ("BAND_LO", f"{band_lo:.1f}"),
        ("BAND_HI", f"{band_hi:.1f}"),
        ("BAND_SOURCE", band.get("source", "")),
        ("FRAME_TITLE", status.get("frame", {}).get("title", "")),
        ("FRAME_TEXT", status.get("frame", {}).get("text", "")),
        ("FRAME_SOURCE", status.get("frame", {}).get("source", "")),
        ("REJECTED_SOURCE", status.get("rejected_source", "")),
    ):
        replacements["{{" + key + "}}"] = html.escape(str(value))

    for tpl_name, out_path, title, active_key, extra_scripts in pages:
        content = (tpl_dir / tpl_name).read_text(encoding="utf-8")
        for k, v in replacements.items():
            content = content.replace(k, v)
        content = content.replace("{{BASE}}", base_clean)

        html_out = (
            base_tpl.replace("{{TITLE}}", title)
            .replace("{{CONTENT}}", content)
            .replace("{{EXTRA_SCRIPTS}}", extra_scripts)
            .replace("{{NAV_HOME}}", 'aria-current="page"' if active_key == "home" else "")
            .replace("{{NAV_ARCH}}", 'aria-current="page"' if active_key == "arch" else "")
            .replace("{{NAV_LEDGER}}", 'aria-current="page"' if active_key == "ledger" else "")
            .replace("{{NAV_CAPS}}", 'aria-current="page"' if active_key == "caps" else "")
            .replace("{{SUPPORT_NAV}}", support_nav)
            .replace("{{SUPPORT_FOOTER}}", support_footer)
            .replace("{{BASE}}", base_clean)
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html_out, encoding="utf-8")

    check_no_leaks(dist_dir, ledger_json)
    print(f"Built {len(pages)} pages and {len(rows)} sanitized ledger rows into {dist_dir}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the static Pluto Launcher site.")
    ap.add_argument("--base", default="/pluto-launcher", help="Base URL prefix (default: /pluto-launcher)")
    args = ap.parse_args()
    build_site(args.base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
