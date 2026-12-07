#!/usr/bin/env bash
# play.sh: Pluto Launcher's start script: starts the game.
#
#   ./play.sh                      the game ./setup.sh was told about
#   ./play.sh <exe> [options]
#   ./play.sh --stop               stops a game left running (only Pluto
#                                  Launcher's own Wine processes)
#   ./play.sh --warm               makes the pipelines the game starts with;
#                                  --warm all makes every one (the long pass)
#                                  created, so new places don't stutter
#                                  (after a session; goes on where it stopped)
#   ./play.sh --hud [<exe> ...]    the game with a small performance overlay
#                                  (PLUTO_HUD=1 in the config: always)
#   ./play.sh --doctor             read-only runtime and cache health check
#   ./play.sh --report             a shareable file: this PC, the settings, the last
#                                  session and driver faults (names and paths taken out)
#   ./play.sh --steam-shortcut [--remove|--dry-run|--user <id>]
#                                  adds Pluto Launcher to Steam as a non-Steam
#                                  game (Big Picture / Deck game mode); Steam
#                                  must be closed; backs up shortcuts.vdf
#
# Run ./setup.sh once first; it saves where everything is. Nothing below
# needs changing to play: it is the tested settings, each with why, for
# anyone who wants to experiment. Any of them can be set for one run, e.g.
#   PLUTO_BUILD=protonida ./play.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# Where the game, Proton, vkd3d-proton and the DLL are (setup.sh's config).
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"
load_config

# The build is pluto-nvidia: readmet3xt-lab/foxhound 9f8838b with our
# patches 01-41 (scripts/bases/pluto-nvidia, built by scripts/base.sh) and
# the settings in run.sh, the Series S profile. About 18-20 fps on the
# fullscreen porch bench here (RTX, 12 GB; earlier windowed parking-lot round
# 25-26 fps), held back by the CPU; see README.md for how that is
# measured. Worth knowing:
#   PLUTO_BUILD=protonida  deynesdev/Protonida instead (./play.sh --warm
#     with it first: its shaders are prebaked, not made while playing).
#   PLUTO_NVIDIA_RES=1080to1440 or 1440  the Series X profile (~6.5 fps).
#   PLUTO_PORT_CONSTANTS=0  renderer port 1 off (on: +4 fps).
#   PLUTO_WOKEN_WAITS=1  patch 22 on (no gain measured).
#   PLUTO_WINDOWS_BAR_MB=0  title-memory windows in RAM, not card memory.
#   PLUTO_TEXTURE_MAX=0  opt out of the 1024 px texture size cap on the
#     pluto-nvidia build (the cap held in the long soak and manual runs;
#     2048 is another explicit size). Bench control arms set =0 explicitly.
#   PLUTO_BASE_FEATURES=mimalloc  a build allocating with mimalloc.
# If the card hangs (an Xid 109, which play.sh reports): PLUTO_WATER_TILES=0
# skips the two widened water volumetric tile shaders without re-warming.

# ./play.sh --stop: only Pluto Launcher's own Wine programs (stop_game).
if [[ "${1:-}" == --stop ]]; then
    if game_running; then stop_game; echo "play.sh: stopped."; else echo "play.sh: no game is running."; fi
    exit 0
fi
if [[ "${1:-}" == --report ]]; then
    exec "$ROOT/scripts/report.sh"
fi
if [[ "${1:-}" == --steam-shortcut ]]; then
    shift
    exec python3 -I "$ROOT/scripts/steam_shortcut.py" "$@"
fi
if [[ "${1:-}" == --doctor ]]; then
    exec "$ROOT/scripts/doctor.sh"
fi

