#!/usr/bin/env bash
# Pluto Launcher's app menu entry: opens a terminal window that runs ../play.sh
# (scripts/install-shortcut.sh). The window shows the game's messages and
# stays open after the game ends, so an error can be read.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"
# The folder quoted for the shell (any character in its name is safe).
printf -v q '%q' "$ROOT"
printf -v qlog '%q' "$PLUTO_STATE_DIR/play.log"
run="echo 'Pluto Launcher: starting the game...'; cd $q && ./play.sh; status=\$?; echo; echo \"The game ended (exit code \$status). Its log:\" $qlog; read -r -p 'Press Enter to close this window. '"
for term in konsole gnome-terminal kgx xfce4-terminal kitty alacritty foot xterm; do
    command -v "$term" >/dev/null || continue
    case "$term" in
        gnome-terminal|kgx) exec "$term" -- bash -c "$run" ;;
        kitty|foot)         exec "$term" bash -c "$run" ;;
        *)                  exec "$term" -e bash -c "$run" ;;
    esac
done
# No terminal found: run it anyway and say so where a desktop shows it.
notify-send "Pluto Launcher" "No terminal program found; starting without one. Log: $PLUTO_STATE_DIR/play.log" 2>/dev/null
exec "$ROOT/play.sh"
