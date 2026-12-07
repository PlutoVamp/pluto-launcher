#!/usr/bin/env bash
# backends/registry.sh — Unified Charon backend variant & adapter loader.
# Pure Bash, zero root, shellcheck -x clean.

PLUTO_REGISTRY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

pluto_backend_resolve_id() {
    if [[ -n "${VICTORY_BUILD:-}" ]]; then
        printf '%s\n' "$VICTORY_BUILD"
    else
        printf '%s\n' "${PLUTO_BACKEND:-victory-nvidia}"
    fi
}

pluto_backend_parse_manifest() {
    local manifest="$1"
    local line key val

    VARIANT_ID=""
    ADAPTER=""
    UPSTREAM_REPO=""
    UPSTREAM_COMMIT=""
    PATCH_DIR=""
    EXTRA_PATCHES=""
    DEFAULT_CACHE_SUFFIX=""
    RUNTIME_KIND=""

    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]] && continue
        if [[ ! "$line" =~ ^([A-Z0-9_]+)=\"(.*)\"$ ]]; then
            printf 'registry: invalid manifest line in %s: %s\n' "$manifest" "$line" >&2
            return 1
        fi
        key="${BASH_REMATCH[1]}"
        val="${BASH_REMATCH[2]}"
        case "$key" in
            VARIANT_ID)           VARIANT_ID="$val" ;;
            ADAPTER)              ADAPTER="$val" ;;
            UPSTREAM_REPO)        UPSTREAM_REPO="$val" ;;
            UPSTREAM_COMMIT)      UPSTREAM_COMMIT="$val" ;;
            PATCH_DIR)            PATCH_DIR="$val" ;;
            EXTRA_PATCHES)        EXTRA_PATCHES="$val" ;;
            DEFAULT_CACHE_SUFFIX) DEFAULT_CACHE_SUFFIX="$val" ;;
            RUNTIME_KIND)         RUNTIME_KIND="$val" ;;
            *)
                printf 'registry: unknown manifest key %s in %s\n' "$key" "$manifest" >&2
                return 1
                ;;
        esac
    done < "$manifest"

    if [[ -z "$VARIANT_ID" || -z "$ADAPTER" || -z "$RUNTIME_KIND" || -z "$DEFAULT_CACHE_SUFFIX" ]]; then
        printf 'registry: missing required keys in %s\n' "$manifest" >&2
        return 1
    fi
    return 0
}

pluto_backend_load() {
    local variant="${1:-$(pluto_backend_resolve_id)}"
    local manifest adapter_file fn
    local required_fns=(
        backend_preflight
        backend_resolve_exe
        backend_export_env
        backend_launch
        backend_pids
        backend_parse_ready
    )

    if [[ ! "$variant" =~ ^[a-zA-Z0-9._-]+$ ]]; then
        printf 'registry: invalid backend variant id: %s\n' "$variant" >&2
        return 1
    fi

    manifest="${PLUTO_REGISTRY_DIR}/variants/${variant}.conf"
    if [[ ! -f "$manifest" ]]; then
        printf 'registry: unknown backend variant "%s" (expected %s)\n' "$variant" "$manifest" >&2
        return 1
    fi

    pluto_backend_parse_manifest "$manifest" || return 1

    adapter_file="${PLUTO_REGISTRY_DIR}/adapters/${ADAPTER}.sh"
    if [[ ! -f "$adapter_file" ]]; then
        printf 'registry: adapter not found: %s\n' "$adapter_file" >&2
        return 1
    fi

    for fn in "${required_fns[@]}"; do
        unset -f "$fn" 2>/dev/null || true
    done

    # shellcheck source=/dev/null
    source "$adapter_file" || return 1

    for fn in "${required_fns[@]}"; do
        if ! declare -F "$fn" >/dev/null 2>&1; then
            printf 'registry: adapter %s missing required function: %s\n' "$ADAPTER" "$fn" >&2
            return 1
        fi
    done

    export VARIANT_ID ADAPTER UPSTREAM_REPO UPSTREAM_COMMIT PATCH_DIR EXTRA_PATCHES DEFAULT_CACHE_SUFFIX RUNTIME_KIND
    return 0
}
