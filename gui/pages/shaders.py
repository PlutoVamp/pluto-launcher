"""Shaders page — play.sh's warm lines, G-K Play-now/Stop-warm rule."""
from __future__ import annotations

import os
import signal
from pathlib import Path

from gi.repository import Gtk

from .. import config_table, warm_parser
from ..commands import CommandRunner


class ShadersPage(Gtk.Box):
    def __init__(self, runner: CommandRunner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.runner = runner
        self.state = warm_parser.WarmState()
        self._updating = False
        self.status = Gtk.Label(label="Shaders stopped: they go on next time", wrap=True)
        self.bar = Gtk.ProgressBar()
        self.notes = Gtk.Label(label="", wrap=True)
        self.preload = Gtk.CheckButton(
            label="Prepare the opening shaders before each Play (PLUTO_PRELOAD=1)")
        self.preload.set_tooltip_text(
            "Off by default: Play starts the game and compiles a pipeline at first "
            "use, which can hitch. On: the opening set is made first with this "
            "progress bar, and Play now skips the rest (it goes on next time).")
        self.play_now = Gtk.Button(label="Play now")
        self.warm_all = Gtk.Button(label="Warm all now")
        self.show_log = Gtk.Button(label="Show warm.log")
        self.cache = Gtk.Label(label="", wrap=True)
        for widget in (self.status, self.bar, self.notes, self.preload):
            self.append(widget)
        buttons = Gtk.Box(spacing=8)
        buttons.append(self.play_now)
        buttons.append(self.warm_all)
        buttons.append(self.show_log)
        self.append(buttons)
        self.append(self.cache)
        self.preload.connect("toggled", self._on_preload_toggled)
        self.play_now.connect("clicked", self._on_play_now)
        self.warm_all.connect("clicked", self._on_warm_all)
        self.show_log.connect("clicked", self._on_show_log)
        self.refresh()

    def refresh(self) -> None:
        gate = self.runner.refresh_gate()
        self.status.set_label(self.state.status)
        self.bar.set_fraction(self.state.percent / 100)
        self.notes.set_label("\n".join(self.state.notes[-6:]))
        running_warm_only = "warm" in self.runner.children and "play" not in self.runner.children
        # G-K: SIGINT to ./play.sh --warm STOPS warming without launching.
        # Only while a warm runs: SIGINT to a running game would end it, and
        # this button is not a Stop-the-game control.
        self.play_now.set_label("Stop warm" if running_warm_only else "Play now")
        self.play_now.set_sensitive(gate.allows("play") and running_warm_only)
        self.warm_all.set_sensitive(gate.allows("warm"))
        self.show_log.set_sensitive(True)
        self._sync_preload()
        self._cache_info()

    def _sync_preload(self) -> None:
        """Show the saved/env PLUTO_PRELOAD without echoing it back as a save."""
        saved = config_table.read_saved(self.runner.repo)
        env = config_table.env_overrides()
        raw = env.get("PLUTO_PRELOAD", saved.get("PLUTO_PRELOAD", "0"))
        self._updating = True
        self.preload.set_active(raw.strip() == "1")
        from_env = "PLUTO_PRELOAD" in env
        self.preload.set_sensitive(not from_env)
        self._updating = False
        base = ("Prepare the opening shaders before each Play (PLUTO_PRELOAD=1)")
        self.preload.set_label(base + (" — set in the environment" if from_env else ""))

    def _on_preload_toggled(self, button) -> None:
        if self._updating:
            return
        value = "1" if button.get_active() else "0"
        saved = config_table.read_saved(self.runner.repo)
        if saved.get("PLUTO_PRELOAD") == value:
            return
        argv = config_table.save_argv("PLUTO_PRELOAD", value)
        import subprocess
        subprocess.run(argv, cwd=self.runner.repo, shell=False, check=False)
        self.notes.set_label(
            "Shaders are prepared before each Play." if value == "1"
            else "Play starts at once; pipelines are made at first use.")

    def feed(self, lines: list[str]) -> None:
        """Feed recorded warm lines (tests use this; no warm is started)."""
        for line in lines:
            self.state.feed(line)
        self.refresh()

    def _cache_info(self) -> None:
        nv = Path(os.environ.get("PLUTO_NV_CACHE") or
                  (Path.home() / ".cache/pluto-launcher/nvidia"))
        self.cache.set_label(f"Cache: {nv} (size from config.sh::nv_cache_mb) — "
                            "rebuild hint from doctor, no state stored here")

    def _on_play_now(self, _button) -> None:
        # Only SIGINT to the GUI-owned child; play.sh's stop_warm handles it.
        if "warm" in self.runner.children and "play" not in self.runner.children:
            child = self.runner.children["warm"]
            if child.poll() is None:
                # play.sh::stop_warm's graceful SIGINT -> SIGTERM -> wineserver -k.
                child.send_signal(signal.SIGINT)
        else:
            self.runner.stop_play()
        self.refresh()

    def _on_warm_all(self, _button) -> None:
        self.runner.spawn_warm()
        self.refresh()

    def _on_show_log(self, _button) -> None:
        state = Path(os.environ.get("PLUTO_STATE_DIR") or (Path.home() / ".local/state/pluto-launcher"))
        try:
            self.notes.set_label("\n".join((state / "warm.log").read_text(errors="replace").splitlines()[-40:]))
        except OSError:
            self.notes.set_label("(no warm.log)")
