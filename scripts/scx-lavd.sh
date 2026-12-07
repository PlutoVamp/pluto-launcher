#!/usr/bin/env bash
# Optional sched_ext `lavd` scheduler for benchmark runs. Sourced by bench
# runners that accept `--sched lavd`. Opt-in only; never changes defaults.
#
# Every external call is wrapped in `timeout` and the privilege/state checks
# come first, so a missing scxctl, a disabled kernel feature, or a polkit
# prompt that cannot be answered non-interactively makes the run fail fast
# instead of hanging at the login prompt.

scx_lavd_begin() {
    if ! command -v scxctl >/dev/null 2>&1; then
        echo "scx-lavd: scxctl not found; refusing to start the run" >&2
        return 1
    fi
    if [[ ! -r /sys/kernel/sched_ext/state ]]; then
        echo "scx-lavd: /sys/kernel/sched_ext/state unreadable (sched_ext not available)" >&2
        return 1
    fi
    if [[ "$(cat /sys/kernel/sched_ext/state 2>/dev/null)" != enabled ]]; then
        echo "scx-lavd: sched_ext is disabled (state=$(cat /sys/kernel/sched_ext/state 2>/dev/null)); refusing" >&2
        return 1
    fi
    # `timeout` bounds a possible polkit prompt. A non-zero/failed switch is
    # reported and the caller must abort; we never fall back to a silent run.
    if ! timeout 10 scxctl switch --sched lavd --mode gaming >/dev/null 2>&1; then
        echo "scx-lavd: scxctl switch failed or timed out (no non-interactive privileges); refusing" >&2
        return 1
    fi
    SCX_LAVD_ACTIVE=1
    trap scx_lavd_end EXIT INT TERM
    echo "scx-lavd: lavd/gaming active; will restore on exit" >&2
}

scx_lavd_end() {
    if [[ "${SCX_LAVD_ACTIVE:-0}" != 1 ]]; then
        return 0
    fi
    timeout 10 scxctl restore >/dev/null 2>&1 \
        || timeout 10 scxctl stop >/dev/null 2>&1 \
        || echo "scx-lavd: WARNING: could not restore the previous scheduler" >&2
    SCX_LAVD_ACTIVE=0
}
