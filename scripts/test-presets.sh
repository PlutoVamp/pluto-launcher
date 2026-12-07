#!/usr/bin/env bash
# shellcheck disable=SC2016  # the inner bash -c scripts expand their own $1
# Offline tests for scripts/presets.sh and scripts/gpu-vendor.sh: no card,
# no game, no Wine. Faked sysfs trees stand in for the cards.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
pass=0 fail=0
ok() { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL: $*" >&2; }
check() { # check <name> <expected> <actual>
    if [[ "$2" == "$3" ]]; then ok; else bad "$1: expected [$2], got [$3]"; fi
}

# One preset resolution in a clean environment: prints the switches it set.
# resolve <vendor> [NAME=value ...]
resolve() {
    local vendor="$1"; shift
    env -i PATH="$PATH" "$@" bash -c '
        . "$1/scripts/presets.sh"
        pluto_apply_presets "$2" 2>/dev/null; rc=$?
        echo "rc=$rc console=${preset_console:-} r1080=${PLUTO_RENDER_1080P:-} n1440=${PLUTO_NATIVE_1440P:-} dlss=${PLUTO_DLSS:-} mode=${PLUTO_DLSS_MODE:-} fsr=${PLUTO_FSR_PATH:-}"
    ' _ "$ROOT" "$vendor"
}

# --- presets: the table in docs/reviews/2026-12-05-presets-spec.md ---
check "default" "rc=0 console=series-s r1080= n1440= dlss= mode= fsr=" "$(resolve nvidia)"
check "720-1080" "rc=0 console=series-s r1080= n1440= dlss= mode= fsr=" "$(resolve nvidia PLUTO_RES=720-1080)"
check "1080 title -> fsr-quality" "rc=0 console=series-s r1080= n1440= dlss= mode=quality fsr=1" "$(resolve nvidia PLUTO_RES=1080)"
check "1080-1440" "rc=0 console=series-x r1080=1 n1440= dlss= mode= fsr=" "$(resolve nvidia PLUTO_RES=1080-1440)"
check "1440" "rc=0 console=series-x r1080= n1440=1 dlss= mode= fsr=" "$(resolve nvidia PLUTO_RES=1440)"
check "4k title -> dlss-quality on NVIDIA" "rc=0 console=series-x r1080= n1440= dlss=1 mode=quality fsr=" "$(resolve nvidia PLUTO_RES=4k)"
check "4k title refused off NVIDIA (I-0049)" "rc=2" "$(resolve amd PLUTO_RES=4k | cut -d' ' -f1)"
for res in 1080-1440 1440 4k; do
    check "fsr-quality refused at $res (I-0049)" "rc=2" "$(resolve amd PLUTO_RES=$res PLUTO_UPSCALER=fsr-quality | cut -d' ' -f1)"
done
check "fsr-quality at 1080 runs" "rc=0 console=series-s r1080= n1440= dlss= mode=quality fsr=1" "$(resolve amd PLUTO_RES=1080 PLUTO_UPSCALER=fsr-quality)"
for crash in dlss-dlaa fsr-dlaa fsr-balanced fsr-performance fsr-ultraperformance; do
    check "$crash refused (I-0045)" "rc=2" "$(resolve nvidia PLUTO_UPSCALER="$crash" | cut -d' ' -f1)"
done
check "PLUTO_DLSS=dlaa refused (I-0045)" "rc=2" "$(resolve nvidia PLUTO_DLSS=dlaa | cut -d' ' -f1)"
check "PLUTO_DLSS=1 PLUTO_DLSS_MODE=dlaa refused" "rc=2" "$(resolve nvidia PLUTO_DLSS=1 PLUTO_DLSS_MODE=dlaa | cut -d' ' -f1)"
check "PLUTO_FSR_PATH=1 PLUTO_DLSS_MODE=balanced refused" "rc=2" "$(resolve nvidia PLUTO_FSR_PATH=1 PLUTO_DLSS_MODE=balanced | cut -d' ' -f1)"
check "PLUTO_FSR_PATH=1 at 1440 refused (I-0049)" "rc=2" "$(resolve nvidia PLUTO_RES=1440 PLUTO_FSR_PATH=1 | cut -d' ' -f1)"
check "PLUTO_DLSS=performance runs" "rc=0" "$(resolve nvidia PLUTO_DLSS=performance | cut -d' ' -f1)"
check "dlss-performance still runs" "rc=0" "$(resolve nvidia PLUTO_UPSCALER=dlss-performance | cut -d' ' -f1)"
check "4k dlss-quality" "rc=0 console=series-x r1080= n1440= dlss=1 mode=quality fsr=" "$(resolve nvidia PLUTO_RES=4k PLUTO_UPSCALER=dlss-quality)"
check "720-1080 dlss-balanced" "rc=0 console=series-s r1080= n1440= dlss=1 mode=balanced fsr=" "$(resolve nvidia PLUTO_UPSCALER=dlss-balanced)"
check "1440 title on AMD" "rc=0 console=series-x r1080= n1440=1 dlss= mode= fsr=" "$(resolve amd PLUTO_RES=1440)"

# Aliases resolve as their PLUTO_RES names.
check "alias series-s" "$(resolve nvidia PLUTO_RES=720-1080)" "$(resolve nvidia PLUTO_NVIDIA_RES=series-s)"
check "alias 1080to1440" "$(resolve nvidia PLUTO_RES=1080-1440)" "$(resolve nvidia PLUTO_NVIDIA_RES=1080to1440)"
check "alias 1440" "$(resolve nvidia PLUTO_RES=1440)" "$(resolve nvidia PLUTO_NVIDIA_RES=1440)"
check "PLUTO_RES beats the alias" "$(resolve nvidia PLUTO_RES=4k)" "$(resolve nvidia PLUTO_RES=4k PLUTO_NVIDIA_RES=1440)"

# An explicit runtime switch wins.
check "explicit FSR_PATH=0 wins" "rc=0 console=series-s r1080= n1440= dlss= mode=quality fsr=0" "$(resolve nvidia PLUTO_RES=1080 PLUTO_FSR_PATH=0)"
check "explicit DLSS_MODE wins" "rc=0 console=series-s r1080= n1440= dlss=1 mode=performance fsr=" "$(resolve nvidia PLUTO_UPSCALER=dlss-quality PLUTO_DLSS_MODE=performance)"
check "explicit RENDER_1080P=0 wins" "rc=0 console=series-x r1080=0 n1440= dlss= mode= fsr=" "$(resolve nvidia PLUTO_RES=1080-1440 PLUTO_RENDER_1080P=0)"

# The older PLUTO_DLSS=<mode> now reaches the runtime as DLSS=1 + the mode
# (the runtime turns DLSS on only for exactly "1").
check "PLUTO_DLSS=quality" "rc=0 console=series-s r1080= n1440= dlss=1 mode=quality fsr=" "$(resolve nvidia PLUTO_DLSS=quality)"
check "PLUTO_DLSS=1 untouched" "rc=0 console=series-s r1080= n1440= dlss=1 mode= fsr=" "$(resolve nvidia PLUTO_DLSS=1)"
check "PLUTO_DLSS=off untouched" "rc=0 console=series-s r1080= n1440= dlss=off mode= fsr=" "$(resolve nvidia PLUTO_DLSS=off)"

# Refusals exit 2.
check "unknown PLUTO_RES" "rc=2" "$(resolve nvidia PLUTO_RES=8k | cut -d' ' -f1)"
check "unknown alias" "rc=2" "$(resolve nvidia PLUTO_NVIDIA_RES=900p | cut -d' ' -f1)"
check "unknown upscaler" "rc=2" "$(resolve nvidia PLUTO_UPSCALER=xess-quality | cut -d' ' -f1)"
check "unknown upscaler mode" "rc=2" "$(resolve nvidia PLUTO_UPSCALER=fsr-turbo | cut -d' ' -f1)"
check "unknown PLUTO_DLSS" "rc=2" "$(resolve nvidia PLUTO_DLSS=max | cut -d' ' -f1)"
check "DLSS refused on AMD" "rc=2" "$(resolve amd PLUTO_UPSCALER=dlss-quality | cut -d' ' -f1)"
check "DLSS refused on none" "rc=2" "$(resolve none PLUTO_UPSCALER=dlss-dlaa | cut -d' ' -f1)"
msg=$(env -i PATH="$PATH" PLUTO_UPSCALER=dlss-quality bash -c '. "$1/scripts/presets.sh"; pluto_apply_presets amd' _ "$ROOT" 2>&1)
if [[ "$msg" == *"use fsr-quality"* ]]; then ok; else bad "DLSS on AMD names the FSR alternative: $msg"; fi

# --- gpu-vendor: faked sysfs ---
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
mkcard() { # mkcard <root> <n> <vendor> [vram bytes] [used bytes]
    local d="$1/card$2/device"; mkdir -p "$d" "$1/card$2-DP-$2"
    echo "$3" > "$d/vendor"
    [[ -n "${4:-}" ]] && echo "$4" > "$d/mem_info_vram_total"
    [[ -n "${5:-}" ]] && echo "$5" > "$d/mem_info_vram_used"
    return 0
}
vendor_in() { PLUTO_SYSFS_DRM="$1" bash -c '. "$2/scripts/gpu-vendor.sh"; gpu_vendor' _ "$1" "$ROOT"; }
amd_mb_in() { PLUTO_SYSFS_DRM="$1" bash -c '. "$3/scripts/gpu-vendor.sh"; amd_card_mb "$2"' _ "$1" "$2" "$ROOT"; }

# This PC's shape: a 512 MB Ryzen iGPU beside the NVIDIA card.
mkcard "$tmp/igpu+nv" 1 0x1002 536870912; mkcard "$tmp/igpu+nv" 2 0x10de
check "iGPU + NVIDIA -> nvidia" nvidia "$(vendor_in "$tmp/igpu+nv")"
mkcard "$tmp/igpu" 1 0x1002 536870912
check "iGPU alone -> none" none "$(vendor_in "$tmp/igpu")"
mkcard "$tmp/amd" 0 0x1002 17163091968 4294967296; mkcard "$tmp/amd" 1 0x1002 536870912
check "discrete AMD + iGPU -> amd" amd "$(vendor_in "$tmp/amd")"
check "AMD total MB (the 16 GB card, not the iGPU)" 16368 "$(amd_mb_in "$tmp/amd" total)"
check "AMD used MB" 4096 "$(amd_mb_in "$tmp/amd" used)"
check "AMD MB without a card" "" "$(amd_mb_in "$tmp/igpu" total)"
mkcard "$tmp/amd-sysfs" 0 0x1002 17163091968
check "a hyphen in the sysfs root is not a connector" amd "$(vendor_in "$tmp/amd-sysfs")"
mkdir -p "$tmp/empty"
check "no card -> none" none "$(vendor_in "$tmp/empty")"
mkcard "$tmp/intel" 0 0x8086
check "Intel only -> none" none "$(vendor_in "$tmp/intel")"

# amdgpu faults, as the kernel writes them (shape only, no device data).
log='kernel: amdgpu 0000:03:00.0: amdgpu: ring gfx_0.0.0 timeout, signaled seq=1, emitted seq=2
kernel: amdgpu 0000:03:00.0: amdgpu: GPU reset begin!
kernel: amdgpu 0000:03:00.0: amdgpu: [gfxhub] page fault (src_id:0 ring:24 vmid:3 pasid:32769)
kernel: amdgpu 0000:03:00.0: amdgpu: VM_L2_PROTECTION_FAULT_STATUS:0x00000000
kernel: amdgpu 0000:03:00.0: amdgpu: SMU is initialized successfully!
kernel: usb 1-2: new high-speed USB device'
n=$(bash -c '. "$1/scripts/gpu-vendor.sh"; amd_faults' _ "$ROOT" <<< "$log" | wc -l)
check "amd_faults keeps the 4 fault lines" 4 "$n"
n=$(bash -c '. "$1/scripts/gpu-vendor.sh"; amd_faults' _ "$ROOT" < /dev/null | wc -l)
check "amd_faults on a clean log" 0 "$n"

# amd_env keeps a user's own cache settings and hides NVAPI.
out=$(env -i PATH="$PATH" MESA_SHADER_CACHE_MAX_SIZE=4G PROTON_ENABLE_NVAPI=1 bash -c '. "$1/scripts/gpu-vendor.sh"; amd_env /c; echo "$MESA_SHADER_CACHE_DIR $MESA_SHADER_CACHE_MAX_SIZE $DXVK_ENABLE_NVAPI ${PROTON_ENABLE_NVAPI-unset}"' _ "$ROOT")
check "amd_env" "/c 4G 0 unset" "$out"

# disk_rotational (config.sh), with findmnt and lsblk faked.
mkdir -p "$tmp/bin"
printf '#!/bin/sh\ncase "$4" in /hdd*) echo "/dev/sdb1";; /ssd*) echo "/dev/nvme0n1p2[/@home]";; *) echo tmpfs;; esac\n' > "$tmp/bin/findmnt"
printf '#!/bin/sh\ncase "$3" in /dev/sdb1) echo "   1";; /dev/nvme0n1p2) echo "   0";; *) exit 1;; esac\n' > "$tmp/bin/lsblk"
chmod +x "$tmp/bin/findmnt" "$tmp/bin/lsblk"
rot() { PATH="$tmp/bin:$PATH" bash -c '. "$1/scripts/config.sh"; disk_rotational "$2"' _ "$ROOT" "$1"; }
check "hard disk" 1 "$(rot /hdd/games)"
check "NVMe under a btrfs subvolume" 0 "$(rot /ssd/home)"
check "tmpfs: unknown" "" "$(rot /tmp/x)"

# --- PLUTO_QUALITY tiers (presets.sh), then through the presets ---
# quality <vram_mb> <vendor> [NAME=value ...]
quality() {
    local mb="$1" vendor="$2"; shift 2
    env -i PATH="$PATH" "$@" bash -c '
        . "$1/scripts/presets.sh"
        pluto_apply_quality "$2" "$3" 2>/dev/null; rc=$?
        if (( rc == 0 )); then pluto_apply_presets "$3" 2>/dev/null || rc=$?; fi
        echo "rc=$rc tier=${preset_quality:-} res=${preset_res:-} up=${preset_upscaler:-} budget=${PLUTO_VRAM_BUDGET_MB:-} room=${PLUTO_CARD_ROOM_FOR_TARGETS_MB:-} port=${PLUTO_PORT_CONSTANTS:-}"
    ' _ "$ROOT" "$mb" "$vendor"
}
need() { env -i PATH="$PATH" bash -c '. "$1/scripts/presets.sh"; pluto_quality_need "$2"; echo "rc=$?"' _ "$ROOT" "$1" | paste -sd' '; }
check "need minimum" "4000 rc=0" "$(need minimum)"
check "need ultra" "15000 rc=0" "$(need ultra)"
check "need bogus" "rc=2" "$(need bogus)"
check "quality unset: nothing" "rc=0 tier= res=720-1080 up=title budget= room= port=" "$(quality 12227 nvidia)"
check "quality off: nothing" "rc=0 tier= res=720-1080 up=title budget= room= port=" "$(quality 12227 nvidia PLUTO_QUALITY=off)"
check "auto on 12 GB = high, adds nothing" "rc=0 tier=high res=720-1080 up=title budget= room= port=" "$(quality 12227 nvidia PLUTO_QUALITY=auto)"
check "auto on 8 GB = medium" "rc=0 tier=medium res=720-1080 up=title budget=4900 room=1024 port=0" "$(quality 8192 nvidia PLUTO_QUALITY=auto)"
check "auto on 6 GB = low" "rc=0 tier=low res=720-1080 up=dlss-balanced budget=3600 room=768 port=0" "$(quality 6144 nvidia PLUTO_QUALITY=auto)"
check "auto on 4 GB = minimum" "rc=0 tier=minimum res=720-1080 up=dlss-performance budget=2400 room=512 port=0" "$(quality 4096 nvidia PLUTO_QUALITY=auto)"
check "auto, card unknown = no tier (today's values)" "rc=0 tier= res=720-1080 up=title budget= room= port=" "$(quality 0 nvidia PLUTO_QUALITY=auto)"
check "auto on 16 GB NVIDIA = ultra, DLSS" "rc=0 tier=ultra res=1080-1440 up=dlss-quality budget=10000 room=2048 port=" "$(quality 16376 nvidia PLUTO_QUALITY=auto)"
check "ultra on AMD = the title's own (FSR crashes at 1080-1440)" "rc=0 tier=ultra res=1080-1440 up=title budget=10000 room=2048 port=" "$(quality 16368 amd PLUTO_QUALITY=ultra)"
check "minimum chosen on 12 GB (I-0039)" "rc=0 tier=minimum res=720-1080 up=dlss-performance budget=2400 room=512 port=0" "$(quality 12227 nvidia PLUTO_QUALITY=minimum)"
check "explicit budget wins over the tier" "rc=0 tier=medium res=720-1080 up=title budget=5000 room=1024 port=0" "$(quality 8192 nvidia PLUTO_QUALITY=medium PLUTO_VRAM_BUDGET_MB=5000)"
check "explicit upscaler wins over the tier" "rc=0 tier=minimum res=720-1080 up=dlss-quality budget=2400 room=512 port=0" "$(quality 4096 nvidia PLUTO_QUALITY=minimum PLUTO_UPSCALER=dlss-quality)"
check "explicit PLUTO_NVIDIA_RES wins over the tier" "rc=0 tier=medium res=1440 up=title budget=4900 room=1024 port=0" "$(quality 8192 nvidia PLUTO_QUALITY=medium PLUTO_NVIDIA_RES=1440)"
check "bad tier refused" "rc=2 tier= res= up= budget= room= port=" "$(quality 12227 nvidia PLUTO_QUALITY=epic)"
warn=$(env -i PATH="$PATH" PLUTO_QUALITY=ultra bash -c '. "$1/scripts/presets.sh"; pluto_apply_quality 8192 nvidia 2>&1 >/dev/null' _ "$ROOT")
check "tier above the card warns" 1 "$(grep -c 'meant for a card of 15 GB or more' <<< "$warn")"
unknown_warn=$(env -i PATH="$PATH" PLUTO_QUALITY=auto bash -c '. "$1/scripts/presets.sh"; pluto_apply_quality 0 nvidia 2>&1 >/dev/null' _ "$ROOT")
check "auto on an unknown card warns and applies nothing" 1 "$(grep -c "card memory unknown: today's values" <<< "$unknown_warn")"

# run.sh: a tier reaches the settings dump; unset/high on 12 GB leave it as it was.
qbin=$(mktemp -d); qgame="$qbin/x.exe"; : > "$qgame"
printf '#!/usr/bin/env bash\necho "${QMB:-12227}"\n' > "$qbin/nvidia-smi"; chmod +x "$qbin/nvidia-smi"
dump() { env PATH="$qbin:$PATH" PLUTO_SHOW_SETTINGS=1 "$@" "$ROOT/run.sh" "$qgame" 2>/dev/null | grep -vE '^PLUTO_QUALITY='; }
if [[ "$(gpu_vendor_probe=$(bash -c '. "$1/scripts/gpu-vendor.sh"; gpu_vendor' _ "$ROOT" 2>/dev/null); echo "$gpu_vendor_probe")" == nvidia ]]; then
    check "run.sh: default (auto) on 12 GB = high = today's dump" "$(dump)" "$(dump PLUTO_QUALITY=high)"
    check "run.sh: medium on 8 GB sets the budget" 1 "$(dump QMB=8192 PLUTO_QUALITY=auto | grep -cx 'PLUTO_VRAM_BUDGET_MB=4900')"
    check "run.sh: medium beats the per-card room" 1 "$(dump QMB=8192 PLUTO_QUALITY=auto | grep -cx 'PLUTO_CARD_ROOM_FOR_TARGETS_MB=1024')"
    env PATH="$qbin:$PATH" PLUTO_SHOW_SETTINGS=1 PLUTO_QUALITY=auto PLUTO_BUILD=protonida "$ROOT/run.sh" "$qgame" >/dev/null 2>&1
    check "run.sh: PLUTO_QUALITY refused on protonida" 2 "$?"
    check "run.sh: PLUTO_QUALITY=off launches protonida" 0 \
        "$(env PATH="$qbin:$PATH" PLUTO_SHOW_SETTINGS=1 PLUTO_QUALITY=off PLUTO_BUILD=protonida "$ROOT/run.sh" "$qgame" >/dev/null 2>&1; echo $?)"
    check "run.sh: PLUTO_QUALITY=off dump = unset on protonida" \
        "$(dump PLUTO_BUILD=protonida)" "$(dump PLUTO_QUALITY=off PLUTO_BUILD=protonida)"
fi
rm -rf "$qbin"

echo "test-presets: $pass passed, $fail failed"
(( fail == 0 ))
