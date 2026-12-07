#!/usr/bin/env bash
# Display a log with the internal runtime name aliased to Pluto.
# The file on disk is never modified; gates and evidence keep the raw log.
#   scripts/log-view.sh ~/.local/state/pluto-launcher/play.log
set -euo pipefail
for f in "$@"; do
    [[ -f "$f" ]] || { echo "log-view: no such file: $f" >&2; exit 2; }
    sed -E 's/VIctory/Pluto/g; s/Victory/Pluto/g; s/victory/pluto/g; s/VICTORY/PLUTO/g' "$f"
done
