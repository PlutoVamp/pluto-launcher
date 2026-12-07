#!/usr/bin/env bash
# HV9: G0 measurement scenario — 3 fixed stationary spots (30 s each) plus
# one short scripted drive, repeated in >=3 alternating pairs.
#
# NOT to be launched during the no-GPU window. After the user lifts it:
#   ./bench/scenario.sh                     # base / candidate from AB_ARMS
#   AB_ARMS="g1a1 cap2048" ./bench/scenario.sh
# The default base is g1a1, not base: cap2048/cap1024 are g1a1 plus one cap
# switch, so base vs capN would change four variables at once.
#
# The script writes a fresh keys file per arm (absolute "after" seconds, counted
# from when the title reads it) and calls bench/ab.sh, which owns cooldown,
# label numbering, the H1 round guard and per-arm tees. Default arm order is
# base / candidate / base / candidate / base / candidate: three pairs, enough
# for report.py --ci to reject overlapping confidence intervals.
set -euo pipefail
cd "$(dirname "$0")" || exit 1
ROOT="$(cd .. && pwd)"
RUN_DIR="${G0_RUN_DIR:-/tmp/opencode/pluto-g0}"
mkdir -p "$RUN_DIR"

# Validate the arms first, before any game guard, so a confounded round fails
# fast and can be tested offline (no GPU, no lock lift needed).
read -r -a arms <<< "${AB_ARMS:-g1a1 cap2048}"
(( ${#arms[@]} >= 2 )) || { echo "scenario.sh: need a base and a candidate preset" >&2; exit 2; }
has_base=0; has_cap=0
for arm in "${arms[@]}"; do
    [[ "$arm" == base ]] && has_base=1
    [[ "$arm" == cap* ]] && has_cap=1
done
if (( has_base && has_cap )); then
    echo "scenario.sh: 'base' against a cap* arm changes 4 variables (capN = g1a1 + PLUTO_TEXTURE_MAX); use g1a1 as the base" >&2
    exit 2
fi

lock=$(tr -d '\r\n' < "$ROOT/.agent-lock" 2>/dev/null || true)
if [[ "$lock" == NONE* ]]; then
    echo "scenario.sh: no-GPU window (.agent-lock: $lock); not starting" >&2
    exit 3
fi
[[ ! -e "$ROOT/bench/REBOOT-REQUIRED" ]] || {
    echo "scenario.sh: bench/REBOOT-REQUIRED exists; reboot first" >&2
    exit 3
}
order=()
for _ in 1 2 3; do order+=("${arms[0]}" "${arms[1]}"); done

# Three fixed camera spots (30 s each), then a short out-and-back drive.
# Keys are "<key> <hold s> <after s>"; W/A/S/D walk, J/L look, I/K up/down.
# Repeats every 160 s so a 480 s arm has three full cycles.
keys="$RUN_DIR/g0-keys.txt"
: > "$keys"
for cycle in 0 160 320; do
    printf '%s\n' \
        "L 1 $(( cycle + 2 ))"  "J 1 $(( cycle + 32 ))" \
        "I 1 $(( cycle + 62 ))" "K 1 $(( cycle + 92 ))" \
        "W 3 $(( cycle + 118 ))" "D 1 $(( cycle + 123 ))" \
        "W 3 $(( cycle + 126 ))" "A 1 $(( cycle + 131 ))" \
        "S 3 $(( cycle + 135 ))" >> "$keys"
done

export BENCH_SCENARIO_KEYS="$keys"
export BENCH_SECS=480
export BENCH_WALK=0          # the script above is the only scripted input
export BENCH_FULLSCREEN=0
export BENCH_SHOTS=
export BENCH_SHOTS_EVERY=60
# Non-scored scripted-input diagnostic: the MangoHud overlay is opt-in here only.
export BENCH_FRAMETIMES=1 BENCH_DIAG_OVERLAY=1
export BENCH_SAVES="$ROOT/bench/saves-day"
export PLUTO_PIPELINE_HITCH_MS=16
export PLUTO_GPU_GUARDS=1
export PLUTO_DLSS=off
unset PLUTO_NVIDIA_RES PLUTO_RT_SHADOWS

if command -v journalctl >/dev/null 2>&1; then
    journalctl -k -n 0 --show-cursor --no-pager -q > "$RUN_DIR/cursor.txt" 2>/dev/null || true
fi
dmon_pid=""
if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi dmon -s m -d 5 > "$RUN_DIR/dmon.txt" 2>&1 &
    dmon_pid=$!
    trap '[[ -n "$dmon_pid" ]] && kill "$dmon_pid" 2>/dev/null || true' EXIT
fi

echo "scenario.sh: $(printf '%s ' "${order[@]}")(6 arms, 480 s each); artifacts in $RUN_DIR" >&2
export AB_TAG=g0
./ab.sh "${order[@]}" 2>&1 | tee "$RUN_DIR/round.log"
