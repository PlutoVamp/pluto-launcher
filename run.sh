#!/usr/bin/env bash
# Runs the title with the Pluto runtime under Proton (see README.md): every
# setting the game runs with, each with why. ./play.sh is the way to start it.
#
#   ./run.sh <game folder, or the title's exe> [more runtime options]
#
# The build: pluto-nvidia (readmet3xt-lab's foxhound and our patches, made
# by scripts/base.sh), or PLUTO_BUILD=protonida (deynesdev/Protonida). Both
# are for NVIDIA cards.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"
# shellcheck source=scripts/presets.sh
source "$ROOT/scripts/presets.sh"
# shellcheck source=scripts/audio.sh
source "$ROOT/scripts/audio.sh"

# PLUTO_* aliases for the settings players are pointed at. The PLUTO_* names
# stay: gates, saved configs and the bench presets use them, and renaming them
# would make old numbers incomparable. A PLUTO_* name only fills one that is not
# already set, so an explicit PLUTO_* still wins. The backend selector
# PLUTO_BACKEND and the launcher's own PLUTO_* switches are not in this list.

# A warm that returns while its Wine process lives is a leak: one test
# accumulated four pluto.exe processes with disjoint ages. The guard is
# defined here, before the base is resolved, so a refuse costs nothing (no
# fetch, patch or build). A zombie cannot be killed and its parent reaps it, so
# it is ignored: counting one would wedge every later warm on exit 3.
warm_live_pids() {
    local p state
    for p in $(game_pids); do
        state=$(awk '{ sub(/^[^)]*\) /, ""); print $1 }' "/proc/$p/stat" 2>/dev/null || true)
        [[ "$state" == Z ]] && continue
        printf '%s\n' "$p"
    done
}
warm_live() { [[ -n "$(warm_live_pids)" ]]; }

[[ $# -ge 1 && "$1" != "-h" && "$1" != "--help" ]] || {
    echo "usage: ./run.sh <game folder, or the title's exe> [more launch options]" >&2
    exit 2
}
game="$1"
shift
if [[ -d "$game" ]]; then
    mapfile -t exes < <(find "$game" -maxdepth 1 -type f -iname '*.exe' | sort)
    if [[ ${#exes[@]} -ne 1 ]]; then
        echo "run.sh: ${#exes[@]} .exe files in $game; name the title's exe instead" >&2
        exit 1
    fi
    title="${exes[0]}"
elif [[ -f "$game" ]]; then
    title="$game"
else
    echo "run.sh: no such folder or file: $game" >&2
    exit 1
fi

# Refuse a warm on top of a live one before any base work is done.
if [[ "${PLUTO_WARM:-0}" == 1 ]] && warm_live; then
    echo "run.sh: a warm or the game is already running: $(warm_live_pids | tr '\n' ' ')" >&2
    echo "run.sh: wait for it, or stop it with ./play.sh --stop." >&2
    exit 3
fi

# An NVIDIA card among the kernel's (beside an integrated GPU, say). An AMD
# card (2 GB or more, so not a Ryzen's integrated GPU) runs only when asked:
# PLUTO_EXPERIMENTAL_AMD=1 (not measured, not tuned).
gpu=$(gpu_vendor)
case "$gpu" in
    nvidia) ;;
    amd)
        if [[ "${PLUTO_EXPERIMENTAL_AMD:-0}" != 1 ]]; then
            echo "run.sh: this is an AMD card; Pluto Launcher is tuned for NVIDIA. To try it anyway (experimental, untested): PLUTO_EXPERIMENTAL_AMD=1 ./play.sh" >&2
            exit 1
        fi
        echo "run.sh: AMD card, experimental (PLUTO_EXPERIMENTAL_AMD=1): settings are NVIDIA's, nothing is measured here yet" >&2
        ;;
    *)
        echo "run.sh: no NVIDIA card found; Pluto Launcher is made for one." >&2
        exit 1
        ;;
esac
build="${PLUTO_BUILD:-pluto-nvidia}"
# The old id keeps working as another spelling of the same base.
backend=$(pluto_backend) || exit 2
if [[ -n "${PLUTO_BACKEND+x}" ]]; then
    case "$backend" in
        pluto-nvidia|protonida)
            # Explicit selector wins over a stale PLUTO_BUILD; same two
            # existing paths, so nothing about their launch changes.
            build="$backend"
            ;;
        native-vulkan|xcl)
            # HV3: a native drop-in has a real (non-Proton) launcher. Do this
            # before base.sh/proton-run.sh are touched, and never fall back.
            exec "$ROOT/scripts/native-run.sh" "$backend" "$title" "$@"
            ;;
    esac
fi
# PLUTO_HDR=1 selects the HDR build (same stack plus opt-in/hdr) unless
# PLUTO_BUILD or PLUTO_BACKEND names a build of its own.
if [[ -n "${PLUTO_HDR:-}" && "${PLUTO_HDR}" != 0 && -z "${PLUTO_BUILD:-}" && -z "${PLUTO_BACKEND:-}" ]]; then
    # A release bundle carries only the default prebuilt exe; the HDR build is
    # a source build (Rust + cargo-xwin). Do not send a tester down a build
    # they cannot do: without an HDR build tree, say so and stay SDR.
    if [[ -f "$ROOT/prebuilt/pluto.exe" ]] && ! compgen -G "$PLUTO_CACHE/bases/pluto-nvidia-hdr-*" >/dev/null; then
        echo "run.sh: HDR needs the pluto-nvidia-hdr build, which this bundle does not carry; continuing in SDR" >&2
        unset PLUTO_HDR
    else
        build=pluto-nvidia-hdr
    fi
fi
# What a player sees names the product, not the upstream fork. The internal
# build name (PLUTO_BUILD) is for logs and gates; PLUTO_VERBOSE=1 shows it.
build_label() {
    case "$1" in
        pluto-nvidia) echo "NVIDIA" ;;
        pluto-nvidia-g1b) echo "NVIDIA (g1b)" ;;
        pluto-nvidia-v082) echo "NVIDIA (v082)" ;;
        pluto-nvidia-sandbar) echo "NVIDIA (sandbar)" ;;
        protonida) echo "Protonida" ;;
        *) echo "$1" ;;
    esac
}
if [[ "${PLUTO_VERBOSE:-0}" == 1 ]]; then
    echo "run.sh: Pluto build: $build${PLUTO_BASE_FEATURES:+ (features $PLUTO_BASE_FEATURES)} (PLUTO_BACKEND=$backend; build=$(build_label "$build"))" >&2
else
    echo "run.sh: Pluto build: $(build_label "$build")${PLUTO_BASE_FEATURES:+ (features $PLUTO_BASE_FEATURES)}" >&2
fi

