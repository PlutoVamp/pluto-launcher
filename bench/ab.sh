#!/usr/bin/env bash
# ab.sh: optional settings measured one at a time against the default, each
# a bench.sh run through play.sh (about 4 minutes each). Alternate with base
# runs and run each at least twice: two runs of the same settings differ by
# up to ~2 fps (README.md).
#   ./ab.sh                 all of them
#   ./ab.sh base woken base only those named, in that order
# Results: bench-ab-<name>[<n>].log* and shot-ab-<name>*.png beside this script.
# Existing bench-ab-*.log files are never overwritten: numbering continues past
# the highest existing run. Set AB_TAG=<tag> to group a round under ab-<tag>-*.
#
# Phase 2 movement benches (only after the USER lifts .agent-lock): presets
# below are settings passed to bench.sh; the walk mode is read by bench.sh
# from its own environment, so put it in front of ab.sh, e.g.
#   BENCH_WALK=1 BENCH_SECS=480 PLUTO_PIPELINE_HITCH_MS=16 \
#     AB_TAG=r1 ./ab.sh base noguards base noguards
# AB_ARM_HOOK=<script> (optional): called as `<script> --arm-begin <label>`
# before each arm and `--arm-end <label>` after it, for a driver that must
# reset per-arm input/telemetry (bench/runners/g1stress.sh uses this).
# Order: noguards, pwait, texspk8, then movement arms; texcap8 stays OUT until
# texspk8 has been benched (Q37 texcap is approved but held). BENCH_WALK=2
# drifts (cars block a leg), so prefer 1 for comparable windowed rounds.
# Per-arm swappiness (optional, default OFF): the arms `swap150` and `swap10`
# below are g1a1's settings plus one kernel knob, applied when that arm begins
# and restored when the round ends. `--swappiness N` / `AB_SWAPPINESS=N` is the
# fallback for arms without their own value, so a round can alternate
# `swap150 swap10 swap150 swap10` and change only vm.swappiness between arms.
# The knob needs a one-time narrow sudoers rule, installed by the USER:
#   /etc/sudoers.d/pluto-swappiness  (0440)
#     <login> ALL=(root) NOPASSWD: /usr/bin/sysctl -w vm.swappiness=10, /usr/bin/sysctl -w vm.swappiness=150
# Never run a bench round through sudo: Wine/the title as root would take over
# the prefix and cache. ab.sh never prompts for or stores a password, and
# --dry-run prints the exact sysctl sequence without starting an arm. While a
# knob is in the round, zram/pswpin/pswpout/free -m are logged at every arm
# begin and end (AB_SWAP_STATE=1 forces that logging for any round).
set -euo pipefail
cd "$(dirname "$0")" || exit 1
ROOT="$(cd .. && pwd)"
# shellcheck source=../scripts/config.sh
source "$ROOT/scripts/config.sh"
export RUN="${RUN:-$ROOT/play.sh}"
# Fail BEFORE any game starts if a report helper was deleted from the tree.
# shellcheck source=../scripts/bench-preflight.sh
source "$ROOT/scripts/bench-preflight.sh"
bench_preflight "$ROOT" || { echo "ab.sh: preflight failed; no runs started" >&2; exit 2; }

# H1 (G-PREP): a driver memory fault poisons the card until reboot. After the
# first NV_ERR_NO_MEMORY the NVIDIA driver can keep a TSG alive and later
# allocations fail with NV_ERR_STATE_IN_USE (open-gpu-kernel-modules PR #1398),
# so every arm after the first fault is void. Stop the WHOLE round, not just the
# arm, and leave a sentinel that refuses new rounds until the user reboots.
REBOOT_SENTINEL="$ROOT/bench/REBOOT-REQUIRED"
if [[ -e "$REBOOT_SENTINEL" ]]; then
    echo "ab.sh: $REBOOT_SENTINEL exists: a previous round hit a driver memory fault" >&2
    echo "ab.sh: reboot the machine, then remove the sentinel before a new round" >&2
    exit 3
fi

# Two-tier 70%-save bench helpers (2026-12-01):
#   BENCH_TIER=cpu    -> BENCH_SAVE=70pct, BENCH_WALK=1, BENCH_SECS=90, BENCH_WARMUP_SECS=20, BENCH_FRAMETIMES=0
#   BENCH_TIER=stream -> BENCH_SAVE=70pct, BENCH_WALK=1, BENCH_CHAR_SWITCH=1, BENCH_SECS=240, BENCH_WARMUP_SECS=20, BENCH_FRAMETIMES=0
# M0: no MangoHud in a scored arm; see docs/reviews/2026-12-05-m0-overlay-free-gate.md.
case "${BENCH_TIER:-}" in
    cpu)
        export BENCH_SAVE="${BENCH_SAVE:-70pct}"
        export BENCH_WALK="${BENCH_WALK:-1}"
        export BENCH_SECS="${BENCH_SECS:-90}"
        export BENCH_WARMUP_SECS="${BENCH_WARMUP_SECS:-20}"
        export BENCH_FRAMETIMES="${BENCH_FRAMETIMES:-0}"
        ;;
    stream)
        export BENCH_SAVE="${BENCH_SAVE:-70pct}"
        export BENCH_WALK="${BENCH_WALK:-1}"
        export BENCH_CHAR_SWITCH="${BENCH_CHAR_SWITCH:-1}"
        export BENCH_SECS="${BENCH_SECS:-240}"
        export BENCH_WARMUP_SECS="${BENCH_WARMUP_SECS:-20}"
        export BENCH_FRAMETIMES="${BENCH_FRAMETIMES:-0}"
        ;;
    "") ;;
    *) echo "ab.sh: unknown BENCH_TIER=${BENCH_TIER} (expected cpu or stream)" >&2; exit 2 ;;
esac
if [[ -n "${BENCH_SAVE:-}" && -z "${BENCH_SAVES:-}" ]]; then
    save_dir="$ROOT/bench/saves-$BENCH_SAVE"
    [[ -d "$save_dir" ]] || { echo "ab.sh: BENCH_SAVE=$BENCH_SAVE missing $save_dir" >&2; exit 2; }
    export BENCH_SAVES="$save_dir"
fi

# Optional sched_ext scheduler for the whole round: `./ab.sh --sched lavd base ...`
# Opt-in only. Refuses fast (no game started) if scxctl cannot be used
# non-interactively; the previous scheduler is restored on exit.
sched=""
# AB_SWAPPINESS=N is the same as --swappiness N: the value for arms that have
# none of their own (the flag wins when both are given).
swappiness=${AB_SWAPPINESS:-}
dry_run=0
args=()
while (( $# )); do
    case "$1" in
        --sched) sched=${2:?--sched needs a scheduler name}; shift 2 ;;
        --sched=*) sched=${1#*=}; shift ;;
        --swappiness) swappiness=${2:?--swappiness needs a number 0-200}; shift 2 ;;
        --swappiness=*) swappiness=${1#*=}; shift ;;
        --dry-run) dry_run=1; shift ;;
        # HV10: system-track knobs are applied per-arm by system-arm.sh;
        # names are accepted here only so a typo fails before any game starts.
        --epp|--thp) echo "ab.sh: $1 must wrap the whole round via scripts/system-arm.sh" >&2; exit 2 ;;
        *) args+=("$1"); shift ;;
    esac
done
set -- "${args[@]}"
if [[ -n "$sched" && "$sched" != lavd ]]; then
    echo "ab.sh: unsupported scheduler '$sched' (only lavd is opt-in)" >&2
    exit 2
fi

# --swappiness: one kernel knob, applied when an arm begins and restored when
# the round ends (HV10 style: the earlier value comes back even on Ctrl-C).
# arm_swap names the arms that carry a value of their own; --swappiness N is
# the fallback for the others, so a round can alternate 150 and 10 arm by arm.
# AB_SWAPPINESS_FILE and AB_VMSTAT_FILE point the same logic at plain files for
# offline tests, like AB_KERNEL_LOG above.
SWAPPINESS_FILE=${AB_SWAPPINESS_FILE:-/proc/sys/vm/swappiness}
VMSTAT_FILE=${AB_VMSTAT_FILE:-/proc/vmstat}
declare -A arm_swap=( [swap150]=150 [swap10]=10 )
swappiness_saved=""
swappiness_current=""
SWAPPINESS_ACTIVE=0
SWAP_STATE_ACTIVE=0
SWAP_STATE_LOG=""
SWAP_ARM_IN=""
SWAP_ARM_OUT=""

