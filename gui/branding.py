"""The Pluto visual identity: Vicki-inspired modern sidebar + hero stage + glass cards.

The palette comes from the neon-sunset mark in ``pluto-launcher.png`` and the
project banner ``github-banner.jpg``:
  * Deep space ``#0A0618`` & nebula plum ``#150C2B``
  * Chrome ice ``#E9E4FF`` & star white ``#FFFFFF``
  * Neon pink ``#FF3FBF`` (active accent, sidebar bar, active tab underline)
  * Neon cyan ``#45E6FF`` (focus, links, progress)
  * Orbital violet ``#7C4DFF``; sunset orange ``#FFB05C`` (the backdrop sun only)
  * Signal red ``#FF3B6B`` (blocked / error)

Everything here is display-only: it reads the launcher art, the Series S art
and ``github-banner.jpg``, and nothing else, and it never launches, builds, or
measures anything.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, Gtk, Pango  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DESIGN = REPO_ROOT / "pluto-launcher.png"
# The Series S profile has its own art; Series X keeps the launcher's.
SERIES_S_ART = REPO_ROOT / "pluto-series-s.png"
BANNER = REPO_ROOT / "github-banner.jpg"
MARK_NAME = "pluto-launcher"

# Palette taken from the neon-sunset mark and the project banner.
VOID = "#05030C"          # deepest space / top rail
SIDEBAR_BG = "#0B0718"    # left navigation rail
ABYSS = "#0A0618"         # @window_bg_color
PLUM = "#150C2B"          # nebula body fill / panel surface
PLUM_RAISED = "#221343"   # subtle hover / checked toggle
CHROME = "#E9E4FF"        # primary foreground
STAR = "#FFFFFF"          # bright display white
MUTED = "#9C90C4"         # desaturated violet-chrome secondary text
PINK = "#FF3FBF"          # the one player accent: active tab, sidebar bar, switch
PINK_HOVER = "#FF6FD5"
CYAN = "#45E6FF"          # focus, links, progress
VIOLET = "#7C4DFF"        # violet half of the badge / progress gradient
ORANGE = "#FFB05C"        # the sunset disc in the backdrop only
RED = "#FF3B6B"           # blocked sentinel / errors
CRIMSON = PINK            # legacy alias kept for callers and older tests
MAGENTA = PINK            # legacy alias
HAIRLINE = "rgba(233, 228, 255, 0.08)"
HAIRLINE_STRONG = "rgba(233, 228, 255, 0.24)"
GLASS_BG = "rgba(14, 9, 28, 0.84)"
GLASS_CARD_BG = "rgba(15, 10, 30, 0.90)"

# Legacy aliases kept for compatibility with callers/tests.
INK = VOID
CANVAS = ABYSS
VIEW_BG = PLUM
SURFACE = PLUM
SURFACE_RAISED = PLUM_RAISED
SHELL = PLUM
PAPER = CHROME

UI = '"Fira Sans", Cantarell, sans-serif'
DISPLAY = '"Fira Sans Condensed", "Fira Sans", Cantarell, sans-serif'
MONO = '"JetBrains Mono", "Fira Code", "DejaVu Sans Mono", monospace'

CSS = f"""
@define-color window_bg_color {ABYSS};
@define-color view_bg_color {VOID};
@define-color card_bg_color {PLUM};
@define-color popover_bg_color {PLUM};
@define-color headerbar_bg_color {ABYSS};
@define-color headerbar_backdrop_color {ABYSS};
@define-color accent_bg_color {CRIMSON};
@define-color accent_color {PINK_HOVER};
@define-color accent_fg_color #FFFFFF;
@define-color window_fg_color {CHROME};
@define-color view_fg_color {CHROME};
@define-color card_fg_color {CHROME};
@define-color popover_fg_color {CHROME};

window {{
    background-color: {ABYSS};
    color: {CHROME};
    font-family: {UI};
    font-size: 14px;
}}
button:focus-visible,
switch:focus-visible,
dropdown:focus-visible > button {{
    outline: 2px solid {CYAN};
    outline-offset: 2px;
}}
scrollbar slider {{
    min-width: 4px;
    min-height: 24px;
    border-radius: 2px;
    background-color: rgba(233, 228, 255, 0.16);
}}

