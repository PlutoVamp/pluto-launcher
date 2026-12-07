"""Allowlisted PLUTO_* config table backed by scripts/config.sh::save_config.

save_config always writes KEY=VALUE (an empty value does
not unset the key) and does not sanitize newlines.  Validate here before
calling it.  Secrets are never read or displayed.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

KEY_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")
SECRET_RE = re.compile(r"TOKEN|KEY|SECRET|PASS", re.I)

# Static allowlist of switches already used by our launcher scripts/patches.
ALLOWLIST: frozenset[str] = frozenset({
    "PLUTO_FRAME_RATE", "PLUTO_NVIDIA_RES", "PLUTO_TEXTURE_MAX",
    "PLUTO_VRAM_BUDGET_MB", "PLUTO_WINDOWS_BAR_MB", "PLUTO_TEXTURES_IN_PC",
    "PLUTO_CARD_FREE_MB", "PLUTO_POOL_HOLES", "PLUTO_TEXTURE_BLOCK_MB",
    "PLUTO_PC_CONTROLS", "PLUTO_HOST_SIGNATURE_CACHE", "PLUTO_DETILE_PARTIAL",
    "PLUTO_PIPELINE_HITCH_MS", "PLUTO_DYNAMIC_SLOTS", "PLUTO_AMBIENT",
    "PLUTO_GPU_GUARDS", "PLUTO_DLSS", "PLUTO_RT_SHADOWS", "PLUTO_PRELOAD",
    "PLUTO_BACKEND", "PLUTO_PROTON_VARIANT",
    "PLUTO_DISCORD_RPC", "PLUTO_DISCORD_CLIENT_ID",
})


def validate(key: str, value: str) -> tuple[bool, str]:
    if key not in ALLOWLIST or not KEY_RE.match(key):
        return False, "key is not in the allowlist"
    if SECRET_RE.search(key):
        return False, "secret-like keys are never saved"
    if any(c in value for c in "\r\n\x00"):
        return False, "value contains a control character"
    return True, ""


def read_saved(repo: Path) -> dict[str, str]:
    """Read $PLUTO_CONFIG or ~/.config/pluto-launcher/config, verbatim."""
    path = Path(os.environ.get("PLUTO_CONFIG") or
                Path.home() / ".config" / "pluto-launcher" / "config")
    out: dict[str, str] = {}
    try:
        for line in path.read_text(errors="replace").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                if k in ALLOWLIST:
                    out[k] = v
    except OSError:
        pass
    return out


def env_overrides() -> dict[str, str]:
    return {k: os.environ[k] for k in ALLOWLIST if k in os.environ}


def save_argv(key: str, value: str) -> list[str]:
    """Fixed bash -c string, no user interpolation (shell=False at the caller)."""
    ok, why = validate(key, value)
    if not ok:
        raise ValueError(why)
    script = ". ./scripts/config.sh && save_config \"$1\" \"$2\""
    return ["bash", "-c", script, "pluto-gui", key, value]
