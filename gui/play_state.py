"""Pure-Python state, config reading, shader loader and launch rules.

Kept free of GTK/Adw imports so offline unit tests can verify every state
transition, config precedence rule, shader-loading phase detector and launch
environment contract without a display or GPU.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Mapping

from . import warm_parser
from .commands import Gate

StateCode = Literal["blocked", "held", "running", "warming", "missing-game", "ready"]
DisplayChoice = Literal["window", "borderless", "fullscreen"]

DISPLAY_CHOICES = (("window", "a window"),
                   ("borderless", "borderless (keeps aspect)"),
                   ("fullscreen", "fullscreen"))

FRAMEGEN_CHOICES = (
    ("off", "Off"),
    ("2", "2×  (DLSS Frame Gen)"),
    ("3", "3×  (DLSS Multi-Frame Gen · RTX 50)"),
    ("4", "4×  (DLSS Multi-Frame Gen · RTX 50)"),
)
FRAMEGEN_VALID_FRAMES = (2, 3, 4)


def gui_prefs_path() -> Path:
    """User-local JSON file for opt-in launcher toggles (never touches pluto.conf)."""
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local" / "state")
    return base / "pluto-launcher" / "gui-prefs.json"


def load_gui_prefs(path: Path | None = None) -> dict[str, Any]:
    """Read persisted opt-in GUI toggles; returns an empty dict on any error."""
    target = gui_prefs_path() if path is None else path
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def save_gui_prefs(prefs: Mapping[str, Any], path: Path | None = None) -> None:
    """Persist opt-in GUI toggles atomically."""
    target = gui_prefs_path() if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(prefs), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(target)


# --- one profile per console ------------------------------------------------
# The Series S and Series X choices are not the same game: a 720p profile and a
# 1440p one want different upscalers, frame generation, ray tracing and HDR.
# Each is stored and restored separately; the store names which one is active.

CONSOLES = ("series-s", "series-x")


def read_store(path: Path | None = None) -> dict[str, Any]:
    """The whole file: `{"console": ..., "profiles": {...}}`.

    A file from before profiles were separate was one flat set of choices; it
    becomes the active console's profile, guessed from its resolution.
    """
    raw = load_gui_prefs(path)
    if isinstance(raw.get("profiles"), dict):
        return {"console": str(raw.get("console") or "series-s"), "profiles": raw["profiles"]}
    console = "series-s"
    if isinstance(raw.get("res"), str):
        try:
            console = preset_console(raw["res"])
        except (KeyError, ValueError):
            console = "series-s"
    return {"console": console, "profiles": {console: raw} if raw else {}}


def active_console(path: Path | None = None) -> str:
    console = read_store(path)["console"]
    return console if console in CONSOLES else "series-s"


def load_profile(path: Path | None = None, console: str | None = None) -> dict[str, Any]:
    """The choices of one console's profile (empty when it has never been set)."""
    store = read_store(path)
    want = console or store["console"]
    profile = store["profiles"].get(want)
    return dict(profile) if isinstance(profile, dict) else {}


def save_profile(prefs: Mapping[str, Any], console: str, path: Path | None = None) -> None:
    """Write one console's choices, and make it the active one."""
    store = read_store(path)
    store["console"] = console if console in CONSOLES else "series-s"
    store["profiles"][store["console"]] = dict(prefs)
    save_gui_prefs(store, path)


def display_env(choice: str) -> dict[str, str]:
    """The runtime env for a display choice (lifecycle.rs's PLUTO_DISPLAY).

    Borderless keeps the picture's aspect at its own size, which is what a
    21:9, 16:10 or 4:3 panel needs; window overrides an inherited value;
    fullscreen stays the fullscreen promotion scripts/fullscreen.sh does.
    """
    if choice == "borderless":
        return {"PLUTO_DISPLAY": "borderless"}
    if choice == "window":
        return {"PLUTO_DISPLAY": "window"}
    return {}


# Keys this view reads from scripts/config.sh's config file (never secrets).
_PLAY_CONFIG_KEYS = frozenset({"GAME", "PLUTO_NVIDIA_RES"})
_SERIES_X_VALUES = frozenset({"1440", "1080to1440"})

# Env vars that must never be injected silently by the Play view.
FORBIDDEN_SILENT_ENV = frozenset({
    "PLUTO_RT_SHADOWS",
    "PLUTO_FRAMEGEN",
    "PLUTO_PROTONIDA_RT",
    "BVH_BUILDER",
    "SKIP_RT",
})


@dataclass(frozen=True)
class ProfileSpec:
    id: str
    name: str
    badge: str
    resolution: str
    tag: str
    summary: str
    is_default: bool


PROFILES: dict[str, ProfileSpec] = {
    "series-s": ProfileSpec(
        id="series-s",
        name="Series S",
        badge="S · 720p",
        resolution="720p native",
        tag="DEFAULT",
        summary="720p native · RT off · FG off",
        is_default=True,
    ),
    "series-x": ProfileSpec(
        id="series-x",
        name="Series X",
        badge="X · 1440p",
        resolution="1440p native",
        tag="OPT-IN · THIS RUN",
        summary="1440p opt-in · RT off · FG off",
        is_default=False,
    ),
}


@dataclass(frozen=True)
class GameSelection:
    path: str
    source: str  # "env", "config", or "unset"
    exists: bool

    @property
    def display_name(self) -> str:
        if not self.path:
            return "Select your game"
        return Path(self.path).name or self.path

    @property
    def parent_dir(self) -> str:
        if not self.path:
            return ""
        parent = Path(self.path).parent
        return str(parent) if str(parent) != "." else ""

    @property
    def short_folder(self) -> str:
        """The last two folders above the file ("Games / blahlah"), never a
        full /home path; the page shows this, the tooltip the full path."""
        if not self.path:
            return ""
        parts = [p for p in Path(self.path).parent.parts if p not in ("/", "")]
        return " / ".join(parts[-2:])

    @property
    def source_label(self) -> str:
        if self.source == "env":
            return "ENV OVERRIDE"
        if self.source == "config":
            return "SAVED CONFIG"
        return "NOT SET"


@dataclass(frozen=True)
class DetectedProfile:
    profile_id: str  # "series-s" or "series-x"
    source: str      # "default", "config", or "env"
    resolution_hint: str

    @property
    def badge_text(self) -> str:
        spec = PROFILES[self.profile_id]
        if self.source == "default":
            return f"Detected: {spec.name} ({spec.resolution})"
        return f"Detected: {spec.name} ({self.resolution_hint} via {self.source})"