valid_swappiness() { [[ "$1" =~ ^[0-9]+$ ]] && (( $1 <= 200 )); }

swappiness_apply() {
    local value=$1
    if [[ -w "$SWAPPINESS_FILE" ]]; then
        sysctl -w "vm.swappiness=$value"
    elif command -v sudo >/dev/null 2>&1; then
        # -n: never prompt, so an unattended round cannot hang at a password.
        timeout 10 sudo -n sysctl -w "vm.swappiness=$value"
    else
        return 1
    fi
}

# The only supported privilege route: the USER installs a narrow sudoers rule.
# A bench round must never run as root (Wine prefix and cache ownership).
swappiness_hint() {
    echo "ab.sh: vm.swappiness needs a one-time sudoers rule, installed by the USER (agents never write sudoers):" >&2
    echo "ab.sh:   /etc/sudoers.d/pluto-swappiness (mode 0440):" >&2
    echo "ab.sh:     $(id -un) ALL=(root) NOPASSWD: /usr/bin/sysctl -w vm.swappiness=10, /usr/bin/sysctl -w vm.swappiness=150" >&2
    echo "ab.sh: a bench round itself must not run through sudo" >&2
}

swappiness_restore() {
    [[ -n "$swappiness_current" && "$swappiness_current" != "$swappiness_saved" ]] || return 0
    local from=$swappiness_current
    if swappiness_apply "$swappiness_saved" >/dev/null 2>&1; then
        swappiness_current=$swappiness_saved
        echo "ab.sh: swappiness restored to $swappiness_saved (from $from)" >&2
    else
        echo "ab.sh: WARNING: could not restore vm.swappiness=$swappiness_saved" >&2
        echo "ab.sh: fix by hand: sudo -n sysctl -w vm.swappiness=$swappiness_saved" >&2
    fi
}

# Value for one arm: its own if arm_swap has it, else the round fallback.
swappiness_arm_value() {
    local name=$1
    if [[ -n "${arm_swap[$name]:-}" ]]; then
        printf '%s\n' "${arm_swap[$name]}"
    elif [[ -n "$swappiness" ]]; then
        printf '%s\n' "$swappiness"
    fi
}

swap_count() {   # in|out -> /proc/vmstat counter
    awk -v k="pswp$1" '$1 == k { print $2 + 0; found = 1 } END { if (!found) print 0 }' \
        "$VMSTAT_FILE" 2>/dev/null
}

# One arm boundary in the swap-state log: what zram and swap look like there.
swap_state() {   # when label
    local when=$1 label=$2 cur
    cur=$(cat "$SWAPPINESS_FILE" 2>/dev/null || echo '?')
    {
        printf '== %s %s arm=%s swappiness=%s\n' \
            "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$when" "$label" "$cur"
        printf -- '-- zramctl --raw\n'
        zramctl --raw 2>/dev/null || printf -- '(zramctl unavailable)\n'
        printf -- '-- /proc/vmstat pswpin/pswpout\n'
        grep -E '^pswp(in|out) ' "$VMSTAT_FILE" 2>/dev/null || printf -- '(vmstat unavailable)\n'
        printf -- '-- free -m\n'
        free -m 2>/dev/null || printf -- '(free unavailable)\n'
    } >> "$SWAP_STATE_LOG"
}

swappiness_arm_begin() {   # name label
    local name=$1 label=$2 target
    if (( SWAPPINESS_ACTIVE )); then
        target=$(swappiness_arm_value "$name")
        [[ -n "$target" ]] || target=$swappiness_saved
        if [[ "$target" == "$swappiness_current" ]]; then
            echo "ab.sh: arm $label: swappiness stays $target" >&2
        else
            if ! swappiness_apply "$target"; then
                echo "ab.sh: arm $label: cannot set vm.swappiness=$target" >&2
                swappiness_hint
                return 1
            fi
            echo "ab.sh: arm $label: swappiness $swappiness_current -> $target" >&2
            swappiness_current=$target
        fi
    fi
    # The boundary state is taken with this arm's knob already in place, so the
    # log shows what the arm actually starts from.
    if (( SWAP_STATE_ACTIVE )); then
        swap_state "arm-begin" "$label"
        SWAP_ARM_IN=$(swap_count in)
        SWAP_ARM_OUT=$(swap_count out)
    fi
}

swappiness_arm_end() {   # label
    local label=$1 in out
    (( SWAP_STATE_ACTIVE )) || return 0
    swap_state "arm-end" "$label"
    in=$(swap_count in)
    out=$(swap_count out)
    if [[ "$in" =~ ^[0-9]+$ && "$out" =~ ^[0-9]+$ && "$SWAP_ARM_IN" =~ ^[0-9]+$ && "$SWAP_ARM_OUT" =~ ^[0-9]+$ ]]; then
        printf '== arm-delta arm=%s pswpin=+%s pswpout=+%s\n' "$label" \
            "$(( in - SWAP_ARM_IN ))" "$(( out - SWAP_ARM_OUT ))" >> "$SWAP_STATE_LOG"
        echo "ab.sh: arm $label: swap in +$(( in - SWAP_ARM_IN )) pages, out +$(( out - SWAP_ARM_OUT )) pages; state in $SWAP_STATE_LOG" >&2
    fi
}

# Restores the knob and, because only one handler per signal can exist, the
# scheduler that scx-lavd.sh started (see --sched).
ab_round_cleanup() {
    swappiness_restore
    if [[ "${SCX_LAVD_ACTIVE:-0}" == 1 ]] && declare -F scx_lavd_end >/dev/null 2>&1; then
        scx_lavd_end
    fi
}

