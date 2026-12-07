#!/usr/bin/env bash
# Runs pluto.exe (or another Windows exe) under Proton's Wine on Linux,
# with vkd3d-proton (D3D12) and DXVK (DXGI) from the Proton build.
# See docs/linux-proton.md.
#
#   scripts/proton-run.sh config
#   scripts/proton-run.sh run /path/to/game/<the title's exe> --execute
#
# As cargo's runner (its first argument is the test exe):
#   CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUNNER=$PWD/scripts/proton-run.sh \
#       cargo xwin test --workspace --target x86_64-pc-windows-msvc
#
# Environment:
#   PROTON       a Proton folder (default: the one scripts/proton-viewtree.sh
#                made from Proton - Experimental, else Proton - Experimental
#                from Steam)
#   PREFIX       the Proton prefix to use (default: ~/.local/share/pluto/proton)
#   PLUTO_EXE  the exe to run (default: this checkout's release build)
#   PLUTO_VKD3D_DIR  a folder with another vkd3d-proton's d3d12.dll and
#                d3d12core.dll (default: the one scripts/vkd3d-proton-master.sh
#                fills, when it exists; empty: Proton's own)
#   PLUTO_PROTON_VARIANT  unset: today's Proton; `ntsync`: the separate
#                $PLUTO_DATA/proton-ntsync build (HV7). Missing build fails
#                fast; there is no fallback to proton-viewtree or Steam.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"

# PROTON, else the same Proton with a faster Wine server while it was made
# from Steam's current one (scripts/proton-viewtree.sh), else Steam's.
case "${PLUTO_PROTON_VARIANT:-}" in
    "")
        # Default path unchanged.
        ;;
    ntsync)
        nt="$PLUTO_DATA/proton-ntsync"
        [[ -x "$nt/files/bin/wine" ]] || {
            echo "proton-run.sh: PLUTO_PROTON_VARIANT=ntsync needs $nt/files/bin/wine" >&2
            echo "proton-run.sh: run scripts/proton-ntsync.sh; refusing to fall back to another Proton" >&2
            exit 2
        }
        PROTON="$nt"
        ;;
    *)
        echo "proton-run.sh: unknown PLUTO_PROTON_VARIANT '${PLUTO_PROTON_VARIANT}' (only ntsync)" >&2
        exit 2
        ;;
esac
if [[ -z "${PROTON:-}" ]]; then
    PROTON="$(proton_dir || true)"
    if [[ -n "$PROTON" && "$PROTON" != "$PLUTO_DATA/proton-viewtree" && -n "$(viewtree_made)" ]]; then
        echo "proton-run.sh: Proton Experimental changed since the faster Wine server was made;" \
             "run ./update.sh (Steam's Proton is used meanwhile)" >&2
    fi
fi
if [[ -z "${PROTON:-}" || ! -x "$PROTON/files/bin/wine" ]]; then
    echo "Proton not found: install Proton Experimental in Steam or set PROTON" >&2
    exit 1
fi
PREFIX="$(proton_prefix)"

# First run: let Proton build the prefix (it installs vkd3d-proton and DXVK).
if [[ ! -f "$PREFIX/pfx/system.reg" ]]; then
    mkdir -p "$PREFIX"
    STEAM_COMPAT_DATA_PATH="$PREFIX" \
    STEAM_COMPAT_CLIENT_INSTALL_PATH="${STEAM_COMPAT_CLIENT_INSTALL_PATH:-$HOME/.steam/steam}" \
    SteamAppId=0 SteamGameId=0 \
        python3 "$PROTON/proton" run cmd /c exit >/dev/null 2>&1 || true
fi

