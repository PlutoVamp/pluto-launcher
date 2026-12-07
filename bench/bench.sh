#!/usr/bin/env bash
# bench.sh <name> [VAR=value ...]: starts the game through play.sh (or $RUN),
# presses Enter through the menus until the world is drawn, plays 150 s in it
# and reports what it measured (report.py): the frame rate and where a
# frame's time goes, the shaders and pipelines (from the cache, made,
# missing), the shader caches' growth, the texture and submission queues,
# the most card memory and RAM taken (sampled every 3 s) and the NVIDIA
# driver's errors (a full card shows there first).
#
#   ./bench.sh base                          # play.sh as it is
#   ./bench.sh port PLUTO_PORT_CONSTANTS=1
#
# In the world, the same every run (BENCH_WALK=0 stands still):
#   20 s  looks around: four turns to the right, a screenshot after each
#         (shot-<name>-look1..4.png), then turns back; horizontal only.
#   62 s  BENCH_WALK=1 (default): circles on the move, holding W while turning
#         left/right, twice per round; no vertical looks, so the horizon stays
#         level and the camera keeps moving like gameplay. BENCH_WALK=2: the
#         old walk out and back past the store; cars parked at random block a
#         leg and the next one no longer undoes it (one run ended inside the
#         store), so runs drift.
#   Saves default to bench/saves-70pct (falls back to bench/saves-day).
#   People and passing cars are random either way: alternate the settings
#   and run each at least twice.
# Screenshots of the game's window also at BENCH_SHOTS seconds into the world
# (default "5 10 15 19": the first load, the only shots framed the same
# every run; empty: none), as shot-<name>-<s>.png.
# The window is made full screen (scripts/fullscreen.sh) unless
# BENCH_FULLSCREEN=0: shots 2560x1440 instead of ~1496x905, same fps (fs-test
# 20.7 vs 20.3-20.9 windowed, 2026-11-27). Windowed rounds before that date
# are not comparable shot for shot.
#
# The overlay (PLUTO_HUD) is off unless named among the VAR=value. Writes
# bench-<name>.log (raw), .log.txt (no colours), .log.world (the frame
# reports measured) and the shots here. Game path:
# $PLUTO_GAME, else setup.sh's.
set -u
S="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$S")"
# Per-boot game-launch index (03:5xZ Dec 1). Bumped here, not in ab.sh, so a
# direct bench.sh smoke counts too (launches outside bench.sh do not); the file
# is keyed by boot id and stale entries read as 0. ab.sh prints this number for
# each arm. BENCH_LAUNCH_INDEX_ONLY=1 is an offline test hook: bump and exit.
LAUNCH_INDEX_FILE=${BENCH_LAUNCH_INDEX_FILE:-"$S/.boot-launch-index"}
boot_launch_index_bump() {
    local id n old_id="" tmp
    id=${BENCH_BOOT_ID:-$(cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unknown)}
    mkdir -p "$(dirname "$LAUNCH_INDEX_FILE")"
    (
        flock -x 9 || return 1
        n=0
        if [[ -r "$LAUNCH_INDEX_FILE" ]]; then
            read -r old_id n < "$LAUNCH_INDEX_FILE" || true
        fi
        [[ "$old_id" == "$id" && "$n" =~ ^[0-9]+$ ]] || n=0
        tmp="$LAUNCH_INDEX_FILE.tmp.$$"
        printf '%s %s\n' "$id" "$((n + 1))" > "$tmp"
        mv -f "$tmp" "$LAUNCH_INDEX_FILE"   # readers never see a half-written line
        echo "$((n + 1))"
    ) 9>"$LAUNCH_INDEX_FILE.lock"
}
# A faulted boot is not measurable: an Xid, NV_ERR, device-removed,
# ctxBufPoolReserve, GspRmAlloc or NVKMS sysmem line (the runners' full class
# set; a standalone memory-only line counts too) poisons the driver for the
# rest of the boot (the project rules), so a launch here produces an arm that has to
# be thrown away and, worse, invites the next arm. The one exception is the
# owner's recorded clearance: when bench/FAULTS-CLEARED names this boot, only
# the journal after its cutoff is read (kernel_journal_for_preflight, the
# same bound the runners' preflight uses). Refuse before the game starts and
# exit 4, which ab.sh reads as "stop the round". BENCH_KERNEL_LOG is a test
# hook: a file to count instead of journald.
boot_faults() {
    local log=${BENCH_KERNEL_LOG:-}
    if [[ -n "$log" ]]; then
        grep -ciE 'Xid|NV_ERR|device removed|ctxBufPoolReserve|GspRmAlloc failed|NVKMS video memory' "$log" 2>/dev/null || true
    else
        # config.sh is not sourced yet here.
        # shellcheck source=../scripts/config.sh
        ( source "$ROOT/scripts/config.sh" && kernel_journal_for_preflight ) 2>/dev/null \
            | grep -ciE 'Xid|NV_ERR|device removed|ctxBufPoolReserve|GspRmAlloc failed|NVKMS video memory' || true
    fi
}
fault_guard() {
    local faults
    if [[ -e "$S/REBOOT-REQUIRED" ]]; then
        echo "bench.sh: refusing to launch: bench/REBOOT-REQUIRED is present; a clean boot or a valid recorded clearance (scripts/clear-memory-fault.py) must remove it first" >&2
        return 4
    fi
    faults=$(boot_faults)
    if [[ "${faults:-0}" != 0 ]]; then
        echo "bench.sh: refusing to launch: $faults kernel fault line(s) on this boot" >&2
        # Worded so the runners' own fault greps (device removed, Xid) do
        # not take this refusal for a fault of the game (a false sentinel,
        # round 20261206T163622Z).
        echo "bench.sh: (a driver fault class on this boot's kernel journal); a clean boot or a valid recorded clearance is needed before any scored GPU work" >&2
        return 4
    fi
    return 0
}
if [[ "${BENCH_LAUNCH_INDEX_ONLY:-0}" == 1 ]]; then
    boot_launch_index_bump
    exit 0
