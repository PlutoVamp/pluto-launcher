"""Per-build readout from this PC's own session logs (pure Python, no GTK).

Each session's ``play.log`` records the build ``run.sh`` started (its
"Pluto build:" line, already written on every launch) and the runtime's frame
reports. The median here is frame-weighted exactly as ``scripts/report.sh``
computes it: every one-second window's median counts once per frame it covers.
This is a player's own past, never a benchmark result.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .play_state import strip_ansi

SESSIONS_NOTE = "your sessions, not a benchmark"
SESSION_LOGS = ("play.log", "play.prev.log")

# run.sh's build_label() text -> scripts/base.sh's build name.
BUILD_LABELS = {
    "NVIDIA": "pluto-nvidia",
    "NVIDIA (g1b)": "pluto-nvidia-g1b",
    "NVIDIA (v082)": "pluto-nvidia-v082",
    "NVIDIA (sandbar)": "pluto-nvidia-sandbar",
    "Protonida": "protonida",
}
# scripts/base.sh's names, in the order they are normally tried.
KNOWN_BUILDS = (
    "pluto-nvidia",
    "pluto-nvidia-g1b",
    "pluto-nvidia-refresh",
    "pluto-nvidia-cbcensus",
    "pluto-nvidia-v082",
    "pluto-nvidia-sandbar",
    "protonida",
)

_BUILD_LINE = re.compile(r"Pluto build:\s*(.+?)\s*$")
_BACKEND_TAIL = re.compile(r"\s*\(PLUTO_BACKEND=[^)]*\)\s*$")
_FEATURES_TAIL = re.compile(r"\s*\(features [^)]*\)\s*$")
_WINDOW = re.compile(r"frame times: (\d+) frames, median ([\d.]+) ms, p95 ([\d.]+)")
_BUILD_DIR = re.compile(r"^(pluto-nvidia[a-z0-9-]*|protonida)-[0-9a-f]{12}$")


def pluto_cache_dir(env: Mapping[str, str] | None = None) -> Path:
    """Resolve $PLUTO_CACHE exactly as scripts/config.sh does."""
    environ = os.environ if env is None else env
    explicit = environ.get("PLUTO_CACHE", "").strip()
    if explicit:
        return Path(explicit)
    xdg = environ.get("XDG_CACHE_HOME", "").strip()
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "pluto"


def build_id_for_label(label: str) -> str:
    """``NVIDIA (g1b) (features tracy)`` -> ``pluto-nvidia-g1b``; labels map back."""
    text = (label or "").strip()
    text = _BACKEND_TAIL.sub("", text)
    text = _FEATURES_TAIL.sub("", text).strip()
    return BUILD_LABELS.get(text, text)


def frame_weighted_median(windows: Iterable[tuple[int, float]]) -> float | None:
    """The median over windows weighted by their frame counts (report.sh's rule)."""
    values: list[float] = []
    for frames, median in windows:
        if frames <= 0:
            continue
        values.extend([float(median)] * int(frames))
    if not values:
        return None
    values.sort()
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2.0


@dataclass(frozen=True)
class SessionReadout:
    """One session log: which build ran, and its frame-weighted median."""

    build_id: str
    label: str
    windows: tuple[tuple[int, float], ...]
    frames: int
    median_ms: float

    @property
    def fps(self) -> float:
        return 1000.0 / self.median_ms if self.median_ms > 0 else 0.0


def parse_session(text: str) -> SessionReadout | None:
    """Read one session log; None when it names no build or has no frames."""
    clean = strip_ansi(text or "")
    label = ""
    for line in clean.splitlines():
        match = _BUILD_LINE.search(line)
        if match:
            label = match.group(1)          # the last one wins: one per launch
    if not label:
        return None                          # never guess which build this was
    windows: list[tuple[int, float]] = []
    for match in _WINDOW.finditer(clean):
        frames = int(match.group(1))
        if frames > 0:
            windows.append((frames, float(match.group(2))))
    median = frame_weighted_median(windows)
    if median is None:
        return None
    return SessionReadout(
        build_id=build_id_for_label(label),
        label=label,
        windows=tuple(windows),
        frames=sum(n for n, _ in windows),
        median_ms=median,
    )


def read_sessions(state: Path) -> list[SessionReadout]:
    """The sessions the launcher keeps (the last two), newest first."""
    out: list[SessionReadout] = []
    for name in SESSION_LOGS:
        try:
            text = (Path(state) / name).read_text(errors="replace")
        except OSError:
            continue
        session = parse_session(text)
        if session is not None:
            out.append(session)
    return out


@dataclass(frozen=True)
class BuildRow:
    """One built runtime and what this PC's own sessions said about it."""

    build_id: str
    built: bool
    sessions: int
    frames: int
    median_ms: float | None

    @property
    def fps(self) -> float | None:
        return 1000.0 / self.median_ms if self.median_ms else None

    @property
    def fps_text(self) -> str:
        return f"{self.fps:.0f} fps median" if self.fps else "no sessions yet"

    @property
    def sessions_text(self) -> str:
        if not self.sessions:
            return "no sessions yet"
        noun = "session" if self.sessions == 1 else "sessions"
        return f"{self.sessions} {noun} · {self.frames:,} frames"


def read_build_rows(cache: Path, sessions: Iterable[SessionReadout]) -> list[BuildRow]:
    """Every runtime built under $PLUTO_CACHE/bases, with its own session numbers.

    A build that ran but whose folder is gone is still listed (built=False), so
    an old session is never silently dropped from the view.
    """
    by_build: dict[str, list[SessionReadout]] = {}
    for session in sessions:
        by_build.setdefault(session.build_id, []).append(session)

    built: dict[str, bool] = {}
    bases = Path(cache) / "bases"
    try:
        dirs = sorted(bases.iterdir())
    except OSError:
        dirs = []
    for folder in dirs:
        match = _BUILD_DIR.match(folder.name)
        if not match:
            continue
        build_id = match.group(1)
        has_exe = bool(list(folder.glob("target*/x86_64-pc-windows-msvc/release/pluto.exe")))
        built[build_id] = built.get(build_id, False) or has_exe

    order = {name: i for i, name in enumerate(KNOWN_BUILDS)}
    ids = sorted(set(built) | set(by_build),
                 key=lambda b: (order.get(b, len(order)), b))

    rows: list[BuildRow] = []
    for build_id in ids:
        found = by_build.get(build_id, [])
        windows = [w for session in found for w in session.windows]
        rows.append(BuildRow(
            build_id=build_id,
            built=built.get(build_id, False),
            sessions=len(found),
            frames=sum(session.frames for session in found),
            median_ms=frame_weighted_median(windows),
        ))
    return rows
