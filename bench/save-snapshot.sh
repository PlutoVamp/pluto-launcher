#!/usr/bin/env bash
# save-snapshot.sh [dir]: copies the title's saves as they are now (quit the
# game first, after it saved) to dir (default bench/saves-day). bench.sh puts
# them back before every run, so every run starts at the same moment of the
# day. Run it again to take a new one.
set -euo pipefail
S="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$S")"
# shellcheck source=../scripts/config.sh
source "$ROOT/scripts/config.sh"
to="${1:-$S/saves-day}"
if [[ -n "$(game_pids)" ]]; then
    echo "save-snapshot.sh: the game is still running; quit it first" >&2
    exit 1
fi
found=0
for saves in "$(proton_prefix)"/pfx/drive_c/users/*/AppData/Local/pluto/data/*/saves; do
    [[ -d "$saves" ]] || continue
    rm -rf "$to" && cp -a "$saves" "$to"
    found=1
    echo "save-snapshot.sh: $saves -> $to ($(du -sh "$to" | cut -f1))"
done
(( found )) || { echo "save-snapshot.sh: no saves found" >&2; exit 1; }
