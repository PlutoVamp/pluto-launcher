"""First-run page: find the copy of the game that already sits on this PC.

One sentence, then the copies found in the player's own folders, the same
requirements check ``./play.sh --doctor`` runs, and one action. Choosing a copy
only writes its path into the launcher config (``scripts/config.sh``'s
``save_config``, what ``setup.sh`` does too): nothing is copied, moved or
uploaded, and the game is always read where it already is.
"""
from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Callable

from gi.repository import Gio, GLib, Gtk, Pango

from ..commands import CommandRunner
from ..first_run import (
    find_game_candidates,
    requirement_lines,
    requirements_sentence,
    search_roots,
    setup_steps,
    summarize_doctor_output,
)
from ..play_state import GameSelection


def _label(text: str = "", *classes: str, wrap: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text, xalign=0.0)
    for cls in classes:
        label.add_css_class(cls)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    return label


def _block(widget: Gtk.Widget) -> Gtk.Widget:
    widget.add_css_class("pluto-block")
    return widget


class WelcomePage(Gtk.Box):
    """Shown while no game copy is configured yet."""

    def __init__(self, runner: CommandRunner,
                 on_game_set: Callable[[], None] | None = None,
                 on_skip: Callable[[], None] | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("pluto-play")
        self.set_valign(Gtk.Align.START)
        self.runner = runner
        self._on_game_set = on_game_set
        self._on_skip = on_skip
        self._candidates: list[Path] = []
        self._radios: list[Gtk.CheckButton] = []
        self._notice = ""
        self._checking = False

        self.append(_block(self._build_intro()))
        self.append(_block(self._build_candidates()))
        self.append(_block(self._build_check()))
        self._load_candidates()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build_intro(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        title = _label("Find your game", "pluto-page-title")
        box.append(title)
        sentence = _label(
            "Pluto runs the copy of the game that is already on this PC. "
            "It is read here, nothing is uploaded anywhere, and no game file is "
            "copied or changed.",
            "pluto-meta", wrap=True)
        box.append(sentence)
        return box

    def _build_candidates(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._candidates_title = _label("Looked in your Downloads, Desktop and Documents",
                                        "pluto-option-title")
        box.append(self._candidates_title)
        self._candidates_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(self._candidates_body)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        row.set_margin_top(4)
        self.use = Gtk.Button.new_with_mnemonic("_Use this copy")
        self.use.add_css_class("pluto-btn-primary")
        self.use.connect("clicked", self._on_use)
        row.append(self.use)
        self.pick = Gtk.Button.new_with_mnemonic("Choose another _folder…")
        self.pick.add_css_class("pluto-btn-quiet")
        self.pick.connect("clicked", self._on_pick_folder)
        row.append(self.pick)
        self.skip = Gtk.Button(label="Open the launcher anyway")
        self.skip.add_css_class("pluto-link")
        self.skip.set_valign(Gtk.Align.CENTER)
        self.skip.connect("clicked", self._on_skip_clicked)
        row.append(self.skip)
        box.append(row)

        self.feedback = _label("", "pluto-meta", wrap=True)
        self.feedback.set_visible(False)
        box.append(self.feedback)
        return box

    def _build_check(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.append(_label("This PC", "pluto-option-title"))
        text.append(_label("Checks your GPU, driver, Proton, and required packages; nothing is started.",
                           "pluto-meta", wrap=True))
        head.append(text)
        self.check_btn = Gtk.Button.new_with_mnemonic("_Check this PC")
        self.check_btn.add_css_class("pluto-btn-quiet")
        self.check_btn.set_valign(Gtk.Align.CENTER)
        self.check_btn.connect("clicked", self._on_check)
        head.append(self.check_btn)
        box.append(head)

        self.check_title = _label("Not checked yet.", "pluto-status-title", wrap=True)
        self.check_detail = _label("", "pluto-meta", wrap=True)
        self.check_detail.set_visible(False)
        box.append(self.check_title)
        box.append(self.check_detail)
        self.steps_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.steps_box.set_visible(False)
        box.append(self.steps_box)
        return box

    # ------------------------------------------------------------------
    # Candidates
    # ------------------------------------------------------------------
    def _load_candidates(self) -> None:
        self._candidates = find_game_candidates(search_roots())
        self._render_candidates()

    def _render_candidates(self) -> None:
        child = self._candidates_body.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._candidates_body.remove(child)
            child = following
        self._radios = []
        if not self._candidates:
            self._candidates_body.append(
                _label("No copy of the game was found there yet. "
                       "Choose the folder it is in, or the folder you unpacked it to.",
                       "pluto-meta", wrap=True))
            self.use.set_sensitive(False)
            return
        first: Gtk.CheckButton | None = None
        for path in self._candidates:
            game = GameSelection(path=str(path), source="config", exists=True)
            radio = Gtk.CheckButton(label=game.short_folder or game.display_name)
            radio.set_tooltip_text(str(path))
            inner = radio.get_child()
            if isinstance(inner, Gtk.Label):
                inner.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                inner.set_max_width_chars(68)
            if first is None:
                first = radio
                radio.set_active(True)
            else:
                radio.set_group(first)
            self._radios.append(radio)
            self._candidates_body.append(radio)
        self._candidates_title.set_label(
            "Found on this PC" if len(self._candidates) == 1 else
            f"Found {len(self._candidates)} copies on this PC")
        self.use.set_sensitive(True)

    def _selected(self) -> Path | None:
        for radio, path in zip(self._radios, self._candidates):
            if radio.get_active():
                return path
        return None

    def _show_notice(self, text: str) -> None:
        self._notice = text
        self.feedback.set_label(text)
        self.feedback.set_visible(bool(text))

    def _accept(self, path: Path) -> None:
        try:
            proc = self.runner.set_game(path)
        except (PermissionError, ValueError) as exc:
            self._show_notice(f"Not saved: {exc}")
            return
        if proc.returncode == 0:
            self._show_notice("")
            if self._on_game_set is not None:
                self._on_game_set()
            return
        detail = (proc.stderr or "").strip() or f"code {proc.returncode}"
        self._show_notice(f"Couldn't save the game: {detail}")

    def _on_use(self, _button) -> None:
        path = self._selected()
        if path is None:
            self._show_notice("Pick one of the copies first, or choose the folder it is in.")
            return
        self._accept(path)

    def _on_pick_folder(self, _button) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose the folder holding the game")
        root = self.get_root()
        dialog.select_folder(root if isinstance(root, Gtk.Window) else None, None,
                             self._on_folder_chosen)

    def _on_folder_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if gfile is None or not gfile.get_path():
            return
        folder = Path(gfile.get_path())
        found = find_game_candidates([folder])
        if not found:
            self._show_notice(
                "No copy of the game was found in that folder. Pick the folder you "
                "unpacked it to, or the one that holds the game's .exe.")
            return
        found_ids = {str(p) for p in found}
        self._candidates = found + [p for p in self._candidates if str(p) not in found_ids]
        self._render_candidates()
        # Select the copy from the folder the player just chose.
        for radio, path in zip(self._radios, self._candidates):
            radio.set_active(str(path) == str(found[0]))
        self._show_notice("")

    def _on_skip_clicked(self, _button) -> None:
        if self._on_skip is not None:
            self._on_skip()

    # ------------------------------------------------------------------
    # Requirements check
    # ------------------------------------------------------------------
    def _on_check(self, _button) -> None:
        if self._checking:
            return
        self._checking = True
        self.check_btn.set_sensitive(False)
        self.check_title.set_label("Checking this PC…")
        self.check_detail.set_visible(False)
        candidate = self._selected()
        threading.Thread(target=self._check_worker, args=(candidate,), daemon=True).start()

    def _check_worker(self, candidate: Path | None) -> None:
        env = {"GAME": str(candidate)} if candidate is not None else None
        text = ""
        failed = False
        try:
            proc = self.runner.run("doctor", env=env, capture=True, timeout=180)
            # The doctor exits 1 when a check fails; that is a result, not an error.
            if proc.returncode not in (0, 1):
                failed = True
            text = proc.stdout or ""
        except (PermissionError, ValueError, OSError, subprocess.SubprocessError):
            failed = True
        GLib.idle_add(self._show_check, text, failed, candidate is None)

    def _show_check(self, text: str, failed: bool, ignore_game: bool) -> bool:
        self._checking = False
        self.check_btn.set_sensitive(True)
        if failed:
            self.check_title.set_label("Couldn't check this PC.")
            self.check_detail.set_label("Run ./play.sh --doctor in a terminal to see why.")
            self.check_detail.set_visible(True)
            self._clear_steps()
            return False
        report = summarize_doctor_output(text, ignore_game=ignore_game,
                                         ignore_shell_only=True)
        if report.checked == 0:
            self.check_title.set_label("Couldn't read the check.")
            self.check_detail.set_label("Run ./play.sh --doctor in a terminal to see it.")
            self.check_detail.set_visible(True)
            self._clear_steps()
            return False
        self.check_title.set_label(requirements_sentence(report))
        self._render_steps(report, game_chosen=not ignore_game)
        detail = requirement_lines(report)
        if detail:
            self.check_detail.set_label("\n".join(detail))
            self.check_detail.set_visible(True)
        else:
            self.check_detail.set_visible(False)
        return False

    def _clear_steps(self) -> None:
        child = self.steps_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.steps_box.remove(child)
            child = following
        self.steps_box.set_visible(False)

    def _render_steps(self, report, game_chosen: bool) -> None:
        self._clear_steps()
        for step in setup_steps(report, game_chosen):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.append(_label("✓" if step.ok else "•", "pluto-status-title"))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            text.set_hexpand(True)
            text.append(_label(step.title, "pluto-option-title"))
            if step.hint:
                text.append(_label(step.hint, "pluto-meta", wrap=True))
            for detail in step.details[:3]:
                text.append(_label(detail, "pluto-meta", wrap=True))
            if step.command and not step.ok:
                command = _label(step.command, "pluto-meta")
                command.set_selectable(True)
                text.append(command)
            row.append(text)
            self.steps_box.append(row)
        self.steps_box.set_visible(True)
