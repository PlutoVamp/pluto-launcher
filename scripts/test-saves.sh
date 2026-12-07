#!/usr/bin/env bash
# Offline tests for scripts/saves.sh: a faked Proton prefix, a stub pgrep for
# the running-game check, and a temporary state dir. No game, no Wine, no card.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0 fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*" >&2; }
has() { if grep -qF -- "$2" <<< "$3"; then ok; else bad "$1: no [$2] in: $3"; fi; }
hasnt() { if grep -qF -- "$2" <<< "$3"; then bad "$1: found [$2]"; else ok; fi; }

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/state"

# game_pids() runs `pgrep -u <user> -f <pattern>`; the stub prints a pid only
# when the test says the game is running.
cat > "$tmp/bin/pgrep" <<'SH'
#!/bin/sh
[ -n "${FAKE_GAME:-}" ] && echo 4242
exit 0
SH
chmod +x "$tmp/bin/pgrep"

saves_rel="pfx/drive_c/users/steamuser/AppData/Local/pluto/data/abc123/saves"
mkdir -p "$tmp/data/proton/$saves_rel/slot1"
printf 'slot-one-content' > "$tmp/data/proton/$saves_rel/save1.dat"
printf 'slot-two-content' > "$tmp/data/proton/$saves_rel/slot1/save2.dat"
cp -a "$tmp/data/proton/$saves_rel" "$tmp/orig-saves"

# run [<subcommand> ...] [VAR=value ...]: its stdout and exit status in $rc.
# VAR=value tokens become the env; the rest is saves.sh's own arguments.
run() {
    local -a envs=() args=()
    local a
    for a in "$@"; do
        if [[ "$a" =~ ^[A-Z_][A-Z0-9_]*= ]]; then envs+=("$a"); else args+=("$a"); fi
    done
    out=$(env PATH="$tmp/bin:$PATH" PLUTO_DATA="$tmp/data" PLUTO_STATE_DIR="$tmp/state" \
        PLUTO_CONFIG="$tmp/none" "${envs[@]}" bash "$ROOT/scripts/saves.sh" "${args[@]}" 2>"$tmp/err")
    rc=$?
}
backups() { find "$tmp/state/saves" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort; }

# -- backup ---------------------------------------------------------------
touch "$tmp/marker"
run backup
if (( rc == 0 )); then ok; else bad "backup exits 0 (got $rc: $(cat "$tmp/err"))"; fi
has "backup says where" "copied 1 save folder(s)" "$out"
first=$(backups | tail -1)
if [[ -n "$first" ]]; then ok; else bad "a timestamped backup folder was made"; fi
if cmp -s "$first/1/save1.dat" "$tmp/orig-saves/save1.dat" &&
    cmp -s "$first/1/slot1/save2.dat" "$tmp/orig-saves/slot1/save2.dat"; then
    ok
else
    bad "the backup holds the save files"
fi
has "the manifest keeps the folder it came from" "$saves_rel" "$(cat "$first/manifest" 2>/dev/null)"
if cmp -s "$tmp/data/proton/$saves_rel/save1.dat" "$tmp/orig-saves/save1.dat"; then
    ok
else
    bad "backup leaves the game's own saves alone"
fi
there=$(find "$tmp/data" -newer "$tmp/marker" -type f 2>/dev/null | head -1)
if [[ -z "$there" ]]; then ok; else bad "backup copies nothing into the prefix"; fi

# -- nothing to back up ---------------------------------------------------
run PLUTO_DATA="$tmp/empty" backup
if (( rc != 0 )); then ok; else bad "backup without saves exits non-zero"; fi
has "it says there are no saves" "no saves found" "$(cat "$tmp/err")"

# -- refused while the game is running ------------------------------------
before=$(backups | wc -l)
run FAKE_GAME=1 backup
after=$(backups | wc -l)
if (( rc != 0 )); then ok; else bad "backup while the game runs exits non-zero"; fi
has "it says why" "the game is running" "$(cat "$tmp/err")"
if [[ "$before" == "$after" ]]; then ok; else bad "no backup is made while the game runs"; fi

