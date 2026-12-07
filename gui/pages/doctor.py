"""Doctor/status page: parses ./play.sh --doctor, never adds its own checks."""
from __future__ import annotations

from gi.repository import Gtk

from ..commands import CommandRunner


class DoctorPage(Gtk.Box):
    def __init__(self, runner: CommandRunner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.runner = runner
        self.header = Gtk.Label(label="Doctor / status", xalign=0)
        self.refresh_button = Gtk.Button(label="Refresh (./play.sh --doctor)")
        self.sentinel = Gtk.Label(label="", wrap=True)
        self.output = Gtk.Label(label="", wrap=True, selectable=True)
        self.append(self.header)
        self.append(self.refresh_button)
        self.append(self.sentinel)
        self.append(Gtk.Label(label="Doctor output (read-only):", xalign=0))
        self.append(self.output)
        self.refresh_button.connect("clicked", self._on_refresh)
        self.refresh()

    def refresh(self) -> None:
        gate = self.runner.refresh_gate()
        self.sentinel.set_label("REBOOT REQUIRED — reboot and remove bench/REBOOT-REQUIRED"
                                if gate.sentinel else "REBOOT-REQUIRED: absent")

    def _on_refresh(self, _button) -> None:
        proc = self.runner.run("doctor", capture=True)
        self.output.set_label((proc.stdout or "")[-4000:] or "(no doctor output)")
        self.refresh()
