#!/usr/bin/env bash
# R5 host-memory sampler. Writes one CSV row every 5 s for the game process:
#   t_epoch,rss_kb,swap_kb,pss_kb
# R5 needs VmRSS/VmSwap at <= 10 s across the soak; the layer's own log already
# carries named_by_none_mb at ~5 s (bench/r5.py reads both).
#
# Usage: bench/r5-sample.sh <out.csv> [seconds] [--pid PID] [--wait SECONDS]
#   Without --pid it samples the biggest-RSS process of the game (the layer
#   lives there) and exits when that process goes away. With --wait it waits up
#   to that many seconds for the game to appear, so a runner can start it before
#   the game does.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=../scripts/config.sh
source "$ROOT/scripts/config.sh"

out=${1:?usage: r5-sample.sh <out.csv> [seconds] [--pid PID] [--wait SECONDS]}
shift
secs=1900 pid="" wait_s=0
while (( $# )); do
    case "$1" in
        --pid) pid=${2:?--pid needs a pid}; shift 2 ;;
        --wait) wait_s=${2:?--wait needs seconds}; shift 2 ;;
        *) secs=$1; shift ;;
    esac
done
[[ $secs =~ ^[0-9]+$ ]] || { echo "r5-sample.sh: seconds must be a number" >&2; exit 2; }
[[ $wait_s =~ ^[0-9]+$ ]] || { echo "r5-sample.sh: --wait must be a number" >&2; exit 2; }

# The main process holds the layer and the title's memory; take the largest
# RSS of the game's processes rather than summing (which double-counts the
# shared Wine/Proton libraries).
pick_pid() {
    # Prefer the title's own process: a warm can have a larger RSS than the game
    # and must never be sampled in its place. Fall back to any game process so a
    # renamed action still gets sampled rather than ending the series.
    local p r cmd run_pid="" run_rss=0 any_pid="" any_rss=0
    while read -r p; do
        [[ -r "/proc/$p/status" ]] || continue
        r=$(awk '/^VmRSS:/ {print $2}' "/proc/$p/status" 2>/dev/null)
        [[ -n "$r" ]] || continue
        if (( r > any_rss )); then any_rss=$r; any_pid=$p; fi
        cmd=$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null || true)
        [[ "$cmd" == *"pluto.exe run"* ]] || continue
        if (( r > run_rss )); then run_rss=$r; run_pid=$p; fi
    done < <(game_pids)
    printf '%s' "${run_pid:-$any_pid}"
}

if [[ -z "$pid" ]]; then
    waited=0
    while :; do
        pid=$(pick_pid)
        [[ -n "$pid" ]] && break
        (( wait_s > 0 && waited < wait_s )) || break
        sleep 2
        waited=$((waited + 2))
    done
fi
[[ -n "${pid:-}" && -r "/proc/$pid/status" ]] || {
    echo "r5-sample.sh: no game process to sample (waited ${wait_s}s; pass --pid to test)" >&2
    exit 1
}

printf 't_epoch,rss_kb,swap_kb,pss_kb\n' >"$out"
start=$SECONDS
while (( SECONDS - start < secs )); do
    if [[ ! -r "/proc/$pid/status" ]]; then
        # The game relaunched (or this pid died): re-attach to the new main
        # process rather than ending the series early.
        new=$(pick_pid)
        [[ -n "$new" ]] || break
        pid=$new
    fi
    rss=$(awk '/^VmRSS:/ {print $2}' "/proc/$pid/status" 2>/dev/null)
    swap=$(awk '/^VmSwap:/ {print $2}' "/proc/$pid/status" 2>/dev/null)
    pss=$(awk '/^Pss:/ {print $2}' "/proc/$pid/smaps_rollup" 2>/dev/null)
    printf '%s,%s,%s,%s\n' "$(date +%s)" "${rss:-0}" "${swap:-0}" "${pss:-0}" >>"$out"
    sleep 5
done
echo "r5-sample.sh: $(($(wc -l <"$out") - 1)) samples -> $out" >&2
