#!/usr/bin/env bash
# Unattended Series S 720p G1 soak: 1800 s in-world through bench.sh, no DLSS
# and no RT, PLUTO_GPU_GUARDS on, with a strict kernel cursor and a unique
# nvidia-smi dmon log. Usage: bench/g1-soak.sh <name> [VAR=value ...]
# G1_SOAK_SECS=N shortens the window; G1_SOAK_CHAR_SWITCH=0 drops the
# character-switch chords (default 1). Launch it with the graphical session
# environment (DISPLAY/WAYLAND_DISPLAY/XAUTHORITY/XDG_SESSION_TYPE) or the
# title crashes at System Init on a fitted window.
#
# Writes bench/<name>.log.txt and .log.world (bench.sh reports), and under
# /tmp/opencode/g1-soak-<name>/: cursor.txt, dmon.txt, dmon-peak.txt,
# kernel-errors.txt and summary.txt.
set -uo pipefail
S="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$S")"
# shellcheck source=../scripts/config.sh
source "$ROOT/scripts/config.sh"
# shellcheck source=../scripts/bench-preflight.sh
source "$ROOT/scripts/bench-preflight.sh"
bench_preflight "$ROOT" || { echo "g1-soak.sh: preflight failed; no soak started" >&2; exit 2; }

# Optional sched_ext scheduler: `./g1-soak.sh --sched lavd <name> [VAR=value ...]`.
# G1_SOAK_SECS=N shortens the in-world window (default 1800); G1_SOAK_CHAR_SWITCH=0
# drops the character-switch chords (default 1, the release scene).
soak_secs="${G1_SOAK_SECS:-1800}"
if ! [[ "$soak_secs" =~ ^[0-9]+$ ]] || (( soak_secs < 30 )); then
    echo "g1-soak.sh: G1_SOAK_SECS must be an integer >= 30" >&2
    exit 2
fi
char_switch="${G1_SOAK_CHAR_SWITCH:-1}"
if [[ "$char_switch" == "1" ]] && (( soak_secs < 157 )); then
    echo "g1-soak.sh: G1_SOAK_SECS < 157 drops the second character switch; raise it or set G1_SOAK_CHAR_SWITCH=0" >&2
    exit 2
fi
sched=""
cli=()
while (( $# )); do
    case "$1" in
        --sched) sched=${2:?--sched needs a scheduler name}; shift 2 ;;
        --sched=*) sched=${1#*=}; shift ;;
        *) cli+=("$1"); shift ;;
    esac
done
name=${cli[0]:-?}
[[ -n "$name" && "$name" != "?" ]] || { echo "usage: bench/g1-soak.sh [--sched lavd] <name> [VAR=value ...]" >&2; exit 2; }
rest=("${cli[@]:1}")
if [[ -n "$sched" && "$sched" != lavd ]]; then
    echo "g1-soak.sh: unsupported scheduler '$sched' (only lavd is opt-in)" >&2
    exit 2
fi
if [[ "$sched" == lavd ]]; then
    # shellcheck source=../scripts/scx-lavd.sh
    source "$ROOT/scripts/scx-lavd.sh"
    scx_lavd_begin || { echo "g1-soak.sh: --sched lavd unavailable; no soak started" >&2; exit 3; }
fi

if game_running; then
    echo "g1-soak.sh: a game is running already; not starting $name" >&2
    exit 1
fi

