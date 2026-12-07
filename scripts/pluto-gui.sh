#!/usr/bin/env bash
# The launcher's window: the GTK front end over the scripts in this repo.
# The app-menu entry ("Pluto Launcher") runs this; scripts/install-shortcut.sh
# installs it. Errors go to the log rather than nowhere, because the entry runs
# without a terminal.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
state="${XDG_STATE_HOME:-$HOME/.local/state}/pluto-launcher"
log="$state/gui.log"
mkdir -p "$state"

if ! python3 -c 'import gi' 2>/dev/null; then
    notify-send -u critical "Pluto Launcher" \
        "PyGObject (python3-gi) is missing; the window cannot open. Log: $log" 2>/dev/null || true
    echo "pluto-gui.sh: python3-gi (PyGObject) is missing" >&2
    exit 1
fi

# The launcher must not render through the GPU: on 620.70.06 a GTK window through
# the driver produced Xid 13 (3D HEIGHT CT Violation, GPC 2-4) and poisoned the
# boot for scoring (2026-12-03T19:18:59Z, 22 kernel lines). Software rendering by
# default; PLUTO_GUI_GL=1 opts back in for a machine where that is safe.
if [[ "${PLUTO_GUI_GL:-0}" != 1 ]]; then
    export GSK_RENDERER="${GSK_RENDERER:-cairo}"
    export LIBGL_ALWAYS_SOFTWARE="${LIBGL_ALWAYS_SOFTWARE:-1}"
fi

cd "$ROOT"
exec python3 -m gui.app "$@" 2>>"$log"
