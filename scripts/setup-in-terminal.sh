#!/usr/bin/env bash
# Open a terminal and run ./setup.sh in it, so its questions are answered by
# the player rather than by a default Y from a GUI with no stdin.
# The first usable terminal wins; if none is found, say so and run setup.sh
# where the launcher's output already goes rather than silently proceeding.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
printf -v q '%q' "$ROOT"
run="cd $q && ./setup.sh; status=\$?; echo; echo \"Setup finished (exit code \$status).\"; read -r -p 'Press Enter to close this window. '"
for term in konsole gnome-terminal kgx xfce4-terminal kitty alacritty foot xterm; do
    command -v "$term" >/dev/null || continue
    case "$term" in
        gnome-terminal|kgx) exec "$term" -- bash -c "$run" ;;
        kitty|foot)         exec "$term" bash -c "$run" ;;
        *)                  exec "$term" -e bash -c "$run" ;;
    esac
done
notify-send "Pluto Launcher" "No terminal found; setup is running without one. Answer its prompts in the terminal you launched the GUI from." 2>/dev/null || true
exec ./setup.sh