D="/tmp/opencode/g1-soak-$name"
mkdir -p "$D"
cursor_line=$(journalctl -k --show-cursor -n 0 2>/dev/null | tail -1)
cursor=${cursor_line#-- cursor: }
printf '%s\n' "$cursor" >"$D/cursor.txt"
echo "g1-soak.sh: kernel cursor $cursor" >&2

nvidia-smi dmon -s m -d 5 >"$D/dmon.txt" 2>&1 &
dmon_pid=$!
printf '%s\n' "$dmon_pid" >"$D/dmon.pid"
# nvtop sees graphics processes too (nvidia-smi lists compute only), so this
# records who held the card each 5 s: the title, the desktop, a recorder.
(
    while :; do
        printf '%s ' "$(date +%s)"
        nvtop -s 2>/dev/null | tr -d '\n'
        echo
        sleep 5
    done
) >"$D/nvtop.jsonl" 2>/dev/null &
nvtop_pid=$!
printf '%s\n' "$nvtop_pid" >"$D/nvtop.pid"
# R5 wants VmRSS/VmSwap at <= 10 s. The sampler waits for the game to appear,
# so starting it here (before bench.sh launches) loses nothing.
"$S/r5-sample.sh" "$D/rss.csv" "$soak_secs" --wait 600 >"$D/r5-sample.log" 2>&1 &
r5_pid=$!
printf '%s\n' "$r5_pid" >"$D/r5-sample.pid"

env BENCH_SECS="$soak_secs" BENCH_WALK=1 BENCH_CHAR_SWITCH="$char_switch" BENCH_FULLSCREEN=0 BENCH_SHOTS_EVERY=60 \
    PLUTO_PIPELINE_HITCH_MS=16 PLUTO_GPU_GUARDS=1 BENCH_FRAMETIMES=0 \
    PLUTO_DLSS=off PLUTO_RT_SHADOWS=0 \
    "$S/bench.sh" "$name" "${rest[@]}" >"$ROOT/bench/soak-$name-console.log" 2>&1
rc=$?

kill "$dmon_pid" 2>/dev/null || true
kill "$nvtop_pid" 2>/dev/null || true
kill "$r5_pid" 2>/dev/null || true   # it also stops when the game's pid goes
# dmon -s m: column 2 is fb (card MB in use), column 3 is bar1.
awk 'NR > 2 && $2 + 0 > m { m = $2 + 0 } END { print m + 0 }' "$D/dmon.txt" >"$D/dmon-peak.txt"
journalctl -k --utc --after-cursor="$cursor" --no-pager 2>/dev/null \
    | grep -iE 'NVRM: Xid|NV_ERR_NO_MEMORY|device removed' >"$D/kernel-errors.txt" || true

# Pull the two G1 census numbers out of bench.sh's own report (no re-run).
console="$ROOT/bench/soak-$name-console.log"
report="$S/bench-$name.log.txt"
room=$(awk 'match($0, /no room [0-9]+ of [0-9]+ looks/) {
    s = substr($0, RSTART, RLENGTH); split(s, a, " "); print a[3], a[5]; exit
}' "$console" 2>/dev/null)
room_n=${room%% *}; room_d=${room##* }
room_pct=$(awk -v n="${room_n:-0}" -v d="${room_d:-0}" 'BEGIN { print (d > 0 ? int(n * 100 / d + 0.5) : 0) }')
census=$(grep -o '[0-9]* MB of our use of [0-9]* MB named by none of these' "$report" 2>/dev/null \
    | awk 'NR == 1 { first = $1 } { last = $1 } END { if (first != "") print first, last }')
census_start=${census%% *}; census_end=${census##* }

{
    echo "name: $name"
    echo "rc: $rc"
    echo "seconds: $soak_secs"
    # R7: every artifact carries the three facts a reader needs to trust it,
    # taken at run time rather than from a doc that can drift.
    echo "driver: $(cat /sys/module/nvidia/version 2>/dev/null || echo unknown)"
    echo "gpu: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | head -1 || echo unknown)"
    echo "kernel: $(uname -r)"
    echo "cursor: $cursor"
    echo "dmon fb peak MB: $(cat "$D/dmon-peak.txt")"
    echo "kernel error lines: $(wc -l <"$D/kernel-errors.txt")"
    echo "no_room: ${room_n:-0}/${room_d:-0} (${room_pct:-0}%)"
    echo "named_by_none_mb: ${census_start:-0} -> ${census_end:-0}"
    echo "game log: $S/bench-$name.log"
    echo "rss csv: $D/rss.csv"
    echo "nvtop: $D/nvtop.jsonl"
} >"$D/summary.txt"
cat "$D/summary.txt" >&2
exit "$rc"
