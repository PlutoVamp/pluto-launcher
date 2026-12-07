#!/usr/bin/env bash
# NVIDIA GLCache sharding (2026-12-01). The driver stores a 32-bit .toc per
# <app><N>.bin, so a .bin >= 3.5 GiB can wrap and re-make pipelines. A warm is
# split across named shards; the game reads every finished shard read-only and
# keeps one small writable live cache. The `;` list was verified with a short
# GLX probe (strace showed the driver opening each named .toc).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"
CACHE_DIR="$nv_cache_dir/GLCache"
MANIFEST="$nv_cache_dir/pluto-shards"
MAX_BYTES=3758096384   # 3.5 GiB

valid_name() { [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]]; }
app_name() { printf 'pluto-%s\n' "$1"; }

# Both files matter: doctor.sh checks .toc too, and a .toc near the cap has
# the same 32-bit lookup hazard as its .bin.
big_file() {
    find "$CACHE_DIR" -type f \( -name '*.bin' -o -name '*.toc' \) -printf '%s %p\n' 2>/dev/null |
        awk -v max="$MAX_BYTES" '$1 >= max { printf "%.2f %s\n", $1 / 1073741824, $2; exit }' || true
}
unregister() {
    local name=$1 tmp="$MANIFEST.tmp.$$"
    [[ -r "$MANIFEST" ]] || return 0
    grep -v -Fx "$name" "$MANIFEST" > "$tmp" || true
    mv -f "$tmp" "$MANIFEST"
}
# Rust warm writes each rolled name here as soon as it is used, so an aborted
# warm still leaves a trace. The launcher must discard those files.
WARM_LIST="$CACHE_DIR/pluto-warm-shards.txt"
# The manifest stores bare short names, but the driver's read-only list must
# contain the actual app names (pluto-<name>), or the .toc lookups miss.
app_names_except() {
    local skip=${1:-}
    [[ -r "$MANIFEST" ]] || return 0
    awk -v skip="$skip" 'NF && !seen[$0]++ && $0 != skip { print }' "$MANIFEST" |
        while IFS= read -r short; do app_name "$short"; done |
        paste -sd';' - 2>/dev/null || true
}
shard_count() {
    [[ -r "$MANIFEST" ]] || { echo 0; return; }
    awk 'NF && !seen[$0]++ { n++ } END { print n+0 }' "$MANIFEST"
}
discard_files() {
    local name=$1 app
    valid_name "$name" || return 2
    app=$(app_name "$name")
    find "$CACHE_DIR" -type f -name "${app}[0-9]*.[bt]*" -delete 2>/dev/null || true
    unregister "$name"
}