export WINEPREFIX="$PREFIX/pfx"
export WINEDLLOVERRIDES="d3d12,d3d12core,dxgi,d3d11,d3d10core=n,b;${WINEDLLOVERRIDES:-}"
export WINEDEBUG="${WINEDEBUG:--all}"
export WINEFSYNC=1
# vkd3d-proton's pipeline cache, out of the working directory.
export VKD3D_SHADER_CACHE_PATH="${VKD3D_SHADER_CACHE_PATH:-$PREFIX/vkd3d-cache}"
mkdir -p "$VKD3D_SHADER_CACHE_PATH"

# Crashes print a backtrace in the terminal instead of opening Wine's dialog.
if [[ ! -f "$PREFIX/.no-crash-dialog" ]]; then
    env -u DISPLAY -u WAYLAND_DISPLAY "$PROTON/files/bin/wine" reg add 'HKCU\Software\Wine\WineDbg' \
        /v ShowCrashDialog /t REG_DWORD /d 0 /f >/dev/null 2>&1 && touch "$PREFIX/.no-crash-dialog"
fi

# Pads Wine would show as raw HID devices (a DualSense) go through SDL
# instead and show as XInput pads, the kind the runtime reads. Wine's HID bus
# reads this when it starts, so the Wine server is let go first.
if [[ ! -f "$PREFIX/.pads-as-xinput" ]]; then
    env -u DISPLAY -u WAYLAND_DISPLAY "$PROTON/files/bin/wine" reg add 'HKLM\System\CurrentControlSet\Services\winebus' \
        /v DisableHidraw /t REG_DWORD /d 1 /f >/dev/null 2>&1 && touch "$PREFIX/.pads-as-xinput"
    timeout 30 "$PROTON/files/bin/wineserver" -w ||
        echo "proton-run.sh: pads show as XInput once every program in $PREFIX has exited" >&2
fi

WINE="$PROTON/files/bin/wine"
if [[ -n "${PLUTO_EXE:-}" ]]; then
    set -- "$PLUTO_EXE" "$@"
elif [[ "${1:-}" != *.exe || ! -f "${1:-}" ]]; then
    set -- "$ROOT/target/x86_64-pc-windows-msvc/release/pluto.exe" "$@"
fi

# Another vkd3d-proton (scripts/vkd3d-proton-master.sh), put next to the exe,
# where Wine looks first: PLUTO_VKD3D_DIR, else the folder that script
# fills when it exists. A copy left there earlier goes when neither is set.
vkd3d="${PLUTO_VKD3D_DIR-$PLUTO_DATA/vkd3d-proton}"
here="$(dirname "$1")"
if [[ -n "$vkd3d" && -f "$vkd3d/d3d12core.dll" ]]; then
    for dll in d3d12.dll d3d12core.dll; do
        cmp -s "$vkd3d/$dll" "$here/$dll" || install -m 644 "$vkd3d/$dll" "$here/"
    done
    echo "$vkd3d" >"$here/.vkd3d-proton"
elif [[ -f "$here/.vkd3d-proton" ]]; then
    rm -f "${here:?}/d3d12.dll" "${here:?}/d3d12core.dll" "${here:?}/.vkd3d-proton"
fi
# The vkd3d-proton version goes into the runtime's warm fingerprint (patch 40):
# its dxil-spirv shapes the pipelines the driver caches, so a new one makes
# them again. Proton's own version only when its bundled vkd3d-proton is
# the one used: with ours (pinned, next to the exe) a Proton update (Steam
# updates Experimental every week or two; the faster Wine server switches
# between it and Steam's) changes no pipeline, and would only have every
# pipeline (~86,000) made again. PLUTO_PROTON_VERSION set by hand: kept.
export PLUTO_VKD3D_VERSION="${PLUTO_VKD3D_VERSION:-$(vkd3d_version_tag "$vkd3d")}"
if [[ "$PLUTO_VKD3D_VERSION" == proton ]]; then
    export PLUTO_PROTON_VERSION="${PLUTO_PROTON_VERSION:-$(proton_version_tag "$PROTON")}"
fi
exec "$WINE" "$@"
