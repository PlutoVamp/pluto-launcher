#!/usr/bin/env bash
# Offline tests for scripts/hdr.sh: a stubbed kscreen-doctor on PATH and a
# fake Proton folder; no session, monitor, Proton or GPU is touched.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "${tmp:?}"' EXIT
pass=0
fail=0

# The variables hdr.sh may set; printed sorted as name=value.
vars="PLUTO_HDR PLUTO_HDR_INFO DXVK_HDR WINE_GRAPHICS_DRIVER WINEDLLOVERRIDES WINE_DISABLE_FULLSCREEN_HACK WAYLANDDRV_PRIMARY_MONITOR VK_ADD_LAYER_PATH WINE_HDR_COLORSPACE_LAYER"

# Two outputs as KDE Plasma 6.8 prints them (colours included), the HDR one
# with a peak override. $1: DP-4's HDR state.
fixture() {
    cat <<EOF
Output: 1 HDMI-A-2 d4156f5d-0000
	enabled
	connected
	priority 2
	HDR: incapable
	Wide Color Gamut: incapable
Output: 2 DP-4 a53cf2fe-0000
	enabled
	connected
	priority 1
	Vrr: Automatic
	HDR: $1
		SDR brightness: 240 nits
		Peak brightness: 351 nits, overridden with: 320 nits
		Max average brightness: 351 nits
		Min brightness: 0.2498 nits
		HDR color profile source: EDID
	Wide Color Gamut: enabled
EOF
}
mkdir -p "$tmp/bin-on" "$tmp/bin-off" "$tmp/bin-none"
ln -s "$(command -v cat)" "$tmp/bin-none/cat"  # the runner's, not hdr.sh's
fixture enabled | sed 's/^Output:/\x1b[01;32mOutput:\x1b[0m/' >"$tmp/on.txt"
fixture disabled >"$tmp/off.txt"
for s in on off; do
    printf '#!/bin/sh\ncat "%s"\n' "$tmp/$s.txt" >"$tmp/bin-$s/kscreen-doctor"
    chmod +x "$tmp/bin-$s/kscreen-doctor"
done
ge="$tmp/ge"; plain="$tmp/experimental"
mkdir -p "$ge/files/lib/wine/x86_64-windows" "$ge/files/share/hdr-colorspace/explicit_layer.d" "$plain/files/lib/wine/x86_64-windows"
: >"$ge/files/lib/wine/x86_64-windows/winewayland.drv"

# run <bin dir or "none"> [VAR=value ...]: hdr.sh sourced in a clean
# environment; prints the variables set, then "--", then stderr.
run() {
    local bin="$1"; shift
    local path="$tmp/bin-$bin:/usr/bin:/bin"
    [[ "$bin" == none ]] && path="$tmp/bin-none"
    # shellcheck disable=SC2016  # expanded by the inner bash
    env -i HOME="$tmp" PATH="$path" WAYLAND_DISPLAY=wayland-1 XDG_SESSION_TYPE=wayland PROTON="$ge" "$@" \
        /bin/bash -c 'source "$1"; pluto_hdr_setup 2>"$2"; for v in $3; do [[ -n "${!v+x}" ]] && echo "$v=${!v}"; done; echo --; cat "$2"' \
        _ "$ROOT/scripts/hdr.sh" "$tmp/err" "$vars"
}

expect() {
    local name="$1" want="$2" got="$3"
    if [[ "$got" == "$want" ]]; then
        pass=$((pass + 1))
    else
        echo "FAIL: $name" >&2
        diff <(echo "$want") <(echo "$got") >&2
        fail=$((fail + 1))
    fi
}

# An SDR fallback: no variable, exactly one stderr line containing $2.
expect_sdr() {
    local name="$1" why="$2" got="$3"
    local env_part="${got%%--*}" err="${got#*--$'\n'}"
    if [[ -z "${env_part//$'\n'/}" && "$(grep -c . <<<"$err")" == 1 && "$err" == *"$why"*"continuing in SDR"* ]]; then
        pass=$((pass + 1))
    else
        echo "FAIL: $name" >&2; echo "$got" >&2
        fail=$((fail + 1))
    fi
}

expect "unset: nothing" "--" "$(run on)"
expect "PLUTO_HDR=0: nothing" "PLUTO_HDR=0
--" "$(run on PLUTO_HDR=0)"

expect "HDR monitor: exact env" "PLUTO_HDR=1
PLUTO_HDR_INFO=0.2498,320,320
DXVK_HDR=1
WINE_GRAPHICS_DRIVER=wayland
WINEDLLOVERRIDES=winewayland.drv=b
WINE_DISABLE_FULLSCREEN_HACK=1
WAYLANDDRV_PRIMARY_MONITOR=DP-4
VK_ADD_LAYER_PATH=$ge/files/share/hdr-colorspace/explicit_layer.d
WINE_HDR_COLORSPACE_LAYER=1
--
hdr: on for DP-4 (0.2498,320,320 nits; Wine Wayland driver)" "$(run on PLUTO_HDR=1)"

got="$(run on PLUTO_HDR=1 PLUTO_HDR_INFO=0.01,1000,600 WINEDLLOVERRIDES=foo=n)"
expect "set values are kept" "PLUTO_HDR_INFO=0.01,1000,600 WINEDLLOVERRIDES=winewayland.drv=b;foo=n" \
    "$(grep -E '^(PLUTO_HDR_INFO|WINEDLLOVERRIDES)=' <<<"$got" | tr '\n' ' ' | sed 's/ $//')"

expect "sdr-wayland control: Wayland, no HDR" "PLUTO_HDR=0
WINE_GRAPHICS_DRIVER=wayland
WINEDLLOVERRIDES=winewayland.drv=b
WINE_DISABLE_FULLSCREEN_HACK=1
WAYLANDDRV_PRIMARY_MONITOR=DP-4
VK_ADD_LAYER_PATH=$ge/files/share/hdr-colorspace/explicit_layer.d
WINE_HDR_COLORSPACE_LAYER=1
--" "$(run on PLUTO_HDR=sdr-wayland)"

expect_sdr "HDR off in KDE" "HDR is disabled on DP-4" "$(run off PLUTO_HDR=1)"
expect_sdr "HDR-incapable monitor" "HDR is incapable on HDMI-A-2" "$(run on PLUTO_HDR=1 PLUTO_HDR_OUTPUT=HDMI-A-2)"
expect_sdr "unknown monitor" "monitor HDMI-A-9 not found" "$(run on PLUTO_HDR=1 PLUTO_HDR_OUTPUT=HDMI-A-9)"
expect_sdr "X11 session" "not a Wayland session" "$(run on PLUTO_HDR=1 WAYLAND_DISPLAY= XDG_SESSION_TYPE=x11)"
expect_sdr "kscreen-doctor missing" "kscreen-doctor not found" "$(run none PLUTO_HDR=1)"
expect_sdr "Proton without winewayland" "no Wine Wayland driver" "$(run on PLUTO_HDR=1 PROTON="$plain")"
expect_sdr "bad value" "PLUTO_HDR is 1 or sdr-wayland" "$(run on PLUTO_HDR=yes)"

echo "test-hdr: $pass passed, $fail failed"
(( fail == 0 ))
