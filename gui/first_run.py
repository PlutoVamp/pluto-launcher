"""First-run helpers, pure Python: find the player's own game copy, read the
doctor's requirements check, read the update count, and list save backups.

Nothing here copies, moves or uploads a game file. The chosen path is only
recorded through ``scripts/config.sh``'s ``save_config`` (the same call
``setup.sh`` makes), and the game itself is always read where it already is.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .play_state import strip_ansi

# The title's executable name, as setup.sh and play.sh already spell it.
GAME_EXE = "game_scarlett_master.exe"
SEARCH_FOLDERS = ("Downloads", "Desktop", "Documents")

# Bounds so a huge home folder cannot freeze the window. A dump is normally
# one or two folders deep; the same name deeper than four is not a dump.
MAX_DEPTH = 4
MAX_CANDIDATES = 20
_MAX_VISITS = 40000
_SKIP_DIRS = frozenset({".git", ".cache", ".local", ".steam", ".wine", "node_modules"})


def search_roots(env: Mapping[str, str] | None = None) -> list[Path]:
    """The player's Downloads, Desktop and Documents that exist, in order."""
    environ = os.environ if env is None else env
    home = Path(environ.get("HOME", "").strip() or Path.home())
    roots: list[Path] = []
    for name in SEARCH_FOLDERS:
        root = home / name
        if root.is_dir() and root not in roots:
            roots.append(root)
    return roots


