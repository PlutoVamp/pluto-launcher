#!/usr/bin/env bash
# Sourced by bench runners. Verifies that every report helper exists at a
# repo-root absolute path BEFORE a game is launched, and exports that path so
# bench.sh does not depend on the caller's working directory.
#
# Usage: bench_preflight "$ROOT"   (ROOT is the absolute repo root)
# Returns 1 with a clear message if anything required is missing.

bench_preflight() {
    local root=${1:?bench_preflight needs the absolute repo root}
    local -a required=(
        bench/bench.sh
        bench/report.py
        bench/blackcheck.py
        bench/flashcheck.py
        bench/flickercheck.py
        bench/perf-summary.py
    )
    local rel
    for rel in "${required[@]}"; do
        if [[ ! -f "$root/$rel" ]]; then
            echo "bench_preflight: missing $root/$rel (restore it from HEAD before benchmarking)" >&2
            return 1
        fi
    done
    export PLUTO_BENCH_ROOT="$root"
    export PLUTO_REPORT_PY="$root/bench/report.py"
    export PLUTO_BLACKCHECK_PY="$root/bench/blackcheck.py"
    export PLUTO_FLASHCHECK_PY="$root/bench/flashcheck.py"
    export PLUTO_FLICKERCHECK_PY="$root/bench/flickercheck.py"
    return 0
}
