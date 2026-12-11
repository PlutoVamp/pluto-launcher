"""Logs page: read-only tail of launcher, shader, and session logs."""
from __future__ import annotations

import os
from pathlib import Path

from gi.repository import Gtk, Pango

from .. import builds
from ..commands import CommandRunner
from ..play_state import state_dir, strip_ansi


class LogsPage(Gtk.Box):
    SOURCES = ("play.log", "play.prev.log", "warm.log", "gui.log")

    def __init__(self, runner: CommandRunner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.set_vexpand(True)
        self.runner = runner
        self._paths: list[Path] = []

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        title = Gtk.Label(label="Logs")
        title.add_css_class("pluto-page-title")
        bar.append(title)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)

        self.chooser = Gtk.DropDown()
        self.chooser.connect("notify::selected", self._show)
        bar.append(self.chooser)

        self.reload_btn = Gtk.Button.new_with_mnemonic("_Refresh")
        self.reload_btn.add_css_class("pluto-btn-quiet")
        self.reload_btn.connect("clicked", lambda _b: self.refresh())
        bar.append(self.reload_btn)
        self.append(bar)

        # Each runtime built on this PC, with its own sessions' numbers.
        self.builds_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.builds_box.add_css_class("pluto-block")
        self.builds_box.add_css_class("pluto-card")
        self.append(self.builds_box)

        self.info = Gtk.Label(label="", xalign=0.0)
        self.info.add_css_class("pluto-meta")
        self.info.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.info.set_selectable(True)
        self.append(self.info)

        frame = Gtk.ScrolledWindow()
        frame.add_css_class("pluto-log-frame")
        frame.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        frame.set_vexpand(True)
        frame.set_min_content_height(420)

        self.view = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.view.add_css_class("pluto-log-view")
        self.view.set_left_margin(12)
        self.view.set_right_margin(12)
        self.view.set_top_margin(10)
        self.view.set_bottom_margin(10)
        frame.set_child(self.view)
        self.append(frame)

        self.refresh()

    def refresh(self) -> None:
        self._update_builds()
        selected_before = self.chooser.get_selected()
        state = Path(
            os.environ.get("PLUTO_STATE_DIR")
            or (Path.home() / ".local/state/pluto-launcher")
        )
        self._paths = [state / name for name in self.SOURCES]
        self._paths += sorted(state.glob("stalls/stall-*.txt"))
        store = Gtk.StringList()
        for p in self._paths:
            # Short names in the list; the full path shows under it.
            label = str(p.relative_to(self.runner.repo) if p.is_relative_to(self.runner.repo)
                        else p.relative_to(state) if p.is_relative_to(state) else p)
            store.append(label)
        self.chooser.set_model(store)
        if self._paths:
            idx = selected_before if selected_before < len(self._paths) else 0
            self.chooser.set_selected(idx)
            self._show()

    def _update_builds(self) -> None:
        """Rebuild the per-build strip from this PC's own session logs."""
        child = self.builds_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.builds_box.remove(child)
            child = following

        title = Gtk.Label(label="Builds on this PC", xalign=0.0)
        title.add_css_class("pluto-option-title")
        self.builds_box.append(title)
        note = Gtk.Label(label="Counted from the sessions this PC keeps (the last two). "
                               "Your sessions, not a benchmark.",
                         xalign=0.0)
        note.add_css_class("pluto-meta")
        note.set_wrap(True)
        self.builds_box.append(note)

        state = state_dir()
        rows = builds.read_build_rows(builds.pluto_cache_dir(), builds.read_sessions(state))
        # A player does not care that pluto-nvidia-cbcensus exists. Keep the two
        # runtimes the launcher ships and anything that has actually run on this
        # PC; count the rest in one line.
        players = ("pluto-nvidia", "pluto-nvidia-rt")
        shown = [r for r in rows if r.sessions or r.build_id in players]
        hidden = len(rows) - len(shown)
        rows = shown
        if not rows:
            empty = Gtk.Label(label="No runtime has been built on this PC yet.",
                              xalign=0.0)
            empty.add_css_class("pluto-meta")
            self.builds_box.append(empty)
            return
        for row in rows:
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            line.add_css_class("pluto-option")
            name = Gtk.Label(label=row.build_id, xalign=0.0)
            name.add_css_class("pluto-option-title")
            name.set_hexpand(True)
            line.append(name)
            detail = row.fps_text
            if row.sessions:
                detail = f"{detail} · {row.sessions_text}"
            if not row.built:
                detail = f"{detail} · build folder no longer on this PC"
            stats = Gtk.Label(label=detail, xalign=1.0)
            stats.add_css_class("pluto-meta")
            stats.set_ellipsize(Pango.EllipsizeMode.END)
            stats.set_tooltip_text(f"{row.build_id}: {detail}")
            line.append(stats)
            self.builds_box.append(line)
        if hidden:
            more = Gtk.Label(label=f"{hidden} other builds are lab variants: no sessions on this PC.",
                             xalign=0.0)
            more.add_css_class("pluto-meta")
            self.builds_box.append(more)

    def _show(self, _chooser=None, _unused=None) -> None:
        index = self.chooser.get_selected()
        if index >= len(self._paths):
            self.view.get_buffer().set_text("(no log)")
            return
        p = self._paths[index]
        try:
            text = "\n".join(strip_ansi(p.read_text(errors="replace")).splitlines()[-500:])
        except OSError:
            text = f"(not readable: {p})"
        self.view.get_buffer().set_text(text)
        home = str(Path.home())
        shown = str(p)
        self.info.set_label("~" + shown[len(home):] if shown.startswith(home + "/") else shown)
        self.info.set_tooltip_text(str(p))
