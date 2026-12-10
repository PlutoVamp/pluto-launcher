#!/usr/bin/env bash
# pluto-title.sh [seconds]: wait for the real Wine game window (never matching
# Pluto Launcher or desktop apps), apply Pluto's structured title, multi-size
# icon, and a dark KWin color scheme, and guard WM_NAME against Wine resets
# using 0%-CPU X11 PropertyChangeMask events until the game exits.
# PLUTO_TITLE_FPS_LOG=<log>: the title also shows the frame rate the runtime
# measured, from that log, once a second (bench.sh sets it to the arm's log).
set -u
wait_s="${1:-120}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# Primary path: python-xlib watcher with strict Wine window filtering +
# zero-CPU event guard against Wine overwriting WM_NAME during startup.
if python3 -c "import Xlib" >/dev/null 2>&1; then
    exec python3 "$ROOT/scripts/pluto-window.py" --watch "$wait_s" \
        ${PLUTO_TITLE_FPS_LOG:+--fps-log "$PLUTO_TITLE_FPS_LOG"}
fi

# Fallback when python-xlib is unavailable: match only the pre-rename title
# ('Americas'), never bare 'Pluto' (which would match Pluto Launcher itself).
fallback_title="$(python3 "$ROOT/scripts/pluto-window.py" --print-title 2>/dev/null || printf '%s' 'Pluto  │  SERIES S · 720p · RT OFF · FG OFF')"
for ((i = 0; i < wait_s; i++)); do
    ids="$(timeout 3 xdotool search --name 'Americas' 2>/dev/null || true)"
    if [[ -n "$ids" ]]; then
        for id in $ids; do
            timeout 3 wmctrl -i -r "$id" -N "$fallback_title" >/dev/null 2>&1 || \
                timeout 3 xdotool set_window --name "$fallback_title" "$id" >/dev/null 2>&1 || true
        done
        exit 0
    fi
    sleep 1
done
echo "pluto-title.sh: no game window after ${wait_s} s" >&2
exit 1
