#!/usr/bin/env bash
# long-run.sh: plays ./play.sh until it ends (a crash or the user closing it),
# logging RAM, swap and VRAM every 30 s to bench/long-mem.txt and how it ended
# to bench/long-end.txt. The game's own output is in $PLUTO_STATE_DIR/play.log
# (default ~/.local/state/pluto-launcher/play.log) as usual.
S="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=../scripts/config.sh
source "$(dirname "$S")/scripts/config.sh"
ROOT="$(dirname "$S")"
# shellcheck source=../scripts/bench-preflight.sh
source "$ROOT/scripts/bench-preflight.sh"
bench_preflight "$ROOT" || { echo "long-run.sh: preflight failed; no game started" >&2; exit 2; }

# Optional sched_ext scheduler: `./long-run.sh --sched lavd [play.sh args]`.
sched=""
args=()
while (( $# )); do
    case "$1" in
        --sched) sched=${2:?--sched needs a scheduler name}; shift 2 ;;
        --sched=*) sched=${1#*=}; shift ;;
        *) args+=("$1"); shift ;;
    esac
done
if [[ -n "$sched" && "$sched" != lavd ]]; then
    echo "long-run.sh: unsupported scheduler '$sched' (only lavd is opt-in)" >&2
    exit 2
fi
if [[ "$sched" == lavd ]]; then
    # shellcheck source=../scripts/scx-lavd.sh
    source "$(dirname "$S")/scripts/scx-lavd.sh"
    scx_lavd_begin || { echo "long-run.sh: --sched lavd unavailable; no game started" >&2; exit 3; }
fi

mem=$S/long-mem.txt; end=$S/long-end.txt
: > "$mem"; : > "$end"
(
    while sleep 30; do
        game_running || continue
        echo "$(date +%T) $(free -m | awk '/Mem:/{printf "ram_used=%sMB avail=%sMB", $3, $7} /Swap:/{printf " swap=%sMB", $3}') vram=$(card_mb used)MB" >> "$mem"
    done
) &
sampler=$!
start=$(date +%s)
"$(dirname "$S")/play.sh" "${args[@]}" > /dev/null 2>&1
rc=$?
kill "$sampler" 2>/dev/null
{
    echo "exit=$rc after $(( $(date +%s) - start )) s, ended $(date +%T)"
    kernel_log_since "$start" | grep -iE "oom|killed process|NVRM|Xid" | tail -10
} > "$end"
