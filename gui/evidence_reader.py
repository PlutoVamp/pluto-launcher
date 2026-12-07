"""Read-only reader for evidence.sh output. No GPU, no nvidia-smi polling.

result-*.json / env-*.txt live in bench/, but runners
(g1cap.sh, scenario.sh) place vram-pmon.csv in their /tmp/opencode/pluto-*/ run
dir.  Check both and show `not recorded` when absent.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

NOT = "not recorded"


@dataclass
class Evidence:
    run: str
    verdict: str = NOT
    profile: str = NOT
    fps: str = NOT
    ms: str = NOT
    peak: str = NOT
    no_room: str = NOT
    xid: str = NOT
    env_path: str = NOT
    vram_csv: str = NOT


def list_results(repo: Path) -> list[Path]:
    return sorted((repo / "bench").glob("result-*.json"))


def _fmt(value: object) -> str:
    return NOT if value in (None, "") else str(value)


def find_vram_csv(repo: Path, result: dict, run: str) -> Path | None:
    """Look in bench/, then the runner's recorded run_dir, then known paths."""
    candidates: list[Path] = [repo / "bench" / f"vram-pmon-{run}.csv"]
    for key in ("run_dir", "vram_pmon_csv", "dmon_csv"):
        value = result.get(key)
        if value and isinstance(value, str):
            p = Path(value)
            p = p if p.is_absolute() else repo / p
            # A recorded run_dir is a folder: look for the CSV inside it.
            # A recorded file path is used verbatim.
            candidates.append(p / "vram-pmon.csv" if p.is_dir() and not p.suffix else p)
    for base in (Path("/tmp/opencode"),):
        candidates.extend(sorted(base.glob(f"pluto-*/vram-pmon.csv")))
    for p in candidates:
        if p.is_file():
            return p
    return None


def load(repo: Path, result_path: Path) -> Evidence:
    try:
        data = json.loads(result_path.read_text(errors="replace"))
    except (OSError, ValueError):
        return Evidence(run=result_path.stem.removeprefix("result-"))
    run = str(data.get("run", result_path.stem.removeprefix("result-")))
    fps, ms = data.get("fps", {}), data.get("ms_frame", {})
    profile = data.get("profile", {})
    ev = Evidence(
        run=run,
        verdict=_fmt(data.get("verdict")),
        profile=(f"{profile.get('console', NOT)} / {profile.get('resolution', NOT)} / "
                 f"RT {profile.get('ray_tracing', NOT)} / FG {profile.get('frame_generation', NOT)}"),
        fps=f"{_fmt(fps.get('median'))} / {_fmt(fps.get('p10'))}",
        ms=_fmt(ms.get("median")),
        peak=f"{_fmt(data.get('dmon_peak_mb'))} MB ({_fmt(data.get('dmon_peak_source'))})",
        no_room=_fmt(data.get("texture_no_room_pct")),
        xid=f"{_fmt(data.get('xid_count'))} / {_fmt(data.get('nv_err_no_memory_count'))}",
    )
    env = repo / "bench" / f"env-{run}.txt"
    ev.env_path = str(env) if env.is_file() else NOT
    csv = find_vram_csv(repo, data, run)
    ev.vram_csv = str(csv) if csv else NOT
    return ev
