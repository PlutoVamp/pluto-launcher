#!/usr/bin/env bash
# update.sh: Pluto Launcher's updater. Brings the pieces up to date, only
# when you run it.
#
#   ./update.sh            this repository (git pull), and the faster Wine
#                          server again if Steam has updated Proton Experimental
#   ./update.sh --vkd3d    also vkd3d-proton again: the pinned, tested build
#                          (scripts/vkd3d-proton-master.sh), checked; with
#                          VKD3D_PROTON_COMMIT=master the newest instead
#                          (untested combinations can break shaders; the old
#                          one is kept as a backup)
#
# The game layer itself rebuilds on the next start when its patches changed.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"
load_config
bold=$'\e[1m'; off=$'\e[0m'; [[ -t 1 ]] || { bold=; off=; }

printf '%sPluto Launcher: update%s\n\n' "$bold" "$off"
printf '%s1. This repository%s\n' "$bold" "$off"
if git -C "$ROOT" rev-parse --abbrev-ref '@{upstream}' >/dev/null 2>&1; then
    if [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]]; then
        echo "  You have local changes; not pulling (git stash, then run this again)."
    else
        git -C "$ROOT" pull --ff-only
    fi
else
    echo "  This branch follows no remote branch; skipped."
fi

# Steps 2 and 3 replace files the game runs from: not while it runs.
busy=0
if game_running; then
    busy=1
    printf '\n  The game (or ./play.sh --warm) is running: Proton and vkd3d-proton are\n'
    printf '  left as they are. Close it (or ./play.sh --stop) and run this again.\n'
fi

printf '\n%s2. Proton with the faster Wine server%s\n' "$bold" "$off"
if (( busy )); then
    echo "  Skipped: the game is running."
elif [[ -n "${PROTON:-}" ]]; then
    echo "  The config names its own Proton ($PROTON): left alone."
    echo "  To use one that updates with Steam's: remove the PROTON= line from"
    echo "  $PLUTO_CONFIG and run this again."
elif ! stock=$(steam_proton); then
    echo "  Proton Experimental is not installed in Steam."
else
    have=$(viewtree_made)
    now=$(proton_version "$stock")
    if [[ "$have" == "$now" ]]; then
        echo "  Up to date ($now)."
    else
        echo "  Steam's Proton is $now; the faster one was made from ${have:-nothing}. Rebuilding (10-20 minutes)..."
        "$ROOT/scripts/proton-viewtree.sh" && echo "  Done."
    fi
fi

printf '\n%s3. vkd3d-proton%s\n' "$bold" "$off"
dir="${PLUTO_VKD3D_DIR:-$PLUTO_DATA/vkd3d-proton}"
echo "  In use: $dir ($(cut -c1-12 "$dir/.commit" 2>/dev/null || echo "version unknown"))"
if [[ "${1:-}" == --vkd3d ]] && (( busy )); then
    echo "  Skipped: the game is running."
elif [[ "${1:-}" == --vkd3d ]]; then
    std="$PLUTO_DATA/vkd3d-proton"
    [[ -d "$std" ]] && rm -rf "$std.previous" && cp -a "$std" "$std.previous" && echo "  Backup: $std.previous"
    if new=$("$ROOT/scripts/vkd3d-proton-master.sh"); then
        save_config PLUTO_VKD3D_DIR "$new"
        echo "  Now: $new ($(cut -c1-12 "$new/.commit" 2>/dev/null))"
        echo "  If the game misbehaves, go back: rm -rf '$std' && mv '$std.previous' '$std'"
    fi
else
    echo "  Kept as it is (./update.sh --vkd3d: the pinned build again; VKD3D_PROTON_COMMIT=master ./update.sh --vkd3d: the newest)."
fi
