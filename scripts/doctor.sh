#!/usr/bin/env bash
# doctor.sh: read-only runtime health check for Pluto Launcher
# (also invoked via `./play.sh --doctor`).
# Prints a concise diagnostic summary suitable for troubleshooting or bug
# reports without modifying files, caches, or running processes.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"
load_config

bold=$'\e[1m'; green=$'\e[32m'; yellow=$'\e[33m'; red=$'\e[31m'; off=$'\e[0m'
[[ -t 1 ]] || { bold=; green=; yellow=; red=; off=; }
fails=0
warns=0
ok()   { printf '  %sOK%s    %s\n' "$green" "$off" "$1"; }
warn() { printf '  %sWARN%s  %s\n' "$yellow" "$off" "$1"; warns=$(( warns + 1 )); }
fail() { printf '  %sFAIL%s  %s\n' "$red" "$off" "$1"; fails=$(( fails + 1 )); }

printf '%sPluto Launcher: doctor%s\n' "$bold" "$off"

# 1. Launcher & patches -----------------------------------------------------
printf '\n%sLauncher%s\n' "$bold" "$off"
rev=$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo "unknown")
branch=$(git -C "$ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "unknown")
shopt -s nullglob
patches=("$ROOT/scripts/bases/pluto-nvidia/b90"/*.patch)
ok "checkout: $branch @ $rev (${#patches[@]} active Pluto patches)"
if game_running; then
    warn "game is currently running (pids: $(game_pids | tr '\n' ' '))"
else
    ok "no game process currently running"
fi
if [[ -n "${GAME:-}" && -f "$GAME" ]]; then
    ok "game exe: $GAME"
else
    fail "GAME not configured or missing (${GAME:-unset}; run ./setup.sh)"
fi
if [[ -f "$PLUTO_CONFIG" ]]; then
    while IFS='=' read -r cfg_key cfg_val; do
        [[ "$cfg_key" =~ ^[A-Z_][A-Z0-9_]*$ ]] || continue
        [[ "$cfg_key" =~ (TOKEN|KEY|SECRET|PASS) ]] && continue
        [[ -n "${!cfg_key+x}" ]] || continue
        if [[ "${!cfg_key}" != "$cfg_val" ]]; then
            warn "warning: $cfg_key is set in your environment (${!cfg_key}) and overrides the saved value ($cfg_val)"
        fi
    done < "$PLUTO_CONFIG"
fi

# 2. Proton, vkd3d-proton, d3dcompiler_47, pluto.exe ----------------------
printf '\n%sRuntime stack%s\n' "$bold" "$off"
if pdir=$(proton_dir 2>/dev/null) && [[ -x "$pdir/files/bin/wine" ]]; then
    ptag=$(proton_version_tag "$pdir")
    ok "Proton: $pdir ($ptag)"
    if [[ -z "${PROTON:-}" ]] && stock=$(steam_proton 2>/dev/null); then
        sver=$(proton_version "$stock")
        mver=$(viewtree_made)
        if [[ -n "$mver" && "$mver" != "$sver" ]]; then
            warn "proton-viewtree ($mver) is behind Steam Proton ($sver); run ./update.sh"
        elif [[ -z "$mver" ]]; then
            warn "proton-viewtree not built (running stock Steam Proton; ./setup.sh builds the faster wineserver)"
        fi
    fi
else
    fail "Proton not found (install Proton Experimental in Steam or set PROTON)"
fi

vkd3d_dir="${PLUTO_VKD3D_DIR-$PLUTO_DATA/vkd3d-proton}"
if [[ -n "$vkd3d_dir" && -f "$vkd3d_dir/d3d12.dll" && -f "$vkd3d_dir/d3d12core.dll" ]]; then
    vtag=$(vkd3d_version_tag "$vkd3d_dir")
    ok "vkd3d-proton: $vkd3d_dir ($vtag)"
    # Verify SHA-256 when installed at the pinned commit.
    pinned_d3d12=53cafdc4809e043c80b99ca42fb283c9f3b2737b3b84418f24982ee2ebc68700
    pinned_d3d12core=01b1d650649ef4c972518ef08011e171713d66ef0413626d5a22d709da865d8c
    if [[ "$vtag" == 71cae091b06571e5 ]]; then
        if printf '%s  %s\n%s  %s\n' "$pinned_d3d12" "$vkd3d_dir/d3d12.dll" \
            "$pinned_d3d12core" "$vkd3d_dir/d3d12core.dll" | sha256sum --quiet -c - >/dev/null 2>&1; then
            ok "vkd3d-proton SHA-256 matches pinned 71cae091"
        else
            fail "vkd3d-proton SHA-256 mismatch at $vkd3d_dir (run ./update.sh --vkd3d)"
        fi
    fi
else
    warn "external vkd3d-proton not installed at $vkd3d_dir (using Proton's bundled copy)"
fi

dll="${D3DCOMPILER_47:-$PLUTO_DATA/d3dcompiler_47.dll}"
if [[ -f "$dll" ]]; then
    dver=$(dll_version "$dll" || true)
    if dll_ok "$dll"; then
        ok "d3dcompiler_47.dll: $dll (v${dver:-?})"
    else
        fail "d3dcompiler_47.dll at $dll is too old (v${dver:-unknown}; need >= 10.0)"
    fi
else
    fail "d3dcompiler_47.dll missing at $dll (run ./setup.sh or set D3DCOMPILER_47)"
fi

# The tree run.sh actually launches (the build id may point at a newer base).
exe_path="$(PLUTO_BASE_PATH_ONLY=1 "$ROOT/scripts/base.sh" "${PLUTO_BUILD:-pluto-nvidia}" 2>/dev/null | tail -1)"
base_src="${exe_path%%/target*}"
want_hash="$(cat /dev/null "${patches[@]}" "$ROOT/scripts/base-rename.sh" | sha256sum | cut -d' ' -f1)"
have_hash="$(cat "$base_src/.prepared" 2>/dev/null || true)"
if [[ -f "$exe_path" && "$have_hash" == "$want_hash" ]]; then
    ok "Pluto runtime built and matches current patch stack (${want_hash:0:12})"
elif [[ -f "$exe_path" ]]; then
    warn "Pluto runtime exists but patches changed since last build (next launch will rebuild)"
else
    warn "Pluto runtime not built yet (next launch will build it via cargo-xwin)"
fi

# 3. Caches & state directory -----------------------------------------------
printf '\n%sCaches and state%s\n' "$bold" "$off"
nv_mb=$(nv_cache_mb); nv_mb=${nv_mb:-0}
warm_mb=$(cat "$nv_cache_dir/pluto-warm.mb" 2>/dev/null || echo 0)
[[ "$warm_mb" =~ ^[0-9]+$ ]] || warm_mb=0
if (( warm_mb >= 100 && nv_mb * 2 < warm_mb )); then
    warn "NVIDIA shader cache: $nv_cache_dir (${nv_mb} MB now vs ${warm_mb} MB after last warm; will re-warm)"
elif (( nv_mb > 0 )); then
    ok "NVIDIA shader cache: $nv_cache_dir (${nv_mb} MB)"
else
    warn "NVIDIA shader cache: $nv_cache_dir (empty or not yet created)"
fi
# A single GLCache file near 4 GiB wraps the driver's 32-bit .toc and makes
# every pipeline again (play.sh: nv_cache_ready warns on .bin only).
big_bin=$(find "$nv_cache_dir/GLCache" -type f -name '*.bin' -printf '%s\n' 2>/dev/null |
    awk -v min=3758096384 '$1 >= min { printf "%.1f", $1 / 1073741824; exit }' || true)
big_toc=$(find "$nv_cache_dir/GLCache" -type f -name '*.toc' -printf '%s\n' 2>/dev/null |
    awk -v min=3758096384 '$1 >= min { printf "%.1f", $1 / 1073741824; exit }' || true)
if [[ -n "$big_bin" || -n "$big_toc" ]]; then
    warn "NVIDIA GLCache file >= 3.5 GiB (bin ${big_bin:-none} GiB, toc ${big_toc:-none} GiB): 32-bit .toc wrap can re-make every pipeline; move GLCache aside"
else
    ok "NVIDIA GLCache .bin/.toc files below 3.5 GiB"
fi

stalls_n=0
if [[ -d "$PLUTO_STATE_DIR/stalls" ]]; then
    stall_files=("$PLUTO_STATE_DIR/stalls"/stall-*.txt)
    stalls_n=${#stall_files[@]}
fi
ok "state dir: $PLUTO_STATE_DIR (stall captures: $stalls_n)"

# 4. System, GPU & diagnostics capability -----------------------------------
printf '\n%sSystem and diagnostics%s\n' "$bold" "$off"
read -r total_gb avail_gb < <(awk '/^MemTotal:/ {t = $2} /^MemAvailable:/ {a = $2}
    END {printf "%d %d\n", t / 1048576, a / 1048576}' /proc/meminfo)
min_free=$(ram_min_free_gb "$total_gb")
if (( avail_gb >= min_free )); then
    ok "RAM: ${avail_gb} / ${total_gb} GB free (warning limit ${min_free} GB)"
else
    warn "RAM: ${avail_gb} / ${total_gb} GB free (below recommended ${min_free} GB)"
fi

vram_total=$(card_mb total)
vram_used=$(card_mb used)
if [[ "$vram_total" =~ ^[1-9][0-9]*$ ]]; then
    max_used=$(vram_max_used_mb "$vram_total")
    if [[ "$vram_used" =~ ^[0-9]+$ ]] && (( vram_used > max_used )); then
        warn "VRAM: ${vram_used} / ${vram_total} MB in use (warning limit ${max_used} MB)"
    else
        ok "VRAM: ${vram_used:-0} / ${vram_total} MB in use (warning limit ${max_used} MB)"
    fi
    others=$(card_users 150)
    if [[ -n "$others" ]]; then
        warn "other GPU apps >150 MB: $(tr '\n' '; ' <<< "$others" | sed 's/; $//')"
    fi
else
    warn "nvidia-smi unavailable or returned no GPU VRAM total"
fi

# Lower-spec PCs (the gate record, Track G). Every number the launcher sets was
# measured on a 12 GB card, 32 GB of RAM and an NVMe disk; these say where a
# PC is below that and what to try first. Advice, never a failure.
if [[ "$vram_total" =~ ^[1-9][0-9]*$ ]] && (( vram_total < 10240 )); then
    warn "VRAM: ${vram_total} MB is under the 12 GB this is tuned on and nothing below it is measured; NVIDIA on Linux does not spill card memory to RAM, so a full card faults instead of slowing. Start with the smallest scene: PLUTO_UPSCALER=fsr-performance ./play.sh (960x540 inside), and close other GPU apps"
fi
swap_gb=$(awk '/^SwapTotal:/ {printf "%d", $2 / 1048576}' /proc/meminfo)
if (( total_gb + swap_gb < 40 )); then
    warn "RAM + swap: ${total_gb} + ${swap_gb} GB; the game commits 27-46 GB, so below ~40 GB together it can end or freeze the PC. More zram helps most (zram-generator: zram-size = ram, compression-algorithm = zstd)"
fi
for spot in "${GAME:+$(dirname "$GAME")}" "$PLUTO_DATA" "$nv_cache_dir"; do
    [[ -n "$spot" && -e "$spot" ]] || continue
    if [[ "$(disk_rotational "$spot")" == 1 ]]; then
        warn "hard disk under $spot: loading and the first pipelines stall far longer on a spinning disk. Run ./play.sh --warm before playing, and keep the caches on an SSD if you have one (PLUTO_DATA, PLUTO_NV_CACHE)"
    fi
done

if kernel_ok; then
    ok "kernel: $(uname -r)"
else
    warn "kernel: $(uname -r) (older than $kernel_min: PAGEMAP_SCAN / userfaultfd fixes)"
fi
if systemctl is-active -q systemd-oomd 2>/dev/null; then
    warn "systemd-oomd active: may end the whole session when swap fills (game commits 27-46 GB); earlyoom is safer"
fi

# Run.sh's 12 GB guardrails. `play.sh --doctor` runs before run.sh exports
# them, so a WARN here means "not set in this shell", not "the launch will
# lack it"; it still catches launching without run.sh or a bad override.
guards="${PLUTO_GPU_GUARDS:-1}"
if [[ "$guards" != 1 ]]; then
    ok "GPU guardrails opted out (PLUTO_GPU_GUARDS=$guards)"
else
    if [[ "${DXVK_CONFIG:-}" == *dxgi.maxDeviceMemory=10240* ]]; then
        ok "DXVK_CONFIG caps device memory at 10240 MB (below the ~11.52 GiB Xid 31 cliff)"
    else
        warn "DXVK_CONFIG here lacks dxgi.maxDeviceMemory=10240 (run.sh adds it at launch)"
    fi
    if [[ "${VKD3D_CONFIG:-}" == *no_upload_hvv* && "${VKD3D_CONFIG:-}" == *pipeline_library_app_cache* ]]; then
        ok "VKD3D_CONFIG: no_upload_hvv + pipeline_library_app_cache"
    else
        warn "VKD3D_CONFIG here lacks no_upload_hvv and/or pipeline_library_app_cache (run.sh adds both at launch)"
    fi
    if [[ "${VK_LOADER_LAYERS_DISABLE:-}" == *renderdoc* ]]; then
        ok "RenderDoc loader layer disabled"
    else
        warn "VK_LOADER_LAYERS_DISABLE here lacks *renderdoc* (run.sh sets it; a capture layer skews frame timing)"
    fi
fi

maps=$(cat /proc/sys/vm/max_map_count 2>/dev/null || echo 0)
if [[ "$maps" =~ ^[0-9]+$ ]] && (( maps >= 1048576 )); then
    ok "vm.max_map_count: $maps"
else
    warn "vm.max_map_count: $maps (recommended >= 1048576)"
fi

scope=$(cat /proc/sys/kernel/yama/ptrace_scope 2>/dev/null || echo 0)
stack_tool=""
command -v eu-stack >/dev/null && stack_tool="eu-stack"
[[ -z "$stack_tool" ]] && command -v gdb >/dev/null && stack_tool="gdb"
if [[ -z "$stack_tool" ]]; then
    warn "stall stack capture: neither eu-stack nor gdb installed"
elif [[ "$scope" =~ ^[0-9]+$ ]] && (( scope >= 2 )); then
    warn "stall stack capture: ptrace_scope=$scope blocks non-root $stack_tool"
else
    ok "stall stack capture: $stack_tool available (ptrace_scope=$scope)"
fi

if [[ -n "$(journalctl -k -n 1 --no-pager 2>/dev/null)" ]]; then
    ok "kernel journal readable (NVRM Xid / NV_ERR_NO_MEMORY detection active)"
else
    warn "kernel journal not readable (add user to systemd-journal for Xid detection)"
fi

printf '\n%sSummary:%s %d fail(s), %d warning(s)\n' "$bold" "$off" "$fails" "$warns"
(( fails == 0 ))