def find_game_candidates(
    roots: Iterable[Path | str],
    max_depth: int = MAX_DEPTH,
    limit: int = MAX_CANDIDATES,
) -> list[Path]:
    """Every copy of the title's .exe under ``roots``, shallowest first.

    Hidden folders and tool folders (.git, node_modules, ...) are skipped, as
    are symlinked folders (a dump's tree is not followed twice). Only paths are
    returned; no file is opened.
    """
    want = GAME_EXE.lower()
    found: list[Path] = []
    seen: set[str] = set()
    visits = 0
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        base_depth = len(root.parts)
        stack = [root]
        while stack and len(found) < limit and visits < _MAX_VISITS:
            folder = stack.pop()
            visits += 1
            try:
                with os.scandir(folder) as listing:
                    entries = sorted(listing, key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if len(Path(entry.path).parts) - base_depth < max_depth:
                            if not entry.name.startswith(".") and entry.name.lower() not in _SKIP_DIRS:
                                stack.append(Path(entry.path))
                        continue
                    if entry.name.lower() == want and entry.is_file():
                        path = Path(entry.path)
                        key = str(path)
                        if key not in seen:
                            seen.add(key)
                            found.append(path)
                except OSError:
                    continue
    return sorted(found, key=lambda p: (len(p.parts), str(p)))[:limit]


# ---- The doctor's requirements check ---------------------------------------

_REQUIREMENT_LINE = re.compile(r"^\s*(OK|WARN|FAIL)\s{2,}(.*\S)\s*$", re.MULTILINE)


@dataclass(frozen=True)
class RequirementsReport:
    """What ``./play.sh --doctor`` said, split into missing and advisory."""

    fails: tuple[str, ...] = ()
    warns: tuple[str, ...] = ()
    checked: int = 0

    @property
    def ok(self) -> bool:
        return not self.fails


def summarize_doctor_output(text: str, ignore_game: bool = False,
                            ignore_shell_only: bool = False) -> RequirementsReport:
    """Read the doctor's own OK/WARN/FAIL lines; no threshold is repeated here.

    ``ignore_game`` drops the "GAME ..." line, for the first-run screen before
    a copy has been chosen (the doctor is told the candidate when there is one).
    ``ignore_shell_only`` drops the doctor's own "here lacks ..." notes: it says
    these describe the shell that ran it, and run.sh sets them at launch, so
    they are not a requirement of the PC.
    """
    fails: list[str] = []
    warns: list[str] = []
    checked = 0
    for status, message in _REQUIREMENT_LINE.findall(strip_ansi(text or "")):
        if ignore_game and message.startswith("GAME "):
            continue
        if ignore_shell_only and "here lacks " in message:
            continue
        checked += 1
        if status == "FAIL":
            fails.append(message)
        elif status == "WARN":
            warns.append(message)
    return RequirementsReport(tuple(fails), tuple(warns), checked)


def requirements_sentence(report: RequirementsReport) -> str:
    """The page's headline for the check, in plain words."""
    nf, nw = len(report.fails), len(report.warns)
    if nf == 0 and nw == 0:
        return "Everything the game needs is on this PC."
    if nf == 0:
        return ("Everything the game needs is on this PC, "
                f"with {nw} note{'s' if nw != 1 else ''} for later.")
    if nf == 1:
        return "1 thing is still missing before the game can run."
    return f"{nf} things are still missing before the game can run."


@dataclass(frozen=True)
class SetupStep:
    """One row of the first-run wizard, built from the doctor's own words."""

    key: str
    title: str
    ok: bool
    hint: str = ""
    details: tuple[str, ...] = ()
    command: str = ""


_RUNTIME_WORDS = ("proton", "vkd3d", "d3dcompiler", "pluto runtime")


def setup_steps(report: RequirementsReport, game_chosen: bool) -> tuple[SetupStep, ...]:
    """The three setup steps, in order, with what the doctor said for each.

    The grouping repeats no threshold: a FAIL line is sorted by its own text,
    and only three groups exist because only three things need an action here
    (choose the game, install the runtime stack with setup.sh, everything else
    can wait or is a note). Warnings never make a step fail.
    """
    fails = report.fails
    game = tuple(m for m in fails if m.lower().startswith("game "))
    runtime = tuple(m for m in fails if any(w in m.lower() for w in _RUNTIME_WORDS))
    known = set(game) | set(runtime)
    other = tuple(m for m in fails if m not in known)

    game_ok = game_chosen and not game
    game_hint = "" if game_ok else "Choose the folder that holds the game's .exe."
    runtime_ok = not runtime
    runtime_hint = ("" if runtime_ok else
                    "Run ./setup.sh once in a terminal; it finds or asks for these, "
                    "then writes the config.")
    pc_ok = not other
    pc_hint = ("" if pc_ok else
               "The doctor names what is missing; some notes can wait.")
    return (
        SetupStep("game", "Your copy of the game", game_ok, game_hint, game),
        SetupStep("runtime", "Proton, vkd3d and Microsoft's DLL", runtime_ok,
                  runtime_hint, runtime, "" if runtime_ok else "./setup.sh"),
        SetupStep("pc", "This PC", pc_ok, pc_hint, other + tuple(report.warns)),
    )


def requirement_lines(report: RequirementsReport, limit: int = 4) -> tuple[str, ...]:
    """The missing items first, then the notes; each the doctor's own words."""
    items = list(report.fails) + list(report.warns)
    out: list[str] = []
    for item in items[:limit]:
        text = item.strip()
        out.append(text if len(text) <= 180 else text[:177].rstrip() + "…")
    return tuple(out)


# ---- The update check -------------------------------------------------------

_COMMIT_COUNT = re.compile(r"^\s*(\d+)\s*$", re.MULTILINE)


def parse_commits_behind(text: str) -> int | None:
    """The count ``git rev-list --count HEAD..@{upstream}`` printed, else None."""
    match = _COMMIT_COUNT.search(text or "")
    return int(match.group(1)) if match else None


def update_sentence(behind: int | None, failed: bool = False) -> str:
    """What the update row says after looking; the copy is never touched."""
    if failed:
        return "Couldn't look for updates. Your copy still works."
    if behind is None:
        return "Couldn't read the update count."
    if behind == 0:
        return "You're up to date."
    if behind == 1:
        return "1 new change is on the project's own repository. Nothing is installed unless you update it."
    return (f"{behind} new changes are on the project's own repository. "
            "Nothing is installed unless you update it.")


# ---- Saved-game copies (scripts/saves.sh) ----------------------------------

_SAVE_STAMP = re.compile(r"^\d{8}T\d{6}Z(?:-\d+)?$")


def read_save_backups(state: Path) -> list[str]:
    """The backup folder names scripts/saves.sh made, newest first."""
    root = Path(state) / "saves"
    try:
        names = [p.name for p in root.iterdir() if p.is_dir() and _SAVE_STAMP.match(p.name)]
    except OSError:
        return []
    return sorted(names, reverse=True)


def save_backup_label(name: str) -> str:
    """``20261205T225600Z`` -> ``2026-12-05 22:56 UTC``; "" for anything else."""
    match = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z", name or "")
    if not match:
        return ""
    year, month, day, hour, minute = match.groups()[:5]
    return f"{year}-{month}-{day} {hour}:{minute} UTC"


def latest_save_backup(state: Path) -> str:
    """The newest backup's label, "" when there is none yet."""
    names = read_save_backups(state)
    return save_backup_label(names[0]) if names else ""
