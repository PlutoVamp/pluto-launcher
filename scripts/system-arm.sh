#!/usr/bin/env bash
# HV10 (2026-11-30): default-OFF system-track arms for one A/B round.
#
#   ./scripts/system-arm.sh --epp performance --thp madvise <command...>
#   ./scripts/system-arm.sh --dry-run --epp performance --thp madvise <cmd...>
#
# The knob is applied only for the lifetime of <command>, then restored even
# on Ctrl-C / ERR / EXIT. Without a flag the command runs untouched. No GPU
# work is done here; the command is whatever the driver starts (e.g. ab.sh).
# Writes to /sys need root, so a failed write is a hard error before <command>.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"

dry=0; epp=""; thp=""
saved_epp=""; saved_thp=""
while (( $# )); do
    case "$1" in
        --dry-run) dry=1; shift ;;
        --epp) epp=${2:?--epp needs a value}; shift 2 ;;
        --epp=*) epp=${1#*=}; shift ;;
        --thp) thp=${2:?--thp needs a value}; shift 2 ;;
        --thp=*) thp=${1#*=}; shift ;;
        --sched|--sched=*) echo "system-arm.sh: use ab.sh --sched for the scheduler; system-arm.sh only sets --epp/--thp" >&2; exit 2 ;;
        --) shift; break ;;
        *) break ;;
    esac
done
(( $# )) || { echo "usage: system-arm.sh [--dry-run] [--epp P] [--thp M] <command...>" >&2; exit 2; }

case "$epp" in
    ""|performance|balance_performance|powersave|balance) ;;
    *) echo "system-arm.sh: unsupported EPP '$epp'" >&2; exit 2 ;;
esac
case "$thp" in
    ""|madvise|always|never) ;;
    *) echo "system-arm.sh: unsupported THP '$thp'" >&2; exit 2 ;;
esac

EPP_GLOB="/sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference"
THP="/sys/kernel/mm/transparent_hugepage/enabled"

find_epp() { local f; for f in $EPP_GLOB; do [[ -w "$f" ]] && { printf '%s\n' "$f"; return 0; }; done; return 1; }

restore() {
    local rc=$? f
    if [[ -n "$saved_epp" ]]; then
        for f in $EPP_GLOB; do [[ -w "$f" ]] && printf '%s' "$saved_epp" > "$f" 2>/dev/null || true; done
        echo "system-arm.sh: EPP restored to $saved_epp" >&2
    fi
    if [[ -n "$saved_thp" && -w "$THP" ]]; then
        printf '%s' "$saved_thp" > "$THP" 2>/dev/null || true
        echo "system-arm.sh: THP restored to $saved_thp" >&2
    fi
    return $rc
}

if (( dry )); then
    [[ -n "$epp" ]] && echo "DRY-RUN: write $epp to $EPP_GLOB (then restore)"
    [[ -n "$thp" ]] && echo "DRY-RUN: write $thp to $THP (then restore)"
    printf 'DRY-RUN: exec'; printf ' %q' "$@"; printf '\n'
    exit 0
fi

trap restore EXIT
if [[ -n "$epp" ]]; then
    f=$(find_epp) || { echo "system-arm.sh: no writable EPP sysfs node; need root" >&2; exit 2; }
    saved_epp=$(<"$f")
    for f in $EPP_GLOB; do
        [[ -w "$f" ]] || continue
        printf '%s' "$epp" > "$f" || { echo "system-arm.sh: cannot set EPP on $f" >&2; exit 2; }
    done
    echo "system-arm.sh: EPP $saved_epp -> $epp" >&2
fi
if [[ -n "$thp" ]]; then
    [[ -w "$THP" ]] || { echo "system-arm.sh: $THP not writable; need root" >&2; exit 2; }
    saved_thp=$(grep -o '\[[a-z]*\]' "$THP" | tr -d '[]')
    printf '%s' "$thp" > "$THP" || { echo "system-arm.sh: cannot set THP" >&2; exit 2; }
    echo "system-arm.sh: THP $saved_thp -> $thp" >&2
fi

"$@"
