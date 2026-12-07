"""Play page: the launch as one sentence, then one action.

Layout (docs/reviews/2026-12-05-gui-redesign.md): the game, a three-line
sentence whose underlined words are the choices, the Play / Stop slot with its
status, and everything else under "More options".
"""
from __future__ import annotations

import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .. import config_table, discord_rpc, quality as q
from ..commands import CommandRunner
from ..first_run import parse_commits_behind, update_sentence
from ..play_state import (
    DEFAULT_RES,
    DISPLAY_CHOICES,
    display_env,
    DEFAULT_UPSCALER,
    RES_PRESETS,
    BenchmarkSummary,
    ExitReport,
    GameSelection,
    ShaderLoadStatus,
    build_launch_env,
    compute_launch_state,
    describe_exit,
    detect_gpu_vendor,
    detect_profile,
    gui_log_path,
    last_launcher_message,
    log_size,
    read_play_alert,
    mangohud_available,
    preset_console,
    preset_measured_label,
    read_game_selection,
    read_latest_benchmark,
    read_log_since,
    read_preset_results,
    read_shader_load_status,
    saved_profile_note,
    upscaler_choices,
)

_STATUS_CLASSES = ("state-ready", "state-running", "state-warming", "state-held",
                   "state-missing-game", "state-blocked")
_VERDICT_WORDS = {"PASS": "Passed", "FAIL": "Failed", "UNREADABLE": "Unreadable"}


def _label(text: str = "", *classes: str, wrap: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0.0)
    for cls in classes:
        label.add_css_class(cls)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return label


def _word_dropdown(items: list[str], tooltip: str) -> Gtk.DropDown:
    """A choice that reads as an underlined word inside the sentence."""
    dd = Gtk.DropDown.new_from_strings(items)
    dd.add_css_class("pluto-word")
    dd.set_halign(Gtk.Align.START)
    dd.set_tooltip_text(tooltip)
    return dd


