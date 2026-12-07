# shellcheck shell=bash
# Which graphics card the game would draw on, and the AMD side of the card
# helpers (memory, faults). Sourced by scripts/config.sh. Track E in the gate record:
# AMD is experimental, opt-in with PLUTO_EXPERIMENTAL_AMD=1, and nothing here
# changes what an NVIDIA PC does.
#
# PLUTO_SYSFS_DRM (default /sys/class/drm) lets the tests fake the cards.

# An AMD card counts as the game's card only with this much memory: the
# integrated GPU of a Ryzen desktop chip reports 512 MB and must not.
PLUTO_AMD_MIN_VRAM_MB=${PLUTO_AMD_MIN_VRAM_MB:-2048}

_drm_root() { echo "${PLUTO_SYSFS_DRM:-/sys/class/drm}"; }

# The AMD card with the most memory, at least PLUTO_AMD_MIN_VRAM_MB:
# its device directory. Nothing when there is none.
amd_card_dir() {
    local c best="" best_mb=0 mb bytes
    for c in "$(_drm_root)"/card[0-9]*; do
        [[ "${c##*/}" == *-* ]] && continue    # card1-DP-1 and the like: connectors
        [[ "$(cat "$c/device/vendor" 2>/dev/null)" == 0x1002 ]] || continue
        bytes=$(cat "$c/device/mem_info_vram_total" 2>/dev/null) || continue
        [[ "$bytes" =~ ^[0-9]+$ ]] || continue
        mb=$(( bytes / 1048576 ))
        if (( mb >= PLUTO_AMD_MIN_VRAM_MB && mb > best_mb )); then
            best="$c/device"; best_mb=$mb
        fi
    done
    [[ -n "$best" ]] && echo "$best"
    return 0
}

# nvidia, amd or none. An NVIDIA card wins (an AMD iGPU beside it is the
# desktop's, not the game's); an AMD card counts only per amd_card_dir.
gpu_vendor() {
    if grep -qs 0x10de "$(_drm_root)"/card[0-9]*/device/vendor; then
        echo nvidia
    elif [[ -n "$(amd_card_dir)" ]]; then
        echo amd
    else
        echo none
    fi
}

# The AMD card's memory in MB, like card_mb: amd_card_mb used, or total.
# Nothing without such a card.
amd_card_mb() {
    local d bytes
    d=$(amd_card_dir)
    [[ -n "$d" ]] || return 0
    bytes=$(cat "$d/mem_info_vram_$1" 2>/dev/null) || return 0
    [[ "$bytes" =~ ^[0-9]+$ ]] && echo $(( bytes / 1048576 ))
    return 0
}

# The amdgpu driver's fault lines in a kernel log on stdin, the AMD
# counterpart of game_xid: a ring that timed out, a GPU reset or recovery,
# a page or protection fault. One line each, as the kernel wrote it.
amd_faults() {
    grep -E 'amdgpu.*(ring [^ ]+ timeout|GPU reset|GPU recovery|gpu reset|VM_L2_PROTECTION_FAULT|\[gfxhub\] page fault|\[mmhub\] page fault|GPU fault detected|device lost)' || true
}

# The environment an AMD launch adds: Mesa's shader cache sized and kept
# for the game, as run.sh does NVIDIA's (__GL_SHADER_DISK_CACHE_*), and the
# NVIDIA-only switches left out. $1: the cache directory.
amd_env() {
    export MESA_SHADER_CACHE_DIR="${MESA_SHADER_CACHE_DIR-$1}"
    export MESA_SHADER_CACHE_MAX_SIZE="${MESA_SHADER_CACHE_MAX_SIZE-12G}"
    # The title's DLSS path needs NVAPI; on AMD it must stay unseen.
    export DXVK_ENABLE_NVAPI=0
    unset PROTON_ENABLE_NVAPI
}
