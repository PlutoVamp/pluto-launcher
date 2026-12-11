# shellcheck shell=bash
# shellcheck disable=SC2034  # preset_console, _res, _upscaler: read by run.sh and the tests
# Resolution and upscaler presets: PLUTO_RES and PLUTO_UPSCALER, turned into
# the runtime switches it already reads. Sourced by run.sh, not run.
# The measurement plan is in README.md.
#
#   PLUTO_RES       720-1080 (default) | 1080 | 1080-1440 | 1440 | 4k
#   PLUTO_UPSCALER  title (default: the title's own) | dlss-<mode> | fsr-<mode>
#                   <mode>: dlaa, quality, balanced, performance, ultraperformance
#
# PLUTO_NVIDIA_RES still works (series-s, 1080to1440, 1440). An explicit
# runtime switch (PLUTO_DLSS_MODE, PLUTO_FSR_PATH, ...) always wins: a preset
# only fills what is not set.

preset_modes="dlaa quality balanced performance ultraperformance"
# The title crashes at load on these: native AA through
# either path stops at a breakpoint, and FSR balanced, performance and ultra
# performance divide by zero; every other DLSS mode runs. Refused
# until a runtime fix lands; gui/play_state.py hides the same list.
preset_crash_modes="dlss-dlaa fsr-dlaa fsr-balanced fsr-performance fsr-ultraperformance"
# The title's FSR path survives only a 1280x720 scene:
# fsr-quality at these outputs. At 1080-1440 (1706x960) and 4k
# (2560x1440) it divides by zero at load like the modes above.
preset_fsr_res="720-1080 1080"

# A value unless the variable is set already.
_preset_default() { [[ -n "${!1+x}" ]] || export "$1=$2"; }

# The resolution preset's name, from PLUTO_RES or the older PLUTO_NVIDIA_RES.
pluto_res_name() {
    local r="${PLUTO_RES:-}"
    if [[ -z "$r" ]]; then
        case "${PLUTO_NVIDIA_RES:-series-s}" in
            series-s) r=720-1080 ;;
            1080to1440) r=1080-1440 ;;
            1440) r=1440 ;;
            *) echo "presets: PLUTO_NVIDIA_RES is series-s, 1080to1440 or 1440 (or use PLUTO_RES)" >&2; return 2 ;;
        esac
    fi
    case "$r" in
        720-1080|1080|1080-1440|1440|4k) echo "$r" ;;
        *) echo "presets: PLUTO_RES=$r is not one of 720-1080, 1080, 1080-1440, 1440, 4k" >&2; return 2 ;;
    esac
}

# DLSS asked the older way, PLUTO_DLSS=<mode>: the runtime turns DLSS on only
# for PLUTO_DLSS=1 and reads the mode from PLUTO_DLSS_MODE, so a mode name in
# PLUTO_DLSS left DLSS silently off. Split it into the two switches.
pluto_dlss_normalize() {
    local v="${PLUTO_DLSS:-}"
    case "$v" in
        ""|0|1|off) return 0 ;;
    esac
    if [[ " $preset_modes " == *" $v "* ]]; then
        export PLUTO_DLSS=1
        _preset_default PLUTO_DLSS_MODE "$v"
        return 0
    fi
    echo "presets: PLUTO_DLSS=$v is not one of 1, off, $preset_modes" >&2
    return 2
}

