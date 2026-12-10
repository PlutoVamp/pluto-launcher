"""Allowlisted command table for the GUI (no shell, no launch by default).

Every action maps to an existing script with a fixed argv.  The GUI cannot
invent a command: unknown keys are rejected.  A session guard disables Play, Warm, Stop and Fullscreen while the
card is reserved or a restart is needed.
"""
from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

Action = Literal[
    "setup", "setup-terminal", "play", "stop", "doctor", "warm",
    "fullscreen", "saves-backup", "fetch", "commits-behind",
    "set-game",
]

REPO = Path(__file__).resolve().parent.parent

# Purpose -> argv (relative paths, resolved against REPO). No shell interpolation.
ALLOWED: Final[dict[Action, tuple[str, ...]]] = {
    "setup": ("./setup.sh",),
    # A prompt needs a terminal: the GUI must not answer setup's questions.
    "setup-terminal": ("./scripts/setup-in-terminal.sh",),
    "play": ("./play.sh",),
    "stop": ("./play.sh", "--stop"),
    "doctor": ("./play.sh", "--doctor"),
    "warm": ("./play.sh", "--warm"),
    "fullscreen": ("./scripts/fullscreen.sh", "240"),
    # Before each GUI launch: a timestamped copy of the save folder
    # (scripts/saves.sh refuses while the game runs).
    "saves-backup": ("./scripts/saves.sh", "backup"),
    # The update check: look only. Nothing is pulled, merged or installed.
    "fetch": ("git", "fetch", "--quiet"),
    "commits-behind": ("git", "rev-list", "--count", "HEAD..@{upstream}"),
    "set-game": (
        "bash",
        "-c",
        '. ./scripts/config.sh && save_config GAME "$1"',
        "pluto-gui",
    ),
}

# Actions whose argv is fixed: an argument would stop it matching the table.
NO_ARG_ACTIONS: Final[frozenset[Action]] = frozenset({
    "saves-backup", "fetch", "commits-behind", "setup-terminal",
})

GAME_LAUNCHING: Final[frozenset[Action]] = frozenset({"play", "warm", "stop", "fullscreen"})


@dataclass
class Gate:
    """Read-only view of the two safety flags."""

    lock: str
    sentinel: bool

    @classmethod
    def read(cls, repo: Path = REPO) -> "Gate":
        try:
            lock = (repo / ".pluto-session-lock").read_text(errors="replace").strip()
        except OSError:
            lock = ""
        return cls(lock=lock, sentinel=(repo / ".pluto-restart-required").exists())

    @property
    def no_gpu(self) -> bool:
        return self.lock.startswith("NONE")

    def allows(self, action: Action) -> bool:
        if self.sentinel:
            return False
        if action in GAME_LAUNCHING:
            return not self.no_gpu
        return True

    def reason(self, action: Action) -> str:
        if self.sentinel:
            return ("The graphics card reported a fault. Restart the PC, then delete "
                    ".pluto-restart-required.")
        if action in GAME_LAUNCHING and self.no_gpu:
            return "The graphics card is reserved for testing right now; Play unlocks when it is free."
        return ""


