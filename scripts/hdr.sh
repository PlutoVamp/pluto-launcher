# shellcheck shell=bash
# HDR output, opt-in. Sourced by run.sh, not run; `pluto_hdr_setup` does the
# work. Sources: docs/gpu-profiles.md.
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

# Find an installed Wayland-capable Proton (preferring our view-tree build of
# GE-Proton when it matches the installed GE-Proton version, else stock
# GE-Proton11-14 proven in ) when PLUTO_HDR is requested and PROTON was
# not explicitly set.
_hdr_find_proton() {
    local base="${PLUTO_STEAM_COMPAT_DIR:-$HOME/.local/share/Steam/compatibilitytools.d}"
    local data="${PLUTO_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/pluto}"
    local vt="$data/proton-viewtree-ge"
    local stock="" cand
    for cand in "$base"/GE-Proton11-17* "$base"/GE-Proton11-14* "$base"/GE-Proton* "$base"/Proton-GE*; do
        if [[ -f "$cand/files/lib/wine/x86_64-windows/winewayland.drv" ]]; then
            stock="$cand"
            break
        fi
    done
    if [[ -f "$vt/files/lib/wine/x86_64-windows/winewayland.drv" && -f "$vt/.pluto-viewtree" ]]; then
        local mver sver=""
        mver="$(awk '{print $1}' "$vt/.pluto-viewtree" 2>/dev/null || true)"
        [[ -n "$stock" && -f "$stock/version" ]] && sver="$(awk '{print $2}' "$stock/version" 2>/dev/null || true)"
        if [[ -z "$sver" || "$mver" == "$sver" ]]; then
            echo "$vt"
            return 0
        fi
        # Our build of GE lacks the viewtree wineserver patch for the version
        # Steam now has: the stock build works, but asking the write watch
        # costs 11.2 ms a frame against 3-5 ms on the patched one.
        echo "hdr: proton-viewtree-ge is $mver but the installed GE-Proton is $sver; using stock, the write watch costs ~6-8 ms a frame more (rebuild: scripts/proton-viewtree.sh)" >&2
    fi
    if [[ -n "$stock" ]]; then
        echo "$stock"
        return 0
    fi
    return 1
}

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
    local proton_explicit=1
    if [[ -z "$proton" ]]; then
        proton_explicit=0
        if declare -F proton_dir >/dev/null; then
            proton="$(proton_dir 2>/dev/null)" || proton=""
        fi
    fi
    if [[ ! -f "$proton/files/lib/wine/x86_64-windows/winewayland.drv" ]] && (( ! proton_explicit )); then
        local auto_proton=""
        if auto_proton="$(_hdr_find_proton)"; then
            proton="$auto_proton"
            export PROTON="$proton"
            echo "hdr: using Wayland-capable Proton $(basename "$proton")" >&2
        fi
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
        if [[ -n "${VK_LAYER_PATH:-}" ]]; then
            export VK_LAYER_PATH="$VK_LAYER_PATH:$layer"
        fi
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
        # Clamp min luminance to <= 0.01 nits: KDE reports an IPS panel's
        # physical backlight floor (~0.25 nits), which lifts the PQ black code
        # to ~8.5% of the range and washes out shadows on top of the panel.
        # Full frame never above the peak (KDE's override can be lower).
        local min_c full
        min_c="$(awk -v m="$min" 'BEGIN { if (m < 0) m = 0; print (m > 0.01 ? "0.01" : m) }')"
        full="$(awk -v a="$avg" -v p="$peak" 'BEGIN { print ((a > 0 && a < p) ? a : p) }')"
        if awk -v m="$min_c" -v p="$peak" 'BEGIN { exit !(p > 0 && m < p) }'; then
            export PLUTO_HDR_INFO="$min_c,$peak,$full"
        fi
    fi
    echo "hdr: on for $name (${PLUTO_HDR_INFO:-luminance from DXGI} nits; Wine Wayland driver)" >&2
    return 0
}
