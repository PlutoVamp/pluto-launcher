#!/usr/bin/env bash
# cache_doctor.sh — read-only, offline report of the three caches a Pluto
# launch reads, so a tester is never surprised by a cold shader/pipeline cache.
#
#   scripts/cache_doctor.sh            human report
#   scripts/cache_doctor.sh --json     machine report (schema pluto.cache_doctor/1)
#   scripts/cache_doctor.sh --self-test
#
# The three caches (paths resolved the way run.sh/play.sh resolve them —
# scripts/config.sh, scripts/proton-run.sh, scripts/cache-hit-probe.sh):
#   1. nvidia        the NVIDIA driver's compiled-pipeline cache
#                    (config.sh: nv_cache_dir; files under GLCache/), the one
#                    whose loss re-makes every pipeline at 3-4 fps;
#   2. pluto_pipelines  the runtime's own book under PLUTO_CACHE_DIR (Z:/C:
#                    mapped as in cache-hit-probe.sh, else the prefix's
#                    .../AppData/Local/pluto/cache): pipelines/warm-done.txt,
#                    known-*.bin, host-pipelines.bin;
#   3. vkd3d         vkd3d-proton's pipeline cache (proton-run.sh:
#                    VKD3D_SHADER_CACHE_PATH, else <prefix>/vkd3d-cache).
#
# The warm canary (patch 40, 40-warm-canary-fingerprint.patch) is the
# runtime's own verdict on the driver cache: it probes up to
# PLUTO_WARM_CANARY "done" pipelines and prints
#   "warm canary: N checked, S slow (>=T ms), median M ms (cache warm)"
# or "... ; driver cache missed, dropping <fingerprint> from warm-done.txt".
# play.sh keeps the whole warm output in $PLUTO_STATE_DIR/warm.log; this tool
# reads the newest such line from the state logs. Nothing here runs the game,
# a warm, or any GPU work, and nothing is written to the real caches: every
# access is a stat, a directory read or a file read.
#
# Verdicts, per cache and for the next launch overall:
#   COLD     the cache is missing/empty, or the repo's own records say it was
#            lost or built under something else (play.sh's pluto-warm.mb
#            size note; a driver-id mismatch when one is given via
#            PLUTO_CACHE_DOCTOR_DRIVER; the canary's "driver cache missed");
#   HOT      present and confirmed warm (a "cache warm" canary verdict, or a
#            driver-id match);
#   UNKNOWN  present but unconfirmed: no canary verdict on record, and the
#            GLCache driver id is an opaque hash with no offline record of
#            the running driver's id (a driver change cannot be ruled out).
# The prepared base's patch-set hash (scripts/base.sh: <tree>/.prepared) and
# the vkd3d-proton tag (config.sh: vkd3d_version_tag) do shape the warm
# fingerprint, but nothing in the caches records which one warmed them; the
# canary is the only offline-visible check for those.
#
# Self-test fixtures live under mktemp (never the real caches) and are pointed
# at through env overrides this tool adds:
#   PLUTO_CACHE_DOCTOR_ROOT    read all three caches, the state logs and the
#                              driver id from <root>/nvidia, <root>/pluto-cache,
#                              <root>/vkd3d-cache, <root>/state and, if present,
#                              <root>/driver-id;
#   PLUTO_CACHE_DOCTOR_DRIVER  the current driver's GLCache id (the value the
#                              cache path component is compared against).
#
# Exit 0 always, whatever the caches say; 2 only on bad usage. --self-test
# exits 1 if an assertion fails.
set -u

SCRIPT_PATH=${BASH_SOURCE[0]}
ROOT="$(cd "$(dirname "$SCRIPT_PATH")/.." && pwd)"
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"   # nv_cache_dir, PLUTO_STATE_DIR, PLUTO_DATA, proton_prefix

MODE=text
MODE_FLAGS=0
usage() {
    cat <<'EOF'
usage: scripts/cache_doctor.sh [--json | --self-test]

  --json        machine report, schema pluto.cache_doctor/1
  --self-test   build hot / wiped / driver-bumped fixtures under mktemp and
                assert the HOT / COLD / COLD predictions

Read-only. Never writes the real caches; never runs the game or a warm.
Env overrides: PLUTO_CACHE_DOCTOR_ROOT, PLUTO_CACHE_DOCTOR_DRIVER (see header).
EOF
}
while [[ $# -gt 0 ]]; do
    case "$1" in
        --json) MODE=json; MODE_FLAGS=$(( MODE_FLAGS + 1 )) ;;
        --self-test) MODE=selftest; MODE_FLAGS=$(( MODE_FLAGS + 1 )) ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
# The two modes print different things; a combination is bad usage.
(( MODE_FLAGS <= 1 )) || { usage >&2; exit 2; }

NOW_EPOCH=$(date -u +%s)
NOW_ISO=$(date -u -d "@$NOW_EPOCH" +%Y-%m-%dT%H:%M:%SZ)
UNRESOLVED=()