/* ---- Left Sidebar (Vicki-inspired 248px dark rail) ---- */
.pluto-sidebar {{
    background-color: {SIDEBAR_BG};
    border-right: 1px solid {HAIRLINE};
}}
.pluto-sidebar-brand {{
    padding: 20px 20px 14px 20px;
}}
.pluto-sidebar-wordmark {{
    font-family: {DISPLAY};
    font-size: 18px;
    font-weight: 800;
    letter-spacing: 0.12em;
    color: {STAR};
}}
.pluto-sidebar-ver {{
    font-size: 11px;
    color: rgba(233, 228, 255, 0.45);
}}
.pluto-side-heading {{
    padding: 18px 20px 6px 20px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.12em;
    color: rgba(233, 228, 255, 0.48);
}}
button.pluto-side-item {{
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
    padding: 10px 18px 10px 18px;
    min-height: 54px;
}}
button.pluto-side-item:hover {{
    background-color: rgba(255, 255, 255, 0.055);
}}
button.pluto-side-item.is-selected {{
    background-color: rgba(255, 255, 255, 0.065);
    box-shadow: inset 3px 0 0 {PINK};
}}
.pluto-side-badge {{
    min-width: 32px;
    min-height: 32px;
    border-radius: 7px;
    background-color: rgba(255, 255, 255, 0.08);
    color: {CHROME};
    font-family: {DISPLAY};
    font-size: 15px;
    font-weight: 900;
}}
.pluto-side-badge.is-active {{
    background-image: linear-gradient(155deg, {PINK} 0%, {VIOLET} 100%);
    color: {STAR};
    box-shadow: 0 2px 10px rgba(255, 63, 191, 0.30);
}}
.pluto-side-title {{
    font-size: 13px;
    font-weight: 600;
    color: rgba(255, 255, 255, 0.88);
}}
button.pluto-side-item.is-selected .pluto-side-title {{
    color: {STAR};
    font-weight: 700;
}}
.pluto-side-sub {{
    font-size: 11px;
    color: rgba(233, 228, 255, 0.48);
}}
.pluto-sidebar-footer {{
    padding: 14px 18px 18px 18px;
    border-top: 1px solid {HAIRLINE};
}}
.pluto-hw-gpu {{
    font-size: 11px;
    font-weight: 600;
    color: rgba(233, 228, 255, 0.72);
}}
.pluto-hw-disp {{
    font-size: 11px;
    color: {CYAN};
}}

/* ---- Top Navigation Bar ---- */
headerbar.pluto {{
    background-color: transparent;
    background-image: none;
    border-bottom: 1px solid {HAIRLINE};
    box-shadow: none;
    min-height: 52px;
    padding: 0 20px;
}}
headerbar.pluto label.pluto-title {{
    font-family: {DISPLAY};
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.18em;
    color: {STAR};
}}
headerbar.pluto label.pluto-state {{
    font-size: 12px;
    font-weight: 600;
    color: {MUTED};
    margin-right: 10px;
    font-feature-settings: "tnum" 1;
}}
headerbar.pluto.state-playing label.pluto-state {{ color: {CYAN}; }}
headerbar.pluto.state-blocked label.pluto-state {{ color: {RED}; }}
headerbar.pluto button.pluto-tab {{
    background: none;
    border: none;
    border-radius: 0;
    box-shadow: none;
    min-height: 50px;
    padding: 0 18px;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.08em;
    color: rgba(255, 255, 255, 0.56);
}}
headerbar.pluto button.pluto-tab:hover {{ color: {STAR}; }}
headerbar.pluto button.pluto-tab:checked {{
    color: {STAR};
    font-weight: 700;
    box-shadow: inset 0 -2px 0 {PINK};
}}

/* ---- Hero Play Stage ---- */
.pluto-hero-stage {{
    padding: 36px 44px 32px 44px;
}}
.pluto-hero-title {{
    font-family: {DISPLAY};
    font-size: 68px;
    font-weight: 900;
    letter-spacing: 0.03em;
    color: {STAR};
}}
.pluto-hero-sub {{
    font-size: 16px;
    color: rgba(233, 228, 255, 0.78);
}}
.pluto-hero-link {{
    background: none;
    border: none;
    box-shadow: none;
    padding: 4px 0;
    min-height: 0;
    font-size: 13px;
    font-weight: 500;
    color: rgba(233, 228, 255, 0.72);
}}
.pluto-hero-link:hover {{ color: {STAR}; }}

