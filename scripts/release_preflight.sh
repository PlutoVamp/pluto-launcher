#!/usr/bin/env bash
# release_preflight.sh — Pluto Launcher release hardware preflight (Task A8 / R7)
#
# Read-only hardware & host envelope gate (no sudo, no package manager, no network,
# no writes outside the cache directory).
#
# Usage:
#   ./release_preflight.sh            # human-readable checks, exit 0/1
#   ./release_preflight.sh --quiet    # only FAIL lines + final summary, exit 0/1
#   ./release_preflight.sh --json     # one-line JSON object, exit 0/1
#   ./release_preflight.sh --self-test

set -uo pipefail

readonly REQUIRED_DRIVER="620.85.02"
readonly MIN_VRAM_MIB=12000
readonly MIN_KERNEL="7.3.4"
readonly MIN_RAM_GIB=23
readonly MIN_RAM_KIB=$((MIN_RAM_GIB * 1024 * 1024))
readonly MIN_SWAP_GIB=8
readonly MIN_SWAP_KIB=$((MIN_SWAP_GIB * 1024 * 1024))
readonly MIN_DISK_GIB=100
readonly MIN_DISK_KIB=$((MIN_DISK_GIB * 1024 * 1024))
readonly MIN_MAP_COUNT=1048576
readonly MIN_NPROC=8
readonly MIN_CACHE_DISK_GIB=10
readonly MIN_CACHE_DISK_KIB=$((MIN_CACHE_DISK_GIB * 1024 * 1024))
ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"

declare -a CHECK_NAMES=()
declare -a CHECK_OKS=()
declare -a CHECK_HUMAN=()
declare -a CHECK_JSON=()

SELF_TEST_TMP=""

usage() {
    printf 'Usage: %s [--quiet | --json | --self-test]\n' "$0" >&2
}

record_check() {
    local name="$1"
    local ok="$2"
    local human_detail="$3"
    local json_detail="$4"
    CHECK_NAMES+=("$name")
    CHECK_OKS+=("$ok")
    CHECK_HUMAN+=("$human_detail")
    CHECK_JSON+=("$json_detail")
}

trim_ws() {
    local s="$1"
    s="${s#"${s%%[![:space:]]*}"}"
    s="${s%"${s##*[![:space:]]}"}"
    printf '%s' "$s"
}

json_escape() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//$'\t'/\\t}"
    s="${s//$'\r'/\\r}"
    s="${s//$'\n'/\\n}"
    printf '%s' "$s"
}

format_gib_from_kib() {
    local kib="$1"
    awk -v k="$kib" 'BEGIN { printf "%.1f", k / 1048576.0 }'
}

