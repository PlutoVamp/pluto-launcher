#!/usr/bin/env bash
# Standalone, offline post-run evidence builder. Parses an EXISTING bench/soak
# log; never starts a game, bench, build or network request.
#
#   scripts/evidence.sh <run-name> <log-path> [--bundle]
#                       [--dmon <dmon-log>] [--cursor <cursor-string>]
#
# Emits bench/result-<name>.json and bench/env-<name>.txt; --bundle also packs
# them with a path-redacted tail of the log into bench/bundles/<name>.tar.gz.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

usage() {
    cat <<EOF
usage: scripts/evidence.sh <run-name> <log-path> [--bundle] [--dmon <file>] [--cursor <cursor>]
EOF
}
if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then usage; exit 0; fi
name=${1:?$(usage)}
log=${2:?$(usage)}
shift 2

bundle=0
extra=()
while (( $# )); do
    case "$1" in
        --bundle) bundle=1; shift ;;
        --dmon)   extra+=(--dmon "${2:?--dmon needs a file}"); shift 2 ;;
        --cursor) extra+=(--cursor "${2:?--cursor needs a cursor string}"); shift 2 ;;
        *) echo "evidence.sh: unknown option $1" >&2; usage >&2; exit 2 ;;
    esac
done

[[ -f "$log" ]] || { echo "evidence.sh: no such log: $log" >&2; exit 2; }
command -v python3 >/dev/null || { echo "evidence.sh: python3 not found" >&2; exit 2; }

args=(--root "$ROOT")
(( ${#extra[@]} )) && args+=("${extra[@]}")
(( bundle )) && args+=(--bundle)
python3 -I "$ROOT/bench/evidence.py" "$name" "$log" "${args[@]}"
