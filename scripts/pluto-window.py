#!/usr/bin/env python3
"""Give the windowed game the Pluto chrome: a dark titlebar, title, and icon.

Display-only X11/XWayland styling for the active game window:
  * Strict game-window targeting via ``_NET_CLIENT_LIST`` and ``WM_CLASS`` so
    the Pluto Launcher GUI, terminals, editors, and browsers are never touched.
  * ``_NET_WM_NAME`` / ``WM_NAME`` — structured Pluto session title derived from
    the real launch profile (always starting with ``Pluto`` so window finders
    and benchmark helpers keep matching).
  * ``_KDE_NET_WM_COLOR_SCHEME`` (+ ``_GTK_THEME_VARIANT=dark``) — per-window
    deep-space Pluto header palette (``#0A0618`` canvas, ``#E9E4FF`` ink,
    ``#FF3FBF`` / ``#45E6FF`` focus accents) so the window never wears stock
    system chrome.
  * ``_NET_WM_ICON`` — multi-size (16..64 px) icon rendered from the repo's
    ``pluto-launcher.png`` (512 px) so the top-left mark stays crisp at every DPI.
  * ``--watch <secs>`` — waits for the real Wine game window, styles it, then
    blocks on X11 ``PropertyChangeMask`` / ``StructureNotifyMask`` (0% idle CPU)
    to immediately re-assert the Pluto title if Wine overwrites it during boot,
    exiting automatically when the game window closes.
  * ``--fps-log <log>`` (with ``--watch``) — once a second, the title also
    carries the frame rate the runtime itself measured, from the newest
    ``frame times: ... median X ms`` line of that log (no Vulkan layer, no
    overlay, nothing inside the game).

Never touches the game binary, game files, or its runtime environment.
"""
from __future__ import annotations

import argparse
import os
import re
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Mapping

ROOT = Path(__file__).resolve().parent.parent
MARK = ROOT / "pluto-launcher.png"
ICON_SIZES = (16, 24, 32, 48, 64)

_GAME_TITLE_HINTS = ("Americas",)
_EXCLUDED_CLASSES = frozenset({
    "pluto-launcher",
    "io.github.pluto.launcher.gui",
    "konsole",
    "alacritty",
    "kitty",
    "ghostty",
    "wezterm",
    "foot",
    "xterm",
    "code",
    "cursor",
    "t3-code",
    "electron",
    "firefox",
    "chromium",
    "google-chrome",
    "brave-browser",
    "dolphin",
    "kate",
})
_EXCLUDED_TITLES = ("Pluto Launcher",)

_DLSS_MODES = frozenset({"quality", "balanced", "performance", "dlaa"})
# PLUTO_RES names (scripts/presets.sh), and the older PLUTO_NVIDIA_RES values.
_RES_LABELS = {
    "720-1080": ("SERIES S", "720→1080p", False),
    "1080": ("SERIES S", "1080p", False),
    "1080-1440": ("SERIES X", "1080→1440p", True),
    "1440": ("SERIES X", "1440p", True),
    "4k": ("SERIES X", "4K", True),
}
_NVIDIA_RES = {"series-s": "720-1080", "1080to1440": "1080-1440", "1440": "1440"}
_CONFIG_KEYS = frozenset({
    "PLUTO_RES",
    "PLUTO_UPSCALER",
    "PLUTO_RT",
    "PLUTO_NVIDIA_RES",
    "PLUTO_DLSS",
    "PLUTO_HUD",
    "PLUTO_FRAMEGEN",
    "PLUTO_PROTONIDA_RT",
})


def fail(msg: str) -> int:
    print(f"pluto-window: {msg}", file=sys.stderr)
    return 1


def _config_path(env: Mapping[str, str]) -> Path:
    explicit = env.get("PLUTO_CONFIG", "").strip()
    if explicit:
        return Path(explicit)
    xdg = env.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "pluto-launcher" / "config"


