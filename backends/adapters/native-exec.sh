#!/usr/bin/env bash
# backends/adapters/native-exec.sh — Direct ELF adapter for native-vulkan / xcl.
# Fail-fast: never falls back to Proton/Wine. Zero root.

_native_backend_name() {
    printf '%s\n' "${VARIANT_ID:-${PLUTO_BACKEND:-native-vulkan}}"
}

_native_backend_dir() {
    local backend
    backend="$(_native_backend_name)"
    if [[ -n "${PLUTO_BACKEND_DIR:-}" ]]; then
        printf '%s\n' "$PLUTO_BACKEND_DIR"
        return 0
    fi
    local cache_root="${PLUTO_CACHE:-${HOME}/.cache/pluto-launcher}"
    local base="${cache_root}/native"
    local newest="" d
    shopt -s nullglob
    for d in "${base}/${backend}-"*; do
        [[ -d "$d" ]] || continue
        if [[ -z "$newest" || "$d" -nt "$newest" ]]; then
            newest="$d"
        fi
    done
    shopt -u nullglob
    if [[ -n "$newest" ]]; then
        printf '%s\n' "$newest"
        return 0
    fi
    printf '%s/%s\n' "$base" "$backend"
}

backend_resolve_exe() {
    if [[ -n "${PLUTO_BACKEND_EXE:-}" ]]; then
        printf '%s\n' "$PLUTO_BACKEND_EXE"
        return 0
    fi
    local dir backend
    dir="$(_native_backend_dir)"
    backend="$(_native_backend_name)"
    printf '%s/%s\n' "$dir" "$backend"
}

backend_preflight() {
    local exe backend
    backend="$(_native_backend_name)"
    exe="$(backend_resolve_exe)"
    if [[ -z "$exe" || ! -f "$exe" || ! -x "$exe" ]]; then
        printf 'native-exec: executable not found or not executable for %s: %s (no Proton fallback)\n' \
            "$backend" "${exe:-<unset>}" >&2
        return 1
    fi
    return 0
}

backend_export_env() {
    local backend cache_root glcache run_dir
    backend="$(_native_backend_name)"
    cache_root="${PLUTO_CACHE:-${HOME}/.cache/pluto-launcher}"
    glcache="${PLUTO_NV_CACHE:-${cache_root}/native/${backend}-glcache}"
    run_dir="${CHARON_RUN_DIR:-${cache_root}/runs/${CHARON_RUN_ID:-${backend}-$$}}"

    mkdir -p "$glcache" "$run_dir" || return 1

    export PLUTO_GPU_GUARDS="${PLUTO_GPU_GUARDS:-1}"
    export VRAM_BUDGET_MB="${VRAM_BUDGET_MB:-7500}"
    export PLUTO_WINDOWS_BAR_MB="${PLUTO_WINDOWS_BAR_MB:-512}"

    export __GL_SHADER_DISK_CACHE=1
    export __GL_SHADER_DISK_CACHE_PATH="$glcache"
    export __GL_SHADER_DISK_CACHE_SIZE=12884901888
    export __GL_SHADER_DISK_CACHE_SKIP_CLEANUP=1
    export __GL_SHADER_DISK_CACHE_APP_NAME="pluto"

    export CHARON_RUN_DIR="$run_dir"
    export CHARON_READY_FILE="${CHARON_READY_FILE:-${run_dir}/ready}"
    export CHARON_METRICS_JSONL="${CHARON_METRICS_JSONL:-${run_dir}/metrics.jsonl}"
    export CHARON_PIDFILE="${CHARON_PIDFILE:-${run_dir}/backend.pid}"
    return 0
}

_native_use_systemd_scope() {
    [[ "${CHARON_NO_SYSTEMD_SCOPE:-0}" == "1" ]] && return 1
    command -v systemd-run >/dev/null 2>&1 || return 1
    command -v systemctl >/dev/null 2>&1 || return 1
    systemctl --user show-environment >/dev/null 2>&1
}

backend_launch() {
    local mode="${1:-run}"
    shift || true

    backend_preflight || return 1
    backend_export_env || return 1

    local exe run_id unit pid rc=0
    exe="$(backend_resolve_exe)"
    run_id="${CHARON_RUN_ID:-$(_native_backend_name)-$$}"
    unit="charon-${run_id}"

    rm -f "$CHARON_READY_FILE" "$CHARON_PIDFILE"

    if _native_use_systemd_scope; then
        export CHARON_SCOPE_UNIT="${unit}.scope"
        if [[ "${CHARON_LAUNCH_BG:-0}" == "1" ]]; then
            systemd-run --user --scope --quiet --unit="$unit" -- env CHARON_MODE="$mode" "$exe" "$@" &
            pid=$!
            printf '%s\n' "$pid" > "$CHARON_PIDFILE"
            return 0
        fi
        systemd-run --user --scope --quiet --unit="$unit" -- env CHARON_MODE="$mode" "$exe" "$@"
        return $?
    fi

    export CHARON_SCOPE_UNIT=""
    CHARON_MODE="$mode" "$exe" "$@" &
    pid=$!
    printf '%s\n' "$pid" > "$CHARON_PIDFILE"

    if [[ "${CHARON_LAUNCH_BG:-0}" == "1" ]]; then
        return 0
    fi

    wait "$pid" || rc=$?
    rm -f "$CHARON_PIDFILE"
    return "$rc"
}

backend_pids() {
    local scope_unit="${1:-${CHARON_SCOPE_UNIT:-}}"
    local pidfile="${2:-${CHARON_PIDFILE:-}}"
    local cg_path pid

    if [[ -n "$scope_unit" ]] && command -v systemctl >/dev/null 2>&1; then
        cg_path="$(systemctl --user show -p ControlGroup --value "$scope_unit" 2>/dev/null || true)"
        if [[ -n "$cg_path" && -r "/sys/fs/cgroup${cg_path}/cgroup.procs" ]]; then
            cat "/sys/fs/cgroup${cg_path}/cgroup.procs"
            return 0
        fi
    fi

    if [[ -n "$pidfile" && -r "$pidfile" ]]; then
        IFS= read -r pid < "$pidfile" || true
        if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
            printf '%s\n' "$pid"
            return 0
        fi
    fi
    return 0
}

backend_parse_ready() {
    local ready_file="${1:-${CHARON_READY_FILE:-}}"
    [[ -n "$ready_file" && -s "$ready_file" ]]
}
