#!/usr/bin/env bash
# Makes a Proton whose Wine server finds a process's memory views in a tree
# instead of walking the list of all of them.
#
# A title maps and unmaps thousands of memory views a frame, and Wine's
# server checks each new view against every view of the process and walks
# the same list to find one. With the views in a tree ordered by address
# (scripts/wineserver-view-tree.patch, from an upstream issue (#340)), a
# world frame took 556 ms instead of 2,600 to 2,960 (RX 6950 XT, Proton
# Experimental 11.0-20261112).
#
#   scripts/proton-viewtree.sh [output folder]
#   scripts/proton-viewtree.sh --ge [output folder]
#
# Only the server is built, from the Wine source of the installed Proton
# Experimental (or with --ge, the installed GE-Proton* for Wayland HDR10).
# The output folder (default ~/.local/share/pluto/proton-viewtree, or
# proton-viewtree-ge with --ge) holds hard links to every other file of that
# Proton, or a copy where hard links cannot be made. Run it again after
# Steam updates Proton Experimental or GE-Proton.
#
# Needs git, curl, autoconf, flex, bison, perl, python3 and a C compiler.
# The Wine source and build stay in ~/.cache/pluto.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"
GE_MODE=0
if [[ "${1:-}" == "--ge" ]]; then
    GE_MODE=1
    shift
fi
if (( GE_MODE )); then
    OUT="${1:-$PLUTO_DATA/proton-viewtree-ge}"
else
    OUT="${1:-$PLUTO_DATA/proton-viewtree}"
fi
MARK=.pluto-viewtree
if [[ -n "${PROTON_SOURCE:-}" ]]; then
    STOCK="$PROTON_SOURCE"
elif (( GE_MODE )); then
    STOCK=""
    compat="${PLUTO_STEAM_COMPAT_DIR:-$HOME/.local/share/Steam/compatibilitytools.d}"
    for cand in "$compat"/GE-Proton11-17* "$compat"/GE-Proton11-14* "$compat"/GE-Proton* "$compat"/Proton-GE*; do
        if [[ -f "$cand/files/lib/wine/x86_64-windows/winewayland.drv" && -f "$cand/version" ]]; then
            STOCK="$cand"
            break
        fi
    done
else
    STOCK="$(steam_proton || true)"
fi
if [[ -z "$STOCK" || ! -f "$STOCK/version" ]]; then
    if (( GE_MODE )); then
        echo "GE-Proton not found: install GE-Proton11-14 in Steam compatibilitytools.d or set PROTON_SOURCE" >&2
    else
        echo "Proton Experimental not found: install it in Steam or set PROTON_SOURCE" >&2
    fi
    exit 1
fi
STOCK="$(realpath "$STOCK")"

# "1794497090 experimental-11.0-20261112-x86_64" or "1795427215 GE-Proton11-14":
# the release tag is the second field without its architecture.
version=$(awk '{print $2}' "$STOCK/version")
tag=${version%-x86_64}