# ---------------------------------------------------------------- helpers --
iso_of() {  # epoch (integer seconds) -> ISO, or "" for 0/empty
    local e=${1%%.*}
    [[ "$e" =~ ^[0-9]+$ ]] || return 0
    (( e > 0 )) || return 0
    date -u -d "@$e" +%Y-%m-%dT%H:%M:%SZ
}
age_of() {  # epoch -> "3 h ago" style, or "" for 0/empty
    local e=${1%%.*}
    [[ "$e" =~ ^[0-9]+$ ]] || return 0
    (( e > 0 )) || return 0
    local s=$(( NOW_EPOCH - e )) d h
    (( s < 0 )) && s=0
    d=$(( s / 86400 )); h=$(( (s % 86400) / 3600 ))
    if (( d >= 2 )); then printf '%d d ago' "$d"
    elif (( d >= 1 )); then printf '%d d %d h ago' "$d" "$h"
    elif (( h >= 1 )); then printf '%d h ago' "$h"
    else printf '%d min ago' "$(( s / 60 ))"; fi
}
human() {  # bytes -> "14.3 GiB" / "812 MiB" / "40 B"
    awk -v b="$1" 'BEGIN {
        if (b >= 1073741824) printf "%.1f GiB", b / 1073741824
        else if (b >= 1048576) printf "%.0f MiB", b / 1048576
        else if (b >= 1024) printf "%.0f KiB", b / 1024
        else printf "%d B", b
    }'
}
json_str() {  # $1 -> a JSON string literal (never fails)
    local s=${1:-}
    s=${s//\\/\\\\}; s=${s//\"/\\\"}
    s=${s//$'\r'/\\r}; s=${s//$'\n'/\\n}; s=${s//$'\t'/\\t}
    printf '"%s"' "$s"
}
# One metadata walk: "files bytes newest_epoch" of every regular file below $1.
tree_stats() {
    nice -n 10 find "$1" -type f -printf '%s %T@\n' 2>/dev/null |
        awk '{ n++; b += $1; if ($2 > m) m = $2 } END { printf "%d %d %d\n", n + 0, b + 0, int(m + 0.5) }'
}

# ------------------------------------------------- where everything lives --
FIXTURE_ROOT=${PLUTO_CACHE_DOCTOR_ROOT:-}
DRIVER_ID_OVERRIDE=${PLUTO_CACHE_DOCTOR_DRIVER:-}
if [[ -n "$FIXTURE_ROOT" && -z "$DRIVER_ID_OVERRIDE" && -f "$FIXTURE_ROOT/driver-id" ]]; then
    DRIVER_ID_OVERRIDE=$(tr -d '[:space:]' < "$FIXTURE_ROOT/driver-id" 2>/dev/null || true)
fi

if [[ -n "$FIXTURE_ROOT" ]]; then
    NV_DIR="$FIXTURE_ROOT/nvidia"
    NV_SOURCE="PLUTO_CACHE_DOCTOR_ROOT/nvidia"
    PLUTO_CACHE_DIR_RESOLVED="$FIXTURE_ROOT/pluto-cache"
    PLUTO_SOURCE="PLUTO_CACHE_DOCTOR_ROOT/pluto-cache"
    VKD3D_DIR="$FIXTURE_ROOT/vkd3d-cache"
    VKD3D_SOURCE="PLUTO_CACHE_DOCTOR_ROOT/vkd3d-cache"
    STATE_DIR="$FIXTURE_ROOT/state"
else
    # config.sh's nv_cache_dir honours __GL_SHADER_DISK_CACHE_PATH, then
    # PLUTO_NV_CACHE, then the default — the same order run.sh's export uses.
    NV_DIR=$nv_cache_dir
    if [[ -n "${__GL_SHADER_DISK_CACHE_PATH:-}" ]]; then
        NV_SOURCE="__GL_SHADER_DISK_CACHE_PATH"
    elif [[ -n "${PLUTO_NV_CACHE:-}" ]]; then
        NV_SOURCE="PLUTO_NV_CACHE"
    else
        NV_SOURCE="config.sh default (\$XDG_CACHE_HOME/pluto-launcher/nvidia)"
    fi
    # The runtime's own cache dir, as cache-hit-probe.sh resolves it:
    # PLUTO_CACHE_DIR (Z: = host root, C: = the prefix's drive_c), else the
    # first .../AppData/Local/pluto/cache under the Proton prefix.
    prefix_dir=$(proton_prefix)
    PLUTO_SOURCE="prefix default (<prefix>/pfx/drive_c/users/*/AppData/Local/pluto/cache)"
    if [[ -n "${PLUTO_CACHE_DIR:-}" ]]; then
        PLUTO_CACHE_DIR_RESOLVED=$PLUTO_CACHE_DIR
        PLUTO_SOURCE="PLUTO_CACHE_DIR"
        case "${PLUTO_CACHE_DIR_RESOLVED:0:2}" in
            [Zz]:) PLUTO_CACHE_DIR_RESOLVED="/${PLUTO_CACHE_DIR_RESOLVED:2}"; PLUTO_CACHE_DIR_RESOLVED=${PLUTO_CACHE_DIR_RESOLVED//\\//} ;;
            [Cc]:) PLUTO_CACHE_DIR_RESOLVED="$prefix_dir/pfx/drive_c/${PLUTO_CACHE_DIR_RESOLVED:2}"; PLUTO_CACHE_DIR_RESOLVED=${PLUTO_CACHE_DIR_RESOLVED//\\//} ;;
        esac
    else
        PLUTO_CACHE_DIR_RESOLVED=""
        for local_candidate in "$prefix_dir"/pfx/drive_c/users/*/AppData/Local/pluto/cache; do
            [[ -d "$local_candidate" ]] && { PLUTO_CACHE_DIR_RESOLVED=$local_candidate; break; }
        done
        if [[ -z "$PLUTO_CACHE_DIR_RESOLVED" ]]; then
            # Nothing exists yet: show where it would be, and say so.
            PLUTO_CACHE_DIR_RESOLVED="$prefix_dir/pfx/drive_c/users/*/AppData/Local/pluto/cache"
            UNRESOLVED+=("pluto_pipelines: no PLUTO_CACHE_DIR and no match under <prefix>/pfx/drive_c/users/*/AppData/Local/pluto/cache (the runtime has never written its cache, or the prefix moved)")
        fi
    fi
    # proton-run.sh: VKD3D_SHADER_CACHE_PATH, else <prefix>/vkd3d-cache.
    if [[ -n "${VKD3D_SHADER_CACHE_PATH:-}" ]]; then
        VKD3D_DIR=$VKD3D_SHADER_CACHE_PATH
        VKD3D_SOURCE="VKD3D_SHADER_CACHE_PATH"
    else
        VKD3D_DIR="$prefix_dir/vkd3d-cache"
        VKD3D_SOURCE="proton-run.sh default (<prefix>/vkd3d-cache)"
    fi
    STATE_DIR=$PLUTO_STATE_DIR
fi

# The running driver's version, for the report only: the GLCache id is an
# opaque hash, so a driver-version comparison is only possible through the
# canary — unless a fixture/self-test hands us the id to compare.
DRIVER_VERSION=""
DRIVER_VERSION_SOURCE=""
if [[ -n "$DRIVER_ID_OVERRIDE" ]]; then
    DRIVER_VERSION_SOURCE="PLUTO_CACHE_DOCTOR_DRIVER (fixture)"
elif [[ -r /proc/driver/nvidia/version ]]; then
    # "NVRM version: NVIDIA UNIX ... Kernel Module [for x86_64]  620.85.02 ...":
    # the first dotted-number token on the line is the driver version.
    DRIVER_VERSION=$(awk '{ for (i = 1; i <= NF; i++) if ($i ~ /^[0-9]+\.[0-9]+(\.[0-9]+)?$/) { print $i; exit } }' \
        /proc/driver/nvidia/version)
    [[ -n "$DRIVER_VERSION" ]] && DRIVER_VERSION_SOURCE="/proc/driver/nvidia/version"
fi
if [[ -z "$DRIVER_VERSION" && -z "$DRIVER_ID_OVERRIDE" ]]; then
    DRIVER_VERSION=$(nice -n 10 nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1 | tr -d ' ')
    [[ -n "$DRIVER_VERSION" ]] && DRIVER_VERSION_SOURCE="nvidia-smi"
fi

# ------------------------------------------------------------- cache facts --
# 1. NVIDIA driver cache.
nv_exists=0; nv_files=0; nv_bytes=0; nv_newest=0
nv_gl_exists=0; nv_app_files=0; nv_app_bytes=0
nv_driver_ids=""; nv_warm_note=""
if [[ -d "$NV_DIR" ]]; then
    nv_exists=1
    read -r nv_files nv_bytes nv_newest <<< "$(tree_stats "$NV_DIR")"
    if [[ -d "$NV_DIR/GLCache" ]]; then
        nv_gl_exists=1
        # The game's own cache files (the driver names them <app><N>.bin/.toc),
        # grouped by the driver id directory each sits under.
        nv_driver_ids=$(nice -n 10 find "$NV_DIR/GLCache" -mindepth 3 -maxdepth 3 -type f \
            \( -name 'pluto*.bin' -o -name 'pluto*.toc' \) -printf '%s %P\n' 2>/dev/null |
            awk '{ split($2, seg, "/"); id = seg[2]; n[id]++; b[id] += $1 }
                 END { for (id in n) printf "%s %d %d\n", id, n[id], b[id] }' | sort)
        nv_app_files=$(awk '{ f += $2 } END { print f + 0 }' <<< "$nv_driver_ids")
        nv_app_bytes=$(awk '{ b += $3 } END { print b + 0 }' <<< "$nv_driver_ids")
    fi
    if [[ -f "$NV_DIR/pluto-warm.mb" ]]; then
        nv_warm_note=$(tr -cd '0-9' < "$NV_DIR/pluto-warm.mb" 2>/dev/null || true)
    fi
fi
nv_mb=$(( nv_app_bytes / 1048576 ))

# 2. Pluto's own pipeline cache (the book).
pp_exists=0; pp_files=0; pp_bytes=0; pp_newest=0
pp_pipelines_exists=0; pp_entries=0; pp_fps=""; pp_fp_count=0; pp_shaders_exists=0
if [[ -d "$PLUTO_CACHE_DIR_RESOLVED" && "$PLUTO_CACHE_DIR_RESOLVED" != *'*'* ]]; then
    pp_exists=1
    read -r pp_files pp_bytes pp_newest <<< "$(tree_stats "$PLUTO_CACHE_DIR_RESOLVED")"
    if [[ -d "$PLUTO_CACHE_DIR_RESOLVED/pipelines" ]]; then
        pp_pipelines_exists=1
        if [[ -f "$PLUTO_CACHE_DIR_RESOLVED/pipelines/warm-done.txt" ]]; then
            pp_entries=$(wc -l < "$PLUTO_CACHE_DIR_RESOLVED/pipelines/warm-done.txt" 2>/dev/null)
            pp_entries=${pp_entries// /}
            pp_fps=$(awk '{ print $1 }' "$PLUTO_CACHE_DIR_RESOLVED/pipelines/warm-done.txt" 2>/dev/null | sort -u | head -2 | paste -sd, -)
            pp_fp_count=$(awk '{ print $1 }' "$PLUTO_CACHE_DIR_RESOLVED/pipelines/warm-done.txt" 2>/dev/null | sort -u | wc -l)
        fi
    fi
    [[ -d "$PLUTO_CACHE_DIR_RESOLVED/shaders" ]] && pp_shaders_exists=1
fi

# 3. vkd3d-proton cache.
vk_exists=0; vk_files=0; vk_bytes=0; vk_newest=0
if [[ -d "$VKD3D_DIR" ]]; then
    vk_exists=1
    read -r vk_files vk_bytes vk_newest <<< "$(tree_stats "$VKD3D_DIR")"
fi

# -------------------------------------------------------- warm canary line --
# The canary runs in a warm; play.sh keeps the warm's whole output in
# warm.log, and gate/probe runs also land in play*.log. Newest log wins.
canary_verdict="none"; canary_line=""; canary_log=""; canary_mtime=0
if [[ -d "$STATE_DIR" ]]; then
    best=0
    for f in warm.log play.log play.prev.log play.raw.log play.prev.raw.log; do
        [[ -f "$STATE_DIR/$f" ]] || continue
        hit=$(grep -F 'warm canary:' "$STATE_DIR/$f" 2>/dev/null | tail -1)
        [[ -n "$hit" ]] || continue
        mt=$(stat -c %Y "$STATE_DIR/$f" 2>/dev/null || echo 0)
        if (( mt > best )); then
            best=$mt; canary_log="$STATE_DIR/$f"; canary_line=$hit; canary_mtime=$mt
        fi
    done
    if [[ -n "$canary_line" ]]; then
        if grep -Fq 'driver cache missed' <<< "$canary_line"; then
            canary_verdict="missed"
        elif grep -Fq '(cache warm)' <<< "$canary_line"; then
            canary_verdict="warm"
        else
            canary_verdict="other"
        fi
    fi
fi

# --------------------------------------------------------------- verdicts --
NV_VERDICT="UNKNOWN"; NV_REASONS=()
if (( ! nv_exists )); then
    NV_VERDICT="COLD"; NV_REASONS+=("cache directory missing: the driver compiles every pipeline again")
elif (( ! nv_gl_exists )); then
    NV_VERDICT="COLD"; NV_REASONS+=("no GLCache/ inside the cache dir: the driver cache is empty")
elif (( nv_app_files == 0 )); then
    NV_VERDICT="COLD"; NV_REASONS+=("empty: no pluto*.bin/.toc under GLCache")
fi
if [[ "$NV_VERDICT" != "COLD" ]]; then
    # play.sh's own lost-cache rules (nv_cache_ready), on its own records.
    if [[ -n "$nv_warm_note" && "$nv_warm_note" =~ ^[0-9]+$ ]] && (( nv_warm_note == 0 )) && (( nv_mb < 50 )); then
        NV_VERDICT="COLD"; NV_REASONS+=("new or empty: ${nv_mb} MB now, no size noted after a whole warm (pluto-warm.mb)")
    elif [[ -n "$nv_warm_note" && "$nv_warm_note" =~ ^[0-9]+$ ]] && (( nv_warm_note >= 100 )) && (( nv_mb * 2 < nv_warm_note )); then
        NV_VERDICT="COLD"; NV_REASONS+=("lost: ${nv_mb} MB now against ${nv_warm_note} MB noted after the last whole warm (pluto-warm.mb)")
    fi
fi
if [[ "$NV_VERDICT" != "COLD" && -n "$DRIVER_ID_OVERRIDE" ]]; then
    if grep -Fq "$DRIVER_ID_OVERRIDE" <<< "$nv_driver_ids"; then
        NV_VERDICT="HOT"; NV_REASONS+=("driver id ${DRIVER_ID_OVERRIDE} matches the cache's GLCache id")
    else
        NV_VERDICT="COLD"
        NV_REASONS+=("driver id differs: the cache holds [$(awk '{ printf "%s ", $1 }' <<< "$nv_driver_ids")] but the current id is ${DRIVER_ID_OVERRIDE}")
    fi
fi
if [[ "$canary_verdict" == "missed" ]]; then
    NV_VERDICT="COLD"; NV_REASONS+=("warm canary (patch 40) reported: driver cache missed")
elif [[ "$NV_VERDICT" != "COLD" && "$canary_verdict" == "warm" ]]; then
    NV_VERDICT="HOT"
    NV_REASONS+=("warm canary (patch 40) probed the driver cache $(age_of "$canary_mtime"): cache warm")
elif [[ "$NV_VERDICT" != "COLD" ]]; then
    NV_VERDICT="UNKNOWN"
    NV_REASONS+=("no warm-canary verdict on record, and the GLCache driver id is opaque: a driver or fingerprint change cannot be ruled out offline (run ./play.sh --warm to get one)")
fi

PP_VERDICT="UNKNOWN"; PP_REASONS=()
if [[ "$PLUTO_CACHE_DIR_RESOLVED" == *'*'* ]]; then
    PP_VERDICT="UNKNOWN"; PP_REASONS+=("path could not be established (see unresolved)")
elif (( ! pp_exists )); then
    PP_VERDICT="COLD"; PP_REASONS+=("cache dir missing: the runtime has no pipeline book")
elif (( ! pp_pipelines_exists )); then
    PP_VERDICT="COLD"; PP_REASONS+=("no pipelines/ book under the cache: a warm remakes everything")
elif (( pp_entries == 0 )); then
    PP_VERDICT="COLD"; PP_REASONS+=("warm-done.txt is empty or absent: nothing is recorded as made before")
elif [[ "$canary_verdict" == "missed" ]]; then
    PP_VERDICT="COLD"; PP_REASONS+=("warm canary dropped the current fingerprint's entries: the book is stale")
else
    PP_VERDICT="HOT"; PP_REASONS+=("${pp_entries} warm-done entries under ${pp_fp_count} fingerprint(s) (${pp_fps:0:16}...)")
fi

VK_VERDICT="UNKNOWN"; VK_REASONS=()
if (( ! vk_exists )); then
    VK_VERDICT="COLD"; VK_REASONS+=("missing: vkd3d-proton rebuilds its pipeline cache while the game goes")
elif (( vk_files == 0 )); then
    VK_VERDICT="COLD"; VK_REASONS+=("empty: no files under the cache dir")
else
    VK_VERDICT="HOT"; VK_REASONS+=("${vk_files} file(s), $(human "$vk_bytes")")
fi

# Overall: COLD beats UNKNOWN beats HOT.
PREDICTION="HOT"; PRED_REASONS=()
rank() { case "$1" in COLD) echo 3 ;; UNKNOWN) echo 2 ;; *) echo 1 ;; esac; }
overall() {
    local worst=1
    for v in "$NV_VERDICT" "$PP_VERDICT" "$VK_VERDICT"; do
        local r; r=$(rank "$v"); (( r > worst )) && worst=$r
    done
    case $worst in 3) echo COLD ;; 2) echo UNKNOWN ;; *) echo HOT ;; esac
}
PREDICTION=$(overall)
label_for() { case "$1" in nvidia) echo "[nvidia] " ;; pluto_pipelines) echo "[pluto] " ;; *) echo "[vkd3d] " ;; esac; }
for pair in "nvidia:$NV_VERDICT" "pluto_pipelines:$PP_VERDICT" "vkd3d:$VK_VERDICT"; do
    name=${pair%%:*}; verdict=${pair##*:}
    case $name in
        nvidia) arr=("${NV_REASONS[@]+${NV_REASONS[@]}}") ;;
        pluto_pipelines) arr=("${PP_REASONS[@]+${PP_REASONS[@]}}") ;;
        *) arr=("${VK_REASONS[@]+${VK_REASONS[@]}}") ;;
    esac
    for r in "${arr[@]+${arr[@]}}"; do PRED_REASONS+=("$(label_for "$name")$r"); done