# Applies PLUTO_RES and PLUTO_UPSCALER. $1: the GPU vendor (nvidia, amd, ...),
# optional $2: card VRAM in MiB (used to gate 12 GB+ 4K/1440p memory defaults).
# Sets preset_console (series-s or series-x) for run.sh's --console.
pluto_apply_presets() {
    local vendor="${1:-nvidia}" mb="${2:-}" res up kind mode
    pluto_dlss_normalize || return 2
    res=$(pluto_res_name) || return 2
    up="${PLUTO_UPSCALER:-title}"
    # Scenes this card cannot draw at the output's size get an upscaler.
    if [[ "$up" == title ]]; then
        case "$res" in
            1080) up=fsr-quality
                echo "presets: PLUTO_RES=1080 draws a 1280x720 scene and the title's FidelityFX scales it (fsr-quality; its native AA crashes)" >&2 ;;
            4k)
                if [[ "$vendor" != nvidia ]]; then
                    echo "presets: PLUTO_RES=4k needs DLSS (an NVIDIA card): the title's FSR path crashes at a 2560x1440 scene " >&2
                    return 2
                fi
                up=dlss-quality
                echo "presets: PLUTO_RES=4k draws a 2560x1440 scene and DLSS scales it (dlss-quality; the title's FSR path crashes there)" >&2 ;;
        esac
    fi
    case "$up" in
        title) kind=title ;;
        dlss-*|fsr-*) kind=${up%%-*}; mode=${up#*-}
            if [[ " $preset_modes " != *" $mode "* ]]; then
                echo "presets: PLUTO_UPSCALER=$up: the mode is one of $preset_modes" >&2; return 2
            fi ;;
        *) echo "presets: PLUTO_UPSCALER=$up is not title, dlss-<mode> or fsr-<mode>" >&2; return 2 ;;
    esac
    if [[ " $preset_crash_modes " == *" $up "* ]]; then
        echo "presets: PLUTO_UPSCALER=$up: the title crashes at load in this mode; use a quality mode, or dlss-balanced/dlss-performance on NVIDIA" >&2
        return 2
    fi
    if [[ "$kind" == fsr && " $preset_fsr_res " != *" $res "* ]]; then
        echo "presets: PLUTO_UPSCALER=$up at PLUTO_RES=$res: the title's FSR path crashes at load at this size ; use title, or dlss-<mode> on NVIDIA" >&2
        return 2
    fi

    preset_console=series-s
    case "$res" in
        720-1080|1080) ;;
        1080-1440)
            preset_console=series-x
            _preset_default PLUTO_RENDER_1080P 1
            # The same slab the launcher sends (gui/play_state.py), so a
            # `PLUTO_RES=1080-1440 ./play.sh` launch is bounded too.
            _preset_default PLUTO_TEXTURE_BUDGET_MB 2800 ;;
        1440|4k)
            preset_console=series-x
            [[ "$res" == 1440 ]] && _preset_default PLUTO_NATIVE_1440P 1
            # 2560x1440 Series X render memory allocation:
            # keep the shader code table in shared memory (~2.5 GB driver local-mem
            # pool removed -> no 4K cliff); on >=10 GB cards (or unknown VRAM),
            # size the VRAM/target/window/buffer caps for the measured 8,920 MB
            # crisp 4K floor and disable the hidden >=8 GiB card-window jump (+632 MB).
            # Every setting uses _preset_default so explicit user/quality values win.
            _preset_default PLUTO_SHADER_CODE_TABLE_SHARED 1
            if [[ -z "$mb" || ( "$mb" =~ ^[0-9]+$ && "$mb" -ge 10240 ) ]]; then
                _preset_default PLUTO_VRAM_BUDGET_MB 9200
                _preset_default PLUTO_CARD_ROOM_FOR_TARGETS_MB 2560
                _preset_default PLUTO_CARD_WINDOWS_MB 0
                # 512 at 1440p is what we measured (and what the launcher
                # sends); 4K keeps the 1,024 of the crisp-4K floor.
                if [[ "$res" == 4k ]]; then
                    _preset_default PLUTO_WINDOWS_BAR_MB 1024
                else
                    _preset_default PLUTO_WINDOWS_BAR_MB 512
                fi
                _preset_default PLUTO_CARD_BUFFERS_MB 1024
            fi
            # The launcher's texture slab (2,800 at 1440p, leaving
            # 2.7 GB of the card; 4K keeps the 2,200 the cliff was measured
            # with). Without it a non-GUI 1440p launch had no ceiling on the
            # host copies at all, and the tile set grew until the PC swapped.
            if [[ "$res" == 4k ]]; then
                _preset_default PLUTO_TEXTURE_BUDGET_MB 2200
            else
                _preset_default PLUTO_TEXTURE_BUDGET_MB 2800
            fi ;;
    esac

    case "$kind" in
        dlss)
            if [[ "$vendor" != nvidia ]]; then
                echo "presets: DLSS needs an NVIDIA card; on this one use fsr-quality at 720-1080 or 1080, else title" >&2; return 2
            fi
            _preset_default PLUTO_DLSS 1
            _preset_default PLUTO_DLSS_MODE "$mode" ;;
        fsr)
            _preset_default PLUTO_FSR_PATH 1
            _preset_default PLUTO_DLSS_MODE "$mode" ;;
    esac
    # The switches set by hand (PLUTO_DLSS=dlaa, PLUTO_FSR_PATH=1, a
    # PLUTO_DLSS_MODE) skip the upscaler checks above: check what will run.
    local eff="${PLUTO_DLSS_MODE:-}"
    if [[ -n "$eff" ]]; then
        if [[ "${PLUTO_DLSS:-}" == 1 && " $preset_crash_modes " == *" dlss-$eff "* ]] ||
           [[ "${PLUTO_FSR_PATH:-}" == 1 && " $preset_crash_modes " == *" fsr-$eff "* ]]; then
            echo "presets: PLUTO_DLSS_MODE=$eff: the title crashes at load in this mode" >&2
            return 2
        fi
    fi
    if [[ "${PLUTO_FSR_PATH:-}" == 1 && " $preset_fsr_res " != *" $res "* ]]; then
        echo "presets: PLUTO_FSR_PATH=1 at PLUTO_RES=$res: the title's FSR path crashes at load at this size " >&2
        return 2
    fi
    preset_res="$res" preset_upscaler="$up"
    return 0
}

