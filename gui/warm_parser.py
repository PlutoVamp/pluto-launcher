"""Pure-Python parser for the exact warm lines play.sh:108-143 prints.

No GTK import, no subprocess, no clock of its own.  The ETA is the same
arithmetic as play.sh (`(total-n) * s / n / 60`, minutes left).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

KNOWN = re.compile(r"^(\d+) pipelines known, (\d+) made before.*;\s*(\d+) to make")
PROGRESS = re.compile(r"^(\d+) of (\d+),\s*(\d+) s$")
DONE = re.compile(r"^(\d+) made in (\d+) s")
VERDICT = re.compile(r"^(warm (canary|slots):|(run|base|proton-run|vkd3d-proton-master)\.sh:)")


@dataclass
class WarmState:
    total: int = 0
    made_before: int = 0
    n: int = 0
    secs_per: int = 0
    finished: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def percent(self) -> int:
        return min(100, self.n * 100 // self.total) if self.total else 0

    @property
    def minutes_left(self) -> int:
        if not self.total or self.n <= 0 or self.n >= self.total:
            return 0
        return (self.total - self.n) * self.secs_per // self.n // 60

    @property
    def status(self) -> str:
        if self.finished or (self.total and self.n >= self.total):
            return "Shaders ready"
        if self.total == 0 and not self.notes and not self.finished:
            return "Shaders stopped: they go on next time"
        if self.total:
            return (f"Preparing shaders {self.n} of {self.total}, "
                    f"~{self.minutes_left} min left")
        return "Shaders stopped: they go on next time"

    def feed(self, line: str) -> None:
        line = line.strip()
        m = KNOWN.match(line)
        if m:
            self.made_before, self.total = int(m.group(2)), int(m.group(3))
            if self.total == 0:
                self.finished = True
            return
        m = PROGRESS.match(line)
        if m:
            self.n, self.total, self.secs_per = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return
        m = DONE.match(line)
        if m:
            self.total = max(self.total, int(m.group(1)))
            self.n = self.total
            self.finished = True
            return
        if VERDICT.match(line):
            self.notes.append(line)


def parse(lines: list[str]) -> WarmState:
    state = WarmState()
    for line in lines:
        state.feed(line)
    # A stream that ends without a "finished" line means play.sh stopped the
    # warm; it resumes next time (the play.sh notification states this too).
    if not state.finished:
        state.finished = False
    return state
