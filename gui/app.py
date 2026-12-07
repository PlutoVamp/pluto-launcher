"""GTK4 / Libadwaita application: two tabs, Play and Logs."""
from __future__ import annotations

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gio, Gtk  # noqa: E402

from . import branding, config_table, discord_rpc  # noqa: E402
from .commands import CommandRunner  # noqa: E402
from .pages.logs import LogsPage  # noqa: E402
from .pages.play import PlayPage  # noqa: E402
from .pages.welcome import WelcomePage  # noqa: E402
from .play_state import ShaderLoadStatus, read_game_selection  # noqa: E402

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
    clamp.set_margin_top(40)
    clamp.set_margin_bottom(40)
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
        self.discord: discord_rpc.Presence | None = None
        self._sync_source_id: int | None = None
        # No copy configured yet: the window opens on the first-run page.
        self._first_run = read_game_selection().source == "unset"
        self.play: PlayPage | None = None
        self.logs: LogsPage | None = None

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
        """Keep the top rail state and shader badge synchronized with live state."""
        if not win.get_visible():
            self._schedule_sync(win, STATE_SECONDS)
            return
        gate = self.runner.refresh_gate()
        running = self.runner.running_pid("play") is not None
        if self._was_playing and not running:
            # The game ended: come back to the window instead of staying behind.
            win.present()
        self._was_playing = running
        if self.discord is not None:
            self.discord.set_state(
                discord_rpc.STATE_PLAYING if running else discord_rpc.STATE_LAUNCHER)

        shader = ShaderLoadStatus()
        if self.play is not None:
            self.play.refresh()
            shader = self.play.shader_status

        self.header.set_shader_tab_badge(
            shader.active,
            percent=shader.percent,
            indeterminate=shader.indeterminate,
        )

        # A state word only for what matters off the Play page; shader progress
        # is already on the Play tab's label, so it is not said again here.
        if shader.active:
            self.header.set_state("idle")
        elif running:
            self.header.set_state("playing")
        elif gate.sentinel:
            self.header.set_state("blocked")
        else:
            self.header.set_state("idle")

        self._schedule_sync(win, SHADER_TICK_SECONDS if shader.active else STATE_SECONDS)

    def apply_discord(self) -> None:
        """Start, update or stop Rich Presence from the saved/env setting."""
        saved = config_table.read_saved(self.runner.repo)
        env = config_table.env_overrides()
        enabled = env.get("PLUTO_DISCORD_RPC", saved.get("PLUTO_DISCORD_RPC", "0")).strip() == "1"
        client_id = env.get("PLUTO_DISCORD_CLIENT_ID", saved.get("PLUTO_DISCORD_CLIENT_ID", "")).strip()
        if enabled and discord_rpc.valid_client_id(client_id):
            if self.discord is None:
                self.discord = discord_rpc.Presence(client_id)
                self.discord.start()
            self.discord.set_state(
                discord_rpc.STATE_PLAYING if self._was_playing else discord_rpc.STATE_LAUNCHER)
        elif self.discord is not None:
            self.discord.stop()
            self.discord = None

    def do_shutdown(self) -> None:
        if self.discord is not None:
            self.discord.stop()
            self.discord = None

    def do_activate(self) -> None:
        if self.get_active_window():
            self.get_active_window().present()
            if self.start_on_open:
                GLib.timeout_add(300, self._start_game)
            return
        branding.install_theme()
        win = Adw.ApplicationWindow(application=self, title="Pluto Launcher")
        win.set_default_size(960, 760)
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
            # Before a copy is configured the Play tab shows the first-run page.
            if name == "Play" and self._first_run:
                name = "Welcome"
            stack.set_visible_child_name(name)
            if name == "Logs" and self.logs is not None:
                self.logs.refresh()

        def _show_play() -> None:
            self._first_run = False
            stack.set_visible_child_name("Play")
            if self.play is not None:
                self.play.refresh()

        def _game_set() -> None:
            _show_play()

        self.header = branding.Header(on_tab_selected=_on_tab)

        play = PlayPage(self.runner, on_state_changed=lambda: self._sync_state(win))
        logs = LogsPage(self.runner)
        welcome = WelcomePage(self.runner, on_game_set=_game_set, on_skip=_show_play)
        self.play = play
        self.logs = logs

        # The picture choice is shown once, in the Play page's sentence; the
        # header no longer repeats it (no profile badge to bind).
        stack.add_named(_wrap_page(welcome, 680), "Welcome")
        stack.add_named(_wrap_page(play, 680), "Play")
        stack.add_named(_wrap_page(logs, 1040), "Logs")
        stack.set_visible_child_name("Welcome" if self._first_run else "Play")

        # Layer the static Cairo orbital backdrop behind the content stack.
        stage = Gtk.Overlay()
        stage.set_child(branding.orbital_backdrop())
        stage.add_overlay(stack)
        stage.set_vexpand(True)
        stage.set_hexpand(True)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(self.header.widget)
        toolbar.set_content(stage)

        win.set_content(toolbar)
        self._sync_state(win)
        win.present()
        self.apply_discord()
        if self.start_on_open:
            # Shown first, started second: a launch always goes through the UI.
            GLib.timeout_add(500, self._start_game)


def main(argv: list[str] | None = None) -> int:
    """``--play`` opens the window and then starts the game from it."""
    args = list(sys.argv[1:] if argv is None else argv)
    app = PlutoApp()
    app.start_on_open = "--play" in args
    return app.run([])


if __name__ == "__main__":  # scripts/pluto-gui.sh runs `python3 -m gui.app`
    raise SystemExit(main())