declare -A runs=(
    # Normal play now defaults to PLUTO_TEXTURE_MAX=1024 (17ad79f); every
    # uncapped bench arm sets =0 explicitly so A/B controls stay uncapped.
    [base]="PLUTO_TEXTURE_MAX=0"
    # I-0006: the same stack + the batched refresh walk (one journal read and one
    # `copied` lock a shadow per flush). Its own build, so `base` keeps the
    # control binary. Gate: docs/reviews/2026-12-03-refresh-walk-gate.md.
    # Both arms share one driver cache, so a cold cache cannot land on one side.
    [ctrl]="PLUTO_BUILD=pluto-nvidia PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-refresh-ab"
    [refresh]="PLUTO_BUILD=pluto-nvidia-refresh PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-refresh-ab"
    # I-0014: the same stack + the copy-back census, on. It counts, it changes no
    # copy. Gate: docs/reviews/2026-12-03-copy-back-census-gate.md.
    [census]="PLUTO_BUILD=pluto-nvidia-cbcensus PLUTO_COPY_BACK_CENSUS=1 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-refresh-ab"
    # I-0017: the stall's GPU-side counters. `moves` is the scored motion, `still`
    # keeps the camera where it is (no walk, no drive). Gate:
    # docs/reviews/2026-12-03-gpu-counter-gate.md
    # G1b (I-0020): the texture pool holds blocks the title may not need; off and
    # small are the two settings the runtime already supports.
    [pool]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1"
    # G2 screening (2026-12-04): the two levers already written and never run.
    # Send-own isolation off is a switch in the shipped base (Fluxer #4 claimed
    # -4.4..-5.4 ms/frame). `combo` bundles it with the two joining knobs so one
    # arm can clear the gate; bisect only if it wins. Gate:
    # docs/reviews/2026-12-04-g2-screening-gate.md
    [sendown0]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_SEND_OWN=0"
    # Renamed from [combo] 2026-12-05: a later [combo] silently overrode this
    # G2-screening bundle, so the screening arm never ran these switches.
    [comboscreen]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_SEND_OWN=0 PLUTO_JOIN_PARTS=32 PLUTO_JOIN_LISTS=96"
    # The bundle split: the join depths alone, without SEND_OWN=0. SEND_OWN=0
    # is a correctness hazard (a later refresh can be read by an earlier
    # submission's draws), so it must earn its place on its own.
    [joinonly]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_JOIN_PARTS=32 PLUTO_JOIN_LISTS=96"
    # I-0026: the write watch asked on a thread of its own, a round every 2 ms,
    # so the submission's own asking finds only what was written since. The
    # doc records 8-10 ms in one call for the heap's first refresh.
    [askearly2]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_ASK_EARLY=2"
    # I-0027: the 10 GB footprint, measured on two idle arms at peak card 9475 MB
    # and shared memory 13.5 -> 10.4 GB. Speed cost is counted, not guessed.
    [fit10]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=6600"
    # I-0027 follow-up: 6600 fits the card but starves the texture queue
    # (no_room 54-83 %); 7100 asks whether the budget was the culprit.
    [mid7]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7100"
    # Cycle 3 worker count: the threads that translate list calls (default 8 on a
    # 16-thread CPU, while preparing is 24 ms).
    # I-0028: leave out a state call that sets what is set already (default off
    # in the build; this arm is the only place it is on).
    [dedup]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_STATE_DEDUP=1"
    # I-0029 diagnostic: every title buffer's copy gets a card side, which skips
    # the PC-side per-range walk. Not a lever (it spends card memory).
    [cardall]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_CARD_ALL=1"
    # I-0030: how much of the copy-back's "card fetch wait" is the fence event
    # rather than the card still running the sends.
    [spin]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_RELAY_SPIN_US=1000"
    [thin12]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_THIN_THREADS=12"
    [thin16]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_THIN_THREADS=16"
    # Diagnostic only, never scored: 30 s of user-space cycles from 60 s in.
    # BENCH_PERF is read by bench.sh itself, so it must be exported before
    # ab.sh (an arm arg would only reach the game): BENCH_PERF=1 ./ab.sh perfarm
    [perfarm]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1"
    # I-0022: the refresh-path knobs, all on top of the pool setting.
    [rp0]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_REFRESH_PROBE_US=0"
    [rp1000]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_REFRESH_PROBE_US=1000"
    [lr0]="PLUTO_TEXTURE_POOL=0 PLUTO_POOL_SMALL=1 PLUTO_LIGHT_REFRESH=0"
    [moves]="BENCH_WALK=1 BENCH_ROAD_DRIVE=1"
    [still]="BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    # Patch 22 on: waits for mapping changes woken, not polled.
    [woken]="PLUTO_WOKEN_WAITS=1"
    # Textures not read while their upload is still being written (foxhound's
    # launcher sets 1; an upstream fork (0782fbea): 1 made skin oily and arms break
    # up, the texture read mid-write). Suspect for wrong colours on first load.
    [tnw0]="PLUTO_TEXTURE_NO_WAIT=0"
    # The mimalloc build (patch 12; upstream PR 11: +9 % on Windows).
    [mi]="PLUTO_BASE_FEATURES=mimalloc"
    # Title-memory windows in RAM, not card memory.
    [nobar]="PLUTO_WINDOWS_BAR_MB=0"
    # The BAR-window arm (2026-12-03): the default is vram/8 (1,528 MB on the
    # 12 GB card). 512 MB keeps the 145 ms plateau away for a whole 360 s
    # soak without lowering the 11.8 GB peak, which says the plateau is a
    # card-side stall on those windows, not texture headroom. Gate:
    # docs/reviews/2026-12-03-bar-arm2.md. Run the pair with the soak scene:
    #   BENCH_SECS=360 BENCH_WALK=1 BENCH_CHAR_SWITCH=1 BENCH_FULLSCREEN=0 \
    #     BENCH_SHOTS_EVERY=60 AB_TAG=barmem ./ab.sh bar1528 bar512 bar1528 bar512
    [bar2048]="PLUTO_WINDOWS_BAR_MB=2048"
    [bar1528]="PLUTO_WINDOWS_BAR_MB=1528"
    [bar1024]="PLUTO_WINDOWS_BAR_MB=1024"
    [bar512]="PLUTO_WINDOWS_BAR_MB=512"
    [bar0]="PLUTO_WINDOWS_BAR_MB=0"
    # Renderer port 1 off (on since 2026-11-27: walking, 25.5/26.0 fps
    # against 21.0-22.9 without).
    [noport]="PLUTO_PORT_CONSTANTS=0"
    # Room for render targets as before (3072; run.sh has 2048 since
    # 2026-11-27: textures waiting 4.3k instead of 10-13k, faces better).
    [t3072]="PLUTO_CARD_ROOM_FOR_TARGETS_MB=3072"
    # Passes run.sh leaves out (foxhound's launcher list), brought back:
    # haze = the heat-haze and in-scattering pass 731a39171b568298 (left out
    # for smeared blocks under DLSS; EARLY_DEPTH=1, which we set, fixes the
    # depth it read); noleave = also the decal heap's relocations
    # 02384a60fda6f2d0 (6-12 ms of the card a frame, which mostly waits).
    [haze]="PLUTO_LEAVE_OUT=02384a60fda6f2d0"
    [noleave]="PLUTO_LEAVE_OUT=none"
    # vkd3d-proton issue 3499: its descriptor heap (on by default) costs
    # 2-7 % on NVIDIA 620.70.
    # 2026-11-27: one run hung the card (Xid 109), but on a build with
    # patch 28 that the run itself rebuilt: unproven which.
    [nodh]="VKD3D_CONFIG=no_descriptor_heap"
    # The texture pass before the title's bakes cut to 1 ms (1500: it
    # uploads the whole heap first; upstream e4aee8f). 0 would also
    # leave the bake's own sources out.
    [bake1]="PLUTO_BAKE_TEXTURES_MS=1"
    # Patch 25: pages asked to show what they show already are not mapped
    # again.
    [same]="PLUTO_MAP_SAME=1"
    # Patch 26 off: retired objects released on the submitting thread.
    [norel]="PLUTO_RELEASE_THREAD=0"
    # Patch 28 off: no card floor, no textures into free block space.
    [off28]="PLUTO_POOL_HOLES=0 PLUTO_CARD_FREE_MB=0"
    # Only the floor (no textures into free block space).
    [floor]="PLUTO_POOL_HOLES=0"
    # Title write faults without the guards' one lock (watch.rs).
    [fu]="PLUTO_FAULT_UNLOCKED=1"
    # Settles (submit waits ~33 ms on 0.6-0.8 of frames): a fill behind a
    # title copy at its place is ordered instead of refused (every
    # crossducking/RAZDA4A-XEN preset sets it).
    [pord]="PLUTO_PLACED_ORDER=1"
    # No wait for each new piece of card memory to be resident (a Windows
    # need; run 3: 76,000 waits, 45.8 s in 11 min). upstream 0c969b0.
    [wres]="PLUTO_WAIT_RESIDENT=0"
    # Title writes stored/copied beside (zocram4cc 523f664: preparing
    # 36.2 -> 32-33 ms on AMD; kroeeee sets STORE). Check the picture.
    [beside]="PLUTO_STORE_BESIDE=1 PLUTO_COPY_BESIDE=1"
    # Fewer thin-list threads (default 8; RAZDA4A-XEN sets 4).
    [thin4]="PLUTO_THIN_THREADS=4"
    # Patches 29-38 (2026-11-28), each off unless set.
    [pfill]="PLUTO_PLACED_FILLS=1"
    [twin]="PLUTO_TWIN_EXACT=1"
    [qint]="PLUTO_QUEUE_INTERLEAVE=1"
    [scf]="PLUTO_SEND_COPIED_FIND=1"
    [pwait]="PLUTO_PIPELINE_WAIT_ONCE=1 PLUTO_PIPELINE_WAIT_BACKLOG=64"
    [probe]="PLUTO_REFRESH_PROBE_US=300"
    [uparts]="PLUTO_UNDER_PARTS=1"
    [spans0]="PLUTO_SPANS_ZERO=1"
    # run.sh's defaults since 2026-11-28 have patches 30-35, 37-38, wres and
    # beside on (29 and 36 are opt-in); [old] turns all of them off for A/B.
    # Renamed from [old] 2026-12-05: a later [old] silently overrode this.
    [oldprep]="PLUTO_PLACED_FILLS=0 PLUTO_TWIN_EXACT=0 PLUTO_QUEUE_INTERLEAVE=0 PLUTO_SEND_COPIED_FIND=0 PLUTO_PIPELINE_WAIT_ONCE=0 PLUTO_PIPELINE_WAIT_BACKLOG= PLUTO_REFRESH_PROBE_US=0 PLUTO_UNDER_PARTS=0 PLUTO_WAIT_RESIDENT=1 PLUTO_STORE_BESIDE=0 PLUTO_COPY_BESIDE=0"
    # The face whiter than the arms (user, 2026-11-28): the light stand-ins
    # a step down, judged by face crops.
    [spec15]="PLUTO_AMBIENT_SPECULAR=0.15"
    [shade115]="PLUTO_AMBIENT_SHADE=1.15,1.0"
    # All of the above on at once, with wres and beside: a screen first.
    [all]="PLUTO_PLACED_FILLS=1 PLUTO_TWIN_EXACT=1 PLUTO_QUEUE_INTERLEAVE=1 PLUTO_SEND_COPIED_FIND=1 PLUTO_PIPELINE_WAIT_ONCE=1 PLUTO_PIPELINE_WAIT_BACKLOG=64 PLUTO_REFRESH_PROBE_US=300 PLUTO_UNDER_PARTS=1 PLUTO_WAIT_RESIDENT=0 PLUTO_STORE_BESIDE=1 PLUTO_COPY_BESIDE=1"
    # Open-world shader optimization candidates (2026-11-28 audit):
    # - sslib: cache static-sampler pipelines (~51% of all PSOs) in
    #   host-pipelines.bin now that samplers::prime() fixes slot order;
    #   verify screenshots for LUT3D colour-grading smoothness!
    # - pw4: cap pipeline compiler threads to 4 so open-world bursts don't
    #   thrash the CPU/L3 cache against the frame loop.
    # - pwait50: patch 36 (first-use-sparing) + 50 ms frame wait budget
    #   (vs 500 ms default) for smoother new-area traversal.
    [sslib]="PLUTO_LIBRARY_STATIC_SAMPLERS=1"
    [pw4]="PLUTO_PIPELINE_WORKERS=4"
    [pwait50]="PLUTO_PIPELINE_WAIT_ONCE=1 PLUTO_PIPELINE_WAIT_BACKLOG=64 PLUTO_PIPELINE_WAIT_MS=50"
    # Hybrid #44/#46 ports (patches 68, 69; default off, no shader change):
    # - avx2detile: AVX2/SSE2 texture detiler with a worker pool for >= 2 MiB
    #   subresources; watch "preparing"/"textures" ms, not only fps.
    # - wordruns: AVX2 compare for unaligned shadow runs; run with
    #   PLUTO_REFRESH_CHECK=1 once to confirm identical copies.
    [avx2detile]="PLUTO_AVX2_DETILE=1"
    [wordruns]="PLUTO_WORD_RUNS_UNALIGNED=1"
    # - texspk8: the base's own cap on a frame's texture pass loop (8 ms;
    #   env only, no rebuild). Q37: since VRAM_BUDGET_MB=7500 the texture
    #   pass is most of the slow frames; trade = textures a frame or more late.
    [texspk8]="PLUTO_TEXSPK_PASS_MS=8"
    # - noguards: run.sh's 12 GB guardrails off (98956bf: DXVK
    #   maxDeviceMemory, VKD3D no_upload_hvv + pipeline_library_app_cache).
    [noguards]="PLUTO_GPU_GUARDS=0"
    # - storelater: patch 70, pipeline library stores queued off the pipeline
    #   workers and done at the next save (cap 256, deduped). Bench after
    #   noguards: pipeline_library_app_cache uses the same path.
    [storelater]="PLUTO_LIBRARY_STORE_LATER=1"
    # - watchtex: patch 71, CPU write-watch hits wake contiguous page runs in
    #   descriptor::host::remapped so textures picked by index recheck sooner;
    #   first A/B must run with PLUTO_REFRESH_CHECK=1 and a screenshot diff.
    [watchtex]="PLUTO_WATCH_TEXTURE_RECHECK=1"
    # - texrecycle: patch 72, same-shape ID3D12Resource recycled from idle pool
    #   instead of destroy+recreate; targets ~43%% of churned heap_texture bytes;
    #   live speedup UNVERIFIED -- bench against base after watchtex is settled.
    [texrecycle]="PLUTO_TEXTURE_RECYCLE=1"
    # - disp120: patch 73, adds 4K 120 Hz entry to IDXGIOutput mode list so
    #   titles that query for 120 Hz can unlock 40/120 fps-class intervals;
    #   PLUTO_DISPLAY_REFRESH still takes precedence; first A/B: neutral fps
    #   expected unless PLUTO_FRAME_INTERVAL_* is also set.
    [disp120]="PLUTO_DISPLAY_120HZ=1"
    # VRAM (2026-11-28 review): the driver takes ~1.3 GB it never counts as
    # ours in one step every run and a second in ~38 % of runs, while compute
    # pipelines are made. Judge awake0 by the count of "the system changed
    # the budget" steps (never a second one if CARD_AWAKE's compute queue is
    # the second channel), then fps; bar768 by the texture queue's no-room
    # share (title-memory windows in CPU-mapped VRAM: VRAM/8 = 1528 MB here).
    [awake0]="PLUTO_CARD_AWAKE=0"
    [bar768]="PLUTO_WINDOWS_BAR_MB=768"
    # Pinned host RAM (2026-11-28 audit): 4 MiB loose windows hold ~5 GB
    # (~2.7 GB untouched zeroed padding); smaller grid + tails cuts pinned RAM.
    [win1024]="PLUTO_WINDOW_KB=1024 PLUTO_WINDOW_TAILS=1"
    # Night GPU spike & reflection A/B (2026-11-28 a convergence):
    # - water: skip both widened water volumetric shaders (5dc3.../6f22...)
    # - water6f: skip only CS_TransmissionVolumetrics_Tiled_LocalLights (6f22...)
    # - actrays: enable CS_ScreenProbes_ActivateRays (fixes smeared glass/water)
    [water]="PLUTO_LEAVE_OUT=02384a60fda6f2d0,5dc3b25986622949,6f225b641c5b0708"
    [water6f]="PLUTO_LEAVE_OUT=02384a60fda6f2d0,6f225b641c5b0708"
    [watert]="PLUTO_WATER_TILES=0"
    [actrays]="PLUTO_ACTIVATE_RAYS=1"
    # Patches 45-48 opt-in A/B presets (zero shader re-warm):
    # - skin: skip ~600/frame RT-only CSComputeSkinning* dispatches
    # - cpuheap: pageable VirtualAlloc CPU sides for card buffer copies
    # - vramres: bound render-target reserve rearm (256 MB) + settle buffer reserve (20 s)
    # - combo: watert + skin + cpuheap + vramres + fu all together
    [skin]="PLUTO_RT_SKIN=0"
    [cpuheap]="PLUTO_CARD_CPU_HEAP=1"
    [vramres]="PLUTO_CARD_ROOM_FOR_TARGETS_REARM_MB=256 PLUTO_CARD_ROOM_FOR_BUFFERS_SETTLE_MS=20000"
    [combo]="PLUTO_WATER_TILES=0 PLUTO_RT_SKIN=0 PLUTO_CARD_CPU_HEAP=1 PLUTO_CARD_ROOM_FOR_TARGETS_REARM_MB=256 PLUTO_CARD_ROOM_FOR_BUFFERS_SETTLE_MS=20000"
    [combofu]="PLUTO_WATER_TILES=0 PLUTO_RT_SKIN=0 PLUTO_CARD_CPU_HEAP=1 PLUTO_CARD_ROOM_FOR_TARGETS_REARM_MB=256 PLUTO_CARD_ROOM_FOR_BUFFERS_SETTLE_MS=20000 PLUTO_FAULT_UNLOCKED=1"
    # CPU submit-thread & thin-list A/B presets (2026-11-28 CPU breakdown):
    # - lhelp: patch 51 — move land() (~11.7 ms/f, ~240 host list resets) off
    #   the limiting async submit thread onto pluto-late-wait.
    # - thin6: 6 thin-list translation threads (default 8; thin4 also above).
    # - sf2: allow title to record 2 frames ahead (fills ~9 ms submit idle).
    # - hot200: patch 20 — keep refresh helper threads hot 200 us.
    [lhelp]="PLUTO_LAND_HELPER=1"
    [thin6]="PLUTO_THIN_THREADS=6"
    [sf2]="PLUTO_SUBMIT_FRAMES=2"
    [hot200]="PLUTO_PASSES_HOT=200"
    # Write faults without the guards' lock (in base 9f8838b, off by default;
    # foxhound pre.5 measured 252 of 281 ms in the handler waiting for it).
    [unlock]="PLUTO_FAULT_UNLOCKED=1"
    # Patch 57: adjacent card-step reads joined into one copy (foxhound pre.5).
    [join]="PLUTO_CARD_STEPS_JOIN=4096"
    # Patch 59: full GPU compare only every 30th submission (VI-BR-PORT).
    [cmp30]="PLUTO_CARD_COMPARE_EVERY=30"
    # Patch 61: landed relay lists recycled at once (upstream Hybrid fork #21).
    [recycle]="PLUTO_RECYCLE_LANDED_EARLY=1"
    # Pieces an earlier fetch still holds as they are left out of the copy
    # back (in base 9f8838b, land.rs:66; off by default).
    [lskip]="PLUTO_LAND_SKIP=1"
    # Write-combined memory declared written is left on the card, not
    # fetched back (in base, shadow.rs:2836; off by default).
    [wcnb]="PLUTO_WC_NO_BACK=1"
    # Patch 63: large XMemAllocDefault blocks write-watched instead of
    # copied whole each frame (trustno1 PR #1038).
    [xmem]="PLUTO_WATCH_LARGE_XMEM=1"
    # vkd3d-proton: host-visible heaps in cached memory, so the copy back
    # reads RAM, not write-combined/BAR memory (NVIDIA: CPU reads from those
    # are very slow).
    [hostc]="VKD3D_CONFIG=force_host_cached"
    # Patch 64: a write fault waiting on a block another thread opens no
    # longer calls VirtualQuery in a loop (foxhound v0.8 FAULT_ASK).
    [nask]="PLUTO_FAULT_NO_ASK=1"
    # Patch 65: copies of 4 MiB or more on the wide thread pool (naixue2233).
    [wide]="PLUTO_WIDE_COPY=1"
    # The defaults before 2026-11-28 16:20 (cmp30 and xmem off).
    [old]="PLUTO_CARD_COMPARE_EVERY=0 PLUTO_WATCH_LARGE_XMEM=0"
    # A smaller texture budget, to keep the card under ~90 % (soak1: at 96 %
    # the card went 100 % busy at minute 6 and fps fell 24 -> 6).
    [vb7500]="PLUTO_VRAM_BUDGET_MB=7500"
    # The two best of new1/new2 together: cmp30 + xmem.
    [cx]="PLUTO_CARD_COMPARE_EVERY=30 PLUTO_WATCH_LARGE_XMEM=1"
    # Pre-45/46/48 defaults (keeps WATER_TILES=0 for night safety, turns off
    # RT_SKIN=0, CARD_CPU_HEAP=1, and VRAM reserve bounds for clean A/B).
    [pre45]="PLUTO_RT_SKIN=1 PLUTO_CARD_CPU_HEAP=0 PLUTO_CARD_ROOM_FOR_TARGETS_REARM_MB= PLUTO_CARD_ROOM_FOR_BUFFERS_SETTLE_MS=0"
    # Step 1 A/B matrix (a handoff, the gate record). All toggles are live in
    # the reconciled b90bb90 build; these presets only set environment.
    # Agent A wrote "VRAM_BUDGET_MB"; the real switch is PLUTO_VRAM_BUDGET_MB.
    [g1a0]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURE_MAX=0"
    [g1a1]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURES_IN_PC=0 PLUTO_TEXTURE_MAX=0"
    [g1b]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURES_IN_PC=0 PLUTO_CARD_FREE_MB=0 PLUTO_POOL_HOLES=0 PLUTO_TEXTURE_MAX=0"
    [g1c]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=6600 PLUTO_TEXTURES_IN_PC=0 PLUTO_CARD_FREE_MB=0 PLUTO_POOL_HOLES=0 PLUTO_TEXTURE_BLOCK_MB=32 PLUTO_TEXTURE_MAX=0"
    # Round 2 RAM/swap arms (17:5xZ step 5, 17:59 decision): g1a1's settings
    # plus ONE kernel knob, applied when the arm begins and restored when the
    # round ends, so swap10 - swap150 changes only vm.swappiness. One round of
    # four arms: swap150 swap10 swap150 swap10 (2 pairs, hands-off).
    [swap150]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURES_IN_PC=0 PLUTO_TEXTURE_MAX=0"
    [swap10]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURES_IN_PC=0 PLUTO_TEXTURE_MAX=0"
    # G-PREP texture cap (H2 patch `b90/NN-texture-cap.patch`). Normal play
    # now defaults to 1024 (17ad79f); every uncapped BENCH arm above sets
    # PLUTO_TEXTURE_MAX=0 explicitly, so cap2048/cap1024 are still compared
    # against an uncapped g1a1 and change ONE switch. `auto` is deliberately
    # not a preset ( needs a one-way ratchet before it is safe).
    [cap2048]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURES_IN_PC=0 PLUTO_TEXTURE_MAX=2048"
    [cap1024]="PLUTO_WINDOWS_BAR_MB=512 PLUTO_VRAM_BUDGET_MB=7500 PLUTO_TEXTURES_IN_PC=0 PLUTO_TEXTURE_MAX=1024"
    # A5/07:23Z GO: rebase A/B, alternating A-B, same save and hands-off.
    # A = current base; B = rebased base with EVERY new/opt-in switch pinned
    # OFF so the arms differ only in the tree. The water pins must also be set
    # during B's warm (see docs/reviews/2026-12-01-foxhound-v082-rebase/).
    [v082old]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=0 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    # G1b shader gate (user-signed 19:22Z): identical env to v082old except
    # the isolated build and its own shader cache. Underscore keeps the grader's
    # bounded-label matcher from folding control and treatment together.
    [v082old_g1b]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia-g1b PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=0 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old-g1b2"
    # bar768 Pair 1 (checked): v082old env + ONE switch,
    # PLUTO_WINDOWS_BAR_MB=768 (place 768 MB of title windows in ReBAR card
    # memory). Same build + cache dir, so no re-warm; control = v082old.
    # Underscore in the label on purpose: a hyphen collides with grader's
    # bounded-token matcher (`v082old` would match `v082old-bar768`).
    [v082old_bar768]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=0 PLUTO_WINDOWS_BAR_MB=768 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    [v082old_wr]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=1 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    # Step 1 (gate GO): v082old env + ONE switch,
    # PLUTO_WIDE_MERGE=1 (default OFF; host.rs merges into title memory on
    # several threads). Same cache dir so no re-warm. Control = v082old.
    [v082old_wm]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WIDE_MERGE=1 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    # Step 3 (post-G1b): env-only VRAM headroom probe; shares nvidia-v082old shader cache.
    [v082old_tex512]="PLUTO_TEXTURE_MAX=512 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=0 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    # Step 4 (post-G1b): PLUTO_ABSENT_EVENT_ONLY=1 (fixed cache.1 = epoch); default-OFF on v082old.
    [v082old_absent]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=0 PLUTO_ABSENT_EVENT_ONLY=1 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    # BitsetSlotAllocator (HostHeap::dynamic() replacement, default-OFF on v082old).
    [v082old_bitset]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_WRITTEN_RANGE=0 PLUTO_BITSET_HEAP=1 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082old"
    # The upstream SandBar fork (251f681): isolated base + isolated cache; SUBMIT_SPLIT=0 (incompatible with COMING_AT_SUBMIT).
    [sandbar]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia-sandbar PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-sandbar"
    [v082new]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia-v082 PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=0 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082new"
    [v082new_split]="PLUTO_TEXTURE_MAX=1024 PLUTO_TEXTURES_IN_PC=0 PLUTO_BUILD=pluto-nvidia-v082 PLUTO_CARD_BATCH=0 PLUTO_WATER_TILES=0 PLUTO_WATER_TILE_APPEND=0 PLUTO_WATER_LOCAL_PLAIN=0 PLUTO_WATER_ALL_WRITE=0 PLUTO_SUBMIT_SPLIT=1 PLUTO_ASK_FIRST=0 PLUTO_OFF_LINE=0 PLUTO_NV_CACHE=${HOME}/.cache/pluto-launcher/nvidia-v082new"
    # HV3 Phase 2 backends (drop-in must exist; ab.sh never falls back to
    # Proton). Compare against `base`, never mix backends inside one arm.
    [nativev]="PLUTO_BACKEND=native-vulkan PLUTO_TEXTURE_MAX=0"
    [xclb]="PLUTO_BACKEND=xcl PLUTO_TEXTURE_MAX=0"
    # HV7 replacement (08:2x): our Proton already uses ntsync in the
    # wineserver; `PROTON_NO_NTSYNC=1` is the one-switch fsync arm. [base]
    # (unset) is the ntsync arm — do not add any other variable to either.
    [fsync]="PROTON_NO_NTSYNC=1 PLUTO_TEXTURE_MAX=0"
    # Zero-rewarm G2 gates: every arm below is the shipped default plus ONE
    # env switch, same build and same shader cache, so c t t c pairs differ
    # only in that switch. [g2ctrl] is the literal default (no override).
    [g2ctrl]=""
    # Deterministic-scene counterparts: the road-drive route puts the camera
    # through traffic and NPC encounters, which made paired draw counts differ
    # by 16-36% (F-0079, aborted g2sendwb). These stand still in the level so a
    # counted-counter gate compares the same picture on both arms.
    [g2ctrlstill]="BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [sendwbstill]="PLUTO_SEND_WB=1 BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [texrecyclestill]="PLUTO_TEXTURE_RECYCLE=1 BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [win1024still]="PLUTO_WINDOW_KB=1024 PLUTO_WINDOW_TAILS=1 BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [cpuheapstill]="PLUTO_CARD_CPU_HEAP=1 BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [skinstill]="PLUTO_RT_SKIN=0 BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [hsigstill]="PLUTO_HOST_SIGNATURE_CACHE=1 BENCH_WALK=0 BENCH_ROAD_DRIVE=0 BENCH_CHAR_SWITCH=0"
    [sendwb]="PLUTO_SEND_WB=1"
    [hsig]="PLUTO_HOST_SIGNATURE_CACHE=1"
    # Opt-in 1440p DLSS SR quality-tier step (docs/reviews/2026-12-05-dlss-step.md).
    # Both arms share every setting except PLUTO_DLSS; frame generation stays off.
    [g2dlssoff]="PLUTO_DLSS=off PLUTO_FRAMEGEN=0 PLUTO_NVIDIA_RES=1440 PLUTO_BVH_BUILDER=0 PLUTO_RT_SHADOWS=0"
    [g2dlssq]="PLUTO_DLSS=quality PLUTO_FRAMEGEN=0 PLUTO_NVIDIA_RES=1440 PLUTO_BVH_BUILDER=0 PLUTO_RT_SHADOWS=0"
)
# Measured and rejected (2026-11-27), kept here only as a record:
# GUARD_REST=50000 GUARD_HOT=1000 14.0 fps; KEEP_SHOWN=0 drew the character
# black; vkd3d-proton without VK_EXT_descriptor_heap neutral;
# VKD3D_CONFIG=force_static_cbv,memory_allocator_skip_clear unsafe on NVIDIA;
# PLUTO_TEXTURE_NO_WAIT=0 1-2 fps slower, no picture change (tnw0, kept to
# rerun); patch 21 (VIPRY EXACT_FAST, lock-free view copies) no gain and made
# skin shiny and textures rough: removed. fxceless POOL_GATE (2eade68, tried as
# patch 24): card use the same (8.6 GB), room for textures in 17 of 52 checks
# instead of 48 of 56 (766 MB free inside blocks counted as used): textures
# popped in and out: removed.
order=(base t3072 woken tnw0 mi nobar noport)
(( $# )) && order=("$@")
for name in "${order[@]}"; do
    [[ -v "runs[$name]" ]] || { echo "ab.sh: no run $name (${!runs[*]})" >&2; exit 2; }
done
# Resolve the per-arm knob now that the arm order is known: every value is
# validated (and --dry-run prints the exact sequence and exits) before the
# scheduler changes or any game starts.
for name in "${order[@]}"; do
    v=$(swappiness_arm_value "$name")
    if [[ -n "$v" ]]; then
        valid_swappiness "$v" \
            || { echo "ab.sh: arm $name: vm.swappiness must be a whole number 0-200 (got '$v')" >&2; exit 2; }
        SWAPPINESS_ACTIVE=1
    fi
done
if (( dry_run )); then
    (( SWAPPINESS_ACTIVE )) \
        || { echo "ab.sh: --dry-run needs --swappiness N or a swap arm (swap150/swap10)" >&2; exit 2; }
    [[ -r "$SWAPPINESS_FILE" ]] \
        || { echo "ab.sh: cannot read $SWAPPINESS_FILE to show the restore value" >&2; exit 2; }
    d_saved=$(<"$SWAPPINESS_FILE")
    d_prefix=""
    [[ -w "$SWAPPINESS_FILE" ]] || d_prefix="sudo -n "
    echo "ab.sh: DRY-RUN: round start: ${d_prefix}sysctl -w vm.swappiness=$d_saved (privilege probe, value unchanged)"
    for name in "${order[@]}"; do
        v=$(swappiness_arm_value "$name")
        [[ -n "$v" ]] || v=$d_saved
        echo "ab.sh: DRY-RUN: arm $name: ${d_prefix}sysctl -w vm.swappiness=$v"
    done
    echo "ab.sh: DRY-RUN: on exit: ${d_prefix}sysctl -w vm.swappiness=$d_saved"
    echo "ab.sh: DRY-RUN: nothing written, no arm started"
    exit 0
fi
# Arms per boot. Since 03:5xZ Dec 1 (user + bench) there is NO preventive
# launch limit: the default is 0 = off. Set AB_MAX_ARMS_PER_BOOT=N > 0 to opt
# in for one round; the reactive Xid/NV_ERR/sysmem guard stays mandatory.
# The count is keyed by the kernel boot id, so a reboot resets it. A round
# that would cross an opted-in limit is refused before any arm. AB_BOOT_ID
# overrides the id for offline tests.
BOOT_ARMS_FILE="$ROOT/bench/.ab-arms-this-boot"
MAX_ARMS_PER_BOOT=${AB_MAX_ARMS_PER_BOOT:-0}
[[ "$MAX_ARMS_PER_BOOT" =~ ^[0-9]+$ ]] \
    || { echo "ab.sh: AB_MAX_ARMS_PER_BOOT must be a whole number (got '$MAX_ARMS_PER_BOOT')" >&2; exit 2; }
boot_id() {
    if [[ -n "${BENCH_BOOT_ID:-}" ]]; then
        echo "$BENCH_BOOT_ID"
    elif [[ -n "${AB_BOOT_ID:-}" ]]; then
        echo "$AB_BOOT_ID"
    else
        cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unknown
    fi
}
boot_arms_used() {
    local id="" n=""
    [[ -r "$BOOT_ARMS_FILE" ]] && read -r id n < "$BOOT_ARMS_FILE"
    if [[ "$id" == "$(boot_id)" && "$n" =~ ^[0-9]+$ ]]; then echo "$n"; else echo 0; fi
}
boot_arms_add() {
    echo "$(boot_id) $(( $(boot_arms_used) + 1 ))" > "$BOOT_ARMS_FILE"
}
# boot_launch_index: which bench.sh launch of this boot just ran. bench.sh
# bumps the counter for every launch through bench.sh (direct smokes included;
# bare play.sh launches are not counted); a stale entry from another boot reads
# as 0. Reported per arm so a round summary can tell a first-launch fault from
# a stale-driver crash. Shared flock matches bench.sh's atomic write.
LAUNCH_INDEX_FILE=${BENCH_LAUNCH_INDEX_FILE:-"$ROOT/bench/.boot-launch-index"}
boot_launch_index() {
    local id old_id="" n=0
    id=$(boot_id)
    mkdir -p "$(dirname "$LAUNCH_INDEX_FILE")"
    (
        flock -s 9 || true
        if [[ -r "$LAUNCH_INDEX_FILE" ]]; then
            read -r old_id n < "$LAUNCH_INDEX_FILE" || true
        fi
        [[ "$old_id" == "$id" && "$n" =~ ^[0-9]+$ ]] || n=0
        echo "$n"
    ) 9>"$LAUNCH_INDEX_FILE.lock"
}
if (( MAX_ARMS_PER_BOOT > 0 )); then
    boot_used=$(boot_arms_used)
    if (( boot_used + ${#order[@]} > MAX_ARMS_PER_BOOT )); then
        echo "ab.sh: this boot has run $boot_used arm(s); ${#order[@]} more would exceed $MAX_ARMS_PER_BOOT per boot" >&2
        echo "ab.sh: reboot first (the count resets), or run a shorter round; no runs started" >&2
        exit 3
    fi
fi
# Optional sched_ext scheduler for the whole round: `./ab.sh --sched lavd base ...`
# Opt-in only. Refuses fast (no game started) if scxctl cannot be used
# non-interactively; the previous scheduler is restored on exit.
if [[ "$sched" == lavd ]]; then
    # shellcheck source=../scripts/scx-lavd.sh
    source ../scripts/scx-lavd.sh
    scx_lavd_begin || { echo "ab.sh: --sched lavd unavailable; no runs started" >&2; exit 3; }
fi
# Apply the knob once, before the first arm. Writing the value that is already
# set doubles as the privilege probe: a missing sudoers rule stops the round
# here, before any game, never mid-round on a swap10 arm.
if (( SWAPPINESS_ACTIVE )); then
    command -v sysctl >/dev/null 2>&1 \
        || { echo "ab.sh: --swappiness needs sysctl (procps); no runs started" >&2; exit 2; }
    [[ -r "$SWAPPINESS_FILE" ]] \
        || { echo "ab.sh: cannot read $SWAPPINESS_FILE; no runs started" >&2; exit 2; }
    swappiness_saved=$(<"$SWAPPINESS_FILE")
    swappiness_current=$swappiness_saved
    if ! swappiness_apply "$swappiness_saved"; then
        echo "ab.sh: cannot write vm.swappiness; no runs started" >&2
        swappiness_hint
        exit 2
    fi
    echo "ab.sh: swappiness starts at $swappiness_saved; per-arm values restore it at round exit" >&2
    trap ab_round_cleanup EXIT
    trap 'trap - EXIT INT TERM; ab_round_cleanup; exit 130' INT TERM
fi
# Swap state at every arm boundary (zram pages are not pulled back out when
# swappiness drops, so an arm after a 150 arm can start with more swapped).
# On whenever the round has a knob; AB_SWAP_STATE=1 forces it for any round.
if (( SWAPPINESS_ACTIVE )) || [[ "${AB_SWAP_STATE:-0}" == 1 ]]; then
    SWAP_STATE_ACTIVE=1
    SWAP_STATE_LOG=${AB_SWAP_STATE_LOG:-"bench-swapstate-${AB_TAG:-round}-$(date -u +%Y%m%dT%H%M%SZ).log"}
    : > "$SWAP_STATE_LOG" || { echo "ab.sh: cannot write $SWAP_STATE_LOG" >&2; exit 2; }
    echo "ab.sh: swap state at every arm boundary -> $SWAP_STATE_LOG" >&2
fi
# Pick the next unused label (ab-[<tag>-]<name>, then ...2, ...3, ...) so
# earlier rounds' logs and screenshots are not overwritten.
next_label() {
    local base="ab-${AB_TAG:+$AB_TAG-}$1" n=1 cand
    while :; do
        (( n > 1 )) && cand="$base$n" || cand="$base"
        [[ ! -e "bench-$cand.log" ]] && { echo "$cand"; return 0; }
        n=$(( n + 1 ))
    done
}
# GPU-idle cooldown between arms. The Xid 32 analysis: all three startup
# faults landed ~7 s after the previous arm exited, while the card was still
# busy. Wait for the title and the card to settle, then rest before the next
# launch. The wait is bounded and never fatal. AB_COOLDOWN_MAX_S (120 s) and
# AB_COOLDOWN_REST_S (20 s) change only those waits, never a preset.
# Wait for the previous arm's Wine server to finish tearing down before
# checking GPU idle so Vulkan/shader-cache handles do not overlap across arms.
wait_for_wineserver_teardown() {
    local prefix ws pids pdir=""
    prefix="$(proton_prefix 2>/dev/null || true)/pfx"
    pdir="$(proton_dir 2>/dev/null || true)"
    ws="${pdir:+$pdir/files/bin/wineserver}"
    if [[ -n "$ws" && -x "$ws" ]]; then
        echo "ab.sh: cooldown: waiting for wineserver teardown ($prefix)" >&2
        WINEPREFIX="$prefix" timeout 15 "$ws" -w 2>/dev/null || true
    fi
    pids=$(game_pids || true)
    if [[ -n "$pids" ]]; then
        echo "ab.sh: cooldown: lingering game PIDs after wineserver -w: $pids" >&2
    fi
}

gpu_idle_cooldown() {
    local max_wait=${AB_COOLDOWN_MAX_S:-120} rest=${AB_COOLDOWN_REST_S:-20}
    local poll=2 need=3 samples=0 waited=0 pids apps pid comm used limit idle
    local have_smi=1
    local -a gpu_arg=()
    [[ "$max_wait" =~ ^[0-9]+$ ]] || max_wait=120
    [[ "$rest" =~ ^[0-9]+$ ]] || rest=20
    [[ -n "${PLUTO_GPU_INDEX:-}" ]] && gpu_arg=(-i "$PLUTO_GPU_INDEX")

    wait_for_wineserver_teardown

    if ! command -v nvidia-smi >/dev/null 2>&1; then
        have_smi=0
        echo "ab.sh: cooldown: WARNING: nvidia-smi not found; waiting only for the game to exit" >&2
    fi
    limit=$(vram_max_used_mb)
    echo "ab.sh: cooldown: waiting up to ${max_wait}s for game exit and card settle (use <= ${limit} MB)" >&2

    while (( waited < max_wait )); do
        pids=$(game_pids)
        apps=""
        used=""
        if (( have_smi )); then
            apps=$(timeout 5 nvidia-smi "${gpu_arg[@]}" --query-compute-apps=pid --format=csv,noheader 2>/dev/null || true)
            # That query lists client pids, not names: ignore desktop helpers
            # if they appear, but never a leftover title process.
            apps=$(while IFS= read -r pid; do
                pid=${pid//[[:space:]]/}
                [[ "$pid" =~ ^[0-9]+$ ]] || continue
                comm=""
                [[ -r "/proc/$pid/comm" ]] && read -r comm < "/proc/$pid/comm"
                case "$comm" in
                    # /proc/<pid>/comm is capped at 15 chars: the recorder
                    # appears as "gpu-screen-reco", not its full name.
                    kwin_wayland|gpu-screen-recorder|gpu-screen-reco*) continue ;;
                esac
                printf '%s\n' "$pid"
            done <<< "$apps")
            used=$(timeout 5 nvidia-smi "${gpu_arg[@]}" --query-gpu=memory.used --format=csv,noheader,nounits 2>/dev/null || true)
            [[ "$used" =~ ^[[:space:]]*([0-9]+) ]] && used=${BASH_REMATCH[1]} || used=""
        fi
        idle=1
        [[ -z "${pids:-}" ]] || idle=0
        # game_pids (scripts/config.sh) matches the Wine command line; pgrep -x
        # misses the game (Wine calls it "main") and -f without -u matches ours.
        [[ -z "$(game_pids)" ]] || idle=0
        if (( have_smi )); then
            [[ -z "$apps" ]] || idle=0
            [[ -n "$used" && "$used" -le "$limit" ]] || idle=0
        fi
        if (( idle )); then
            samples=$(( samples + 1 ))
        else
            samples=0
        fi
        (( samples >= need )) && break
        sleep "$poll"
        waited=$(( waited + poll ))
    done

    if (( samples >= need )); then
        echo "ab.sh: cooldown: idle after ${waited}s (${used:-n/a} MB used, no compute clients); resting ${rest}s" >&2
    else
        echo "ab.sh: cooldown: WARNING: not idle after ${waited}s (game: ${pids:-none}; used: ${used:-n/a} MB)" >&2
        # A title that survived its arm is not the next arm's control. Stop it
        # the sanctioned way, then refuse to launch rather than write a false
        # sentinel if it still will not die (bench.sh exit 1 would do that).
        if [[ -n "${pids:-}" ]]; then
            "$ROOT/play.sh" --stop >/dev/null 2>&1 || true
            stop_wait=0
            while [[ -n "$(game_pids)" ]] && (( stop_wait < 60 )); do
                sleep 2; stop_wait=$(( stop_wait + 2 ))
            done
            if [[ -n "$(game_pids)" ]]; then
                echo "ab.sh: cooldown: the title survived --stop; no next arm (harness failure, not a GPU fault)" >&2
                exit 2
            fi
        fi
        echo "ab.sh: cooldown: resting ${rest}s anyway" >&2
    fi
    sleep "$rest"
    echo "ab.sh: cooldown: done; launching the next arm" >&2
}
# Kernel cursor for the round guard. AB_KERNEL_LOG points at a plain-text
# kernel log for offline tests; with no override, read the real kernel ring
# from the cursor taken now, before the first arm starts.
ROUND_KERNEL_LINE=1
ROUND_KERNEL_CURSOR=""
if [[ -n "${AB_KERNEL_LOG:-}" ]]; then
    [[ -r "$AB_KERNEL_LOG" ]] || { echo "ab.sh: AB_KERNEL_LOG not readable: $AB_KERNEL_LOG" >&2; exit 2; }
    ROUND_KERNEL_LINE=$(( $(wc -l < "$AB_KERNEL_LOG") + 1 ))
elif command -v journalctl >/dev/null 2>&1; then
    ROUND_KERNEL_CURSOR=$(journalctl -k -n 0 --show-cursor --no-pager -q 2>/dev/null \
        | sed -n 's/^-- cursor: //p')
    [[ -n "$ROUND_KERNEL_CURSOR" ]] || \
        echo "ab.sh: round guard: no journal cursor; kernel faults will not be detected" >&2
else
    echo "ab.sh: round guard: journalctl unavailable; kernel faults will not be detected" >&2
fi

# Every console log written by THIS round, warm-up included. A device removal
# can appear in the game log without a kernel Xid (F-0075), so both channels
# must be checked.
ROUND_LABELS=()
# The first fatal line since the round cursor, if any. Matches the kernel
# strings that precede a device removal, plus any Xid.
round_fatal_line() {
    local lines="" l
    if [[ -n "${AB_KERNEL_LOG:-}" ]]; then
        lines=$(tail -n "+$ROUND_KERNEL_LINE" "$AB_KERNEL_LOG" 2>/dev/null || true)
    elif [[ -n "$ROUND_KERNEL_CURSOR" ]]; then
        lines=$(journalctl -k --cursor "$ROUND_KERNEL_CURSOR" --no-pager -q -o short-iso 2>/dev/null || true)
    fi
    # Round 2 (2026-11-30): five NVKMS "fall back to sysmem" lines in arm 3
    # came 20 min before arm 4's startup Xid 32, so they count as fatal too.
    # Anchor to the kernel form: a bare "Xid" matched the arm name xid32-diag
    # and wrote a false sentinel (F-0076).
    grep -E -m1 'NV_ERR_NO_MEMORY|ctxBufPoolReserve|NV_ERR_STATE_IN_USE|GspRmAlloc failed|NVRM: Xid|Failed to allocate NVKMS video memory' <<< "$lines" || true
    for l in "${ROUND_LABELS[@]}"; do
        grep -iE -m1 'host GPU device removed|device removed: 0x887A0005|host GPU failure' \
            "bench-ab-$l-console.log" 2>/dev/null || true
    done
}


round_stop() {
    local reason=$1
    {
        echo "REBOOT REQUIRED: ab.sh round aborted after a driver fault or an unusable arm."
        echo "Detected at $(date -u +%Y-%m-%dT%H:%M:%SZ) after label: ${label:-none}"
        printf 'Reason: %s\n' "$reason"
    } > "$REBOOT_SENTINEL"
    echo "ab.sh: REBOOT REQUIRED — $reason" >&2
    echo "ab.sh: sentinel written to $REBOOT_SENTINEL; remove only after a clean reboot" >&2
    if command -v alarm >/dev/null 2>&1; then
        alarm 3 2>/dev/null || true
    fi
    exit 3
}

round_guard_check() {
    local fatal
    fatal=$(round_fatal_line)
    [[ -n "$fatal" ]] || return 0
    round_stop "$fatal"
}

# bench.sh exit codes 1-5 all mean "this arm is not a measurement": a game was
# already running (:102), VOID no frame report (:559), SHORT (:568), INVALID
# (:577), or fault_guard refused the launch (:94). A warm arm has the same
# codes. Stop the WHOLE round instead of letting later arms score against a
# dead first arm (the gap that cost F-0075 and F-0078 their sentinels).
round_arm_status() {
    local rc=$1 where=$2
    case "$rc" in
        1|2|3|4|5) round_stop "bench.sh exit $rc for $where (not a measurement)" ;;
    esac
}

# AB_ARM_HOOK may name this process so a per-arm driver can stop its own
# helpers if this round is interrupted (g1stress.sh does).
AB_PID=$$
export AB_PID
bench_bin="${BENCH_SH:-./bench.sh}"
# A round's first arm is not a control: on 2026-12-03 arm 1 ran 251.7 ms with
# 204 ms on the GPU while arms 2-4 ran 36.8-49.6 ms, and the BAR round's arm 1
# froze at 303 s. AB_WARMUP_SECS=60 spends one short throwaway arm so the
# measured arms start warm; 0 (default) keeps the old behaviour.
if (( ${AB_WARMUP_SECS:-0} > 0 )); then
    echo "ab.sh: warm-up arm, ${AB_WARMUP_SECS}s (not measured)" >&2
    warm_label="${AB_TAG:-warm}-warm"
    warm_args=()
    if [[ -n "${1:-}" ]]; then
        # A cold cache must be warmed with the FIRST arm's preset, not the
        # default: a 1440p/DLSS round cannot be warmed by a 720p/off arm.
        # shellcheck disable=SC2086,SC2206 # the settings are words on purpose
        warm_args=( ${runs[$1]} )
    fi
    gpu_idle_cooldown 2>/dev/null || true
    # Do not let set -e/pipefail skip the round guard when the warm-up dies.
    set +e
    BENCH_SECS="$AB_WARMUP_SECS" "$bench_bin" "$warm_label" "${warm_args[@]}" 2>&1 \
        | tee "bench-ab-$warm_label-console.log" | tail -3
    warm_rc=${PIPESTATUS[0]}
    set -e
    ROUND_LABELS+=("$warm_label")
    round_arm_status "$warm_rc" "warm $warm_label"
    round_guard_check
    gpu_idle_cooldown 2>/dev/null || true
fi
arm_no=0
for name in "${order[@]}"; do
    if (( arm_no > 0 )); then
        gpu_idle_cooldown
    fi
    arm_no=$(( arm_no + 1 ))
    label=$(next_label "$name")
    ROUND_LABELS+=("$label")
    # Per-arm knob and the arm's starting swap/zram state, before the hook so
    # the telemetry it resets sees the same moment.
    swappiness_arm_begin "$name" "$label" || exit 2
    if [[ -n "${AB_ARM_HOOK:-}" ]]; then
        # The begin hook sets this arm's input and telemetry: without it the
        # arm would run with no input, so stop the round instead of measuring.
        if ! "$AB_ARM_HOOK" --arm-begin "$label"; then
            echo "ab.sh: AB_ARM_HOOK --arm-begin failed for $label; not launching the arm" >&2
            exit 2
        fi
    fi
    boot_arms_add
    set +e
    # shellcheck disable=SC2086 # the settings are words on purpose
    "$bench_bin" "$label" ${runs[$name]} 2>&1 \
        | tee "bench-ab-$label-console.log" | tail -12
    arm_rc=${PIPESTATUS[0]}
    set -e
    round_arm_status "$arm_rc" "$label"
    echo "ab.sh: arm $label boot_launch_index=$(boot_launch_index)" >&2
    swappiness_arm_end "$label"
    # End hook runs before the guard, so a faulted arm still scores its data.
    if [[ -n "${AB_ARM_HOOK:-}" ]]; then
        "$AB_ARM_HOOK" --arm-end "$label" \
            || echo "ab.sh: AB_ARM_HOOK --arm-end failed for $label (results still kept)" >&2
    fi
    # H1: stop the whole round here; later arms would be void after a fault.
    round_guard_check
    experiments_jsonl="${AB_EXPERIMENTS_JSONL:-$PWD/experiments.jsonl}"
    if [[ -s "bench-$label.log.txt" && -f "$PWD/report.py" ]]; then
        ft_arg=()
        for ft_csv in "ft-$label"/pluto_*.csv; do
            if [[ -s "$ft_csv" ]]; then
                ft_arg=(--frametimes "$ft_csv" --warmup "${BENCH_WARMUP_SECS:-120}")
                break
            fi
        done
        python3 -I "$PWD/report.py" "bench-$label.log.txt" \
            ${ft_arg[@]+"${ft_arg[@]}"} \
            --console-log "bench-ab-$label-console.log" \
            --label "$label" \
            --jsonl "$experiments_jsonl" \
            --metrics || echo "ab.sh: report.py --jsonl failed for $label (results still kept)" >&2
    fi
done
echo "ab.sh: ROUND COMPLETE (${#order[@]} arm(s), experiments -> ${AB_EXPERIMENTS_JSONL:-$PWD/experiments.jsonl})" >&2