/* High-contrast luminous chrome hero Play button (Vicki-inspired) */
button.pluto-btn-primary {{
    background-image: linear-gradient(180deg, #FFFFFF 0%, #D9D3F2 100%);
    background-color: #FFFFFF;
    color: #0E081F;
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-radius: 7px;
    font-family: {DISPLAY};
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 0.08em;
    min-height: 56px;
    min-width: 280px;
    padding: 0 28px;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.48), 0 0 22px rgba(255, 63, 191, 0.22);
}}
button.pluto-btn-primary:hover {{
    background-image: linear-gradient(180deg, #FFFFFF 0%, #EFEAFF 100%);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.55), 0 0 28px rgba(255, 63, 191, 0.38);
}}
button.pluto-btn-primary:active {{
    background-image: linear-gradient(180deg, #DCD6F7 0%, #C4BAE8 100%);
}}
button.pluto-btn-primary:disabled {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.09);
    border: 1px solid rgba(255, 255, 255, 0.16);
    box-shadow: none;
    color: rgba(255, 255, 255, 0.48);
}}
button.pluto-btn-stop {{
    background-image: none;
    background-color: rgba(255, 59, 107, 0.14);
    color: {STAR};
    border: 1px solid rgba(255, 59, 107, 0.78);
    border-radius: 7px;
    font-family: {DISPLAY};
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 0.06em;
    min-height: 56px;
    min-width: 280px;
    padding: 0 24px;
}}
button.pluto-btn-stop:hover {{
    background-color: rgba(255, 59, 107, 0.24);
}}
button.pluto-btn-outline {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.04);
    color: rgba(255, 255, 255, 0.90);
    border: 1px solid rgba(255, 255, 255, 0.36);
    border-radius: 7px;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.04em;
    min-height: 44px;
    padding: 0 20px;
}}
button.pluto-btn-outline:hover {{
    background-color: rgba(255, 255, 255, 0.12);
    border-color: rgba(255, 255, 255, 0.80);
}}
button.pluto-btn-outline:disabled {{
    opacity: 0.45;
}}

/* ---- Quick-Status Frosted Glass Tiles (bottom of Play hero) ---- */
button.pluto-tile {{
    background-image: none;
    background-color: {GLASS_BG};
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 10px;
    padding: 13px 14px;
    min-width: 148px;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
}}
button.pluto-tile:hover {{
    background-color: rgba(26, 15, 50, 0.90);
    border-color: rgba(255, 63, 191, 0.42);
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.42);
}}
.pluto-tile-kicker {{
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.12em;
    color: {PINK};
}}
.pluto-tile-value {{
    font-size: 15px;
    font-weight: 700;
    color: {STAR};
}}
.pluto-tile-detail {{
    font-size: 11px;
    color: rgba(233, 228, 255, 0.56);
}}

/* ---- Frosted Glass Settings Cards ---- */
.pluto-card {{
    background-color: {GLASS_CARD_BG};
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 12px;
    padding: 20px 24px;
    box-shadow: 0 8px 28px rgba(0, 0, 0, 0.36);
}}
.pluto-section-kicker {{
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.12em;
    color: {PINK};
    margin-bottom: 4px;
}}
.pluto-row {{
    padding: 10px 0;
    border-top: 1px solid {HAIRLINE};
}}
.pluto-row:first-child {{
    border-top: none;
    padding-top: 2px;
}}
dropdown.pluto-select > button {{
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 6px;
    padding: 6px 12px;
    min-height: 36px;
    min-width: 220px;
    color: {STAR};
    font-size: 13px;
    font-weight: 500;
}}
dropdown.pluto-select > button:hover {{
    border-color: rgba(255, 63, 191, 0.65);
}}
.pluto-badge-pill {{
    background-color: rgba(69, 230, 255, 0.12);
    border: 1px solid rgba(69, 230, 255, 0.36);
    border-radius: 999px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 700;
    color: {CYAN};
}}