# A variable's value unless it is set already; defaults NAME=value ... does
# that for each PLUTO_NAME.
default() {
    [[ -n "${!1+x}" ]] || export "$1=$2"
}
defaults() {
    local setting
    for setting; do default "PLUTO_${setting%%=*}" "${setting#*=}"; done
}
# Refuse a launch that cannot work. Without the graphical session's variables the
# layer fits the title's window to the screen (it logged to=(1024, 576)) and the
# title then asserts at System Init (0x80000003). A desktop launch inherits them;
# a boot service or an SSH shell does not. Covered by the offline tests.
session_guard() {
    # Proton needs a display. Requiring Wayland's variables too refused every
    # X11 session, where DISPLAY is the only one of them that is set.
    [[ -n "${DISPLAY:-}" ]] && return 0
    echo "run.sh: not starting: DISPLAY is not set; there is no graphical session." >&2
    echo "run.sh: launch from the desktop (or a terminal inside the session); a boot service or an SSH shell has no display." >&2
    echo "run.sh: without a display the layer fits the title's window and the title asserts at System Init." >&2
    return 1
}
prefix_dir="$(proton_prefix)"
# The title's own settings file, which every build shares:
# rt_settings <rtDynamicShadows> <ssroSampleCount> sets those two (Protonida's
# ray tracing lowers them), the file as it was kept once beside it
# (settings.xml.pluto-orig); rt_settings orig puts back the values kept
# there, so other runs keep their look. The rest of the file is left as the
# title last wrote it.
rt_settings() {
    local xml shadows ssro
    for xml in "$prefix_dir"/pfx/drive_c/users/*/AppData/Local/pluto/data/*/storage/settings/settings.xml; do
        [[ -f "$xml" ]] || continue
        shadows=$1 ssro=${2:-}
        if [[ "$shadows" == orig ]]; then
            [[ -f "$xml.pluto-orig" ]] || continue
            shadows=$(sed -nE 's/.*<rtDynamicShadows value="([a-z]+)".*/\1/p' "$xml.pluto-orig")
            ssro=$(sed -nE 's/.*<ssroSampleCount value="([0-9]+)".*/\1/p' "$xml.pluto-orig")
            [[ -n "$shadows" && -n "$ssro" ]] || continue
        else
            [[ -f "$xml.pluto-orig" ]] || cp -p "$xml" "$xml.pluto-orig"
        fi
        sed -i -E -e "s/(<rtDynamicShadows value=\")[a-z]*/\1$shadows/" \
            -e "s/(<ssroSampleCount value=\")[0-9]*/\1$ssro/" "$xml"
    done
}
if [[ -n "${PLUTO_RT_SHADOWS+x}" ]]; then
    # Opt-in Series X profile: RT reflections/GI stay on (BVH_BUILDER=1,
    # RT_RESOLVE=1), but the title has no ray-traced dynamic shadows.
    # `1` = shadows on (PS5 Pro profile); `0` = standard shadow maps.
    # Unset keeps the existing per-build behaviour below.
    case "$PLUTO_RT_SHADOWS" in
        0) rt_settings false 2 ;;
        1) rt_settings true 2 ;;
        *) echo "run.sh: PLUTO_RT_SHADOWS must be 0 or 1" >&2; exit 2 ;;
    esac
elif [[ "$build" == protonida && "${PLUTO_PROTONIDA_RT:-0}" == 1 ]]; then
    : # protonida's own RT branch below sets the title settings
else
    rt_settings orig
fi

# The thread budget (owner, 2026-12-10): the title's workers plus ours were 43
# threads on 16 CPUs; these caps measured 20.6 -> 22.1 fps and 48.6 -> 45.2 ms
# in paired arms, and CARD_CPU_HEAP moves ~1.3 GB of copy sides off pinned
# memory (+1.3 GB free RAM, -2.9 GB swap). This sits before the both-builds
# defaults so their UPLOAD_AHEAD=1 cannot refill it; defaults() still lets an
# explicit PLUTO_* win, and protonida is untouched.
if [[ "$build" == pluto-nvidia* ]]; then
    defaults THIN_THREADS=4 WIDE_THREADS=2 DSTORAGE_WORKERS=2 UPLOAD_AHEAD=0 \
        CARD_CPU_HEAP=1
fi

# Both builds, the same values (foxhound's play-nvidia.ps1 and Protonida's
# the warm paths agree on these): the thin list path, copies relayed and
# joined, card buffers, indirect batches, uploads ahead.
defaults THIN=1 JOIN_PARTS=8 RELAY=2 RELAY_COPY=1 WIDE_BACK=1 CARD_REHASH_RUNS=1 \
    JOIN_COPIES=1 CARD_STEPS=2 CARD_AWAKE=1 CARD_BUFFERS_MIN_KB=64 INDIRECT_BATCH=2 \
    UPLOAD_AHEAD=1 SHOW_AFTER=1 MAP_THREADS=1
# Renderer port 1: the title's constants heap (~185 MB) read by the card
# where it is, not copied and sent up each frame. Walking the parking lot
# (2026-11-27): 25.5 and 26.0 fps against 21.0-22.9 without, ~15 MB a frame
# fewer copies, the picture right, no driver errors on 12 GB (foxhound's
# launcher leaves it off on 8 GB cards, where it failed). =0: off.
# Defaults that depend on the card's memory are chosen from what the driver
# reports (MiB; 0 when nvidia-smi is missing or fails: treated as small).
vram_mb=$(card_mb total)
[[ "$vram_mb" =~ ^[0-9]+$ ]] || vram_mb=0
# PLUTO_QUALITY is on by default on the pluto-nvidia builds (owner, 2026-12-05):
# auto resolves to high on a 12 GB card, i.e. today's values; an unknown card
# gets no tier. An explicit PLUTO_QUALITY (including off) still wins, and other
# builds are left alone.
if [[ "$build" == pluto-nvidia* ]]; then
    default PLUTO_QUALITY auto
fi
# PLUTO_QUALITY (scripts/presets.sh): a tier by card memory; its values are
# defaults, set before the per-card ones below so they take effect.
if [[ -n "${PLUTO_QUALITY:-}" && "${PLUTO_QUALITY:-}" != off ]]; then
    if [[ "$build" != pluto-nvidia* ]]; then
        echo "run.sh: PLUTO_QUALITY is for the pluto-nvidia builds" >&2
        exit 2
    fi
    pluto_apply_quality "$vram_mb" "$gpu" || exit 2
    [[ -z "$preset_quality" ]] || echo "run.sh: quality tier $preset_quality (PLUTO_QUALITY=$PLUTO_QUALITY, card $vram_mb MB)" >&2
