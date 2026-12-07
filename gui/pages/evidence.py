"""Evidence page: read-only view of result-*.json + env-*.txt + VRAM CSV."""
from __future__ import annotations

from gi.repository import Gtk

from .. import evidence_reader
from ..commands import CommandRunner


class EvidencePage(Gtk.Box):
    def __init__(self, runner: CommandRunner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.runner = runner
        self.list = Gtk.ComboBoxText()
        self.build = Gtk.Button(label="Build evidence")
        self.info = Gtk.Label(label="", wrap=True, xalign=0)
        self.append(self.list)
        self.append(self.info)
        self.append(self.build)
        self.build.connect("clicked", self._on_build)
        self.list.connect("changed", self._on_select)
        self.refresh()

    def refresh(self) -> None:
        self.list.remove_all()
        results = evidence_reader.list_results(self.runner.repo)
        for p in results:
            self.list.append_text(p.stem.removeprefix("result-"))
        gate = self.runner.refresh_gate()
        self.build.set_sensitive(bool(results) and gate.allows("evidence"))
        self.info.set_label(gate.reason("evidence") or
                            ("Select a run to see its evidence." if results else "No result-*.json in bench/."))
        if results:
            self.list.set_active(0)

    def _on_select(self, _combo) -> None:
        run = self.list.get_active_text()
        if not run:
            return
        ev = evidence_reader.load(self.runner.repo, self.runner.repo / "bench" / f"result-{run}.json")
        self.info.set_label(
            f"Verdict: {ev.verdict} | Profile: {ev.profile}\n"
            f"fps median/p10: {ev.fps} | ms/frame: {ev.ms}\n"
            f"dmon peak: {ev.peak} | no-room: {ev.no_room}% | Xid/NV_ERR: {ev.xid}\n"
            f"Env snapshot: {ev.env_path}\nPer-process VRAM: {ev.vram_csv}")

    def _on_build(self, _button) -> None:
        # scripts/evidence.sh is offline; gate still blocks during no-GPU.
        run = self.list.get_active_text()
        if run and self.runner.gate.allows("evidence"):
            log = self.runner.repo / "bench" / f"bench-{run}.log.txt"
            if log.is_file():
                self.runner.run("evidence", run, str(log), capture=True)
                self.refresh()
