"""The Pluto visual identity: logo-derived palette, synthwave backdrop, and top rail.

The palette comes from the neon-sunset mark in ``pluto-launcher.png`` and the
project banner:
  * Deep space ``#0A0618`` & nebula plum ``#150C2B``
  * Chrome ice ``#E9E4FF`` & star white ``#FFFFFF``
  * Neon pink ``#FF3FBF`` (Play, the active tab)
  * Neon cyan ``#45E6FF`` (focus, links, progress)
  * Orbital violet ``#7C4DFF``; sunset orange ``#FFB05C`` (the backdrop sun only)
  * Signal red ``#FF3B6B`` (blocked / error)

Everything here is display-only: it reads ``pluto-launcher.png`` and nothing
else, and it never launches, builds, or measures anything.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, Gtk  # noqa: E402

DESIGN = Path(__file__).resolve().parent.parent / "pluto-launcher.png"
MARK_NAME = "pluto-launcher"

# Palette taken from the neon-sunset mark and the project banner.
VOID = "#05030C"          # deepest space / top rail
ABYSS = "#0A0618"         # @window_bg_color
PLUM = "#150C2B"          # nebula body fill / panel surface
PLUM_RAISED = "#221343"   # subtle hover / checked toggle
CHROME = "#E9E4FF"        # primary foreground
STAR = "#FFFFFF"          # bright display white
MUTED = "#9C90C4"         # desaturated violet-chrome secondary text
PINK = "#FF3FBF"          # the one player accent: Play, the active tab
PINK_HOVER = "#FF6FD5"
CYAN = "#45E6FF"          # focus, links, progress
VIOLET = "#7C4DFF"        # violet half of the Play gradient
ORANGE = "#FFB05C"        # the sunset disc in the backdrop only
RED = "#FF3B6B"           # blocked sentinel / errors
CRIMSON = PINK            # legacy alias kept for callers and older tests
MAGENTA = PINK            # legacy alias
HAIRLINE = "rgba(233, 228, 255, 0.10)"
HAIRLINE_STRONG = "rgba(233, 228, 255, 0.28)"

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
@define-color headerbar_bg_color {VOID};
@define-color headerbar_backdrop_color {VOID};
@define-color accent_bg_color {CRIMSON};
@define-color accent_color {PINK_HOVER};
@define-color accent_fg_color #FFFFFF;
@define-color window_fg_color {CHROME};
@define-color view_fg_color {CHROME};
@define-color card_fg_color {CHROME};
@define-color popover_fg_color {CHROME};

/* Type scale: 12 / 14 / 18 px. Spacing: 8 px grid. Crimson: Play, the
   active tab, errors. Nothing else is coloured. */
window {{
    background-color: {ABYSS};
    color: {CHROME};
    font-family: {UI};
    font-size: 14px;
}}
button:focus-visible,
switch:focus-visible,
dropdown:focus-visible > button,
expander-widget title:focus-visible {{
    outline: 2px solid {CYAN};
    outline-offset: 2px;
}}
scrollbar slider {{
    min-width: 4px;
    min-height: 24px;
    border-radius: 2px;
    background-color: rgba(233, 228, 255, 0.16);
}}

/* ---- Header ---- */
headerbar.pluto {{
    background-color: {VOID};
    background-image: none;
    border-bottom: 1px solid {HAIRLINE};
    box-shadow: none;
    min-height: 48px;
    padding: 0 16px;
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
    color: {MUTED};
    margin-right: 8px;
    font-feature-settings: "tnum" 1;
}}
headerbar.pluto.state-playing label.pluto-state {{ color: {CHROME}; }}
headerbar.pluto.state-blocked label.pluto-state {{ color: {RED}; }}
headerbar.pluto button.pluto-tab {{
    background: none;
    border: none;
    border-radius: 0;
    box-shadow: none;
    min-height: 46px;
    padding: 0 16px;
    font-size: 14px;
    font-weight: 500;
    color: {MUTED};
}}
headerbar.pluto button.pluto-tab:hover {{ color: {STAR}; }}
headerbar.pluto button.pluto-tab:checked {{
    color: {STAR};
    box-shadow: inset 0 -2px 0 {CRIMSON};
}}

/* ---- Play page: blocks on one column, hairlines between them ---- */
.pluto-block {{
    padding: 24px 0;
    border-top: 1px solid {HAIRLINE};
}}
.pluto-play > .pluto-block:first-child {{
    padding-top: 0;
    border-top: none;
}}
.pluto-play > .pluto-more-block {{
    border-top: none;
    padding-top: 0;
}}
.pluto-meta {{
    font-size: 12px;
    color: {MUTED};
}}
.pluto-game-name {{
    font-size: 18px;
    font-weight: 600;
    color: {STAR};
}}
.pluto-game-name.is-missing {{ color: {RED}; }}

/* The sentence: muted lead words, the choices as underlined words. */
.pluto-lead {{
    font-size: 18px;
    color: {MUTED};
}}
dropdown.pluto-word > button {{
    background: none;
    border: none;
    border-radius: 0;
    box-shadow: inset 0 -1px 0 rgba(233, 228, 255, 0.30);
    min-height: 0;
    padding: 2px 0 3px 0;
    font-size: 18px;
    color: {STAR};
}}
dropdown.pluto-word > button:hover {{
    box-shadow: inset 0 -1px 0 {STAR};
}}
dropdown.pluto-word > button:disabled {{
    color: {MUTED};
    box-shadow: none;
}}
dropdown.pluto-word arrow {{
    color: {MUTED};
    margin-left: 6px;
    -gtk-icon-size: 12px;
}}
popover.menu modelbutton, popover listview row {{
    font-size: 14px;
}}

/* ---- The action slot ---- */
button.pluto-btn-primary {{
    background-image: linear-gradient(135deg, {PINK} 0%, {VIOLET} 100%);
    background-color: {PINK};
    color: #FFFFFF;
    border: none;
    border-radius: 6px;
    font-size: 18px;
    font-weight: 700;
    letter-spacing: 0.02em;
    min-height: 48px;
    min-width: 176px;
    padding: 0 24px;
    box-shadow: 0 0 18px rgba(255, 63, 191, 0.28);
}}
button.pluto-btn-primary:hover {{
    background-image: linear-gradient(135deg, {PINK_HOVER} 0%, #9A72FF 100%);
    box-shadow: 0 0 24px rgba(255, 63, 191, 0.42);
}}
button.pluto-btn-primary:disabled {{
    background-color: transparent;
    box-shadow: inset 0 0 0 1px {HAIRLINE_STRONG};
    color: {MUTED};
}}
button.pluto-btn-stop {{
    background-image: none;
    background-color: transparent;
    color: {STAR};
    border: none;
    box-shadow: inset 0 0 0 1px rgba(255, 59, 107, 0.70);
    border-radius: 6px;
    font-size: 14px;
    font-weight: 600;
    min-height: 48px;
    min-width: 176px;
    padding: 0 24px;
}}
button.pluto-btn-stop:hover {{ background-color: rgba(255, 59, 107, 0.12); }}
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
    background-color: rgba(233, 228, 255, 0.08);
    border-radius: 2px;
    min-height: 4px;
}}
progressbar.pluto-progress progress {{
    background-image: linear-gradient(90deg, {PINK} 0%, {CYAN} 100%);
    background-color: {PINK};
    border-radius: 2px;
    min-height: 4px;
}}
.pluto-exit-title {{
    font-size: 14px;
    font-weight: 600;
    color: {CHROME};
}}
.pluto-exit-title.is-error {{ color: {RED}; }}

/* ---- Buttons that are not the action ---- */
button.pluto-btn-quiet {{
    background-image: none;
    background-color: transparent;
    color: {CHROME};
    border: none;
    box-shadow: inset 0 0 0 1px {HAIRLINE_STRONG};
    border-radius: 4px;
    font-weight: 500;
    min-height: 32px;
    padding: 0 16px;
}}
button.pluto-btn-quiet:hover {{
    box-shadow: inset 0 0 0 1px {CHROME};
    color: {STAR};
}}
button.pluto-btn-quiet:disabled {{ color: {MUTED}; box-shadow: inset 0 0 0 1px {HAIRLINE}; }}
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

/* ---- More options ---- */
expander-widget.pluto-more title {{
    color: {MUTED};
    font-size: 14px;
}}
expander-widget.pluto-more title:hover {{ color: {STAR}; }}
.pluto-more-body {{ margin-top: 8px; }}
.pluto-option {{
    padding: 16px 0;
    border-top: 1px solid {HAIRLINE};
}}
.pluto-option-title {{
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

/* ---- Logs ---- */
.pluto-page-title {{
    font-size: 18px;
    font-weight: 600;
    color: {STAR};
}}
.pluto-log-frame {{
    background-color: {VOID};
    border: 1px solid {HAIRLINE};
    border-radius: 4px;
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
    """Force dark scheme and register Pluto's orbital CSS. Never fatal."""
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


