#!/usr/bin/env bash
# saves.sh: keep the player's own save folder safe without touching the game.
#
#   scripts/saves.sh backup            a timestamped copy into the state dir
#   scripts/saves.sh list              the copies kept, newest first
#   scripts/saves.sh restore [stamp]   put one back (default: the newest)
#
# The copies live under $PLUTO_STATE_DIR/saves/<UTC stamp>/ (PLUTO_SAVES_DIR
# moves that folder) and only the last PLUTO_SAVES_KEEP (default 5) are kept.
# A copy is refused while the game is running: the title writes its saves when
# it closes, so a copy taken then is a half-written one (game_pids, config.sh).
#
# restore keeps what is on disk first (a normal backup) and then replaces each
# save folder from the chosen copy, so a restore never loses a newer save.
#
# Nothing here reads, writes or moves a game file: it copies the save folder
# the title already made under the Proton prefix, and nothing leaves the PC.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"
load_config 2>/dev/null || true

KEEP="${PLUTO_SAVES_KEEP:-5}"
if [[ ! "$KEEP" =~ ^[0-9]+$ ]] || (( KEEP < 1 )); then
    echo "saves.sh: PLUTO_SAVES_KEEP must be a whole number of at least 1 (got '$KEEP')" >&2
    exit 2
fi
BACKUP_ROOT="${PLUTO_SAVES_DIR:-$PLUTO_STATE_DIR/saves}"

usage() {
    echo "usage: scripts/saves.sh backup | list | restore [stamp|latest]" >&2
    exit 2
}

# The title's save folders as the game writes them under the prefix.
save_dirs() {
    local d
    for d in "$(proton_prefix)"/pfx/drive_c/users/*/AppData/Local/pluto/data/*/saves; do
        [[ -d "$d" ]] || continue
        printf '%s\n' "$d"
    done
}

