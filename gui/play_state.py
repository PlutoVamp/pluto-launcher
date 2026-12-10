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
    ("720-1080", "1080p, drawn at 720p (Series S)", "series-s"),
    ("1080", "1080p, drawn at 1080p (Series S)", "series-s"),
    ("1080-1440", "1440p, drawn at 1080p (Series X)", "series-x"),
    ("1440", "1440p, drawn at 1440p (Series X)", "series-x"),
    ("4k", "4K, detail set by the upscaler (Series X)", "series-x"),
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


def build_launch_env(series_x: bool, osd: bool = False, res: str | None = None,
                     upscaler: str | None = None, quality: str | None = None,
                     rt: bool = False, hw_rt: bool = False,
                     framegen: bool = False, framegen_frames: int = 2,
                     hdr: bool = False, gsync: bool = False,
                     scoped_barriers: bool = False,
                     vram_saver: bool = False,
                     high_textures: bool = False) -> dict[str, str]:
    """Build the exact per-launch environment for CommandRunner.spawn_play().

    Always passes PLUTO_GUI=1 and PLUTO_NO_NOTIFY=1 (in-app shader loader
    replaces desktop notifications). A chosen resolution preset other than the
    default goes as PLUTO_RES, else the Series X opt-in as PLUTO_NVIDIA_RES;
    an upscaler other than the title's as PLUTO_UPSCALER; PLUTO_OSD=1 only
    when the user turns the in-game frame-rate display on. Opt-in graphics features (`hw_rt`,
    `framegen` / `framegen_frames` 2..4, `hdr`, `gsync`, `scoped_barriers`,
    `vram_saver`) are only injected when explicitly requested by the user.

    `quality` (gui/quality.py): "auto" sends nothing (run.sh's own default,
    and builds that refuse an explicit tier still start); a tier sends
    PLUTO_QUALITY=<tier> and no resolution or upscaler (the tier decides);
    "custom" sends PLUTO_QUALITY=off plus the chosen resolution and upscaler.
    None keeps the behaviour from before the quality choice existed.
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
        # Patch 28 shared code table (-2.5 GB VRAM, ) + 12 GB allocation
        # profile + Patch 22 RTAS LRU + Patch 23 Series X
        # stream-budget clamp + Patch 24 DLSS-G save-switch reset + Patch 25
        # idle target eviction + Patch 27 active 2.2 GB texture-slab ceiling &
        # lazy depth twins + Patch 31 decoupled staging/PC texture pooling &
        # 1 GB IN_PC cap + Patch 32 128 MB send-spare cap.
        effective_res = None
        if quality in (None, "custom"):
            if res is not None:
                effective_res = res
            elif series_x:
                effective_res = "1440"
        is_series_x = effective_res is not None and preset_console(effective_res) == "series-x"
        env.setdefault("PLUTO_BUILD", "pluto-nvidia-rt")
        env["PLUTO_SHADER_CODE_TABLE_SHARED"] = "1"
        env["PLUTO_VRAM_BUDGET_MB"] = "9200"
        env["PLUTO_CARD_WINDOWS_MB"] = "0"
        env["PLUTO_WINDOWS_BAR_MB"] = "512" if is_series_x else "1024"
        env["PLUTO_CARD_BUFFERS_MB"] = "1024"
        env["PLUTO_TEXTURE_STAGE_MS"] = "16"
        env["PLUTO_EARLY_TEXTURES_MS"] = "12"
        env["PLUTO_DYNAMIC_SLOTS"] = "491520"
        env["PLUTO_DEPTH_TWINS"] = "lazy"
        env["PLUTO_STAGING_POOL"] = "1"
        env["PLUTO_PC_TEXTURE_POOL"] = "1"
        env["PLUTO_IN_PC_BUDGET_MB"] = "1024"
        env["PLUTO_SEND_SPARE_MB"] = "128"
        if hw_rt:
            env["PLUTO_RT_HOST_AS_LRU"] = "1"
        if is_series_x:
            env["PLUTO_STREAM_BUDGET_MB"] = "3000"
            env["PLUTO_TEXTURE_BUDGET_MB"] = "2200"
            env["PLUTO_TEXTURE_BUDGET_SWEEP"] = "1"
            env["PLUTO_TARGET_EVICT"] = "1"
            env["PLUTO_SHOW_AFTER"] = "1"  # grey neutral for fresh slots, not null/black
            if effective_res in ("1440", "1080-1440"):
                env["PLUTO_1440P_LEGACY_UI"] = "1"
            if effective_res == "1080-1440":
                env["PLUTO_CARD_ROOM_FOR_TARGETS_MB"] = "2048"
        if framegen:
            env["PLUTO_FRAMEGEN_STALL_RESET_MS"] = "2500"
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
        if quality != "custom":
            if quality != "auto":
                env["PLUTO_QUALITY"] = quality
            if osd:
                env["PLUTO_OSD"] = "1"
            return env
        env["PLUTO_QUALITY"] = "off"
    if res is not None and res != DEFAULT_RES:
        preset_console(res)  # refuse an unknown id
        env["PLUTO_RES"] = res
    elif series_x:
        env["PLUTO_NVIDIA_RES"] = "1440"
    if upscaler is not None and upscaler != DEFAULT_UPSCALER:
        if upscaler not in dict(UPSCALER_PRESETS):
            raise ValueError(f"unknown upscaler preset: {upscaler}")
        env["PLUTO_UPSCALER"] = upscaler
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
            status_detail="Quit from the game as usual, or use Stop game.",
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


def describe_exit(returncode: int | None, user_stopped: bool,
                  ran_seconds: float = 0.0, message: str = "") -> ExitReport | None:
    """What the Play page says after the game's process ends.

    Nothing for a clean exit or a Stop the player asked for; an info line for a
    stop from elsewhere; an error otherwise, with the launcher's last message.
    """
    if returncode is None or returncode == 0:
        return None
    if user_stopped:
        return None
    if returncode in _STOP_CODES:
        return ExitReport("info", "The game was stopped", message or "It was stopped outside this window.")
    title = "The game didn't start" if ran_seconds < 20 else "The game closed with an error"
    detail = message or f"The launcher ended with code {returncode}."
    return ExitReport("error", title, detail)