fi
# Renderer port 1 only on cards of 10 GB or more: tested on 12 GB; foxhound
# leaves it off on 8 GB, where it failed.
if (( vram_mb >= 10240 )); then defaults PORT_CONSTANTS=1; else defaults PORT_CONSTANTS=0; fi
# Every pipeline the title creates is written down (known-*.bin in its
# cache), so ./play.sh --warm can make them all ahead: no compile stutter
# in places met for the first time.
defaults PIPELINE_BOOK=1

# PLUTO_RT=1 (opt-in, never run yet;
# stage C1): the title's own ray-traced light and reflections on the
# pluto-nvidia builds. The structure builder on the card, RT skinning on,
# the light stand-in off; no ray-traced shadows (neither console has them),
# one SSRO sample, and DLSS performance for room. Each value is a default, so
# an explicit PLUTO_* still wins. Refused under 10 GB (RT needs ~0.7-1.8 GB
# more). No claim until a measured check passes.
case "${PLUTO_RT:-0}" in
    0) ;;
    1)
        if [[ "$build" != pluto-nvidia* ]]; then
            echo "run.sh: PLUTO_RT=1 is for the pluto-nvidia builds (protonida has PLUTO_PROTONIDA_RT=1)" >&2
            exit 2
        fi
        if (( vram_mb < 10240 )); then
            echo "run.sh: PLUTO_RT=1 needs a card of 10 GB or more (this one reports ${vram_mb} MB)" >&2
            exit 2
        fi
        defaults BVH_BUILDER=1 SKIP_RT=0 RT_SKIN=1 AMBIENT=off
        # FSR performance crashes the title at load; DLSS performance
        # gives the same scene size and runs.
        default PLUTO_UPSCALER dlss-performance
        # The title's own file is changed for a launch, never for a dump.
        if [[ -z "${PLUTO_RT_SHADOWS+x}" && "${PLUTO_SHOW_SETTINGS:-0}" != 1 ]]; then
            rt_settings false 1
        fi
        ;;
    *) echo "run.sh: PLUTO_RT must be 0 or 1" >&2; exit 2 ;;
esac

# PLUTO_STREAMLINE_VERSION (scripts/streamline.sh): which pinned Streamline
# release DLSS and its frame generation run from. Unset (or empty) is the
# default pin, 2.14.16; 2.12.0 is the older one, whose DLSS-G paces on the
# classic Reflex calls Proton's nvapi64 implements instead of the
# Reflex-Sync push it does not. Any
# other value is refused here, before anything is fetched or built; an
# explicit PLUTO_STREAMLINE_DIR still wins over the folder it resolves to.
sl_version="${PLUTO_STREAMLINE_VERSION:-}"
case "$sl_version" in
    ""|2.12.0) ;;
    *)
        echo "run.sh: PLUTO_STREAMLINE_VERSION must be 2.12.0, or unset for the default (2.14.16); not: $sl_version" >&2
        exit 2
        ;;
esac

