#!/usr/bin/env bash
# fullscreen.sh [seconds]: find the real Wine game window (never Pluto Launcher),
# apply Pluto's window title, icon, and dark chrome, then make it full screen
# through the window manager (EWMH _NET_WM_STATE_FULLSCREEN; KWin honours it).
# Waits up to [seconds] (default 120) for the window. Exit 1 if none came.
set -u
wait_s="${1:-120}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
fallback_title="$(python3 "$ROOT/scripts/pluto-window.py" --print-title 2>/dev/null || printf '%s' 'Pluto  │  SERIES S · 720p · RT OFF · FG OFF')"

for ((i = 0; i < wait_s; i++)); do
    id="$(python3 "$ROOT/scripts/pluto-window.py" --find --print-id 2>/dev/null || true)"
    if [[ -z "$id" ]]; then
        id="$(timeout 3 xdotool search --name 'Americas' 2>/dev/null | head -n 1 || true)"
    fi
    if [[ -n "$id" ]]; then
        if ! python3 "$ROOT/scripts/pluto-window.py" --id "$id" >/dev/null 2>&1; then
            timeout 3 wmctrl -i -r "$id" -N "$fallback_title" >/dev/null 2>&1 || \
                timeout 3 xdotool set_window --name "$fallback_title" "$id" >/dev/null 2>&1 || true
        fi
        timeout 3 xdotool windowactivate "$id" >/dev/null 2>&1
        timeout 3 xdotool windowstate --add FULLSCREEN "$id" >/dev/null 2>&1
        exit 0
    fi
    sleep 1
done
echo "fullscreen.sh: no Pluto game window after ${wait_s} s" >&2
exit 1