def _read_config(env: Mapping[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in _config_path(env).read_text(errors="replace").splitlines():
            if "=" not in line or line.startswith("#"):
                continue
            key, value = line.split("=", 1)
            if key in _CONFIG_KEYS:
                out[key] = value.strip()
    except OSError:
        pass
    return out


def _effective(key: str, env: Mapping[str, str], saved: Mapping[str, str]) -> str:
    if key in env:
        return env[key].strip()
    return saved.get(key, "").strip()


def format_title(env: Mapping[str, str] | None = None) -> tuple[str, bool]:
    """Build the structured Pluto window title and Series X flag from real config.

    Returns ``(title, is_series_x)``. The returned title always starts with
    ``Pluto`` so ``xdotool search --name 'Pluto|Americas'`` keeps matching.
    """
    environ = os.environ if env is None else env
    saved = _read_config(environ)

    # PLUTO_RES wins over the older PLUTO_NVIDIA_RES, as in presets.sh. The
    # default renders 1280x720 and the title's FSR presents 1920x1080 (proved
    # by vkd3d-proton: "Creating swapchain (1920 x 1080)").
    res = _effective("PLUTO_RES", environ, saved) or _NVIDIA_RES.get(
        _effective("PLUTO_NVIDIA_RES", environ, saved), "720-1080")
    profile, mode, series_x = _RES_LABELS.get(res, _RES_LABELS["720-1080"])

    parts = [profile, mode]

    # The upscaler: PLUTO_UPSCALER (dlss-<mode>, fsr-<mode>), else the older
    # PLUTO_DLSS=<mode>.
    upscaler = _effective("PLUTO_UPSCALER", environ, saved).lower()
    kind, _, up_mode = upscaler.partition("-")
    dlss_on = False
    if kind in ("dlss", "fsr") and up_mode:
        words = "ULTRA PERFORMANCE" if up_mode == "ultraperformance" else up_mode.upper()
        parts.append(f"{kind.upper()} {words}")
        dlss_on = kind == "dlss"
    else:
        dlss = _effective("PLUTO_DLSS", environ, saved).lower()
        if dlss in _DLSS_MODES:
            parts.append(f"DLSS {dlss.upper()}")
            dlss_on = True

    rt_on = "1" in (_effective("PLUTO_RT", environ, saved),
                    _effective("PLUTO_PROTONIDA_RT", environ, saved))
    fg_on = dlss_on and _effective("PLUTO_FRAMEGEN", environ, saved) == "1"
    parts.append("RT ON" if rt_on else "RT OFF")
    parts.append("FG ON" if fg_on else "FG OFF")

    if _effective("PLUTO_HUD", environ, saved) == "1":
        parts.append("HUD")

    return f"Pluto  │  {' · '.join(parts)}", series_x


def wm_name_fallback(title: str) -> str:
    """Latin-1 safe variant for legacy ICCCM ``WM_NAME`` (``Xatom.STRING``)."""
    safe = title.replace("│", "|").replace("→", "->")
    return safe.encode("latin-1", "replace").decode("latin-1")


# The runtime's once-a-second line (pluto_gpu::frame_times).
_FRAME_TIMES = re.compile(r"frame times: \d+ frames, median ([\d.]+) ms")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_TAIL_BYTES = 64 << 10


def fps_from_log_text(text: str) -> tuple[float, float] | None:
    """(fps, median ms) of the newest frame-times line in ``text``, else None."""
    found = None
    for m in _FRAME_TIMES.finditer(_ANSI.sub("", text)):
        found = m
    if found is None:
        return None
    ms = float(found.group(1))
    if ms <= 0:
        return None
    return 1000.0 / ms, ms


def read_log_tail(path: Path, size: int = _TAIL_BYTES) -> str:
    """The last ``size`` bytes of ``path`` as text; empty when unreadable."""
    try:
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            end = fh.tell()
            fh.seek(max(0, end - size))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def title_with_fps(title: str, measured: tuple[float, float] | None) -> str:
    """``title`` with the measured frame rate after it, or as it is."""
    if measured is None:
        return title
    fps, ms = measured
    return f"{title}  │  {fps:.1f} fps · {ms:.1f} ms"


def is_game_window(name: str, wm_class: tuple[str, str] | list[str] | None) -> bool:
    """Return True only for the Wine/Pluto game window, never the launcher or desktop apps."""
    title = (name or "").strip()
    classes = [str(c).strip().lower() for c in (wm_class or ()) if c]

    if title in _EXCLUDED_TITLES:
        return False
    if any(c in _EXCLUDED_CLASSES for c in classes):
        return False

    # Already tagged by us, or a Wine Windows executable / Proton window.
    if any(c == "pluto-game" or c.endswith(".exe") or c.startswith("steam_app_") for c in classes):
        return True

    # Title hint from the game itself (before rename) or our exact formatted title.
    if any(hint in title for hint in _GAME_TITLE_HINTS):
        return True
    if title == "Pluto" or title.startswith("Pluto  │  ") or title.startswith("Pluto  |  "):
        return True
    # The window-title patch writes "Pluto Launcher • <console>": the game, not
    # the launcher (whose title is exactly "Pluto Launcher", excluded above).
    if title.startswith("Pluto Launcher ") and title != "Pluto Launcher":
        return True
    return False


def render_color_scheme(series_x: bool = False) -> str:
    """Generate KWin's per-window ``.colors`` scheme in Pluto's neon palette."""
    accent = "69,230,255" if series_x else "255,63,191"
    name = "Pluto Launcher X" if series_x else "Pluto Launcher"
    scheme_id = "PlutoLauncherX" if series_x else "PlutoLauncher"
    return (
        "[Colors:Button]\n"
        "BackgroundAlternate=34,19,67\n"
        "BackgroundNormal=34,19,67\n"
        f"DecorationFocus={accent}\n"
        f"DecorationHover={accent}\n"
        f"ForegroundActive={accent}\n"
        "ForegroundInactive=156,144,196\n"
        "ForegroundNegative=255,59,107\n"
        "ForegroundNeutral=124,77,255\n"
        "ForegroundNormal=233,228,255\n"
        "\n"
        "[Colors:Header]\n"
        "BackgroundAlternate=34,19,67\n"
        "BackgroundNormal=10,6,24\n"
        f"DecorationFocus={accent}\n"
        f"DecorationHover={accent}\n"
        f"ForegroundActive={accent}\n"
        "ForegroundInactive=156,144,196\n"
        "ForegroundNegative=255,59,107\n"
        "ForegroundNeutral=124,77,255\n"
        "ForegroundNormal=233,228,255\n"
        "\n"
        "[Colors:Header][Inactive]\n"
        "BackgroundAlternate=13,14,17\n"
        "BackgroundNormal=5,3,12\n"
        f"DecorationFocus={accent}\n"
        f"DecorationHover={accent}\n"
        f"ForegroundActive={accent}\n"
        "ForegroundInactive=156,144,196\n"
        "ForegroundNegative=255,59,107\n"
        "ForegroundNeutral=124,77,255\n"
        "ForegroundNormal=125,134,163\n"
        "\n"
        "[Colors:Window]\n"
        "BackgroundAlternate=34,19,67\n"
        "BackgroundNormal=10,6,24\n"
        f"DecorationFocus={accent}\n"
        f"DecorationHover={accent}\n"
        f"ForegroundActive={accent}\n"
        "ForegroundInactive=156,144,196\n"
        "ForegroundNegative=255,59,107\n"
        "ForegroundNeutral=124,77,255\n"
        "ForegroundNormal=233,228,255\n"
        "\n"
        "[General]\n"
        f"ColorScheme={scheme_id}\n"
        f"Name={name}\n"
        "shadeSortColumn=true\n"
        "\n"
        "[KDE]\n"
        "contrast=4\n"
        "\n"
        "[WM]\n"
        "activeBackground=10,6,24\n"
        "activeBlend=233,228,255\n"
        "activeForeground=233,228,255\n"
        "inactiveBackground=5,3,12\n"
        "inactiveBlend=156,144,196\n"
        "inactiveForeground=156,144,196\n"
    )


def ensure_color_scheme(
    series_x: bool = False,
    cache_dir: Path | None = None,
) -> Path:
    """Materialize the KWin ``.colors`` file under XDG cache (out of repo)."""
    if cache_dir is None:
        xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
        base = Path(xdg_cache) if xdg_cache else (Path.home() / ".cache")
        cache_dir = base / "pluto-launcher"
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / ("pluto-window-x.colors" if series_x else "pluto-window-s.colors")
    content = render_color_scheme(series_x=series_x)
    try:
        if target.is_file() and target.read_text(encoding="utf-8") == content:
            return target
    except OSError:
        pass
    tmp = target.with_suffix(".colors.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(target)
    return target


def _read_window_name(win, display) -> str:
    try:
        utf8 = display.intern_atom("UTF8_STRING")
        prop = win.get_full_property(display.intern_atom("_NET_WM_NAME"), utf8)
        if prop and prop.value:
            val = prop.value
            return val.decode("utf-8", "replace") if isinstance(val, bytes) else str(val)
    except Exception:
        pass
    try:
        name = win.get_wm_name()
        if isinstance(name, bytes):
            return name.decode("latin-1", "replace")
        return str(name or "")
    except Exception:
        return ""


def _read_window_class(win) -> tuple[str, str] | None:
    try:
        cls = win.get_wm_class()
        if cls:
            return tuple(str(x) for x in cls)  # type: ignore[return-value]
    except Exception:
        pass
    return None


def _client_list_windows(display, root) -> list:
    from Xlib import Xatom

    try:
        prop = root.get_full_property(display.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW)
        if prop and prop.value:
            return [display.create_resource_object("window", wid) for wid in prop.value]
    except Exception:
        pass
    return []


def find_window(root, depth: int = 0, display=None):
    # root.display can be the protocol wrapper without screen(); callers pass
    # the real Display, and recursion carries it down.
    if display is None:
        display = getattr(root, "display", None)
    if depth == 0:
        for client in _client_list_windows(display, root):
            try:
                name = _read_window_name(client, display)
                wm_class = _read_window_class(client)
                if is_game_window(name, wm_class):
                    return client
            except Exception:
                continue
    if depth > 5:
        return None
    try:
        name = _read_window_name(root, display)
        wm_class = _read_window_class(root)
        if is_game_window(name, wm_class):
            return root
        for child in root.query_tree().children:
            hit = find_window(child, depth + 1, display)
            if hit is not None:
                return hit
    except Exception:
        pass
    return None


def icon_data(sizes: tuple[int, ...] = ICON_SIZES) -> list[int]:
    """Render multi-size EWMH ``_NET_WM_ICON`` ARGB frames from pluto-launcher.png."""
    from PIL import Image

    data: list[int] = []
    with Image.open(MARK) as src:
        base = src.convert("RGBA")
        for size in sizes:
            im = base.resize((size, size), Image.LANCZOS)
            data.extend((im.width, im.height))
            pixels = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
            for r, g, b, a in pixels:
                data.append((a << 24) | (r << 16) | (g << 8) | b)
    return data


def _apply_title(win, title: str, display) -> None:
    utf8 = display.intern_atom("UTF8_STRING")
    # KWin reads _NET_WM_NAME; set it first so the visible caption changes in
    # one step, then the Latin-1 WM_NAME for older tools.
    win.change_property(display.intern_atom("_NET_WM_NAME"), utf8, 8, title.encode("utf-8"))
    win.set_wm_name(wm_name_fallback(title))


def set_window(
    win,
    title: str,
    display,
    *,
    series_x: bool = False,
    scheme_path: Path | None = None,
    cached_icon: list[int] | None = None,
) -> None:
    from Xlib import Xatom

    utf8 = display.intern_atom("UTF8_STRING")
    _apply_title(win, title, display)
    win.set_wm_class("pluto-game", "Pluto")
    icon = cached_icon if cached_icon is not None else icon_data()
    win.change_property(display.intern_atom("_NET_WM_ICON"), Xatom.CARDINAL, 32, icon)

    # Dark chrome hints: KWin honors _KDE_NET_WM_COLOR_SCHEME natively on
    # X11/XWayland; _GTK_THEME_VARIANT acts as fallback on GNOME/other WMs.
    try:
        scheme = scheme_path or ensure_color_scheme(series_x=series_x)
        win.change_property(
            display.intern_atom("_KDE_NET_WM_COLOR_SCHEME"),
            Xatom.STRING,
            8,
            str(scheme).encode("utf-8"),
        )
    except Exception:
        pass
    try:
        win.change_property(
            display.intern_atom("_GTK_THEME_VARIANT"),
            utf8,
            8,
            b"dark",
        )
    except Exception:
        pass

    display.flush()


def watch_window(
    display,
    title: str,
    wait_secs: int,
    *,
    series_x: bool = False,
    fps_log: Path | None = None,
) -> int:
    """Wait for the real game window, style it, and guard against WM_NAME overwrites.

    Uses X11 PropertyChangeMask + StructureNotifyMask so idle CPU usage is 0%.
    Exits automatically when the game window is destroyed.
    """
    from Xlib import X, Xatom

    win = None
    deadline = time.monotonic() + max(1, wait_secs)
    while time.monotonic() < deadline:
        win = find_window(display.screen().root, display=display)
        if win is not None:
            break
        time.sleep(1.0)
    if win is None:
        return fail(f"no game window after {wait_secs} s")

    scheme = ensure_color_scheme(series_x=series_x)
    icon = icon_data()
    set_window(win, title, display, series_x=series_x, scheme_path=scheme, cached_icon=icon)

    net_wm_name = display.intern_atom("_NET_WM_NAME")
    # Only the atom the compositor shows: reacting to WM_NAME as well made the
    # watcher answer its own fallback write and doubled the title churn.
    watched_atoms = {net_wm_name}

    try:
        win.change_attributes(event_mask=X.PropertyChangeMask | X.StructureNotifyMask)
        display.flush()
    except Exception:
        return 0

    # Block on X11 events (0% CPU while idle) until the game window closes;
    # with an fps log, wake once a second to put the newest rate in the title.
    shown = title
    next_fps = time.monotonic()
    while True:
        if fps_log is not None:
            now = time.monotonic()
            if now >= next_fps:
                next_fps = now + 1.0
                wanted = title_with_fps(title, fps_from_log_text(read_log_tail(fps_log)))
                if wanted != shown:
                    shown = wanted
                    try:
                        _apply_title(win, shown, display)
                        display.flush()
                    except Exception:
                        break
            if not display.pending_events():
                ready, _, _ = select.select([display], [], [], max(0.0, next_fps - time.monotonic()))
                if not ready:
                    continue
        try:
            ev = display.next_event()
        except Exception:
            break
        if ev.type == X.DestroyNotify and getattr(ev, "window", None) == win:
            break
        if ev.type == X.PropertyNotify and getattr(ev, "window", None) == win:
            if getattr(ev, "atom", None) in watched_atoms:
                current = _read_window_name(win, display)
                if current != shown:
                    try:
                        _apply_title(win, shown, display)
                        display.flush()
                    except Exception:
                        break
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", type=lambda x: int(x, 0), help="window id (hex or decimal)")
    ap.add_argument("--find", action="store_true", help="find the Wine/Pluto game window")
    ap.add_argument("--watch", type=int, metavar="SECS",
                    help="wait up to SECS for the game window, style it, and guard its title")
    ap.add_argument("--fps-log", type=Path, metavar="LOG",
                    help="with --watch: add the runtime's measured fps from LOG to the title once a second")
    ap.add_argument("--title", default="auto",
                    help="explicit window title, or 'auto' for Pluto's structured title")
    ap.add_argument("--print-title", action="store_true",
                    help="print the computed Pluto window title and exit")
    ap.add_argument("--print-id", action="store_true",
                    help="print the matched game window hex id (with --find) and exit")
    args = ap.parse_args()

    auto_title, series_x = format_title()
    title = auto_title if args.title == "auto" else args.title

    if args.print_title:
        print(title)
        return 0

    try:
        from Xlib import display
    except ImportError:
        return fail("python-xlib is not installed")

    try:
        d = display.Display()
    except Exception as exc:
        return fail(f"no X display: {exc}")

    if args.watch is not None:
        return watch_window(d, title, args.watch, series_x=series_x, fps_log=args.fps_log)

    win = None
    if args.id:
        try:
            win = d.create_resource_object("window", args.id)
        except Exception as exc:
            return fail(f"window {args.id:#x}: {exc}")
    elif args.find:
        win = find_window(d.screen().root, display=d)
    if win is None:
        return fail("no game window found")

    if args.print_id:
        print(f"{win.id:#x}")
        return 0

    try:
        set_window(win, title, d, series_x=series_x)
    except Exception as exc:
        return fail(f"could not set title/icon: {exc}")
    print(f"pluto-window: {title} on {win.id:#x}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