done

# ------------------------------------------------------------------ output --
drivers_text=""
while read -r id f b; do
    [[ -n "$id" ]] || continue
    drivers_text+="${drivers_text:+  }$id ($f files, $(human "$b"))"
done <<< "$nv_driver_ids"

if [[ "$MODE" == "json" ]]; then
    printf '{\n'
    printf '  "schema": %s,\n' "$(json_str "pluto.cache_doctor/1")"
    printf '  "generated_utc": %s,\n' "$(json_str "$NOW_ISO")"
    if [[ -n "$DRIVER_ID_OVERRIDE" ]]; then
        printf '  "driver": {"version": null, "source": %s, "id_override": %s},\n' \
            "$(json_str "$DRIVER_VERSION_SOURCE")" "$(json_str "$DRIVER_ID_OVERRIDE")"
    else
        printf '  "driver": {"version": %s, "source": %s, "id_override": null},\n' \
            "$(json_str "$DRIVER_VERSION")" "$(json_str "$DRIVER_VERSION_SOURCE")"
    fi
    printf '  "caches": [\n'
    emit_cache_json() {  # name label path source exists files bytes newest detail verdict reasons
        local name=$1 label=$2 path=$3 source=$4 exists=$5 files=$6 bytes=$7 newest=$8 detail=$9 verdict=${10}
        shift 10
        printf '    {"name": %s, "label": %s,\n' "$(json_str "$name")" "$(json_str "$label")"
        printf '     "path": %s, "path_source": %s, "exists": %s,\n' "$(json_str "$path")" "$(json_str "$source")" "$exists"
        printf '     "files": %d, "bytes": %d, "newest_mtime_utc": %s,\n' "$files" "$bytes" "$(json_str "$(iso_of "$newest")")"
        printf '     "detail": {%s},\n' "$detail"
        printf '     "verdict": %s, "reasons": [' "$(json_str "$verdict")"
        local i=0 r
        for r in "$@"; do
            printf '%s\n       %s' "$([[ $i -gt 0 ]] && echo ,)" "$(json_str "$r")"
            i=1
        done
        printf '\n    ]}'
    }
    nv_detail=$(printf '"app_files": %d, "app_bytes": %d, "glcache_exists": %s, "driver_ids": [%s], "warm_mb_note": %s, "size_mb_now": %d' \
        "$nv_app_files" "$nv_app_bytes" "$nv_gl_exists" \
        "$(awk '{ printf "%s{\"id\": \"%s\", \"files\": %d, \"bytes\": %d}", sep, $1, $2, $3; sep = ", " }' <<< "$nv_driver_ids")" \
        "$( [[ -n "$nv_warm_note" ]] && echo "$nv_warm_note" || echo null)" "$nv_mb")
    pp_detail=$(printf '"pipelines_dir": %s, "warm_done_entries": %d, "warm_done_fingerprints": [%s], "shaders_dir": %s' \
        "$pp_pipelines_exists" "$pp_entries" \
        "$(awk -v fps="$pp_fps" 'BEGIN { n = split(fps, a, ","); for (i = 1; i <= n; i++) { printf "%s\"%s\"", sep, a[i]; sep = ", " } }')" \
        "$pp_shaders_exists")
    emit_cache_json nvidia "NVIDIA driver shader cache" "$NV_DIR" "$NV_SOURCE" "$nv_exists" \
        "$nv_files" "$nv_bytes" "$nv_newest" "$nv_detail" "$NV_VERDICT" \
        "${NV_REASONS[@]+${NV_REASONS[@]}}"
    printf ',\n'
    emit_cache_json pluto_pipelines "Pluto pipeline cache (the runtime's own book)" \
        "$PLUTO_CACHE_DIR_RESOLVED" "$PLUTO_SOURCE" "$pp_exists" \
        "$pp_files" "$pp_bytes" "$pp_newest" "$pp_detail" "$PP_VERDICT" \
        "${PP_REASONS[@]+${PP_REASONS[@]}}"
    printf ',\n'
    emit_cache_json vkd3d "vkd3d-proton pipeline cache" "$VKD3D_DIR" "$VKD3D_SOURCE" "$vk_exists" \
        "$vk_files" "$vk_bytes" "$vk_newest" "" "$VK_VERDICT" \
        "${VK_REASONS[@]+${VK_REASONS[@]}}"
    printf '\n  ],\n'
    printf '  "warm_canary": {"verdict": %s, "line": %s, "log": %s, "log_mtime_utc": %s},\n' \
        "$(json_str "$canary_verdict")" "$(json_str "$canary_line")" \
        "$(json_str "$canary_log")" "$(json_str "$(iso_of "$canary_mtime")")"
    printf '  "next_launch": {"prediction": %s, "reasons": [' "$(json_str "$PREDICTION")"
    i=0
    for r in "${PRED_REASONS[@]+${PRED_REASONS[@]}}"; do
        printf '%s\n    %s' "$([[ $i -gt 0 ]] && echo ,)" "$(json_str "$r")"
        i=1
    done
    printf '\n  ]},\n'
    printf '  "unresolved": ['
    i=0
    for r in "${UNRESOLVED[@]+${UNRESOLVED[@]}}"; do
        printf '%s\n    %s' "$([[ $i -gt 0 ]] && echo ,)" "$(json_str "$r")"
        i=1
    done
    printf '\n  ]}\n'
    exit 0