# The window first: a bare ./play.sh opens the launcher, which starts the game
# itself with PLUTO_GUI set (so this hook is not taken twice). Not with options
# (--warm, --hud, --stop, --doctor), not inside a bench (BENCH_SECS is set, and a
# window would take the focus the key script needs), and not without a display.
if [[ $# -eq 0 && -z "${PLUTO_GUI:-}" && -z "${BENCH_SECS:-}" ]] \
    && [[ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]]; then
    PLUTO_GUI=1 exec "$ROOT/scripts/pluto-gui.sh" --play
fi

warm=0
warm_all=0
if [[ "${1:-}" == --warm ]]; then
    warm=1; shift
    if [[ "${1:-}" == all ]]; then warm_all=1; shift; fi
fi
if [[ "${1:-}" == --hud ]]; then PLUTO_HUD=1; shift; fi

# A small overlay in the upper left corner: MangoHud, a Vulkan layer the
# frames pass through on their way out of vkd3d-proton. Frame rate and frame
# time, CPU and GPU load, card memory and RAM. Off unless ./play.sh --hud or
# PLUTO_HUD=1, and a benchmark run turns it off (it costs a little CPU, which
# would be in the numbers and it correlates with startup device removals, so
# bench.sh refuses it in scored arms). Right Shift+F12 hides and shows it;
# PLUTO_HUD_CONFIG replaces its settings (MangoHud's MANGOHUD_CONFIG).
if [[ "${PLUTO_HUD:-0}" == 1 ]] && (( ! warm )); then
    if command -v mangohud >/dev/null; then
        export MANGOHUD=1
        export MANGOHUD_CONFIG="${PLUTO_HUD_CONFIG:-hud_compact,position=top-left,font_size=32,background_alpha=0.4,fps,frametime,cpu_stats,gpu_stats,vram,ram,frame_timing=0,toggle_hud=Shift_R+F12}"
    else
        echo "play.sh: the overlay needs MangoHud: sudo pacman -S mangohud" >&2
    fi
fi

game="${1:-${GAME:-}}"
[[ $# -gt 0 ]] && shift
if [[ -z "$game" || ! -e "$game" ]]; then
    echo "play.sh: ${game:+$game was not found. }Where is the game? Run ./setup.sh," >&2
    echo "or give its game_scarlett_master.exe: ./play.sh /path/to/game_scarlett_master.exe" >&2
    exit 1
fi

# One game at a time: a second copy beside a running one (say, left running
# after its terminal was closed) needs twice the RAM and freezes the PC.
exec 9>"${XDG_RUNTIME_DIR:-/tmp}/pluto-launcher.lock"
if ! flock -n 9 || game_running; then
    echo "play.sh: the game is already running (or still closing)." >&2
    echo "play.sh: close it first, or end it with: ./play.sh --stop" >&2
    exit 1
fi

if (( warm )); then
    warm_args=()
    if (( warm_all )); then
        echo "play.sh: making every pipeline the game has (the whole catalogue; Ctrl-C stops, it goes on later)"
    else
        warm_args=(--used)
        echo "play.sh: making the pipelines the game starts with (a few minutes; ./play.sh --warm all does every one)"
    fi
    # Not exec: the lock stays with this script, not the Wine server, which
    # can outlive the warm and would block the next start.
    st=0; PLUTO_WARM=1 nice -n 10 "$ROOT/run.sh" "$game" "${warm_args[@]}" "$@" 9>&- || st=$?
    exit "$st"
fi

# Shaders before the game (default OFF: PLUTO_PRELOAD=0): every pipeline the
# game has created in earlier sessions and not yet made with these settings is
# made first, with a bar here and in a desktop notification. Public launches
# start the game immediately; "Prepare shaders" is an explicit opt-in
# (PLUTO_PRELOAD=1) so a cold or invalidated cache cannot block Play.
# Seconds when the opening set is made already. The whole catalogue (about
# 92,000 pipelines, half an hour) is opt-in: PLUTO_PRELOAD=all, or --warm all.
# Ctrl-C skips
# to the game; it goes on next time (each one made is noted at once). The
# whole output: warm.log; if it fails, its last lines are shown here.
#
# The warm runs in a session of its own, in the background, so this script
# stays in charge: Ctrl-C (or the terminal closing) asks it to stop with
# SIGINT, as a Ctrl-C of its own would, then SIGTERM after 20 s, and only
# after 10 s more ends the Wine server (wineserver -k kills at once, maybe
# in the middle of the driver writing its cache).
# Desktop notifications stay off by default (PLUTO_NO_NOTIFY=1) and whenever
# launched from the Pluto GUI, which renders its own in-app shader loader.
# Set PLUTO_NO_NOTIFY=0 (without PLUTO_GUI) to opt back into desktop popups.
pluto_notify() {
    [[ "${PLUTO_NO_NOTIFY:-1}" == 1 || -n "${PLUTO_GUI:-}" ]] && return 0
    notify-send "$@" 2>/dev/null || true
}

preload_bar() {
    local line total=0 n s left pct id="" bar finished=0
    while IFS= read -r line; do
        if [[ "$line" =~ ^([0-9]+)\ pipelines\ known,\ ([0-9]+)\ made\ before.*\;\ ([0-9]+)\ to\ make ]]; then
            total=${BASH_REMATCH[3]}
            if (( total == 0 )); then
                echo "play.sh: shaders ready (${BASH_REMATCH[1]} pipelines made before)"
            else
                echo "play.sh: ${total} of ${BASH_REMATCH[1]} pipelines to make ${preload_when:-before the game}"
                id=$(pluto_notify -p -a "Pluto Launcher" -h int:value:0 "Preparing shaders" "0 of $total")
            fi
        elif [[ "$line" =~ ^([0-9]+)\ of\ ([0-9]+),\ ([0-9]+)\ s$ ]]; then
            n=${BASH_REMATCH[1]}; total=${BASH_REMATCH[2]}; s=${BASH_REMATCH[3]}
            (( total > 0 )) || continue
            pct=$(( n * 100 / total )); left=$(( (total - n) * s / (n > 0 ? n : 1) / 60 ))
            printf -v bar '%*s' $(( pct * 30 / 100 )) ''
            printf '\rplay.sh: shaders [%-30s] %3d%%  %d of %d  ~%d min left ' "${bar// /#}" "$pct" "$n" "$total" "$left"
            [[ -n "$id" ]] && pluto_notify -r "$id" -a "Pluto Launcher" -h int:value:"$pct" \
                "Preparing shaders: $pct %" "$n of $total, about $left min left (Ctrl-C in the terminal: ${preload_skip:-play now})"
        elif [[ "$line" =~ ^([0-9]+)\ made\ in\ ([0-9]+)\ s ]]; then
            finished=1
            (( total > 0 )) && printf '\rplay.sh: shaders [%-30s] 100%%  %d made in %d s%*s\n' \
                "##############################" "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" 12 ''
            [[ -n "$id" ]] && pluto_notify -r "$id" -a "Pluto Launcher" -t 4000 -h int:value:100 \
                "Shaders ready" "${preload_next:-Starting the game}"
        elif [[ "$line" =~ ^(run|base|proton-run|vkd3d-proton-master)\.sh:|^warm\ (canary|slots): ]]; then
            # The scripts' own messages (a first build, a missing file) and
            # the warm canary's verdict on the driver cache.
            printf '%s\n' "$line"
        fi
    done
    if (( ! finished )) && [[ -n "$id" ]]; then
        pluto_notify -r "$id" -a "Pluto Launcher" -t 4000 "Shaders stopped" "They go on next time"
    fi
    return 0
}
# Whether any process of the warm's session is still there (not counting
# its first one once it has ended: this script reaps that one later).
# shellcheck disable=SC2009 # pgrep cannot leave out zombies everywhere
warm_alive() { ps -s "$1" -o stat= 2>/dev/null | grep -qv '^Z'; }
# Stops the warm whose session is $1: SIGINT, SIGTERM, then the Wine server.
stop_warm() {
    local sid=$1 n
    warm_alive "$sid" || return 0
    (( warm_int )) && { kill -INT -- "-$sid" 2>/dev/null || true; }
    for (( n = 0; n < 40 && warm_int; n++ )); do warm_alive "$sid" || return 0; sleep 0.5; done
    (( warm_int )) && echo "play.sh: the shaders did not stop in 20 s; asking again (SIGTERM)" >&2
    kill -TERM -- "-$sid" 2>/dev/null || true
    for (( n = 0; n < 20; n++ )); do warm_alive "$sid" || return 0; sleep 0.5; done
    echo "play.sh: the shaders still did not stop; ending the Wine server" >&2
    stop_game
    kill -KILL -- "-$sid" 2>/dev/null || true
}
# The list of pipelines made cannot see the driver's cache being lost (it
# keys on settings, the translator and the driver's version), so the size
# of the game's own cache (config.sh: nv_cache_dir) after a whole warm is
# noted beside it; under half of that now, or a new and empty cache, makes
# every pipeline again (PLUTO_WARM_AGAIN).
nv_cache_ready() {
    local now was
    now=$(nv_cache_mb); now=${now:-0}
    was=$(cat "$nv_cache_dir/pluto-warm.mb" 2>/dev/null || echo 0)
    [[ "$was" =~ ^[0-9]+$ ]] || was=0
    if (( was == 0 && now < 50 )); then
        echo "play.sh: the game's NVIDIA cache is new or empty (${now} MB): every pipeline is made again"
        return 1
    elif (( was >= 100 && now * 2 < was )); then
        echo "play.sh: the game's NVIDIA cache was lost (${now} MB, ${was} MB after the last whole warm): every pipeline is made again"
        return 1
    fi
}
nv_cache_noted() {
    local now
    now=$(nv_cache_mb)
    # An empty cache is not noted (and not a failure: set -e would end
    # this script before the game).
    if (( ${now:-0} > 0 )); then echo "$now" > "$nv_cache_dir/pluto-warm.mb"; fi
}
# Hard preflight before ANY warm or game (including PLUTO_PRELOAD=0): a .bin
# or .toc >= 3.5 GiB can wrap the driver's 32-bit table and re-make pipelines.
# Exit 1 means oversize -> rotate and stop; any other exit is a tool failure.
glcache_guard() {
    local helper="$ROOT/scripts/glcache-shard.sh" rc
    [[ -x "$helper" ]] || { echo "play.sh: $helper is missing/not executable; no launch" >&2; return 1; }
    "$helper" check >/dev/null 2>&1 && return 0
    rc=$?
    if (( rc == 1 )); then
        echo "play.sh: oversize NVIDIA GLCache; rotating it aside (no game/warm launched)" >&2
        "$helper" rotate >&2 || return 1
        return 1
    fi
    echo "play.sh: GLCache guard failed (exit $rc); no launch" >&2
    return 1
}
glcache_guard || exit 1
mkdir -p "$PLUTO_STATE_DIR"

# preload_shaders used|all: the warm described above. "used" makes only the
# pipelines earlier runs drew with (the runtime's --used list, about 6 % of
# them), so the game starts in a minute or two even after a change that makes
# every pipeline new; "all" makes the rest. By default play.sh makes only the
# used ones, before the game, and stops there: the whole catalogue is ~92,000
# pipelines and warming it after the game held the machine for ~34 minutes.
# PLUTO_PRELOAD_SPLIT=1 brings the after-game pass back (it resumes where the
# last one stopped). Ctrl-C stops either pass and it goes on next time.
preload_shaders() {
    local mode=$1 used=()
    [[ "$mode" == used ]] && used=(--used)
    wlog="$PLUTO_STATE_DIR/warm.log"
    : > "$wlog"
    # Decided once per session: a lost cache before the game is lost for
    # the after-game part too.
    if [[ -z "${preload_again+x}" ]]; then preload_again=""; nv_cache_ready || preload_again=1; fi
    # A job in the background ignores SIGINT unless told otherwise (bash);
    # env --default-signal (coreutils 9) undoes that. Older: SIGTERM only.
    warm_int=0; defsig=()
    if env --default-signal=INT true 2>/dev/null; then warm_int=1; defsig=(env --default-signal=INT); fi
    # setsid: a session and process group of its own (its id is the job's
    # process id), out of reach of the terminal's Ctrl-C and hangup.
    # Every warm gets its own named shard by default, so no .bin can grow
    # past 3.5 GiB even when all ~92k pipelines are made. An explicitly set
    # PLUTO_WARM_SHARD still wins.
    local shard="${PLUTO_WARM_SHARD:-}"
    if [[ -z "$shard" ]]; then
        # Continue the last registered shard. A fresh name per launch filled the
        # five driver slots within a day; the oldest shard's cache was then
        # discarded, which is why every launch re-made the startup set. A shard
        # is only continued while its files stay well under the 3.5 GiB cap.
        shard=$("$ROOT/scripts/glcache-shard.sh" current 3072 2>/dev/null || true)
        [[ -n "$shard" ]] || shard="s$(date -u +%Y%m%d%H%M%S%N)"
    fi
    PLUTO_WARM=1 PLUTO_WARM_SHARD="$shard" PLUTO_WARM_AGAIN="$preload_again" \
        setsid "${defsig[@]}" nice -n 10 "$ROOT/run.sh" "$game" "${used[@]}" \
        < /dev/null >> "$wlog" 2>&1 9>&- &
    warm_pid=$!
    tail -n +1 -F --pid="$warm_pid" "$wlog" 2>/dev/null | preload_bar &
    bar_pid=$!
    stop_by=""
    trap 'stop_by=INT' INT; trap 'stop_by=HUP' HUP; trap 'stop_by=TERM' TERM
    # wait returns at once when a signal comes, so it is seen while the
    # warm still runs.
    warm_st=0; wait "$warm_pid" || warm_st=$?
    if [[ -n "$stop_by" ]]; then
        echo; echo "play.sh: stopping the shaders (they go on next time)..."
        stop_warm "$warm_pid"
        warm_st=0; wait "$warm_pid" 2>/dev/null || warm_st=$?
    fi
    wait "$bar_pid" 2>/dev/null || true
    trap - INT HUP TERM
    case "$stop_by" in
        INT) echo "play.sh: shaders ${preload_stopped:-skipped for now; starting the game}" ;;
        HUP|TERM) exit 130 ;;
        *)  if (( warm_st != 0 )); then
                echo >&2
                echo "play.sh: making the shaders failed (exit $warm_st); the end of $wlog:" >&2
                tail -n 15 "$wlog" | sed 's/^/  /' >&2
                [[ "$mode" == all && -n "${preload_after:-}" ]] ||
                    echo "play.sh: starting the game anyway (it makes them as it goes)" >&2
            elif [[ "$mode" == all ]] && grep -qE "^[0-9]+ made in |; 0 to make," "$wlog"; then
                # Only a whole warm: the cache's size after it is what a
                # lost cache is measured against (nv_cache_ready).
                nv_cache_noted
            fi ;;
    esac
}

preload_split=0
# What the after-game pass makes: "used" is the delta (the pipelines this
# session drew with that are not made yet, about a minute), "all" the rest of
# the catalogue. The delta is the default because it never delays Play and
# runs only after the game has exited; PLUTO_PRELOAD_AFTER=0 turns it off,
# PLUTO_PRELOAD_SPLIT=1 keeps the old after-game "everything" pass.
preload_after_mode=used
if [[ "${PLUTO_PRELOAD:-0}" == all ]]; then
    preload_shaders all
elif [[ "${PLUTO_PRELOAD:-0}" == 1 ]]; then
    preload_when="before the game (the ones it starts with)"
    preload_shaders used
    if [[ "${PLUTO_PRELOAD_SPLIT:-0}" == 1 ]]; then
        preload_split=1
        preload_after_mode=all
        preload_when="before the game (the ones it starts with; the rest after it)"
    elif [[ "${PLUTO_PRELOAD_AFTER:-1}" != 0 ]]; then
        preload_split=1
    fi
elif [[ "${PLUTO_PRELOAD_AFTER:-1}" != 0 ]]; then
    preload_split=1
fi

# Memory: the game wants a large share of RAM. Too little free and it slows
# to 2-4 fps, then the whole PC swaps. Only a warning: nothing is closed for
# you. PLUTO_MIN_FREE_GB overrides the limit (default: 5/8 of total RAM,
# clamped to 4-20 GB; config.sh: ram_min_free_gb).
read -r total_gb avail_gb < <(awk '/^MemTotal:/ {t = $2} /^MemAvailable:/ {a = $2}
    END {printf "%d %d\n", t / 1048576, a / 1048576}' /proc/meminfo)
min_free_gb=$(ram_min_free_gb "$total_gb")
if (( avail_gb < min_free_gb )); then
    echo "play.sh: only ${avail_gb} of ${total_gb} GB of RAM free (recommended >= ${min_free_gb} GB)." >&2
    echo "play.sh: the biggest programs open now (closing some keeps the game smooth):" >&2
    ps -eo rss=,comm= --sort=-rss | head -5 |
        awk '{printf "  %5.1f GB  %s\n", $1 / 1048576, $2}' >&2
fi
# Which card (config.sh: gpu_vendor, scripts/gpu-vendor.sh): nvidia, amd or
# none. An AMD card runs only with PLUTO_EXPERIMENTAL_AMD=1 (run.sh refuses
# without it); this script then reports the amdgpu driver's faults and skips
# what is NVIDIA-only, leaving an NVIDIA card's behaviour as it is.
vendor=none
if declare -F gpu_vendor >/dev/null; then vendor=$(gpu_vendor); fi
# The card's memory: the game takes nearly all of a card's budget, and NVIDIA
# on Linux does not spill it into RAM, so another game holding the card
# (Deadlock, say) makes the session stall once the card is full (the kernel
# log then says NV_ERR_NO_MEMORY). Only a warning. PLUTO_MAX_CARD_USED_MB
# overrides the limit (default: 20 % of total card memory, floor 1536 MB;
# config.sh: vram_max_used_mb). On AMD the card's memory comes from sysfs
# (card_mb falls back to amd_card_mb), so the check is the same.
used_mb=$(card_mb used)
total_mb=$(card_mb total)
max_used_mb=$(vram_max_used_mb "$total_mb")
if [[ "$used_mb" =~ ^[0-9]+$ ]] && (( used_mb > max_used_mb )); then
    echo "play.sh: ${used_mb}${total_mb:+ of ${total_mb}} MB of the card's memory is in use before the game starts (warning limit ${max_used_mb} MB); it wants nearly all of it." >&2
    echo "play.sh: close other games first, or it may stall when the card is full." >&2
fi
# What else holds the card (over 150 MB each: a video player, a recorder,
# a browser with a video), so it is clear what to close. The game fills the
# card to the budget the driver gives it when it starts, and a program
# that grows afterwards then finds it full. From nvidia-smi's table, which
# lists the programs that draw (most of them), not only those that compute.
# NVIDIA only: the amdgpu driver offers no such list, so on an AMD card it is
# skipped with one plain line, never an error.
if [[ "$vendor" == amd ]]; then
    echo "play.sh: AMD card: the list of other programs using the card is NVIDIA-only (nvidia-smi); skipped" >&2
else
    others=$(card_users 150 | awk '{t = $2 == "G" ? "graphics" : $2 == "C" ? "compute" : $2 == "C+G" ? "graphics, compute" : $2
        name = $3; for (i = 4; i <= NF; i++) name = name " " $i; printf "  %5d MB  %s (%s)\n", $1, name, t}')
    if [[ -n "$others" ]]; then
        echo "play.sh: other programs using the card's memory (closing them leaves the game more):" >&2
        echo "$others" >&2
    fi
fi
# systemd-oomd ends a whole cgroup (here the desktop session's, game and
# all) once swap is ~90 % used, which a game committing 27-46 GB can reach.
if systemctl is-active -q systemd-oomd 2>/dev/null; then
    echo "play.sh: systemd-oomd is running: if swap fills it may end the whole session, not just the game (see ./setup.sh)" >&2
fi
# If memory does run out, the kernel ends the game first instead of the
# desktop, Discord or another game. PLUTO_OOM_SCORE=0 leaves it as it is.
echo "${PLUTO_OOM_SCORE:-500}" > /proc/self/oom_score_adj 2>/dev/null || true

# The CPU in its performance profile while the game runs, back afterwards
# (it is what limits the frame rate here), and the screen kept awake:
# CachyOS's game-performance, else power-profiles-daemon directly.
# PLUTO_NO_PERFORMANCE=1 leaves the profile alone.
wrap=()
if [[ "${PLUTO_NO_PERFORMANCE:-0}" != 1 ]]; then
    if command -v game-performance >/dev/null; then
        wrap=(game-performance)
    elif command -v powerprofilesctl >/dev/null && powerprofilesctl list 2>/dev/null | grep -q 'performance:'; then
        wrap=(powerprofilesctl launch -p performance -r "Pluto Launcher" --)
    fi
fi

# Every session's output is also kept in $PLUTO_STATE_DIR/play.log (the one
# before in play.prev.log), so a problem seen while playing can be looked up
# after without cluttering the checkout.
log="$PLUTO_STATE_DIR/play.log"
raw_log="$PLUTO_STATE_DIR/play.raw.log"
[[ -f "$log" ]] && mv -f "$log" "$PLUTO_STATE_DIR/play.prev.log"
[[ -f "$raw_log" ]] && mv -f "$raw_log" "$PLUTO_STATE_DIR/play.prev.raw.log"
stalls_dir="$PLUTO_STATE_DIR/stalls"
# The GUI polls this file: a warning raised while playing must not stay only
# in gui.log, where a failed launch looked like Ready and a hang looked idle.
alerts="$PLUTO_STATE_DIR/play-alert.txt"
: > "$alerts"
started=$(date +%s)

# Closing the terminal window or pressing Ctrl-C ends the game too, instead
# of leaving it running unseen. The game runs as a job of this script so
# that happens at once, not when the game next returns.
# shellcheck disable=SC2329 # run by the trap below
on_close() {
    set +e
    trap - HUP INT TERM
    # The terminal may be gone already: a failed message is no reason to stop.
    echo "play.sh: ending the game..." >&2 || true
    stop_game
    [[ -n "${watcher:-}" ]] && kill "$watcher" 2>/dev/null
    wait "$job" 2>/dev/null
    exit 130
}
trap on_close HUP INT TERM
# The NVIDIA cache's files before the session (compared after it).
slots_before=$(nv_cache_slots)
# The lock (fd 9) stays with this script alone: held by the game or the log
# copy too, one left behind blocked the next start after --stop.
# The raw stream is kept beside the readable one, byte for byte, for gates and
# evidence; both are what the runtime writes, with nothing rewritten.
"${wrap[@]}" "$ROOT/run.sh" "$game" "$@" > >(tee "$raw_log" 9>&- | tee "$log" 9>&-) 2>&1 9>&- &
job=$!
# Give a normal windowed launch the Pluto title and icon too. The bench runner
# starts its own helper; this covers ./play.sh and the GUI's Play button.
if (( ! warm )) && [[ -z "${BENCH_SECS:-}" ]]; then
    "$ROOT/scripts/pluto-title.sh" 240 >/dev/null 2>&1 &
fi
# A crash (an unhandled exception in the game's output) can leave its window
# open and frozen for good (2026-11-27: 13 minutes, until ended): 20 s
# after one it is ended if still there. Only what the log gained since the
# last look is read. It ends with this script, and does not hold the lock.
# The card hanging (an Xid in the kernel log: the picture goes black or
# freezes and stays so) is said on the desktop at once, and a game still
# there 20 s on is ended, which gives the screen back (2026-11-27: Xid 109
# left it black). Only the game's Xids count (config.sh: game_xid; the
# game's process ids are kept in $pids_file for that), not another game's.
# The card's memory running full (NV_ERR_NO_MEMORY: the desktop itself may
# go black) is said once.
# A frozen picture (the game runs on, sound and all, but draws nothing: about
# 1 run in 25, frames stop while the card has no room; patch 17 turns off
# the title's own watchdog, so it stays so): no frame report for 60 s once
# in the world (a report of over 1,500 draws) is said on the desktop with a
# button to end the game, and what the game was doing is kept first
# (config.sh: stall_capture, from outside the game) in stalls/. It is not
# ended unasked: it may yet come back. PLUTO_STALL_S: the 60 s (0: off).
pids_file="${XDG_RUNTIME_DIR:-/tmp}/pluto-launcher.pids"
: > "$pids_file"
(
    set +e +o pipefail
    read_to=0; said_oom=0; said_removed=0; inworld=0; last_frame=$SECONDS; stalled=0
    stall_s=${PLUTO_STALL_S:-60}; asked="$pids_file.asked"; asker=""
    trap '[[ -n "$asker" ]] && kill "$asker" 2>/dev/null; exit 0' TERM
    alarm() {
        pluto_notify -u critical -a "Pluto Launcher" "Pluto Launcher" "$1" >/dev/null 2>&1
        echo "play.sh: $1" >&2
        printf '%s\n' "$1" >> "$alerts"
    }
    record_pids() {
        local p
        for p in $(game_pid_tree "$job"); do
            grep -qx "$p" "$pids_file" 2>/dev/null || echo "$p" >> "$pids_file"
        done
    }
    record_pids
    while sleep 5 && kill -0 $$ 2>/dev/null; do
        record_pids
        kmsg=$(kernel_log_since "$started")
        # shellcheck disable=SC2046 # one word per process id
        if xid=$(game_xid $(cat "$pids_file") <<< "$kmsg" | head -1) && [[ -n "$xid" ]]; then
            alarm "the card hung ($xid): the game is ended in 20 s if it does not recover"
            sleep 20
            game_running && { alarm "ending the hung game"; stop_game; }
            exit 0
        fi
        if (( ! said_oom )) && [[ "$kmsg" == *NV_ERR_NO_MEMORY* ]]; then
            said_oom=1
            alarm "the card's memory ran full (NV_ERR_NO_MEMORY): textures may be missing and the desktop may go black"
        fi
        size=$(stat -c %s "$raw_log" 2>/dev/null) || continue
        (( size < read_to )) && read_to=0
        new=""
        if (( size > read_to )); then
            new=$(tail -c +$(( read_to + 1 )) "$raw_log" | head -c $(( size - read_to )) |
                grep -aoiE "[0-9]+ draws/frame|: unhandled exception|0x887a0005|DXGI_ERROR_DEVICE_REMOVED")
            read_to=$size
        fi
        # The card was lost to the game (0x887a0005, DXGI_ERROR_DEVICE_REMOVED:
        # a hang, an Xid, or its memory full): said once; the crash or Xid
        # handling above and below ends it if it does not recover.
        if (( ! said_removed )) && [[ "${new,,}" == *887a0005* || "${new,,}" == *device_removed* ]]; then
            said_removed=1
            alarm "the game lost the card (0x887a0005 DXGI_ERROR_DEVICE_REMOVED): see the kernel log for an Xid"
        fi
        if [[ "$new" == *"unhandled exception"* ]]; then
            sleep 20
            game_running && { echo "play.sh: the game crashed (see above) and did not close; ending it." >&2; stop_game; }
            exit 0
        fi
        if [[ "$new" == *"draws/frame"* ]]; then
            last_frame=$SECONDS
            if (( stalled )); then
                stalled=0; echo "play.sh: the picture moves again" >&2
                [[ -n "$asker" ]] && kill "$asker" 2>/dev/null; asker=""
            fi
            awk '$2 == "draws/frame" && $1 > 1500 {f = 1} END {exit !f}' <<< "$new" && inworld=1
        fi
        if (( stall_s > 0 && inworld && ! stalled && SECONDS - last_frame >= stall_s )) && game_running; then
            stalled=1
            when=$(date +%Y%m%d-%H%M%S)
            alarm "the picture froze (no frame for ${stall_s} s); noting what the game does (a minute)..."
            stall_capture "$stalls_dir" "$when"
            echo "play.sh: written: $stalls_dir/stall-$when.txt$( [[ -s $stalls_dir/stall-$when.dmp ]] && echo " and stall-$when.dmp")" >&2
            echo "play.sh: it may come back; else end it with Ctrl-C here, or ./play.sh --stop" >&2
            # A button on the desktop too; notify-send waits for the click
            # (in the background: the loop goes on), which the loop then reads.
            : > "$asked"
            if [[ "${PLUTO_NO_NOTIFY:-1}" != 1 && -z "${PLUTO_GUI:-}" ]]; then
                notify-send -u critical -a "Pluto Launcher" -A stop="End the game" -A wait="Wait" \
                    "Pluto Launcher: the picture froze" \
                    "No frame for ${stall_s} s. Kept in $stalls_dir/stall-$when.txt. It may come back." > "$asked" 2>/dev/null &
                asker=$!
            fi
        fi
        if [[ -n "$asker" ]] && grep -qx stop "$asked" 2>/dev/null; then
            asker=""
            game_running && { echo "play.sh: ending the frozen game (asked on the desktop)" >&2; stop_game; }
        fi
    done
) 9>&- &
watcher=$!
set +e
wait "$job"
status=$?
kill "$watcher" 2>/dev/null
set -e
trap - HUP INT TERM
# A launch run.sh refused (session_guard: no DISPLAY) is not a game that
# ended: the after-game shader warm below would then run for ten minutes on
# a dead launch, which is how a VOID arm got spent on 2026-12-07. Said and
# stopped here; the refusal's own line is already in the log.
if (( status != 0 )) && grep -q "run.sh: not starting" "$log" 2>/dev/null; then
    echo "play.sh: the game did not start (run.sh refused the launch); not warming shaders" >&2
    exit "$status"
fi

# Which of the NVIDIA cache's files the session wrote to (config.sh:
# nv_cache_slots): the game reads only the one it got, normally 1 (Wine's
# desktop holds 0). Growth in another means it started without the pipelines
# made before (all compiled again, hitches) and that they now sit apart.
while read -r n mb; do
    [[ "$n" =~ ^[0-9]+$ ]] || continue
    was=$(awk -v n="$n" '$1 == n {print $2}' <<< "$slots_before"); was=${was:-0}
    if (( n != 1 && mb > was + 16 )); then
        echo "play.sh: this session's pipelines went to the NVIDIA cache's file $n (+$(( mb - was )) MB), not 1:"
        echo "play.sh: it did not find those made before (another Wine program held file 1 when it started?)."
    fi
done <<< "$(nv_cache_slots)"

# A GPU error the kernel saw during the session, and what to try. AMD
# (experimental, Track E): the amdgpu driver's fault lines (a ring that timed
# out, a GPU reset or recovery, a page or protection fault), reported the
# same way. An NVIDIA card's block below is unchanged.
if [[ "$vendor" == amd ]]; then
    amd_kmsg=$(kernel_log_since "$started" | amd_faults || true)
    if [[ -n "$amd_kmsg" ]]; then
        echo
        echo "play.sh: the AMD driver reported a GPU fault during this session:"
        echo "$amd_kmsg"
        echo "play.sh: AMD support is experimental and untested; a reboot clears a stuck card."
    fi
else
kmsg=$(kernel_log_since "$started" | grep "NVRM:" || true)
# shellcheck disable=SC2046 # one word per process id
game_xids=$(game_xid $(cat "$pids_file" 2>/dev/null) <<< "$kmsg" | tail -3 || true)
if [[ "$kmsg" == *NV_ERR_NO_MEMORY* ]]; then
    echo
    echo "play.sh: the card's memory ran full during this session (NV_ERR_NO_MEMORY in the kernel log):"
    echo "play.sh: that stalls the game, then the desktop. Close other games first; PLUTO_WINDOWS_BAR_MB=0"
    echo "play.sh: ./play.sh leaves the game more of the card (the windows go to RAM)."
fi
# Only the game's (another game's Xid has its own causes).
if [[ -n "$game_xids" ]]; then
    echo
    echo "play.sh: the NVIDIA driver reported a GPU error of the game during this session:"
    echo "$game_xids"
    case "$game_xids" in
        # The driver's form: "NVRM: Xid (PCI:0000:01:00): 109, pid=...".
        *"Xid (PCI:"*"): 109,"*)
            echo "play.sh: Xid 109 is a GPU program that hung. Try: PLUTO_WATER_TILES=0 ./play.sh" ;;
        *"Xid (PCI:"*"): 31,"*)
            # An MMU/page-table fault; under card-memory pressure the driver
            # can fail the game's allocations (the launch check peaked at 95 % of 12 GB).
            echo "play.sh: Xid 31 is a GPU memory-page fault. If the card is near full, try"
            echo "play.sh: PLUTO_VRAM_BUDGET_MB=7000 ./play.sh and close other GPU apps." ;;
        *"Xid (PCI:"*"): 13,"*)
            # Seen with PLUTO_PROTONIDA_RT=1 (2026-11-27: black picture, 2 fps).
            echo "play.sh: Xid 13 is a GPU program that faulted (an access out of range). With ray tracing on,"
            echo "play.sh: that is the ray tracing: play without it (no PLUTO_PROTONIDA_RT)." ;;
        *)
            echo "play.sh: see the notes at the top of play.sh; a reboot clears a stuck card." ;;
    esac
