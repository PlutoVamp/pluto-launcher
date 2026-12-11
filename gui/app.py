"""GTK4 / Libadwaita application: Vicki-inspired sidebar + hero stage + settings/logs."""
from __future__ import annotations

import sys
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gio, Gtk  # noqa: E402

from . import branding  # noqa: E402
from .commands import CommandRunner  # noqa: E402
from .pages.logs import LogsPage  # noqa: E402
from .pages.play import PlayPage  # noqa: E402
from .pages.welcome import WelcomePage  # noqa: E402
from .play_state import (  # noqa: E402
    ShaderLoadStatus,
    active_console,
    detect_hardware_summary,
    read_game_selection,
    release_version_label,
)

# 5 s idle/playing cadence (tiny files only while visible, zero CPU thief
# beside a scored run); 1 s cadence only while shaders are actively compiling.
STATE_SECONDS = 5
SHADER_TICK_SECONDS = 1

PLAYER_TABS = ("Play", "Logs")


def _wrap_page(page: Gtk.Widget, width: int) -> Gtk.Widget:
    """One calm column: the page clamped to ``width`` inside a scroller."""
    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.set_vexpand(True)
    scroller.set_hexpand(True)

    clamp = Adw.Clamp()
    clamp.set_maximum_size(width)
    clamp.set_tightening_threshold(width - 160)
    clamp.set_unit(Adw.LengthUnit.PX)
    clamp.set_margin_top(28)
    clamp.set_margin_bottom(36)
    clamp.set_margin_start(24)
    clamp.set_margin_end(24)
    clamp.set_child(page)
    scroller.set_child(clamp)
    return scroller


class PlutoApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="io.github.pluto.launcher.gui",
                         flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.runner = CommandRunner()
        self.start_on_open = False
        self._was_playing = False
        self._sync_source_id: int | None = None
        self._first_run = read_game_selection().source == "unset"
        self.play: PlayPage | None = None
        self.logs: LogsPage | None = None
        self.sidebar: branding.Sidebar | None = None

    def _start_game(self) -> bool:
        """``--play``: the window is already on screen; now start the game."""
        if self.play is not None:
            self.play.start()
        return GLib.SOURCE_REMOVE

    def _schedule_sync(self, win: Gtk.Widget, seconds: int) -> None:
        if self._sync_source_id is not None:
            GLib.source_remove(self._sync_source_id)
        self._sync_source_id = GLib.timeout_add_seconds(seconds, self._on_sync_tick, win)

    def _on_sync_tick(self, win: Gtk.Widget) -> bool:
        self._sync_source_id = None
        self._sync_state(win)
        return GLib.SOURCE_REMOVE

    def _sync_state(self, win: Gtk.Widget) -> None:
        """Keep the top rail, sidebar busy state, and shader badge synchronized."""
        if not win.get_visible():
            self._schedule_sync(win, STATE_SECONDS)
            return
        gate = self.runner.refresh_gate()
        running = self.runner.running_pid("play") is not None
        warming = self.runner.running_pid("warm") is not None
        if self._was_playing and not running:
            win.present()
        self._was_playing = running

        shader = ShaderLoadStatus()
        if self.play is not None:
            self.play.refresh()
            shader = self.play.shader_status

        if self.sidebar is not None:
            self.sidebar.set_busy(running or warming)

        self.header.set_shader_tab_badge(
            shader.active,
            percent=shader.percent,
            indeterminate=shader.indeterminate,
        )

        if shader.active:
            self.header.set_state("idle")
        elif running:
            self.header.set_state("playing")
        elif gate.sentinel:
            self.header.set_state("blocked")
        else:
            self.header.set_state("idle")

        launching = self.play is not None and self.play.launch_pending
        busy = shader.active or launching
        self._schedule_sync(win, SHADER_TICK_SECONDS if busy else STATE_SECONDS)

    def _load_hardware_worker(self) -> None:
        gpu, disp = detect_hardware_summary()
        GLib.idle_add(self._apply_hardware, gpu, disp)

    def _apply_hardware(self, gpu: str, disp: str) -> bool:
        if self.sidebar is not None:
            self.sidebar.set_hardware(gpu, disp)
        return False

    def _on_window_close(self, _win: Gtk.Window) -> bool:
        """Ensure no shader warm process keeps running after the launcher closes."""
        self.runner.cleanup_on_exit()
        return False

    def do_shutdown(self) -> None:
        self.runner.cleanup_on_exit()
        Adw.Application.do_shutdown(self)

    def do_activate(self) -> None:
        if self.get_active_window():
            self.get_active_window().present()
            if self.start_on_open:
                GLib.timeout_add(300, self._start_game)
            return
        branding.install_theme()
        win = Adw.ApplicationWindow(application=self, title="Pluto Launcher")
        win.set_default_size(1140, 740)
        win.set_size_request(980, 640)
        try:
            win.set_icon_name(branding.MARK_NAME)
        except Exception:
            pass

        stack = Gtk.Stack()
        stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        stack.set_transition_duration(120)
        stack.set_vexpand(True)
        stack.set_hexpand(True)
        self.stack = stack

        def _on_tab(name: str) -> None:
            if name == "Play" and self._first_run:
                name = "Welcome"
            stack.set_visible_child_name(name)
            if name == "Logs" and self.logs is not None:
                self.logs.refresh()

        def _navigate(name: str) -> None:
            self.header.select_tab(name)
            _on_tab(name)

        def _show_play() -> None:
            self._first_run = False
            _navigate("Play")
            if self.play is not None:
                self.play.refresh()

        def _on_console_selected(console: str) -> None:
            # The backdrop is the console's own art.
            branding.set_console_art(console)
            if self.play is not None:
                self.play.set_console_profile(console)
            if not self._first_run:
                _navigate("Play")

        def _on_tool_selected(tool: str) -> None:
            if tool == "logs":
                _navigate("Logs")

        self.sidebar = branding.Sidebar(
            on_console_selected=_on_console_selected,
            on_tool_selected=_on_tool_selected,
            version_label=release_version_label(self.runner.repo),
        )
        self.header = branding.Header(on_tab_selected=_on_tab, show_brand=False)

        play = PlayPage(
            self.runner,
            on_state_changed=lambda: self._sync_state(win),
            on_navigate=_navigate,
            on_console_changed=lambda c: self.sidebar.set_console(c) if self.sidebar else None,
        )
        logs = LogsPage(self.runner)
        welcome = WelcomePage(self.runner, on_game_set=_show_play, on_skip=_show_play)
        self.play = play
        self.logs = logs

        # Play is a full-bleed hero stage; Settings and Logs scroll cleanly.
        stack.add_named(_wrap_page(welcome, 680), "Welcome")
        stack.add_named(play, "Play")
        stack.add_named(_wrap_page(play.settings_view, 740), "Settings")
        stack.add_named(_wrap_page(logs, 1040), "Logs")
        stack.set_visible_child_name("Welcome" if self._first_run else "Play")

        # Right side: top nav header floating cleanly over the full-bleed backdrop
        right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right_col.set_hexpand(True)
        right_col.set_vexpand(True)
        right_col.append(self.header.widget)
        right_col.append(stack)

        stage = Gtk.Overlay()
        stage.set_hexpand(True)
        stage.set_vexpand(True)
        # The profile the window opens on decides which art the backdrop draws.
        try:
            branding.set_console_art(active_console())
        except Exception:
            pass
        stage.set_child(branding.orbital_backdrop())
        stage.add_overlay(right_col)

        # Horizontal root split: 248px Vicki-inspired left rail + full-bleed stage
        shell = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        shell.set_hexpand(True)
        shell.set_vexpand(True)
        shell.append(self.sidebar.widget)
        shell.append(stage)

        win.set_content(shell)
        win.connect("close-request", self._on_window_close)
        threading.Thread(target=self._load_hardware_worker, daemon=True).start()
        self._sync_state(win)
        win.present()
        if self.start_on_open:
            GLib.timeout_add(500, self._start_game)


def main(argv: list[str] | None = None) -> int:
    """``--play`` opens the window and then starts the game from it."""
    args = list(sys.argv[1:] if argv is None else argv)
    app = PlutoApp()
    app.start_on_open = "--play" in args
    return app.run([])


if __name__ == "__main__":  # scripts/pluto-gui.sh runs `python3 -m gui.app`
    raise SystemExit(main())
