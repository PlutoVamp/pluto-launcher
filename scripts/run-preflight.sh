#!/usr/bin/env bash
# run-preflight.sh <run-dir> — fail loudly before B/C GPU blocks, and record
# the conditions in <run-dir>/preflight.txt. 07:23Z GO A6 + user amendment:
# WinBoat/qemu, /tmp space and cargo are gates; gpu-screen-recorder stays
# RUNNING by user decision, so record it (and its VRAM), never gate on it.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"
run_dir=${1:?usage: run-preflight.sh <run-dir>}
mkdir -p "$run_dir"
meta="$run_dir/preflight.txt"
tmp_path=${PREFLIGHT_TMP_PATH:-/tmp}
max_tmp_kb=${PREFLIGHT_MAX_TMP_KB:-1048576}   # 1 GiB
fail=0
say() { printf '%s\n' "$*" | tee -a "$meta"; }
refuse() { printf 'PREFLIGHT FAIL: %s\n' "$*" | tee -a "$meta" >&2; fail=1; }

: > "$meta"
say "== preflight $(date -u +%Y-%m-%dT%H:%M:%SZ) boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unknown)"

# WinBoat/qemu must be off (user rule). pgrep -u without -x would match our own
# shell, so use explicit process names and -u.
# pgrep -f alone matches the shell that invoked THIS script when its command
# line happens to contain the word "WinBoat". Filter by the process's actual
# executable, and skip ourselves/our parent.
winboat=""
while IFS= read -r pid; do
    [[ -n "$pid" && "$pid" != "$$" && "$pid" != "$PPID" ]] || continue
    exe=$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)
    case "$exe" in
        *qemu-system-x86_64|*[Ww]in[Bb]oat*) winboat+="$pid " ;;
    esac
done < <(pgrep -u "$(id -u)" -f 'qemu-system-x86_64|[Ww]in[Bb]oat' 2>/dev/null || true)
if [[ -n "$winboat" ]]; then
    refuse "WinBoat/qemu is running (pids: $(echo "$winboat" | tr '\n' ' '))"
else
    say "WinBoat/qemu: not running"
fi

tmp_used=$(df -Pk "$tmp_path" 2>/dev/null | awk 'NR == 2 { print $3 }')
if [[ ! "$tmp_used" =~ ^[0-9]+$ ]]; then
    refuse "cannot measure used space on $tmp_path"
else
    say "$tmp_path used: $(( tmp_used / 1024 )) MiB (limit $(( max_tmp_kb / 1024 )) MiB)"
    (( tmp_used < max_tmp_kb )) || refuse "$tmp_path is over $(( max_tmp_kb / 1024 )) MiB; free it before the run"
fi

cargo_pids=$(pgrep -u "$(id -u)" -f 'cargo (build|check|test|xwin|nextest)' 2>/dev/null || true)
if [[ -n "$cargo_pids" ]]; then
    refuse "cargo is building (pids: $(echo "$cargo_pids" | tr '\n' ' '))"
else
    say "cargo: not running"
fi

game=$(game_pids)
if [[ -n "$game" ]]; then
    refuse "the game is already running (pids: $(echo "$game" | tr '\n' ' '))"
else
    say "game: not running"
fi

# User decision: the recorder stays on. Record it and its VRAM for both arms.
rec_pids=$(pgrep -u "$(id -u)" -f 'gpu-screen-recorder' 2>/dev/null || true)
rec_vram=$(nvidia-smi --query-compute-apps=pid,used_gpu_memory --format=csv,noheader 2>/dev/null |
    awk -F, -v pids=" $(echo "$rec_pids" | tr '\n' ' ') " \
        '{ pid=$1; gsub(/ /, "", pid); if (pids ~ " " pid " ") { gsub(/^ +| +$/, "", $2); print $2 } }' || true)
say "gpu-screen-recorder: pids=$(echo "$rec_pids" | tr '\n' ' ') vram=$(echo "$rec_vram" | tr '\n' ' ') (allowed, not a gate)"

# No fixed RAM gate (the browser stays open by user rule): just record it.
free -m >> "$meta" 2>/dev/null || say 'free -m unavailable'
say "== result: $( (( fail == 0 )) && echo PASS || echo FAIL )"
(( fail == 0 )) || exit 1