fi
fi

# The rest of the shaders, now that the game has ended (preload_shaders):
# once its processes are gone, so the warm gets the driver cache file the
# game reads (slot 1), not a second one no run reads.
# Never in a bench: the next arm needs the card and the driver cache, and a
# 4-minute warm between arms would corrupt the round.
if (( preload_split )) && [[ -z "${BENCH_SECS:-}" ]]; then
    n=0
    while game_running && (( n < 30 )); do sleep 1; n=$(( n + 1 )); done
    if game_running; then
        echo "play.sh: the game is still closing; the shaders wait for next time"
    else
        echo
        if [[ "$preload_after_mode" == all ]]; then
            echo "play.sh: making the rest of the shaders while you're away (Ctrl-C stops; it goes on next time)"
            preload_after=1 preload_when="after the game" preload_next="All shaders ready" \
                preload_skip="stop, it goes on next time" preload_stopped="stopped; they go on next time"
            preload_shaders all
        else
            echo "play.sh: making the shaders you played with that are not made yet (a few minutes; Ctrl-C stops; it goes on next time)"
            preload_after=1 preload_when="after the game" preload_next="Shaders ready for next time" \
                preload_skip="stop, it goes on next time" preload_stopped="stopped; they go on next time"
            preload_shaders used
        fi
    fi
fi
exit "$status"
