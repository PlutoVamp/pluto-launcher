#!/usr/bin/env bash
# HV3 (Phase 2 p1a): launch a native (non-Proton) backend drop-in.
#
#   scripts/native-run.sh native-vulkan|xcl <title> [backend arguments ...]
#
# Contract (docs/reviews/2026-11-30-backend-interface-spec.md): the binary is
# $PLUTO_CACHE/native/<backend>-<commit:0:12>/<backend>, or PLUTO_BACKEND_DIR
# / PLUTO_BACKEND_EXE override it. Preflight fails fast; there is NEVER a
# Proton fallback. This launcher only sets the shared guardrail defaults and
# passes the title + arguments to the backend, whose own CLI is out of scope.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"

backend=${1:?usage: native-run.sh <backend> <title> [args ...]}
shift
[[ $# -ge 1 ]] || { echo "native-run.sh: no title given" >&2; exit 2; }
title=$1; shift
pluto_backend "$backend" >/dev/null || exit 2
case "$backend" in
    pluto-nvidia|protonida)
        echo "native-run.sh: $backend is a Proton backend; use run.sh" >&2
        exit 2 ;;
esac
pluto_backend_preflight "$backend" || exit 2
dir=$(pluto_native_backend_dir "$backend")
exe="${PLUTO_BACKEND_EXE:-$dir/$backend}"

# Preserve the Phase 1 guardrails where they apply to a native backend: budget
# and BAR cap, plus the shader-cache isolation (harmless if a backend ignores
# them). Values already set by the caller are never overwritten.
default() { [[ -n "${!1+x}" ]] || export "$1=$2"; }
default PLUTO_GPU_GUARDS 1
default VRAM_BUDGET_MB 7500
default PLUTO_WINDOWS_BAR_MB 512
export PLUTO_GPU_GUARDS VRAM_BUDGET_MB PLUTO_WINDOWS_BAR_MB
export __GL_SHADER_DISK_CACHE=1
default __GL_SHADER_DISK_CACHE_PATH "$PLUTO_CACHE/native/$backend-glcache"
default __GL_SHADER_DISK_CACHE_SIZE 12884901888
default __GL_SHADER_DISK_CACHE_SKIP_CLEANUP 1
default __GL_SHADER_DISK_CACHE_APP_NAME pluto

echo "native-run.sh: backend $backend, exe $exe (no Proton); title $title" >&2
# The same manifest line (config.sh), printed where this backend's own
# environment is final: run.sh execs this script before any Proton-side
# export exists, and the guardrails above are set here, so the manifest
# belongs at this exec, not at run.sh's.
pluto_launch_manifest "${dir##*/}" "$backend" "$exe"
exec "$exe" "$title" "$@"