# The backup folder names this script made, oldest first.
stamp_names() {
    local d name
    for d in "$BACKUP_ROOT"/*; do
        [[ -d "$d" ]] || continue
        name=$(basename "$d")
        [[ "$name" =~ ^[0-9]{8}T[0-9]{6}Z(-[0-9]+)?$ ]] || continue
        printf '%s\n' "$name"
    done | sort
}

# Drop the oldest copies beyond KEEP; an optional name is never removed (the
# restore source must survive its own pre-restore backup).
trim() {
    local protect=${1:-}
    local -a names=()
    local name i n
    while IFS= read -r name; do names+=("$name"); done < <(stamp_names)
    n=${#names[@]}
    (( n > KEEP )) || return 0
    for (( i = 0; i < n - KEEP; i++ )); do
        if [[ -n "$protect" && "${names[i]}" == "$protect" ]]; then
            continue
        fi
        rm -rf -- "${BACKUP_ROOT:?}/${names[i]}"
    done
}

# Copy every save folder now; $1 (optional) is a backup name trim must keep.
cmd_backup() {
    local protect=${1:-}
    if [[ -n "$(game_pids)" ]]; then
        echo "saves.sh: the game is running; quit it first (it writes its saves when it closes)" >&2
        return 1
    fi
    local -a dirs=()
    local d
    while IFS= read -r d; do dirs+=("$d"); done < <(save_dirs)
    if (( ${#dirs[@]} == 0 )); then
        echo "saves.sh: no saves found under $(proton_prefix) (start the game once, then try again)" >&2
        return 1
    fi
    local stamp dest n=1 i=0 rel
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    dest="$BACKUP_ROOT/$stamp"
    while [[ -e "$dest" ]]; do
        n=$(( n + 1 ))
        dest="$BACKUP_ROOT/$stamp-$n"
    done
    mkdir -p -- "$dest"
    for d in "${dirs[@]}"; do
        i=$(( i + 1 ))
        rel=${d#"$(proton_prefix)"/}
        if ! cp -a -- "$d" "$dest/$i"; then
            echo "saves.sh: could not copy $d" >&2
            return 1
        fi
        printf '%s\t%s\n' "$i" "$rel" >> "$dest/manifest"
    done
    trim "$protect"
    echo "saves.sh: copied ${#dirs[@]} save folder(s) to $dest"
    echo "saves.sh: keeping the last $KEEP"
}

cmd_list() {
    local d name n=0 files
    while IFS= read -r name; do
        d="$BACKUP_ROOT/$name"
        n=$(( n + 1 ))
        files=$(find "$d" -type f | wc -l)
        printf '%s  %s  %s file(s)\n' "$name" "$(du -sh "$d" | cut -f1)" "$files"
    done < <(stamp_names | sort -r)
    if (( n == 0 )); then
        echo "saves.sh: no backups yet in $BACKUP_ROOT"
    fi
    echo "saves.sh: keeping the last $KEEP in $BACKUP_ROOT"
}

cmd_restore() {
    local want=${1:-latest} stamp dir manifest i rel src target prefix
    if [[ -n "$(game_pids)" ]]; then
        echo "saves.sh: the game is running; quit it first (it writes its saves when it closes)" >&2
        return 1
    fi
    if [[ "$want" == latest ]]; then
        stamp=$(stamp_names | tail -1)
    else
        stamp="$want"
        if [[ ! "$stamp" =~ ^[0-9]{8}T[0-9]{6}Z(-[0-9]+)?$ ]]; then
            echo "saves.sh: '$want' is not a backup name (see: scripts/saves.sh list)" >&2
            return 1
        fi
    fi
    dir="$BACKUP_ROOT/$stamp"
    manifest="$dir/manifest"
    if [[ -z "$stamp" || ! -f "$manifest" ]]; then
        echo "saves.sh: no backup '$want' in $BACKUP_ROOT" >&2
        return 1
    fi
    # A restore never loses a newer save: keep what is there now first. With
    # no save yet there is nothing to keep; any other failure stops the restore.
    if [[ -n "$(save_dirs)" ]] && ! cmd_backup "$stamp" >/dev/null; then
        echo "saves.sh: could not back up the current save first; nothing restored" >&2
        return 1
    fi
    prefix=$(proton_prefix)
    while IFS=$'\t' read -r i rel; do
        [[ -n "$i" && -n "$rel" ]] || continue
        case "$rel" in
            pfx/drive_c/users/*/AppData/Local/pluto/data/*/saves) ;;
            *) echo "saves.sh: skipping a bad line in $manifest" >&2; continue ;;
        esac
        if [[ "$rel" == *..* ]]; then
            echo "saves.sh: skipping a bad line in $manifest" >&2
            continue
        fi
        src="$dir/$i"
        if [[ ! -d "$src" ]]; then
            echo "saves.sh: $src is missing" >&2
            continue
        fi
        target="$prefix/$rel"
        # Copy beside the save first, then swap: a failed copy leaves the
        # current save untouched, and a failed swap puts it back.
        local fresh="$target.restoring-$$" old="$target.replaced-$$"
        rm -rf -- "$fresh" "$old"
        if ! { mkdir -p -- "$(dirname "$target")" && cp -a -- "$src" "$fresh"; }; then
            rm -rf -- "$fresh"
            echo "saves.sh: could not copy the backup for $rel; the current save is untouched" >&2
            return 1
        fi
        if [[ -e "$target" ]] && ! mv -T -- "$target" "$old"; then
            rm -rf -- "$fresh"
            echo "saves.sh: could not move the current save aside for $rel; nothing changed" >&2
            return 1
        fi
        if ! mv -T -- "$fresh" "$target"; then
            [[ ! -e "$old" ]] || mv -T -- "$old" "$target"
            rm -rf -- "$fresh"
            echo "saves.sh: could not put the backup in place for $rel; the current save is back" >&2
            return 1
        fi
        rm -rf -- "$old"
        echo "saves.sh: restored $rel from $stamp"
    done < "$manifest"
}

case "${1:-}" in
    backup) shift; (( $# == 0 )) || usage; cmd_backup ;;
    list) shift; (( $# == 0 )) || usage; cmd_list ;;
    restore) shift; (( $# <= 1 )) || usage; cmd_restore "${1:-latest}" ;;
    *) usage ;;
esac
