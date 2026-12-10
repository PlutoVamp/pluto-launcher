#!/usr/bin/env bash
# setup.sh: Pluto Launcher's setup. Gets everything ready to play, step by
# step, asking only what it can't find out itself. Safe to run again: steps already done are skipped.
#
#   ./setup.sh           set up (or repair) what is missing
#   ./setup.sh --check   only say what is ready and what is not
set -uo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"
load_config

# Which card (scripts/gpu-vendor.sh, through config.sh): nvidia, amd or none.
# An AMD card counts only from 2 GB (a Ryzen desktop's integrated GPU does
# not); it is experimental (Track E in GOALS.md), so its steps differ below.
vendor=none
if declare -F gpu_vendor >/dev/null; then vendor=$(gpu_vendor); fi

# True when the bundled prebuilt game layer (prebuilt/, put there by
# a release bundle) was built from THIS tree's b90
# patch stack: the same patches + base-rename.sh hash scripts/base.sh pins
# its own builds with, which run.sh's prebuilt_exe also checks before
# launching the exe. With it, no Rust toolchain is needed at all.
prebuilt_ok() {
    [[ -f "$ROOT/prebuilt/pluto.exe" && -f "$ROOT/prebuilt/BUILD_INFO.txt" ]] || return 1
    local want got
    want=$( (
            shopt -s nullglob
            set -- "$ROOT/scripts/bases/pluto-nvidia/b90"/*.patch
            (( $# )) || exit 1
            cat /dev/null "$@" "$ROOT/scripts/base-rename.sh" | sha256sum | cut -d' ' -f1
        ) ) || return 1
    got=$(sed -nE 's/^prepared_sha256=([0-9a-f]{64})$/\1/p' "$ROOT/prebuilt/BUILD_INFO.txt" | head -n1)
    [[ -n "$got" && "$got" == "$want" ]]
}
prebuilt=0
prebuilt_ok && prebuilt=1

CHECK=0
[[ "${1:-}" == --check ]] && CHECK=1

bold=$'\e[1m'; green=$'\e[32m'; yellow=$'\e[33m'; red=$'\e[31m'; off=$'\e[0m'
[[ -t 1 ]] || { bold=; green=; yellow=; red=; off=; }
step=0; total=8; problems=0
title() { step=$((step + 1)); printf '\n%s[%d/%d] %s%s\n' "$bold" "$step" "$total" "$1" "$off"; }
ok()    { printf '  %s✓%s %s\n' "$green" "$off" "$1"; }
warn()  { printf '  %s!%s %s\n' "$yellow" "$off" "$1"; }
bad()   { printf '  %s✗%s %s\n' "$red" "$off" "$1"; problems=$((problems + 1)); }
say()   { printf '    %s\n' "$1"; }
# ask "Question?" Y|N: true for yes; the capital letter is the default.
ask() {
    (( CHECK )) && return 1
    local reply
    read -r -p "  $1 [$( [[ $2 == Y ]] && echo Y/n || echo y/N )] " reply
    reply=${reply:-$2}
    [[ $reply == [Yy]* ]]
}
# The AMD card's name, in plain words: lspci's name for it when lspci knows
# the card, else its device id from sysfs. Nothing without an AMD card.
amd_card_name() {
    local dir dev name
    dir=$(amd_card_dir) || return 0
    [[ -n "$dir" ]] || return 0
    dev=$(readlink -f "$dir" 2>/dev/null) || dev=$dir
    dev=${dev##*/}
    name=""
    if command -v lspci >/dev/null; then
        name=$(lspci -s "$dev" 2>/dev/null | head -1 | sed -E 's/^[0-9a-f:.]+ [^:]+: //')
    fi
    [[ -n "$name" ]] || name="AMD device $(cat "$dir/device" 2>/dev/null || echo unknown)"
    printf '%s\n' "$name"
}

printf '%sPluto Launcher: setup%s\n' "$bold" "$off"
(( CHECK )) && echo "(checking only: nothing is changed)"
echo "Settings are kept in $PLUTO_CONFIG"

# 1. Tools ------------------------------------------------------------------
title "Tools to build with"
# The bundled prebuilt game layer needs no Rust toolchain at all: only the
# launcher's own tools and the C tools of the Wine-server build (step 3).
# clang is cargo-xwin's C compiler for Windows programs (clang-cl, for the
# crates with C code): needed only when the game layer builds from source.
tools=(git curl python3 autoconf flex bison perl gcc make)
if (( ! prebuilt )); then tools+=(cargo rustup clang); fi
missing=()
for tool in "${tools[@]}"; do
    command -v "$tool" >/dev/null || missing+=("$tool")
done
if (( ${#missing[@]} )); then
    bad "missing: ${missing[*]}"
    pkgs=$(printf '%s\n' "${missing[@]}" | sed 's/^cargo$/rustup/; s/^python3$/python/; s/^gcc$/base-devel/; s/^make$/base-devel/' | sort -u | tr '\n' ' ')
    if command -v pacman >/dev/null; then
        say "On CachyOS/Arch: sudo pacman -S --needed $pkgs"
        if ask "Install them now (asks for your password)?" Y; then
            # shellcheck disable=SC2086
            sudo pacman -S --needed $pkgs && problems=$((problems - 1)) && ok "installed"
        fi
    else
        say "Install them with your distribution's package manager, then run this again."
    fi
elif (( prebuilt )); then
    ok "git, curl, python3 and the C build tools are there"
else
    ok "git, curl, python3, Rust and the C build tools are there"
fi
if (( prebuilt )); then
    ok "the bundled prebuilt game layer is used: no Rust toolchain, Windows target or cargo-xwin to install"
else
    if command -v rustup >/dev/null; then
        if rustup target list --installed 2>/dev/null | grep -q x86_64-pc-windows-msvc; then
            ok "Rust can build for Windows"
        elif ask "Add Rust's Windows target (needed to build the game layer)?" Y; then
            rustup target add x86_64-pc-windows-msvc && ok "added"
        else
            bad "Rust's Windows target is missing (rustup target add x86_64-pc-windows-msvc)"
        fi
    fi
    if command -v cargo-xwin >/dev/null; then
        ok "cargo-xwin is there"
    elif ask "Install cargo-xwin (builds Windows programs on Linux, a few minutes)?" Y; then
        cargo install --locked cargo-xwin && ok "installed"
    else
        bad "cargo-xwin is missing (cargo install --locked cargo-xwin)"
    fi
fi

# 2. Proton Experimental ----------------------------------------------------
title "Proton Experimental (from Steam)"
if stock=$(steam_proton); then
    ok "found: $(proton_version "$stock")"
else
    bad "not installed"
    say "In Steam: Library, then the Tools filter, install \"Proton Experimental\"."
    say "Then run ./setup.sh again."
fi

# 3. The faster Wine server -------------------------------------------------
title "Proton with the faster Wine server"
say "The game maps thousands of memory views a frame; this Wine server finds"
say "them in a tree instead of a list (world frames about 5 times faster)."
if [[ -n "${PROTON:-}" ]]; then
    if [[ -x "$PROTON/files/bin/wine" ]]; then ok "using $PROTON (set in the config)"; else bad "PROTON=$PROTON has no files/bin/wine"; fi
    made=$(viewtree_made)
    if [[ -n "${stock:-}" && "$made" != "$(proton_version "$stock")" ]]; then
        warn "made from $made, but Steam has updated Proton since: run ./update.sh"
    else
        ok "ready ($made)"
    fi
elif [[ -n "${stock:-}" ]]; then
    if ask "Build it now (10-20 minutes, once per Proton update)?" Y; then
        if "$ROOT/scripts/proton-viewtree.sh"; then ok "built"; else bad "the build failed (see above)"; fi
    else
        warn "not built: the game runs, but much slower (./setup.sh builds it later)"
    fi
else
    bad "needs Proton Experimental first (step 2)"
fi

# 4. vkd3d-proton -----------------------------------------------------------
title "vkd3d-proton (Direct3D 12 on Vulkan)"
say "A newer one than Proton's, which builds the game's shaders correctly. It"
say "is kept as it is until you run ./update.sh --vkd3d."
if [[ -n "${PLUTO_VKD3D_DIR:-}" && -f "$PLUTO_VKD3D_DIR/d3d12.dll" ]]; then
    ok "ready: $PLUTO_VKD3D_DIR"
elif ask "Download it now (a few MB)?" Y; then
    if dir=$("$ROOT/scripts/vkd3d-proton-master.sh"); then
        save_config PLUTO_VKD3D_DIR "$dir"; PLUTO_VKD3D_DIR=$dir
        ok "ready: $dir ($(cut -c1-12 "$dir/.commit" 2>/dev/null))"
    else
        bad "the download failed (see above)"
    fi
else
    bad "not set up"
fi

# 5. d3dcompiler_47.dll -----------------------------------------------------
title "Microsoft's d3dcompiler_47.dll"
say "The game layer compiles some of its own shaders with it. It is Microsoft's"
say "and can't be shared: it comes from a Windows install (C:\\Windows\\System32)."
want="$PLUTO_DATA/d3dcompiler_47.dll"
real_dll() { dll_ok "$1" && ! grep -aq "Wine placeholder DLL\|Wine builtin DLL" "$1"; }
current="${D3DCOMPILER_47:-$want}"
if [[ -f "$current" ]] && real_dll "$current"; then
    ok "ready: $current (version $(dll_version "$current"))"
else
    [[ -f "$current" ]] && warn "$current is too old or Wine's own (version $(dll_version "$current" || echo unknown))"
    # Copies on this PC that would do: other Wine/Proton prefixes, Downloads.
    # PLUTO_DLL_SEARCH_DIRS: colon-separated folders to search instead of the default.
    default_dll_dirs="$HOME/.wine:$HOME/Games:$HOME/Downloads:$HOME/.local/share/Steam/steamapps/compatdata:$HOME/.local/share/Steam/steamapps/common:$HOME/.steam/steam/steamapps/common:$PLUTO_DATA/proton/pfx"
    [[ -n "${GAME:-}" ]] && default_dll_dirs="$default_dll_dirs:${GAME%/*}"
    IFS=':' read -r -a dll_search_dirs <<< "${PLUTO_DLL_SEARCH_DIRS:-$default_dll_dirs}"
    search_existing=()
    for d in "${dll_search_dirs[@]}"; do
        [[ -n "$d" && -d "$d" ]] && search_existing+=("$d")
    done
    found=""
    if (( ${#search_existing[@]} )); then
        while IFS= read -r f; do
            real_dll "$f" && { found=$f; break; }
        done < <(find "${search_existing[@]}" \
                      -maxdepth 7 -iname d3dcompiler_47.dll -size +1M 2>/dev/null)
    fi
    pick=""
    if [[ -n "$found" ]] && ask "Use the copy found at $found (version $(dll_version "$found"))?" Y; then
        pick=$found
    elif (( ! CHECK )); then
        read -r -p "  Path to a d3dcompiler_47.dll from Windows 10 or 11 (empty: skip): " pick
        pick=${pick/#\~/$HOME}
    fi
    if [[ -n "$pick" ]]; then
        if [[ -f "$pick" ]] && real_dll "$pick"; then
            mkdir -p "$PLUTO_DATA" && cp -f "$pick" "$want"
            save_config D3DCOMPILER_47 "$want"
            ok "copied to $want (version $(dll_version "$want"))"
        else
            bad "$pick is not a Windows 10+ d3dcompiler_47.dll"
        fi
    else
        bad "not set up: the game layer won't build without it"
    fi
fi

# 6. The game ---------------------------------------------------------------
title "Your copy of the game"
if [[ -n "${GAME:-}" && -f "$GAME" ]]; then
    ok "$GAME"
else
    [[ -n "${GAME:-}" ]] && warn "$GAME is gone"
    found=$(find "$HOME/Downloads" "$HOME/Games" "$HOME/games" -maxdepth 4 \
                 -name game_scarlett_master.exe 2>/dev/null | head -1)
    pick=""
    if [[ -n "$found" ]] && ask "Use $found?" Y; then
        pick=$found
    elif (( ! CHECK )); then
        read -r -p "  The game's folder, or its game_scarlett_master.exe (empty: skip): " pick
        pick=${pick/#\~/$HOME}
        [[ -d "$pick" ]] && pick="$pick/game_scarlett_master.exe"
    fi
    if [[ -n "$pick" && -f "$pick" ]]; then
        save_config GAME "$(realpath "$pick")"; GAME=$(realpath "$pick")
        ok "$GAME"
    else
        bad "not set: ./play.sh needs it (or give the path to ./play.sh)"
    fi
fi

# 7. Build and shortcut -----------------------------------------------------
title "The game layer, DLSS files and the app menu shortcut"
if (( prebuilt )); then
    ok "the bundled prebuilt game layer is used (prebuilt/pluto.exe, built from this tree's b90 patch stack)"
    # The layer's own HLSL needs Microsoft's d3dcompiler_47.dll beside its
    # exe; the bundle never carries it, so the tester's copy (step 5) is
    # put beside the bundled exe the way scripts/base.sh puts it beside the
    # one it builds. run.sh does the same at launch, so even a setup run
    # that skips this never breaks a launch.
    pb_dll="${D3DCOMPILER_47:-$PLUTO_DATA/d3dcompiler_47.dll}"
    if [[ -f "$pb_dll" ]] && real_dll "$pb_dll"; then
        pb_target="$ROOT/prebuilt"
        if [[ ! -w "$pb_target" ]]; then
            pb_target="$PLUTO_CACHE/prebuilt"
        fi
        if (( CHECK )); then
            if [[ -f "$pb_target/d3dcompiler_47.dll" ]]; then
                ok "d3dcompiler_47.dll is beside the bundled game layer"
            else
                warn "d3dcompiler_47.dll will be copied beside the bundled game layer (run this without --check)"
            fi
        else
            mkdir -p "$pb_target"
            cmp -s "$pb_dll" "$pb_target/d3dcompiler_47.dll" ||
                cp -f "$pb_dll" "$pb_target/d3dcompiler_47.dll"
            ok "d3dcompiler_47.dll put beside the bundled game layer (version $(dll_version "$pb_dll" || echo unknown))"
        fi
    fi
else
    exe_dir="$PLUTO_CACHE/bases"
    if compgen -G "$exe_dir/pluto-nvidia-*/target/x86_64-pc-windows-msvc/release/pluto.exe" >/dev/null; then
        ok "the game layer is built (it rebuilds itself when it changes)"
    elif ask "Build the game layer now (a few minutes; otherwise on the first start)?" Y; then
        if D3DCOMPILER_47="${D3DCOMPILER_47:-$want}" "$ROOT/scripts/base.sh" pluto-nvidia >/dev/null; then
            ok "built"
        else
            bad "the build failed (see above)"
        fi
    else
        warn "it builds on the first start instead"
    fi
fi
# NVIDIA's DLSS files (optional: PLUTO_DLSS and PLUTO_FRAMEGEN in play.sh).
# An AMD card does not need them: it uses the title's own FidelityFX path.
if [[ "$vendor" == amd ]]; then
    say "NVIDIA's DLSS files are NVIDIA-only: skipped (an AMD card uses the title's own FidelityFX path)"
elif dir=$("$ROOT/scripts/streamline.sh" --check 2>/dev/null); then
    ok "NVIDIA's DLSS files are there ($dir)"
elif ask "Download NVIDIA's DLSS files from NVIDIA's GitHub (276 MB once, 70 MB kept; optional)?" Y; then
    if "$ROOT/scripts/streamline.sh" >/dev/null; then
        ok "DLSS files ready"
    else
        warn "the download failed (see above): the game runs without DLSS"
    fi
else
    warn "no DLSS files: the game runs without DLSS (scripts/streamline.sh fetches them later)"
fi
desktop="${XDG_DATA_HOME:-$HOME/.local/share}/applications/pluto-launcher.desktop"
if [[ -f "$desktop" ]] && grep -q "$ROOT/scripts/pluto-gui.sh" "$desktop"; then
    ok "the app menu has \"Pluto Launcher\""
elif ask "Add \"Pluto Launcher\" to the app menu?" Y; then
    "$ROOT/scripts/install-shortcut.sh" && ok "added: look for \"Pluto Launcher\" in the app menu"
else
    warn "no shortcut: start it with ./play.sh"
fi

# 8. This PC -----------------------------------------------------------------
title "This PC (Linux settings the game depends on)"
# ntsync: Wine's fastest way to wait (the game waits a lot). Proton uses it
# by itself when the device is there and readable.
if [[ -c /dev/ntsync && -r /dev/ntsync && -w /dev/ntsync ]]; then
    ok "ntsync is on"
else
    warn "no usable /dev/ntsync: the game waits more slowly (fsync instead)"
    say "Load it now and at every boot:"
    say "  sudo modprobe ntsync && echo ntsync | sudo tee /etc/modules-load.d/ntsync.conf"
fi
# Wine maps a great many memory regions for the game.
maps=$(sysctl -n vm.max_map_count 2>/dev/null || echo 0)
if (( maps >= 1048576 )); then
    ok "memory map limit: $maps"
else
    warn "memory map limit is $maps; the game can crash below 1048576"
    say "  echo vm.max_map_count=1048576 | sudo tee /etc/sysctl.d/80-pluto-launcher.conf && sudo sysctl --system"
fi
# RAM and swap: the game wants most of 32 GB.
ram=$(awk '/^MemTotal:/ {printf "%d", $2 / 1048576 + 0.5}' /proc/meminfo)
swap=$(awk '/^SwapTotal:/ {printf "%d", $2 / 1048576 + 0.5}' /proc/meminfo)
if (( ram >= 31 )); then ok "RAM: $ram GB"; else warn "RAM: $ram GB (the game wants 32 GB; expect slowdowns)"; fi
if (( swap >= 16 )); then
    ok "swap: $swap GB$(zramctl --noheadings 2>/dev/null | grep -q . && echo ' (zram)')"
else
    warn "swap: $swap GB: with little swap, running out of RAM ends the game or freezes the PC"
    say "  CachyOS sets up zram by default (the zram-generator package)."
fi
# The kernel: fixes the game's memory tracking relies on.
if kernel_ok; then
    ok "kernel $(uname -r)"
else
    warn "kernel $(uname -r): older than $kernel_min (PAGEMAP_SCAN / userfaultfd fixes); update the system"
fi
# Something that steps in before the PC freezes when memory runs out.
# systemd-oomd acts on a whole cgroup: once swap is ~90 % used (the game can
# commit 27-46 GB) it may end the desktop session, game and all.
if systemctl is-active -q systemd-oomd 2>/dev/null; then
    warn "systemd-oomd is running: if swap fills while the game runs, it may end the whole session"
    say "  earlyoom ends only the biggest process (play.sh makes that the game):"
    say "  sudo systemctl disable --now systemd-oomd && sudo pacman -S --needed earlyoom && sudo systemctl enable --now earlyoom"
elif systemctl is-active -q earlyoom 2>/dev/null; then
    ok "an early out-of-memory handler is running (earlyoom)"
else
    warn "no early out-of-memory handler: if RAM runs out, the PC can freeze before the kernel acts"
    say "  play.sh makes the game the first to go if it comes to that. For more:"
    say "  sudo pacman -S --needed earlyoom && sudo systemctl enable --now earlyoom"
fi
# NVIDIA: the driver, its modesetting, and resizable BAR (the build puts game
# memory windows in card memory the CPU maps, when the BAR is big enough).
if command -v nvidia-smi >/dev/null && gpu=$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader,nounits 2>/dev/null | head -1) && [[ -n "$gpu" ]]; then
    ok "NVIDIA: ${gpu%%,*}, driver $(cut -d, -f2 <<<"$gpu" | tr -d ' ')"
    vram=$(cut -d, -f3 <<<"$gpu" | tr -d ' ')
    bar=$(nvidia-smi -q -d MEMORY 2>/dev/null | awk '/BAR1 Memory Usage/ {f=1} f && /Total/ {print $3; exit}')
    if [[ -n "$bar" && -n "$vram" ]] && (( bar >= vram )); then
        ok "resizable BAR is on ($bar MiB)"
    else
        warn "resizable BAR looks off (${bar:-?} MiB for ${vram:-?} MiB of VRAM): turn on \"Resizable BAR\" and \"Above 4G decoding\" in the BIOS"
    fi
    if [[ "$(cat /sys/module/nvidia_drm/parameters/modeset 2>/dev/null)" == Y ]]; then
        ok "nvidia-drm modesetting is on"
    else
        warn "nvidia-drm modesetting is off (add nvidia_drm.modeset=1 to the kernel command line)"
    fi
    # Vulkan: vkd3d-proton needs the loader and NVIDIA's driver file for it.
    if ldconfig -p 2>/dev/null | grep -q 'libvulkan\.so\.1 (libc6,x86-64)' &&
        [[ -f /usr/share/vulkan/icd.d/nvidia_icd.json || -f /etc/vulkan/icd.d/nvidia_icd.json ]]; then
        ok "Vulkan: the loader and NVIDIA's driver file are there"
    else
        warn "Vulkan looks incomplete: sudo pacman -S --needed vulkan-icd-loader nvidia-utils"
    fi
    # play.sh and the benchmarks read the driver's errors (NV_ERR_NO_MEMORY,
    # Xid) from the kernel log, which needs access to the journal.
    if [[ -n "$(journalctl -k -n 1 --no-pager 2>/dev/null)" ]]; then
        ok "the kernel log is readable (the driver's errors are reported after a session)"
    else
        warn "the kernel log is not readable: the driver's errors are not reported. Add yourself to its group:"
        say "  sudo usermod -aG systemd-journal \"$USER\" (log in again afterwards)"
    fi
elif [[ "$vendor" == amd ]]; then
    # AMD (experimental, Track E): the card from sysfs, Mesa's Vulkan driver
    # instead of NVIDIA's, and the NVIDIA-only steps said and skipped.
    amd_name=$(amd_card_name)
    amd_mb=$(amd_card_mb total)
    warn "AMD card: ${amd_name}${amd_mb:+, ${amd_mb} MB of memory}: support is experimental and untested"
    say "  Try it: PLUTO_EXPERIMENTAL_AMD=1 ./play.sh"
    say "  Or keep it on for every launch: add PLUTO_EXPERIMENTAL_AMD=1 to $PLUTO_CONFIG"
    say "  resizable BAR: NVIDIA-only, skipped"
    if ldconfig -p 2>/dev/null | grep -q 'libvulkan\.so\.1 (libc6,x86-64)' &&
        compgen -G '/usr/share/vulkan/icd.d/*radeon*icd*.json' >/dev/null; then
        ok "Vulkan: the loader and Mesa's RADV driver file are there"
    else
        warn "Vulkan looks incomplete: sudo pacman -S --needed vulkan-icd-loader mesa vulkan-radeon"
    fi
    if [[ -n "$(journalctl -k -n 1 --no-pager 2>/dev/null)" ]]; then
        ok "the kernel log is readable (the driver's faults are reported after a session)"
    else
        warn "the kernel log is not readable: the driver's faults are not reported. Add yourself to its group:"
        say "  sudo usermod -aG systemd-journal \"$USER\" (log in again afterwards)"
    fi
else
    bad "no NVIDIA card or driver found (nvidia-smi): Pluto Launcher is made for one"
fi
# The CPU's performance profile while playing (play.sh uses it by itself).
if command -v game-performance >/dev/null || { command -v powerprofilesctl >/dev/null && powerprofilesctl list 2>/dev/null | grep -q 'performance:'; }; then
    ok "the CPU switches to its performance profile while the game runs"
else
    warn "no power-profiles-daemon: the CPU keeps its current profile while playing"
fi

echo
if (( problems > 0 )); then
    printf '%s%d thing(s) still need attention (marked ✗ above).%s Fix them and run ./setup.sh again.\n' "$red" "$problems" "$off"
    exit 1
fi
# The first launch compiles the opening shaders itself (about 4 minutes).
# Offer that pass here instead, where it is expected (Dolphin's "compile
# before startup", RT64's prepare-per-section): the same play.sh --warm,
# once, interactive terminals only, never in --check.
warm_hint="the first launch compiles the opening shaders (about 4 minutes); ./play.sh --warm does it now"
layer_ready=0
if (( prebuilt )) || compgen -G "$PLUTO_CACHE/bases/pluto-nvidia-*/target/x86_64-pc-windows-msvc/release/pluto.exe" >/dev/null; then
    layer_ready=1
fi
warm_state=skipped
if (( CHECK )); then
    say "$warm_hint"
elif (( ! layer_ready )); then
    say "the game layer is not built yet: the first ./play.sh builds it, then ./play.sh --warm compiles the shaders"
elif [[ -t 0 ]]; then
    echo
    say "Compile the opening shaders now (about 4 minutes, plus anything setup left to build)? The first launch does it otherwise."
    # A tty is not proof of an answer, and a warm pass can hang; bound both.
    warm_reply=""
    read -r -t 30 -p "  [y/N] " warm_reply || true
    case "$warm_reply" in
        [yY]|[yY][eE][sS])
            if timeout 1800 "$ROOT/play.sh" --warm; then
                warm_state=warmed
                ok "the opening shaders are compiled; the first launch starts smooth"
            else
                warm_state=failed
                warn "the warm pass did not finish; the first launch compiles what is missing"
            fi
            ;;
        *) say "  skipped; the first launch compiles them" ;;
    esac
else
    say "no terminal to ask about the warm pass here; ./play.sh --warm runs it"
fi
if [[ "$warm_state" == failed ]]; then
    printf '%sSetup is done, but the warm pass did not finish.%s Start the game from the app menu (\"Pluto Launcher\") or with ./play.sh; the first launch compiles what is missing.\n' "$yellow" "$off"
else
    printf '%sAll set.%s Start the game from the app menu (\"Pluto Launcher\") or with ./play.sh\n' "$green" "$off"
fi
echo "Tip: close other games and Discord first; the game needs most of 32 GB of RAM."