case "${1:-}" in
    check)
        big=$(big_file)
        if [[ -n "$big" ]]; then
            echo "glcache-shard: FAIL: a GLCache .bin is ${big% *} GiB (>= 3.5 GiB)" >&2
            exit 1
        fi
        echo "glcache-shard: every .bin is below 3.5 GiB"
        ;;
    rotate)
        # Hard stop/rotate: the cache is disposable (only compile time).
        bad=$(big_file)
        [[ -n "$bad" ]] || { echo "glcache-shard: nothing to rotate" >&2; exit 1; }
        dest="${nv_cache_dir}/GLCache.oversize-$(date -u +%Y%m%dT%H%M%S%NZ)"
        mv "$CACHE_DIR" "$dest"
        : > "$MANIFEST"
        echo "glcache-shard: moved the oversize cache aside to $dest; rerun the launcher" >&2
        ;;
    list)
        # An optional bare shard name is left out: it is the writable cache of
        # this launch, and a name must not be both writable and read-only.
        app_names_except "${2:-}"
        ;;
    begin)
        name=${2:?begin needs a shard name}
        valid_name "$name" || { echo "glcache-shard: bad shard name '$name'" >&2; exit 2; }
        big=$(big_file)
        [[ -z "$big" ]] || { echo "glcache-shard: oversize cache: $big GiB; rotate first" >&2; exit 1; }
        # A previous warm may have been killed before done-list: drop files for
        # names it wrote but never registered.
        if [[ -r "$WARM_LIST" && -r "$MANIFEST" ]]; then
            while IFS= read -r stale; do
                valid_name "$stale" || continue
                grep -Fxq "$stale" "$MANIFEST" || discard_files "$stale"
            done < "$WARM_LIST"
        fi
        count=$(shard_count)
        # At the cap, evict the oldest shard instead of refusing. The driver cache
        # is disposable (compile time only), and refusing here failed every warm
        # after the fifth session: no new shard could be registered, so each run
        # re-made the whole pipeline set. Evicting keeps the newest shards live.
        while (( count >= 5 )); do
            oldest=$(head -n 1 "$MANIFEST" 2>/dev/null || true)
            [[ -n "$oldest" ]] || break
            if valid_name "$oldest"; then
                discard_files "$oldest"
                echo "glcache-shard: 5 shards registered; discarded the oldest ($oldest)" >&2
            else
                unregister "$oldest"
                echo "glcache-shard: dropped bad manifest entry '$oldest'" >&2
            fi
            count=$(shard_count)
        done
        (( count < 5 )) || { echo "glcache-shard: $count registered shards (max 5); cannot begin" >&2; exit 1; }
        # Do NOT register here: a failed or partial warm must never become a
        # read-only shard. done/abort decide after the warm exits.
        printf 'export __GL_SHADER_DISK_CACHE_APP_NAME=%q\n' "$(app_name "$name")"
        others=$(app_names_except "$name")
        if [[ -n "$others" ]]; then
            printf 'export __GL_SHADER_DISK_CACHE_READ_ONLY_APP_NAME=%q\n' "$others"
        else
            printf 'unset __GL_SHADER_DISK_CACHE_READ_ONLY_APP_NAME\n'
        fi
        ;;
    current)
        # The shard a new warm should continue: the last registered one, unless
        # its files are already close to the driver's 3.5 GiB cap. Reusing a
        # shard is what keeps the cache across launches; a fresh name every
        # launch filled the five slots and forced the oldest cache out.
        max_mb=${2:-3072}
        [[ -r "$MANIFEST" ]] || exit 0
        last=$(awk 'NF' "$MANIFEST" | tail -n 1)
        [[ -n "$last" ]] && valid_name "$last" || exit 0
        app=$(app_name "$last")
        too_big=$(find "$CACHE_DIR" -type f -name "${app}[0-9]*.[bt]*" -printf '%s\n' 2>/dev/null |
            awk -v max="$((max_mb * 1048576))" '$1 >= max { print "yes"; exit }' || true)
        # Both halves must be there and non-empty: a truncated .bin or an empty
        # .toc makes the driver re-make everything (and can fail to open), so
        # such a shard is not chosen as the writable cache; the base name is.
        usable=$(find "$CACHE_DIR" -type f -name "${app}[0-9]*.bin" -size +0c -print -quit 2>/dev/null || true)
        toc=$(find "$CACHE_DIR" -type f -name "${app}[0-9]*.toc" -size +0c -print -quit 2>/dev/null || true)
        [[ -z "$too_big" && -n "$usable" && -n "$toc" ]] && printf '%s\n' "$last"
        ;;
    done)
        name=${2:?done needs a shard name}
        valid_name "$name" || { echo "glcache-shard: bad shard name '$name'" >&2; exit 2; }
        app=$(app_name "$name")        big=$(find "$CACHE_DIR" -type f -name "${app}[0-9]*.[bt]*" -printf '%s %p\n' 2>/dev/null |
            awk -v max="$MAX_BYTES" '$1 >= max { printf "%.2f %s\n", $1 / 1073741824, $2; exit }' || true)
        made=$(find "$CACHE_DIR" -type f -name "${app}[0-9]*.bin" -print -quit 2>/dev/null || true)
        if [[ -n "$big" || -z "$made" ]]; then
            unregister "$name"
            [[ -z "$big" ]] || echo "glcache-shard: shard $name is ${big% *} GiB (>= 3.5 GiB)" >&2
            [[ -n "$made" ]] || echo "glcache-shard: shard $name made no .bin; not registering it" >&2
            exit 1
        fi
        count=$(shard_count)
        grep -Fxq "$name" "$MANIFEST" 2>/dev/null && count=$(( count - 1 ))
        if (( count >= 5 )); then
            discard_files "$name"
            echo "glcache-shard: 5 shards already registered; discarded $name" >&2
            exit 1
        fi
        touch "$MANIFEST"
        grep -Fxq "$name" "$MANIFEST" || printf '%s\n' "$name" >> "$MANIFEST"
        echo "glcache-shard: shard $name registered ($( "$0" list))" >&2
        ;;
    done-list)
        # Register every completed shard from the Rust warm list (max 5).
        [[ -r "$WARM_LIST" ]] || { echo "glcache-shard: no $WARM_LIST" >&2; exit 1; }
        while IFS= read -r name; do
            [[ -n "$name" ]] || continue
            valid_name "$name" || { echo "glcache-shard: bad name '$name' in warm list" >&2; exit 2; }
            "$0" 'done' "$name" || exit $?
        done < "$WARM_LIST"
        ;;
    discard)
        name=${2:?discard needs a shard name}
        discard_files "$name"
        echo "glcache-shard: discarded files and registration for $name" >&2
        ;;
    abort)
        name=${2:?abort needs a shard name}
        valid_name "$name" || { echo "glcache-shard: bad shard name '$name'" >&2; exit 2; }
        unregister "$name"
        ;;
    *)
        echo "usage: glcache-shard.sh check|rotate|list|current [max_mb]|begin NAME|done NAME|done-list|discard NAME|abort NAME" >&2
        exit 2
        ;;
esac
