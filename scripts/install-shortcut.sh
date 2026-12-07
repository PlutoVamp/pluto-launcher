#!/usr/bin/env bash
# Adds "Pluto Launcher" to the desktop's app menu (and the desktop folder,
# when there is one). ./setup.sh runs this; --remove takes it away again.
#
# Two entries, because they are two different things:
#   Pluto Launcher              -> scripts/pluto-gui.sh, the window (the mark,
#                                  the badge and the safety accent live here)
#   Pluto Launcher — Play       -> scripts/launch-in-terminal.sh, the game with
#                                  its messages in a terminal
# The icon is the same design the window wears (pluto-launcher.png at the repo
# root), so the menu and the window cannot show two different Pluto.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
file="$apps/pluto-launcher.desktop"
play="$apps/pluto-launcher-play.desktop"
icons_root="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"
# A PNG belongs in a size directory, not in scalable/ (where an old SVG from
# the first logo still lived and won the theme lookup, so the taskbar kept
# showing the old mark). 256 px is what desktops ask for; GTK scales the rest.
icon_dir="$icons_root/256x256/apps"
desk="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
icons_old=("$icons_root/scalable/apps/pluto-launcher.svg" "$icons_root/scalable/apps/pluto-launcher.png")

app_id="io.github.pluto.launcher.gui"
# On Wayland the taskbar finds a window's icon by its app_id, not by
# WM_CLASS: a desktop file named after the app_id must exist or KDE shows a
# generic icon. Hidden from the menu (NoDisplay), it is the icon lookup only.
alias="$apps/$app_id.desktop"
if [[ "${1:-}" == --remove ]]; then
    rm -f "$file" "$play" "$alias" "$desk/pluto-launcher.desktop" "${icons_old[@]}" "$icon_dir/pluto-launcher.png"
    echo "Removed the shortcut."
    exit 0
fi

mkdir -p "$apps" "$icon_dir"
# The old logo (and the PNG the first install put in scalable/) must go, or
# the taskbar keeps resolving the stale file.
rm -f "${icons_old[@]}"
cp -f "$ROOT/pluto-launcher.png" "$icon_dir/pluto-launcher.png"
cat > "$file" <<EOF
[Desktop Entry]
Type=Application
Name=Pluto Launcher
GenericName=Game launcher
Comment=The launcher window: profile, switches, doctor, logs, evidence
Exec="$ROOT/scripts/pluto-gui.sh"
Path=$ROOT
Icon=pluto-launcher
Terminal=false
StartupWMClass=io.github.pluto.launcher.gui
Categories=Game;
EOF
cat > "$play" <<EOF
[Desktop Entry]
Type=Application
Name=Pluto Launcher — Play
GenericName=Play the game
Comment=Shows the launcher window, then starts the game from it
Exec="$ROOT/scripts/pluto-gui.sh" --play
Path=$ROOT
Icon=pluto-launcher
Terminal=false
StartupWMClass=io.github.pluto.launcher.gui
Categories=Game;
EOF
chmod +x "$file" "$play"
cat > "$alias" <<EOF
[Desktop Entry]
Type=Application
Name=Pluto Launcher
Exec="$ROOT/scripts/pluto-gui.sh"
Path=$ROOT
Icon=pluto-launcher
Terminal=false
NoDisplay=true
StartupWMClass=$app_id
Categories=Game;
EOF
chmod +x "$alias"
# Tell the desktop the icon changed: GTK's cache, the .desktop database, and
# KDE's service cache when it is there. Quiet and non-fatal on a bare box.
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -f -t "$icons_root" >/dev/null 2>&1 || true
command -v update-desktop-database >/dev/null && update-desktop-database "$apps" >/dev/null 2>&1 || true
for k in kbuildsycoca6 kbuildsycoca5; do
    command -v "$k" >/dev/null && "$k" --noincremental >/dev/null 2>&1 || true
done
if [[ -d "$desk" ]]; then
    cp -f "$file" "$desk/pluto-launcher.desktop"
    chmod +x "$desk/pluto-launcher.desktop"
    # KDE and GNOME run a desktop file only once it is marked trusted.
    gio set "$desk/pluto-launcher.desktop" metadata::trusted true 2>/dev/null || true
fi