class CommandRunner:
    """Runs allowlisted commands with shell=False, cwd = repo root."""

    def __init__(self, repo: Path = REPO, gate: Gate | None = None):
        self.repo = Path(repo)
        self.gate = gate or Gate.read(self.repo)
        self.children: dict[str, subprocess.Popen] = {}

    def argv(self, action: Action, *args: str, env: dict[str, str] | None = None) -> list[str]:
        if action not in ALLOWED:
            raise ValueError(f"command not allowlisted: {action}")
        if not self.gate.allows(action):
            raise PermissionError(self.gate.reason(action))
        for value in args:
            if "\x00" in value or "\n" in value or "\r" in value:
                raise ValueError("argument contains a control character")
        if action == "set-game":
            if len(args) != 1 or not args[0].strip():
                raise ValueError("set-game requires exactly one non-empty path")
        if action in NO_ARG_ACTIONS and args:
            raise ValueError(f"{action} takes no arguments")
        # Series X is a per-launch env override, not a persisted profile:
        # callers pass env={"PLUTO_NVIDIA_RES": "1440"} only for that launch.
        return [*ALLOWED[action], *args]

    def run(self, action: Action, *args: str, env: dict[str, str] | None = None,
            capture: bool = False,
            timeout: float | None = None) -> subprocess.CompletedProcess:
        full_env = os.environ.copy()
        if env:
            for key, value in env.items():
                if "\x00" in key or "\x00" in value:
                    raise ValueError("invalid env entry")
                full_env[key] = value
        cmd = self.argv(action, *args)
        return subprocess.run(cmd, cwd=self.repo, shell=False, env=full_env,
                              capture_output=capture, text=capture, check=False,
                              timeout=timeout)

    def _spawn(self, action: str, env: dict[str, str] | None = None,
               new_session: bool = False) -> subprocess.Popen:
        cmd = self.argv(action, env=env)
        child = subprocess.Popen(cmd, cwd=self.repo, shell=False,
                                 env={**os.environ, **(env or {})},
                                 start_new_session=new_session)
        self.children[action] = child
        return child

    def spawn_play(self, env: dict[str, str] | None = None) -> subprocess.Popen:
        """Start a GUI-owned ./play.sh child (only when the guard allows it)."""
        return self._spawn("play", env)

    def spawn_fullscreen(self, env: dict[str, str] | None = None) -> subprocess.Popen:
        """Promote the launched game window to fullscreen via scripts/fullscreen.sh."""
        return self._spawn("fullscreen", env)

    def set_game(self, game_path: str | Path,
                 env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        """Persist GAME via scripts/config.sh::save_config (allowlisted, shell=False)."""
        text = str(game_path).strip()
        if not text:
            raise ValueError("game path must not be empty")
        return self.run("set-game", text, env=env, capture=True)

    def running_pid(self, action: str = "play") -> int | None:
        """Return PID of a live GUI-owned child process, or None."""
        child = self.children.get(action)
        if child is None or child.poll() is not None:
            return None
        return getattr(child, "pid", None)

    def exit_code(self, action: str = "play") -> int | None:
        """The exit code of a GUI-owned child that has ended, else None."""
        child = self.children.get(action)
        return None if child is None else child.poll()

    def stop_play(self) -> bool:
        """SIGINT to the GUI's play.sh PID only; play.sh's stop_warm does the rest.

        Never SIGKILL a warm: cache writes may be in progress. Also ends any
        pending fullscreen waiter started alongside this launch.
        """
        fs = self.children.get("fullscreen")
        if fs is not None and fs.poll() is None:
            fs.terminate()
        child = self.children.get("play")
        if child is None or child.poll() is not None:
            return False
        child.send_signal(signal.SIGINT)
        return True

    def stop_warm(self, wait_timeout: float = 3.0) -> bool:
        """Cleanly stop a launcher-owned shader warm process and its process group."""
        warm = self.children.get("warm")
        if warm is None or warm.poll() is not None:
            return False
        pid = getattr(warm, "pid", None)
        for sig in (signal.SIGINT, signal.SIGTERM):
            if warm.poll() is not None:
                break
            try:
                if pid is not None and hasattr(os, "killpg"):
                    os.killpg(pid, sig)
                else:
                    warm.send_signal(sig)
            except ProcessLookupError:
                break
            except OSError:
                try:
                    warm.send_signal(sig)
                except OSError:
                    pass
            try:
                warm.wait(timeout=wait_timeout if sig == signal.SIGINT else 1.5)
            except subprocess.TimeoutExpired:
                continue
        return True

    def cleanup_on_exit(self) -> None:
        """Stop any lingering launcher-owned shader warm or helper on GUI close."""
        fs = self.children.get("fullscreen")
        if fs is not None and fs.poll() is None:
            try:
                fs.terminate()
            except OSError:
                pass
        stopped_warm = self.stop_warm()
        if stopped_warm:
            try:
                self.run("stop", capture=True, timeout=10)
            except (PermissionError, ValueError, OSError, subprocess.SubprocessError):
                pass

    def refresh_gate(self) -> Gate:
        self.gate = Gate.read(self.repo)
        return self.gate