/* ---- Shared / Legacy Widget Styles ---- */
.pluto-block {{
    padding: 20px 0;
    border-top: 1px solid {HAIRLINE};
}}
.pluto-meta {{
    font-size: 12px;
    color: {MUTED};
}}
.pluto-game-name {{
    font-size: 16px;
    font-weight: 700;
    color: {STAR};
}}
.pluto-game-name.is-missing {{ color: {RED}; }}
.pluto-status-title {{
    font-size: 14px;
    font-weight: 600;
    color: {STAR};
}}
.pluto-status.state-held .pluto-status-title,
.pluto-status.state-missing-game .pluto-status-title {{
    color: {CHROME};
    font-weight: 500;
}}
.pluto-status.state-blocked .pluto-status-title {{ color: {RED}; }}
progressbar.pluto-progress trough {{
    background-color: rgba(233, 228, 255, 0.10);
    border-radius: 3px;
    min-height: 5px;
}}
progressbar.pluto-progress progress {{
    background-image: linear-gradient(90deg, {PINK} 0%, {CYAN} 100%);
    background-color: {PINK};
    border-radius: 3px;
    min-height: 5px;
}}
.pluto-exit {{
    background-color: rgba(14, 9, 28, 0.88);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 8px;
    padding: 12px 16px;
}}
.pluto-exit-title {{
    font-size: 14px;
    font-weight: 600;
    color: {CHROME};
}}
.pluto-exit-title.is-error {{ color: {RED}; }}
popover.pluto-menu > contents {{
    background-color: rgba(15, 10, 30, 0.86);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
    padding: 10px;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.50);
}}
popover.pluto-menu > arrow {{
    background-color: rgba(15, 10, 30, 0.86);
    border: 1px solid rgba(255, 255, 255, 0.08);
    box-shadow: none;
}}
.pluto-menu-title {{
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 1.2px;
    color: rgba(233, 228, 255, 0.50);
    margin: 4px 10px 6px 10px;
}}
button.pluto-menu-item {{
    background-image: none;
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 10px 12px;
    min-height: 0;
    transition: background-color 120ms ease;
}}
button.pluto-menu-item:hover {{
    background-color: rgba(255, 255, 255, 0.08);
    border-color: {HAIRLINE_STRONG};
}}
button.pluto-menu-item:active {{
    background-color: rgba(255, 255, 255, 0.13);
}}
button.pluto-menu-item.pluto-menu-current {{
    background-color: rgba(255, 63, 191, 0.09);
    border-color: rgba(255, 63, 191, 0.30);
}}
button.pluto-menu-item.pluto-menu-current .pluto-menu-label {{ color: {PINK}; }}
.pluto-menu-label {{
    font-size: 13px;
    font-weight: 600;
    color: {CHROME};
}}
.pluto-menu-sub {{
    font-size: 11px;
    color: rgba(233, 228, 255, 0.48);
}}
button.pluto-btn-quiet {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.05);
    color: {CHROME};
    border: 1px solid {HAIRLINE_STRONG};
    border-radius: 6px;
    font-weight: 600;
    font-size: 12px;
    min-height: 34px;
    padding: 0 14px;
}}
button.pluto-btn-quiet:hover {{
    border-color: {STAR};
    background-color: rgba(255, 255, 255, 0.10);
    color: {STAR};
}}
button.pluto-btn-quiet:disabled {{ color: {MUTED}; border-color: {HAIRLINE}; }}
button.pluto-link {{
    background: none;
    border: none;
    box-shadow: none;
    min-height: 0;
    padding: 0;
    font-size: 12px;
    color: {CYAN};
}}
button.pluto-link:hover {{ color: {STAR}; }}
button.pluto-link label {{ text-decoration: underline; }}
.pluto-option-title {{
    font-size: 14px;
    font-weight: 600;
    color: {STAR};
}}
.pluto-number {{
    font-family: {MONO};
    font-size: 18px;
    color: {STAR};
    font-feature-settings: "tnum" 1;
}}
.pluto-number.is-fail {{ color: {RED}; }}
switch:checked {{ background-color: {CRIMSON}; }}
.pluto-page-title {{
    font-size: 20px;
    font-weight: 700;
    color: {STAR};
}}
.pluto-log-frame {{
    background-color: {VOID};
    border: 1px solid {HAIRLINE};
    border-radius: 8px;
}}
textview.pluto-log-view,
textview.pluto-log-view text {{
    background-color: {VOID};
    color: {CHROME};
    font-family: {MONO};
    font-size: 12px;
    font-feature-settings: "tnum" 1;
}}
"""

STATES = ("idle", "playing", "blocked")
STATE_WORDS = {"idle": "", "playing": "Playing", "blocked": "Restart needed"}


def _prefer_dark() -> None:
    """Force dark through Libadwaita StyleManager, with GTK settings fallback."""
    try:
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        return
    except Exception:
        pass
    try:
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", True)
    except Exception:
        pass


def install_theme() -> None:
    """Force dark scheme and register Pluto's modern launcher CSS. Never fatal."""
    try:
        _prefer_dark()
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS.encode(), -1)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    except Exception:
        pass