fi
# The offline fault-check hook below reads its own fixture after config.sh is
# sourced; it must not be preempted by the boot guard reading the same file.
[[ "${BENCH_FAULT_CHECK_ONLY:-0}" == 1 ]] || fault_guard || exit 4
# shellcheck source=../scripts/config.sh
source "$ROOT/scripts/config.sh"
load_config
# The runners' full fault class, read since a run's start: a fault during the
# arm makes it a FAULT, not a row, and blocks the next launch (F-0146). The
# pre-launch `fault_guard` above uses the same set for the boot so far.
fault_re='Xid|NV_ERR|device removed|ctxBufPoolReserve|GspRmAlloc failed|NVKMS video memory'
run_faults() {  # $1 = start epoch seconds
    local log=${BENCH_KERNEL_LOG:-}
    if [[ -n "$log" ]]; then
        grep -iE "$fault_re" "$log" 2>/dev/null || true
    else
        kernel_log_since "$1" | grep -iE "$fault_re" || true
    fi
}
fail_on_run_faults() {  # $1 start, $2 label; 0 clean, 4 fault (sentinel written)
    local text n sentinel
    text=$(run_faults "$1")
    n=$(printf '%s\n' "$text" | grep -c . || true)
    (( n > 0 )) || return 0
    sentinel="${BENCH_SENTINEL:-$S/REBOOT-REQUIRED}"
    {
        echo "HARD STOP: bench arm '$2'. A driver or kernel fault class appeared during the run."
        echo "Detected at $(date -u +%FT%TZ) after boot $(cat /proc/sys/kernel/random/boot_id 2>/dev/null)"
        printf 'Kernel line: %s\n' "$(printf '%s\n' "$text" | head -1)"
    } >> "$sentinel"
    echo "bench.sh: !! FAULT: $n driver/kernel fault line(s) during '$2'; this arm is not a row" >&2
    echo "bench.sh: !! $sentinel written; no scored GPU work until a clean boot or scripts/clear-memory-fault.py clears a memory-only fault" >&2
    return 4
}
# Offline test hook (bench/test-arm-faults.sh): count a fixture instead of the
# journal and write the sentinel under BENCH_SENTINEL; launches nothing.
if [[ "${BENCH_FAULT_CHECK_ONLY:-0}" == 1 ]]; then
    fail_on_run_faults 0 "${BENCH_FAULT_LABEL:-fault-check}" || exit 4
    echo "bench.sh: no driver/kernel fault line in ${BENCH_KERNEL_LOG:-the journal}"
    exit 0