if [[ "$tag" == GE-Proton* ]]; then
    commit=$(curl -fsSL "https://api.github.com/repos/GloriousEggroll/proton-ge-custom/contents/wine?ref=$tag" |
        python3 -I -c 'import json, sys; print(json.load(sys.stdin)["sha"])')
    staging_commit=$(curl -fsSL "https://api.github.com/repos/GloriousEggroll/proton-ge-custom/contents/wine-staging?ref=$tag" |
        python3 -I -c 'import json, sys; print(json.load(sys.stdin)["sha"])')
    echo "GE-Proton $tag: Wine $commit (wine-staging $staging_commit)"

    ge_root="$PLUTO_CACHE/ge-viewtree-$tag/proton-ge-custom"
    src="$ge_root/wine"
    if [[ ! -f "$src/.prepared-viewtree" ]]; then
        mkdir -p "$(dirname "$ge_root")"
        if [[ ! -d "$ge_root/.git" ]]; then
            git clone --quiet --depth 1 --branch "$tag" \
                https://github.com/GloriousEggroll/proton-ge-custom "$ge_root"
        fi
        if [[ ! -d "$src/.git" ]]; then
            mkdir -p "$src"
            git -C "$src" init -q
            git -C "$src" fetch -q --depth 1 https://github.com/ValveSoftware/wine "$commit"
            git -C "$src" checkout -q FETCH_HEAD
            git -C "$src" fetch -q --depth 2 https://github.com/ValveSoftware/wine e813ca5771658b00875924ab88d525322e50d39f || true
        fi
        if [[ ! -d "$ge_root/wine-staging/.git" ]]; then
            mkdir -p "$ge_root/wine-staging"
            git -C "$ge_root/wine-staging" init -q
            git -C "$ge_root/wine-staging" fetch -q --depth 1 https://github.com/wine-staging/wine-staging "$staging_commit"
            git -C "$ge_root/wine-staging" checkout -q FETCH_HEAD
        fi
        # Run GE's wineopenxr + wine patch sections so SERVER_PROTOCOL_VERSION
        # and every server/ request layout match GE-Proton's ntdll.so exactly.
        python3 - "$ge_root/patches/protonprep-valve-staging.sh" "$ge_root/.prep-wine-only.sh" <<'PY'
import pathlib, sys
lines = pathlib.Path(sys.argv[1]).read_text().splitlines()
out = ["#!/bin/bash", "set -euo pipefail"]
for l in lines:
    if "### (1) PREP SECTION ###" in l:
        break
    if not l.startswith("#!"):
        out.append(l)
def extract_block(start_line):
    blk, active = [], False
    for l in lines:
        if not active and l.strip() == start_line:
            active = True
        if active:
            blk.append(l)
            if l.strip() == "popd":
                return blk
    raise RuntimeError(f"missing {start_line}")
out.extend(extract_block("pushd wineopenxr"))
out.extend(extract_block("pushd wine"))
pathlib.Path(sys.argv[2]).write_text("\n".join(out) + "\n")
PY
        (cd "$ge_root" && bash "$ge_root/.prep-wine-only.sh") > "$ge_root/prep-wine.log" 2>&1 ||
            { echo "GE wine prep failed: $ge_root/prep-wine.log" >&2; exit 1; }
        # GE-Proton11-17 already carries the same change (its hotfix 0078,
        # "server: Store process views in an rb tree"); applying ours again
        # would fail on an already-patched tree.
        if ! grep -q views_tree "$src/server/process.h"; then
            git -C "$src" apply "$ROOT/scripts/wineserver-view-tree.patch"
        fi
        (cd "$src" && ./tools/make_requests && ./tools/make_specfiles) >/dev/null
        (cd "$src/dlls/winevulkan" && python3 make_vulkan -x vk.xml -X video.xml) >/dev/null
        (cd "$src" && autoreconf -fi) >/dev/null 2>&1
        touch "$src/.prepared-viewtree"
    fi
    build="$src/build-server"
    EXTRA_CONF=(--without-openxr)
else
    commit=$(curl -fsSL "https://api.github.com/repos/ValveSoftware/Proton/contents/wine?ref=$tag" |
        python3 -I -c 'import json, sys; print(json.load(sys.stdin)["sha"])')
    echo "Proton $tag: Wine $commit"

    src="$PLUTO_CACHE/wine-$commit"
    if [[ ! -f "$src/.prepared" ]]; then
        rm -rf "${src:?}"
        mkdir -p "$src"
        git -C "$src" init -q
        git -C "$src" fetch -q --depth 1 https://github.com/ValveSoftware/wine "$commit"
        git -C "$src" checkout -q FETCH_HEAD
        # GE-Proton11-17 already carries the same change (its hotfix 0078,
        # "server: Store process views in an rb tree"); applying ours again
        # would fail on an already-patched tree.
        if ! grep -q views_tree "$src/server/process.h"; then
            git -C "$src" apply "$ROOT/scripts/wineserver-view-tree.patch"
        fi
        # Files Proton's build generates before configure: the server protocol
        # (Proton's ntdll speaks the regenerated one), the syscall tables and
        # winevulkan's headers, which the makefile generator reads.
        (cd "$src" && ./tools/make_requests && ./tools/make_specfiles) >/dev/null
        (cd "$src/dlls/winevulkan" && python3 make_vulkan -x vk.xml -X video.xml) >/dev/null
        (cd "$src" && autoreconf -fi) >/dev/null 2>&1
        touch "$src/.prepared"
    fi
    build="$src/build"
    EXTRA_CONF=()