def logo(pixels: int = 36) -> Gtk.Widget:
    """The Pluto neon mark at ``pixels`` square, or the wordmark if unavailable."""
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(DESIGN), pixels, pixels, True)
        texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        picture = Gtk.Picture.new_for_paintable(texture)
        picture.set_size_request(pixels, pixels)
        picture.set_can_shrink(False)
        return picture
    except Exception:
        label = Gtk.Label(label="PLUTO")
        label.add_css_class("pluto-title")
        return label


def custom_backdrop_path(env: dict[str, str] | None = None) -> Path | None:
    """Optional user-local backdrop outside the repo (never committed).

    Checks ``PLUTO_GUI_BACKDROP`` first, then ``$XDG_DATA_HOME/pluto/launcher-backdrop.*``
    (default ``~/.local/share/pluto/launcher-backdrop.png``). Returns ``None`` if absent.
    """
    environ = os.environ if env is None else env
    explicit = environ.get("PLUTO_GUI_BACKDROP", "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p
    xdg = environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    pluto_dir = base / "pluto"
    for ext in ("png", "jpg", "jpeg", "webp"):
        candidate = pluto_dir / f"launcher-backdrop.{ext}"
        if candidate.is_file():
            return candidate
    return None


# Which console's art is drawn, and the areas that draw it (so switching
# console can repaint them without rebuilding the window). The stamp is the
# resolved file's path, mtime and size: it lets refresh() notice a player
# backdrop that appeared, changed or vanished while the window was open.
_ART: dict[str, object] = {
    "console": "series-x", "pixbuf": None, "custom": False,
    "src": None, "stamp": None,
}
# Strong references on purpose: a PyGObject wrapper is not kept alive by the C
# widget, so a WeakSet empties itself and set_console_art() then queues no
# repaint (the picture only changed when the window was resized). Dead wrappers
# are pruned when the stage is rebuilt.
_AREAS: list[Gtk.DrawingArea] = []


def art_for_console(console: str) -> Path | None:
    """The hero art of a console profile.

    Series S has its own picture. Every other console keeps the player's own
    backdrop (launcher-backdrop.png) and only falls back to the launcher art.
    """
    if console == "series-s" and SERIES_S_ART.is_file():
        return SERIES_S_ART
    custom = custom_backdrop_path()
    if custom is not None:
        return custom
    return DESIGN if DESIGN.is_file() else None


def _art_stamp(src) -> tuple[str, int, int] | None:
    """The identity of a picture file, or None when it cannot be read."""
    if src is None:
        return None
    try:
        st = Path(src).stat()
    except OSError:
        return None
    return (str(src), st.st_mtime_ns, st.st_size)


def _load_console_art(console: str) -> bool:
    """Resolve and load the art for `console`; True when the picture changed.

    A picture that cannot be read is never allowed to blank the stage: the
    current pixbuf is kept. The custom flag is updated with the pixbuf, so the
    player's own backdrop keeps its larger geometry and glow after a switch.
    """
    src = art_for_console(console) or (BANNER if BANNER.is_file() else None)
    stamp = _art_stamp(src)
    if (_ART["console"] == console and _ART["src"] == (str(src) if src else None)
            and _ART["stamp"] == stamp and _ART["pixbuf"] is not None):
        return False
    _ART["console"] = console
    _ART["src"] = str(src) if src else None
    _ART["stamp"] = stamp
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(src)) if src is not None else None
    except Exception:
        return False  # keep the picture already on screen
    _ART["pixbuf"] = pixbuf
    _ART["custom"] = src is not None and src == custom_backdrop_path()
    return True


def set_console_art(console: str) -> None:
    """Switch the backdrop to the art of `console` (Series S or Series X).

    Cheap when the picture is already right (same file, same mtime); a changed
    or removed player backdrop is picked up on the next refresh.
    """
    if not _load_console_art(console):
        return
    _AREAS[:] = [area for area in _AREAS if area.get_root() is not None]
    for area in _AREAS:
        try:
            area.queue_draw()
        except Exception:
            pass