@dataclass(frozen=True)
class ShaderLoadStatus:
    """Live shader-compilation state parsed from $PLUTO_STATE_DIR/warm.log."""

    active: bool = False
    mode: str = "idle"           # "idle", "preload", or "warm"
    percent: int = 0
    done: int = 0
    total: int = 0
    minutes_left: int = 0
    indeterminate: bool = False
    headline: str = ""
    detail: str = ""
    note: str = ""
    can_skip_to_game: bool = False


@dataclass(frozen=True)
class LaunchViewState:
    state_code: StateCode
    play_label: str
    play_enabled: bool
    stop_label: str
    stop_enabled: bool
    setup_enabled: bool
    choose_enabled: bool
    options_enabled: bool
    status_title: str
    status_detail: str


def config_path(env: Mapping[str, str] | None = None) -> Path:
    """Resolve the config file path exactly as scripts/config.sh does."""
    environ = os.environ if env is None else env
    explicit = environ.get("PLUTO_CONFIG", "").strip()
    if explicit:
        return Path(explicit)
    xdg = environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "pluto-launcher" / "config"


def state_dir(env: Mapping[str, str] | None = None) -> Path:
    """Resolve $PLUTO_STATE_DIR exactly as scripts/config.sh does."""
    environ = os.environ if env is None else env
    explicit = environ.get("PLUTO_STATE_DIR", "").strip()
    if explicit:
        return Path(explicit)
    xdg = environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local" / "state")
    return base / "pluto-launcher"


def _alias_display(text: str) -> str:
    return text