fi

if [[ ! -f "$build/Makefile" ]]; then
    mkdir -p "$build"
    (cd "$build" && ../configure --enable-win64 --disable-tests --without-x --without-wayland \
        --without-gstreamer --without-cups --without-sane --without-pcap --without-capi \
        --without-v4l2 --without-gphoto --without-krb5 --without-netapi --without-opencl \
        --without-pulse --without-alsa --without-oss --without-usb --without-sdl --without-unwind \
        --without-dbus --without-gnutls --without-freetype --without-fontconfig --without-vulkan \
        --without-osmesa "${EXTRA_CONF[@]}" CFLAGS="-O2" > configure.log 2>&1) ||
        { echo "configure failed: $build/configure.log" >&2; exit 1; }
fi
make -C "$build" -j"$(nproc)" server/wineserver > "$build/make.log" 2>&1 ||
    { echo "the server's build failed: $build/make.log" >&2; exit 1; }

# The output folder is only ever replaced when it is one this script made.
if [[ -e "$OUT" ]]; then
    if [[ ! -f "$OUT/$MARK" ]]; then
        echo "$OUT exists and was not made by this script: give another folder" >&2
        exit 1
    fi
    rm -rf "${OUT:?}"
fi
mkdir -p "$(dirname "$OUT")"
if ! cp -al "$STOCK" "$OUT" 2>/dev/null; then
    rm -rf "${OUT:?}"
    echo "hard links are not possible there: copying Proton (about 1.5 GB)" >&2
    cp -a "$STOCK" "$OUT"
fi
# A hard link shares its file with Steam's Proton: it is removed, never
# written through.
rm -f "${OUT:?}/files/bin/wineserver"
cp "$build/server/wineserver" "$OUT/files/bin/wineserver"
chmod 755 "$OUT/files/bin/wineserver"
echo "$version $commit" > "$OUT/$MARK"

# Check that this Proton's Wine starts this server, when no Wine runs in
# the runtime's prefix (proton-run.sh's default) and the prefix exists.
prefix="$(proton_prefix)/pfx"
if [[ -f "$prefix/system.reg" ]] && ! pgrep -x wineserver >/dev/null; then
    env -u DISPLAY -u WAYLAND_DISPLAY WINEPREFIX="$prefix" WINEDEBUG=-all \
        "$OUT/files/bin/wine" cmd /c exit >/dev/null 2>&1 &
    server=""
    for _ in $(seq 40); do
        sleep 0.25
        pid=$(pgrep -x wineserver | head -1) || true
        if [[ -n "$pid" ]]; then server=$(readlink "/proc/$pid/exe"); break; fi
    done
    wait || true
    WINEPREFIX="$prefix" "$OUT/files/bin/wineserver" -k 2>/dev/null || true
    if [[ "$server" != "$(realpath "$OUT/files/bin/wineserver")" ]]; then
        echo "check failed: Wine started ${server:-no server} instead of $OUT/files/bin/wineserver" >&2
        exit 1
    fi
    echo "checked: this Proton's Wine starts the new server"
fi
echo "made $OUT (scripts/proton-run.sh uses it while it matches Proton $tag)"