# -- list -----------------------------------------------------------------
run list
if (( rc == 0 )); then ok; else bad "list exits 0"; fi
stamp=$(basename "$first")
has "list names the copy" "$stamp" "$out"
has "list says what is kept" "keeping the last 5" "$out"

# -- keep the last N -------------------------------------------------------
run PLUTO_SAVES_KEEP=2 backup
run PLUTO_SAVES_KEEP=2 backup
run PLUTO_SAVES_KEEP=2 backup
count=$(backups | wc -l)
if (( count == 2 )); then ok; else bad "keep=2 leaves 2 copies (found $count)"; fi
if [[ ! -d "$first" ]]; then ok; else bad "the oldest copy is dropped"; fi

run PLUTO_SAVES_KEEP=0 backup
if (( rc == 2 )); then ok; else bad "keep=0 is refused with exit 2 (got $rc)"; fi
run PLUTO_SAVES_KEEP=two backup
if (( rc == 2 )); then ok; else bad "a non-numeric keep is refused with exit 2 (got $rc)"; fi

# -- restore ---------------------------------------------------------------
printf 'changed-after-the-backup' > "$tmp/data/proton/$saves_rel/save1.dat"
latest=$(basename "$(backups | tail -1)")
run restore latest
if (( rc == 0 )); then ok; else bad "restore latest exits 0 (got $rc: $(cat "$tmp/err"))"; fi
if cmp -s "$tmp/data/proton/$saves_rel/save1.dat" "$tmp/orig-saves/save1.dat"; then
    ok
else
    bad "restore puts the saved files back"
fi
newer=$(backups | wc -l)
if (( newer > count )); then ok; else bad "restore keeps the newer save as a backup first"; fi
if grep -q 'restored .*saves' <<< "$out"; then ok; else bad "restore says what it put back"; fi

run restore "$latest"
if (( rc == 0 )); then ok; else bad "restore by name exits 0"; fi

run FAKE_GAME=1 restore latest
if (( rc != 0 )); then ok; else bad "restore while the game runs is refused"; fi
hasnt "a refused restore changes nothing" "restored" "$out"

run restore 20200101T000000Z
if (( rc != 0 )); then ok; else bad "an unknown backup name is refused"; fi
run restore ../etc
if (( rc != 0 )); then ok; else bad "a path is not a backup name"; fi

# -- usage ----------------------------------------------------------------
run nonsense
if (( rc == 2 )); then ok; else bad "an unknown action exits 2 (got $rc)"; fi
has "usage is printed" "usage: scripts/saves.sh" "$(cat "$tmp/err")"

# -- restore failures never cost the current save --------------------------
live="$tmp/data/proton/$saves_rel"
printf 'current-content' > "$live/current.dat"
latest_dir=$(backups | tail -1)
# A backup that cannot be copied (an unreadable file): nothing changes.
bad_file=$(find "$latest_dir" -type f -name '*.dat' | head -1)
chmod 000 "$bad_file"
run restore latest
chmod 644 "$bad_file"
if (( rc != 0 )); then ok; else bad "restore fails when the backup cannot be copied"; fi
has "failed copy keeps the current save" "current-content" "$(cat "$live/current.dat" 2>/dev/null)"
leftovers=$(find "$(dirname "$live")" -maxdepth 1 \( -name '*.restoring-*' -o -name '*.replaced-*' \) | wc -l)
if (( leftovers == 0 )); then ok; else bad "failed restore leaves no temporary folders ($leftovers)"; fi
# The safety backup cannot be written: the restore stops before touching anything.
chmod 555 "$tmp/state/saves"
run restore latest
chmod 755 "$tmp/state/saves"
if (( rc != 0 )); then ok; else bad "restore stops when the current save cannot be backed up first"; fi
has "says why it stopped" "could not back up the current save first" "$(cat "$tmp/err")"
has "stopped restore keeps the current save" "current-content" "$(cat "$live/current.dat" 2>/dev/null)"

echo "test-saves: $pass passed, $fail failed"
(( fail == 0 ))
