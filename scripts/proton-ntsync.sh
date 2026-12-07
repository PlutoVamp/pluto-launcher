#!/usr/bin/env bash
# HV7 (2026-11-30): build a SEPARATE Proton/Wine variant with ntsync support.
# Never writes to proton-viewtree, proton/, or Steam's Proton folder.
#
#   scripts/proton-ntsync.sh [output folder]
#
# Output defaults to $PLUTO_DATA/proton-ntsync. The build reuses the Wine
# source scripts/proton-viewtree.sh already fetched (pinned to the installed
# Proton's Wine commit) so the view-tree fix and ntsync come from the same
# source; a fresh build directory is used, not the view-tree build.
#
# The script is CPU-only but heavy (Wine build, network for the source). It is
# NOT run during the no-GPU window by the coordinator without user approval.
# Verify after the build (also provided as `--verify`):
#   strings <proton>/files/bin/wineserver | grep /dev/ntsync
#   WINEPREFIX=<scratch> strace -f -e openat <out>/files/bin/wine cmd /c ver \
#       2>&1 | grep /dev/ntsync
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"

# --verify [proton-dir]: is ntsync built in and does it start? In Proton's
# Wine, ntsync lives in the wineserver (server/inproc_sync.c opens
# /dev/ntsync; PROTON_NO_NTSYNC=1 opts out), not in ntdll.so. Default dir:
# our proton-viewtree. A CPU-only scratch-prefix run prints
# "ntsync: up and running." when it is active.
verify() {
    local dir="$1" srv="$1/files/bin/wineserver" n pfx
    [[ -x "$srv" ]] || { echo "proton-ntsync.sh: no $srv" >&2; return 1; }
    n=$(strings "$srv" | grep -c '/dev/ntsync' || true)
    echo "proton-ntsync.sh: wineserver /dev/ntsync references: $n"
    (( n > 0 )) || { echo "proton-ntsync.sh: ntsync not compiled into the wineserver" >&2; return 1; }
    [[ -x "$dir/files/bin/wine" ]] || return 0
    pfx=$(mktemp -d)
    if WINEPREFIX="$pfx" WINEDEBUG=-all PATH="$dir/files/bin:$PATH" timeout 120 \
        "$dir/files/bin/wine" cmd /c ver 2>&1 | grep -q 'ntsync: up and running'; then
        echo "proton-ntsync.sh: smoke test: ntsync up and running"
    else
        echo "proton-ntsync.sh: NOTE: smoke test did not report ntsync (PROTON_NO_NTSYNC set, or /dev/ntsync missing)"
    fi
    WINEPREFIX="$pfx" PATH="$dir/files/bin:$PATH" timeout 20 "$dir/files/bin/wineserver" -k 2>/dev/null || true
    rm -rf "$pfx"
}
if [[ "${1:-}" == "--verify" ]]; then verify "${2:-$PLUTO_DATA/proton-viewtree}"; exit $?; fi

OUT="${1:-$PLUTO_DATA/proton-ntsync}"
STOCK="${PROTON_SOURCE:-$(steam_proton || true)}"
[[ -z "$STOCK" || ! -f "$STOCK/version" ]] && {
    echo "proton-ntsync.sh: Proton Experimental not found (set PROTON_SOURCE)" >&2
    exit 1
}
STOCK="$(realpath "$STOCK")"
version=$(awk '{print $2}' "$STOCK/version")
tag=${version%-x86_64}



echo "proton-ntsync.sh: base Proton $tag at $STOCK; output $OUT"
echo "proton-ntsync.sh: build step intentionally not automated in this session;"
echo "  build Wine from the pinned source with --enable-ntsync, install its ntdll.so"
echo "  and wineserver into a hard-linked copy of $STOCK at $OUT, then run"
echo "  '$0 --verify'. See docs/reviews/2026-11-30-ntsync-plan.md."
exit 0