def logo(pixels: int = 32) -> Gtk.Widget:
    """The design at ``pixels`` square, or the wordmark if it cannot load."""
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


def orbital_backdrop() -> Gtk.DrawingArea:
    """One faint orbit echoed from pluto-launcher.png, drawn once (0% idle CPU)."""
    area = Gtk.DrawingArea()
    area.set_can_target(False)
    area.set_hexpand(True)
    area.set_vexpand(True)

    def _draw(_area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        if width <= 0 or height <= 0:
            return
        try:
            import cairo
        except Exception:
            cr.set_source_rgb(0.039, 0.024, 0.094)  # #0A0618
            cr.rectangle(0, 0, width, height)
            cr.fill()
            return

        # Deep-space wash: nebula plum at the top, void at the bottom.
        wash = cairo.LinearGradient(0, 0, 0, height)
        wash.add_color_stop_rgb(0, 0.039, 0.024, 0.094)  # #0A0618
        wash.add_color_stop_rgb(1, 0.020, 0.012, 0.047)  # #05030C
        cr.set_source(wash)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        # A faint field of stars in the upper two-thirds (deterministic).
        import random
        stars = random.Random(7)
        for _ in range(46):
            sx = stars.random() * width
            sy = stars.random() * height * 0.66
            cr.set_source_rgba(0.91, 0.89, 1.0, 0.05 + stars.random() * 0.10)
            cr.arc(sx, sy, 0.6 + stars.random() * 0.9, 0.0, 2.0 * math.pi)
            cr.fill()

        # The banded sunset disc, far right, kept faint behind the column.
        cx, cy = width * 0.87, height * 0.20
        radius = max(40.0, min(width, height) * 0.22)
        disc = cairo.LinearGradient(0, cy - radius, 0, cy + radius)
        disc.add_color_stop_rgba(0, 1.0, 0.69, 0.36, 0.14)      # orange
        disc.add_color_stop_rgba(0.55, 1.0, 0.25, 0.66, 0.12)   # pink
        disc.add_color_stop_rgba(1, 0.49, 0.30, 1.0, 0.09)      # violet
        cr.save()
        cr.arc(cx, cy, radius, 0.0, 2.0 * math.pi)
        cr.clip()
        # Solid upper half, banded lower half: the banner's sun.
        cr.set_source(disc)
        cr.rectangle(cx - radius, cy - radius, 2.0 * radius, radius)
        cr.fill()
        band = radius * 0.155
        yy = cy
        row = 0
        while yy < cy + radius:
            if row % 2 == 0:
                cr.rectangle(cx - radius, yy, 2.0 * radius, band * 0.55)
            yy += band
            row += 1
        cr.fill()
        cr.restore()

        # Neon horizon at the bottom edge.
        horizon = cairo.LinearGradient(0, height * 0.70, 0, height)
        horizon.add_color_stop_rgba(0, 0.27, 0.90, 1.0, 0.0)
        horizon.add_color_stop_rgba(1, 0.27, 0.90, 1.0, 0.055)
        cr.set_source(horizon)
        cr.rectangle(0, height * 0.70, width, height * 0.30)
        cr.fill()

        # Two faint orbital echoes: cyan and pink.
        for ox, oy, sx, sy, a0, a1, col in (
            (0.52, 0.54, 0.62, 0.24, 0.0, 2.0 * math.pi, (0.27, 0.90, 1.0, 0.05)),
            (0.53, 0.55, 0.59, 0.21, 0.15, 2.1, (1.0, 0.25, 0.75, 0.06)),
        ):
            cr.save()
            cr.translate(width * ox, height * oy)
            cr.rotate(-0.30)
            cr.scale(width * sx, height * sy)
            cr.arc(0.0, 0.0, 1.0, a0, a1)
            cr.restore()
            cr.set_source_rgba(*col)
            cr.set_line_width(1.2)
            cr.stroke()


    area.set_draw_func(_draw)
    return area


class Header:
    """Top rail: the Pluto mark and wordmark, Play / Logs, and a state word."""

    def __init__(
        self,
        pixels: int = 26,
        on_tab_selected: Callable[[str], None] | None = None,
    ):
        self.widget = Adw.HeaderBar()
        self.widget.add_css_class("flat")
        self.widget.add_css_class("pluto")
        self._drop_window_icon()
        self._state: str | None = None
        self._on_tab_selected = on_tab_selected

        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        brand.set_valign(Gtk.Align.CENTER)
        brand.append(logo(pixels))
        name = Gtk.Label(label="PLUTO")
        name.add_css_class("pluto-title")
        brand.append(name)
        self.widget.pack_start(brand)

        tabs = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.tab_play = Gtk.ToggleButton(label="Play")
        self.tab_play.add_css_class("pluto-tab")
        self.tab_play.set_active(True)
        self.tab_logs = Gtk.ToggleButton(label="Logs")
        self.tab_logs.add_css_class("pluto-tab")
        self.tab_logs.set_group(self.tab_play)
        self.tab_play.connect("toggled", self._on_tab_toggled, "Play")
        self.tab_logs.connect("toggled", self._on_tab_toggled, "Logs")
        tabs.append(self.tab_play)
        tabs.append(self.tab_logs)
        self.widget.set_title_widget(tabs)

        self.state = Gtk.Label(label="")
        self.state.add_css_class("pluto-state")
        self.state.set_valign(Gtk.Align.CENTER)
        self.widget.pack_end(self.state)
        self.set_state("idle")

    def _drop_window_icon(self) -> None:
        """The mark is already on the left; keep the user's button layout
        but not a second copy of the icon."""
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

    def set_shader_tab_badge(self, active: bool, percent: int = 0, indeterminate: bool = False) -> None:
        if not active:
            self.tab_play.set_label("Play")
        elif indeterminate:
            self.tab_play.set_label("Play · shaders")
        else:
            self.tab_play.set_label(f"Play · {percent}%")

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
