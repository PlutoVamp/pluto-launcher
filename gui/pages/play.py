"""Play hero stage & frosted-glass Settings page (Vicki-inspired layout).

``PlayPage`` renders the atmospheric hero view (game title, luminous chrome
PLAY button, Settings shortcut, live status, and four clickable frosted-glass
quick-status tiles). Its companion ``self.settings_view`` hosts all graphics,
DLSS / Multi-Frame Generation (2x/3x/4x), Hardware DXR, HDR10, NVIDIA G-Sync,
and maintenance cards for the SETTINGS tab.
"""
from __future__ import annotations

import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .. import quality as q
from ..commands import CommandRunner
from ..first_run import parse_commits_behind, update_sentence
from ..play_state import (
    DEFAULT_RES,
    DEFAULT_UPSCALER,
    DISPLAY_CHOICES,
    FRAMEGEN_CHOICES,
    RES_PRESETS,
    ExitReport,
    GameSelection,
    ShaderLoadStatus,
    build_launch_env,
    compute_launch_state,
    describe_exit,
    detect_gpu_vendor,
    detect_profile,
    display_env,
    gui_log_path,
    last_launcher_message,
    active_console,
    load_profile,
    log_size,
    preset_console,
    preset_measured_label,
    high_textures_warning,
    notice_fault,
    read_game_selection,
    read_log_since,
    read_monitors,
    read_ram_mb,
    recommended_profile,
    read_play_alert,
    read_preset_results,
    game_presented,
    log_size,
    read_shader_load_status,
    state_dir,
    release_version_label,
    save_profile,
    saved_profile_note,
    upscaler_choices,
)

_STATUS_CLASSES = ("state-ready", "state-running", "state-warming", "state-held",
                   "state-missing-game", "state-blocked")


def _label(text: str = "", *classes: str, wrap: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0.0)
    for cls in classes:
        label.add_css_class(cls)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return label


def _select_dropdown(items: list[str], tooltip: str) -> Gtk.DropDown:
    dd = Gtk.DropDown.new_from_strings(items)
    dd.add_css_class("pluto-select")
    dd.set_halign(Gtk.Align.END)
    dd.set_valign(Gtk.Align.CENTER)
    dd.set_tooltip_text(tooltip)
    return dd


def _card(kicker: str) -> tuple[Gtk.Box, Gtk.Box]:
    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    outer.add_css_class("pluto-card")
    hdr = _label(kicker, "pluto-section-kicker")
    outer.append(hdr)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    outer.append(body)
    return outer, body


