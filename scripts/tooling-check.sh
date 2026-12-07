#!/usr/bin/env bash
# Machine-local tool inventory. Replaces prose that goes stale.
#   scripts/tooling-check.sh          present / missing
#   scripts/tooling-check.sh --missing
set -uo pipefail
want=(
    rustc cargo clippy-driver rustfmt clang gcc ninja cmake meson pkgconf
    wine protontricks winetricks gamescope mangohud
    vulkaninfo vkcube spirv-val spirv-opt spirv-link glslangValidator
    nvidia-smi nvtop nvidia-settings
    perf bpftrace strace gdb winedbg tracy-capture tracy-profiler hyperfine btop
    renderdoccmd qrenderdoc ghidra java objdump readelf 7z
    python3 graft shellcheck
)
mode=${1:-all}
missing=0
for cmd in "${want[@]}"; do
    if command -v "$cmd" >/dev/null 2>&1; then
        [[ $mode == --missing ]] || printf 'present  %s\n' "$cmd"
    else
        printf 'MISSING  %s\n' "$cmd" >&2
        missing=$((missing + 1))
    fi
done
[[ $mode == --missing ]] && echo "tooling: $missing missing" >&2
exit 0