class PlayPage(Gtk.Box):
    def __init__(self, runner: CommandRunner,
                 on_state_changed: Callable[[], None] | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("pluto-play")
        self.set_valign(Gtk.Align.START)
        self.runner = runner
        self._on_state_changed = on_state_changed
        self._notice = ""
        self._last_game = GameSelection(path="", source="unset", exists=False)
        self._has_mangohud = mangohud_available()
        self._launch_ts = 0.0
        self._skipped_shaders = False
        self._watched_child = None
        self._user_stopped = False
        self._log_offset = 0
        self._exit_report: ExitReport | None = None
        self.shader_status = ShaderLoadStatus()
        self._gpu_vendor = detect_gpu_vendor()
        self._upscalers = upscaler_choices(self._gpu_vendor)
        # The quality choice (gui/quality.py). Card memory and each tier's
        # values come from scripts/presets.sh on a worker thread; until they
        # arrive, picking a tier fills nothing in.
        self._card_mb: int | None = None
        self._auto_tier: str | None = None
        self._tiers: dict[str, q.TierValues] = {}
        self._needs: dict[str, int] = {}
        self._syncing = False
        self._choice_error = ""
        self._discord_synced = False
        self._discord_syncing = False
        # One text axis: the sentence's lead words hang in the left margin and
        # every other block starts where the chosen words start.
        self._lead = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        self.append(self._build_game())
        self.append(self._build_sentence())
        self.append(self._build_action())
        self.append(self._build_more())
        self._install_keyboard_shortcuts()
        self._restore_choices()
        threading.Thread(target=self._quality_worker, daemon=True).start()
        self.refresh()

    def _hang(self, child: Gtk.Widget) -> Gtk.Box:
        """A block whose content starts on the text axis."""
        block = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        block.add_css_class("pluto-block")
        gutter = Gtk.Box()
        self._lead.add_widget(gutter)
        block.append(gutter)
        child.set_hexpand(True)
        block.append(child)
        return block

    # ------------------------------------------------------------------
    # Game
    # ------------------------------------------------------------------
    def _build_game(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.set_valign(Gtk.Align.CENTER)
        self.game_title = _label("", "pluto-game-name", wrap=True)
        self.game_where = _label("", "pluto-meta")
        self.game_where.set_ellipsize(Pango.EllipsizeMode.START)
        text.append(self.game_title)
        text.append(self.game_where)
        row.append(text)

        self.choose = Gtk.Button.new_with_mnemonic("_Change…")
        self.choose.add_css_class("pluto-btn-quiet")
        self.choose.set_valign(Gtk.Align.CENTER)
        self.choose.connect("clicked", self._on_choose_game)
        row.append(self.choose)
        box.append(row)

        self.game_feedback = _label("", "pluto-meta", wrap=True)
        self.game_feedback.set_visible(False)
        box.append(self.game_feedback)
        return self._hang(box)

    # ------------------------------------------------------------------
    # The sentence: picture, upscaler, window
    # ------------------------------------------------------------------
    def _build_sentence(self) -> Gtk.Widget:
        grid = Gtk.Grid(column_spacing=16, row_spacing=8)
        grid.add_css_class("pluto-block")
        grid.add_css_class("pluto-sentence")

        self.quality_dropdown = _word_dropdown(
            [label for _, label in q.QUALITY_CHOICES],
            "How much detail and card memory the game uses; Auto picks it from "
            "this PC's video memory")
        quality_words = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        quality_words.append(self.quality_dropdown)
        quality_tail = Gtk.Label(label="quality", xalign=0.0)
        quality_tail.add_css_class("pluto-lead")
        quality_words.append(quality_tail)
        self.quality_note = _label("", "pluto-meta", wrap=True)

        # One control for console and resolution: each picture names its console.
        self.res_dropdown = _word_dropdown(
            [r[1] for r in RES_PRESETS],
            "The size of the picture, and how much detail the game draws")
        self.upscaler_dropdown = _word_dropdown(
            [u[1] for u in self._upscalers],
            "What sharpens the picture up to that size (DLSS is listed on NVIDIA cards only)")
        self.display_dropdown = _word_dropdown(
            [d[1] for d in DISPLAY_CHOICES], "A window, borderless (keeps the picture's aspect), or fullscreen")

        lead_label = Gtk.Label(label="Play at", xalign=1.0)
        lead_label.add_css_class("pluto-lead")
        lead_label.set_valign(Gtk.Align.BASELINE_CENTER)
        self._lead.add_widget(lead_label)
        quality_words.set_valign(Gtk.Align.BASELINE_CENTER)
        grid.attach(lead_label, 0, 0, 1, 1)
        grid.attach(quality_words, 1, 0, 1, 1)
        grid.attach(self.quality_note, 1, 1, 1, 1)

        for row, (lead, control) in enumerate((
                ("Show it at", self.res_dropdown),
                ("upscaled by", self.upscaler_dropdown),
                ("in", self.display_dropdown)), start=2):
            lead_label = Gtk.Label(label=lead, xalign=1.0)
            lead_label.add_css_class("pluto-lead")
            lead_label.set_valign(Gtk.Align.BASELINE_CENTER)
            self._lead.add_widget(lead_label)
            control.set_valign(Gtk.Align.BASELINE_CENTER)
            grid.attach(lead_label, 0, row, 1, 1)
            grid.attach(control, 1, row, 1, 1)

        # Ray tracing is the title's own: opt-in, unverified (structure pages
        # open), never part of a scored row; run.sh refuses it under 10 GB.
        self.rt_check = Gtk.CheckButton(label="Ray tracing (experimental)")
        self.rt_check.set_tooltip_text(
            "The title's own ray-traced light and reflections. Needs a 10 GB or "
            "larger NVIDIA card; not verified yet, and slower")
        self.rt_check.add_css_class("pluto-option-title")
        rt_lead = Gtk.Label(label="and", xalign=1.0)
        rt_lead.add_css_class("pluto-lead")
        rt_lead.set_valign(Gtk.Align.BASELINE_CENTER)
        self._lead.add_widget(rt_lead)
        grid.attach(rt_lead, 0, 5, 1, 1)
        grid.attach(self.rt_check, 1, 5, 1, 1)

        # Discord Rich Presence is optional and off by default. The id is the
        # Discord application's public id (not a token); the presence talks
        # only to the local Discord client's socket, nothing over the network.
        self.discord_check = Gtk.CheckButton(label="Show in Discord")
        self.discord_check.set_tooltip_text(
            "Shows 'Pluto Launcher' in your Discord profile, with 'In the "
            "launcher' or 'Playing the game'. Off by default; needs the Discord "
            "application ID below and the Discord app running. Nothing leaves this PC.")
        self.discord_check.add_css_class("pluto-option-title")
        discord_lead = Gtk.Label(label="and", xalign=1.0)
        discord_lead.add_css_class("pluto-lead")
        discord_lead.set_valign(Gtk.Align.BASELINE_CENTER)
        self._lead.add_widget(discord_lead)
        grid.attach(discord_lead, 0, 8, 1, 1)
        grid.attach(self.discord_check, 1, 8, 1, 1)

        id_lead = Gtk.Label(label="app ID", xalign=1.0)
        id_lead.add_css_class("pluto-lead")
        id_lead.set_valign(Gtk.Align.BASELINE_CENTER)
        self._lead.add_widget(id_lead)
        self.discord_id = Gtk.Entry()
        self.discord_id.set_placeholder_text("Discord application ID")
        self.discord_id.set_width_chars(20)
        self.discord_note = _label("", "pluto-meta", wrap=True)
        id_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        id_box.append(self.discord_id)
        id_box.append(self.discord_note)
        grid.attach(id_lead, 0, 9, 1, 1)
        grid.attach(id_box, 1, 9, 1, 1)
        self.discord_check.connect("toggled", self._on_discord_toggled)
        self.discord_id.connect("activate", self._on_discord_id_activate)

        # The measured contract: a number only from its own run, else "not measured yet".
        self.preset_measured = _label("", "pluto-meta", wrap=True)
        self.preset_measured.set_margin_top(4)
        grid.attach(self.preset_measured, 1, 6, 1, 1)
        self.saved_note = _label("", "pluto-meta", wrap=True)
        self.saved_note.set_visible(False)
        grid.attach(self.saved_note, 1, 7, 1, 1)

        self.quality_dropdown.connect("notify::selected", self._on_quality_changed)
        self.res_dropdown.connect("notify::selected", self._on_picture_changed)
        self.upscaler_dropdown.connect("notify::selected", self._on_picture_changed)
        self.display_dropdown.connect("notify::selected", self._on_option_changed)
        return grid

    # ------------------------------------------------------------------
    # The action: Play or Stop, its status, shader progress, how it ended
    # ------------------------------------------------------------------
    def _build_action(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        self.play = Gtk.Button.new_with_mnemonic("_Play")
        self.play.add_css_class("pluto-btn-primary")
        self.play.connect("clicked", self._on_play)
        self.stop = Gtk.Button.new_with_mnemonic("_Stop game")
        self.stop.add_css_class("pluto-btn-stop")
        self.stop.connect("clicked", self._on_stop)
        self.stop.set_visible(False)
        slot = Gtk.Box()
        slot.set_halign(Gtk.Align.START)
        slot.append(self.play)
        slot.append(self.stop)
        box.append(slot)

        # Under the slot, so it never squeezes beside it; hidden when simply ready.
        self._status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._status_box.add_css_class("pluto-status")
        self.status_title = _label("", "pluto-status-title", wrap=True)
        self.status = _label("", "pluto-meta", wrap=True)
        self._status_box.append(self.status_title)
        self._status_box.append(self.status)
        box.append(self._status_box)

        # Shader progress (warm, or the opt-in preload before the game).
        self.shader_revealer = Gtk.Revealer()
        self.shader_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.shader_revealer.set_transition_duration(140)
        shader = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.shader_bar = Gtk.ProgressBar()
        self.shader_bar.add_css_class("pluto-progress")
        self.shader_bar.set_pulse_step(0.18)
        shader.append(self.shader_bar)
        self._shader_note = _label("", "pluto-meta", wrap=True)
        self._shader_note.set_visible(False)
        shader.append(self._shader_note)
        self.shader_revealer.set_child(shader)
        box.append(self.shader_revealer)

        # How the last launch ended, when it did not end well.
        self.exit_revealer = Gtk.Revealer()
        self.exit_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.exit_revealer.set_transition_duration(140)
        exit_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        exit_box.add_css_class("pluto-exit")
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
        box.append(self.exit_revealer)
        return self._hang(box)

    # ------------------------------------------------------------------
    # More options: overlay, last test run, setup, what is not available
    # ------------------------------------------------------------------
    def _build_more(self) -> Gtk.Widget:
        self.advanced = Gtk.Expander(label="More options")
        self.advanced.add_css_class("pluto-more")
        self.advanced.connect("notify::expanded", self._on_more_toggled)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        body.add_css_class("pluto-more-body")

        self.hud_switch = Gtk.Switch()
        self.hud_switch.set_valign(Gtk.Align.CENTER)
        self.hud_switch.connect("notify::active", self._on_option_changed)
        hud_sub = ("Shows the frame rate in the game; Right Shift + F12 hides it. "
                   "Leave it off for normal play: every early crash we recorded had it on."
                   if self._has_mangohud else
                   "Needs MangoHud. Install the mangohud package to use it.")
        body.append(self._option_row("Frame-rate counter", hud_sub, self.hud_switch))

        updates = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        updates.add_css_class("pluto-option")
        update_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        update_text.set_hexpand(True)
        update_text.append(_label("Updates", "pluto-option-title"))
        self._update_sub = _label(
            "Looks at this project's own repository and counts the new changes. "
            "Your copy is never changed unless you update it yourself.",
            "pluto-meta", wrap=True)
        update_text.append(self._update_sub)
        updates.append(update_text)
        self.update_btn = Gtk.Button.new_with_mnemonic("_Check for updates")
        self.update_btn.add_css_class("pluto-btn-quiet")
        self.update_btn.set_valign(Gtk.Align.CENTER)
        self.update_btn.connect("clicked", self._on_check_updates)
        updates.append(self.update_btn)
        body.append(updates)

        self.setup = Gtk.Button.new_with_mnemonic("Run _setup")
        self.setup.add_css_class("pluto-btn-quiet")
        self.setup.set_valign(Gtk.Align.CENTER)
        self.setup.connect("clicked", self._on_setup)
        body.append(self._option_row(
            "Setup", "Finds the game and checks what Pluto needs to run it.", self.setup))

        bench = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bench.add_css_class("pluto-option")
        bench.append(_label("Last test run", "pluto-option-title"))
        bench.append(self._build_benchmark_strip())
        body.append(bench)

        unavailable = _label("Ray tracing and frame generation aren't available yet.",
                             "pluto-meta", wrap=True)
        unavailable.add_css_class("pluto-option")
        body.append(unavailable)

        self.advanced.set_child(body)
        more = self._hang(self.advanced)
        more.add_css_class("pluto-more-block")
        return more

    def _option_row(self, title: str, sub: str, control: Gtk.Widget) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24)
        row.add_css_class("pluto-option")
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.append(_label(title, "pluto-option-title"))
        text.append(_label(sub, "pluto-meta", wrap=True))
        row.append(text)
        row.append(control)
        return row

    def _build_benchmark_strip(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        # Wraps to two lines on a narrow window instead of widening the page.
        cells = Adw.WrapBox(child_spacing=32, line_spacing=12)
        self._bench_cells = {}
        for key, title in (("fps", "Typical FPS"), ("ms", "Frame time"),
                           ("vram", "Graphics memory"), ("verdict", "Result")):
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            value = _label("—", "pluto-number")
            sub = _label("", "pluto-meta")
            cell.append(_label(title, "pluto-meta"))
            cell.append(value)
            cell.append(sub)
            cells.append(cell)
            self._bench_cells[key] = (value, sub)
        box.append(cells)
        self._bench_footer = _label("", "pluto-meta")
        self._bench_footer.set_ellipsize(Pango.EllipsizeMode.END)
        box.append(self._bench_footer)
        return box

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

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def selected_res(self) -> str:
        i = self.res_dropdown.get_selected()
        return RES_PRESETS[i][0] if 0 <= i < len(RES_PRESETS) else DEFAULT_RES

    def selected_upscaler(self) -> str:
        i = self.upscaler_dropdown.get_selected()
        return self._upscalers[i][0] if 0 <= i < len(self._upscalers) else DEFAULT_UPSCALER

    def series_x(self) -> bool:
        """The console follows the picture choice: one control, one fact."""
        return preset_console(self.selected_res()) == "series-x"

    def selected_quality(self) -> str:
        i = self.quality_dropdown.get_selected()
        return q.QUALITY_CHOICES[i][0] if 0 <= i < len(q.QUALITY_CHOICES) else "auto"

    def fullscreen(self) -> bool:
        return DISPLAY_CHOICES[self.display_dropdown.get_selected()][0] == "fullscreen"

    def borderless(self) -> bool:
        return DISPLAY_CHOICES[self.display_dropdown.get_selected()][0] == "borderless"

    def _hud_on(self) -> bool:
        return self._has_mangohud and self.hud_switch.get_active()

    def _update_game(self, game: GameSelection) -> None:
        self._last_game = game
        self.game_title.remove_css_class("is-missing")
        if not game.path:
            self.game_title.set_label("No game chosen yet")
            self.game_where.set_label("Pick the game's .exe file to start.")
            self.game_where.set_tooltip_text(None)
            self.choose.set_label("_Choose game…")
        elif game.exists:
            # Break points after "_" so a long file name wraps between words.
            self.game_title.set_label(game.display_name.replace("_", "_\u200b"))
            where = game.short_folder
            if game.source == "env":
                where = f"{where} · set by the GAME variable" if where else "set by the GAME variable"
            self.game_where.set_label(where)
            self.game_where.set_tooltip_text(game.path)
            self.choose.set_label("_Change…")
        else:
            self.game_title.set_label("Can't find the game")
            self.game_title.add_css_class("is-missing")
            self.game_where.set_label(f"It was {game.display_name} in {game.short_folder}")
            self.game_where.set_tooltip_text(game.path)
            self.choose.set_label("_Find it…")
        self.game_feedback.set_label(self._notice)
        self.game_feedback.set_visible(bool(self._notice))

    def _update_sentence(self, enabled: bool) -> None:
        for dd in (self.quality_dropdown, self.res_dropdown, self.upscaler_dropdown,
                   self.display_dropdown):
            dd.set_sensitive(enabled)
        self._update_quality_note()
        results = read_preset_results(self.runner.repo / "bench" / "presets-measured.json")
        measured = preset_measured_label(self.selected_res(), self.selected_upscaler(), results)
        self.preset_measured.set_label(f"On this PC: {measured}.")
        note = saved_profile_note(detect_profile()) if self.selected_res() == DEFAULT_RES else ""
        self.saved_note.set_label(note)
        self.saved_note.set_visible(bool(note))
        self.hud_switch.set_sensitive(self._has_mangohud and enabled)
        if not self._has_mangohud:
            self.hud_switch.set_active(False)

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

    def _update_benchmark(self, summary: BenchmarkSummary | None) -> None:
        cells = self._bench_cells
        if summary is None:
            for value, sub in cells.values():
                value.set_label("—")
                sub.set_label("")
            self._bench_footer.set_label("No test run recorded on this PC yet.")
            return
        for key, (val, sub) in (("fps", (summary.fps_text, summary.fps_sub)),
                                ("ms", (summary.ms_text, summary.ms_sub)),
                                ("vram", (summary.vram_text, summary.vram_sub))):
            cells[key][0].set_label(val)
            cells[key][1].set_label("" if sub == "not recorded" else sub)
        verdict = cells["verdict"][0]
        for cls in ("is-pass", "is-fail"):
            verdict.remove_css_class(cls)
        verdict.set_label(_VERDICT_WORDS.get(summary.verdict, "—"))
        if summary.verdict in ("PASS", "FAIL"):
            verdict.add_css_class("is-pass" if summary.verdict == "PASS" else "is-fail")
        cells["verdict"][1].set_label("")
        self._bench_footer.set_label(summary.meta_footer)
        self._bench_footer.set_tooltip_text(summary.meta_footer)

    def _check_exit(self) -> None:
        """Turn a finished launch into a plain sentence on the page."""
        child = self._watched_child
        if child is None or child.poll() is None:
            return
        self._watched_child = None
        message = last_launcher_message(read_log_since(gui_log_path(), self._log_offset))
        self._exit_report = describe_exit(
            child.returncode, self._user_stopped,
            ran_seconds=time.time() - self._launch_ts, message=message)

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

    def _discord_values(self) -> tuple[bool, str]:
        saved = config_table.read_saved(self.runner.repo)
        env = config_table.env_overrides()
        on = env.get("PLUTO_DISCORD_RPC", saved.get("PLUTO_DISCORD_RPC", "0")).strip() == "1"
        client_id = env.get("PLUTO_DISCORD_CLIENT_ID", saved.get("PLUTO_DISCORD_CLIENT_ID", "")).strip()
        return on, client_id

    def _sync_discord(self) -> None:
        """Show the saved setting once; refresh() must not fight the keyboard."""
        on, client_id = self._discord_values()
        env = config_table.env_overrides()
        self._discord_syncing = True
        self.discord_id.set_text(client_id)
        self.discord_id.set_sensitive("PLUTO_DISCORD_CLIENT_ID" not in env)
        self.discord_check.set_active(on)
        self.discord_check.set_sensitive(
            "PLUTO_DISCORD_RPC" not in env and discord_rpc.valid_client_id(client_id))
        self._discord_syncing = False
        if on and not discord_rpc.valid_client_id(client_id):
            self.discord_note.set_label("Set the Discord application ID first (17-20 digits).")
        elif on:
            self.discord_note.set_label("Shown in Discord.")
        else:
            self.discord_note.set_label("")

    def _on_discord_toggled(self, button: Gtk.CheckButton) -> None:
        if self._discord_syncing:
            return
        on = button.get_active()
        client_id = self.discord_id.get_text().strip()
        if on and not discord_rpc.valid_client_id(client_id):
            self._discord_syncing = True
            button.set_active(False)
            self._discord_syncing = False
            self.discord_note.set_label("Enter the Discord application ID first (17-20 digits).")
            return
        self._save_discord("PLUTO_DISCORD_RPC", "1" if on else "0")
        if client_id:
            self._save_discord("PLUTO_DISCORD_CLIENT_ID", client_id)
        app = self.get_root().get_application() if self.get_root() is not None else None
        if hasattr(app, "apply_discord"):
            app.apply_discord()
        self.discord_note.set_label("Shown in Discord." if on else "")

    def _on_discord_id_activate(self, entry: Gtk.Entry) -> None:
        client_id = entry.get_text().strip()
        valid = discord_rpc.valid_client_id(client_id)
        frozen = "PLUTO_DISCORD_CLIENT_ID" in config_table.env_overrides()
        self.discord_check.set_sensitive(valid and not frozen)
        if valid:
            self._save_discord("PLUTO_DISCORD_CLIENT_ID", client_id)
            self.discord_note.set_label("Press Show in Discord to appear.")
        else:
            self.discord_note.set_label("A Discord application ID is 17-20 digits.")

    def _save_discord(self, key: str, value: str) -> None:
        try:
            argv = config_table.save_argv(key, value)
        except ValueError as exc:
            self.discord_note.set_label(f"Not saved: {exc}")
            return
        subprocess.run(argv, cwd=self.runner.repo, shell=False, check=False)

    def refresh(self) -> None:
        if not self._discord_synced:
            self._discord_synced = True
            self._sync_discord()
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
            warm_pid=warm_pid, fullscreen=self.fullscreen(), hud=self._hud_on(),
            shader_load=self.shader_status)
        self._update_game(game)
        self._update_sentence(view.options_enabled)
        self._update_shader(self.shader_status)
        self._update_exit()
        if self.advanced.get_expanded():
            self._update_saves()
            self._update_benchmark(read_latest_benchmark(self.runner.repo))

        for cls in _STATUS_CLASSES:
            self._status_box.remove_css_class(cls)
        self._status_box.add_css_class(f"state-{view.state_code}")
        self._status_box.set_visible(view.state_code != "ready")
        alert = read_play_alert() if play_pid is not None else ""
        self.status_title.set_label("Attention" if alert else view.status_title)
        self.status.set_label(alert or view.status_detail)
        self.status.set_visible(bool(alert or view.status_detail))

        # One slot: Play, or the Stop button that says what it stops.
        self.stop.set_visible(view.stop_enabled)
        self.play.set_visible(not view.stop_enabled)
        self.play.set_sensitive(view.play_enabled)
        self.stop.set_label(view.stop_label)
        self.setup.set_sensitive(view.setup_enabled)
        self.choose.set_sensitive(view.choose_enabled)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def start(self) -> bool:
        """Start the game if the gate and game path allow it; same path as Play."""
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

    def _on_option_changed(self, *_args) -> None:
        self.refresh()

    # ------------------------------------------------------------------
    # Quality: a tier fills the picture words; changing them makes it Custom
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
        self._update_quality_note()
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

    def _on_more_toggled(self, expander: Gtk.Expander, _pspec) -> None:
        if expander.get_expanded():
            self._update_benchmark(read_latest_benchmark(self.runner.repo))

    # ------------------------------------------------------------------
    # Update check (look only: never pulls, merges or installs)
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
        root = self.get_root()
        app = root.get_application() if isinstance(root, Gtk.Window) else None
        header = getattr(app, "header", None)
        if header is not None:
            header.tab_logs.set_active(True)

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
        env = build_launch_env(series_x=self.series_x(), hud=self._hud_on(),
                               res=self.selected_res(), upscaler=self.selected_upscaler(),
                               quality=self.selected_quality(),
                               rt=self.rt_check.get_active())
        # The runtime's own display mode (lifecycle.rs): borderless keeps the
        # picture's aspect at its own size, which is what a 21:9, 16:10 or 4:3
        # panel needs; "window" overrides an inherited value. Fullscreen stays
        # the fullscreen promotion scripts/fullscreen.sh does.
        env.update(display_env(DISPLAY_CHOICES[self.display_dropdown.get_selected()][0]))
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
            warm.send_signal(signal.SIGINT)  # never SIGKILL a warm: cache writes
        elif self.shader_status.active and self.shader_status.can_skip_to_game:
            # SIGINT during play.sh's shader preload skips the rest and the
            # game starts as usual.
            self._skipped_shaders = True
            self.runner.stop_play()
        else:
            self._user_stopped = True
            self.runner.stop_play()
        self._notify()

    def _on_setup(self, _button) -> None:
        # Interactive: opens allowlisted setup.sh in a real terminal so the
        # player answers the prompts instead of the GUI taking every default.
        try:
            self.runner.run("setup-terminal")
        except (PermissionError, ValueError) as exc:
            self._notice = str(exc)
        self._notify()