# PLUTO_QUALITY: one choice by the card's memory, as console-style menus offer.
# On by default on the pluto-nvidia builds (owner, 2026-12-05): auto picks the
# tier from the card, and on 12 GB auto = high = today's values. An unknown
# card applies no tier, so those launches stay exactly as before. PLUTO_QUALITY=off
# also leaves a launch as before. "high" is the 12 GB tuning every measured run
# used and adds nothing on top of it; the other tiers are starting points that
# have never been run (lower-spec PCs; "minimum" is a floor). Each value
# is a default, so an explicit PLUTO_* still wins.
# The "needs" column is the code threshold; GUI labels may round it.
#   tier     needs    scene        upscaler          card budget  room for targets
#   minimum  4 GB     720-1080     dlss-performance  2400 MB       512 MB
#   low      5.5 GB   720-1080     dlss-balanced     3600 MB       768 MB
#   (off NVIDIA, minimum and low use fsr-quality: FSR's other modes crash)
#   medium   7.5 GB   720-1080     the title's       4900 MB      1024 MB
#   high     11 GB    (today's values: 7500 MB, 2048 MB)
#   ultra    15 GB+   1080-1440    dlss-quality (fsr-quality off NVIDIA)  10000 MB  2048 MB
quality_tiers="minimum low medium high ultra"

# A tier fills PLUTO_RES only when the older PLUTO_NVIDIA_RES alias was not set;
# an explicit alias still wins over the tier's resolution.
_quality_default_res() {
    [[ -n "${PLUTO_NVIDIA_RES:-}" ]] && return 0
    _preset_default PLUTO_RES "$1"
}

# A tier's upscaler: $2 on NVIDIA; elsewhere fsr-quality, the one FSR mode the
# title survives.
_quality_default_upscaler() {
    if [[ "$1" == nvidia ]]; then _preset_default PLUTO_UPSCALER "$2"
    else _preset_default PLUTO_UPSCALER fsr-quality
    fi
}