fi

# Human report.
if [[ "$MODE" == "text" ]]; then
    printf 'pluto cache doctor — %s (read-only; nothing is run, nothing is written)\n' "$NOW_ISO"
    if [[ -n "$DRIVER_ID_OVERRIDE" ]]; then
        printf 'driver: (fixture) GLCache id to compare: %s\n' "$DRIVER_ID_OVERRIDE"
    else
        printf 'driver: %s (from %s)\n' "${DRIVER_VERSION:-unknown}" "${DRIVER_VERSION_SOURCE:-no readable source}"
        printf 'GLCache driver id on disk: %s — opaque, no offline record maps a driver version to it;\n' "${drivers_text:-none}"
        printf 'the warm canary (patch 40) is the runtime check for a driver/fingerprint change.\n\n'
    fi
    if (( nv_exists )); then
        printf "[1/3] NVIDIA driver shader cache (the driver's compiled pipelines)\n"
        printf '    path: %s\n' "$NV_DIR"
        printf '    from: %s\n' "$NV_SOURCE"
        printf '    exists: yes\n'
        printf '    size: %s (%d bytes), %d files, newest write %s\n' \
            "$(human "$nv_bytes")" "$nv_bytes" "$nv_files" "$(iso_of "$nv_newest")"
        printf '    app files: %d pluto*.bin/.toc, %s\n' "$nv_app_files" "$(human "$nv_app_bytes")"
        printf '    driver ids: %s\n' "${drivers_text:-none}"
        if [[ -n "$nv_warm_note" && "$nv_warm_note" != "0" ]]; then
            printf '    pluto-warm.mb: %s MB noted after the last whole warm; the app files are now %d MB\n' "$nv_warm_note" "$nv_mb"
        elif [[ -n "$nv_warm_note" ]]; then
            printf '    pluto-warm.mb: 0 (no whole warm has noted the size yet); the app files are now %d MB\n' "$nv_mb"
        else
            printf '    pluto-warm.mb: absent; the app files are now %d MB\n' "$nv_mb"
        fi
    else
        printf "[1/3] NVIDIA driver shader cache (the driver's compiled pipelines)\n"
        printf '    path: %s\n' "$NV_DIR"
        printf '    from: %s\n' "$NV_SOURCE"
        printf '    exists: no\n'
    fi
    for r in "${NV_REASONS[@]+${NV_REASONS[@]}}"; do printf '    %s\n' "$r"; done
    printf '    verdict: %s\n\n' "$NV_VERDICT"

    printf "[2/3] Pluto pipeline cache (the runtime's own book)\n"
    printf '    path: %s\n' "$PLUTO_CACHE_DIR_RESOLVED"
    printf '    from: %s\n' "$PLUTO_SOURCE"
    if (( pp_exists )); then
        printf '    exists: yes\n'
        printf '    size: %s (%d bytes), %d files, newest write %s\n' \
            "$(human "$pp_bytes")" "$pp_bytes" "$pp_files" "$(iso_of "$pp_newest")"
        printf '    pipelines dir: %s; warm-done.txt: %s entries (fingerprint(s) %s); shaders dir: %s\n' \
            "$( (( pp_pipelines_exists )) && echo yes || echo no)" \
            "${pp_entries:-0}" "${pp_fps:-none}" "$( (( pp_shaders_exists )) && echo yes || echo no)"
    else
        printf '    exists: no\n'
    fi
    for r in "${PP_REASONS[@]+${PP_REASONS[@]}}"; do printf '    %s\n' "$r"; done
    printf '    verdict: %s\n\n' "$PP_VERDICT"

    printf '[3/3] vkd3d-proton pipeline cache\n'
    printf '    path: %s\n' "$VKD3D_DIR"
    printf '    from: %s\n' "$VKD3D_SOURCE"
    printf '    exists: %s\n' "$( (( vk_exists )) && echo yes || echo no)"
    if (( vk_exists )); then
        printf '    size: %s (%d bytes), %d files, newest write %s\n' \
            "$(human "$vk_bytes")" "$vk_bytes" "$vk_files" "$(iso_of "$vk_newest")"
    fi
    for r in "${VK_REASONS[@]+${VK_REASONS[@]}}"; do printf '    %s\n' "$r"; done
    printf '    verdict: %s\n\n' "$VK_VERDICT"

    printf "warm canary (patch 40, the runtime's own driver-cache probe)\n"
    if [[ -n "$canary_line" ]]; then
        printf '    verdict: %s — "%s"\n' "$canary_verdict" "$canary_line"
        printf '    source: %s (mtime %s, %s)\n' "$canary_log" "$(iso_of "$canary_mtime")" "$(age_of "$canary_mtime")"
    else
        printf '    no "warm canary:" line in any state log under %s\n' "$STATE_DIR"
    fi
    printf '\n'
    printf 'next launch prediction: %s\n' "$PREDICTION"
    for r in "${PRED_REASONS[@]+${PRED_REASONS[@]}}"; do printf '    - %s\n' "$r"; done
    if ((${#UNRESOLVED[@]})); then
        printf 'unresolved:\n'
        for r in "${UNRESOLVED[@]}"; do printf '    - %s\n' "$r"; done
    fi
    exit 0
fi

# -------------------------------------------------------------- self-test --
# Three fixture roots under mktemp: hot, wiped, driver-bumped. The report
# code above never runs with these; each case runs this script as a child
# with --json and asserts the predictions. Fixtures are created and deleted
# here only; the real caches are never touched.
self_test() {
    local rc=0
    # tmp is global on purpose: the EXIT trap below runs after this function
    # has returned, where a local would be gone (and unset under set -u).
    tmp=$(mktemp -d "${TMPDIR:-/tmp}/pluto-cache-doctor.selftest.XXXXXX") || {
        echo "self-test: FAIL: mktemp failed" >&2
        return 1
    }
    trap 'rm -rf "$tmp"' EXIT

    local canary_warm='warm canary: 18 checked, 0 slow (>=15 ms), median 2.9 ms (cache warm)'
    local fid=aa11223344556677 fid2=bb22334455667788
    local drv=0f1e2d3c4b5a6978

    # <root> <driver-id> <note-mb|-> <canary|-> <vkd3d|no>
    build_fixture() {
        local root=$1 driver=$2 note=$3 canary=$4 vkd3d=$5 gl f
        gl="$root/nvidia/GLCache/0123456789abcdef/$driver"
        mkdir -p "$gl" "$root/pluto-cache/pipelines" "$root/pluto-cache/shaders" "$root/state"
        for f in 1 2 3; do truncate -s 8388608 "$gl/pluto$f.bin"; done
        truncate -s 4096 "$gl/pluto.toc"
        [[ "$note" != "-" ]] && printf '%s\n' "$note" > "$root/nvidia/pluto-warm.mb"
        # Two fingerprints on purpose: the JSON fingerprints array needs its
        # comma separator exercised, not just the single-fingerprint case.
        printf '%s key-one\n%s key-two\n%s key-three\n' "$fid" "$fid" "$fid2" > "$root/pluto-cache/pipelines/warm-done.txt"
        truncate -s 1048576 "$root/pluto-cache/pipelines/host-pipelines.bin"
        truncate -s 262144 "$root/pluto-cache/shaders/known-00.bin"
        if [[ "$vkd3d" == yes ]]; then
            mkdir -p "$root/vkd3d-cache"
            truncate -s 4194304 "$root/vkd3d-cache/vkd3d-proton.cache"
        fi
        if [[ "$canary" != "-" ]]; then
            printf '%s\n' "$canary" > "$root/state/warm.log"
        fi
    }

    build_fixture "$tmp/hot"    "$drv" 24 "$canary_warm" yes
    build_fixture "$tmp/bumped" "$drv" 24 "$canary_warm" yes
    # wiped: every cache gone or empty — empty GLCache, no size note, no
    # canary log, an empty warm-done book, no vkd3d cache at all.
    mkdir -p "$tmp/wiped/nvidia/GLCache" "$tmp/wiped/pluto-cache/pipelines"
    : > "$tmp/wiped/pluto-cache/pipelines/warm-done.txt"

    run_json() {  # $1 root, $2 driver override (may be empty) -> json on stdout
        if [[ -n "$2" ]]; then
            PLUTO_CACHE_DOCTOR_ROOT="$1" PLUTO_CACHE_DOCTOR_DRIVER="$2" bash "$SCRIPT_PATH" --json
        else
            PLUTO_CACHE_DOCTOR_ROOT="$1" bash "$SCRIPT_PATH" --json
        fi
    }
    get() {  # $1 root, $2 driver, $3 python expression over d
        run_json "$1" "$2" | python3 -c "
import json, sys
d = json.load(sys.stdin)
print($3)
" 2>/dev/null
    }
    expect() {  # desc want got
        if [[ "$2" == "$3" ]]; then
            printf 'self-test: %s -> %s ok\n' "$1" "$2"
        else
            printf 'self-test: FAIL: %s: expected %s, got %s\n' "$1" "$2" "${3:-<empty>}" >&2
            rc=1
        fi
    }

    local out st
    out=$(run_json "$tmp/hot" "$drv"); st=$?
    expect "exit status (hot)" 0 "$st"
    expect "hot fixture prediction" HOT "$(get "$tmp/hot" "$drv" 'd["next_launch"]["prediction"]')"
    expect "hot fixture nvidia verdict" HOT "$(get "$tmp/hot" "$drv" '[c for c in d["caches"] if c["name"]=="nvidia"][0]["verdict"]')"
    expect "hot fixture canary verdict" warm "$(get "$tmp/hot" "$drv" 'd["warm_canary"]["verdict"]')"
    expect "hot fixture pluto verdict" HOT "$(get "$tmp/hot" "$drv" '[c for c in d["caches"] if c["name"]=="pluto_pipelines"][0]["verdict"]')"
    expect "hot fixture vkd3d verdict" HOT "$(get "$tmp/hot" "$drv" '[c for c in d["caches"] if c["name"]=="vkd3d"][0]["verdict"]')"
    expect "hot fixture fingerprints parse" "aa11223344556677 bb22334455667788" \
        "$(get "$tmp/hot" "$drv" '" ".join([c for c in d["caches"] if c["name"]=="pluto_pipelines"][0]["detail"]["warm_done_fingerprints"])')"
    [[ -n "$out" ]] || { printf 'self-test: FAIL: hot fixture produced no output\n' >&2; rc=1; }

    out=$(run_json "$tmp/wiped" ""); st=$?
    expect "exit status (wiped)" 0 "$st"
    expect "wiped fixture prediction" COLD "$(get "$tmp/wiped" "" 'd["next_launch"]["prediction"]')"
    expect "wiped fixture nvidia verdict" COLD "$(get "$tmp/wiped" "" '[c for c in d["caches"] if c["name"]=="nvidia"][0]["verdict"]')"
    expect "wiped fixture pluto verdict" COLD "$(get "$tmp/wiped" "" '[c for c in d["caches"] if c["name"]=="pluto_pipelines"][0]["verdict"]')"
    expect "wiped fixture vkd3d verdict" COLD "$(get "$tmp/wiped" "" '[c for c in d["caches"] if c["name"]=="vkd3d"][0]["verdict"]')"
    expect "wiped fixture canary verdict" none "$(get "$tmp/wiped" "" 'd["warm_canary"]["verdict"]')"

    out=$(run_json "$tmp/bumped" "deadbeefcafe0123"); st=$?
    expect "exit status (driver-bumped)" 0 "$st"
    expect "driver-bumped prediction" COLD "$(get "$tmp/bumped" "deadbeefcafe0123" 'd["next_launch"]["prediction"]')"
    expect "driver-bumped nvidia verdict" COLD "$(get "$tmp/bumped" "deadbeefcafe0123" '[c for c in d["caches"] if c["name"]=="nvidia"][0]["verdict"]')"
    expect "driver-bumped reason mentions the id" 1 \
        "$(get "$tmp/bumped" "deadbeefcafe0123" 'int(any("driver id differs" in r for r in [c for c in d["caches"] if c["name"]=="nvidia"][0]["reasons"]))')"

    bash "$SCRIPT_PATH" --bogus >/dev/null 2>&1; st=$?
    expect "bad usage exit" 2 "$st"

    if (( rc == 0 )); then
        printf 'self-test: PASS (hot / wiped / driver-bumped fixtures, 3 predictions)\n'
    else
        printf 'self-test: FAIL\n' >&2
    fi
    return "$rc"
}

if [[ "$MODE" == "selftest" ]]; then
    self_test
    exit $?
fi
exit 0