# Compare two numeric version tuples a >= b (e.g. 7.3.10 >= 7.3.4).
# Returns 0 if a >= b, 1 otherwise.
version_ge() {
    local lhs="$1"
    local rhs="$2"
    local -a la=()
    local -a ra=()
    local IFS='.'
    read -r -a la <<< "$lhs"
    read -r -a ra <<< "$rhs"

    local max_len="${#la[@]}"
    if (( ${#ra[@]} > max_len )); then
        max_len="${#ra[@]}"
    fi

    local i lv rv
    for (( i = 0; i < max_len; i++ )); do
        lv="${la[i]:-0}"
        rv="${ra[i]:-0}"
        if [[ ! "$lv" =~ ^[0-9]+$ || ! "$rv" =~ ^[0-9]+$ ]]; then
            return 1
        fi
        if (( 10#$lv > 10#$rv )); then
            return 0
        fi
        if (( 10#$lv < 10#$rv )); then
            return 1
        fi
    done
    return 0
}

check_nvidia() {
    if ! command -v nvidia-smi >/dev/null 2>&1; then
        record_check "gpu" "false" \
            "nvidia-smi not found in PATH; install NVIDIA driver ${REQUIRED_DRIVER} and ensure nvidia-smi is accessible" \
            "nvidia-smi not found in PATH; install NVIDIA driver ${REQUIRED_DRIVER}"
        record_check "driver" "false" \
            "cannot query driver (nvidia-smi unavailable); required exact version ${REQUIRED_DRIVER}" \
            "nvidia-smi unavailable; required driver ${REQUIRED_DRIVER}"
        record_check "vram" "false" \
            "cannot query VRAM (nvidia-smi unavailable); required >= ${MIN_VRAM_MIB} MiB" \
            "nvidia-smi unavailable; required >= ${MIN_VRAM_MIB} MiB"
        return
    fi

    local drv_raw=""
    local drv_rc=0
    drv_raw="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null)" || drv_rc=$?

    local vram_raw=""
    local vram_rc=0
    vram_raw="$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits 2>/dev/null)" || vram_rc=$?

    local first_drv=""
    local line=""
    if (( drv_rc == 0 )) && [[ -n "$drv_raw" ]]; then
        while IFS= read -r line; do
            line="$(trim_ws "$line")"
            if [[ -n "$line" ]]; then
                first_drv="$line"
                break
            fi
        done <<< "$drv_raw"
    fi

    local max_vram=-1
    local gpu_count=0
    if (( vram_rc == 0 )) && [[ -n "$vram_raw" ]]; then
        while IFS= read -r line; do
            line="$(trim_ws "$line")"
            if [[ "$line" =~ ^[0-9]+$ ]]; then
                gpu_count=$((gpu_count + 1))
                if (( 10#$line > max_vram )); then
                    max_vram=$((10#$line))
                fi
            fi
        done <<< "$vram_raw"
    fi

    # 1. gpu
    if (( drv_rc == 0 && vram_rc == 0 && gpu_count > 0 )) && [[ -n "$first_drv" ]]; then
        record_check "gpu" "true" \
            "NVIDIA GPU detected (${gpu_count} device(s))" \
            "NVIDIA GPU detected (${gpu_count} device(s))"
    else
        record_check "gpu" "false" \
            "no NVIDIA GPU reported by nvidia-smi; install a supported >= 12 GB NVIDIA GPU and driver ${REQUIRED_DRIVER}" \
            "no NVIDIA GPU reported by nvidia-smi; install driver ${REQUIRED_DRIVER}"
    fi

    # 2. driver
    if [[ -z "$first_drv" ]]; then
        record_check "driver" "false" \
            "failed to read NVIDIA driver version; install exact version ${REQUIRED_DRIVER}" \
            "failed to read NVIDIA driver version; required ${REQUIRED_DRIVER}"
    elif [[ "$first_drv" == "$REQUIRED_DRIVER" ]]; then
        record_check "driver" "true" \
            "NVIDIA driver ${first_drv} matches required ${REQUIRED_DRIVER}" \
            "NVIDIA driver ${first_drv} matches required ${REQUIRED_DRIVER}"
    else
        record_check "driver" "false" \
            "loaded NVIDIA driver ${first_drv} does not match required ${REQUIRED_DRIVER}; install exact driver ${REQUIRED_DRIVER}" \
            "loaded ${first_drv}, required ${REQUIRED_DRIVER}"
    fi

    # 3. vram
    if (( max_vram < 0 )); then
        record_check "vram" "false" \
            "failed to read GPU VRAM via nvidia-smi; required >= ${MIN_VRAM_MIB} MiB" \
            "failed to read GPU VRAM; required >= ${MIN_VRAM_MIB} MiB"
    elif (( max_vram >= MIN_VRAM_MIB )); then
        record_check "vram" "true" \
            "${max_vram} MiB total (>= ${MIN_VRAM_MIB} MiB required)" \
            "${max_vram} MiB total (>= ${MIN_VRAM_MIB} MiB)"
    else
        record_check "vram" "false" \
            "${max_vram} MiB total is below required ${MIN_VRAM_MIB} MiB; use an NVIDIA GPU with at least 12 GB VRAM" \
            "${max_vram} MiB total < required ${MIN_VRAM_MIB} MiB"
    fi
}

check_kernel() {
    local rel=""
    rel="$(uname -r 2>/dev/null)" || rel=""
    local prefix=""
    if [[ "$rel" =~ ^([0-9]+(\.[0-9]+){1,2}) ]]; then
        prefix="${BASH_REMATCH[1]}"
    fi

    if [[ -z "$prefix" ]]; then
        record_check "kernel" "false" \
            "could not parse kernel version from uname -r ('${rel}'); upgrade Linux kernel to >= ${MIN_KERNEL}" \
            "unparseable kernel version; required >= ${MIN_KERNEL}"
    elif version_ge "$prefix" "$MIN_KERNEL"; then
        record_check "kernel" "true" \
            "kernel ${rel} (prefix ${prefix} >= ${MIN_KERNEL})" \
            "kernel ${prefix} >= ${MIN_KERNEL}"
    else
        record_check "kernel" "false" \
            "kernel ${rel} (prefix ${prefix}) is older than required ${MIN_KERNEL}; upgrade kernel to >= ${MIN_KERNEL}" \
            "kernel ${prefix} < required ${MIN_KERNEL}"
    fi
}

check_avx2() {
    local cpuinfo="${PLUTO_PREFLIGHT_CPUINFO:-/proc/cpuinfo}"
    if [[ ! -r "$cpuinfo" ]]; then
        record_check "avx2" "false" \
            "cannot read ${cpuinfo}; ensure /proc is mounted and CPU supports AVX2" \
            "cannot read cpuinfo; CPU must support AVX2"
        return
    fi

    if awk '/^flags[[:space:]]*:/ { for (i = 1; i <= NF; i++) if ($i == "avx2") found = 1 } END { exit(found ? 0 : 1) }' "$cpuinfo"; then
        record_check "avx2" "true" \
            "AVX2 flag present" \
            "AVX2 flag present"
    else
        record_check "avx2" "false" \
            "AVX2 CPU instruction set not present; a host CPU with AVX2 is required" \
            "AVX2 CPU flag missing; AVX2-capable CPU required"
    fi
}

check_mem_and_swap() {
    local meminfo="${PLUTO_PREFLIGHT_MEMINFO:-/proc/meminfo}"
    if [[ ! -r "$meminfo" ]]; then
        record_check "ram" "false" \
            "cannot read ${meminfo}; ensure /proc is mounted and host has >= ${MIN_RAM_GIB} GiB RAM" \
            "cannot read meminfo; required >= ${MIN_RAM_GIB} GiB RAM"
        record_check "swap" "false" \
            "cannot read ${meminfo}; ensure /proc is mounted and host has >= ${MIN_SWAP_GIB} GiB swap" \
            "cannot read meminfo; required >= ${MIN_SWAP_GIB} GiB swap"
        return
    fi

    local mem_kib=""
    local swap_kib=""
    mem_kib="$(awk '/^MemTotal:/ { print $2; exit }' "$meminfo")"
    swap_kib="$(awk '/^SwapTotal:/ { print $2; exit }' "$meminfo")"

    if [[ ! "$mem_kib" =~ ^[0-9]+$ ]]; then
        record_check "ram" "false" \
            "could not parse MemTotal from ${meminfo}; host requires >= ${MIN_RAM_GIB} GiB RAM" \
            "could not parse MemTotal; required >= ${MIN_RAM_GIB} GiB"
    else
        local ram_gib=""
        ram_gib="$(format_gib_from_kib "$mem_kib")"
        if (( 10#$mem_kib >= MIN_RAM_KIB )); then
            record_check "ram" "true" \
                "${ram_gib} GiB MemTotal (>= ${MIN_RAM_GIB} GiB required)" \
                "${ram_gib} GiB >= ${MIN_RAM_GIB} GiB"
        else
            record_check "ram" "false" \
                "${ram_gib} GiB MemTotal is below required ${MIN_RAM_GIB} GiB; upgrade host RAM to at least ${MIN_RAM_GIB} GiB" \
                "${ram_gib} GiB < required ${MIN_RAM_GIB} GiB"
        fi
    fi

    if [[ ! "$swap_kib" =~ ^[0-9]+$ ]]; then
        record_check "swap" "false" \
            "could not parse SwapTotal from ${meminfo}; configure >= ${MIN_SWAP_GIB} GiB swap" \
            "could not parse SwapTotal; required >= ${MIN_SWAP_GIB} GiB"
    else
        local swap_gib=""
        swap_gib="$(format_gib_from_kib "$swap_kib")"
        if (( 10#$swap_kib >= MIN_SWAP_KIB )); then
            record_check "swap" "true" \
                "${swap_gib} GiB SwapTotal (>= ${MIN_SWAP_GIB} GiB required)" \
                "${swap_gib} GiB >= ${MIN_SWAP_GIB} GiB"
        else
            record_check "swap" "false" \
                "${swap_gib} GiB SwapTotal is below required ${MIN_SWAP_GIB} GiB; enable at least ${MIN_SWAP_GIB} GiB of swap" \
                "${swap_gib} GiB < required ${MIN_SWAP_GIB} GiB"
        fi
    fi
}

check_disk() {
    local target_dir=""
    local source_var=""

    if [[ -n "${PLUTO_GAME_DIR:-}" ]]; then
        target_dir="$PLUTO_GAME_DIR"
        source_var="PLUTO_GAME_DIR"
    elif [[ -n "${PLUTO_GAME:-}" ]]; then
        target_dir="$(dirname -- "$PLUTO_GAME")"
        source_var="PLUTO_GAME"
    elif [[ -n "${PLUTO_GAME_EXE:-}" ]]; then
        target_dir="$(dirname -- "$PLUTO_GAME_EXE")"
        source_var="PLUTO_GAME_EXE"
    else
        record_check "disk" "false" \
            "game directory not configured; set PLUTO_GAME_DIR or PLUTO_GAME so free disk space (>= ${MIN_DISK_GIB} GiB) can be checked" \
            "set PLUTO_GAME_DIR or PLUTO_GAME (required >= ${MIN_DISK_GIB} GiB free)"
        return
    fi

    if [[ ! -d "$target_dir" ]]; then
        record_check "disk" "false" \
            "game directory from ${source_var} does not exist (${target_dir}); set PLUTO_GAME_DIR or PLUTO_GAME to an existing path" \
            "directory from ${source_var} does not exist; set PLUTO_GAME_DIR or PLUTO_GAME"
        return
    fi

    local avail_kib=""
    local df_rc=0
    avail_kib="$(df -Pk -- "$target_dir" 2>/dev/null | awk 'NR == 2 { print $4 }')" || df_rc=$?

    if (( df_rc != 0 )) || [[ ! "$avail_kib" =~ ^[0-9]+$ ]]; then
        record_check "disk" "false" \
            "failed to query free disk space for ${target_dir} (${source_var}); ensure the volume is mounted with >= ${MIN_DISK_GIB} GiB free" \
            "failed to query free space for ${source_var}; required >= ${MIN_DISK_GIB} GiB"
        return
    fi

    local avail_gib=""
    avail_gib="$(format_gib_from_kib "$avail_kib")"
    if (( 10#$avail_kib >= MIN_DISK_KIB )); then
        record_check "disk" "true" \
            "${avail_gib} GiB free on ${target_dir} (>= ${MIN_DISK_GIB} GiB required)" \
            "${avail_gib} GiB free (>= ${MIN_DISK_GIB} GiB)"
    else
        record_check "disk" "false" \
            "${avail_gib} GiB free on ${target_dir} is below required ${MIN_DISK_GIB} GiB; free space on the game volume" \
            "${avail_gib} GiB free < required ${MIN_DISK_GIB} GiB"
    fi
}

check_game() {
    local game_exe=""
    local source_var=""

    if [[ -n "${PLUTO_GAME_EXE:-}" ]]; then
        game_exe="$PLUTO_GAME_EXE"
        source_var="PLUTO_GAME_EXE"
    elif [[ -n "${PLUTO_GAME:-}" ]]; then
        game_exe="$PLUTO_GAME"
        source_var="PLUTO_GAME"
    else
        record_check "game" "false" \
            "PLUTO_GAME_EXE (or PLUTO_GAME) is unset; set PLUTO_GAME_EXE to the title executable path" \
            "PLUTO_GAME_EXE (or PLUTO_GAME) is unset"
        return
    fi

    if [[ -f "$game_exe" && -r "$game_exe" ]]; then
        record_check "game" "true" \
            "readable title executable found via ${source_var} (${game_exe})" \
            "readable title executable found (${source_var})"
    else
        record_check "game" "false" \
            "title executable from ${source_var} is missing or unreadable (${game_exe}); set PLUTO_GAME_EXE to a readable file" \
            "title executable from ${source_var} is missing or unreadable"
    fi
}

check_map_count() {
    local mapcount_file="${PLUTO_PREFLIGHT_MAPCOUNT:-/proc/sys/vm/max_map_count}"
    if [[ ! -r "$mapcount_file" ]]; then
        record_check "map_count" "false" \
            "cannot read ${mapcount_file}; ensure /proc is mounted and vm.max_map_count >= ${MIN_MAP_COUNT}" \
            "cannot read max_map_count; required >= ${MIN_MAP_COUNT}"
        return
    fi

    local raw=""
    raw="$(trim_ws "$(cat -- "$mapcount_file" 2>/dev/null)")"
    if [[ ! "$raw" =~ ^[0-9]+$ ]]; then
        record_check "map_count" "false" \
            "could not parse vm.max_map_count from ${mapcount_file}; set it to >= ${MIN_MAP_COUNT}" \
            "could not parse max_map_count; required >= ${MIN_MAP_COUNT}"
        return
    fi

    if (( 10#$raw >= MIN_MAP_COUNT )); then
        record_check "map_count" "true" \
            "vm.max_map_count ${raw} (>= ${MIN_MAP_COUNT} required)" \
            "${raw} >= ${MIN_MAP_COUNT}"
    else
        record_check "map_count" "false" \
            "vm.max_map_count ${raw} is below required ${MIN_MAP_COUNT}; set vm.max_map_count=${MIN_MAP_COUNT} (sysctl -w vm.max_map_count=${MIN_MAP_COUNT})" \
            "${raw} < required ${MIN_MAP_COUNT}"
    fi
}

check_threads() {
    local raw=""
    if [[ -n "${PLUTO_PREFLIGHT_NPROC:-}" ]]; then
        raw="$PLUTO_PREFLIGHT_NPROC"
    else
        raw="$(nproc 2>/dev/null)" || raw=""
    fi
    raw="$(trim_ws "$raw")"

    if [[ ! "$raw" =~ ^[0-9]+$ ]]; then
        record_check "threads" "false" \
            "could not read CPU count via nproc; a host with >= ${MIN_NPROC} CPUs is required" \
            "could not read nproc; required >= ${MIN_NPROC}"
        return
    fi

    if (( 10#$raw >= MIN_NPROC )); then
        record_check "threads" "true" \
            "${raw} CPUs (>= ${MIN_NPROC} required)" \
            "${raw} >= ${MIN_NPROC}"
    else
        record_check "threads" "false" \
            "${raw} CPUs is below required ${MIN_NPROC}; use a host with at least ${MIN_NPROC} CPUs" \
            "${raw} < required ${MIN_NPROC}"
    fi
}

check_cache() {
    local cache_dir=""
    local source_note=""

    if [[ -n "${PLUTO_CACHE_DIR:-}" ]]; then
        cache_dir="$PLUTO_CACHE_DIR"
        source_note="PLUTO_CACHE_DIR"
    elif [[ -n "${HOME:-}" ]]; then
        cache_dir="${PLUTO_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/pluto}"
        source_note="default cache dir"
    else
        record_check "cache" "false" \
            "PLUTO_CACHE_DIR and HOME are unset; set PLUTO_CACHE_DIR to a writable directory" \
            "PLUTO_CACHE_DIR and HOME are unset; set PLUTO_CACHE_DIR"
        return
    fi

    if ! mkdir -p -- "$cache_dir" 2>/dev/null; then
        record_check "cache" "false" \
            "cannot create cache directory (${cache_dir}); check permissions or set PLUTO_CACHE_DIR" \
            "cannot create cache directory (${source_note}); set PLUTO_CACHE_DIR"
        return
    fi

    local probe_file=""
    if probe_file="$(mktemp "${cache_dir}/.preflight.XXXXXX" 2>/dev/null)"; then
        rm -f -- "$probe_file" 2>/dev/null || true
        record_check "cache" "true" \
            "cache directory is writable (${cache_dir})" \
            "cache directory is writable (${source_note})"
    else
        record_check "cache" "false" \
            "cache directory is not writable (${cache_dir}); fix permissions or set PLUTO_CACHE_DIR" \
            "cache directory is not writable (${source_note}); set PLUTO_CACHE_DIR"
    fi

    local avail_kib=""
    local df_rc=0
    avail_kib="$(df -Pk -- "$cache_dir" 2>/dev/null | awk 'NR == 2 { print $4 }')" || df_rc=$?

    if (( df_rc != 0 )) || [[ ! "$avail_kib" =~ ^[0-9]+$ ]]; then
        record_check "cache_disk" "false" \
            "failed to query free disk space for ${cache_dir}; ensure the volume has >= ${MIN_CACHE_DISK_GIB} GiB free" \
            "failed to query free space for ${source_note}; required >= ${MIN_CACHE_DISK_GIB} GiB"
        return
    fi

    local avail_gib=""
    avail_gib="$(format_gib_from_kib "$avail_kib")"
    if (( 10#$avail_kib >= MIN_CACHE_DISK_KIB )); then
        record_check "cache_disk" "true" \
            "${avail_gib} GiB free on cache volume (>= ${MIN_CACHE_DISK_GIB} GiB required)" \
            "${avail_gib} GiB free (>= ${MIN_CACHE_DISK_GIB} GiB)"
    else
        record_check "cache_disk" "false" \
            "${avail_gib} GiB free on cache volume is below required ${MIN_CACHE_DISK_GIB} GiB; free space on the cache filesystem" \
            "${avail_gib} GiB free < required ${MIN_CACHE_DISK_GIB} GiB"
    fi
}

check_build() {
    local base_exe=""
    local source_note=""

    if [[ -n "${PLUTO_BASE_EXE:-}" ]]; then
        base_exe="$PLUTO_BASE_EXE"
        if [[ -f "$base_exe" && -x "$base_exe" ]]; then
            record_check "build" "true" \
                "prepared base executable found via PLUTO_BASE_EXE (${base_exe})" \
                "prepared base executable found (PLUTO_BASE_EXE)"
        elif [[ -f "$base_exe" ]]; then
            record_check "build" "false" \
                "PLUTO_BASE_EXE exists but is not executable (${base_exe}); run chmod +x or rebuild base" \
                "PLUTO_BASE_EXE exists but is not executable"
        else
            record_check "build" "false" \
                "PLUTO_BASE_EXE not found (${base_exe}); build the prepared base or set PLUTO_BASE_EXE" \
                "PLUTO_BASE_EXE not found; set PLUTO_BASE_EXE"
        fi
        return
    fi

    # Authoritative when base.sh is available: the exe run.sh will launch for
    # this build. Without it, a stale protonida base satisfied R0 while the
    # release build was missing.
    if [[ -z "${SELF_TEST_TMP:-}" && -x "$ROOT/scripts/base.sh" ]]; then
        local want="${PLUTO_BUILD:-pluto-nvidia}" asked=""
        asked="$(PLUTO_BASE_PATH_ONLY=1 "$ROOT/scripts/base.sh" "$want" 2>/dev/null || true)"
        if [[ -n "$asked" ]]; then
            if [[ -x "$asked" ]]; then
                record_check "build" "true" \
                    "prepared base executable found for PLUTO_BUILD=$want (${asked})" \
                    "prepared base executable found for PLUTO_BUILD=$want"
            else
                record_check "build" "false" \
                    "the base for PLUTO_BUILD=$want is not built (${asked} missing); run scripts/base.sh $want" \
                    "base for PLUTO_BUILD=$want is not built"
            fi
            return
        fi
    fi

    if [[ -n "${HOME:-}" ]]; then
        local -a candidates=()
        local prev_nullglob=0
        if shopt -q nullglob; then
            prev_nullglob=1
        fi
        shopt -s nullglob
        candidates=("${HOME}"/.cache/pluto/bases/*/target/x86_64-pc-windows-msvc/release/pluto.exe)
        if (( prev_nullglob == 0 )); then
            shopt -u nullglob
        fi

        # Prefer the base run.sh will actually launch (PLUTO_BUILD, default
        # pluto-nvidia). The glob is alphabetical, so without this a stale
        # protonida base would satisfy R0 while the release build is missing.
        local want="${PLUTO_BUILD:-pluto-nvidia}"
        local cand=""
        for cand in "${candidates[@]}"; do
            if [[ -f "$cand" && -x "$cand" && "$cand" == */"$want"-*/target/* ]]; then
                base_exe="$cand"
                source_note="base for PLUTO_BUILD=$want"
                break
            fi
        done
        for cand in "${candidates[@]}"; do
            if [[ -n "$base_exe" ]]; then break; fi
            if [[ -f "$cand" && -x "$cand" ]]; then
                base_exe="$cand"
                source_note="default prepared base (no base for PLUTO_BUILD=$want)"
                break
            fi
        done
    fi

    if [[ -n "$base_exe" ]]; then
        record_check "build" "true" \
            "prepared base executable found (${base_exe})" \
            "prepared base executable found (${source_note})"
    else
        record_check "build" "false" \
            "PLUTO_BASE_EXE is unset and no prepared executable was found in the default base cache; run setup/build or set PLUTO_BASE_EXE" \
            "PLUTO_BASE_EXE is unset and no default prepared base found"
    fi
}

run_all_checks() {
    CHECK_NAMES=()
    CHECK_OKS=()
    CHECK_HUMAN=()
    CHECK_JSON=()

    check_nvidia
    check_kernel
    check_avx2
    check_mem_and_swap
    check_map_count
    check_threads
    check_disk
    check_game
    check_cache
    check_build
}

emit_results() {
    local mode="$1"
    local total="${#CHECK_NAMES[@]}"
    local failed=0
    local i

    for (( i = 0; i < total; i++ )); do
        if [[ "${CHECK_OKS[i]}" != "true" ]]; then
            failed=$((failed + 1))
        fi
    done

    local all_ok="true"
    if (( failed > 0 )); then
        all_ok="false"
    fi

    if [[ "$mode" == "json" ]]; then
        printf '{"ok":%s,"checks":[' "$all_ok"
        for (( i = 0; i < total; i++ )); do
            if (( i > 0 )); then
                printf ','
            fi
            printf '{"name":"%s","ok":%s,"detail":"%s"}' \
                "$(json_escape "${CHECK_NAMES[i]}")" \
                "${CHECK_OKS[i]}" \
                "$(json_escape "${CHECK_JSON[i]}")"
        done
        printf ']}\n'
    elif [[ "$mode" == "quiet" ]]; then
        for (( i = 0; i < total; i++ )); do
            if [[ "${CHECK_OKS[i]}" != "true" ]]; then
                printf 'FAIL %s: %s\n' "${CHECK_NAMES[i]}" "${CHECK_HUMAN[i]}"
            fi
        done
        if (( failed == 0 )); then
            printf 'SUMMARY: PASS (%d/%d checks passed)\n' "$total" "$total"
        else
            printf 'SUMMARY: FAIL (%d/%d checks failed)\n' "$failed" "$total"
        fi
    else
        for (( i = 0; i < total; i++ )); do
            if [[ "${CHECK_OKS[i]}" == "true" ]]; then
                printf 'PASS %s: %s\n' "${CHECK_NAMES[i]}" "${CHECK_HUMAN[i]}"
            else
                printf 'FAIL %s: %s\n' "${CHECK_NAMES[i]}" "${CHECK_HUMAN[i]}"
            fi
        done
    fi

    if (( failed == 0 )); then
        return 0
    fi
    return 1
}

cleanup_self_test() {
    if [[ -n "$SELF_TEST_TMP" && -d "$SELF_TEST_TMP" ]]; then
        rm -rf -- "$SELF_TEST_TMP"
    fi
}

make_fixture_env() {
    local case_dir="$1"
    local base_bin="$2"
    local driver_ver="$3"
    local vram_mib="$4"
    local kernel_ver="$5"
    local has_avx2="$6"
    local ram_gib="$7"
    local swap_gib="$8"
    local has_smi="$9"

    local stub_bin="${case_dir}/bin"
    mkdir -p -- "$stub_bin" "${case_dir}/game" "${case_dir}/cache" "${case_dir}/build"

    if [[ "$has_smi" == "1" ]]; then
        cat > "${stub_bin}/nvidia-smi" <<STUB_SMI_EOF
#!/usr/bin/env bash
case "\$*" in
    *driver_version*) printf '%s\n' '${driver_ver}' ;;
    *memory.total*)   printf '%s\n' '${vram_mib}' ;;
    *) exit 1 ;;
esac
STUB_SMI_EOF
        chmod +x "${stub_bin}/nvidia-smi"
    fi

    cat > "${stub_bin}/uname" <<STUB_UNAME_EOF
#!/usr/bin/env bash
printf '%s\n' '${kernel_ver}'
STUB_UNAME_EOF
    chmod +x "${stub_bin}/uname"

    cat > "${stub_bin}/df" <<'STUB_DF_EOF'
#!/usr/bin/env bash
printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\n'
printf '/dev/mock0 262144000 104857600 157286400 40%% /mock\n'
STUB_DF_EOF
    chmod +x "${stub_bin}/df"

    if [[ "$has_avx2" == "1" ]]; then
        printf 'processor\t: 0\nflags\t\t: fpu sse4_2 avx avx2 fma\n' > "${case_dir}/cpuinfo"
    else
        printf 'processor\t: 0\nflags\t\t: fpu sse4_2 avx\n' > "${case_dir}/cpuinfo"
    fi

    local ram_kib=$((ram_gib * 1024 * 1024))
    local swap_kib=$((swap_gib * 1024 * 1024))
    printf 'MemTotal:       %d kB\nSwapTotal:      %d kB\n' "$ram_kib" "$swap_kib" > "${case_dir}/meminfo"

    printf '1048576\n' > "${case_dir}/max_map_count"

    printf 'synthetic\n' > "${case_dir}/game/title.exe"
    printf '#!/usr/bin/env bash\nexit 0\n' > "${case_dir}/build/pluto.exe"
    chmod +x "${case_dir}/build/pluto.exe"

    # Provide minimal isolated PATH so host nvidia-smi cannot leak into fixtures.
    printf '%s:%s' "$stub_bin" "$base_bin"
}

run_fixture() {
    local script_path="$1"
    local case_dir="$2"
    local mock_path="$3"
    local set_game_exe="$4"
    local extra_arg="$5"

    local -a cmd_env=(
        "PATH=${mock_path}"
        "HOME=${case_dir}/home"
        "PLUTO_PREFLIGHT_CPUINFO=${case_dir}/cpuinfo"
        "PLUTO_PREFLIGHT_MEMINFO=${case_dir}/meminfo"
        "PLUTO_PREFLIGHT_MAPCOUNT=${case_dir}/max_map_count"
        "PLUTO_PREFLIGHT_NPROC=8"
        "PLUTO_GAME_DIR=${case_dir}/game"
        "PLUTO_CACHE_DIR=${case_dir}/cache"
        "PLUTO_BASE_EXE=${case_dir}/build/pluto.exe"
    )
    if [[ "$set_game_exe" == "1" ]]; then
        cmd_env+=("PLUTO_GAME_EXE=${case_dir}/game/title.exe")
    fi

    mkdir -p -- "${case_dir}/home"
    if [[ -n "$extra_arg" ]]; then
        env -i "${cmd_env[@]}" bash "$script_path" "$extra_arg" 2>&1
    else
        env -i "${cmd_env[@]}" bash "$script_path" 2>&1
    fi
}

run_self_test() {
    local script_path="$0"
    SELF_TEST_TMP="$(mktemp -d)" || {
        printf 'FAIL self_test_setup: mktemp failed\n' >&2
        return 2
    }
    trap cleanup_self_test EXIT

    # Build an isolated tool dir containing only required standard utilities (no nvidia-smi).
    local base_bin="${SELF_TEST_TMP}/base_bin"
    mkdir -p -- "$base_bin"
    local tool="" tool_path=""
    for tool in bash env awk sed grep mkdir mktemp rm dirname chmod cat tr wc; do
        if tool_path="$(command -v "$tool" 2>/dev/null)"; then
            ln -s -- "$tool_path" "${base_bin}/${tool}"
        fi
    done

    local total=13
    local case_dir="" mock_path="" out="" rc=0

    # Fixture 1: nominal PASS all
    case_dir="${SELF_TEST_TMP}/f1"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4-1-arch" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 0 )) || [[ "$out" == *"FAIL "* ]] || [[ "$out" != *"PASS driver:"* ]] || [[ "$out" != *"PASS vram:"* ]]; then
        printf 'FAIL fixture_1_nominal_pass (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 2: driver 620.73.04 -> FAIL driver naming loaded and required
    case_dir="${SELF_TEST_TMP}/f2"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.73.04" "12227" "7.3.4" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL driver:.*620\.73\.04.*620\.85\.02'; then
        printf 'FAIL fixture_2_wrong_driver (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 3: VRAM 8192 MiB -> FAIL vram
    case_dir="${SELF_TEST_TMP}/f3"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "8192" "7.3.4" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL vram:.*8192'; then
        printf 'FAIL fixture_3_low_vram (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 4: kernel 7.2.9 -> FAIL kernel
    case_dir="${SELF_TEST_TMP}/f4"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.2.9-generic" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL kernel:.*7\.2\.9'; then
        printf 'FAIL fixture_4_old_kernel (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 5: no avx2 in flags -> FAIL avx2
    case_dir="${SELF_TEST_TMP}/f5"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "0" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL avx2:'; then
        printf 'FAIL fixture_5_no_avx2 (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 6: 16 GiB RAM -> FAIL ram
    case_dir="${SELF_TEST_TMP}/f6"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 16 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL ram:'; then
        printf 'FAIL fixture_6_low_ram (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 7: nvidia-smi missing from PATH -> FAIL driver/gpu, no traceback
    case_dir="${SELF_TEST_TMP}/f7"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 30 8 "0")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) \
        || ! printf '%s\n' "$out" | grep -qE '^FAIL gpu:' \
        || ! printf '%s\n' "$out" | grep -qE '^FAIL driver:' \
        || [[ "$out" == *"command not found"* ]] \
        || [[ "$out" == *"Traceback"* ]]; then
        printf 'FAIL fixture_7_missing_nvidia_smi (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 8: PLUTO_GAME_EXE unset -> FAIL game naming the variable
    case_dir="${SELF_TEST_TMP}/f8"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "0" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL game:.*PLUTO_GAME_EXE'; then
        printf 'FAIL fixture_8_unset_game_exe (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 9: kernel 7.3.10 vs min 7.3.4 -> PASS (numeric compare)
    case_dir="${SELF_TEST_TMP}/f9"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.10-1-arch" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 0 )) || ! printf '%s\n' "$out" | grep -qE '^PASS kernel:.*7\.3\.10'; then
        printf 'FAIL fixture_9_numeric_kernel_compare (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 10: --json with fixture 1 -> single-line valid JSON, ok:true, no leaked machine path
    case_dir="${SELF_TEST_TMP}/f10"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "--json")" || rc=$?
    local line_count=0
    line_count="$(printf '%s\n' "$out" | wc -l | tr -d '[:space:]')"
    if (( rc != 0 )) \
        || (( line_count != 1 )) \
        || [[ "$out" != '{"ok":true,"checks":['*']}' ]] \
        || [[ "$out" == *"$SELF_TEST_TMP"* ]]; then
        printf 'FAIL fixture_10_json_output (rc=%d, lines=%s)\n' "$rc" "$line_count"
        return 2
    fi

    # Fixture 11: default map_count fixture (1048576) -> PASS map_count
    case_dir="${SELF_TEST_TMP}/f11"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 30 8 "1")"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 0 )) || ! printf '%s\n' "$out" | grep -qE '^PASS map_count:'; then
        printf 'FAIL fixture_11_map_count_pass (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 12: vm.max_map_count 65530 -> FAIL map_count (max_map_count override)
    case_dir="${SELF_TEST_TMP}/f12"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 30 8 "1")"
    printf '65530\n' > "${case_dir}/max_map_count"
    rc=0
    out="$(run_fixture "$script_path" "$case_dir" "$mock_path" "1" "")" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL map_count:.*65530'; then
        printf 'FAIL fixture_12_low_map_count (rc=%d)\n' "$rc"
        return 2
    fi

    # Fixture 13: nproc 4 -> FAIL threads (PLUTO_PREFLIGHT_NPROC override)
    case_dir="${SELF_TEST_TMP}/f13"
    mock_path="$(make_fixture_env "$case_dir" "$base_bin" "620.85.02" "12227" "7.3.4" "1" 30 8 "1")"
    rc=0
    out="$(env -i "PATH=${mock_path}" "HOME=${case_dir}/home" \
        "PLUTO_PREFLIGHT_CPUINFO=${case_dir}/cpuinfo" \
        "PLUTO_PREFLIGHT_MEMINFO=${case_dir}/meminfo" \
        "PLUTO_PREFLIGHT_MAPCOUNT=${case_dir}/max_map_count" \
        "PLUTO_PREFLIGHT_NPROC=4" \
        "PLUTO_GAME_DIR=${case_dir}/game" "PLUTO_CACHE_DIR=${case_dir}/cache" \
        "PLUTO_BASE_EXE=${case_dir}/build/pluto.exe" \
        bash "$script_path" 2>&1)" || rc=$?
    if (( rc != 1 )) || ! printf '%s\n' "$out" | grep -qE '^FAIL threads:.*4 '; then
        printf 'FAIL fixture_13_low_nproc (rc=%d)\n' "$rc"
        return 2
    fi

    printf 'OK (%d/%d)\n' "$total" "$total"
    return 0
}

main() {
    local mode="human"

    if (( $# > 1 )); then
        usage
        return 2
    fi

    if (( $# == 1 )); then
        case "$1" in
            --quiet)
                mode="quiet"
                ;;
            --json)
                mode="json"
                ;;
            --self-test)
                run_self_test
                return $?
                ;;
            -h|--help)
                usage
                return 0
                ;;
            *)
                usage
                return 2
                ;;
        esac
    fi

    # Pluto: fall back to the game path ./setup.sh saved (not under self-test fixtures).
    if [[ -z "${PLUTO_GAME_EXE:-}${PLUTO_GAME:-}${PLUTO_PREFLIGHT_MEMINFO:-}" ]]; then
        local cfg
        cfg="$(dirname -- "${BASH_SOURCE[0]}")/config.sh"
        if [[ -r "$cfg" ]]; then
            PLUTO_GAME="$(bash -c '. "$1" && load_config >/dev/null 2>&1; printf %s "${GAME:-}"' _ "$cfg" 2>/dev/null)"
            [[ -n "$PLUTO_GAME" ]] && export PLUTO_GAME
        fi
    fi

    run_all_checks
    emit_results "$mode"
    return $?
}

main "$@"