def read_config_values(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Read Play-relevant KEY=value entries from the Pluto config file."""
    path = config_path(env)
    out: dict[str, str] = {}
    try:
        for line in path.read_text(errors="replace").splitlines():
            if "=" not in line or line.startswith("#"):
                continue
            key, value = line.split("=", 1)
            if key in _PLAY_CONFIG_KEYS:
                out[key] = value
    except OSError:
        pass
    return out


def read_game_selection(env: Mapping[str, str] | None = None) -> GameSelection:
    """Read the effective GAME path (env wins over saved config, like config.sh)."""
    environ = os.environ if env is None else env
    env_game = environ.get("GAME", "").strip()
    if env_game:
        return GameSelection(
            path=env_game,
            source="env",
            exists=Path(env_game).is_file(),
        )
    saved = read_config_values(environ)
    saved_game = saved.get("GAME", "").strip()
    if saved_game:
        return GameSelection(
            path=saved_game,
            source="config",
            exists=Path(saved_game).is_file(),
        )
    return GameSelection(path="", source="unset", exists=False)


def detect_profile(env: Mapping[str, str] | None = None) -> DetectedProfile:
    """Detect whether environment/config points to Series X or default Series S."""
    environ = os.environ if env is None else env
    env_res = environ.get("PLUTO_NVIDIA_RES", "").strip()
    if env_res in _SERIES_X_VALUES:
        return DetectedProfile(
            profile_id="series-x",
            source="env",
            resolution_hint=env_res,
        )
    saved = read_config_values(environ)
    saved_res = saved.get("PLUTO_NVIDIA_RES", "").strip()
    if saved_res in _SERIES_X_VALUES:
        return DetectedProfile(
            profile_id="series-x",
            source="config",
            resolution_hint=saved_res,
        )
    return DetectedProfile(
        profile_id="series-s",
        source="default",
        resolution_hint="720p",
    )


def saved_profile_note(detected: DetectedProfile) -> str:
    """One quiet line when saved settings already pick Series X; else ""."""
    if detected.profile_id != "series-x":
        return ""
    where = "An environment variable" if detected.source == "env" else "Your saved settings"
    return (f"{where} already pick Series X at 1440p; "
            "the first picture choice keeps that.")


def _file_mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def read_shader_load_status(
    *,
    play_pid: int | None,
    warm_pid: int | None,
    launch_ts: float = 0.0,
    skipped_shaders: bool = False,
    env: Mapping[str, str] | None = None,
) -> ShaderLoadStatus:
    """Detect active shader compilation during --warm or an opt-in preload.

    A normal Play launch does not preload: with PLUTO_PRELOAD=1, play.sh
    truncates and writes warm.log while preloading, then opens play.log once
    the game itself launches. A stale warm.log from an earlier warm is ignored
    by the launch-time check below.
    """
    if warm_pid is None and (play_pid is None or skipped_shaders):
        return ShaderLoadStatus()

    sdir = state_dir(env)
    wlog = sdir / "warm.log"
    plog = sdir / "play.log"
    wmtime = _file_mtime(wlog)
    pmtime = _file_mtime(plog)

    if warm_pid is not None:
        mode = "warm"
    else:
        # Play launch: only treat as shader loading if warm.log was touched for
        # this launch and play.log has not taken over after it.
        if wmtime is None or (launch_ts > 0.0 and wmtime < launch_ts - 2.0):
            return ShaderLoadStatus()
        if pmtime is not None and pmtime >= launch_ts - 0.5 and pmtime > wmtime + 0.5:
            return ShaderLoadStatus()
        mode = "preload"

    try:
        lines = wlog.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    parsed = warm_parser.parse(lines)

    if parsed.finished and mode == "preload":
        return ShaderLoadStatus()

    note = _alias_display(parsed.notes[-1]) if parsed.notes else ""
    if parsed.total > 0:
        eta = f"about {parsed.minutes_left} min left" if parsed.n > 0 else "working out the time left…"
        return ShaderLoadStatus(
            active=True,
            mode=mode,
            percent=parsed.percent,
            done=parsed.n,
            total=parsed.total,
            minutes_left=parsed.minutes_left,
            indeterminate=False,
            headline=f"Making shaders · {parsed.percent}%",
            detail=f"{parsed.n:,} / {parsed.total:,} done · {eta}",
            note=note,
            can_skip_to_game=(mode == "preload"),
        )

    return ShaderLoadStatus(
        active=True,
        mode=mode,
        percent=0,
        done=0,
        total=0,
        minutes_left=0,
        indeterminate=True,
        headline="Checking shaders…",
        detail=(
            "Checking which shaders are already made before the game starts…"
            if mode == "preload"
            else "Making shaders ahead of time…"
        ),
        note=note,
        can_skip_to_game=(mode == "preload"),
    )


def _fmt_num(val: object, suffix: str = "", digits: int = 1) -> str | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        text = f"{val:.{digits}f}" if digits > 0 else f"{int(round(val))}"
        return f"{text}{suffix}"
    return None


# Resolution and upscaler presets (scripts/presets.sh is the authority; the
# spec: scripts/presets.sh). (id, label, console).
RES_PRESETS: tuple[tuple[str, str, str], ...] = (
    ("720-1080", "1080p output · drawn at 720p — fastest", "series-s"),
    ("1080", "1080p output · drawn at 1080p", "series-s"),
    ("1080-1440", "1440p output · drawn at 1080p, DLSS upscales", "series-x"),
    ("1440", "1440p output · drawn at 1440p — sharpest", "series-x"),
    ("4k", "4K output — does not fit a 12 GB card", "series-x"),
)
DEFAULT_RES = "720-1080"
_UPSCALE_MODES = ("dlaa", "quality", "balanced", "performance", "ultraperformance")
_MODE_WORDS = {"dlaa": "native AA", "quality": "quality", "balanced": "balanced",
               "performance": "performance", "ultraperformance": "ultra performance"}
UPSCALER_PRESETS: tuple[tuple[str, str], ...] = (
    ("title", "the game itself"),
    *((f"dlss-{m}", f"DLSS, {_MODE_WORDS[m]}") for m in _UPSCALE_MODES),
    *((f"fsr-{m}", f"FSR, {_MODE_WORDS[m]}") for m in _UPSCALE_MODES),
)
DEFAULT_UPSCALER = "title"
# Modes the title crashes on at load: native AA through
# either path, and FSR balanced, performance or ultra performance. scripts/presets.sh refuses the
# same list (preset_crash_modes); a test keeps the two equal.
CRASHING_UPSCALERS = frozenset({"dlss-dlaa", "fsr-dlaa", "fsr-balanced", "fsr-performance",
                                "fsr-ultraperformance"})
# The title's FSR path survives only a 1280x720 scene: FSR at these
# outputs only (presets.sh preset_fsr_res; a test keeps the two equal).
FSR_RES = frozenset({"720-1080", "1080"})


def upscaler_crashes(res_id: str, upscaler_id: str) -> bool:
    """Whether the title crashes at load with this resolution and upscaler."""
    return upscaler_id in CRASHING_UPSCALERS or (
        upscaler_id.startswith("fsr-") and res_id not in FSR_RES)


def detect_gpu_vendor(drm_root: str = "/sys/class/drm") -> str:
    """nvidia, amd or none, as scripts/gpu-vendor.sh decides it.

    NVIDIA wins; an AMD card counts only with 2 GB of memory or more (a
    Ryzen's integrated GPU reports 512 MB). Reads sysfs only.
    """
    amd = False
    for card in sorted(Path(drm_root).glob("card[0-9]*")):
        if "-" in card.name:
            continue
        try:
            vendor = (card / "device" / "vendor").read_text().strip()
        except OSError:
            continue
        if vendor == "0x10de":
            return "nvidia"
        if vendor == "0x1002":
            try:
                total = int((card / "device" / "mem_info_vram_total").read_text())
            except (OSError, ValueError):
                continue
            if total // 1048576 >= 2048:
                amd = True
    return "amd" if amd else "none"


def upscaler_choices(vendor: str) -> tuple[tuple[str, str], ...]:
    """The upscaler entries this card can use: DLSS only on NVIDIA, and none
    the title crashes on."""
    return tuple(u for u in UPSCALER_PRESETS
                 if u[0] not in CRASHING_UPSCALERS
                 and (vendor == "nvidia" or not u[0].startswith("dlss-")))


def preset_console(res_id: str) -> str:
    for rid, _label, console in RES_PRESETS:
        if rid == res_id:
            return console
    raise ValueError(f"unknown resolution preset: {res_id}")


def read_release_info(repo: Path) -> dict[str, str]:
    """Read key=value metadata from ``prebuilt/BUILD_INFO.txt`` if bundled."""
    info: dict[str, str] = {}
    path = repo / "prebuilt" / "BUILD_INFO.txt"
    try:
        for line in path.read_text(errors="replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip()] = v.strip()
    except OSError:
        pass
    return info


def release_version_label(repo: Path) -> str:
    """Short version string for the sidebar / Settings (empty outside a bundle)."""
    info = read_release_info(repo)
    commit = info.get("launcher_commit", "")
    if commit:
        return f"Release {commit[:8]}"
    return ""


def read_preset_results(path: Path) -> dict[str, dict]:
    """Measured presets, keyed "<res>/<upscaler>", from the measurement
    runner's file. Missing or unreadable: no entries."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def preset_measured_label(res_id: str, upscaler_id: str,
                          results: Mapping[str, Mapping]) -> str:
    """The number a preset may show: only from its own measured run.

    Hidden on a fault or a VRAM p95 over 11.2 GB; "slow" over 50 ms median.
    A pair the title crashes on says so before any number.
    """
    if upscaler_crashes(res_id, upscaler_id):
        return "the game crashes at load with this upscaler at this size: pick DLSS or the game's own"
    row = results.get(f"{res_id}/{upscaler_id}")
    if not row:
        return "not measured yet"
    try:
        median = float(row["median_ms"])
        vram = float(row["vram_p95_mb"])
        faults = int(row["faults"])
    except (KeyError, TypeError, ValueError):
        return "not measured yet"
    if faults or vram > 11468.8:
        return "failed its run (fault or card full): not offered"
    fps = 1000.0 / median if median > 0 else 0.0
    tag = " · slow" if median > 50 else ""
    return f"{fps:.0f} fps median · {vram / 1024:.1f} GB card{tag}"


# The pre-profile shared file. Still read once so an upgrade does not lose the
# panel's last choices; each console then writes its own file below.
PANEL_CHOICES = Path.home() / ".config" / "pluto-launcher" / "panel-choices"


def panel_choices_path(console: str | None = None) -> Path:
    """The in-game panel's choices file for one console profile.

    Series S and Series X have separate files: the panel changes texture
    ceilings and stream budgets, which belong to the profile that set them.
    The directory comes from ``PANEL_CHOICES`` so a test or an override can
    redirect every console file at once.
    """
    if console in ("series-s", "series-x"):
        return PANEL_CHOICES.parent / f"panel-choices-{console}"
    return PANEL_CHOICES


def panel_choices_file(console: str | None = None) -> str:
    """The path the runtime writes the panel's choices to, in the form Wine
    understands (`Z:` is the host's root under Proton)."""
    return "Z:" + str(panel_choices_path(console)).replace("/", "\\")


def read_panel_choices(path: Path | None = None) -> dict[str, str]:
    """What the in-game panel last chose, as the environment the next launch
    should carry. Empty when the panel has never written it."""
    path = path or PANEL_CHOICES
    try:
        text = path.read_text()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        name, _, raw = line.partition("=")
        raw = raw.strip()
        if not raw:
            continue
        try:
            number = int(raw)
        except ValueError:
            continue
        name = name.strip()
        if name == "OSD":
            values["PLUTO_OSD"] = "1" if number else "0"
        elif name == "FRAME_GEN" and 2 <= number <= 4:
            values["PLUTO_FRAMEGEN_FRAMES"] = str(number)
        elif name == "SHARPNESS_TENTHS" and 0 <= number <= 10:
            values["PLUTO_DLSS_SHARPNESS"] = f"{number / 10:.1f}"
        elif name == "TEXTURE_MB" and number > 0:
            values["PLUTO_TEXTURE_BUDGET_MB"] = str(number)
        elif name == "STREAM_MB" and number > 0:
            values["PLUTO_STREAM_BUDGET_MB"] = str(number)
        elif name == "TEXTURES_PC":
            values["PLUTO_TEXTURES_IN_PC"] = "1" if number else "0"
    return values


# Memory sizing by card, not by the card this project measures on. The 12 GB
# row is the measured profile; the rest is arithmetic on the same
# envelope (card total minus the ~2.8 GB the desktop, driver and footroom take)
# and is deliberately conservative: it can only make a smaller card ask for
# less, never for more.
#   card_mb at least, budget, slab at 1440p, slab at 4K, target reserve,
#   card buffers, window bar
#   card_mb at least, budget, slab at 1440p, slab at 4K, target reserve,
#   target reserve at 4K, card buffers, window bar
# card, budget, slab, slab_4k, targets, targets_4k, buffers, bar, bar_4k
MEMORY_PROFILES = (
    (11264, 7200, 2200, 2200, 2048, 2560, 1024, 512, 1024),
    (9728, 7500, 2400, 1800, 1536, 1920, 768, 1024, 1024),
    (7168, 6500, 1900, 1500, 1024, 1280, 512, 512, 512),
    (0, 5000, 1400, 1200, 768, 960, 384, 512, 512),
)


def memory_profile(card_mb: int | None, res: str | None = None) -> dict[str, str]:
    """The memory switches for this card at this resolution.

    A 12 GB card gets the measured profile. A smaller one gets a smaller
    budget, slab, target reserve and window bar, so the launcher cannot ask a
    6-10 GB card for more room than it has. An unknown card keeps the 12 GB
    numbers, as before: the driver's own budget is the ceiling either way.
    """
    row = MEMORY_PROFILES[0]
    if isinstance(card_mb, int) and card_mb > 0:
        for candidate in MEMORY_PROFILES:
            if card_mb >= candidate[0]:
                row = candidate
                break
    _, budget, slab, slab_4k, targets, targets_4k, buffers, bar, bar_4k = row
    if isinstance(card_mb, int) and card_mb > 0:
        # Never ask for more than the card has left after the desktop, the
        # driver and footroom: the rows below 12 GB must not become a promise
        # a 4-6 GB card cannot keep. The 12 GB row's 7,200 is the measured
        # floor arithmetic (12,227 - 1,380 desktop - 2,200 driver growth =
        # 8,647; the worst observed floor was 8,047; minus 768 display
        # reserve = 7,279).
        budget = max(3200, min(budget, card_mb - 2800))
    return {
        "PLUTO_VRAM_BUDGET_MB": str(budget),
        "PLUTO_TEXTURE_BUDGET_MB": str(slab_4k if res == "4k" else slab),
        "PLUTO_CARD_ROOM_FOR_TARGETS_MB": str(targets_4k if res == "4k" else targets),
        "PLUTO_CARD_BUFFERS_MB": str(buffers),
        "PLUTO_WINDOWS_BAR_MB": str(bar_4k if res == "4k" else bar),
    }


def build_launch_env(series_x: bool, osd: bool = False, res: str | None = None,
                     upscaler: str | None = None, quality: str | None = None,
                     rt: bool = False, hw_rt: bool = False,
                     framegen: bool = False, framegen_frames: int = 2,
                     hdr: bool = False, gsync: bool = False,
                     scoped_barriers: bool = False,
                     vram_saver: bool = False,
                     high_textures: bool = False,
                     overlay: bool = False,
                     sharpness: float | None = None,
                     monitor: str | None = None,
                     card_mb: int | None = None,
                     ram_mb: int | None = None) -> dict[str, str]:
    """Build the exact per-launch environment for CommandRunner.spawn_play().

    Always passes PLUTO_GUI=1 and PLUTO_NO_NOTIFY=1 (in-app shader loader
    replaces desktop notifications). A chosen resolution preset other than the
    default goes as PLUTO_RES, else the Series X opt-in as PLUTO_NVIDIA_RES;
    an upscaler other than the title's as PLUTO_UPSCALER; PLUTO_OSD=1 only
    when the user turns the in-game frame-rate display on. Opt-in graphics features (`hw_rt`,
    `framegen` / `framegen_frames` 2..4, `hdr`, `gsync`, `scoped_barriers`,
    `vram_saver`) are only injected when explicitly requested by the user.

    `quality` (gui/quality.py): "auto" sends no tier (run.sh's own default,
    and builds that refuse an explicit tier still start); a tier sends
    PLUTO_QUALITY=<tier>; "custom" sends PLUTO_QUALITY=off. The page's own
    resolution and upscaler are sent in every case where they differ from the
    defaults, because a tier is a set of defaults and presets.sh keeps an
    explicit value. None keeps the behaviour from before the quality choice.
    """
    env = {"PLUTO_GUI": "1", "PLUTO_NO_NOTIFY": "1"}
    if hw_rt:
        # Verified Hardware DXR S2 (pluto-nvidia-rt, Patch 19, /).
        env["PLUTO_BUILD"] = "pluto-nvidia-rt"
        env["PLUTO_RT"] = "1"
        env["PLUTO_RT_HOST_AS"] = "3"
        env["PLUTO_RT_RAY_QUERY"] = "1"
        env["PLUTO_BVH_BUILDER"] = "0"
    elif rt:
        # Opt-in legacy software ray tracing (PLUTO_RT=1 in run.sh).
        env["PLUTO_RT"] = "1"
    if framegen:
        if framegen_frames not in FRAMEGEN_VALID_FRAMES:
            raise ValueError(f"unknown framegen multiplier: {framegen_frames} (expected 2, 3, or 4)")
        env["PLUTO_FRAMEGEN"] = "1"
        if framegen_frames != 2:
            env["PLUTO_FRAMEGEN_FRAMES"] = str(framegen_frames)
    if hdr:
        env.setdefault("PLUTO_BUILD", "pluto-nvidia-rt")
        env["PLUTO_HDR"] = "1"
    if gsync:
        env["PLUTO_GSYNC"] = "1"
    if scoped_barriers:
        env.setdefault("PLUTO_BUILD", "pluto-nvidia-rt")
        env["PLUTO_BARRIER_GROUPS_SCOPED"] = "1"
        env["PLUTO_SYNC_CACHE_SKIP"] = "1"
    if vram_saver:
        # Patch 28 shared code table (-0.85 GB at 4K, -2.8 GB at 720p) + 12 GB allocation
        # profile + Patch 22 RTAS LRU + Patch 23 Series X
        # stream-budget clamp + Patch 24 DLSS-G save-switch reset + Patch 25
        # idle target eviction + Patch 27 active texture-slab ceiling (2.8 GB;
        # 2.2 GB at 4K) &
        # lazy depth twins + Patch 31 decoupled staging/PC texture pooling &
        # 1 GB IN_PC cap + Patch 32 128 MB send-spare cap.
        # The console memory profile follows the resolution the player picked,
        # not the quality menu. It used to be skipped unless the quality was
        # Custom, so Auto -- the default -- ran with no texture slab, no stream
        # budget and no target reserve at all, at any resolution.
        effective_res = res
        if effective_res is None and series_x:
            effective_res = "1440"
        is_series_x = effective_res is not None and preset_console(effective_res) == "series-x"
        env.setdefault("PLUTO_BUILD", "pluto-nvidia-rt")
        # The engine side is the same on every card: shared shader code table,
        # one staging pool, lazy depth twins, in-place windows.
        env["PLUTO_SHADER_CODE_TABLE_SHARED"] = "1"
        env["PLUTO_CARD_WINDOWS_MB"] = "0"
        # The memory side is sized to the card in front of the player, not to
        # the 12 GB one this project measures on.
        memory = memory_profile(card_mb, effective_res)
        if not is_series_x:
            # Series S never carried a texture slab or an explicit target
            # reserve in the GUI: the runtime floor and run.sh's own defaults
            # are what has been tested there.
            memory.pop("PLUTO_TEXTURE_BUDGET_MB", None)
            memory.pop("PLUTO_CARD_ROOM_FOR_TARGETS_MB", None)
        env.update(memory)
        # Paired run: 4/3 against 16/12 cut the VRAM peak by 1.65 GB
        # (11.7 -> 10.0 GB), lifted p10 real fps 7.1 -> 21.2 and cut >100 ms
        # windows by 74%. The higher budgets were buying texture arrival at the
        # price of the card filling and spilling.
        env["PLUTO_TEXTURE_STAGE_MS"] = "4"
        env["PLUTO_EARLY_TEXTURES_MS"] = "3"
        env["PLUTO_DYNAMIC_SLOTS"] = "491520"
        env["PLUTO_DEPTH_TWINS"] = "lazy"
        # The card reading the title's own memory where it lies instead of a
        # copy of it (three interleaved pairs: -7.2, -4.3, -4.8 ms;
        # 72 windows / 344 MB placed). The cap bounds the title pages it holds
        # GPU-visible, so it follows the card and the PC's RAM rather than the
        # 12 GB reference box: 8 GB only where both are large, half the card
        # below 12 GB, and never more than a quarter of RAM.
        inplace_cap = 8192 if (card_mb or 0) >= 11000 else 4096
        if card_mb and card_mb < 11000:
            inplace_cap = max(1024, card_mb // 2)
        if ram_mb:
            inplace_cap = min(inplace_cap, max(1024, ram_mb // 4))
        env["PLUTO_INPLACE"] = "1"
        env["PLUTO_INPLACE_MB"] = str(inplace_cap)
        env["PLUTO_STAGING_POOL"] = "1"
        env["PLUTO_PC_TEXTURE_POOL"] = "1"
        env["PLUTO_IN_PC_BUDGET_MB"] = "1024"
        env["PLUTO_SEND_SPARE_MB"] = "128"
        if hw_rt:
            env["PLUTO_RT_HOST_AS_LRU"] = "1"
        if is_series_x:
            env["PLUTO_STREAM_BUDGET_MB"] = "4200"
            # 2,200 at 1440p is the arm that measured clean with 3.34 GB of
            # the card still free (1080->1440, DLSS Performance, 3x frame
            # generation, HDR, 0 faults). The later 3,200 bump spent that
            # headroom on slab; at a character switch the card then had none,
            # DLSS reported out of VRAM and textures churned. The free card is
            # the burst buffer, not waste, so the measured 2,200 is back.
            # 4K keeps 2,200, the ceiling the cliff was measured with.
            # (the slab comes from memory_profile above)
            env["PLUTO_TEXTURE_BUDGET_SWEEP"] = "1"
            env["PLUTO_TARGET_EVICT"] = "1"
            env["PLUTO_SHOW_AFTER"] = "1"  # grey neutral for fresh slots, not null/black
            if effective_res in ("1440", "1080-1440"):
                env["PLUTO_1440P_LEGACY_UI"] = "1"
            # Both 1440 presets: the runtime's own default here is 3,072, so
            # native 1440 was reserving 1,024 MB more than the 1440p arm that
            # measured, and that reserve is the difference between the
            # profile fitting its admission line and not.
            # (the target reserve comes from memory_profile, sized to the card)
        if framegen:
            env["PLUTO_FRAMEGEN_STALL_RESET_MS"] = "2500"
            # The reset releases DLSS-G's resources; the next on can then take
            # the null read that crashed the 2026-12-11 run (nvngx_dlssg read
            # 0x78, 2 min after an off/on at 08:48:34). The hold keeps the
            # resources through the stall and asks for the options again on the
            # first fresh frame.
            env["PLUTO_FRAMEGEN_STALL_HOLD"] = "1"
    if overlay:
        # The runtime's own in-game settings panel (F10): the frame-rate line,
        # the frame-generation multiplier, DLSS sharpness, the texture ceiling,
        # the title's stream budget and textures in the PC's memory. Everything
        # it changes takes effect without a restart, and is written to the file
        # below so the next launch starts from it.
        env["PLUTO_OVERLAY"] = "1"
        console = "series-x" if series_x else "series-s"
        panel_path = panel_choices_path(console)
        env["PLUTO_PANEL_FILE"] = panel_choices_file(console)
        try:
            panel_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass  # the panel then simply does not remember; the launch still works

        def panel_options(path: Path) -> dict[str, str]:
            options = read_panel_choices(path)
            if not framegen:
                options.pop("PLUTO_FRAMEGEN_FRAMES", None)
            return options

        remembered = panel_options(panel_path)
        if not panel_path.is_file():
            # One-time migration from the shared file, so an upgrade keeps the
            # choices the panel last made. Once this console writes its own
            # file, the shared one is no longer consulted.
            remembered = {**panel_options(PANEL_CHOICES), **remembered}
        for name, value in remembered.items():
            # The launcher's own profile wins: what the panel remembered is for
            # the launches that do not come from this window (./play.sh).
            env.setdefault(name, value)
    if high_textures:
        # Owner report 2026-12-10: cloth read soft and textures popped to a
        # stand-in. The launcher's 1024 px cap (run.sh TEXTURE_MAX) is the
        # softness; NO_WAIT showing the stand-in is the pop-in; and with RT
        # off the filled reflections can read green. Raise the cap to 2K
        # (not every level, which is what overruns 12 GB), let a texture
        # that has no card room land in PC memory instead of waiting, and
        # turn the reflection fill off. Shirt is the jacket; the trade is
        # VRAM/RAM, so it stays an opt-in and is not implied by vram_saver.
        env["PLUTO_TEXTURE_MAX"] = "2048"
        env["PLUTO_TEXTURES_IN_PC"] = "1"
        env["PLUTO_AMBIENT_SPECULAR"] = "0"
    if quality is not None:
        from .quality import QUALITY_IDS
        if quality not in QUALITY_IDS:
            raise ValueError(f"unknown quality choice: {quality}")
        # A tier is a set of defaults, not an override: presets.sh fills a
        # value only when the launcher did not send one. The page's own
        # resolution and upscaler therefore still go out below, so the game
        # can never draw a different resolution than the window shows.
        if quality == "custom":
            env["PLUTO_QUALITY"] = "off"
        elif quality != "auto":
            env["PLUTO_QUALITY"] = quality
    if res is not None and res != DEFAULT_RES:
        preset_console(res)  # refuse an unknown id
        env["PLUTO_RES"] = res
    elif series_x:
        env["PLUTO_NVIDIA_RES"] = "1440"
    if upscaler is not None and upscaler != DEFAULT_UPSCALER:
        if upscaler not in dict(UPSCALER_PRESETS):
            raise ValueError(f"unknown upscaler preset: {upscaler}")
        env["PLUTO_UPSCALER"] = upscaler
    if monitor:
        # Which display Wine's Wayland driver calls primary, so the game opens
        # on the monitor the player picked rather than KDE's priority 1.
        env["WAYLANDDRV_PRIMARY_MONITOR"] = monitor
    if sharpness is not None and 0.0 <= sharpness <= 1.0 and env.get("PLUTO_UPSCALER", "").startswith("dlss"):
        # The player's own choice, over the mild default: a soft picture is the
        # one complaint this setting answers without a rebuild.
        env["PLUTO_DLSS_SHARPNESS"] = f"{sharpness:.1f}"
    if env.get("PLUTO_UPSCALER", "").startswith("dlss"):
        # Owner report 2026-12-10: at dlss-performance a shirt read soft.
        # DLSS's own sharpening (0..1); 0.4 is the mild setting. A setting in
        # the environment wins, so a soft-picture complaint can be answered
        # without a rebuild (PLUTO_DLSS_SHARPNESS=0.7 ./play.sh).
        if "PLUTO_DLSS_SHARPNESS" not in os.environ:
            env.setdefault("PLUTO_DLSS_SHARPNESS", "0.4")
    if osd:
        env["PLUTO_OSD"] = "1"
    return env


def detect_hardware_summary() -> tuple[str, str]:
    """Read-only hardware summary ``(gpu_label, display_label)`` for the sidebar.

    Safe to call on a background worker thread; never raises.
    """
    gpu_label = ""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            name = parts[0].removeprefix("NVIDIA GeForce ").removeprefix("NVIDIA ")
            if len(parts) > 1 and parts[1].isdigit():
                gb = round(int(parts[1]) / 1024)
                gpu_label = f"{name} · {gb} GB"
            else:
                gpu_label = name
    except (OSError, subprocess.SubprocessError):
        pass
    if not gpu_label:
        vendor = detect_gpu_vendor()
        gpu_label = {"nvidia": "NVIDIA GPU", "amd": "AMD GPU"}.get(vendor, "Graphics adapter")

    display_label = ""
    try:
        proc = subprocess.run(
            ["kscreen-doctor", "-o"],
            capture_output=True, text=True, timeout=3, check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            clean = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout)
            cur_name, prio, vrr, hdr = "", 0, "", ""
            best: tuple[str, str, str] | None = None
            for line in clean.splitlines():
                if line.startswith("Output:"):
                    if cur_name and prio == 1:
                        best = (cur_name, vrr, hdr)
                    toks = line.split()
                    cur_name = toks[2] if len(toks) > 2 else ""
                    prio, vrr, hdr = 0, "", ""
                elif "priority " in line:
                    try:
                        prio = int(line.split("priority", 1)[1].strip().split()[0])
                    except ValueError:
                        pass
                elif "Vrr:" in line:
                    vrr = line.split("Vrr:", 1)[1].strip().split()[0]
                elif "HDR:" in line:
                    hdr = line.split("HDR:", 1)[1].strip().split()[0]
            if cur_name and prio == 1:
                best = (cur_name, vrr, hdr)
            if best:
                out_name, out_vrr, out_hdr = best
                tags = [out_name]
                if out_vrr in ("Automatic", "Always"):
                    tags.append("G-Sync")
                if out_hdr == "enabled":
                    tags.append("HDR")
                display_label = " · ".join(tags)
    except (OSError, subprocess.SubprocessError):
        pass
    return gpu_label, display_label


def compute_launch_state(
    gate: Gate,
    game: GameSelection,
    series_x: bool,
    play_pid: int | None = None,
    warm_pid: int | None = None,
    fullscreen: bool = False,
    hud: bool = False,
    shader_load: ShaderLoadStatus | None = None,
) -> LaunchViewState:
    """Compute every control state and the plain-words status for the Play view.

    The page shows one action slot: Play when idle, else the Stop button,
    whose label says what it stops (the game, or the shader warm).
    ``series_x``, ``fullscreen`` and ``hud`` are already on screen in the
    launch sentence, so the status never repeats them.
    """
    del series_x, fullscreen, hud  # shown by the launch sentence, not repeated
    choose_allowed = gate.allows("set-game") and play_pid is None and warm_pid is None
    setup_allowed = gate.allows("setup") and play_pid is None and warm_pid is None
    options_allowed = play_pid is None and warm_pid is None

    if shader_load is not None and shader_load.active:
        return LaunchViewState(
            state_code="warming",
            play_label=(f"Making shaders · {shader_load.percent}%"
                        if not shader_load.indeterminate else "Checking shaders…"),
            play_enabled=False,
            stop_label=("Skip shaders and play" if shader_load.can_skip_to_game
                        else "Stop making shaders"),
            stop_enabled=True,
            setup_enabled=False,
            choose_enabled=False,
            options_enabled=False,
            status_title=shader_load.headline,
            status_detail=shader_load.detail,
        )

    if play_pid is not None:
        return LaunchViewState(
            state_code="running",
            play_label="Playing",
            play_enabled=False,
            stop_label="Stop game",
            stop_enabled=True,
            setup_enabled=False,
            choose_enabled=False,
            options_enabled=False,
            status_title="Playing",
            # (The settings below are frozen for this launch: the environment
            # was handed to run.sh when Play was pressed.)
            status_detail="Settings apply at the next launch. Quit from the game as usual, or use Stop game.",
        )

    if not gate.allows("play"):
        return LaunchViewState(
            state_code="blocked" if gate.sentinel else "held",
            play_label="Play",
            play_enabled=False,
            stop_label="Stop game",
            stop_enabled=False,
            setup_enabled=setup_allowed,
            choose_enabled=choose_allowed,
            options_enabled=options_allowed,
            status_title="Restart needed" if gate.sentinel else "Play is paused",
            status_detail=gate.reason("play"),
        )

    if warm_pid is not None:
        return LaunchViewState(
            state_code="warming",
            play_label="Making shaders…",
            play_enabled=False,
            stop_label="Stop making shaders",
            stop_enabled=True,
            setup_enabled=False,
            choose_enabled=choose_allowed,
            options_enabled=options_allowed,
            status_title="Making shaders…",
            status_detail="Play opens when they are done, or stop them first.",
        )

    if not game.path:
        return LaunchViewState(
            state_code="missing-game",
            play_label="Play",
            play_enabled=False,
            stop_label="Stop game",
            stop_enabled=False,
            setup_enabled=setup_allowed,
            choose_enabled=choose_allowed,
            options_enabled=options_allowed,
            status_title="Choose your game first",
            status_detail="Pick the game's .exe file above.",
        )

    if not game.exists:
        return LaunchViewState(
            state_code="missing-game",
            play_label="Play",
            play_enabled=False,
            stop_label="Stop game",
            stop_enabled=False,
            setup_enabled=setup_allowed,
            choose_enabled=choose_allowed,
            options_enabled=options_allowed,
            status_title="Can't find the game",
            status_detail=f"Nothing is at {game.path} any more. Find it again above.",
        )

    return LaunchViewState(
        state_code="ready",
        play_label="Play",
        play_enabled=True,
        stop_label="Stop game",
        stop_enabled=False,
        setup_enabled=setup_allowed,
        choose_enabled=choose_allowed,
        options_enabled=options_allowed,
        status_title="Ready",
        status_detail="",
    )


# ---- How a launch ended, in plain words ------------------------------------

_LAUNCHER_PREFIXES = ("play.sh: ", "run.sh: ")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def strip_ansi(text: str) -> str:
    """Terminal colour and cursor codes out, so a log reads as text."""
    return _ANSI.sub("", text)


def read_play_alert(env: Mapping[str, str] | None = None, max_chars: int = 240) -> str:
    """The latest warning play.sh wrote for this launch, "" when there is none.

    play.sh truncates this file at launch and appends every alarm as plain
    words. It belongs beside play.log in the state folder the GUI polls, so a
    hang or a driver fault is visible in the window and not only in gui.log.
    """
    try:
        text = (state_dir(env) / "play-alert.txt").read_text(errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in strip_ansi(text).splitlines() if line.strip()]
    if not lines:
        return ""
    latest = lines[-1]
    return latest if len(latest) <= max_chars else latest[:max_chars - 1].rstrip() + "…"
_STOP_CODES = frozenset({130, 143, -2, -15})  # SIGINT / SIGTERM, as exit or signal


@dataclass(frozen=True)
class ExitReport:
    kind: str    # "error" or "info"
    title: str
    detail: str


def gui_log_path(env: Mapping[str, str] | None = None) -> Path:
    """Where scripts/pluto-gui.sh sends the launcher's stderr (play.sh's too)."""
    environ = os.environ if env is None else env
    xdg = environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local" / "state")
    return base / "pluto-launcher" / "gui.log"


def log_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def read_log_since(path: Path, offset: int, limit: int = 65536) -> str:
    """The text a log gained since ``offset`` (the last ``limit`` bytes of it)."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            start = max(offset, size - limit) if size >= offset else max(0, size - limit)
            fh.seek(start)
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def game_presented(path: Path, offset: int = 0) -> bool:
    """Whether the runtime presented a frame since ``offset`` bytes into ``path``.

    The runtime's own host line is "N fps, X ms/frame (..." every few seconds.
    Reading from a launch-time offset means a frame line left by the previous
    session cannot report the new launch as up, and a rotated (smaller) log
    reads from its start because read_log_since falls back to the tail.
    """
    return "ms/frame" in read_log_since(path, offset)


def last_launcher_message(text: str, max_chars: int = 240) -> str:
    """The launcher's own last message, "" when there is none.

    play.sh often says one thing over two prefixed lines ("the game is already
    running." / "close it first ..."), so up to two consecutive ``play.sh:`` /
    ``run.sh:`` lines are kept, plus up to two lower-case lines that continue
    the last one. Toolkit warnings and other tools' lines are left out.
    """
    lines = strip_ansi(text).splitlines()

    def body(line: str) -> str | None:
        prefix = next((p for p in _LAUNCHER_PREFIXES if line.startswith(p)), None)
        return None if prefix is None else line[len(prefix):].strip()

    last = next((i for i in range(len(lines) - 1, -1, -1) if body(lines[i]) is not None), None)
    if last is None:
        return ""
    first = last - 1 if last > 0 and body(lines[last - 1]) is not None else last
    parts = [b[:1].upper() + b[1:] for b in (body(lines[i]) for i in range(first, last + 1)) if b]
    for extra in lines[last + 1:last + 3]:
        extra = extra.strip()
        # A continuation reads on in lower case ("or give its ..."); a toolkit
        # warning or another tool's line does not.
        if not extra[:1].islower():
            break
        parts.append(extra)
    msg = " ".join(parts)
    return msg if len(msg) <= max_chars else msg[:max_chars - 1].rstrip() + "…"


FAULT_HINTS = {
    "13": ("The graphics card faulted (Xid 13)",
           "A shader read outside its memory. With ray tracing on, that is the ray tracing: "
           "start again with DXR off (Graphics)."),
    "109": ("The graphics card reset itself (Xid 109)",
            "The driver lost the card. Memory is the usual cause: turn High Textures off, "
            "or close other programs first."),
    "31": ("The graphics card faulted (Xid 31)",
           "A write outside a buffer. Turn ray tracing off if it is on."),
    "79": ("The graphics card fell off the bus (Xid 79)",
           "The driver lost the card entirely. Reboot before the next run."),
}


MONITORS = re.compile(r"^Output:\s*\d+\s+(\S+)", re.M)


def list_monitors(text: str) -> list[str]:
    """The displays a `kscreen-doctor -o` report names, by output name.

    Only the ones that are connected and enabled: a disabled output is listed
    but the game cannot open on it. Pure, so the parser is tested without a
    session.
    """
    clean = re.sub(r"\x1b\[[0-9;]*m", "", text)
    found: list[str] = []
    block: list[str] = []
    for line in clean.splitlines():
        if line.startswith("Output:"):
            if block and any(b.strip() == "connected" for b in block) and any("enabled" in b for b in block):
                found.append(block[0])
            parts = line.split()
            block = [parts[2]] if len(parts) >= 3 else []
        elif block:
            block.append(line.strip())
    if block and any(b.strip() == "connected" for b in block) and any("enabled" in b for b in block):
        found.append(block[0])
    return found


def read_monitors() -> list[str]:
    """This session's displays, for the picker (empty when KDE cannot say)."""
    try:
        out = subprocess.run(["kscreen-doctor", "-o"], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return list_monitors(out)


def read_ram_mb() -> int | None:
    """This PC's installed memory, in MB (the kernel's own figure)."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


HIGH_TEXTURES_CARD_MB = 11 * 1024
HIGH_TEXTURES_RAM_MB = 24 * 1024


def recommended_profile(card_mb: int | None, ram_mb: int | None) -> dict[str, bool]:
    """The switches the Recommended button sets for this PC.

    The measured 12 GB profile: ray tracing off, the scoped barriers and the
    VRAM headroom on. High Textures only where it fits: the 2K texture cap
    took the working set from 17-18 GB to 26-27 GB, which swaps a
    16 GB machine, so it needs a card of 11 GB or more *and* 24 GB of RAM.
    """
    card = card_mb or 0
    ram = ram_mb or 0
    return {
        "hw_rt": False,
        "scoped_barriers": True,
        "vram_saver": True,
        "high_textures": card >= HIGH_TEXTURES_CARD_MB and ram >= HIGH_TEXTURES_RAM_MB,
    }


def notice_fault(log_tail: str) -> tuple[str, str] | None:
    """The first GPU fault class in a run's last lines, if there was one.

    The runtime and run.sh both write it (`Xid (PCI:...) : 13`); the launcher
    used to show only its own last message, which says nothing about the
    driver.
    """
    for code in ("79", "109", "31", "13"):
        if f"Xid (PCI:" in log_tail and f"): {code}," in log_tail:
            return FAULT_HINTS[code]
    if "Device Removed" in log_tail or "device lost" in log_tail.lower():
        return ("The graphics card was lost", "Reboot before the next run, then try again.")
    return None


def high_textures_warning(ram_mb: int | None) -> str | None:
    """What to say when High Textures is on for a PC that cannot hold it.

    The 2K texture cap took the working set from 17-18 GB to 26-27 GB
    as measured: on a 16 GB machine the run swaps, and the swap is what then
    kills it.
    """
    if ram_mb is None or ram_mb >= HIGH_TEXTURES_RAM_MB:
        return None
    return (f"High Textures needs about 27 GB of RAM; this PC has {ram_mb // 1024} GB, "
            "so the game will swap and stutter. Turn it off unless you add RAM.")


def describe_exit(returncode: int | None, user_stopped: bool,
                  ran_seconds: float = 0.0, message: str = "",
                  fault: tuple[str, str] | None = None) -> ExitReport | None:
    """What the Play page says after the game's process ends.

    Nothing for a clean exit or a Stop the player asked for; an info line for a
    Stop from elsewhere; an error otherwise, with the launcher's last message.
    A GPU fault in the run's own log wins over the message: it names the cause
    and what to change, which the exit code never does.
    """
    if returncode is None or returncode == 0:
        return None
    if user_stopped:
        return None
    if fault is not None:
        return ExitReport("error", fault[0], fault[1])
    if returncode == -9:
        # SIGKILL with no fault line: the kernel or an early-OOM daemon did it.
        # Naming the likely cause is worth more than "an error occurred".
        return ExitReport(
            "error", "The game was killed",
            "Something killed it outright. The usual cause is memory: turn High Textures off, "
            "close other programs, or add RAM. The Logs page has the last lines it wrote.")
    if returncode in _STOP_CODES:
        return ExitReport("info", "The game was stopped", message or "It was stopped outside this window.")
    title = "The game didn't start" if ran_seconds < 20 else "The game closed with an error"
    detail = message or f"The launcher ended with code {returncode}."
    return ExitReport("error", title, detail)