# The bundled prebuilt exe (a release bundle's prebuilt/, made by
# the release packer): the default build's runtime, so a tester
# installs without building anything. Used only when prebuilt/BUILD_INFO.txt
# says the exe was built from THIS tree's b90 patch stack — the same
# patches + base-rename.sh hash scripts/base.sh pins its own builds with
# (base.sh calls it `want`) — and only for the plain release build (no
# PLUTO_BASE_FEATURES: a features build is another binary). A missing,
# stale or feature-asked launch says why and builds from source as before.
prebuilt_exe() {
    local dir="$ROOT/prebuilt" want got
    [[ -f "$dir/pluto.exe" && -f "$dir/BUILD_INFO.txt" ]] || return 1
    want=$( (
            shopt -s nullglob
            set -- "$ROOT/scripts/bases/pluto-nvidia/b90"/*.patch
            (( $# )) || exit 1
            cat /dev/null "$@" "$ROOT/scripts/base-rename.sh" | sha256sum | cut -d' ' -f1
        ) ) || return 1
    got=$(sed -nE 's/^prepared_sha256=([0-9a-f]{64})$/\1/p' "$dir/BUILD_INFO.txt" | head -n1)
    if [[ -z "$got" ]]; then
        echo "run.sh: prebuilt/BUILD_INFO.txt has no prepared_sha256 line; building the game layer instead" >&2
        return 1
    fi
    if [[ "$got" != "$want" ]]; then
        echo "run.sh: the bundled prebuilt game layer was built from a different patch stack (BUILD_INFO prepared_sha256 $got, this tree $want); building instead" >&2
        return 1
    fi
    # The prepared hash names the stack, not the binary: a swapped or truncated
    # pluto.exe with a matching BUILD_INFO would otherwise run. BUILD_INFO's own
    # checksum line is the authority (the release packer writes it from the file).
    local want_exe got_exe
    want_exe=$(sed -nE 's/^([0-9a-f]{64})  pluto\.exe$/\1/p' "$dir/BUILD_INFO.txt" | head -n1)
    if [[ -z "$want_exe" ]]; then
        echo "run.sh: prebuilt/BUILD_INFO.txt has no pluto.exe checksum; building the game layer instead" >&2
        return 1
    fi
    got_exe=$(sha256sum "$dir/pluto.exe" | cut -d' ' -f1)
    if [[ "$got_exe" != "$want_exe" ]]; then
        echo "run.sh: the bundled prebuilt pluto.exe is not the file BUILD_INFO.txt checksums (got $got_exe, recorded $want_exe); building instead" >&2
        return 1
    fi
    printf '%s\n' "$dir/pluto.exe"
}

console=(--console series-s)
case "$build" in
    pluto-nvidia|pluto-nvidia-g1b|pluto-nvidia-refresh|pluto-nvidia-cbcensus|pluto-nvidia-hdr|pluto-nvidia-rt|pluto-nvidia-memattrib|pluto-nvidia-nulluav|pluto-nvidia-alloctrace|pluto-nvidia-watchcensus|pluto-nvidia-v082|pluto-nvidia-sandbar)
        # foxhound's play-nvidia.ps1 settings without DLSS. Its author: 26-30
        # fps on an RTX 5070 + 9800X3D under Windows (Series X, DLSS). Here
        # under Proton (2026-11-27, parking lot): 25-26 fps in Series S, held
        # back by the CPU (preparing ~27 ms, copying back ~11; the GPU 2-12).
        # foxhound has no full screen: the game is a window.
        # The bundled prebuilt exe above all: the default build only, and
        # only while its BUILD_INFO.txt matches this tree's patches.
        exe=""
        if [[ "$build" == pluto-nvidia && -z "${PLUTO_BASE_FEATURES:-}" ]] && exe="$(prebuilt_exe)"; then
            # The layer's own HLSL needs Microsoft's d3dcompiler_47.dll
            # beside its exe; the bundle never carries it (it is
            # Microsoft's, and setup.sh finds the tester's own copy), so it
            # is put beside the bundled exe the way scripts/base.sh puts it
            # beside the one it builds. Without the DLL the prebuilt would
            # load Wine's own compiler and break at pipeline creation: fall
            # back to the build path, which stops with base.sh's clear
            # message about what is missing.
            dll="${D3DCOMPILER_47:-$PLUTO_DATA/d3dcompiler_47.dll}"
            if [[ -f "$dll" ]]; then
                cmp -s "$dll" "$ROOT/prebuilt/d3dcompiler_47.dll" ||
                    cp -f "$dll" "$ROOT/prebuilt/d3dcompiler_47.dll"
                echo "run.sh: using the bundled prebuilt game layer (prebuilt/pluto.exe); not building" >&2
            else
                echo "run.sh: Microsoft's d3dcompiler_47.dll is not at $dll (run ./setup.sh); building the game layer instead" >&2
                exe="$("$ROOT/scripts/base.sh" "$build")"
            fi
        fi
        [[ -n "$exe" ]] || exe="$("$ROOT/scripts/base.sh" "$build")"
        # Pool off, small pool on (2026-12-04): the one lever that removed the
        # 130-150 ms late-run stall. Paired 360 s A/B PASS (both pool arms
        # censored, both controls stalled at 3m47s/4m48s), three 1800 s soaks
        # with no onset, 0 driver faults and 0.00 % stand-ins by instrument.
        # Explicit PLUTO_* still wins.
        defaults INDIRECT_WINDOW=1 WC_NO_BACK=1 WC_NO_BACK_MIN_KB=1024 SOFT_VIEWS=copies \
            TEXTURE_POOL=0 RIPE_BLOCKS=0 TEXTURE_NO_WAIT=1 TEXTURE_CATCHUP=0 \
            TEXTURE_STAGE_MS=4 EARLY_TEXTURES_MS=3 LEVELS_ON_DEMAND=0 PRELUDE_UPLOADS=1 \
            SHOW_NEW_LATER=1 POOL_SMALL=1 TABLED_REREAD=1 QUEUE_HOST_TEXTURES=0 \
            HEAP_SYNC_FIRST=1 SYNC_IN_PLACE=1 SPANS_QUICK=1 SYNC_FINE=1 \
            HEAP_SYNC_AT_SUBMIT=1 AMBIENT=0.8 EARLY_DEPTH=1 \
            LEAVE_OUT=02384a60fda6f2d0
        # Left out: the decal heap's relocations (02384a60fda6f2d0; it does
        # not translate here anyway). foxhound also leaves out the heat-haze
        # and in-scattering pass 731a39171b568298 (blocks smeared under
        # DLSS); with EARLY_DEPTH=1 and no DLSS it runs clean, costs no fps
        # (ab haze 21.1 vs base 20.3-20.9) and far trees and roads look
        # better (user, 2026-11-27). =02384a60fda6f2d0,731a39171b568298: as
        # before.
        # Room kept for render targets 2048 MB, not 3072: in Series S the
        # targets take ~1.2 GB, under half of 3072, so the reserve was never
        # given up and ~1.9 GB of the card stood empty while textures waited
        # (faces black or late, wrong colours on first load). With 2048 it
        # goes once they settle: textures waiting 4,344 instead of
        # 10,000-13,000, room in 48 of 56 checks instead of 4 of 23, faces
        # on people "a lot better" (2026-11-27). =3072: as before. Under
        # 10 GB of card memory 1024 (scaled down, not measured: 2048 would be
        # a quarter of an 8 GB card).
        if (( vram_mb >= 10240 )); then defaults CARD_ROOM_FOR_TARGETS_MB=2048; else defaults CARD_ROOM_FOR_TARGETS_MB=1024; fi
        # The layer's helper threads (copies, heap syncs) above normal, as
        # foxhound's own launcher sets it.
        defaults HELPER_PRIORITY=1
        # The light stand-ins for what the title traces rays for (they find
        # nothing without ray tracing), as the user judged them in play
        # (2026-11-27, with the heat-haze and in-scattering pass on):
        # - reflections at 0.25 of the estimate, on opaque surfaces only: at
        #   1 skin shone as if oiled, at 0.5 arms still shiny; on glass
        #   (foxhound's alpha layer) the sky light shows as a rainbow;
        # - creases shaded 1.3 within 1.0 m (default 1 within 0.6): the
        #   bases of buildings and their shadows look right; 1.5 within
        #   1.5 m made faces look like clay;
        # - the air of rooms bounded at 1.5x the light around: rooms were
        #   foggy without it once the in-scattering pass ran (before that
        #   pass came back, 1.5 had looked like a brown fog).
        defaults AMBIENT_SPECULAR=0.25 AMBIENT_SPECULAR_ALPHA=0 AMBIENT_SHADE=1.3,1.0 AMBIENT_AIR=1.5
        # Patches 30-38 and three switches the build had, on together
        # (2026-11-28, porch bench): with 29 and 36 also on, 17.5-19.5 fps
        # against 14.9-18.1 without, in each of 6 interleaved pairs (one by
        # one each was within the ~2 fps noise); pictures clean (skin, arms,
        # trees; no flashes in burst shots). Each =0 off.
        # - TWIN_EXACT: raw twins of views on 4 bytes, not null (patch 30);
        # - QUEUE_INTERLEAVE: new textures between rechecks (32);
        # - SEND_COPIED_FIND, REFRESH_PROBE_US, UNDER_PARTS: less CPU in
        #   the submitting thread's copies and merges (35, 37, 38);
        # - WAIT_RESIDENT=0: no wait for each new piece of card memory (a
        #   Windows need; 76,000 waits, 45.8 s in an 11-minute run);
        # - STORE_BESIDE, COPY_BESIDE: title writes stored and copied beside.
        # Opt-in until tested in real play (2026-11-28 review):
        # - PLACED_FILLS=1 (patch 29): a fill behind a copy at its place reads
        #   from the CPU snapshot captured at Placed::prepare (safe against
        #   title mutations between prepare and batch.fill); 3-pair interleaved
        #   A/B (2026-11-28, porch bench): flight waits 12.9 -> 1.4 ms (-89%),
        #   submit wait ~12.6 -> ~1.7 ms/frame, median 18.4 -> 19.3 fps,
        #   worst 5 s +2.1 to +2.5 fps in every pair, 0.00% stand-in flashes.
        # Opt-in until benched on its own:
        # - PIPELINE_WAIT_ONCE=1 PIPELINE_WAIT_BACKLOG=64 (patch 36): repeat
        #   draws whose pipeline is not ready are skipped (first uses are
        #   spared so one-shot passes keep their wait); opt-in until benched.
        # Patches 45-48 (2026-11-28, clean3 2-pair A/B on porch walk):
        # - WATER_TILES=0 (47): skips the two broken 32-lane water volumetric
        #   shaders (eliminates 50-3,448 ms night GPU spikes and Xid 109 hangs).
        # - RT_SKIN=0 (45): skips ~600/frame unused RT-only CSComputeSkinning*.
        # - CARD_CPU_HEAP=1 (46): moves ~1.3 GB card-copy CPU sides off pinned
        #   /dev/nvidiactl RAM to pageable VirtualAlloc (+1.5 GB free RAM, -1.4 GB
        #   zram swap, 0 warnings, clean screenshots).
        # - CARD_ROOM_FOR_TARGETS_REARM_MB=256 + CARD_ROOM_FOR_BUFFERS_SETTLE_MS=20000
        #   (48): caps phantom VRAM reserves (no_room 89%->59%, 78%->64%).
        defaults PLACED_FILLS=1 TWIN_EXACT=1 QUEUE_INTERLEAVE=1 SEND_COPIED_FIND=1 \
            REFRESH_PROBE_US=300 UNDER_PARTS=1 \
            WAIT_RESIDENT=0 STORE_BESIDE=1 COPY_BESIDE=1 \
            WATER_TILES=0 RT_SKIN=0 CARD_CPU_HEAP=1 \
            CARD_ROOM_FOR_TARGETS_REARM_MB=256 CARD_ROOM_FOR_BUFFERS_SETTLE_MS=20000
        # Patch 59 (2026-11-28, new1-new3 noon A/B, 5 runs): a full GPU compare
        # of card copies only every 30th submission: copy back -4.9 ms (-31 %),
        # +1.75 fps (new2 CI +1.1..+3.5). CARD_COMPARE_EVERY=0: off.
        defaults CARD_COMPARE_EVERY=30
        # Patch 63 (trustno1 PR #1038; new2+new3, 3 runs): large
        # XMemAllocDefault blocks write-watched, not copied whole each frame:
        # preparing -4 ms every run; with CARD_COMPARE_EVERY above, +1.9 fps.
        # Upstream saw possible ground flicker. WATCH_LARGE_XMEM=0: off.
        defaults WATCH_LARGE_XMEM=1
        # soak2 (2026-11-28, 12 min each): without a cap the driver raises the
        # budget at ~minute 6, textures fill it, the card over-commits and fps
        # falls 24 -> 4-6 for good. Capped at 7500 MB: 24-25 fps all 12 min,
        # card ~7640 MB, preparing -6 ms. VRAM_BUDGET_MB=99999: driver's.
        defaults VRAM_BUDGET_MB=7500
        # 2026-12-01 (after the long soak): cap1024 is the default for
        # normal play, the same fixed texture size cap that survived 3 x 1800 s
        # and the 47 min manual drive. Opt out with PLUTO_TEXTURE_MAX=0 (the
        # pre-Dec default: no cap). A value of 2048 or another size is still
        # accepted as an explicit override.
        defaults TEXTURE_MAX=1024
        # Raw buffer views as the title makes them: clamping those whose
        # start is not on 16 bytes (the PC's rule, not the console's) dropped
        # ~950 more draws a frame, 23.1 -> 19.0 fps (2026-11-27). =1: on.
        defaults RAW_VIEW_CLAMP=0
        # Windows of title memory in card memory the CPU maps (resizable
        # BAR) instead of RAM (upstream pull request 6: a 16 GB PC went
        # from 1.6-3 to 10-12 fps). An eighth of the card, at most 3 GB:
        # with 3 GB on a 12 GB card textures filled the rest and the driver
        # refused allocations (NV_ERR_NO_MEMORY; NVIDIA on Linux does not
        # spill card memory into RAM), stalling the game, then the desktop.
        if [[ -z "${PLUTO_WINDOWS_BAR_MB+x}" ]]; then
            bar_mb=$(( vram_mb / 8 ))
            export PLUTO_WINDOWS_BAR_MB=$(( bar_mb < 3072 ? bar_mb : 3072 ))
        fi
        # Resolution and upscaler (scripts/presets.sh): PLUTO_RES =
        # 720-1080 (default, the Series S profile), 1080, 1080-1440, 1440 or
        # 4k; PLUTO_UPSCALER = title (default), dlss-<mode> or fsr-<mode>.
        # PLUTO_NVIDIA_RES (series-s, 1080to1440, 1440) still works.
        pluto_apply_presets "$gpu" || exit 2
        console=(--console "$preset_console")
        # DLSS (NVIDIA Streamline, scripts/streamline.sh), off unless asked:
        # PLUTO_UPSCALER=dlss-<mode>, or PLUTO_DLSS=quality, balanced,
        # performance or dlaa (the runtime itself reads PLUTO_DLSS=1 and
        # PLUTO_DLSS_MODE; presets.sh turns the older form into those two).
        # PLUTO_FRAMEGEN=1 adds frame generation, which wants 1.5-2 GB of
        # the card, so textures get 80 % of the budget instead of 90.
        # PLUTO_STREAMLINE_VERSION (validated above) picks the pinned
        # release; the folder it resolves to is only the default for
        # PLUTO_STREAMLINE_DIR, so an explicit folder still wins.
        if [[ "${PLUTO_DLSS:-0}" == 1 ]]; then
            if sl="$("$ROOT/scripts/streamline.sh" --check "$sl_version")"; then
                # dxvk-nvapi (in the prefix since Proton made it) speaks for
                # the driver; DXVK then shows the card as the NVIDIA it is.
                export DXVK_ENABLE_NVAPI=1
                export WINEDLLOVERRIDES="nvapi64,nvofapi64=n;${WINEDLLOVERRIDES:-}"
                defaults STREAMLINE_DIR="Z:${sl//\//\\}"
                if [[ "${PLUTO_FRAMEGEN:-0}" == 1 ]]; then
                    defaults FRAMEGEN=1 TEXTURE_ROOM_PERCENT=80
                    # Frame generation is kept off (with only a warning in the
                    # log) unless a line of submissions exists: PLUTO_THIN or
                    # PLUTO_ASYNC_SUBMIT (streamline.rs). Ask for frame
                    # generation and you get one, not a silent no-op.
                    # "on" is set and not 0, which is what the runtime checks.
                    line_on() { [[ -n "${1:-}" && "${1}" != 0 ]]; }
                    if ! line_on "${PLUTO_THIN:-}" && ! line_on "${PLUTO_ASYNC_SUBMIT:-}"; then
                        if [[ -n "${PLUTO_ASYNC_SUBMIT+x}" ]]; then
                            echo "run.sh: PLUTO_ASYNC_SUBMIT=0 would keep DLSS frame generation off; setting it to 1 because PLUTO_FRAMEGEN=1" >&2
                        fi
                        export PLUTO_ASYNC_SUBMIT=1
                    fi
                    unset -f line_on
                fi
            else
                echo "run.sh: DLSS needs NVIDIA's Streamline files: run ./setup.sh (or scripts/streamline.sh${sl_version:+ $sl_version}); this launch runs without DLSS" >&2
                export PLUTO_DLSS=0
            fi
        fi
        ;;
    protonida)
        # deynesdev/Protonida: Linux and Wine first, NVIDIA cards. Its
        # settings: those of the test setup (dynamic
        # slots under NVIDIA's capped heap, mip levels streamed on demand).
        # Its author (RTX 4050 Laptop 6 GB, Fedora, Wine Staging): 25-29 fps
        # in Series S without ray tracing, 27 with, once its shaders are
        # prebaked (./play.sh --warm, needed before any comparison).
        # PLUTO_PROTONIDA_RT=1: the title's own ray tracing (the structure
        # builder on the card, the light stand-in off).
        exe="$("$ROOT/scripts/base.sh" protonida)"
        # A shader and pipeline cache of its own: pluto-nvidia's has no
        # build in its keys, so one build could be served the other's.
        pcache="$prefix_dir/cache-protonida"
        mkdir -p "$pcache"
        default PLUTO_CACHE_DIR "Z:${pcache//\//\\}"
        defaults OUTPUT=1280x720 UPSCALER=6 PORT_DESCRIPTORS=1 \
            PORT_GUARD=1 PORT_JOURNAL=1 PORT_DESCRIPTORS_EVERY=32 PORT_DESCRIPTORS_CHECK=2 \
            LATE_WAIT=3 LATE_WAIT_LISTS=1024 ASYNC_SUBMIT=1 VSYNC=0 INPLACE=1 INPLACE_MB=4096 \
            PLANES=1 TEXTURE_BUDGET_MB=1024 TEXTURE_STAGE_MB=64 CARD_ROOM_FOR_TARGETS_MB=1536 \
            CARD_BUFFERS_MB=256 DYNAMIC_SLOTS=499999 LEVELS_ON_DEMAND=1 \
            PIPELINE_WORKERS=4 PIPELINE_WAIT_MS=0 INDIRECT_WINDOW=0 \
            LAND_SKIP=1 GUARD_REST=50000 GUARD_HOT=1000 TEXTURE_NO_WAIT=0 AMBIENT_AIR=1.5 \
            SKIP_PIPELINES=7115e46a79c78f98,59b1ba494f18c894,b8ca32a6899b87fb,659fe9cae59dbd88
        if [[ "${PLUTO_PROTONIDA_RT:-0}" == 1 ]]; then
            defaults BVH_BUILDER=1 SKIP_RT=0 AMBIENT=off AMBIENT_RT=0.35,2.5,0.8
            # The title's own settings as Protonida's launcher sets them
            # ("RTX low"): ray-traced light and reflections, no ray-traced
            # dynamic shadows (27 fps there instead of 17-21).
            # PLUTO_RT_SHADOWS=1: those too.
            if [[ "${PLUTO_RT_SHADOWS:-0}" == 1 ]]; then rt_settings true 2; else rt_settings false 1; fi
        else
            defaults BVH_BUILDER=0 SKIP_RT=1 AMBIENT=1.0
        fi
        ;;
    *)
        echo "run.sh: unknown PLUTO_BUILD $build" >&2
        exit 2
        ;;
esac
# HDR (scripts/hdr.sh): no-op unless PLUTO_HDR is set. The patch lives in the
# pluto-nvidia-hdr build, selected above when PLUTO_BUILD is unset.
if [[ -n "${PLUTO_HDR:-}" && "${PLUTO_HDR}" != 0 ]]; then
    if [[ "$build" != pluto-nvidia-hdr ]]; then
        echo "run.sh: PLUTO_HDR needs PLUTO_BUILD=pluto-nvidia-hdr (or leave PLUTO_BUILD unset); continuing in SDR" >&2
        unset PLUTO_HDR
    else
        # shellcheck source=scripts/hdr.sh
        source "$ROOT/scripts/hdr.sh"
        pluto_hdr_setup
    fi
fi
# --console given: that one instead.
[[ " $* " == *" --console "* ]] && console=()

# Diagnostic: the Vulkan allocation ledger. It counts the app's own
# vkAllocateMemory calls per memory type, which the runtime cannot see (vkd3d
# owns the VkDevice). The layer is C, and C is not on the asset-policy allowlist,
# so it lives outside the repository.
if [[ "${PLUTO_VKMEM:-0}" == 1 ]]; then
    vm_dir="${PLUTO_VKMEM_DIR:-$HOME/scratch/pluto-vkmem/build}"
    if [[ -f "$vm_dir/libpluto_vkmem.so" ]]; then
        export VK_LAYER_PATH="$vm_dir${VK_LAYER_PATH:+:$VK_LAYER_PATH}"
        export VK_INSTANCE_LAYERS="pluto_vkmem${VK_INSTANCE_LAYERS:+:$VK_INSTANCE_LAYERS}"
        export PLUTO_VKMEM=1
        echo "run.sh: PLUTO_VKMEM=1, the Vulkan ledger is loaded (counts, changes nothing)" >&2
    else
        echo "run.sh: PLUTO_VKMEM=1 but $vm_dir has no libpluto_vkmem.so" >&2
    fi
fi

# Diagnostic: print what this launch resolved to and
# exit before the prefix, the session guard or the card is touched.
if [[ "${PLUTO_SHOW_SETTINGS:-0}" == 1 ]]; then
    echo "show-settings: build=$build backend=$backend"
    # The switches a launch resolved to, plus the loader ones a diagnostic can
    # set (the Vulkan ledger), so a test can see the whole hand-over.
    while IFS= read -r v; do printf '%s=%s\n' "$v" "${!v}"; done \
        < <(compgen -v | grep -E '^(PLUTO_[A-Z0-9_]+|VK_[A-Z0-9_]+|VKD3D_[A-Z0-9_]+|PLUTO_VKMEM)$' | sort)
    exit 0
fi

# The layer's own HLSL needs Microsoft's compiler, put next to the exe.
export WINEDLLOVERRIDES="d3dcompiler_47=n,b;${WINEDLLOVERRIDES:-}"
# The title's watchdog off: a world load under Wine can outlast it.
export PLUTO_NO_WATCHDOG="${PLUTO_NO_WATCHDOG-1}"
# The console's own pacing, 30 frames a second (PLUTO_FRAME_RATE; 0: none),
# given to the title too, so its game time follows. 60 made the 30 fps intro
# movie judder (on a 165 Hz screen it alternates 2 and 3 refreshes a frame),
# and the world does not reach 30 anyway.
rate="${PLUTO_FRAME_RATE-30}"
if [[ "$rate" == 0 ]]; then
    default PLUTO_FRAME_INTERVAL_MS 0
else
    default PLUTO_FRAME_INTERVAL_MS "$(awk -v r="$rate" 'BEGIN { printf "%.3f", 1000 / r }')"
fi

# vkd3d-proton: the copy setup.sh fetched, kept until ./update.sh --vkd3d;
# none yet: the pinned master build (the title's BVH walks need its dxil-spirv:
# Proton's recurses without end on them, which stops pipelines being made).
if [[ -z "${PLUTO_VKD3D_DIR+x}" ]]; then
    if [[ -f "$PLUTO_DATA/vkd3d-proton/d3d12.dll" ]]; then
        export PLUTO_VKD3D_DIR="$PLUTO_DATA/vkd3d-proton"
    elif ! "$ROOT/scripts/vkd3d-proton-master.sh" >/dev/null; then
        echo "run.sh: vkd3d-proton master is missing (no network?): pipelines may stop being made" >&2
    fi
fi
# NVIDIA: vkd3d-proton master's raw access chains break the title's shaders.
export VKD3D_DISABLE_EXTENSIONS="${VKD3D_DISABLE_EXTENSIONS-VK_NV_raw_access_chains}"
# An implicit RenderDoc capture layer changes frame timing (and can leave a
# capture window in front of the game). Leave it out unless it was asked for:
# set VK_LOADER_LAYERS_DISABLE= (or your own list) to override.
export VK_LOADER_LAYERS_DISABLE="${VK_LOADER_LAYERS_DISABLE-*renderdoc*}"
# RTX 5070 12 GB guardrails (2026-11-28; not measured yet). PLUTO_GPU_GUARDS=0 leaves all three out.
# - DXVK's DXGI reports at most 10 GiB of card memory, ~1.5-2 GiB under the
#   point (~96 %) where the driver starts faulting pages (Xid 31). The game's
#   own budget (VRAM_BUDGET_MB, 7500) is lower still and is what binds.
# - vkd3d-proton: upload heaps in RAM, not in card memory the CPU maps
#   (no_upload_hvv: frees ~0.4-0.6 GB of card memory, costs PCIe uploads), and
#   the game's own pipeline library cache (pipeline_library_app_cache).
#   Added to any VKD3D_CONFIG already set (presets keep theirs).
if [[ "${PLUTO_GPU_GUARDS:-1}" == 1 ]]; then
    export DXVK_CONFIG="${DXVK_CONFIG:+$DXVK_CONFIG;}dxgi.maxDeviceMemory=10240"
    export VKD3D_CONFIG="${VKD3D_CONFIG:+$VKD3D_CONFIG,}no_upload_hvv,pipeline_library_app_cache"
fi
# NVIDIA's on-disk cache of compiled pipelines (~/.cache/nvidia/GLCache):
# 12 GiB and never trimmed, so pipelines compiled in earlier runs are not
# dropped and compiled again (hitches on entering an area).
# In a folder of the game's own (config.sh: nv_cache_dir).
mkdir -p "$nv_cache_dir"
export __GL_SHADER_DISK_CACHE=1
export __GL_SHADER_DISK_CACHE_PATH="$nv_cache_dir"
export __GL_SHADER_DISK_CACHE_SIZE="${__GL_SHADER_DISK_CACHE_SIZE-12884901888}"
export __GL_SHADER_DISK_CACHE_SKIP_CLEANUP="${__GL_SHADER_DISK_CACHE_SKIP_CLEANUP-1}"
# Not among the variables NVIDIA documents for its cache as far as known:
# harmless if the driver ignores it; it names the cache where honoured.
# The game reads and writes the same finished shard the warm continues, so one
# cache grows and the 3.5 GiB rotation (and the cold rebuild after it) is rare.
if [[ -z "${__GL_SHADER_DISK_CACHE_APP_NAME+x}" ]]; then
    cur_shard=$("$ROOT/scripts/glcache-shard.sh" current 3072 2>/dev/null || true)
    if [[ -n "$cur_shard" ]]; then
        export __GL_SHADER_DISK_CACHE_APP_NAME="pluto-$cur_shard"
    else
        export __GL_SHADER_DISK_CACHE_APP_NAME=pluto
    fi
fi
# AMD (experimental): Mesa's own cache, kept and sized like NVIDIA's.
if [[ "$gpu" == amd ]]; then
    mkdir -p "$PLUTO_DATA/mesa-cache"
    amd_env "$PLUTO_DATA/mesa-cache"
fi
# Finished warm shards are read-only (verified: the driver opens each name in
# this ';'-separated list); the live cache above stays writable and small.
shard_list=$("$ROOT/scripts/glcache-shard.sh" list "${cur_shard:-}" 2>/dev/null || true)
if [[ -n "$shard_list" ]]; then
    export __GL_SHADER_DISK_CACHE_READ_ONLY_APP_NAME="$shard_list"
fi

# PLUTO_DIAG=1: the same build's diagnostics exe, when it was built
# (cargo xwin build --profile diag --features diagnostics in its folder).
if [[ "${PLUTO_DIAG:-0}" == 1 ]]; then
    diag="${exe/\/release\//\/diag\/}"
    # A path with no /release/ in it (the bundled prebuilt exe) has no
    # diagnostics build either: say so, not quietly run the release one.
    if [[ -f "$diag" && "$diag" != "$exe" ]]; then exe="$diag"; else echo "run.sh: no diagnostics build at $diag" >&2; fi
fi
# PLUTO_WARM=1 (./play.sh --warm): instead of the title, the host pipelines
# of every pipeline it has created, made ahead with the same settings (which
# shape them), PLUTO_WARM_JOBS processes at once (default 1: NVIDIA's GLCache
# locks one <app><N>.bin file per concurrent Vulkan context and does not share
# entries across slots, so multiple warm workers write into pluto2..N
# which pluto.exe run on slot 1 never reads). It goes on where it was
# stopped. protonida first translates every console shader in the game's
# folder (its launcher's "Prebake Shaders": at most 2 big ones at once, 4 GB
# of RAM kept free; PLUTO_SHADER_JOBS at once, default 6), which needs no
# earlier run.
if [[ "${PLUTO_WARM:-0}" == 1 ]]; then
    # The refuse check ran before the base was resolved; this block only reaps.
    # shellcheck disable=SC2329 # invoked indirectly by the EXIT trap below
    warm_reap() {
        local i
        warm_live || return 0
        # Give a clean warm a moment to close its own Wine server.
        for ((i = 0; i < ${PLUTO_WARM_REAP_SECS:-20}; i++)); do
            warm_live || return 0
            sleep 1
        done
        echo "run.sh: warm process(es) outlived the warm ($(warm_live_pids | tr '\n' ' ')); stopping them." >&2
        stop_game
        sleep 2
        if warm_live; then
            # shellcheck disable=SC2046 # one word per process id
            kill -KILL $(warm_live_pids) 2>/dev/null || true
        fi
    }
    trap warm_reap EXIT
    if [[ "$build" == protonida ]]; then
        gamedir="$(cd "$(dirname "$title")" && pwd)"
        PLUTO_PREBAKE_BIG_MAX="${PLUTO_PREBAKE_BIG_MAX:-2}" PLUTO_PREBAKE_MIN_FREE_MB="${PLUTO_PREBAKE_MIN_FREE_MB:-4096}" \
            PLUTO_EXE="$exe" "$ROOT/scripts/proton-run.sh" shaders --jobs "${PLUTO_SHADER_JOBS:-6}" "Z:${gamedir//\//\\}"
        if [[ ! -d "$pcache/pipelines" ]]; then
            echo "run.sh: shaders done. No pipelines recorded yet: play once, then ./play.sh --warm again makes them." >&2
            exit 0
        fi
    fi
    # PLUTO_WARM_AGAIN=1: those made before too (play.sh sets it when the
    # driver's cache was lost: the list of those made cannot see that).
    # Patch 43: PLUTO_WARM_THREADS makes pipelines across threads inside one
    # process (one NVIDIA GLCache slot, slot 1 — the one the game reads).
    # Sized from CPU count: all but two logical cores (left for the desktop),
    # clamped 2..12. Was nproc / 2 capped at 6: on 16 threads the warm used
    # about 2-4 cores (load ~2.7) while the user waited on it.
    if [[ -z "${PLUTO_WARM_THREADS+x}" ]]; then
        wt=$(( $(nproc 2>/dev/null || echo 4) - 2 ))
        (( wt < 2 )) && wt=2
        (( wt > 12 )) && wt=12
        export PLUTO_WARM_THREADS="$wt"
    fi
    # PLUTO_WARM_SHARD=NAME: warm into its own app name so no .bin crosses
    # 3.5 GiB; the finished shard is registered only if its files stay small.
    if [[ -n "${PLUTO_WARM_SHARD:-}" ]]; then
        shard_cmds=$("$ROOT/scripts/glcache-shard.sh" begin "$PLUTO_WARM_SHARD") || exit $?
        eval "$shard_cmds"
        warm_list="$nv_cache_dir/GLCache/pluto-warm-shards.txt"
        # Shards the driver may already read (the manifest holds bare names, as
        # the warm list does). A stopped or failed warm must not take these
        # away: `$?` after an `if` is 0, so the old code read every nonzero
        # warm exit as success and discarded (deleted) the shards it had just
        # written, including a continued one. The next launch then missed the
        # cache and re-made the whole set.
        shards_before=$(cat "$nv_cache_dir/pluto-shards" 2>/dev/null || true)
        # play.sh stops a preload with SIGINT to this script's session. Without
        # a trap the whole shell dies before it can register what was made; the
        # partial shard is then never mounted, and the next launch starts cold.
        # `set -e` would end this script at a non-zero warm before the status
        # could be read: `||` exempts the child and captures it instead. The
        # trap records a stop, because the child ends in `exec wine` and need
        # not exit 130 itself; the trap runs while the shell waits, and `$?`
        # is kept.
        stopped=0
        trap 'stopped=1' INT TERM
        warm_rc=0
        PLUTO_EXE="$exe" "$ROOT/scripts/proton-run.sh" warm --jobs "${PLUTO_WARM_JOBS:-1}" \
            ${PLUTO_WARM_AGAIN:+--again} "$@" || warm_rc=$?
        # Ignore more stops through the bookkeeping: a second INT/TERM during
        # done/discard would kill this shell before it registers the shard.
        trap '' INT TERM
        if [[ "$warm_rc" -eq 0 && "$stopped" -eq 0 ]]; then
            # Rust appends every rolled name here; register all of them (or
            # just the base shard when an older build wrote no list).
            if [[ -r "$warm_list" ]]; then
                "$ROOT/scripts/glcache-shard.sh" done-list || exit $?
            else
                "$ROOT/scripts/glcache-shard.sh" 'done' "$PLUTO_WARM_SHARD" || exit $?
            fi
            exit 0
        fi
        if [[ "$stopped" -eq 1 || "$warm_rc" -eq 130 || "$warm_rc" -eq 143 ]]; then
            # Stopped on purpose (Ctrl-C in play.sh: "play now"). Keep what was
            # made: `done` registers a shard only when its files validate, so a
            # cache the driver did not finish writing is still dropped.
            if [[ -r "$warm_list" ]]; then
                "$ROOT/scripts/glcache-shard.sh" done-list || true
            else
                "$ROOT/scripts/glcache-shard.sh" 'done' "$PLUTO_WARM_SHARD" || true
            fi
            exit 130
        fi
        # A real failure: keep a shard the driver already read, and take a new
        # partial one out (its files would otherwise never be mounted).
        if ! printf '%s\n' "$shards_before" | grep -Fxq "$PLUTO_WARM_SHARD"; then
            "$ROOT/scripts/glcache-shard.sh" discard "$PLUTO_WARM_SHARD" || true
        fi
        exit "$warm_rc"
    fi
    # Not exec: the EXIT trap above must run so a leaked warm process is reaped.
    PLUTO_EXE="$exe" "$ROOT/scripts/proton-run.sh" warm --jobs "${PLUTO_WARM_JOBS:-1}" \
        ${PLUTO_WARM_AGAIN:+--again} "$@"
    exit $?
fi
# Warms above do not need a display; the title does.
session_guard || exit 1
# Audio (scripts/audio.sh), all off
# unless set: PLUTO_AUDIO_LATENCY_MSEC and PLUTO_AUDIO_SINK only export
# variables, so the launch below stays an exec. PLUTO_AUDIO_SPATIAL=1 runs a
# PipeWire sink of its own that must end with the game: then not exec, so
# the EXIT trap can take it down.
audio_prepare
# One stderr line before the hand-over (config.sh: pluto_launch_manifest):
# what this launch resolved to, machine-readable, so an arm's log can be
# checked against the profile it declared (the manifest check). Both
# launch paths below run with it printed; a log line only.
pluto_launch_manifest "$build" "$backend" "$exe"
if [[ -n "${_audio_spatial_pid:-}" ]]; then
    trap audio_teardown EXIT
    PLUTO_EXE="$exe" "$ROOT/scripts/proton-run.sh" run "$title" --execute "${console[@]}" "$@"
    exit $?
fi
PLUTO_EXE="$exe" exec "$ROOT/scripts/proton-run.sh" run "$title" --execute "${console[@]}" "$@"
