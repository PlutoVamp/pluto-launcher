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
    load_gui_prefs,
    log_size,
    preset_console,
    preset_measured_label,
    read_game_selection,
    read_log_since,
    read_play_alert,
    read_preset_results,
    game_presented,
    log_size,
    read_shader_load_status,
    state_dir,
    release_version_label,
    save_gui_prefs,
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
        self._auto_tier: str | None = None
        self._tiers: dict[str, q.TierValues] = {}
        self._needs: dict[str, int] = {}
        self._syncing = False
        self._choice_error = ""
        self._restored_quality = "auto"

        # Build the settings view first so all controls exist before hero wiring.
        self.settings_view = self._build_settings()
        self._build_hero()

        self._install_keyboard_shortcuts()
        self._restore_choices()
        self._restore_gui_prefs()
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

        hero_title = _label("PLUTO", "pluto-hero-title")
        top.append(hero_title)

        self._hero_sub = _label("", "pluto-hero-sub", wrap=True)
        self._hero_sub.set_max_width_chars(62)
        top.append(self._hero_sub)

        # Primary action row: luminous chrome PLAY (or STOP) + Settings outline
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

        self.settings_hero_btn = Gtk.Button(label="Settings")
        self.settings_hero_btn.add_css_class("pluto-btn-outline")
        self.settings_hero_btn.set_tooltip_text("Configure graphics, ray tracing, HDR10, and display sync")
        self.settings_hero_btn.connect("clicked", lambda _b: self._go_tab("Settings"))

        actions.append(self.play)
        actions.append(self.stop)
        actions.append(self.settings_hero_btn)
        top.append(actions)

        # Active profile one-line link -> jumps to Settings tab
        self._hero_summary_btn = Gtk.Button()
        self._hero_summary_btn.add_css_class("pluto-hero-link")
        self._hero_summary_btn.set_halign(Gtk.Align.START)
        self._hero_summary_btn.connect("clicked", lambda _b: self._go_tab("Settings"))
        self._hero_summary_lbl = _label("", "pluto-meta")
        self._hero_summary_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._hero_summary_lbl.set_max_width_chars(78)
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
        self._tile_console = self._make_tile("CONSOLE", "Series S", "720→1080p")
        self._tile_upscale = self._make_tile("UPSCALING", "DLSS Quality", "Frame Gen Off")
        self._tile_rt = self._make_tile("RAY TRACING", "RT Off", "Standard Barriers")
        self._tile_display = self._make_tile("DISPLAY", "Windowed", "SDR · Standard")
        for btn, _val, _det in (
            self._tile_console, self._tile_upscale, self._tile_rt, self._tile_display,
        ):
            tiles.append(btn)
        self.append(tiles)

    def _make_tile(self, kicker: str, value: str, detail: str) -> tuple[Gtk.Button, Gtk.Label, Gtk.Label]:
        btn = Gtk.Button()
        btn.add_css_class("pluto-tile")
        btn.connect("clicked", lambda _b: self._go_tab("Settings"))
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
        self.backup_btn = Gtk.Button(label="Backup saves")
        self.backup_btn.add_css_class("pluto-btn-quiet")
        self.backup_btn.connect("clicked", lambda _b: self.backup_saves())
        btns.append(self.choose)
        btns.append(self.backup_btn)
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

        # 3. RAY TRACING & GPU PIPELINE card
        rt_card, rt_body = _card("RAY TRACING & GPU PIPELINE")

        # The switches below are independent and two pull against each other
        # (Headroom keeps VRAM down, High Textures uses more), so a new user
        # cannot tell what to pick. One click sets the tested 12 GB profile;
        # each switch stays editable afterwards.
        self.recommend_button = Gtk.Button(label="Recommended for this GPU")
        self.recommend_button.set_halign(Gtk.Align.START)
        self.recommend_button.set_tooltip_text(
            "DXR off, Scoped Barriers on, 12 GB VRAM Headroom Mode on and High Textures on: the profile measured on a 12 GB NVIDIA card (about 20 fps base, about 40 shown with 2x frame generation). Every switch stays editable."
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

        self.vram_saver_toggle = Gtk.Switch()
        self.vram_saver_toggle.set_valign(Gtk.Align.CENTER)
        self.vram_saver_toggle.connect("notify::active", self._on_pref_changed)
        rt_body.append(self._setting_row(
            "12 GB VRAM Headroom Mode",
            "Keeps 12 GB cards comfortably below the VRAM wall: shared shader tables, active texture-budget recycling, lazy depth twins, wider descriptor pool, and smooth Frame Gen resets.",
            self.vram_saver_toggle,
        ))

        self.high_textures_toggle = Gtk.Switch()
        self.high_textures_toggle.set_valign(Gtk.Align.CENTER)
        self.high_textures_toggle.connect("notify::active", self._on_pref_changed)
        rt_body.append(self._setting_row(
            "High Textures",
            "2K streamed textures instead of the 1024 px cap (sharper cloth), textures spill to memory instead of waiting (less pop-in), and no filled reflections. Uses more VRAM and RAM.",
            self.high_textures_toggle,
        ))

        self.rt_check = Gtk.CheckButton(label="Legacy software ray tracing (experimental)")
        self.rt_check.set_tooltip_text(
            "The title's own software-walked ray tracing. Slower and less complete than Hardware Ray Tracing (DXR)."
        )
        self.rt_check.add_css_class("pluto-meta")
        self.rt_check.set_margin_top(8)
        self.rt_check.connect("toggled", self._on_legacy_rt_toggled)
        rt_body.append(self.rt_check)
        root.append(rt_card)

        # 4. DISPLAY & SYNC card
        disp_card, disp_body = _card("DISPLAY & SYNC")

        self.display_dropdown = _select_dropdown(
            [d[1] for d in DISPLAY_CHOICES],
            "Windowed, borderless (preserves aspect), or fullscreen",
        )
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
    def set_console_profile(self, console: str) -> None:
        """Switch between Xbox Series S (1080p) and Xbox Series X (1440p) from the sidebar."""
        target_res = "1080-1440" if console == "series-x" else DEFAULT_RES
        res_ids = [r[0] for r in RES_PRESETS]
        if target_res not in res_ids:
            return
        idx = res_ids.index(target_res)
        if self.res_dropdown.get_selected() == idx:
            self.refresh()
            return
        self.res_dropdown.set_selected(idx)

    def backup_saves(self) -> None:
        """Run allowlisted save backup on a worker thread and show a brief notice."""
        if self.runner.running_pid("play") is not None:
            self._notice = "Stop the game before backing up saves."
            self.refresh()
            return
        self.backup_btn.set_sensitive(False)
        self._notice = "Backing up live save folder…"
        self.refresh()

        def _worker() -> None:
            try:
                proc = self.runner.run("saves-backup", capture=True, timeout=60)
                if proc.returncode == 0:
                    line = (proc.stdout or "").strip().splitlines()
                    msg = line[-1] if line else "Save backup created."
                else:
                    msg = (proc.stderr or proc.stdout or f"Backup failed (code {proc.returncode})").strip()
            except (PermissionError, ValueError, OSError, subprocess.SubprocessError) as exc:
                msg = f"Save backup failed: {exc}"
            GLib.idle_add(self._on_backup_done, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_backup_done(self, message: str) -> bool:
        self.backup_btn.set_sensitive(True)
        self._notice = message
        self.refresh()
        return False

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
            self.high_textures_toggle,
            self.rt_check, self.hdr_toggle, self.gsync_toggle,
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

        if self.dxr_toggle.get_active():
            rt_short = "Hardware DXR"
        elif self.rt_check.get_active():
            rt_short = "Software RT"
        else:
            rt_short = "RT Off"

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
        self._exit_report = describe_exit(
            child.returncode, self._user_stopped,
            ran_seconds=time.time() - self._launch_ts, message=message)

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
        self.settings_hero_btn.set_visible(not view.stop_enabled)
        self.backup_btn.set_sensitive(view.options_enabled)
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

    def _on_hw_rt_toggled(self, switch: Gtk.Switch, _pspec) -> None:
        if self._syncing:
            return
        if switch.get_active() and self.rt_check.get_active():
            self._with_sync(lambda: self.rt_check.set_active(False))
        self._save_gui_prefs()
        self.refresh()

    def _on_recommend_clicked(self, _button: Gtk.Button) -> None:
        # The tested 12 GB profile: DXR off, scoped barriers on, VRAM headroom
        # on, 2K streamed textures on. Setting them together removes the
        # "Headroom vs High Textures" contradiction for a new user; every
        # switch stays editable afterwards.
        def apply() -> None:
            self.dxr_toggle.set_active(False)
            self.barriers_toggle.set_active(True)
            self.vram_saver_toggle.set_active(True)
            self.high_textures_toggle.set_active(True)

        self._with_sync(apply)
        self._save_gui_prefs()
        self.refresh()

    def _on_legacy_rt_toggled(self, check: Gtk.CheckButton) -> None:
        if self._syncing:
            return
        if check.get_active() and self.dxr_toggle.get_active():
            self._with_sync(lambda: self.dxr_toggle.set_active(False))
        self._save_gui_prefs()
        self.refresh()

    def _on_pref_changed(self, *_args) -> None:
        if not self._syncing:
            self._save_gui_prefs()
        self.refresh()

    def _restore_gui_prefs(self) -> None:
        prefs = load_gui_prefs()
        fg_ids = [f[0] for f in FRAMEGEN_CHOICES]
        disp_ids = [d[0] for d in DISPLAY_CHOICES]

        def restore() -> None:
            self.dxr_toggle.set_active(bool(prefs.get("hw_rt", False)))
            self.barriers_toggle.set_active(bool(prefs.get("scoped_barriers", False)))
            self.vram_saver_toggle.set_active(bool(prefs.get("vram_saver", False)))
            self.high_textures_toggle.set_active(bool(prefs.get("high_textures", False)))
            self.hdr_toggle.set_active(bool(prefs.get("hdr", False)))
            self.gsync_toggle.set_active(bool(prefs.get("gsync", False)))
            self.osd_switch.set_active(bool(prefs.get("osd", False)))
            fg_mode = str(prefs.get("framegen_mode", "off"))
            if fg_mode in fg_ids:
                self.fg_dropdown.set_selected(fg_ids.index(fg_mode))
            disp_mode = str(prefs.get("display_mode", "window"))
            if disp_mode in disp_ids:
                self.display_dropdown.set_selected(disp_ids.index(disp_mode))

        self._with_sync(restore)

    def _save_gui_prefs(self) -> None:
        fg_idx = self.fg_dropdown.get_selected()
        fg_mode = FRAMEGEN_CHOICES[fg_idx][0] if 0 <= fg_idx < len(FRAMEGEN_CHOICES) else "off"
        prefs = {
            "hw_rt": self.dxr_toggle.get_active(),
            "scoped_barriers": self.barriers_toggle.get_active(),
            "vram_saver": self.vram_saver_toggle.get_active(),
            "high_textures": self.high_textures_toggle.get_active(),
            "framegen_mode": fg_mode,
            "hdr": self.hdr_toggle.get_active(),
            "gsync": self.gsync_toggle.get_active(),
            "osd": self.osd_switch.get_active(),
            "display_mode": self.selected_display(),
        }
        try:
            save_gui_prefs(prefs)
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
        self.refresh()
        return False

    def _with_sync(self, fn: Callable[[], object]) -> None:
        self._syncing = True
        try:
            fn()
        finally:
            self._syncing = False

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
            if values.res in res_ids:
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
        self.refresh()

    def _on_picture_changed(self, *_args) -> None:
        if not self._syncing:
            values = self._tiers.get(self._effective_tier() or "")
            after = q.choice_after_change(self.selected_quality(), self.selected_res(),
                                          self.selected_upscaler(), values)
            if after != self.selected_quality():
                self._with_sync(lambda: self.quality_dropdown.set_selected(
                    self._quality_index(after)))
            self._save_choices()
        self.refresh()

    def _restore_choices(self) -> None:
        saved = q.load_choices(q.choices_path())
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
            rt=self.rt_check.get_active(),
            hw_rt=self.dxr_toggle.get_active(),
            framegen=fg_on,
            framegen_frames=fg_mult,
            hdr=self.hdr_toggle.get_active(),
            gsync=self.gsync_toggle.get_active(),
            scoped_barriers=self.barriers_toggle.get_active(),
            vram_saver=self.vram_saver_toggle.get_active(),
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
