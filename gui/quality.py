"""The Play page's quality choice (Auto, a tier, or Custom).

Tier values and card thresholds live once, in scripts/presets.sh; this module
asks it through bash and never keeps its own table. The player's choice is
remembered in a GUI-only file (keys QUALITY, RES, UPSCALER): never in
$PLUTO_CONFIG, whose keys run.sh's load_config would hand to bench arms that
unset PLUTO_QUALITY on purpose. No GTK import, so offline tests can use it.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .play_state import DEFAULT_RES, DEFAULT_UPSCALER, RES_PRESETS, UPSCALER_PRESETS

TIERS = ("minimum", "low", "medium", "high", "ultra")
QUALITY_CHOICES: tuple[tuple[str, str], ...] = (
    ("auto", "Auto"),
    ("minimum", "Minimum"),
    ("low", "Low"),
    ("medium", "Medium"),
    ("high", "High"),
    ("ultra", "Ultra"),
    ("custom", "Custom"),
)
QUALITY_IDS = frozenset(q for q, _ in QUALITY_CHOICES)
_CHOICE_KEYS = ("QUALITY", "RES", "UPSCALER")
# The switches a tier sets; cleared so the shell's own values never leak in.
_TIER_ENV_CLEAR = ("PLUTO_QUALITY", "PLUTO_RES", "PLUTO_UPSCALER", "PLUTO_NVIDIA_RES",
                   "PLUTO_DLSS", "PLUTO_DLSS_MODE", "PLUTO_FSR_PATH")


@dataclass(frozen=True)
class TierValues:
    res: str
    upscaler: str


def _presets(repo: Path, script: str, *args: str, env: dict[str, str] | None = None) -> str:
    """Run `script` with scripts/presets.sh sourced; stdout, or "" on failure."""
    full_env = {k: v for k, v in os.environ.items() if k not in _TIER_ENV_CLEAR}
    full_env.update(env or {})
    try:
        out = subprocess.run(
            ["bash", "-c", f'. "$0/scripts/presets.sh"; {script}', str(repo), *args],
            env=full_env, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    # Trailing newlines only: a leading empty line is a value (an empty res).
    return out.stdout.rstrip("\n")


def tier_values(repo: Path, tier: str, card_mb: int, vendor: str) -> TierValues:
    """The resolution and upscaler presets.sh gives `tier` on this card."""
    if tier not in TIERS:
        raise ValueError(f"unknown quality tier: {tier}")
    out = _presets(repo, 'pluto_apply_quality "$1" "$2" >/dev/null 2>&1; '
                         'printf "%s\\n%s\\n" "${PLUTO_RES:-}" "${PLUTO_UPSCALER:-}"',
                   str(card_mb), vendor, env={"PLUTO_QUALITY": tier})
    res, _, up = out.partition("\n")
    return TierValues(res.strip() or DEFAULT_RES, up.strip() or DEFAULT_UPSCALER)


def auto_tier(repo: Path, card_mb: int | None) -> str | None:
    """The tier Auto picks for this card; None when the card's memory is unknown."""
    if not card_mb:
        return None
    tier = _presets(repo, 'pluto_quality_auto "$1"', str(card_mb))
    return tier if tier in TIERS else None


def tier_need_mb(repo: Path, tier: str) -> int:
    """The card memory, in MB, `tier` is meant for (scripts/presets.sh)."""
    out = _presets(repo, 'pluto_quality_need "$1"', tier)
    return int(out) if out.isdigit() else 0


def read_card_mb(repo: Path) -> int | None:
    """This PC's card memory via scripts/config.sh::card_mb (calls nvidia-smi)."""
    try:
        out = subprocess.run(
            ["bash", "-c", '. "$0/scripts/config.sh"; card_mb total', str(repo)],
            capture_output=True, text=True, timeout=15, check=False).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return int(out) if out.isdigit() and int(out) > 0 else None


def _gb(mb: int) -> int:
    return round(mb / 1000)


def quality_note(tier: str | None, is_auto: bool, need_mb: int, card_mb: int | None) -> str:
    """One line under the quality choice: what the tier is for, and this PC."""
    if tier is None:
        if is_auto:
            return "Auto keeps today's values; this PC's card memory is unknown."
        return "Your own resolution and upscaler."
    name = tier.title()
    if card_mb is None:
        return f"{name}: for {_gb(need_mb)} GB cards and up. This PC's card memory is unknown."
    if card_mb < need_mb:
        return (f"{name} is meant for {_gb(need_mb)} GB cards; this PC has "
                f"{_gb(card_mb)} GB, so expect stutter or missing detail.")
    return f"{name}: for {_gb(need_mb)} GB cards and up. This PC has {_gb(card_mb)} GB."


def choice_after_change(choice: str, res: str, upscaler: str, tier: TierValues | None) -> str:
    """After the player changes resolution or upscaler by hand: Custom when it
    no longer matches the chosen tier's values, or when those values are not
    known (Auto on a card whose memory is unknown would otherwise launch
    without the player's picture); else the choice unchanged."""
    if choice == "custom":
        return choice
    if tier is None:
        return "custom"
    return choice if (res, upscaler) == (tier.res, tier.upscaler) else "custom"


def choices_path() -> Path:
    override = os.environ.get("PLUTO_GUI_CHOICES")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "pluto-launcher" / "gui-choices"


def _valid(key: str, value: str) -> bool:
    if any(c in value for c in "\r\n\x00"):
        return False
    if key == "QUALITY":
        return value in QUALITY_IDS
    if key == "RES":
        return value in {r[0] for r in RES_PRESETS}
    if key == "UPSCALER":
        return value in {u[0] for u in UPSCALER_PRESETS}
    return False


def load_choices(path: Path) -> dict[str, str]:
    """The remembered choices; a bad or unknown line is skipped, never fatal."""
    out: dict[str, str] = {}
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key in _CHOICE_KEYS and _valid(key, value):
            out[key] = value
    return out


def save_choices(path: Path, choices: dict[str, str]) -> None:
    """Write the choices atomically; ValueError on an unknown key or value."""
    for key, value in choices.items():
        if key not in _CHOICE_KEYS or not _valid(key, value):
            raise ValueError(f"not a quality choice: {key}={value!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gui-choices.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("".join(f"{k}={choices[k]}\n" for k in _CHOICE_KEYS if k in choices))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