class PlayPage(Gtk.Box):
    def __init__(
        self,
        runner: CommandRunner,
        on_state_changed: Callable[[], None] | None = None,
        on_navigate: Callable[[str], None] | None = None,
        on_console_changed: Callable[[str], None] | None = None,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("pluto-play")
        self.add_css_class("pluto-hero-stage")
        self.set_vexpand(True)
        self.set_hexpand(True)

        self.runner = runner
        self._on_state_changed = on_state_changed
        self._on_navigate = on_navigate
        self._on_console_changed = on_console_changed

        self._notice = ""
        self._last_game = GameSelection(path="", source="unset", exists=False)
        self._launch_ts = 0.0
        self._launch_log_offset = 0
        self._skipped_shaders = False
        self._watched_child = None
        self._user_stopped = False
        self._log_offset = 0
        self._exit_report: ExitReport | None = None
        self.shader_status = ShaderLoadStatus()
        self._gpu_vendor = detect_gpu_vendor()
        self._upscalers = upscaler_choices(self._gpu_vendor)
        self._card_mb: int | None = None
        self._ram_mb: int | None = None
        self._auto_tier: str | None = None
        self._tiers: dict[str, q.TierValues] = {}
        self._needs: dict[str, int] = {}
        self._syncing = False
        self._choice_error = ""
        self._restored_quality = "auto"
        # Which console profile is on screen. An intentional switch moves it,
        # and every save is filed under it -- never under the resolution
        # widget, which used to make a Series S page write into series-x the
        # moment its resolution crossed consoles.
        self._profile_console = active_console()
        self._monitor_missing = ""

        # Build the settings view first so all controls exist before hero wiring.
        self.settings_view = self._build_settings()
        self._build_hero()

        self._install_keyboard_shortcuts()
        self._restore_choices()
        self._restore_gui_prefs(console=self._profile_console)
        threading.Thread(target=self._quality_worker, daemon=True).start()
        self.refresh()

    # ------------------------------------------------------------------
    # Hero Play Stage (Vicki-inspired full-bleed stage)
    # ------------------------------------------------------------------
    def _build_hero(self) -> None:
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        top.set_valign(Gtk.Align.START)
        top.set_margin_top(16)

        pill_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        pill_row.set_halign(Gtk.Align.START)
        self._hero_pill = _label("XBOX SERIES S · 1080P", "pluto-badge-pill")
        self._hero_game_chip = _label("", "pluto-meta")
        self._hero_game_chip.set_ellipsize(Pango.EllipsizeMode.END)
        pill_row.append(self._hero_pill)
        pill_row.append(self._hero_game_chip)
        top.append(pill_row)

        self._hero_sub = _label("", "pluto-hero-sub", wrap=True)
        self._hero_sub.set_max_width_chars(62)
        top.append(self._hero_sub)

        # Primary action row: luminous chrome PLAY, or STOP while it runs.
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        actions.set_margin_top(16)
        actions.set_halign(Gtk.Align.START)

        self.play = Gtk.Button.new_with_mnemonic("_PLAY")
        self.play.add_css_class("pluto-btn-primary")
        self.play.connect("clicked", self._on_play)

        self.stop = Gtk.Button.new_with_mnemonic("_STOP GAME")
        self.stop.add_css_class("pluto-btn-stop")
        self.stop.connect("clicked", self._on_stop)
        self.stop.set_visible(False)

        # Settings is the header tab (and the tiles are the per-thing
        # settings); a third door beside PLAY only duplicated it.
        actions.append(self.play)
        actions.append(self.stop)
        top.append(actions)

        # Active profile one-line link -> jumps to Settings tab
        self._hero_summary_btn = Gtk.Button()
        self._hero_summary_btn.add_css_class("pluto-hero-link")
        self._hero_summary_btn.set_halign(Gtk.Align.START)
        self._hero_summary_btn.connect("clicked", lambda _b: self._go_tab("Settings"))
        self._hero_summary_lbl = _label("", "pluto-meta")
        # Two lines, wrapped, never clipped by the window edge: the summary
        # carries the console, upscaler, frame generation and sync in one
        # sentence, which used to run off the right side of the stage.
        self._hero_summary_lbl.set_wrap(True)
        self._hero_summary_lbl.set_wrap_mode(Pango.WrapMode.WORD)
        self._hero_summary_lbl.set_lines(2)
        self._hero_summary_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._hero_summary_lbl.set_max_width_chars(58)
        self._hero_summary_btn.set_child(self._hero_summary_lbl)
        top.append(self._hero_summary_btn)

        # Live status (hidden when simply ready)
        self._status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._status_box.add_css_class("pluto-status")
        self._status_box.set_margin_top(6)
        self.status_title = _label("", "pluto-status-title", wrap=True)
        self.status = _label("", "pluto-meta", wrap=True)
        self._status_box.append(self.status_title)
        self._status_box.append(self.status)
        top.append(self._status_box)

        # Shader compile progress bar
        self.shader_revealer = Gtk.Revealer()
        self.shader_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.shader_revealer.set_transition_duration(140)
        shader = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        shader.set_margin_top(8)
        shader.set_size_request(460, -1)
        shader.set_halign(Gtk.Align.START)
        self.shader_bar = Gtk.ProgressBar()
        self.shader_bar.add_css_class("pluto-progress")
        self.shader_bar.set_pulse_step(0.18)
        shader.append(self.shader_bar)
        self._shader_note = _label("", "pluto-meta", wrap=True)
        self._shader_note.set_visible(False)
        shader.append(self._shader_note)
        self.shader_revealer.set_child(shader)
        top.append(self.shader_revealer)

        # Between Play and the game's first frame: the opening shaders are made
        # on the first launch (a few minutes), so say so instead of leaving the
        # press looking ignored. It hides itself when the title starts drawing.
        self.launch_revealer = Gtk.Revealer()
        self.launch_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.launch_revealer.set_transition_duration(140)
        launch = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        launch.add_css_class("pluto-status")
        launch.set_margin_top(8)
        launch.set_size_request(460, -1)
        launch.set_halign(Gtk.Align.START)
        self.launch_title = _label("Starting Pluto", "pluto-status-title", wrap=True)
        launch.append(self.launch_title)
        self.launch_bar = Gtk.ProgressBar()
        self.launch_bar.add_css_class("pluto-progress")
        self.launch_bar.set_pulse_step(0.06)
        launch.append(self.launch_bar)
        self.launch_note = _label(
            "Making the shaders the game starts with. The first launch takes a few "
            "minutes; after that it starts straight away.",
            "pluto-meta", wrap=True)
        launch.append(self.launch_note)
        self.launch_revealer.set_child(launch)
        top.append(self.launch_revealer)
        self._launch_pending = False

        # Last-run exit report card
        self.exit_revealer = Gtk.Revealer()
        self.exit_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.exit_revealer.set_transition_duration(140)
        exit_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        exit_box.add_css_class("pluto-exit")
        exit_box.set_margin_top(8)
        self.exit_title = _label("", "pluto-exit-title", wrap=True)
        self.exit_detail = _label("", "pluto-meta", wrap=True)
        self.exit_detail.set_selectable(True)
        links = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        links.set_margin_top(4)
        self.open_logs = Gtk.Button(label="Open logs")
        self.open_logs.add_css_class("pluto-link")
        self.open_logs.connect("clicked", self._on_open_logs)
        dismiss = Gtk.Button(label="Dismiss")
        dismiss.add_css_class("pluto-link")
        dismiss.connect("clicked", self._on_dismiss_exit)
        links.append(self.open_logs)
        links.append(dismiss)
        exit_box.append(self.exit_title)
        exit_box.append(self.exit_detail)
        exit_box.append(links)
        self.exit_revealer.set_child(exit_box)
        top.append(self.exit_revealer)

        self.append(top)

        # Spacer pushes quick-status glass tiles to the bottom of the stage
        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        self.append(spacer)

        # Four clickable frosted-glass quick-status tiles
        tiles = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        tiles.set_homogeneous(True)
        tiles.set_margin_top(20)
        self._tile_console = self._make_tile("CONSOLE", "Series S", "720→1080p", self._menu_console)
        self._tile_upscale = self._make_tile("UPSCALING", "DLSS Quality", "Frame Gen Off", self._menu_upscaling)
        self._tile_rt = self._make_tile("RAY TRACING", "RT Off", "Standard Barriers", self._menu_ray_tracing)
        self._tile_display = self._make_tile("DISPLAY", "Windowed", "SDR · Standard", self._menu_display)
        for btn, _val, _det in (
            self._tile_console, self._tile_upscale, self._tile_rt, self._tile_display,
        ):
            tiles.append(btn)
        self.append(tiles)

    def _make_tile(self, kicker: str, value: str, detail: str,
                   menu=None) -> tuple[Gtk.Button, Gtk.Label, Gtk.Label]:
        btn = Gtk.Button()
        btn.add_css_class("pluto-tile")
        btn.connect("clicked", lambda _b: menu(btn) if menu else self._go_tab("Settings"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_halign(Gtk.Align.FILL)
        k = _label(kicker, "pluto-tile-kicker")
        v = _label(value, "pluto-tile-value")
        v.set_ellipsize(Pango.EllipsizeMode.END)
        d = _label(detail, "pluto-tile-detail")
        d.set_ellipsize(Pango.EllipsizeMode.END)
        box.append(k)
        box.append(v)
        box.append(d)
        btn.set_child(box)
        return btn, v, d

    # ------------------------------------------------------------------
    # Settings View (Frosted Glass Cards for the SETTINGS tab)
    # ------------------------------------------------------------------
    def _build_settings(self) -> Gtk.Box:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        root.set_valign(Gtk.Align.START)

        # 1. GAME card
        game_card, game_body = _card("GAME EXECUTABLE & SAVES")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        row.add_css_class("pluto-row")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.CENTER)
        self.game_title = _label("", "pluto-game-name", wrap=True)
        self.game_where = _label("", "pluto-meta")
        self.game_where.set_ellipsize(Pango.EllipsizeMode.START)
        text.append(self.game_title)
        text.append(self.game_where)
        row.append(text)

        btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btns.set_valign(Gtk.Align.CENTER)
        self.choose = Gtk.Button.new_with_mnemonic("_Change…")
        self.choose.add_css_class("pluto-btn-quiet")
        self.choose.connect("clicked", self._on_choose_game)
        btns.append(self.choose)
        row.append(btns)
        game_body.append(row)

        self.game_feedback = _label("", "pluto-meta", wrap=True)
        self.game_feedback.set_visible(False)
        game_body.append(self.game_feedback)
        root.append(game_card)

        # 2. GRAPHICS & UPSCALING card
        gfx_card, gfx_body = _card("GRAPHICS & UPSCALING")
        self.quality_dropdown = _select_dropdown(
            [label for _, label in q.QUALITY_CHOICES],
            "Auto picks the best verified profile for this GPU's VRAM; Custom unlocks manual resolution and upscaler",
        )
        self.quality_note = _label("", "pluto-meta", wrap=True)
        gfx_body.append(self._setting_row("Quality preset", self.quality_note, self.quality_dropdown))

        self.res_dropdown = _select_dropdown(
            [r[1] for r in RES_PRESETS],
            "Output resolution and Xbox console profile (Series S vs Series X)",
        )
        self.preset_measured = _label("", "pluto-meta", wrap=True)
        gfx_body.append(self._setting_row("Resolution & console", self.preset_measured, self.res_dropdown))

        self.upscaler_dropdown = _select_dropdown(
            [u[1] for u in self._upscalers],
            "Super-resolution upscaler (DLSS available on NVIDIA cards)",
        )
        self.saved_note = _label("", "pluto-meta", wrap=True)
        self.saved_note.set_visible(False)
        gfx_body.append(self._setting_row(
            "Upscaler",
            "DLSS replaces the title's FSR pass via NVIDIA Streamline.",
            self.upscaler_dropdown,
        ))

        self.fg_dropdown = _select_dropdown(
            [f[1] for f in FRAMEGEN_CHOICES],
            "DLSS Frame Generation (2× on RTX 40/50; 3× and 4× Multi-Frame Generation on RTX 50)",
        )
        self._fg_note = _label(
            "2× works on RTX 40/50 series; 3× and 4× Multi-Frame Generation targets RTX 50 series (requires a DLSS upscaler).",
            "pluto-meta", wrap=True,
        )
        gfx_body.append(self._setting_row("DLSS Frame Generation", self._fg_note, self.fg_dropdown))
        gfx_body.append(self.saved_note)
        root.append(gfx_card)

        # 3. RAY TRACING card
        rt_card, rt_body = _card("RAY TRACING")

        # The switches below are independent and two pull against each other
        # (Headroom keeps VRAM down, High Textures uses more), so a new user
        # cannot tell what to pick. One click sets the tested 12 GB profile;
        # each switch stays editable afterwards.
        self.recommend_button = Gtk.Button(label="Recommended for this GPU")
        self.recommend_button.set_halign(Gtk.Align.START)
        self.recommend_button.set_tooltip_text(
            "DXR off, Scoped Barriers on, memory headroom on and High Textures on: the profile measured on a 12 GB NVIDIA card (about 20 fps base, about 40 shown with 2x frame generation). The memory numbers follow the card in the machine; every switch stays editable."
        )
        self.recommend_button.connect("clicked", self._on_recommend_clicked)
        rt_body.append(self.recommend_button)

        self.dxr_toggle = Gtk.Switch()
        self.dxr_toggle.set_valign(Gtk.Align.CENTER)
        self.dxr_toggle.connect("notify::active", self._on_hw_rt_toggled)
        rt_body.append(self._setting_row(
            "Hardware Ray Tracing (DXR)",
            "Uses hardware acceleration structures and inline ray queries on the RT runtime (1080p Series S, or 1440p Series X with Headroom Mode).",
            self.dxr_toggle,
        ))

        self.barriers_toggle = Gtk.Switch()
        self.barriers_toggle.set_valign(Gtk.Align.CENTER)
        self.barriers_toggle.connect("notify::active", self._on_pref_changed)
        rt_body.append(self._setting_row(
            "Scoped GPU Barriers",
            "Reduces full-GPU pipeline stalls for lower frame times and fewer hitches.",
            self.barriers_toggle,
        ))

        monitors = read_monitors()
        self.monitor_names = ["Primary display"] + monitors
        self.monitor_dropdown = Gtk.DropDown.new_from_strings(self.monitor_names)
        self.monitor_dropdown.set_tooltip_text(
            "Which screen the game opens on. KDE's priority-1 output is the default; pick another "
            "here when more than one is connected.")
        self.monitor_dropdown.set_valign(Gtk.Align.CENTER)
        self.monitor_dropdown.connect("notify::selected", lambda *_: self._on_pref_changed())
        self.row_monitor = self._setting_row(
            "Display",
            "The monitor the game window opens on. Also what HDR is measured against when it is on.",
            self.monitor_dropdown,
        )

        self.sharpness_dropdown = Gtk.DropDown.new_from_strings(
            ["Sharpness 0.0", "Sharpness 0.2", "Sharpness 0.4", "Sharpness 0.6", "Sharpness 0.8", "Sharpness 1.0"])
        self.sharpness_dropdown.set_tooltip_text(
            "DLSS's own sharpening. 0.4 is the mild default; raise it if the picture reads soft, "
            "lower it if edges sparkle. Only used when DLSS is on.")
        self.sharpness_dropdown.set_valign(Gtk.Align.CENTER)
        self.sharpness_dropdown.connect("notify::selected", lambda *_: self._on_pref_changed())
        self.row_sharpness = self._setting_row(
            "DLSS sharpness",
            "The shader-level sharpening DLSS applies after upscaling. It is the one picture control that costs no frame time.",
            self.sharpness_dropdown,
        )

        self.vram_saver_toggle = Gtk.Switch()
        self.vram_saver_toggle.set_valign(Gtk.Align.CENTER)
        self.vram_saver_toggle.connect("notify::active", self._on_pref_changed)
        self.row_memory = self._setting_row(
            "Memory headroom (sized to your card)",
            "Sizes the memory switches to the card in front of you: a 12 GB card gets the measured profile (3,200 MB texture ceiling at 1440p), a 10 GB card 2,400, an 8 GB card 1,900 — with the target reserve and window bar scaled to match. The engine side (shared shader tables, one staging pool, lazy depth twins, memory in place) is the same on every card.",
            self.vram_saver_toggle,
        )

        self.panel_toggle = Gtk.Switch()
        self.panel_toggle.set_valign(Gtk.Align.CENTER)
        self.panel_toggle.connect("notify::active", self._on_pref_changed)
        self.row_panel = self._setting_row(
            "In-game settings panel (F10)",
            "Press F10 in the game for a menu the runtime draws itself: frame-rate line, Frame Gen 2x/3x/4x, DLSS sharpness, texture ceiling, stream budget and textures in PC memory. Every one takes effect at once, no restart.",
            self.panel_toggle,
        )

        # Shown under the High Textures row when the switch is on for a PC that
        # cannot hold the working set: the warning belongs at the switch, not
        # in a log after the run has swapped and died.
        self.high_textures_note = _label("", "pluto-meta", wrap=True)
        self.high_textures_note.set_visible(False)

        self.high_textures_toggle = Gtk.Switch()
        self.high_textures_toggle.set_valign(Gtk.Align.CENTER)
        self.high_textures_toggle.connect("notify::active", self._on_pref_changed)
        high_textures_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        high_textures_text.append(_label(
            "2K streamed textures instead of the 1024 px cap (sharper cloth), textures spill to memory "
            "instead of waiting (less pop-in), and no filled reflections. Uses more VRAM and RAM.",
            "pluto-meta", wrap=True))
        high_textures_text.append(self.high_textures_note)
        self.row_high = self._setting_row("High Textures", high_textures_text, self.high_textures_toggle)

        root.append(rt_card)

        # 3b. MEMORY & TEXTURES: the two switches that trade memory for picture
        mem_card, mem_body = _card("MEMORY & TEXTURES")
        mem_body.append(self.row_memory)
        mem_body.append(self.row_high)
        root.append(mem_card)
        # (made in the ray-tracing section above, shown with the upscaler)
        gfx_body.append(self.row_sharpness)

        # 4. DISPLAY & SYNC card
        disp_card, disp_body = _card("DISPLAY & SYNC")

        self.display_dropdown = _select_dropdown(
            [d[1] for d in DISPLAY_CHOICES],
            "Windowed, borderless (preserves aspect), or fullscreen",
        )
        disp_body.append(self.row_monitor)
        disp_body.append(self._setting_row(
            "Window mode",
            "Fullscreen allows direct-scanout VRR on Wayland compositors.",
            self.display_dropdown,
        ))

        self.hdr_toggle = Gtk.Switch()
        self.hdr_toggle.set_valign(Gtk.Align.CENTER)
        self.hdr_toggle.connect("notify::active", self._on_pref_changed)
        disp_body.append(self._setting_row(
            "HDR10 Output",
            "Enables wide-colour HDR10 output on HDR-capable Wayland displays (auto-selects GE-Proton11-14 when installed).",
            self.hdr_toggle,
        ))

        self.osd_switch = Gtk.Switch()
        self.osd_switch.set_valign(Gtk.Align.CENTER)
        self.osd_switch.connect("notify::active", self._on_pref_changed)
        disp_body.append(self._setting_row(
            "Frame-rate display",
            "Shows frames per second, and the rendered rate beside the multiplier when DLSS Frame Generation is on, "
            "in the game's top-left corner. Drawn by the runtime itself: no overlay program, nothing else on screen.",
            self.osd_switch,
        ))

        self.gsync_toggle = Gtk.Switch()
        self.gsync_toggle.set_valign(Gtk.Align.CENTER)
        self.gsync_toggle.connect("notify::active", self._on_pref_changed)
        disp_body.append(self._setting_row(
            "NVIDIA G-Sync / VRR",
            "Tear-free variable refresh rate on supported displays (pairs cleanly with DLSS Frame Gen).",
            self.gsync_toggle,
        ))

        disp_body.append(self.row_panel)
        root.append(disp_card)

        # 5. TOOLS & UPDATES card
        tools_card, tools_body = _card("MAINTENANCE & UPDATES")

        self.setup = Gtk.Button.new_with_mnemonic("Run _setup")
        self.setup.add_css_class("pluto-btn-quiet")
        self.setup.set_valign(Gtk.Align.CENTER)
        self.setup.connect("clicked", self._on_setup)
        tools_body.append(self._setting_row(
            "Setup wizard",
            "Finds the game and verifies Proton, Streamline, and runtime dependencies.",
            self.setup,
        ))

        has_git = (self.runner.repo / ".git").exists()
        rel_ver = release_version_label(self.runner.repo)
        self._update_sub = _label(
            "Checks this repository for new commits without modifying your local copy."
            if has_git else
            f"Packaged build ({rel_ver or 'standalone release'}). Download newer releases from the project page.",
            "pluto-meta", wrap=True,
        )
        self.update_btn = Gtk.Button.new_with_mnemonic("_Check for updates")
        self.update_btn.add_css_class("pluto-btn-quiet")
        self.update_btn.set_valign(Gtk.Align.CENTER)
        self.update_btn.connect("clicked", self._on_check_updates)
        if has_git:
            tools_body.append(self._setting_row("Updates", self._update_sub, self.update_btn))
        else:
            ver_badge = _label(rel_ver or "Release", "pluto-badge-pill")
            ver_badge.set_valign(Gtk.Align.CENTER)
            tools_body.append(self._setting_row("Version", self._update_sub, ver_badge))
        root.append(tools_card)

        # Wire dropdown signals
        self.quality_dropdown.connect("notify::selected", self._on_quality_changed)
        self.res_dropdown.connect("notify::selected", self._on_picture_changed)
        self.upscaler_dropdown.connect("notify::selected", self._on_picture_changed)
        self.fg_dropdown.connect("notify::selected", self._on_pref_changed)
        self.display_dropdown.connect("notify::selected", self._on_pref_changed)
        return root

    def _tile_menu(self, parent: Gtk.Widget, title: str,
                   rows: list[tuple[str, str, bool, object]]) -> None:
        """The menu of a tile: one row per choice, the current one marked.

        Rows are (label, subtitle, is the current choice, action). The tile is
        the settings surface a player wants; the Settings tab keeps the long
        tail (texture caps, budgets, monitor, sharpness, barriers).
        """
        pop = Gtk.Popover()
        pop.set_parent(parent)
        # The tiles sit at the bottom of the window, so the menu opens upwards:
        # downwards it was cut off by the window edge.
        pop.set_position(Gtk.PositionType.TOP)
        pop.add_css_class("pluto-menu")
        pop.set_autohide(True)
        # set_parent takes ownership; without unparenting, every click leaves
        # another popover and its rows parked on the tile for the session.
        pop.connect("closed", lambda p: p.unparent())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_size_request(320, -1)
        box.append(_label(title, "pluto-menu-title"))
        for label, sub, current, action in rows:
            button = Gtk.Button()
            button.add_css_class("pluto-menu-item")
            if current:
                button.add_css_class("pluto-menu-current")
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            tick = _label("✓" if current else "", "pluto-menu-label")
            tick.set_size_request(14, -1)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            text.append(_label(label, "pluto-menu-label"))
            if sub:
                text.append(_label(sub, "pluto-menu-sub"))
            inner.append(tick)
            inner.append(text)
            button.set_child(inner)

            def activate(_button, a=action) -> None:
                try:
                    a()
                finally:
                    pop.popdown()

            button.connect("clicked", activate)
            box.append(button)
        pop.set_child(box)
        pop.popup()

    def _set_resolution(self, res: str) -> None:
        ids = [r[0] for r in RES_PRESETS]
        if res in ids:
            self.res_dropdown.set_selected(ids.index(res))

    def _set_upscaler(self, upscaler: str) -> None:
        ids = [u[0] for u in self._upscalers]
        if upscaler in ids:
            self.upscaler_dropdown.set_selected(ids.index(upscaler))

    def _set_framegen(self, mode: str) -> None:
        ids = [f[0] for f in FRAMEGEN_CHOICES]
        if mode in ids:
            self.fg_dropdown.set_selected(ids.index(mode))

    def _set_display(self, mode: str) -> None:
        ids = [d[0] for d in DISPLAY_CHOICES]
        if mode in ids:
            self.display_dropdown.set_selected(ids.index(mode))

    def _menu_console(self, parent: Gtk.Widget) -> None:
        x = self.series_x()
        self._tile_menu(parent, "CONSOLE PROFILE", [
            ("Series S", "720p render, 1080p output — the safe profile", not x,
             lambda: self.set_console_profile("series-s")),
            ("Series X", "1440p output — the sharp profile", x,
             lambda: self.set_console_profile("series-x")),
        ])

    def _menu_upscaling(self, parent: Gtk.Widget) -> None:
        up = self.selected_upscaler()
        fg = self.fg_dropdown.get_selected()
        rows = [
            ("DLSS Quality", "sharpest DLSS, drawn at 67 %", up == "dlss-quality",
             lambda: self._set_upscaler("dlss-quality")),
            ("DLSS Balanced", "a little softer, a little faster", up == "dlss-balanced",
             lambda: self._set_upscaler("dlss-balanced")),
            ("DLSS Performance", "fastest, softest — drawn at 50 %", up == "dlss-performance",
             lambda: self._set_upscaler("dlss-performance")),
            ("The title's own scaler", "no DLSS: the full picture, no sharpening", up == "title",
             lambda: self._set_upscaler("title")),
        ]
        self._tile_menu(parent, "UPSCALING · this console only", rows)

    def _menu_ray_tracing(self, parent: Gtk.Widget) -> None:
        on = self.dxr_toggle.get_active()
        self._tile_menu(parent, "RAY TRACING", [
            ("On", "hardware DXR: real reflections, about 1.5 GB of the card", on,
             lambda: self.dxr_toggle.set_active(True)),
            ("Off", "every byte of the card goes to textures", not on,
             lambda: self.dxr_toggle.set_active(False)),
        ])

    def _menu_display(self, parent: Gtk.Widget) -> None:
        mode = self.selected_display()
        self._tile_menu(parent, "DISPLAY", [
            ("Fullscreen", "the whole screen", mode == "fullscreen",
             lambda: self._set_display("fullscreen")),
            ("Borderless", "keeps the picture's aspect", mode == "borderless",
             lambda: self._set_display("borderless")),
            ("A window", "for testing", mode == "window",
             lambda: self._set_display("window")),
        ])

    def _setting_row(self, title: str, sub: str | Gtk.Widget, control: Gtk.Widget) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        row.add_css_class("pluto-row")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.CENTER)
        text.append(_label(title, "pluto-option-title"))
        if isinstance(sub, str):
            text.append(_label(sub, "pluto-meta", wrap=True))
        else:
            text.append(sub)
        row.append(text)
        row.append(control)
        return row

    def _install_keyboard_shortcuts(self) -> None:
        controller = Gtk.EventControllerKey()
        controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(controller)

    def _on_key_pressed(self, _ctrl, keyval: int, _keycode: int, _state) -> bool:
        if keyval != Gdk.KEY_Escape:
            return False
        self._notice = ""
        self._exit_report = None
        self.refresh()
        (self.play if self.play.get_sensitive() else self.choose).grab_focus()
        return True

    def _go_tab(self, name: str) -> None:
        if self._on_navigate is not None:
            self._on_navigate(name)
            return
        root = self.get_root()
        app = root.get_application() if isinstance(root, Gtk.Window) else None
        header = getattr(app, "header", None)
        if header is not None and hasattr(header, "select_tab"):
            header.select_tab(name)

    # ------------------------------------------------------------------
    # State accessors
    # ------------------------------------------------------------------
    def selected_res(self) -> str:
        i = self.res_dropdown.get_selected()
        return RES_PRESETS[i][0] if 0 <= i < len(RES_PRESETS) else DEFAULT_RES

    def selected_upscaler(self) -> str:
        i = self.upscaler_dropdown.get_selected()
        return self._upscalers[i][0] if 0 <= i < len(self._upscalers) else DEFAULT_UPSCALER

    def selected_framegen(self) -> tuple[bool, int]:
        """Return ``(enabled, multiplier)`` where multiplier is 2, 3, or 4."""
        i = self.fg_dropdown.get_selected()
        key = FRAMEGEN_CHOICES[i][0] if 0 <= i < len(FRAMEGEN_CHOICES) else "off"
        if key in ("2", "3", "4"):
            return True, int(key)
        return False, 2

    def series_x(self) -> bool:
        return preset_console(self.selected_res()) == "series-x"

    def selected_quality(self) -> str:
        i = self.quality_dropdown.get_selected()
        return q.QUALITY_CHOICES[i][0] if 0 <= i < len(q.QUALITY_CHOICES) else "auto"

    def selected_display(self) -> str:
        i = self.display_dropdown.get_selected()
        return DISPLAY_CHOICES[i][0] if 0 <= i < len(DISPLAY_CHOICES) else "window"

    def fullscreen(self) -> bool:
        return self.selected_display() == "fullscreen"

    def borderless(self) -> bool:
        return self.selected_display() == "borderless"

    def _osd_on(self) -> bool:
        return self.osd_switch.get_active()

    # ------------------------------------------------------------------
    # Sidebar & external actions
    # ------------------------------------------------------------------
    def set_console_profile(self, console: str, res: str | None = None) -> None:
        """Switch between Xbox Series S (1080p) and Xbox Series X (1440p).

        A switch saves the leaving profile under its own key, loads the target
        (whose own saved resolution wins over the console default), applies an
        explicitly picked resolution last, and files the result under the
        target. The page and the store pointer are always moved together.
        """
        res_ids = [r[0] for r in RES_PRESETS]
        if res is not None and res not in res_ids:
            res = None
        target_res = res or ("1440" if console == "series-x" else DEFAULT_RES)
        # Already on that console: a click is not a reason to reset the
        # resolution the player picked inside it.
        if res is None and preset_console(self.selected_res()) == console:
            self._save_gui_prefs()
            self.refresh()
            return
        # Save what the console we are leaving had, under its own key. The
        # resolution is still the leaving one here; callers that changed the
        # dropdown first (the resolution picker) revert it before coming in.
        self._save_gui_prefs()
        self._profile_console = console
        # Move to the target with saves silenced: the restore applies the
        # target's own keys, and the trailing save files them under it.
        self._with_sync(lambda: self.res_dropdown.set_selected(res_ids.index(target_res)))
        restored = self._restore_gui_prefs(console=console, fallback_res=target_res)
        if not restored:
            self._profile_console = preset_console(self.selected_res())
            return
        if res is not None:
            # The pick that triggered the switch, not whatever the profile had.
            self._with_sync(lambda: self.res_dropdown.set_selected(res_ids.index(res)))
        self._save_gui_prefs()
        self.refresh()

    # ------------------------------------------------------------------
    # Refresh & UI Synchronization
    # ------------------------------------------------------------------
    def _update_game(self, game: GameSelection) -> None:
        self._last_game = game
        self.game_title.remove_css_class("is-missing")
        if not game.path:
            self.game_title.set_label("No game chosen yet")
            self.game_where.set_label("Pick the game's .exe file to start.")
            self.game_where.set_tooltip_text(None)
            self.choose.set_label("_Choose game…")
            self._hero_game_chip.set_label("No executable configured")
            self._hero_sub.set_label("Choose your game executable in Settings to launch.")
        elif game.exists:
            self.game_title.set_label(game.display_name.replace("_", "_\u200b"))
            where = game.short_folder
            if game.source == "env":
                where = f"{where} · set by GAME" if where else "set by GAME"
            self.game_where.set_label(where)
            self.game_where.set_tooltip_text(game.path)
            self.choose.set_label("_Change…")
            self._hero_game_chip.set_label(game.display_name)
            console_name = "Xbox Series X" if self.series_x() else "Xbox Series S"
            self._hero_sub.set_label(f"{console_name} runtime profile · Ready on Linux via Proton & NVIDIA")
        else:
            self.game_title.set_label("Can't find the game")
            self.game_title.add_css_class("is-missing")
            self.game_where.set_label(f"It was {game.display_name} in {game.short_folder}")
            self.game_where.set_tooltip_text(game.path)
            self.choose.set_label("_Find it…")
            self._hero_game_chip.set_label("Game file missing")
            self._hero_sub.set_label("The saved game executable could not be found. Re-select it in Settings.")
        self.game_feedback.set_label(self._notice)
        self.game_feedback.set_visible(bool(self._notice))

    def _update_controls_and_tiles(self, enabled: bool) -> None:
        for w in (
            self.quality_dropdown, self.res_dropdown, self.upscaler_dropdown,
            self.fg_dropdown, self.display_dropdown,
            self.dxr_toggle, self.barriers_toggle, self.vram_saver_toggle,
            self.high_textures_toggle, self.panel_toggle,
            self.hdr_toggle, self.gsync_toggle,
            # These two stayed live while a launch ran: clicking them changed
            # nothing but the saved preferences, which reads as a bug.
            self.sharpness_dropdown, self.monitor_dropdown,
            self.osd_switch, self.recommend_button,
        ):
            w.set_sensitive(enabled)

        self._update_quality_note()
        results = read_preset_results(self.runner.repo / "presets-measured.json")
        measured = preset_measured_label(self.selected_res(), self.selected_upscaler(), results)
        if measured == "not measured yet":
            console_name = "Xbox Series X" if self.series_x() else "Xbox Series S"
            self.preset_measured.set_label(f"{console_name} console profile.")
        else:
            self.preset_measured.set_label(f"On this PC: {measured}.")
        note = saved_profile_note(detect_profile()) if self.selected_res() == DEFAULT_RES else ""
        self.saved_note.set_label(note)
        self.saved_note.set_visible(bool(note))


        # Update hero badge, summary line, and quick-status tiles
        res_id = self.selected_res()
        console_short = "Series X" if self.series_x() else "Series S"
        res_short = {
            "720-1080": "1080p",
            "1080": "1080p Native",
            "1080-1440": "1440p",
            "1440": "1440p Native",
            "4k": "4K",
        }.get(res_id, res_id)
        self._hero_pill.set_label(f"XBOX {console_short.upper()} · {res_short.upper()}")

        up_id = self.selected_upscaler()
        up_short = {
            "title": "Title FSR",
            "dlss-quality": "DLSS Quality",
            "dlss-balanced": "DLSS Balanced",
            "dlss-performance": "DLSS Perf",
            "fsr-quality": "FSR Quality",
            "fsr-balanced": "FSR Balanced",
            "fsr-performance": "FSR Perf",
        }.get(up_id, up_id)

        fg_on, fg_mult = self.selected_framegen()
        if fg_on:
            fg_short = f"{fg_mult}× DLSS MFG" if fg_mult >= 3 else "2× DLSS FG"
        else:
            fg_short = "Frame Gen Off"

        rt_short = "Ray Traced" if self.dxr_toggle.get_active() else "RT Off"

        barrier_short = "Scoped Barriers On" if self.barriers_toggle.get_active() else "Standard Barriers"

        disp_short = {
            "window": "Windowed",
            "borderless": "Borderless",
            "fullscreen": "Fullscreen",
        }.get(self.selected_display(), "Windowed")
        sync_bits = []
        if self.hdr_toggle.get_active():
            sync_bits.append("HDR10")
        if self.gsync_toggle.get_active():
            sync_bits.append("G-Sync")
        sync_detail = " · ".join(sync_bits) if sync_bits else "SDR · Standard"

        # Fill the 4 frosted-glass tiles
        self._tile_console[1].set_label(console_short)
        self._tile_console[2].set_label(res_short)
        self._tile_upscale[1].set_label(up_short)
        self._tile_upscale[2].set_label(fg_short)
        self._tile_rt[1].set_label(rt_short)
        self._tile_rt[2].set_label(barrier_short)
        self._tile_display[1].set_label(disp_short)
        self._tile_display[2].set_label(sync_detail)

        # Hero clickable profile summary
        q_choice = self.selected_quality()
        q_label = f"Auto ({self._auto_tier.title()})" if q_choice == "auto" and self._auto_tier else q_choice.title()
        summary_parts = [q_label, up_short]
        if fg_on:
            summary_parts.append(fg_short)
        if rt_short != "RT Off":
            summary_parts.append(rt_short)
        if self.barriers_toggle.get_active():
            summary_parts.append("Scoped Barriers")
        if self.vram_saver_toggle.get_active():
            summary_parts.append("VRAM Headroom")
        if sync_bits:
            summary_parts.extend(sync_bits)
        self._hero_summary_lbl.set_label(" · ".join(summary_parts))

        # Warn subtly if Frame Gen is selected while using non-DLSS upscaler under Custom quality
        if fg_on and q_choice == "custom" and not up_id.startswith("dlss-"):
            self._fg_note.set_label(
                "Note: DLSS Frame Generation requires a DLSS upscaler (pick DLSS Quality, Balanced, or Performance above)."
            )
        else:
            self._fg_note.set_label(
                "2× works on RTX 40/50 series; 3× and 4× Multi-Frame Generation targets RTX 50 series (requires a DLSS upscaler)."
            )

        if self._on_console_changed is not None:
            self._on_console_changed("series-x" if self.series_x() else "series-s")

    def _update_shader(self, st: ShaderLoadStatus) -> None:
        self.shader_revealer.set_reveal_child(st.active)
        if not st.active:
            return
        if st.indeterminate:
            self.shader_bar.pulse()
        else:
            self.shader_bar.set_fraction(st.percent / 100.0)
        self._shader_note.set_label(st.note)
        self._shader_note.set_visible(bool(st.note))

    def _check_exit(self) -> None:
        child = self._watched_child
        if child is None or child.poll() is None:
            return
        self._watched_child = None
        message = last_launcher_message(read_log_since(gui_log_path(), self._log_offset))
        # The run's own log names a GPU fault; the launcher's last message does
        # not. Read both.
        tail = read_log_since(state_dir() / "play.log", self._launch_log_offset)
        self._exit_report = describe_exit(
            child.returncode, self._user_stopped,
            ran_seconds=time.time() - self._launch_ts, message=message,
            fault=notice_fault(tail))

    def _game_is_up(self) -> bool:
        """Whether the runtime has presented a frame since this launch."""
        return game_presented(state_dir() / "play.log", self._launch_log_offset)

    @property
    def launch_pending(self) -> bool:
        """Whether Play was pressed and the title has not drawn yet."""
        return self._launch_pending

    def _update_launch(self) -> None:
        if not self._launch_pending:
            return
        # A clean exit (or Stop) before the first frame leaves no exit report,
        # so the child's own state has to end the wait too: otherwise the card
        # pulses "Starting Pluto" for the rest of the session.
        child = self._watched_child
        done = (self._exit_report is not None or child is None
                or child.poll() is not None or self._game_is_up())
        if done:
            self._launch_pending = False
            self.launch_revealer.set_reveal_child(False)
            return
        self.launch_bar.pulse()

    def _update_exit(self) -> None:
        report = self._exit_report
        self.exit_revealer.set_reveal_child(report is not None)
        if report is None:
            return
        self.exit_title.set_label(report.title)
        self.exit_detail.set_label(report.detail)
        self.exit_title.remove_css_class("is-error")
        if report.kind == "error":
            self.exit_title.add_css_class("is-error")

    def refresh(self) -> None:
        gate = self.runner.refresh_gate()
        game = read_game_selection()
        play_pid = self.runner.running_pid("play")
        warm_pid = self.runner.running_pid("warm")
        if play_pid is None and warm_pid is None:
            self._skipped_shaders = False
        self.shader_status = read_shader_load_status(
            play_pid=play_pid, warm_pid=warm_pid,
            launch_ts=self._launch_ts, skipped_shaders=self._skipped_shaders)
        self._check_exit()

        view = compute_launch_state(
            gate=gate, game=game, series_x=self.series_x(), play_pid=play_pid,
            warm_pid=warm_pid, fullscreen=self.fullscreen(), hud=False,
            shader_load=self.shader_status)
        self._update_game(game)
        self._update_controls_and_tiles(view.options_enabled)
        self._update_shader(self.shader_status)
        self._update_launch()
        self._update_exit()
        self._update_high_textures_note()
        # The backdrop follows the console the resolution is on, so the picture
        # and the badge can never disagree.
        try:
            from .. import branding
            branding.set_console_art(self._console_key())
        except Exception:
            pass

        for cls in _STATUS_CLASSES:
            self._status_box.remove_css_class(cls)
        self._status_box.add_css_class(f"state-{view.state_code}")
        self._status_box.set_visible(view.state_code != "ready")
        alert = read_play_alert() if play_pid is not None else ""
        self.status_title.set_label("Attention" if alert else view.status_title)
        self.status.set_label(alert or view.status_detail)
        self.status.set_visible(bool(alert or view.status_detail))

        self.stop.set_visible(view.stop_enabled)
        self.play.set_visible(not view.stop_enabled)
        self.play.set_sensitive(view.play_enabled)
        self.stop.set_label(view.stop_label.upper())
        self.setup.set_sensitive(view.setup_enabled)
        self.choose.set_sensitive(view.choose_enabled)

    # ------------------------------------------------------------------
    # Actions & Persistence
    # ------------------------------------------------------------------
    def start(self) -> bool:
        self.refresh()
        gate = self.runner.gate
        if not gate.allows("play"):
            self.status.set_label(gate.reason("play"))
            return False
        if not self._last_game.exists:
            return False
        self._on_play(None)
        return self.runner.running_pid("play") is not None

    def _notify(self) -> None:
        self.refresh()
        if self._on_state_changed is not None:
            self._on_state_changed()

    def _update_high_textures_note(self) -> None:
        """Warn at the switch, not after the run has swapped and died."""
        warning = None
        if self.high_textures_toggle.get_active():
            if self._ram_mb is None:
                self._ram_mb = read_ram_mb()
            warning = high_textures_warning(self._ram_mb)
        self.high_textures_note.set_label(warning or "")
        self.high_textures_note.set_visible(bool(warning))

    def _on_hw_rt_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._syncing:
            return
        self._save_gui_prefs()
        self.refresh()

    def _on_recommend_clicked(self, _button: Gtk.Button) -> None:
        # The tested 12 GB profile, sized to this PC: DXR off, scoped barriers
        # on, VRAM headroom on, and the 2K streamed textures only where the RAM
        # to hold them is there (a 16 GB machine swaps with them). Every switch
        # stays editable afterwards.
        profile = recommended_profile(self._card_mb, read_ram_mb())

        def apply() -> None:
            self.dxr_toggle.set_active(profile["hw_rt"])
            self.barriers_toggle.set_active(profile["scoped_barriers"])
            self.vram_saver_toggle.set_active(profile["vram_saver"])
            self.high_textures_toggle.set_active(profile["high_textures"])

        self._with_sync(apply)
        self._save_gui_prefs()
        self.refresh()

    def _on_pref_changed(self, *_args) -> None:
        if not self._syncing:
            self._save_gui_prefs()
        self.refresh()

    def _console_key(self) -> str:
        """Which profile the settings belong to.

        An explicit key, not the resolution widget: a resolution in the other
        console's range is a console switch, and only a switch moves this.
        """
        return self._profile_console

    @staticmethod
    def _default_res(console: str) -> str:
        return "1440" if console == "series-x" else DEFAULT_RES

    def _restore_gui_prefs(self, console: str | None = None,
                           fallback_res: str | None = None) -> bool:
        """Apply the saved profile for `console`.

        Every value is validated before it reaches a widget, so a hand-edited,
        null or half-written file cannot raise halfway through and leave a
        mixture of two profiles on screen. Returns False when the store cannot
        be read at all; the caller then must not save over it.
        """
        console = console or self._profile_console
        try:
            prefs = load_profile(console=console)
        except Exception:
            return False
        if not isinstance(prefs, dict):
            return False
        fg_ids = [f[0] for f in FRAMEGEN_CHOICES]
        disp_ids = [d[0] for d in DISPLAY_CHOICES]
        up_ids = [u[0] for u in self._upscalers]
        q_ids = [c for c, _ in q.QUALITY_CHOICES]
        res_ids = [r[0] for r in RES_PRESETS]

        def flag(key: str) -> bool:
            value = prefs.get(key, False)
            if isinstance(value, bool):
                return value
            return str(value).strip().lower() in ("1", "true", "yes", "on")

        def count(key: str, default: int, high: int) -> int:
            try:
                value = int(prefs.get(key, default))
            except (TypeError, ValueError):
                return default
            return value if 0 <= value <= high else default

        def choice(key: str, allowed: list[str], default: str) -> str:
            value = str(prefs.get(key, default))
            return value if value in allowed else default

        saved_res = str(prefs.get("res", ""))
        fallback = fallback_res or self._default_res(console)
        # A profile may only carry a resolution of its own console. A migrated
        # file could hold the other one, which would silently turn this
        # profile into the other console on the next save.
        if saved_res not in res_ids or preset_console(saved_res) != console:
            saved_res = (fallback if preset_console(fallback) == console
                         else self._default_res(console))
        saved_monitor = str(prefs.get("monitor", ""))
        monitor_index = (self.monitor_names.index(saved_monitor)
                         if saved_monitor in self.monitor_names else 0)
        self._monitor_missing = saved_monitor if saved_monitor and monitor_index == 0 else ""
        fg_mode = choice("framegen_mode", fg_ids, "off")
        disp_mode = choice("display_mode", disp_ids, "window")
        upscaler = choice("upscaler", up_ids, "")
        quality = choice("quality", q_ids, "")
        if not upscaler or not quality:
            # A profile written before these keys moved into the store: seed
            # it from the one global choice, so a console switch does not carry
            # the other console's upscaler across.
            try:
                legacy = q.load_choices(q.choices_path())
            except Exception:
                legacy = {}
            legacy_up = str(legacy.get("UPSCALER", ""))
            legacy_quality = str(legacy.get("QUALITY", ""))
            if not upscaler and legacy_up in up_ids:
                upscaler = legacy_up
            if not quality and legacy_quality in q_ids:
                quality = legacy_quality
        # A profile with neither a saved key nor a legacy one starts from the
        # neutral defaults, never from whatever the other console left on
        # screen.
        if not upscaler:
            upscaler = DEFAULT_UPSCALER if DEFAULT_UPSCALER in up_ids else ""
        if not quality:
            quality = "auto"

        def restore() -> None:
            self.dxr_toggle.set_active(flag("hw_rt"))
            self.barriers_toggle.set_active(flag("scoped_barriers"))
            self.vram_saver_toggle.set_active(flag("vram_saver"))
            self.high_textures_toggle.set_active(flag("high_textures"))
            self.panel_toggle.set_active(flag("settings_panel"))
            self.sharpness_dropdown.set_selected(count("sharpness_step", 2, 5))
            self.monitor_dropdown.set_selected(monitor_index)
            self.hdr_toggle.set_active(flag("hdr"))
            self.gsync_toggle.set_active(flag("gsync"))
            self.osd_switch.set_active(flag("osd"))
            self.fg_dropdown.set_selected(fg_ids.index(fg_mode))
            self.display_dropdown.set_selected(disp_ids.index(disp_mode))
            if upscaler:
                self.upscaler_dropdown.set_selected(up_ids.index(upscaler))
            if quality:
                self._restored_quality = quality
                self.quality_dropdown.set_selected(q_ids.index(quality))
            self.res_dropdown.set_selected(res_ids.index(saved_res))

        try:
            self._with_sync(restore)
        except Exception:
            return False
        self._profile_console = console
        return True

    def _save_gui_prefs(self) -> None:
        fg_idx = self.fg_dropdown.get_selected()
        fg_mode = FRAMEGEN_CHOICES[fg_idx][0] if 0 <= fg_idx < len(FRAMEGEN_CHOICES) else "off"
        monitor_idx = self.monitor_dropdown.get_selected()
        if 0 < monitor_idx < len(self.monitor_names):
            monitor = self.monitor_names[monitor_idx]
        elif self._monitor_missing and self._monitor_missing not in self.monitor_names:
            # A monitor saved on another desk: keep the name, so plugging it
            # back in restores the choice instead of dropping it.
            monitor = self._monitor_missing
        else:
            monitor = self.monitor_names[0] if self.monitor_names else ""
        prefs = {
            "hw_rt": self.dxr_toggle.get_active(),
            "scoped_barriers": self.barriers_toggle.get_active(),
            "vram_saver": self.vram_saver_toggle.get_active(),
            "high_textures": self.high_textures_toggle.get_active(),
            "settings_panel": self.panel_toggle.get_active(),
            "sharpness_step": self.sharpness_dropdown.get_selected(),
            "monitor": monitor,
            "framegen_mode": fg_mode,
            "hdr": self.hdr_toggle.get_active(),
            "gsync": self.gsync_toggle.get_active(),
            "osd": self.osd_switch.get_active(),
            "display_mode": self.selected_display(),
            # Picture and quality are part of the console profile too: they
            # used to live in one global file, so Series S's upscaler was the
            # upscaler on Series X.
            "upscaler": self.selected_upscaler(),
            "quality": self.selected_quality(),
        }
        prefs["res"] = self.selected_res()
        try:
            save_profile(prefs, self._console_key())
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Quality tier synchronization (gui/quality.py)
    # ------------------------------------------------------------------
    def _quality_worker(self) -> None:
        repo = self.runner.repo
        card = q.read_card_mb(repo)
        tiers = {t: q.tier_values(repo, t, card or 0, self._gpu_vendor) for t in q.TIERS}
        needs = {t: q.tier_need_mb(repo, t) for t in q.TIERS}
        GLib.idle_add(self._quality_ready, card, q.auto_tier(repo, card), tiers, needs)

    def _quality_ready(self, card: int | None, auto: str | None,
                       tiers: dict[str, q.TierValues], needs: dict[str, int]) -> bool:
        self._card_mb, self._auto_tier, self._tiers, self._needs = card, auto, tiers, needs
        if auto:
            self._with_sync(lambda: self.quality_dropdown.get_model().splice(
                0, 1, [f"Auto ({auto.title()})"]))
            self._with_sync(lambda: self.quality_dropdown.set_selected(
                self._quality_index(self._restored_quality)))
        if self.selected_quality() != "custom":
            self._apply_tier()
        # The tier's upscaler (and a same-console resolution) belongs to this
        # profile; write it now that the widgets are settled.
        self._save_gui_prefs()
        self.refresh()
        return False

    def _with_sync(self, fn: Callable[[], object]) -> None:
        # Reentrant: a nested restore must not re-enable saves while an outer
        # restore is still applying widgets.
        previous = self._syncing
        self._syncing = True
        try:
            fn()
        finally:
            self._syncing = previous

    @staticmethod
    def _quality_index(choice: str) -> int:
        ids = [c for c, _ in q.QUALITY_CHOICES]
        return ids.index(choice) if choice in ids else 0

    def _effective_tier(self) -> str | None:
        choice = self.selected_quality()
        if choice == "auto":
            return self._auto_tier
        return choice if choice in q.TIERS else None

    def _apply_tier(self) -> None:
        values = self._tiers.get(self._effective_tier() or "")
        if values is None:
            return
        res_ids = [r[0] for r in RES_PRESETS]
        up_ids = [u[0] for u in self._upscalers]

        def fill() -> None:
            # The tier may suggest a resolution, but it must not move the page
            # to the other console behind the player's back: Auto on a 12 GB
            # card suggests 720p, Ultra suggests a Series X preset. The console
            # belongs to the player; only a same-console resolution is applied.
            if values.res in res_ids and preset_console(values.res) == self._profile_console:
                self.res_dropdown.set_selected(res_ids.index(values.res))
            if values.upscaler in up_ids:
                self.upscaler_dropdown.set_selected(up_ids.index(values.upscaler))
        self._with_sync(fill)

    def _on_quality_changed(self, *_args) -> None:
        if self._syncing:
            return
        if self.selected_quality() != "custom":
            self._apply_tier()
        self._save_choices()
        self._save_gui_prefs()
        self.refresh()

    def _on_picture_changed(self, *_args) -> None:
        if self._syncing:
            self.refresh()
            return
        picked = self.selected_res()
        target = preset_console(picked)
        if target != self._profile_console:
            # A resolution from the other console's range is a console switch,
            # not a setting inside this profile. Revert the widget first, so the
            # leaving profile is saved with its own resolution, then switch.
            try:
                stored = str(load_profile(console=self._profile_console).get("res", ""))
            except Exception:
                stored = ""
            res_ids = [r[0] for r in RES_PRESETS]
            here = stored if stored in res_ids else self._default_res(self._profile_console)
            self._with_sync(lambda: self.res_dropdown.set_selected(res_ids.index(here)))
            self.set_console_profile(target, res=picked)
            return
        values = self._tiers.get(self._effective_tier() or "")
        after = q.choice_after_change(self.selected_quality(), self.selected_res(),
                                      self.selected_upscaler(), values)
        if after != self.selected_quality():
            self._with_sync(lambda: self.quality_dropdown.set_selected(
                self._quality_index(after)))
        self._save_choices()
        self._save_gui_prefs()
        self.refresh()

    def _restore_choices(self) -> None:
        saved = q.load_choices(q.choices_path())
        # An upgrade that has only the old global choices file: its resolution
        # names the console the player was on. Without this an empty store says
        # Series S, and a 1440p player opens at 720p.
        try:
            if not load_profile(console=self._profile_console):
                legacy_res = str(saved.get("RES", ""))
                if legacy_res in {r[0] for r in RES_PRESETS}:
                    self._profile_console = preset_console(legacy_res)
        except Exception:
            pass
        self._restored_quality = saved.get("QUALITY", "auto")
        res_ids = [r[0] for r in RES_PRESETS]
        up_ids = [u[0] for u in self._upscalers]

        def restore() -> None:
            self.quality_dropdown.set_selected(self._quality_index(self._restored_quality))
            if self._restored_quality == "custom":
                if saved.get("RES") in res_ids:
                    self.res_dropdown.set_selected(res_ids.index(saved["RES"]))
                if saved.get("UPSCALER") in up_ids:
                    self.upscaler_dropdown.set_selected(up_ids.index(saved["UPSCALER"]))
        self._with_sync(restore)

    def _save_choices(self) -> None:
        choice = self.selected_quality()
        self._restored_quality = choice
        choices = {"QUALITY": choice}
        if choice == "custom":
            choices.update(RES=self.selected_res(), UPSCALER=self.selected_upscaler())
        try:
            q.save_choices(q.choices_path(), choices)
            self._choice_error = ""
        except (OSError, ValueError) as exc:
            self._choice_error = f"This choice couldn't be remembered ({exc})."

    def _update_quality_note(self) -> None:
        choice = self.selected_quality()
        if not self._needs and choice != "custom":
            self.quality_note.set_label("Checking this PC's video memory…")
            return
        tier = self._effective_tier()
        note = q.quality_note(tier, choice == "auto", self._needs.get(tier or "", 0),
                              self._card_mb)
        if self._choice_error:
            note = f"{note} {self._choice_error}"
        self.quality_note.set_label(note)

    # ------------------------------------------------------------------
    # Updates, dialogs, launch & stop
    # ------------------------------------------------------------------
    def _on_check_updates(self, _button) -> None:
        self.update_btn.set_sensitive(False)
        self._update_sub.set_label("Looking for new changes…")
        threading.Thread(target=self._update_worker, daemon=True).start()

    def _update_worker(self) -> None:
        text = ""
        failed = False
        try:
            proc = self.runner.run("fetch", capture=True, timeout=90,
                                   env={"GIT_TERMINAL_PROMPT": "0"})
            if proc.returncode != 0:
                failed = True
            else:
                counts = self.runner.run("commits-behind", capture=True, timeout=30)
                if counts.returncode != 0:
                    failed = True
                else:
                    text = counts.stdout or ""
        except (PermissionError, ValueError, OSError, subprocess.SubprocessError):
            failed = True
        GLib.idle_add(self._show_update, text, failed)

    def _show_update(self, text: str, failed: bool) -> bool:
        self.update_btn.set_sensitive(True)
        self._update_sub.set_label(update_sentence(parse_commits_behind(text), failed=failed))
        return False

    def _on_open_logs(self, _button) -> None:
        self._go_tab("Logs")

    def _on_dismiss_exit(self, _button) -> None:
        self._exit_report = None
        self.refresh()

    def _on_choose_game(self, _button) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose the game's .exe file")
        exe_filter = Gtk.FileFilter()
        exe_filter.set_name("Game executables (*.exe)")
        exe_filter.add_pattern("*.exe")
        exe_filter.add_pattern("*.EXE")
        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(exe_filter)
        filters.append(all_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(exe_filter)
        if self._last_game.path:
            parent = Path(self._last_game.path).parent
            if parent.is_dir():
                dialog.set_initial_folder(Gio.File.new_for_path(str(parent)))
        root = self.get_root()
        dialog.open(root if isinstance(root, Gtk.Window) else None, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        if gfile is None:
            return
        picked = gfile.get_path()
        if not picked:
            self._notice = "That isn't a file on this PC; pick the .exe from a local folder."
            self.refresh()
            return
        try:
            proc = self.runner.set_game(picked)
        except (PermissionError, ValueError) as exc:
            self._notice = f"Not saved: {exc}"
        else:
            if proc.returncode == 0:
                self._notice = "Saved. Pluto will use this game from now on."
            else:
                detail = (proc.stderr or "").strip() or f"code {proc.returncode}"
                self._notice = f"Couldn't save the game: {detail}"
        self.refresh()

    def _on_play(self, _button) -> None:
        fg_on, fg_mult = self.selected_framegen()
        env = build_launch_env(
            series_x=self.series_x(),
            osd=self._osd_on(),
            res=self.selected_res(),
            upscaler=self.selected_upscaler(),
            quality=self.selected_quality(),
            rt=False,  # the legacy software ray tracer is gone from the window
            hw_rt=self.dxr_toggle.get_active(),
            framegen=fg_on,
            framegen_frames=fg_mult,
            hdr=self.hdr_toggle.get_active(),
            gsync=self.gsync_toggle.get_active(),
            scoped_barriers=self.barriers_toggle.get_active(),
            vram_saver=self.vram_saver_toggle.get_active(),
            overlay=self.panel_toggle.get_active(),
            sharpness=self.sharpness_dropdown.get_selected() * 0.2,
            card_mb=self._card_mb,
            ram_mb=self._ram_mb if self._ram_mb is not None else read_ram_mb(),
            monitor=(self.monitor_names[self.monitor_dropdown.get_selected()]
                     if self.monitor_dropdown.get_selected() else None),
            high_textures=self.high_textures_toggle.get_active(),
        )
        env.update(display_env(self.selected_display()))
        self._launch_log_offset = log_size(state_dir() / "play.log")
        self._launch_pending = True
        self.launch_revealer.set_reveal_child(True)
        self.launch_bar.pulse()
        self._launch_ts = time.time()
        self._skipped_shaders = False
        self._user_stopped = False
        self._exit_report = None
        self._log_offset = log_size(gui_log_path())
        self._watched_child = None
        try:
            self._watched_child = self.runner.spawn_play(env=env)
            if self.fullscreen():
                self.runner.spawn_fullscreen(env=env)
        except (PermissionError, ValueError, OSError) as exc:
            self._exit_report = ExitReport("error", "The game didn't start", str(exc))
        self._notify()

    def _on_stop(self, _button) -> None:
        warm = self.runner.children.get("warm")
        if warm is not None and warm.poll() is None:
            self.runner.stop_warm()
        elif self.shader_status.active and self.shader_status.can_skip_to_game:
            self._skipped_shaders = True
            self.runner.stop_play()
        else:
            self._user_stopped = True
            self.runner.stop_play()
        self._notify()

    def _on_setup(self, _button) -> None:
        try:
            self.runner.run("setup-terminal")
        except (PermissionError, ValueError) as exc:
            self._notice = str(exc)
        self._notify()
