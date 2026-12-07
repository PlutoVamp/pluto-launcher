#!/usr/bin/env bash
# Pluto Launcher's settings: what setup.sh asks for, kept in
# ~/.config/pluto-launcher/config as KEY=value lines, and helpers shared by
# setup.sh, update.sh, play.sh and the benchmarks. Sourced, not run.
#
# Keys: GAME (the title's game_scarlett_master.exe), PROTON (a Proton folder;
# unset: the faster one setup made, else Steam's Proton Experimental),
# PLUTO_VKD3D_DIR (vkd3d-proton's DLLs), D3DCOMPILER_47 (Microsoft's DLL).
# A variable already set in the environment wins over the file.


PLUTO_CONFIG="${PLUTO_CONFIG:-${XDG_CONFIG_HOME:-$HOME/.config}/pluto-launcher/config}"
PLUTO_DATA="${PLUTO_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/pluto}"
# Which card (gpu_vendor) and the AMD side of the card helpers.
# (Optional: a copy of this file alone, as the tests make, does without.)
# shellcheck source=scripts/gpu-vendor.sh
if [[ -f "$(dirname "${BASH_SOURCE[0]}")/gpu-vendor.sh" ]]; then
    source "$(dirname "${BASH_SOURCE[0]}")/gpu-vendor.sh"
fi
# Where the builds' sources and downloads are kept (the runtime bases, the
# Wine source, the Streamline archive): all of it can be fetched again.
# shellcheck disable=SC2034 # read by the scripts that source this file
PLUTO_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/pluto"
# Runtime logs (play.log, play.prev.log, warm.log) and stall captures
# (stalls/): kept under XDG_STATE_HOME, out of the checkout.
# PLUTO_STATE_DIR overrides the folder.
# shellcheck disable=SC2034 # read by the scripts that source this file
PLUTO_STATE_DIR="${PLUTO_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/pluto-launcher}"

# Sets each KEY=value of the config file that the environment does not set.
load_config() {
    [[ -f "$PLUTO_CONFIG" ]] || return 0
    local key value
    while IFS='=' read -r key value; do
        [[ "$key" =~ ^[A-Z_][A-Z0-9_]*$ ]] || continue
        [[ -n "${!key+x}" ]] && continue
        export "$key=$value"
    done < "$PLUTO_CONFIG"
}

# Writes KEY=value into the config file, replacing an earlier value.
save_config() {
    local key=$1 value=$2
    mkdir -p "$(dirname "$PLUTO_CONFIG")"
    touch "$PLUTO_CONFIG"
    grep -v "^$key=" "$PLUTO_CONFIG" > "$PLUTO_CONFIG.new" || true
    printf '%s=%s\n' "$key" "$value" >> "$PLUTO_CONFIG.new"
    mv -f "$PLUTO_CONFIG.new" "$PLUTO_CONFIG"
}

# Runtime backend selector (Phase 2 p1a). Unset means exactly today's
# behaviour: the pluto-nvidia base built by scripts/base.sh. This function
# only resolves and validates the name; it has no side effects on source.
pluto_backend() {
    local backend="${PLUTO_BACKEND:-pluto-nvidia}"
    case "$backend" in
        pluto-nvidia|protonida|native-vulkan|xcl) printf '%s\n' "$backend" ;;
        *) echo "config.sh: PLUTO_BACKEND=$backend is not one of pluto-nvidia|protonida|native-vulkan|xcl" >&2; return 1 ;;
    esac
}

