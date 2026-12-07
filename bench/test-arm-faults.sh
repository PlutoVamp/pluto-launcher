#!/usr/bin/env bash
# Offline test for bench.sh's fail-closed driver/kernel fault check (F-0146):
# the check-only hook reads a fixture instead of the journal and writes the
# sentinel under BENCH_SENTINEL. No game, no card, no journal.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0 fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*" >&2; }
check() { if "$@"; then ok; else bad "$*"; fi; }

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

run_check() { # $1 fixture, $2 sentinel path
    BENCH_FAULT_CHECK_ONLY=1 BENCH_KERNEL_LOG="$1" BENCH_SENTINEL="$2" \
        bash "$ROOT/bench/bench.sh" fault-test >"$tmp/out" 2>"$tmp/err"
}

printf 'Dec 07 kernel: nvidia 0000:01:00.0: enabling device\n' > "$tmp/clean.log"
printf 'Dec 07 kernel: NVRM: GPU0 nvCheckOkFailedNoLog: Out of memory [NV_ERR_NO_MEMORY] (0x51)\n' > "$tmp/fault.log"
printf 'Dec 07 kernel: NVRM: GPU at PCI:0000:01:00: GPU-1234\n' > "$tmp/benign.log"
printf 'Dec 07 kernel: NVRM: Xid (PCI:0000:01:00): 109, pid=1\n' > "$tmp/xid.log"

run_check "$tmp/clean.log" "$tmp/sentinel-a"; rc=$?
check test "$rc" -eq 0
check test ! -e "$tmp/sentinel-a"
check grep -q "no driver/kernel fault line" "$tmp/out"

run_check "$tmp/fault.log" "$tmp/sentinel-b"; rc=$?
check test "$rc" -eq 4
check test -s "$tmp/sentinel-b"
check grep -q "NV_ERR_NO_MEMORY" "$tmp/sentinel-b"
check grep -q "not a row" "$tmp/err"

run_check "$tmp/benign.log" "$tmp/sentinel-c"; rc=$?
check test "$rc" -eq 0
check test ! -e "$tmp/sentinel-c"

# An Xid, the non-memory class the owner rule does not let an agent clear.
run_check "$tmp/xid.log" "$tmp/sentinel-d"; rc=$?
check test "$rc" -eq 4
check test -s "$tmp/sentinel-d"

echo "test-arm-faults: $pass passed, $fail failed"
(( fail == 0 ))
