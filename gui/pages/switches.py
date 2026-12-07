"""Switches page: static allowlist, env-wins warning, save through config.sh."""
from __future__ import annotations

from gi.repository import Gtk

from .. import config_table
from ..commands import CommandRunner


class SwitchesPage(Gtk.Box):
    def __init__(self, runner: CommandRunner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.runner = runner
        self.filter = Gtk.Entry()
        self.filter.set_placeholder_text("PLUTO_")
        self.model = Gtk.ListStore(str, str, str, str)
        self.view = Gtk.TreeView(model=self.model)
        for i, title in enumerate(("KEY", "SAVED", "ENV OVERRIDE", "MEANING")):
            self.view.append_column(Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=i))
        self.key = Gtk.Entry()
        self.key.set_placeholder_text("KEY")
        self.value = Gtk.Entry()
        self.value.set_placeholder_text("VALUE")
        self.save = Gtk.Button(label="Save selected")
        self.warning = Gtk.Label(label="A value set in the environment wins over the saved value.", wrap=True)
        self.append(self.filter)
        self.append(self.view)
        box = Gtk.Box(spacing=8)
        box.append(self.key)
        box.append(self.value)
        box.append(self.save)
        self.append(box)
        self.append(self.warning)
        self.save.connect("clicked", self._on_save)
        self.filter.connect("changed", self._on_filter)
        self.refresh()

    def refresh(self) -> None:
        self.model.clear()
        saved, env = config_table.read_saved(self.runner.repo), config_table.env_overrides()
        prefix = self.filter.get_text().strip()
        for key in sorted(config_table.ALLOWLIST):
            if prefix and not key.startswith(prefix):
                continue
            self.model.append([key, saved.get(key, "-"), env.get(key, "-"),
                               "default-OFF switch" if key.startswith("PLUTO_") else "launcher setting"])

    def _on_filter(self, _entry) -> None:
        self.refresh()

    def _on_save(self, _button) -> None:
        ok, why = config_table.validate(self.key.get_text().strip(), self.value.get_text())
        if not ok:
            self.warning.set_label(f"Not saved: {why}")
            return
        argv = config_table.save_argv(self.key.get_text().strip(), self.value.get_text())
        import subprocess
        subprocess.run(argv, cwd=self.runner.repo, shell=False, check=False)
        self.warning.set_label("Saved through scripts/config.sh::save_config.")
        self.refresh()
