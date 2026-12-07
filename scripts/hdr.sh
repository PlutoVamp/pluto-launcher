# shellcheck shell=bash
# HDR output, opt-in. Sourced by run.sh, not run; `pluto_hdr_setup` does the
# work. Plan, sources and the gate: docs/reviews/2026-12-05-hdr-plan.md.
#
#   PLUTO_HDR unset/0   nothing: no check, no variable (today's SDR path)
#   PLUTO_HDR=1         HDR: Wine's Wayland driver + DXVK's HDR switch, and
#                       the runtime presents HDR10 (opt-in/hdr patch)
#   PLUTO_HDR=sdr-wayland
#                       the A/B control: the same Wayland stack, SDR
#   PLUTO_HDR_OUTPUT    the monitor (KDE name, e.g. DP-4); default: KDE's
#                       priority-1 output
#
# Needs a Wayland session, kscreen-doctor, the monitor's HDR turned on in
# KDE's display settings (never changed here) and a Proton with Wine's
# Wayland driver (winewayland.drv: GE-Proton11-14 has it; Proton
# Experimental, which setup.sh builds on, does not). Any of them missing:
# one line on stderr, PLUTO_HDR unset, nothing exported, SDR as before.
#
# The variables are those GE-Proton11-14's own `proton` script sets for its
# Wayland and HDR options (proton-run.sh runs Wine directly, so that script
# never runs): WINE_GRAPHICS_DRIVER=wayland and winewayland.drv=b (the
# driver), WINE_DISABLE_FULLSCREEN_HACK=1, WAYLANDDRV_PRIMARY_MONITOR, its
# HDR colour-space layer, and DXVK_HDR=1 (DXVK's dxgi offers HDR colour
# spaces only with it).

_hdr_say() { echo "hdr: $*; continuing in SDR" >&2; }

# kscreen-doctor -o for output $1 (empty: the priority-1 output), printed as
# "<name> <hdr> <min> <peak> <average>" (<hdr>: enabled, disabled,
# incapable; nits; the peak is KDE's override when one is set). Nothing if
# the output is not found.
_hdr_output() {
    local want="$1"
    kscreen-doctor -o 2>/dev/null | sed 's/\x1b\[[0-9;]*m//g' | awk -v want="$want" '
        function flush() {
            if (name != "" && ((want != "" && name == want) || (want == "" && prio == 1)))
                print name, (hdr == "" ? "incapable" : hdr), (min == "" ? 0 : min), (peak == "" ? 0 : peak), (avg == "" ? 0 : avg)
        }
        /^Output:/ { flush(); name = $3; hdr = ""; min = ""; peak = ""; avg = ""; prio = 0; next }
        /^[ \t]+priority / { prio = $2 }
        /^[ \t]+HDR: / { hdr = $2 }
        /^[ \t]+Peak brightness:/ {
            peak = $3
            if (match($0, /overridden with: [0-9.]+/)) { split(substr($0, RSTART, RLENGTH), o, ": "); peak = o[2] }
        }
        /^[ \t]+Max average brightness:/ { avg = $4 }
        /^[ \t]+Min brightness:/ { min = $3 }
        END { flush() }'
}

pluto_hdr_setup() {
    local mode="${PLUTO_HDR:-0}"
    case "$mode" in
        0 | "") return 0 ;;
        1 | sdr-wayland) ;;
        *) _hdr_say "PLUTO_HDR is 1 or sdr-wayland, not '$mode'"; unset PLUTO_HDR; return 0 ;;
    esac
    if [[ -z "${WAYLAND_DISPLAY:-}" || "${XDG_SESSION_TYPE:-wayland}" != wayland ]]; then
        _hdr_say "not a Wayland session (WAYLAND_DISPLAY='${WAYLAND_DISPLAY:-}', XDG_SESSION_TYPE='${XDG_SESSION_TYPE:-}')"
        unset PLUTO_HDR; return 0
    fi
    local proton="${PROTON:-}"
    if [[ -z "$proton" ]] && declare -F proton_dir >/dev/null; then
        proton="$(proton_dir 2>/dev/null)" || proton=""
    fi
    if [[ ! -f "$proton/files/lib/wine/x86_64-windows/winewayland.drv" ]]; then
        _hdr_say "this Proton has no Wine Wayland driver (${proton:-none}); set PROTON to one that has (GE-Proton11-14)"
        unset PLUTO_HDR; return 0
    fi
    if ! command -v kscreen-doctor >/dev/null; then
        _hdr_say "kscreen-doctor not found (it tells which monitor has HDR on)"
        unset PLUTO_HDR; return 0
    fi
    local out name hdr min peak avg
    out="$(_hdr_output "${PLUTO_HDR_OUTPUT:-}")"
    read -r name hdr min peak avg <<<"$out"
    if [[ -z "${name:-}" ]]; then
        _hdr_say "monitor ${PLUTO_HDR_OUTPUT:-(KDE priority 1)} not found by kscreen-doctor"
        unset PLUTO_HDR; return 0
    fi
    if [[ "$mode" == 1 && "$hdr" != enabled ]]; then
        _hdr_say "HDR is $hdr on $name in KDE's display settings"
        unset PLUTO_HDR; return 0
    fi

    # Wine's Wayland driver, on the game's monitor.
    export WINE_GRAPHICS_DRIVER=wayland
    export WINEDLLOVERRIDES="winewayland.drv=b${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}"
    export WINE_DISABLE_FULLSCREEN_HACK=1
    [[ -n "${WAYLANDDRV_PRIMARY_MONITOR+x}" ]] || export WAYLANDDRV_PRIMARY_MONITOR="$name"
    local layer="$proton/files/share/hdr-colorspace/explicit_layer.d"
    if [[ -d "$layer" ]]; then
        export VK_ADD_LAYER_PATH="${VK_ADD_LAYER_PATH:+$VK_ADD_LAYER_PATH:}$layer"
        export WINE_HDR_COLORSPACE_LAYER=1
    fi
    if [[ "$mode" == sdr-wayland ]]; then
        export PLUTO_HDR=0
        return 0
    fi

    # HDR: DXVK's dxgi offers HDR colour spaces; the runtime is told the
    # monitor's luminance (min, peak, max full frame) unless set already.
    export DXVK_HDR=1
    export PLUTO_HDR=1
    if [[ -z "${PLUTO_HDR_INFO:-}" ]]; then
        # Full frame never above the peak (KDE's override can be lower).
        local full
        full="$(awk -v a="$avg" -v p="$peak" 'BEGIN { print ((a > 0 && a < p) ? a : p) }')"
        if awk -v m="$min" -v p="$peak" 'BEGIN { exit !(p > 0 && m < p) }'; then
            export PLUTO_HDR_INFO="$min,$peak,$full"
        fi
    fi
    echo "hdr: on for $name (${PLUTO_HDR_INFO:-luminance from DXGI} nits; Wine Wayland driver)" >&2
    return 0
}