fi
name=${1:?usage: bench.sh <name> [VAR=value ...]}; shift
# Arm presets arrive as VAR=value command-line arguments. They were only
# passed on to the game's env, so this script's own scene selection still saw
# the runner's BENCH_WALK=1 and generated a walking key file even when the arm
# asked for BENCH_WALK=0 (g2sendwb3). Export them here as well: one path, both
# consumers. bench.sh: the launch below still forwards "$@" unchanged.
for arg in "$@"; do
    [[ "$arg" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || continue
    # shellcheck disable=SC2163 # the regex above guarantees NAME=value
    export "$arg"
done
# Another game (or a run of this script) going: this one would only end it.
if game_running; then
    echo "bench.sh: a game is running already; not starting $name (./play.sh --stop ends it)" >&2
    exit 1
fi
# A run that ends with the title still alive is how a later run starts against
# a card that is already full (or refuses to start at all). Any game alive when
# this script exits is ours: stop it the sanctioned way and say so.
bench_reap() {
    local rc=$?
    if game_running; then
        echo "bench.sh: the title is still running when $name ends; stopping it (./play.sh --stop)" >&2
        "$ROOT/play.sh" --stop >/dev/null 2>&1 || true
        sleep 2
        game_running && echo "bench.sh: !! the title survived --stop; the next run will refuse" >&2
    fi
    return $rc
}
trap bench_reap EXIT
log=$S/bench-$name.log; keys=$S/keys-$name.txt; : > "$keys"
# The keys file as Windows sees it (Z: is /); both builds' names for it.
wkeys="Z:${keys//\//\\}"

# The shader caches, MB: the NVIDIA driver's (compiled pipelines), Pluto's
# translated shaders and pipeline lists, vkd3d-proton's. Growth during a run
# is work done while playing (hitches) that a warm cache would have saved.
pfx="$(proton_prefix)"
vcache=("$pfx"/pfx/drive_c/users/*/AppData/Local/pluto/cache)
caches=("driver:$nv_cache_dir/GLCache" "shaders:${vcache[0]}/shaders"
    "pipelines:${vcache[0]}/pipelines" "vkd3d:$pfx/vkd3d-cache")
cache_mb() { du -sm "$1" 2>/dev/null | cut -f1; }
declare -A cache_before
for c in "${caches[@]}"; do cache_before[${c%%:*}]=$(cache_mb "${c#*:}"); done

# A frozen picture is noted from outside the game (config.sh:
# stall_capture: stall-<name>.txt, the Windows minidump stall-<name>.dmp).
# BENCH_STALL_DUMP_S=<s>: patch 39's dump from inside the game too, after
# that many seconds with no frame begun (stall-<name>-inside.dmp; off: it
# may hang on the very locks that froze the game).
dump=$S/stall-$name-inside.dmp
rm -f "$dump" "$S/stall-$name.dmp" "$S/stall-$name.txt" "$S/flicker-$name.txt" "$S/flash-$name.txt" "$S"/shot-"$name"-*.mp4
inside=()
if (( ${BENCH_STALL_DUMP_S:-0} > 0 )); then
    inside=(PLUTO_STALL_DUMP_S="$BENCH_STALL_DUMP_S" PLUTO_STALL_DUMP_FILE="Z:${dump//\//\\}")
fi
# M0 (2026-12-05): MangoHud is a Vulkan layer on the presentation path. Every
# startup device removal on record is in a log that loaded it (19/19); none of
# the 188 logs without it faulted. Refuse it in scored/gate arms. The frametime
# CSV is optional: the gates read preparing/copy/GPU from the game's own log.
if [[ "${BENCH_FRAMETIMES:-0}" == 1 && "${BENCH_DIAG_OVERLAY:-0}" != 1 ]]; then
    echo "bench.sh: BENCH_FRAMETIMES=1 loads the MangoHud overlay, which correlates with startup device removal" >&2
    echo "bench.sh: refused in a scored arm; set BENCH_DIAG_OVERLAY=1 only for a non-scored diagnostic" >&2
    exit 2
fi
# Optional per-frame frametime CSV via MangoHud (BENCH_FRAMETIMES=1 plus the
# explicit BENCH_DIAG_OVERLAY=1). This is MangoHud's own
# mechanism, unchanged: autostart_log starts the log once the overlay has run
# for that many seconds, log_duration stops it (and closes the file, summary
# and all). Two things are different from the runs that wrote no CSV at all:
#
# 1. no_display is NOT set. MangoHud 0.8.4 checks autostart_log inside
#    update_hud_info_with_frametime, behind "if (!no_display ||
#    logger->is_active())" (overlay.cpp): with the overlay hidden the logger is
#    never active, so the check never runs and no log can ever start. That is
#    one of the two candidate causes of the empty bench/ft-* directories (the
#    other is a log that only appears at the end of a run, which the
#    BENCH_FT_SMOKE=1 switch (log_duration=60) tells apart). The overlay is
#    kept to one pixel wide and see-through instead of hidden.
# 2. log_duration is the arm plus a margin, never the arm length itself, so
#    logging cannot stop before the arm does (0.8.4 has no re-arm:
#    autostart_init latches, so a second window cannot be started by config
#    alone -- worth knowing before anyone asks for "chunked" logging).
ft_dir="$S/ft-$name"
ft_env=()
ft_secs=$(( ${BENCH_SECS:-150} + 120 ))
[[ "${BENCH_FT_SMOKE:-0}" == 1 ]] && ft_secs=${BENCH_FT_DURATION:-60}
if [[ "${BENCH_FRAMETIMES:-0}" == 1 ]] && command -v mangohud >/dev/null; then
    rm -rf "$ft_dir"
    mkdir -p "$ft_dir"
    ft_env=(MANGOHUD=1 "MANGOHUD_CONFIG=output_folder=$ft_dir,autostart_log=30,log_duration=$ft_secs,width=1,height=1,background_alpha=0,offset_x=-1000,offset_y=-1000,font_size=8")
fi
# The same save every run: the title autosaves while it runs, so without this
# each run starts later in its day (rounds cpu4/cpu5: the light fell run by
# run). BENCH_SAVES=<dir> (default bench/saves-70pct, made by
# `bench/save-snapshot.sh`; falls back to bench/saves-day) is copied over the
# title's saves before the start; the saves as they were are kept once in
# bench/saves-before/ first.
saves_from="${BENCH_SAVES:-$S/saves-70pct}"
[[ -d "$saves_from" ]] || saves_from="$S/saves-day"
echo "bench.sh: save source $saves_from" >&2
if [[ -d "$saves_from" ]]; then
    # The same bytes every run: print a fingerprint so a summary can prove it
    # instead of assuming it (the title autosaves while it plays). Hash the file
    # contents in sorted relative-path order, not `sha256sum`'s "hash  path"
    # lines: those embed the absolute path, so the same 15 files printed two
    # different values depending on where they were hashed from (2026-12-03).
    save_sig=$(find "$saves_from" -type f -print0 2>/dev/null | sort -z \
        | xargs -0 -r cat 2>/dev/null | sha256sum | cut -c1-16)
    save_files=$(find "$saves_from" -type f 2>/dev/null | wc -l)
    echo "bench.sh: save fingerprint $save_sig ($save_files files)" >&2
    put_back=0
    for saves in "$(proton_prefix)"/pfx/drive_c/users/*/AppData/Local/pluto/data/*/saves; do
        [[ -d "$saves" ]] || continue
        # Back up the live prefix BEFORE every overwrite, not just the first
        # one ever. A single saves-before/ directory meant runs 2..N silently
        # destroyed the user's progress; a timestamped copy keeps each one.
        stamp=$(date -u +%Y%m%dT%H%M%SZ)
        cp -a "$saves" "$S/saves-before-$stamp" \
            || { echo "bench.sh: !! save backup failed; refusing to overwrite $saves" >&2; exit 2; }
        rm -rf "$saves" && cp -a "$saves_from" "$saves" \
            && echo "bench.sh: saves put back from $saves_from" >&2
        put_back=$(( put_back + 1 ))
    done
    if (( put_back == 0 )); then
        echo "bench.sh: !! no title save directory found under $(proton_prefix); this run starts from whatever the prefix holds" >&2
    fi
fi
# A bench never warms shaders after its game: the next arm needs the card and
# the driver cache. play.sh checks BENCH_SECS, so it must be exported before
# the launch, not after it (a bare ./bench.sh i0082-1 exported it too late and
# a refused launch warmed for 14 minutes on 2026-12-07).
export BENCH_SECS="${BENCH_SECS:-150}"
env PLUTO_HUD=0 PLUTO_PRELOAD=0 PLUTO_INPUT_FILE="$wkeys" PLUTO_KEYS_FILE="$wkeys" \
    "${inside[@]}" "${ft_env[@]}" "$@" \
    "${RUN:-$ROOT/play.sh}" ${PLUTO_GAME:+"$PLUTO_GAME"} > "$log" 2>&1 &
runner=$!
launch_index=$(boot_launch_index_bump || echo 0)
echo "bench.sh: $name boot_launch_index=$launch_index" >&2
# Show our own name in the window title and in screenshots (display-only).
"$ROOT/scripts/pluto-title.sh" 240 >/dev/null 2>&1 &
if [[ "${BENCH_FULLSCREEN:-1}" == 1 ]]; then
    "$ROOT/scripts/fullscreen.sh" 240 >/dev/null 2>&1 &
fi
# The game's window to the front (its title is Pluto), checked: another
# window in front of it (a terminal, a notification's window) would be in
# the picture instead (round p41: 6 of 8 burst frames showed Konsole and
# flashcheck counted 12-48 % "flashes"). Fails when the game would not come
# to the front in three tries.
front_game() {
    local i t
    for i in 1 2 3; do
        timeout 3 xdotool search --name 'Pluto|Americas' windowactivate >/dev/null 2>&1
        sleep 0.3
        t=$(timeout 3 xdotool getactivewindow getwindowname 2>/dev/null)
        [[ "$t" == *Pluto* || "$t" == *Americas* ]] && return 0
    done
    return 1
}
# Whether a shot (spectacle -a: the active window) is the game's window: on
# Wayland xdotool sees only X windows, so a native one in front (Konsole, a
# browser, a chat app's pop-up) still left the game window active for it (rounds
# clean3, cpu1, cpu2: those windows were in the shots). Compared by size with
# the first shot of the game: within 8 pixels each way.
game_size=""
shot_is_game() {
    local size t; size=$(magick identify -format '%w %h' "$1" 2>/dev/null) || return 1
    if [[ -z "$game_size" ]]; then
        t=$(timeout 3 xdotool getactivewindow getwindowname 2>/dev/null)
        [[ "$t" == *Pluto* || "$t" == *Americas* ]] || return 1
        game_size=$size; return 0
    fi
    local w h gw gh; read -r w h <<<"$size"; read -r gw gh <<<"$game_size"
    (( w - gw <= 8 && gw - w <= 8 && h - gh <= 8 && gh - h <= 8 ))
}
# A shot of the game's window: up to three tries, raising it each time.
take_shot() {
    local out=$1 i
    for i in 1 2 3; do
        front_game || continue
        timeout 10 spectacle -b -n -a -o "$out" >/dev/null 2>&1
        shot_is_game "$out" && return 0
        echo "  $(basename "$out"): another window was in front, taken again" >&2
        rm -f "$out"; sleep 0.5
    done
    return 1
}
start=$(date +%s); inworld=0; seen=0; read_to=0; big=0; ours=1; walk=0; tick=0; rest=""; profiled=0; spiked=0; stream_pid=""
vram_total=$(card_mb total); [[ "$vram_total" =~ ^[1-9][0-9]*$ ]] || vram_total=0
vram_before=$(card_mb used); [[ "$vram_before" =~ ^[0-9]+$ ]] || vram_before=0
avail_before=$(awk '/^MemAvailable:/ {printf "%d", $2 / 1024}' /proc/meminfo 2>/dev/null || echo 0)
vram_peak=$vram_before; avail_low=999999; swap_peak=0
# Screenshots due: "<seconds into the world> <label>", sorted.
shots=()
for s in ${BENCH_SHOTS-5 10 15 19}; do shots+=("$s $s"); done
# And one every 10 s of the turns on the spot (labels t50..t130), for models
# without their textures anywhere in the look around; BENCH_SHOTS_EVERY=0:
# none.
if (( ${BENCH_SHOTS_EVERY:-10} > 0 )); then
    for (( s = 50; s <= ${BENCH_SECS:-150} - 20; s += ${BENCH_SHOTS_EVERY:-10} )); do shots+=("$s t$s"); done
fi
sort_shots() { (( ${#shots[@]} )) && mapfile -t shots < <(printf '%s\n' "${shots[@]}" | sort -n); }
sort_shots

# The look around and the walk, appended to the keys file at once: each
# line <key> <hold s> <after s>, the after counted from when the game reads
# it (W/A/S/D walk, J/L look left and right, I/K up and down).
walk_lines() {
    local i round end walk_until
    end=$(( ${BENCH_SECS:-150} - 20 ))
    for i in 0 1 2 3; do echo "L 1 $(( i * 8 ))"; done
    for i in 0 1 2 3; do echo "J 1 $(( 33 + i * 2 ))"; done
    # Driving from 160 s replaces the walk there; everything before it walks.
    walk_until=$end
    [[ "${BENCH_ROAD_DRIVE:-0}" == 1 ]] && walk_until=158
    if (( ${BENCH_WALK:-1} == 2 )); then
        # Porch pacing at eye level: short side-to-side steps and gentle
        # horizontal pans, with no vertical sky-staring (I/K) and no long
        # forward walk into the porch wall/railing.
        for (( round = 42; round <= walk_until; round += 48 )); do
            printf '%s\n' "D 2 $round" "L 1 $(( round + 3 ))" "J 2 $(( round + 5 ))" \
                "L 1 $(( round + 8 ))" "A 2 $(( round + 10 ))" "W 1 $(( round + 13 ))" \
                "S 1 $(( round + 15 ))" "A 2 $(( round + 17 ))" "J 1 $(( round + 20 ))" \
                "L 2 $(( round + 22 ))" "J 1 $(( round + 25 ))" "D 2 $(( round + 27 ))" \
                "L 2 $(( round + 31 ))" "J 2 $(( round + 35 ))"
        done
        return
    fi
    # Circling on the move, horizontal only: hold W while turning left/right,
    # twice per round. No vertical looks (I/K) and no long straight walk.
    # Rounds repeat to the end of the run: the last third is where the card's
    # plateau shows, and a character standing still against a wall measures
    # culling, not the game (2026-12-03: the old script stopped moving at
    # 121 s, so every 360 s arm's "late" window was a static camera).
    for (( round = 42; round <= walk_until; round += 44 )); do
        printf '%s\n' "W 14 $round" "L 3 $(( round + 1 ))" "J 3 $(( round + 6 ))" \
            "L 3 $(( round + 11 ))"
        printf '%s\n' "W 14 $(( round + 15 ))" "J 3 $(( round + 16 ))" \
            "L 3 $(( round + 21 ))" "J 3 $(( round + 26 ))"
    done
    # Tier-2 streaming stress (BENCH_CHAR_SWITCH=1): deterministic character-switch
    # chords (hold D-pad Right 2.0 s, tap RB E 0.2 s at +1.0 s) spaced >= 60 s apart.
    # A switched character can land facing a wall, or stand still; turn it round
    # and walk off for three seconds so the camera sees the world, not masonry.
    if [[ "${BENCH_CHAR_SWITCH:-0}" == 1 ]]; then
        printf '%s\n' "Right 2 75" "E 0.2 76" "J 2 78" "W 3 80"
        printf '%s\n' "Right 2 155" "E 0.2 156" "J 2 158" "L 2 160"
        # Walking after the 155 s switch only when no drive takes over at 160.
        [[ "${BENCH_ROAD_DRIVE:-0}" != 1 ]] && printf '%s\n' "W 3 160"
    fi
    # Opt-in road driving (BENCH_ROAD_DRIVE=1): from after the last character
    # switch, hold the right trigger (C on the stand-in pad, which is RT) and
    # tap the right stick (L) to the right, so the road stretch is driven
    # around the closed lane instead of walked. Walking it blocked traffic,
    # aggravated the NPCs and one run was shot at. The scripted axis is
    # binary, so a "small" steer is a 0.4 s tap. The camera sweeps left and
    # right by the same amount so it keeps moving without drifting. Off by
    # default: it changes the scene, so it must not enter a comparison with
    # runs made on foot.
    if [[ "${BENCH_ROAD_DRIVE:-0}" == 1 ]]; then
        # Hold the trigger in 55 s blocks (the parser caps a hold at 60 s) so
        # the drive lasts to the end of the run, not just the first minute.
        for (( round = 160; round <= end; round += 50 )); do
            printf 'C 55 %s\n' "$round"
        done
        for (( round = 163; round <= end; round += 4 )); do
            printf 'L 0.4 %s\n' "$round"
        done
        # Camera: level, and always moving. The old lone I tap every 12 s
        # added a little more pitch each time, so after the second character
        # switch the view ended up staring at the ceiling. Sweep horizontally
        # by the same amount left and right instead: the run keeps looking at
        # the road without drifting up.
        for (( round = 170; round <= end; round += 30 )); do
            printf 'J 0.8 %s\n' "$round"
            printf 'L 1.6 %s\n' "$(( round + 2 ))"
            printf 'J 0.8 %s\n' "$(( round + 5 ))"
        done
    fi
}

# Said on the desktop (and here) at once: a black or hung game is a run
# that measures nothing, and the screen stays black until it is stopped.
alarm() {
    echo "!! $1"
    notify-send -u critical -a "Pluto bench" "Pluto bench" "$1" >/dev/null 2>&1 || true
}
invalid=0; blacks=0; gpids=" $runner "
# A last look at the picture before the end, for the black check below.
shots+=("$(( ${BENCH_SECS:-150} - 10 )) end"); sort_shots

while sleep 1; do
    tick=$(( tick + 1 ))
    now=$(( $(date +%s) - start ))
    w=$(( inworld ? now - inworld : -1 ))
    if (( tick % 3 == 0 )); then
        # Memory: the card's use at its highest, RAM available at its
        # lowest, swap in use at its highest (MB).
        v=$(card_mb used)
        [[ "$v" =~ ^[0-9]+$ ]] && (( v > vram_peak )) && vram_peak=$v
        read -r a sw < <(awk '/^MemAvailable:/ {a = $2} /^SwapTotal:/ {t = $2} /^SwapFree:/ {f = $2}
            END {printf "%d %d\n", a / 1024, (t - f) / 1024}' /proc/meminfo)
        (( a < avail_low )) && avail_low=$a
        (( sw > swap_peak )) && swap_peak=$sw
        # Only what the log gained since the last look is read (it grows to
        # megabytes). In the world: two frame reports of more than 1,500
        # draws. A crash ends the run (the game's window can stay open,
        # frozen).
        # Whole lines only: an unfinished last line (a number cut in two)
        # waits in `rest` for the next look. The x keeps a final newline.
        size=$(stat -c %s "$log" 2>/dev/null || echo 0)
        (( size < read_to )) && read_to=0
        chunk=$(tail -c +$(( read_to + 1 )) "$log" | head -c $(( size - read_to )) | tr -d '\0'; echo x)
        chunk=$rest${chunk%x}; read_to=$size
        if [[ "$chunk" == *$'\n'* ]]; then rest=${chunk##*$'\n'}; chunk=${chunk%$'\n'*}; else rest=$chunk; chunk=""; fi
        new=$(grep -aoE "[0-9]+ draws/frame|: unhandled exception" <<< "$chunk")
        # Frozen picture (2026-11-28, ab-all2: the title ran on, audio and
        # all, with no frame for minutes): no frame report (every 5 s) for
        # 30 s in the world ends the run, INVALID.
        [[ "$new" == *"draws/frame"* ]] && last_frame=$now
        if (( inworld && ${last_frame:-0} && now - last_frame > 30 )); then
            echo "FROZEN at ${now}s: no frame report for $(( now - last_frame )) s (run INVALID)"
            alarm "bench $name: picture frozen, run stopped"
            stall_capture "$S" "$name"
            echo "  what was running: stall-$name.txt$( [[ -s $S/stall-$name.dmp ]] && echo ", minidump stall-$name.dmp")$( [[ -s $dump ]] && echo ", $(basename "$dump")")"
            invalid=1; break
        fi
        # A frame report with the card's work over 60 ms (it is 1-15 ms here):
        # a screenshot of what is on screen then, once a run (shot-<name>-gpu<w>).
        if (( inworld && ! spiked )); then
            gpu=$(grep -aoE "; [0-9.]+ on the GPU" <<< "$chunk" | awk '{if ($2 + 0 > m) m = $2 + 0} END {printf "%d", m}')
            if (( gpu > 60 )); then spiked=1; shots=("$(( now - inworld )) gpu$(( now - inworld ))" "${shots[@]}"); fi
        fi
        [[ "$new" == *"unhandled exception"* ]] && { echo "crashed at ${now}s"; break; }
        # The card hung (an Xid from the driver: 109 context switch timeout,
        # 13/31 graphics/MMU faults...): the picture is black or frozen and
        # the rest of the run measures nothing. Stopped at once, said loudly.
        # Only the game's PID tree (config.sh: game_xid), not another program's.
        for p in $(game_pid_tree "$runner"); do [[ " $gpids " == *" $p "* ]] || gpids+=" $p"; done
        # shellcheck disable=SC2086 # one word per process id
        xid=$(kernel_log_since "$start" | game_xid $gpids | head -1)
        if [[ -n "$xid" ]]; then
            echo "GPU HUNG at ${now}s: $xid (run INVALID)"
            alarm "bench $name: GPU hung ($xid), run stopped"
            invalid=1; break
        fi
        if (( inworld == 0 )); then
            big=$(( big + $(grep -oE "^[0-9]+" <<< "$new" | awk '$1 > 1500' | wc -l) ))
            if (( big >= 2 )); then inworld=$now; w=0; else echo Enter >> "$keys"; fi
        fi
        (( inworld == 0 && now > 900 )) && { echo "timeout (no world)"; break; }
        # play.sh itself ended (it refused to start, say: a game still running).
        if ! kill -0 "$runner" 2>/dev/null; then
            echo "play.sh ended at ${now}s"; tail -3 "$log"
            # Before its game was seen: a game running now is not this run's.
            (( seen )) || ours=0
            break
        fi
        if game_running; then seen=1; elif (( seen || now > 600 )); then echo "Pluto runtime exited at ${now}s"; break; fi
    fi
    (( inworld )) || continue
    if (( walk == 0 && w >= 20 )) && \
       { [[ "${BENCH_WALK:-1}" != 0 ]] || [[ -n "${BENCH_SCENARIO_KEYS:-}" ]]; }; then
        walk=1
        # HV9 G0 scenario: an explicit key script takes precedence over the
        # default look-around; without it the path below is unchanged.
        # BENCH_SCENARIO_STREAM=1 keeps copying lines appended to that script
        # into the game's key file. The input reader caps `after` at 600 s, so
        # a 1800 s stress arm must be fed in batches as it grows, not all at
        # once. Default 0: the old one-shot cat, unchanged.
        if [[ -n "${BENCH_SCENARIO_KEYS:-}" && -r "$BENCH_SCENARIO_KEYS" ]]; then
            if [[ "${BENCH_SCENARIO_STREAM:-0}" == 1 ]]; then
                (
                    at=0
                    while kill -0 "$runner" 2>/dev/null; do
                        size=$(stat -c %s "$BENCH_SCENARIO_KEYS" 2>/dev/null || echo 0)
                        if (( size < at )); then at=0; fi
                        if (( size > at )); then
                            # Advance by the bytes actually copied. Taking the
                            # offset from the size read before tail would copy
                            # again whatever was appended in between (doubled
                            # keys, or half a line copied twice).
                            n=$(tail -c +$(( at + 1 )) "$BENCH_SCENARIO_KEYS" | tee -a "$keys" | wc -c)
                            at=$(( at + n ))
                        fi
                        sleep 1
                    done
                ) &
                stream_pid=$!
            else
                cat "$BENCH_SCENARIO_KEYS" >> "$keys"
            fi
        else
            if [[ "${BENCH_FRAMES:-0}" == 1 ]]; then
                # The same route counted in frames, not seconds
                # (PLUTO_KEYS_FILE's `Nf` suffix), so a 20 fps arm and a 30 fps
                # arm walk the same distance. Without this a faster arm travels
                # further into busier ground and is charged for it: two
                # identical arms have ranged 3,362-8,558 draws.
                walk_lines | awk -v fps="${BENCH_FRAMES_FPS:-24}" 'NF==3 {printf "%s %df %df\n", $1, $2*fps, $3*fps}' >> "$keys"
            else
                walk_lines >> "$keys"
            fi
            # A shot 3 s after each turn of the look around, the camera still.
            # These are the only shots flashcheck can compare, so they must
            # happen whichever way the script was written.
            for i in 1 2 3 4; do shots+=("$(( w + (i - 1) * 8 + 3 )) look$i"); done
            sort_shots
        fi
    fi
    # A CPU profile (BENCH_PERF=1): 30 s of the game's processes from 60 s
    # into the world, user space only, for perf-summary.py. It costs a few
    # percent of the frame rate: a run of its own, not one to compare.
    if (( ${BENCH_PERF:-0} == 1 && ! profiled && w >= 60 )); then
        profiled=1
        pids=$(game_pids | tr -s ' \n' ',' | sed 's/^,//; s/,$//')
        [[ -n "$pids" ]] && perf record -q -e cycles:u -F 499 -p "$pids" -o "$S/perf-$name.data" -- sleep 30 \
            >/dev/null 2>"$S/perf-$name.err" &
    fi
    if (( ${#shots[@]} )) && (( w >= ${shots[0]%% *} )); then
        # The game's window to the front first (its title is Pluto):
        # another window in front of it would be in the picture instead.
        shot="$S/shot-$name-${shots[0]#* }.png"
        if ! take_shot "$shot"; then
            echo "  shot ${shots[0]#* }: the game would not come to the front, none taken"
        fi
        # After each look of the look around (the camera still for ~5 s):
        # two more shots ~1 s apart, compared (flashcheck.py): what jumps in
        # colour between them is a flash (trees, textures swapped for a
        # stand-in and back); marked in red in shot-<name>-lookN-flash.png.
        # BENCH_BURST=0: none.
        # BENCH_VIDEO=1 (off by default: on 2026-11-28 every clip held one picture,
        # the fullscreen game not captured; to fix): 4 s of video instead, the camera
        # still, scanned frame by frame (flickercheck.py: a block that jumps
        # in colour and comes back within 3 frames; leaves in the wind and
        # the sea change smoothly). Results in flicker-<name>.txt, the frame
        # that flashed most as shot-<name>-lookN-flashframe.png; the video
        # is kept only when something flashed.
        if [[ "${shots[0]#* }" == look* && "${BENCH_VIDEO:-0}" == 1 ]] && command -v gpu-screen-recorder >/dev/null; then
            vid="${shot%.png}.mp4"
            gpu-screen-recorder -w screen -f 60 -s 1920x1080 -q very_high -c mp4 -o "$vid" >/dev/null 2>&1 & rec=$!
            sleep 4; kill -INT "$rec" 2>/dev/null; wait "$rec" 2>/dev/null
            if [[ -s "$vid" ]]; then
                res=$(python3 -I "${PLUTO_FLICKERCHECK_PY:-$S/flickercheck.py}" "$vid" --out "${shot%.png}" 2>&1 | tail -1)
                echo "  flicker $res" | tee -a "$S/flicker-$name.txt"
                [[ "$res" == *" flashes 0 "* ]] && rm -f "$vid"
            fi
        elif [[ "${shots[0]#* }" == look* && "${BENCH_BURST:-1}" == 1 && -f "$shot" ]]; then
            burst=1
            for b in b c; do
                sleep 0.4
                if ! take_shot "${shot%.png}$b.png"; then
                    burst=0; rm -f "${shot%.png}$b.png"
                    echo "  burst ${shots[0]#* }$b: the game would not come to the front, no flashcheck"
                fi
            done
            (( burst )) && python3 -I "${PLUTO_FLASHCHECK_PY:-$S/flashcheck.py}" "$shot" "${shot%.png}b.png" "${shot%.png}c.png" \
                --out "${shot%.png}-flash.png" | sed 's/^/  flashcheck /' | tee -a "$S/flash-$name.txt"
        fi
        shots=("${shots[@]:1}")
        # Black (blackcheck.py: mean under 10, 90 % of pixels near black):
        # said at once; two in a row end the run.
        if [[ -f "$shot" ]] && ! luma=$(python3 -I "${PLUTO_BLACKCHECK_PY:-$S/blackcheck.py}" "$shot"); then
            blacks=$(( blacks + 1 ))
            alarm "bench $name: BLACK picture at ${w}s in the world (${shot##*/}, brightness ${luma%% *})"
            (( blacks >= 2 )) && { echo "BLACK twice: run INVALID"; invalid=1; break; }
        else
            blacks=0
        fi
    fi
    (( w > ${BENCH_SECS:-150} )) && break
done
if (( ours )); then
    pids=$(game_pids)
    # shellcheck disable=SC2086 # one word per process id
    [[ -n "$pids" ]] && kill -INT $pids
    sleep 5
    stop_game
fi
[[ -n "$stream_pid" ]] && kill "$stream_pid" 2>/dev/null || true
# play.sh's own end (its log copy, the driver's report): the next run would
# otherwise find it still holding the lock.
timeout 30 tail --pid="$runner" -f /dev/null
sed -E 's/\x1b\[[0-9;]*m//g' "$log" > "$log.txt"
echo "== $name: world at ${inworld}s"
# A log with no frame report measured nothing. Saying "rc 0" there lets a
# dead launch (Xid at start, a game that exited after mapping) look like a
# clean short run, which has already produced one wrong control.
if ! grep -qE '[0-9]+ fps, [0-9]+(\.[0-9]+)? ms/frame' "$log.txt"; then
    echo "!! $name is VOID: no frame report in $log.txt (the title never rendered)" >&2
    exit 2
fi
# A run whose reports cover far less than the arm asked for is not that arm: the
# window closed or the title suspended early (2026-12-03: a 360 s arm ended after 3
# reports, "window closed: suspending the title", and looked like a clean run).
reports=$(grep -c 'fps,' "$log.txt" || true)
covered=$(( ${reports:-0} * 5 ))
if (( covered < ${BENCH_SECS:-150} * 6 / 10 )); then
    echo "!! $name is SHORT: $reports frame reports (~${covered}s) for a ${BENCH_SECS:-150}s arm" >&2
    exit 5
fi
# An INVALID arm is not a measurement: the card hung or the picture was black,
# so its frame times describe the hang, not the setting. Exit non-zero so ab.sh
# records the arm as failed and nothing downstream scores it (the round of
# 2026-12-03 lost its control this way: arm 1 froze at 303 s and still produced
# a "71.1 ms late median" that was read as a control).
if (( invalid )); then
    echo "!! $name INVALID: the card hung or the picture was black (see above); not a measurement" >&2
    exit 3
fi
grep "fps," "$log.txt" | awk '/draws\/frame/ {match($0,/[0-9]+ draws\/frame/); d=substr($0,RSTART,RLENGTH)+0; if (d>1500) n++; if (n>6) print}' > "$log.world"
ft_csv=""
if [[ -d "$ft_dir" ]]; then
    # MangoHud also writes a *_summary.csv (no frame rows); always take the
    # per-frame CSV, not the newer summary file.
    ft_csv=$(find "$ft_dir" -maxdepth 1 -name '*.csv' ! -name '*_summary.csv' \
        -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -1 | cut -d' ' -f2- || true)
fi
if [[ "${BENCH_FRAMETIMES:-0}" == 1 ]]; then
    if [[ -n "$ft_csv" ]]; then
        echo "== frametimes        ${ft_csv##*/} ($(($(wc -l < "$ft_csv") - 1)) rows, MangoHud per-frame)"
    else
        echo "== frametimes        none: no CSV in $ft_dir (see the ft_env note: no_display, layer, output_folder)"
    fi
fi
python3 -I "${PLUTO_REPORT_PY:-$S/report.py}" "$log.txt" ${ft_csv:+--frametimes "$ft_csv"}
echo "== shader caches (MB before -> after)"
driver_growth=0
for c in "${caches[@]}"; do
    k=${c%%:*}; b=${cache_before[$k]:-0}; a=$(cache_mb "${c#*:}"); a=${a:-0}
    printf '  %-22s%s -> %s (%+d)\n' "$k" "$b" "$a" $(( a - b ))
    [[ "$k" == driver ]] && driver_growth=$(( a - b ))
done
if (( driver_growth > 100 )); then
    echo "  !! OUTLIER WARNING: driver shader cache grew +${driver_growth} MB during run (cold cache?)"
fi
echo "== memory"
if (( vram_total )); then
    echo "  card memory           ${vram_before} MB before -> ${vram_peak} of ${vram_total} MB at most ($(( vram_peak * 100 / vram_total )) %)"
else
    echo "  card memory           ${vram_before} MB before -> ${vram_peak} MB at most"
fi
echo "  RAM free              ${avail_before} MB before -> ${avail_low} MB at least; swap in use ${swap_peak} MB at most"
echo "  driver errors         $(kernel_log_since "$start" | grep -c 'NVRM: GPU')"
grep -m3 -iE "panic|crash|device removed|DEVICE_REMOVED" "$log.txt"
fail_on_run_faults "$start" "$name" || exit 4
if [[ -s "$S/perf-$name.data" ]]; then
    echo "== where the CPU time goes (perf, 30 s)"
    # Named from the newest build's .pdb (the one this run used, unless
    # another base was built since).
    exe=$(find "$HOME"/.cache/pluto/bases/*/target/x86_64-pc-windows-msvc/release -maxdepth 1 -name pluto.exe \
        -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -1 | cut -d' ' -f2-)
    python3 -I "$S/perf-summary.py" "$S/perf-$name.data" "$exe" --top 20
fi