# The tier for a card of $1 MB. An unknown card (0, or not a number) has no
# tier: guessing the safe end would change today's values on a card we cannot
# see, so pluto_apply_quality leaves them alone instead.
pluto_quality_auto() {
    local mb="${1:-0}"
    [[ "$mb" =~ ^[0-9]+$ ]] || mb=0
    (( mb > 0 )) || return 0
    if (( mb >= 15000 )); then echo ultra
    elif (( mb >= 11000 )); then echo high
    elif (( mb >= 7500 )); then echo medium
    elif (( mb >= 5500 )); then echo low
    else echo minimum
    fi
}

# Applies PLUTO_QUALITY. $1: the card's memory in MB, $2: the GPU vendor.
# Sets preset_quality (the tier used, empty when unset or card unknown).
# Returns 2 on a bad value.
# The card memory, in MB, a quality tier is meant for: one table for the tier
# warning below and the GUI's quality note. Nothing printed, rc 2, for a name
# that is not a tier.
pluto_quality_need() {
    case "${1:-}" in
        minimum) echo 4000 ;; low) echo 5500 ;; medium) echo 7500 ;;
        high) echo 11000 ;; ultra) echo 15000 ;;
        *) return 2 ;;
    esac
}

pluto_apply_quality() {
    local mb="${1:-0}" vendor="${2:-nvidia}" tier="${PLUTO_QUALITY:-}"
    preset_quality=""
    [[ -z "$tier" || "$tier" == off ]] && return 0
    if [[ "$tier" == auto ]]; then
        tier=$(pluto_quality_auto "$mb")
        if [[ -z "$tier" ]]; then
            echo "presets: card memory unknown: today's values (no quality tier applied)" >&2
            return 0
        fi
    fi
    if [[ " $quality_tiers " != *" $tier "* ]]; then
        echo "presets: PLUTO_QUALITY=$PLUTO_QUALITY is not auto, off or one of: $quality_tiers" >&2
        return 2
    fi
    local need
    need=$(pluto_quality_need "$tier")
    [[ "$mb" =~ ^[0-9]+$ ]] || mb=0
    if (( mb > 0 && mb < need )); then
        echo "presets: PLUTO_QUALITY=$tier is meant for a card of $(( need / 1000 )) GB or more; this one reports $mb MB" >&2
    fi
    case "$tier" in
        minimum)
            _quality_default_res 720-1080
            _quality_default_upscaler "$vendor" dlss-performance
            _preset_default PLUTO_VRAM_BUDGET_MB 2400
            _preset_default PLUTO_CARD_ROOM_FOR_TARGETS_MB 512
            _preset_default PLUTO_PORT_CONSTANTS 0 ;;
        low)
            _quality_default_res 720-1080
            _quality_default_upscaler "$vendor" dlss-balanced
            _preset_default PLUTO_VRAM_BUDGET_MB 3600
            _preset_default PLUTO_CARD_ROOM_FOR_TARGETS_MB 768
            _preset_default PLUTO_PORT_CONSTANTS 0 ;;
        medium)
            _quality_default_res 720-1080
            _preset_default PLUTO_VRAM_BUDGET_MB 4900
            _preset_default PLUTO_CARD_ROOM_FOR_TARGETS_MB 1024
            _preset_default PLUTO_PORT_CONSTANTS 0 ;;
        high) ;;
        ultra)
            _quality_default_res 1080-1440
            if [[ "$vendor" == nvidia ]]; then
                _preset_default PLUTO_UPSCALER dlss-quality
            else
                # The title's FSR path crashes at 1080-1440 ; its own
                # 1080 render path runs there (53.4 ms on NVIDIA).
                _preset_default PLUTO_UPSCALER title
            fi
            _preset_default PLUTO_VRAM_BUDGET_MB 10000
            _preset_default PLUTO_CARD_ROOM_FOR_TARGETS_MB 2048 ;;
    esac
    preset_quality="$tier"
    return 0
}