def orbital_backdrop() -> Gtk.DrawingArea:
    """Atmospheric full-bleed backdrop: neon violet-plum gradient + right-side hero art."""
    area = Gtk.DrawingArea()
    area.set_can_target(False)
    area.set_hexpand(True)
    area.set_vexpand(True)

    _load_console_art(str(_ART["console"]))
    _AREAS[:] = [other for other in _AREAS if other.get_root() is not None]
    _AREAS.append(area)

    def _draw(_area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        art_pixbuf = _ART["pixbuf"]
        is_custom = _ART["custom"]
        if width <= 0 or height <= 0:
            return
        try:
            import cairo
        except Exception:
            cr.set_source_rgb(0.071, 0.043, 0.137)
            cr.rectangle(0, 0, width, height)
            cr.fill()
            return

        # Diagonal deep-violet -> warm neon-plum gradient (matching the modern launcher stage).
        wash = cairo.LinearGradient(width * 0.08, 0, width * 0.92, height)
        wash.add_color_stop_rgb(0.0, 0.067, 0.045, 0.135)   # hsl(262, 50%, 9%)
        wash.add_color_stop_rgb(0.55, 0.145, 0.060, 0.185)  # mid plum
        wash.add_color_stop_rgb(1.0, 0.310, 0.090, 0.245)   # hsl(318, 55%, 20%)
        cr.set_source(wash)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        # Soft magenta horizon glow rising from the bottom 45%.
        horizon = cairo.LinearGradient(0, height * 0.55, 0, height)
        horizon.add_color_stop_rgba(0.0, 0.81, 0.09, 0.45, 0.0)
        horizon.add_color_stop_rgba(1.0, 0.81, 0.09, 0.45, 0.18)
        cr.set_source(horizon)
        cr.rectangle(0, height * 0.55, width, height * 0.45)
        cr.fill()

        # Ambient neon-pink radial halo behind the right-side hero artwork.
        glow = cairo.RadialGradient(width * 0.76, height * 0.44, 16.0,
                                    width * 0.76, height * 0.44, max(width, height) * 0.48)
        glow.add_color_stop_rgba(0.0, 1.0, 0.25, 0.75, 0.34 if is_custom else 0.22)
        glow.add_color_stop_rgba(0.5, 0.49, 0.30, 1.0, 0.10)
        glow.add_color_stop_rgba(1.0, 0.039, 0.024, 0.094, 0.0)
        cr.set_source(glow)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        # Right-side hero artwork (user-local backdrop at crisp opacity, or repo mark fallback).
        if art_pixbuf is not None:
            try:
                from gi.repository import Gdk as _Gdk
                aw = art_pixbuf.get_width()
                ah = art_pixbuf.get_height()
                if aw > 0 and ah > 0:
                    target_h = height * (0.96 if is_custom else 0.88)
                    scale = target_h / ah
                    draw_w = aw * scale
                    dx = width - draw_w - (width * 0.02 if is_custom else -draw_w * 0.12)
                    dy = height - target_h if is_custom else (height - target_h) * 0.45
                    cr.save()
                    cr.translate(dx, dy)
                    cr.scale(scale, scale)
                    _Gdk.cairo_set_source_pixbuf(cr, art_pixbuf, 0, 0)
                    cr.paint_with_alpha(0.96 if is_custom else 0.48)
                    cr.restore()
            except Exception:
                pass

        # Left-to-right readability scrim (fades to 0 at 60% so right-side hero art stays crisp).
        left_scrim = cairo.LinearGradient(0, 0, width * 0.62, 0)
        left_scrim.add_color_stop_rgba(0.0, 0.039, 0.024, 0.094, 0.88)
        left_scrim.add_color_stop_rgba(0.50, 0.039, 0.024, 0.094, 0.46)
        left_scrim.add_color_stop_rgba(1.0, 0.039, 0.024, 0.094, 0.0)
        cr.set_source(left_scrim)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        # Bottom vignette (160px) for frosted glass tiles contrast.
        vig_h = min(180.0, height * 0.34)
        bot = cairo.LinearGradient(0, height - vig_h, 0, height)
        bot.add_color_stop_rgba(0.0, 0.024, 0.014, 0.058, 0.0)
        bot.add_color_stop_rgba(1.0, 0.024, 0.014, 0.058, 0.90)
        cr.set_source(bot)
        cr.rectangle(0, height - vig_h, width, vig_h)
        cr.fill()

        # Subtle orbital arcs when using Pluto's built-in emblem fallback.
        if not is_custom:
            for ox, oy, sx, sy, a0, a1, col in (
                (0.60, 0.52, 0.58, 0.24, 0.0, 2.0 * math.pi, (0.27, 0.90, 1.0, 0.05)),
                (0.61, 0.53, 0.55, 0.21, 0.15, 2.1, (1.0, 0.25, 0.75, 0.07)),
            ):
                cr.save()
                cr.translate(width * ox, height * oy)
                cr.rotate(-0.28)
                cr.scale(width * sx, height * sy)
                cr.arc(0.0, 0.0, 1.0, a0, a1)
                cr.restore()
                cr.set_source_rgba(*col)
                cr.set_line_width(1.2)
                cr.stroke()

    area.set_draw_func(_draw)
    return area


class Sidebar:
    """Vicki-inspired 248 px left sidebar: brand, Library (S/X), Tools, hardware footer."""

    def __init__(
        self,
        on_console_selected: Callable[[str], None] | None = None,
        on_tool_selected: Callable[[str], None] | None = None,
        version_label: str = "",
    ):
        self._on_console = on_console_selected
        self._on_tool = on_tool_selected
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.widget.add_css_class("pluto-sidebar")
        self.widget.set_size_request(248, -1)
        self.widget.set_hexpand(False)
        self.widget.set_vexpand(True)

        # Brand header
        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        brand.add_css_class("pluto-sidebar-brand")
        brand.set_valign(Gtk.Align.CENTER)
        brand.append(logo(40))
        brand_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        brand_text.set_valign(Gtk.Align.CENTER)
        wm = Gtk.Label(label="PLUTO", xalign=0.0)
        wm.add_css_class("pluto-sidebar-wordmark")
        ver = Gtk.Label(label=version_label or "Linux · DXR · HDR10", xalign=0.0)
        ver.add_css_class("pluto-sidebar-ver")
        brand_text.append(wm)
        brand_text.append(ver)
        brand.append(brand_text)
        self.widget.append(brand)

        # Library section (Console profiles S / X)
        lib_hdr = Gtk.Label(label="LIBRARY", xalign=0.0)
        lib_hdr.add_css_class("pluto-side-heading")
        self.widget.append(lib_hdr)

        self._s_btn, self._s_badge = self._make_item(
            "S", "Xbox Series S", "1080p · Fast & DXR ready",
            lambda _b: self._select_console("series-s"),
        )
        self._x_btn, self._x_badge = self._make_item(
            "X", "Xbox Series X", "1440p / 4K · High detail",
            lambda _b: self._select_console("series-x"),
        )
        self.widget.append(self._s_btn)
        self.widget.append(self._x_btn)

        # Tools section
        tools_hdr = Gtk.Label(label="TOOLS", xalign=0.0)
        tools_hdr.add_css_class("pluto-side-heading")
        self.widget.append(tools_hdr)

        self._logs_btn, _ = self._make_item(
            "≡", "Logs & Info", "Inspect session logs",
            lambda _b: self._select_tool("logs"),
        )
        self.widget.append(self._logs_btn)

        # Spacer
        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        self.widget.append(spacer)

        # Hardware footer
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        footer.add_css_class("pluto-sidebar-footer")
        self._hw_gpu = Gtk.Label(label="Detecting GPU…", xalign=0.0)
        self._hw_gpu.add_css_class("pluto-hw-gpu")
        self._hw_gpu.set_ellipsize(Pango.EllipsizeMode.END)
        self._hw_disp = Gtk.Label(label="", xalign=0.0)
        self._hw_disp.add_css_class("pluto-hw-disp")
        self._hw_disp.set_ellipsize(Pango.EllipsizeMode.END)
        self._hw_disp.set_visible(False)
        footer.append(self._hw_gpu)
        footer.append(self._hw_disp)
        self.widget.append(footer)

        self.set_console("series-s")

    def _make_item(
        self,
        glyph: str,
        title: str,
        sub: str,
        callback: Callable[[Gtk.Button], None],
    ) -> tuple[Gtk.Button, Gtk.Label]:
        btn = Gtk.Button()
        btn.add_css_class("pluto-side-item")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_valign(Gtk.Align.CENTER)
        badge = Gtk.Label(label=glyph)
        badge.add_css_class("pluto-side-badge")
        badge.set_valign(Gtk.Align.CENTER)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_valign(Gtk.Align.CENTER)
        text.set_hexpand(True)
        t = Gtk.Label(label=title, xalign=0.0)
        t.add_css_class("pluto-side-title")
        s = Gtk.Label(label=sub, xalign=0.0)
        s.add_css_class("pluto-side-sub")
        s.set_ellipsize(Pango.EllipsizeMode.END)
        text.append(t)
        text.append(s)
        row.append(badge)
        row.append(text)
        btn.set_child(row)
        btn.connect("clicked", callback)
        return btn, badge

    def _select_console(self, console: str) -> None:
        self.set_console(console)
        if self._on_console is not None:
            self._on_console(console)

    def _select_tool(self, tool: str) -> None:
        if self._on_tool is not None:
            self._on_tool(tool)

    def set_console(self, console: str) -> None:
        is_x = console == "series-x"
        for btn, badge, active in (
            (self._s_btn, self._s_badge, not is_x),
            (self._x_btn, self._x_badge, is_x),
        ):
            if active:
                btn.add_css_class("is-selected")
                badge.add_css_class("is-active")
            else:
                btn.remove_css_class("is-selected")
                badge.remove_css_class("is-active")

    def set_busy(self, busy: bool) -> None:
        self._s_btn.set_sensitive(not busy)
        self._x_btn.set_sensitive(not busy)

    def set_hardware(self, gpu: str, display: str) -> None:
        self._hw_gpu.set_label(gpu or "Graphics adapter")
        self._hw_disp.set_label(display)
        self._hw_disp.set_visible(bool(display))


class Header:
    """Top navigation rail: PLAY · SETTINGS · LOGS and live status word."""

    def __init__(
        self,
        pixels: int = 26,
        on_tab_selected: Callable[[str], None] | None = None,
        show_brand: bool = False,
    ):
        self.widget = Adw.HeaderBar()
        self.widget.add_css_class("flat")
        self.widget.add_css_class("pluto")
        self._drop_window_icon()
        self._state: str | None = None
        self._on_tab_selected = on_tab_selected

        if show_brand:
            brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            brand.set_valign(Gtk.Align.CENTER)
            brand.append(logo(pixels))
            name = Gtk.Label(label="PLUTO")
            name.add_css_class("pluto-title")
            brand.append(name)
            self.widget.pack_start(brand)

        tabs = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.tab_play = Gtk.ToggleButton(label="PLAY")
        self.tab_play.add_css_class("pluto-tab")
        self.tab_play.set_active(True)
        self.tab_settings = Gtk.ToggleButton(label="SETTINGS")
        self.tab_settings.add_css_class("pluto-tab")
        self.tab_settings.set_group(self.tab_play)
        self.tab_logs = Gtk.ToggleButton(label="LOGS")
        self.tab_logs.add_css_class("pluto-tab")
        self.tab_logs.set_group(self.tab_play)

        self.tab_play.connect("toggled", self._on_tab_toggled, "Play")
        self.tab_settings.connect("toggled", self._on_tab_toggled, "Settings")
        self.tab_logs.connect("toggled", self._on_tab_toggled, "Logs")
        tabs.append(self.tab_play)
        tabs.append(self.tab_settings)
        tabs.append(self.tab_logs)
        self.widget.set_title_widget(tabs)

        self.state = Gtk.Label(label="")
        self.state.add_css_class("pluto-state")
        self.state.set_valign(Gtk.Align.CENTER)
        self.widget.pack_end(self.state)
        self.set_state("idle")

    def _drop_window_icon(self) -> None:
        try:
            layout = Gtk.Settings.get_default().get_property("gtk-decoration-layout") or ""
        except Exception:
            return
        sides = [",".join(b for b in side.split(",") if b and b != "icon")
                 for side in layout.split(":")]
        if layout and sides != layout.split(":"):
            self.widget.set_decoration_layout(":".join(sides))

    def _on_tab_toggled(self, button: Gtk.ToggleButton, page_name: str) -> None:
        if button.get_active() and self._on_tab_selected is not None:
            self._on_tab_selected(page_name)

    def select_tab(self, page_name: str) -> None:
        target = {
            "Play": self.tab_play,
            "Settings": self.tab_settings,
            "Logs": self.tab_logs,
        }.get(page_name)
        if target is not None and not target.get_active():
            target.set_active(True)

    def set_shader_tab_badge(self, active: bool, percent: int = 0, indeterminate: bool = False) -> None:
        if not active:
            self.tab_play.set_label("PLAY")
        elif indeterminate:
            self.tab_play.set_label("PLAY · SHADERS")
        else:
            self.tab_play.set_label(f"PLAY · {percent}%")

    def set_state(self, state: str, note: str = "") -> None:
        """``idle`` (says nothing), ``playing`` or ``blocked``."""
        if state not in STATES:
            state = "idle"
        if self._state is not None:
            self.widget.remove_css_class(f"state-{self._state}")
        self.widget.add_css_class(f"state-{state}")
        self._state = state
        text = STATE_WORDS[state]
        if note and text:
            text = f"{text} · {note}"
        self.state.set_label(text)
        self.state.set_visible(bool(text))