# Folder of a native (non-Proton) backend's out-of-tree build. An explicit
# PLUTO_BACKEND_DIR wins; otherwise look for the newest $backend-<commit> dir.
pluto_native_backend_dir() {
    local backend=$1 d
    [[ -n "${PLUTO_BACKEND_DIR:-}" ]] && { printf '%s\n' "$PLUTO_BACKEND_DIR"; return 0; }
    local -a dirs=()
    for d in "$PLUTO_CACHE"/native/"$backend"-*/; do
        [[ -d "$d" ]] && dirs+=("${d%/}")
    done
    (( ${#dirs[@]} )) && { printf '%s\n' "$(printf '%s\n' "${dirs[@]}" | sort | tail -1)"; return 0; }
    return 1
}

# Fail fast for a backend whose drop-in is absent; never silently fall back
# to a Proton build. The Proton-backed selectors need no extra binary here:
# scripts/base.sh / run.sh already check their exe and d3dcompiler_47.dll.
pluto_backend_preflight() {
    local backend=$1 dir exe
    case "$backend" in
        pluto-nvidia|protonida) return 0 ;;
        native-vulkan|xcl)
            if ! dir=$(pluto_native_backend_dir "$backend"); then
                echo "config.sh: PLUTO_BACKEND=$backend has no build under $PLUTO_CACHE/native/$backend-* (set PLUTO_BACKEND_DIR); refusing to fall back to Proton" >&2
                return 1
            fi
            exe="${PLUTO_BACKEND_EXE:-$dir/$backend}"
            if [[ ! -x "$exe" ]]; then
                echo "config.sh: PLUTO_BACKEND=$backend needs an executable drop-in at $exe; refusing to fall back to Proton" >&2
                return 1
            fi
            echo "config.sh: backend $backend drop-in: $exe" >&2
            return 0
            ;;
    esac
}

# base_archive_safe <archive.tar.gz>: 0 when every entry stays inside the
# extraction root: no absolute or ../ path, no .git component, and no
# symbolic or hard link pointing outside or into .git.
base_archive_safe() {
    local listing
    listing=$(tar -tvzf "$1" 2>/dev/null) || return 1
    python3 -I -c '
import sys, posixpath
bad = False
for line in sys.stdin.read().splitlines():
    if not line.strip():
        continue
    kind = line[0]
    rest = line.split(None, 5)[5] if len(line.split(None, 5)) == 6 else ""
    name, target = rest, ""
    if kind == "l" and " -> " in rest:
        name, target = rest.split(" -> ", 1)
    elif kind == "h" and " link to " in rest:
        name, target = rest.split(" link to ", 1)
    def outside(p):
        n = posixpath.normpath(p)
        return p.startswith("/") or n == ".." or n.startswith("../") or ".git" in n.split("/")
    if outside(name):
        bad = True
    if kind == "l" and target and outside(posixpath.join(posixpath.dirname(name), target)):
        bad = True
    if kind == "h" and target and outside(target):
        bad = True
sys.exit(1 if bad else 0)
' <<<"$listing"
}

# Fills a fresh checkout at $2 from a source archive ($1: a local .tar.gz,
# or an https URL downloaded with curl) and commits it under a fixed
# identity and date, refusing (exit 1) unless the committed tree is $3.
# scripts/base.sh's last resort for a base whose upstream is gone (the
# foxhound repository, 2026-12-06): a git archive of the pinned commit
# cannot recreate its commit hash (the shallow parent is missing), so the
# same content is pinned by the commit's tree hash instead, which the
# caller asserts on every later run too. Tested offline (a tiny fake
# archive) by scripts/test-launcher.sh.
# (The download dir is deliberately not named "tmp": many scripts keep a
# top-level $tmp of their own while sourcing this file.)
base_from_archive() {
    local archive=$1 src=$2 tree=$3 arch_dir="" got
    if [[ "$archive" == https://* || "$archive" == http://* ]]; then
        arch_dir=$(mktemp -d) || return 1
        if ! curl -fsSL -o "$arch_dir/source.tar.gz" "$archive"; then
            echo "config.sh: cannot download $archive" >&2
            rm -rf "${arch_dir:?}"
            return 1
        fi
        archive="$arch_dir/source.tar.gz"
    fi
    if [[ ! -f "$archive" ]]; then
        echo "config.sh: no source archive at $archive" >&2
        [[ -n "$arch_dir" ]] && rm -rf "${arch_dir:?}"
        return 1
    fi
    # Vet the listing before anything is written: no absolute or parent
    # paths, no .git entries (an archive could otherwise plant a git config
    # whose filters run before the tree check), no link that leaves the tree.
    if ! base_archive_safe "$archive"; then
        echo "config.sh: $archive has an absolute, parent, .git or escaping-link entry; refused" >&2
        [[ -n "$arch_dir" ]] && rm -rf "${arch_dir:?}"
        return 1
    fi
    if ! tar -xzf "$archive" -C "$src" --no-same-owner; then
        echo "config.sh: $archive is not a readable .tar.gz" >&2
        [[ -n "$arch_dir" ]] && rm -rf "${arch_dir:?}"
        return 1
    fi
    [[ -n "$arch_dir" ]] && rm -rf "${arch_dir:?}"
    # Only our own settings below: no global or system git config.
    local -x GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
    git -C "$src" init -q
    # A tester's git settings must not change the content or block the
    # commit: no line-ending conversion, no signing, no hooks.
    if ! git -C "$src" -c core.autocrlf=false -c core.safecrlf=false add -A -f; then
        echo "config.sh: cannot stage the archive's source in $src" >&2
        return 1
    fi
    if ! GIT_AUTHOR_NAME=pluto-base GIT_AUTHOR_EMAIL=pluto-base@pluto.invalid \
         GIT_COMMITTER_NAME=pluto-base GIT_COMMITTER_EMAIL=pluto-base@pluto.invalid \
         GIT_AUTHOR_DATE="2026-11-29T00:00:00+00:00" \
         GIT_COMMITTER_DATE="2026-11-29T00:00:00+00:00" \
         git -C "$src" -c commit.gpgsign=false -c core.hooksPath=/dev/null \
             commit -q --no-verify -m "base source archive"; then
        echo "config.sh: cannot commit the archive's source in $src" >&2
        return 1
    fi
    got=$(git -C "$src" rev-parse 'HEAD^{tree}') || return 1
    if [[ "$got" != "$tree" ]]; then
        echo "config.sh: the archive's tree is $got, expected $tree" >&2
        return 1
    fi
}

# pluto_launch_manifest <build> <backend> <exe>: one stderr line, compact
# single-line JSON (schema pluto.launch/1), printed by a launcher just before
# it hands the game over: the build, the backend, the exe's basename (never a
# full path) and every exported variable matching
# ^(PLUTO_|VK_|VKD3D_|DXVK_|__GL_|WINEDLLOVERRIDES$|PROTON_), sorted, values
# as strings, any $HOME inside a value written as ~ (logs can be shared).
# bench/manifest_check.py reads the line back out of a game log, so an arm
# can be checked against the profile it declared. A log line only, never a
# behaviour change: no switch, any error prints nothing, and a launch is
# never blocked or failed by it. python3 is a launcher requirement already
# (setup.sh, and dll_version below) and the call costs ~15 ms.
pluto_launch_manifest() {
    local out
    out=$( (python3 -I -c '
import json, os, re, sys

def clean(v):
    home = os.environ.get("HOME", "")
    return v.replace(home, "~") if home and home in v else v

keys = sorted(k for k in os.environ
              if re.match(r"^(PLUTO_|VK_|VKD3D_|DXVK_|__GL_|WINEDLLOVERRIDES$|PROTON_)", k))
exe = sys.argv[3]
for sep in ("/", "\\"):
    exe = exe.rsplit(sep, 1)[-1]
print("pluto launch manifest: " + json.dumps({
    "schema": "pluto.launch/1",
    "build": clean(sys.argv[1]), "backend": clean(sys.argv[2]), "exe": clean(exe),
    "env": {k: clean(os.environ[k]) for k in keys}}, separators=(",", ":")))
' "$1" "$2" "$3") 2>/dev/null ) || return 0
    # Only a complete, prefix-correct line is ever printed: a truncated or
    # failed one prints nothing at all.
    [[ "$out" == "pluto launch manifest: "* ]] || return 0
    printf '%s\n' "$out" >&2 || true
    return 0
}

# Steam's Proton Experimental folder, or nothing.
steam_proton() {
    local d
    for d in "$HOME/.steam/steam/steamapps/common/Proton - Experimental" \
             "$HOME/.local/share/Steam/steamapps/common/Proton - Experimental" \
             "$HOME/.var/app/com.valvesoftware.Steam/data/Steam/steamapps/common/Proton - Experimental"; do
        [[ -x "$d/files/bin/wine" ]] && { echo "$d"; return 0; }
    done
    return 1
}

# A Proton folder's version ("1764012345 experimental-11.0-20261120").
proton_version() { awk '{print $2}' "$1/version" 2>/dev/null; }

# Tag identifying the active Proton build for the shader-warm fingerprint:
# its version file, else .pluto-viewtree, else folder basename.
proton_version_tag() {
    local dir=$1 v
    v=$(proton_version "$dir")
    [[ -n "$v" ]] || v=$(awk '{print $1}' "$dir/.pluto-viewtree" 2>/dev/null || true)
    [[ -n "$v" ]] || v=$(basename "$dir")
    echo "$v"
}

# Tag identifying the active vkd3d-proton DLLs for the shader-warm fingerprint:
# .commit when present, else first 16 hex chars of d3d12core.dll's SHA-256,
# else "proton" when using Proton's bundled vkd3d-proton.
vkd3d_version_tag() {
    local dir=${1:-} c
    if [[ -n "$dir" && -f "$dir/d3d12core.dll" ]]; then
        c=$(awk 'NF {print $1; exit}' "$dir/.commit" 2>/dev/null || true)
        if [[ -n "$c" ]]; then
            echo "${c:0:16}"
        else
            sha256sum "$dir/d3d12core.dll" | cut -c1-16
        fi
    else
        echo "proton"
    fi
}

# The Proton version the faster Wine server was made from, or nothing.
viewtree_made() { awk '{print $1}' "$PLUTO_DATA/proton-viewtree/.pluto-viewtree" 2>/dev/null; }

# The Proton the game runs with, picked as scripts/proton-run.sh picks it:
# PROTON, else the faster one setup.sh made while Steam's has not changed
# since, else Steam's.
proton_dir() {
    if [[ -n "${PROTON:-}" ]]; then echo "$PROTON"; return 0; fi
    local stock
    stock=$(steam_proton) || return 1
    if [[ -x "$PLUTO_DATA/proton-viewtree/files/bin/wine" && "$(viewtree_made)" == "$(proton_version "$stock")" ]]; then
        echo "$PLUTO_DATA/proton-viewtree"
    else
        echo "$stock"
    fi
}

# The Proton prefix the game runs in: PREFIX, else the one under PLUTO_DATA.
proton_prefix() { echo "${PREFIX:-$PLUTO_DATA/proton}"; }

# The game's processes, this user's only: Wine starts a Windows program's
# command line with its exe's Windows path (Z:\...\pluto.exe run ...),
# and ./play.sh --warm's (pluto.exe warm or shaders ...) count too.
# A shell or an editor whose command line only mentions the game is never
# taken for it. (The process name is no help: Wine names it "main".)
# kernel_journal_for_preflight: this boot's kernel journal for a runner's
# "no fault line yet" check, or only the part after an OWNER's recorded
# clearance when bench/FAULTS-CLEARED names this boot (lines boot=<boot id>,
# since=<YYYY-MM-DDTHH:MM:SSZ>, by=<who and why>). A clearance for another
# boot, or a malformed one, is ignored: the whole boot is read. Owner,
# 2026-12-06: an out-of-memory event without an Xid may be cleared without a
# reboot; any new fault line after the clearance still refuses.
kernel_journal_for_preflight() {
    local f boot b s
    f="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bench/FAULTS-CLEARED"
    boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
    if [[ -f "$f" && -n "$boot" ]]; then
        b=$(sed -n 's/^boot=//p' "$f" | head -1)
        s=$(sed -n 's/^since=//p' "$f" | head -1)
        # Seconds, or microseconds (clear-memory-fault.py's cutoff).
        if [[ "$b" == "$boot" && "$s" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$ ]]; then
            s=${s%Z}
            echo "preflight: kernel journal read since the recorded clearance at ${s}Z ($f)" >&2
            journalctl -k -b --no-pager -q --since "${s/T/ } UTC" 2>/dev/null
            return
        fi
    fi
    journalctl -k -b --no-pager -q 2>/dev/null
}

# The owner's go for a GPU round: the runner's own go file (one go, one
# round: it is moved into the round) or a standing queue go, bench/QUEUE-GO,
# whose until=<YYYY-MM-DDTHH:MM:SSZ> has not passed and whose by= line names
# the owner (an agent's by= value authorizes nothing; the live annotated
# value, "by=owner (AskUserQuestion ...)", stays valid): it is copied into
# each round — the intents it covers are recorded in that copy — and serves
# every round until then (owner rule 2026-12-06: approve a queue once). A
# fault still stops everything (the sentinel blocks the runners whatever the
# go says).
queue_go_live() {
    local q until by
    q="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/bench/QUEUE-GO"
    [[ -s "$q" ]] || return 1
    until=$(sed -n 's/^until=//p' "$q" | head -1)
    [[ "$until" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || return 1
    [[ "$(date -u +%Y-%m-%dT%H:%M:%SZ)" < "$until" ]] || return 1
    by=$(sed -n 's/^by=//p' "$q" | head -1)
    [[ "$by" == owner* ]] || return 1
    echo "$q"
}
owner_go_ready() { [[ -s "$1" ]] || queue_go_live >/dev/null; }
owner_go_take() {
    local go=$1 out=$2 q
    if [[ -s "$go" ]]; then mv "$go" "$out/owner-go.txt"; return; fi
    q=$(queue_go_live) || return 1
    cp "$q" "$out/owner-go.txt" && echo "runner: the standing queue go ($q) serves this round" >&2
}

game_pids() {
    # The binary is pluto.exe; a build from before the rename still matches.
    pgrep -u "$(id -u)" -f '^[A-Za-z]:\\[^ ]*pluto\.exe (run|warm|shaders)' 2>/dev/null
    return 0  # none found is not a failure (callers run with pipefail)
}
game_running() { [[ -n "$(game_pids)" ]]; }

# NVIDIA's on-disk cache of compiled pipelines for the game: a folder of its
# own, not the shared ~/.cache/nvidia that KWin, browsers and other games
# use with the driver's default limits (the game's part of that one was
# wiped twice on 2026-11-27/28, 1,430 MB -> 0; the next run compiled every
# pipeline again at 3-4 fps). The driver keeps its files in GLCache inside.
# PLUTO_NV_CACHE or __GL_SHADER_DISK_CACHE_PATH: another folder.
nv_cache_dir="${__GL_SHADER_DISK_CACHE_PATH:-${PLUTO_NV_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/pluto-launcher/nvidia}}"
nv_cache_mb() {
    du -sm "$nv_cache_dir/GLCache" 2>/dev/null | cut -f1
    return 0  # no folder yet is not a failure (callers run with set -e, pipefail)
}
# The game's NVIDIA cache files by number, "<n> <MB>" a line: the driver
# gives each process that makes a device the first <app><n>.bin no other
# process holds, and it reads only that one; the game normally gets 1
# (Wine's desktop process holds 0 with a context of its own).
nv_cache_slots() {
    local app="${__GL_SHADER_DISK_CACHE_APP_NAME:-pluto}"
    find "$nv_cache_dir/GLCache" -name "${app}[0-9]*.bin" -printf '%f %s\n' 2>/dev/null |
        sed -E "s/^${app}([0-9]+)\.bin /\1 /" |
        awk '{s[$1] += $2} END {for (n in s) printf "%d %d\n", n, s[n] / 1048576}' | sort -n
    return 0
}

# Ends the game: its Wine server first (every program in Pluto Launcher's own
# prefix, scripts/proton-run.sh's; Steam games such as Deadlock run in
# prefixes of their own), then by process if a server of another Proton than
# the one picked now is still running it.
stop_game() {
    local prefix ws pids
    prefix="$(proton_prefix)/pfx"
    ws="$(proton_dir 2>/dev/null)/files/bin/wineserver"
    if [[ -x "$ws" ]] && WINEPREFIX="$prefix" "$ws" -k 2>/dev/null; then
        WINEPREFIX="$prefix" timeout 10 "$ws" -w 2>/dev/null || true
    fi
    pids=$(game_pids)
    # shellcheck disable=SC2086 # one word per process id
    if [[ -n "$pids" ]]; then kill -TERM $pids 2>/dev/null || true; fi
}

# Runs a Wine program (winedbg, say) in the game's prefix with the Proton
# that runs the game, so it reaches the game's Wine server; given up after
# $1 seconds: game_wine 30 winedbg --command "info proc".
game_wine() {
    local proton secs=$1; shift
    proton="${PROTON:-$(proton_dir 2>/dev/null)}"
    [[ -x "$proton/files/bin/wine" ]] || { echo "no Proton found" >&2; return 1; }
    WINEPREFIX="$(proton_prefix)/pfx" WINEDEBUG=-all \
        timeout "$secs" env -u DISPLAY -u WAYLAND_DISPLAY "$proton/files/bin/wine" "$@"
}

# Every process id and thread id belonging to the game session: pluto.exe
# (game_pids), any optional root pids passed as arguments (play.sh's $job or
# bench.sh's $runner), all their descendant processes, and the thread ids of
# game_pids (NVIDIA Xid logs can report a thread such as title-main or a child
# helper process).
game_pid_tree() {
    local roots=("$@") p t gp
    gp=$(game_pids)
    # shellcheck disable=SC2206 # one word per process id
    [[ -n "$gp" ]] && roots+=($gp)
    (( ${#roots[@]} )) || return 0
    {
        ps -eo pid=,ppid= 2>/dev/null | awk -v r=" ${roots[*]} " '
            BEGIN {
                n = split(r, a, " ")
                for (i = 1; i <= n; i++) if (a[i] ~ /^[0-9]+$/) want[a[i]] = 1
            }
            { ppid[$1] = $2; all[$1] = 1 }
            END {
                changed = 1
                while (changed) {
                    changed = 0
                    for (p in all) if (!want[p] && want[ppid[p]]) { want[p] = 1; changed = 1 }
                }
                for (p in want) print p
            }'
        for p in $gp; do
            for t in /proc/"$p"/task/*; do
                [[ -d "$t" ]] && echo "${t##*/}"
            done
        done
    } | sort -un
    return 0
}

# True if this process ($BASHPID) is an ancestor of $1 (needed under
# kernel.yama.ptrace_scope=1, which allows non-root ptrace of descendants).
is_ancestor() {
    local cur=$1 ppid
    while [[ "$cur" =~ ^[0-9]+$ ]] && (( cur > 1 )); do
        (( cur == BASHPID )) && return 0
        ppid=$(awk '/^PPid:/ { print $2; exit }' "/proc/$cur/status" 2>/dev/null) || return 1
        [[ "$ppid" == "$cur" ]] && return 1
        cur=$ppid
    done
    return 1
}

# NVIDIA Xid lines in a kernel log (on stdin) that belong to the game: its
# pid= is one of the process/thread ids given (all of the session's game PID
# tree: the one that hung may have gone since), its name= is pluto's, or it
# names no process (a fault of the whole card). Another game's Xid is ignored.
# The driver's form: "NVRM: Xid (PCI:0000:01:00): 109, pid=1234, name=...".
game_xid() {
    awk -v pids=" $* " '
        match($0, /Xid \([^)]*\): [0-9]+.*/) {
            l = substr($0, RSTART, RLENGTH); p = ""
            if (match(l, /pid=[0-9]+/)) p = substr(l, RSTART + 4, RLENGTH - 4)
            if (p == "" || index(pids, " " p " ") || l ~ /name=pluto/) print l
        }'
}

# What holds the card's memory, from nvidia-smi's own table (which lists
# programs drawing on it, not only those computing as --query-compute-apps
# does): "MB type name" per program over $1 MB, the game and the desktop's
# compositor left out. Type: G graphics, C compute, C+G both, M/M+C MIG.
# PLUTO_GPU_INDEX restricts to one card on multi-GPU PCs.
card_users() {
    local idx="${PLUTO_GPU_INDEX:-}" out
    out=$(nvidia-smi ${idx:+-i "$idx"} 2>/dev/null || true)
    awk -v min="${1:-0}" '
        /^\|[[:space:]]+Processes:/ { in_proc = 1; next }
        !in_proc { next }
        /^\|[[:space:]]+[0-9]+[[:space:]]/ {
            t = 0
            for (i = 3; i <= NF - 2; i++) if ($i ~ /^(C|G|C\+G|M|M\+C)$/) { t = i; break }
            if (!t || $(NF - 1) !~ /^[0-9]+MiB$/) next
            mb = $(NF - 1) + 0; name = $(t + 1)
            for (i = t + 2; i < NF - 1; i++) name = name " " $i
            if (mb <= min || name ~ /pluto\.exe|kwin_wayland|Xwayland|gnome-shell|Xorg/) next
            n = split(name, part, /[\/\\]/)
            printf "%d %s %s\n", mb, $t, part[n]
        }' <<< "$out"
    return 0
}

# What the game is doing while its picture is frozen, written to
# <dir>/stall-<name>.txt, from outside the game (an in-game dump, patch 39,
# may hang on the very locks that froze it):
# - the card, 1 s apart: busy (a runaway on the card) or idle (a wait on
#   the CPU side);
# - each of the game's threads: CPU over 2 s, state, wait channel (one at
#   100 %: a livelock; all asleep: a deadlock);
# - the Linux stacks (eu-stack, else gdb; both need ptrace, which
#   kernel.yama.ptrace_scope controls: 0 any same-user process, 1 ancestors
#   or root, 2 root only, 3 disabled);
# - a Windows minidump of pluto.exe, <dir>/stall-<name>.dmp, by winedbg
#   (Wine's own debugger, through the Wine server; the game runs on after).
#   Read with: winedbg <dump>, then bt all.
stall_capture() {
    local dir=$1 name=$2 out pid t id now_t hex dmp scope st got_stack
    local idx="${PLUTO_GPU_INDEX:-}"
    out="$dir/stall-$name.txt"; dmp="$dir/stall-$name.dmp"
    mkdir -p "$dir"
    {
        echo "== $(date -Is): frozen picture; the game's processes: $(game_pids | tr '\n' ' ')"
        echo "== the card, 1 s apart (index, utilization %, power W, memory MB)"
        timeout 4 nvidia-smi ${idx:+-i "$idx"} --query-gpu=index,utilization.gpu,power.draw,memory.used --format=csv,noheader -l 1 2>&1 || true
        for pid in $(game_pids); do
            echo "== process $pid $(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-120)"
            local -A t0=()
            for t in /proc/"$pid"/task/*; do
                [[ -r "$t/stat" ]] || continue
                t0[${t##*/}]=$(awk '{ sub(/^.*\) /, ""); print $12 + $13 }' "$t/stat" 2>/dev/null)
            done
            sleep 2
            echo "threads by CPU over 2 s (ticks of 10 ms; 200 = one core all the time), state, wait channel, name:"
            for t in /proc/"$pid"/task/*; do
                [[ -r "$t/stat" ]] || continue
                id=${t##*/}
                now_t=$(awk '{ sub(/^.*\) /, ""); print $12 + $13 }' "$t/stat" 2>/dev/null) || continue
                [[ "$now_t" =~ ^[0-9]+$ ]] || continue
                printf '%5d %s %-24s %s\n' $(( now_t - ${t0[$id]:-$now_t} )) \
                    "$(awk '{ sub(/^.*\) /, ""); print $1 }' "$t/stat" 2>/dev/null)" "$(cat "$t/wchan" 2>/dev/null)" "$(cat "$t/comm" 2>/dev/null)"
            done | sort -rn | head -60
            echo "states: $(for t in /proc/"$pid"/task/*; do [[ -r "$t/stat" ]] && awk '{ sub(/^.*\) /, ""); print $1 }' "$t/stat" 2>/dev/null; done | sort | uniq -c | tr '\n' ' ')"
            echo "== Linux stacks of $pid"
            scope=$(cat /proc/sys/kernel/yama/ptrace_scope 2>/dev/null || echo 0)
            [[ "$scope" =~ ^[0-9]+$ ]] || scope=0
            if (( scope >= 3 )); then
                echo "not taken: kernel.yama.ptrace_scope is $scope, which disables ptrace even for root until reboot."
            elif (( scope == 2 && EUID != 0 )); then
                echo "not taken: kernel.yama.ptrace_scope is 2, which lets only root read another program's stacks."
                echo "For them now: sudo eu-stack -p $pid"
            elif (( scope == 1 && EUID != 0 )) && ! is_ancestor "$pid"; then
                echo "not taken: kernel.yama.ptrace_scope is 1, which lets only an ancestor process or root read stacks."
                echo "For them next time: sudo sysctl kernel.yama.ptrace_scope=0 (until reboot), or now: sudo eu-stack -p $pid"
            else
                got_stack=0
                if command -v eu-stack >/dev/null; then
                    timeout -k 5 60 eu-stack -p "$pid" 2>&1 | head -3000
                    st=${PIPESTATUS[0]}
                    if (( st == 0 || st == 141 )); then got_stack=1
                    else echo "eu-stack failed (status $st)"; fi
                fi
                if (( ! got_stack )) && command -v gdb >/dev/null; then
                    timeout -k 5 90 gdb -p "$pid" -batch -nx -ex "thread apply all bt 30" 2>&1 | head -3000
                    st=${PIPESTATUS[0]}
                    if (( st == 0 || st == 141 )); then got_stack=1
                    else echo "gdb failed (status $st)"; fi
                fi
                if (( ! got_stack )) && ! command -v eu-stack >/dev/null && ! command -v gdb >/dev/null; then
                    echo "not taken: neither eu-stack (elfutils) nor gdb is installed"
                fi
            fi
        done
        echo "== Windows minidump"
        hex=$(game_wine 30 winedbg --command "info proc" 2>/dev/null |
            awk "/'pluto\\.exe'/ { for (i = 1; i <= NF; i++) if (\$i ~ /^=?[0-9a-f]{8}\$/) { sub(/^=/, \"\", \$i); print \$i; exit } }")
        if [[ -z "$hex" ]]; then
            echo "not taken: winedbg did not list pluto.exe"
        else
            rm -f "$dmp"
            game_wine 120 winedbg --minidump "$dmp" "0x$hex" < /dev/null 2>&1 | tail -3
            if [[ -s "$dmp" ]]; then echo "written: $dmp ($(du -h "$dmp" | cut -f1)); read with: winedbg $dmp, then bt all"
            else echo "not written (winedbg could not attach in 120 s?)"; fi
        fi
    } > "$out" 2>&1
}

# The card's memory in MB: card_mb used, or card_mb total; nothing without a
# card or its driver. NVIDIA's from nvidia-smi (PLUTO_GPU_INDEX picks one card
# on multi-GPU PCs); without one, an AMD card's from the kernel
# (scripts/gpu-vendor.sh, experimental).
card_mb() {
    local idx="${PLUTO_GPU_INDEX:-}" out mb
    out=$(nvidia-smi ${idx:+-i "$idx"} --query-gpu="memory.$1" --format=csv,noheader,nounits 2>/dev/null || true)
    mb=$(awk '/^[[:space:]]*[0-9]+[[:space:]]*$/ { gsub(/[[:space:]]/, ""); print; exit }' <<< "$out")
    [[ -n "$mb" ]] || ! declare -F amd_card_mb >/dev/null || mb=$(amd_card_mb "$1")
    [[ -n "$mb" ]] && echo "$mb"
    return 0
}

# Whether the disk under a path spins: "1" (a hard disk), "0" (SSD/NVMe) or
# nothing when unknown (tmpfs, network, a path that does not exist).
disk_rotational() {
    local src
    src=$(findmnt -no SOURCE -T "$1" 2>/dev/null) || return 0
    src="${src%%\[*}"    # btrfs: /dev/nvme0n1p2[/@home]
    [[ "$src" == /dev/* ]] || return 0
    lsblk -ndo ROTA "$src" 2>/dev/null | tr -d ' '
    return 0
}

# Pre-launch warning threshold for free RAM (GB): PLUTO_MIN_FREE_GB if set,
# else 5/8 of total RAM clamped to [4, 20] GB (20 GB on 32+ GB PCs, 15 GB on
# 24 GB, 10 GB on 16 GB; 20 GB if total RAM cannot be read).
ram_min_free_gb() {
    if [[ -n "${PLUTO_MIN_FREE_GB:-}" && "${PLUTO_MIN_FREE_GB}" =~ ^[0-9]+$ ]]; then
        echo "$PLUTO_MIN_FREE_GB"
        return 0
    fi
    local total=${1:-}
    if [[ -z "$total" ]]; then
        total=$(awk '/^MemTotal:/ {printf "%d", $2 / 1048576}' /proc/meminfo 2>/dev/null || echo 0)
    fi
    if [[ ! "$total" =~ ^[1-9][0-9]*$ ]]; then
        echo 20
        return 0
    fi
    local min=$(( total * 5 / 8 ))
    (( min > 20 )) && min=20
    (( min < 4 )) && min=4
    echo "$min"
}

# Pre-launch warning threshold for card memory already in use (MB):
# PLUTO_MAX_CARD_USED_MB if set, else 20 % of total card memory with a 1536 MB
# floor (desktop alone is ~1300 MB; 2457 MB on 12 GB, 3276 MB on 16 GB,
# 2560 MB if total VRAM cannot be read).
vram_max_used_mb() {
    if [[ -n "${PLUTO_MAX_CARD_USED_MB:-}" && "${PLUTO_MAX_CARD_USED_MB}" =~ ^[0-9]+$ ]]; then
        echo "$PLUTO_MAX_CARD_USED_MB"
        return 0
    fi
    local total=${1:-}
    if [[ -z "$total" ]]; then
        total=$(card_mb total)
    fi
    if [[ ! "$total" =~ ^[1-9][0-9]*$ ]]; then
        echo 2560
        return 0
    fi
    local max=$(( total / 5 ))
    (( max < 1536 )) && max=1536
    echo "$max"
}

# The kernel log since a time (seconds since the epoch), for the NVIDIA
# driver's messages (NVRM: ...). It needs the right to read the journal
# (on CachyOS: the user's group wheel or systemd-journal); without it this
# prints nothing, which setup.sh says.
kernel_log_since() {
    journalctl -k --since "@$1" --no-pager 2>/dev/null
    return 0  # an unreadable journal is not a failure (callers run with pipefail)
}

# A DLL's file version ("10.0.17134.12"), read from its version resource.
dll_version() {
    python3 -I -c '
import re, sys
data = open(sys.argv[1], "rb").read()
key = "FileVersion".encode("utf-16-le")
at = data.find(key)
if at < 0:
    sys.exit(1)
text = data[at + len(key):at + len(key) + 200].decode("utf-16-le", "ignore")
m = re.search(r"(\d+\.\d+\.\d+(?:\.\d+)?)", text)
print(m.group(1) if m else "")
' "$1" 2>/dev/null
}

# Whether a d3dcompiler_47.dll is new enough (10.0 or later: the Windows 8.1
# copy, 6.3.9600, has no cs_5_1 and the world renders black).
dll_ok() {
    local v
    v=$(dll_version "$1") || return 1
    [[ "${v%%.*}" =~ ^[0-9]+$ ]] && (( ${v%%.*} >= 10 ))
}

# The oldest kernel known good for the game. 7.3.4 is the tested configuration
# (every 2026-12-02 arm); 7.3.5 has unverified PAGEMAP_SCAN / userfaultfd
# fixes that we benefit from but do not require. kernel_ok: true when the
# running kernel (or $1) is at least that.
kernel_min="7.3.4"
kernel_ok() {
    local v="${1:-$(uname -r)}"
    v="${v%%-*}"
    [[ "$(printf '%s\n%s\n' "$kernel_min" "$v" | sort -V | head -1)" == "$kernel_min" ]]
}
