#!/usr/bin/env bash
# shellcheck disable=SC2016  # the stub scripts expand their own arguments
# Offline tests for scripts/report.sh (./play.sh --report): faked logs, cards
# and tools; no game, no card, no journal.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0 fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*" >&2; }
has() { if grep -qF -- "$2" <<< "$3"; then ok; else bad "$1: no [$2]"; fi; }
hasnt() { if grep -qF -- "$2" <<< "$3"; then bad "$1: found [$2]"; else ok; fi; }

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/state" "$tmp/home"
printf '#!/bin/sh\necho "NVIDIA GeForce RTX 5070, 620.70.06, 12227 MiB"\n' > "$tmp/bin/nvidia-smi"
printf '#!/bin/sh\necho "kernel: NVRM: Xid (PCI:0000:01:00): 13, pid=4242, name=pluto.exe, Graphics Exception"\necho "kernel: amdgpu 0000:03:00.0: amdgpu: ring gfx_0.0.0 timeout"\n' > "$tmp/bin/journalctl"
chmod +x "$tmp/bin/"*
user=$(id -un)
# A session log as the runtime writes it (colour codes included).
esc=$'\e'
{
    printf '%s[2m2026-12-05T20:08:13Z%s[0m INFO pluto_gpu::frame_times: frame times: 30 frames, median 40.0 ms, p95 45.0, p99 50.0\n' "$esc" "$esc"
    printf '2026-12-05T20:08:14Z INFO pluto_gpu::frame_times: frame times: 10 frames, median 60.0 ms, p95 80.0, p99 90.0\n'
    printf 'a path: %s/Downloads/game and user %s\n' "$HOME" "$user"
} > "$tmp/state/play.log"
printf 'PLUTO_RES=4k\nPLUTO_STREAMLINE_DIR=Z:%s/.local/share/pluto\n' "$HOME" > "$tmp/settings"
printf 'PLUTO_CACHE_DIR=Z:%s\\cache\n' "${HOME//\//\\}" >> "$tmp/settings"

run() { # run [VAR=value ...]: the report's stdout
    env PATH="$tmp/bin:$PATH" PLUTO_STATE_DIR="$tmp/state" PLUTO_CONFIG="$tmp/none" \
        PLUTO_REPORT_SETTINGS="$tmp/settings" "$@" bash "$ROOT/scripts/report.sh" 2>/dev/null
}

out=$(run)
has "header" "Pluto Launcher report" "$out"
has "the settings dump" "PLUTO_RES=4k" "$out"
has "frame-weighted median" "40.0 ms median (25.0 fps) over 40 frames" "$out"
has "slow windows" "1 of 2 one-second windows" "$out"
has "labelled as a session summary" "not a bench result" "$out"
hasnt "home folder taken out" "$HOME" "$out"
hasnt "user name taken out" " $user" "$out"
has "home shown as ~" "Z:~/.local/share/pluto" "$out"
hasnt "Wine-style home taken out" "${HOME//\//\\}" "$out"
has "Wine-style home shown as ~" "PLUTO_CACHE_DIR=Z:~\\cache" "$out"
has "an NVIDIA fault from the journal" "Xid" "$out"
saved=$(find "$tmp/state" -name 'report-*.txt' | head -1)
if [[ -n "$saved" ]] && cmp -s <(cat "$saved") <(printf '%s\n' "$out"); then ok; else bad "saved file matches what was printed"; fi

# AMD: the amdgpu matcher instead of NVIDIA's.
mkdir -p "$tmp/drm/card0/device"
echo 0x1002 > "$tmp/drm/card0/device/vendor"
echo 17163091968 > "$tmp/drm/card0/device/mem_info_vram_total"
out=$(run PLUTO_SYSFS_DRM="$tmp/drm")
has "AMD card named" "graphics card          amd" "$out"
has "AMD memory" "16368" "$out"
has "amdgpu fault" "ring gfx_0.0.0 timeout" "$out"
hasnt "no NVIDIA fault on AMD" "Xid" "$out"

# No session yet.
out=$(run PLUTO_REPORT_LOG="$tmp/missing.log")
has "no session yet" "no session log yet" "$out"

echo "test-report: $pass passed, $fail failed"
(( fail == 0 ))
