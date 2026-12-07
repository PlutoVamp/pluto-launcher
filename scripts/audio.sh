#!/usr/bin/env bash
# scripts/audio.sh — opt-in launcher-side audio helpers. Source it; do not run it.
#
# Every switch is OFF when unset: with no PLUTO_AUDIO_* set, sourcing this file
# and calling audio_prepare run no command and change no variable.
#
#   PLUTO_AUDIO_LATENCY_MSEC=<ms>  ask for this stream buffer (5..500) by setting
#                                 PULSE_LATENCY_MSEC, which libpulse applies to
#                                 the game's own stream (Wine's request is
#                                 overridden). Per process, nothing to undo.
#   PLUTO_AUDIO_SPATIAL=1         create an 8-channel HRTF sink (PipeWire
#                                 filter-chain + SOFA) and send the game to it;
#                                 PLUTO_AUDIO_SINK is then ignored.
#   PLUTO_AUDIO_SOFA=<path>       the SOFA HRTF file for that sink (default: the
#                                 first usual libmysofa file that exists).
#   PLUTO_AUDIO_SINK=<name>       send the game to an existing sink (PULSE_SINK).
#
# Call audio_prepare before launching and audio_teardown after the game exits,
# from the same shell (a run.sh that execs cannot tear down). Unset switches
# change nothing. Rationale and the pre-registered listening/underrun gates:
# docs/reviews/2026-12-05-audio-plan.md.

_audio_note() {
    printf 'audio: %s\n' "$*" >&2
}

# Which sound server is under this session: pipewire, pulse or none. Only the
# socket check runs by default; pactl is asked only when there is no socket.
_audio_server() {
    local rt=${XDG_RUNTIME_DIR:-/nonexistent} info
    if [[ -S "$rt/pipewire-0" ]]; then
        printf 'pipewire'
        return 0
    fi
    if command -v pactl >/dev/null 2>&1; then
        info=$(pactl info 2>/dev/null) || info=
        case $info in
            *'on PipeWire'*) printf 'pipewire' ;;
            *) printf 'pulse' ;;
        esac
        return 0
    fi
    printf 'none'
}

_audio_latency_env() {
    local ms=${PLUTO_AUDIO_LATENCY_MSEC:-}
    if [[ ! "$ms" =~ ^[0-9]+$ ]]; then
        _audio_note "PLUTO_AUDIO_LATENCY_MSEC='$ms' is not a number; leaving the stream alone"
        return 1
    fi
    if (( ms < 5 || ms > 500 )); then
        _audio_note "PLUTO_AUDIO_LATENCY_MSEC=$ms is outside 5..500; leaving the stream alone"
        return 1
    fi
    export PULSE_LATENCY_MSEC=$ms
}

_audio_sofa_file() {
    local f
    for f in "${XDG_DATA_HOME:-$HOME/.local/share}/pluto/hrtf.sofa" \
             /usr/share/libmysofa/default.sofa \
             /usr/share/libmysofa/MIT_KEMAR_normal_pinna.sofa; do
        if [[ -f "$f" ]]; then
            printf '%s' "$f"
            return 0
        fi
    done
    return 1
}

# One 8-channel filter-chain sink: seven SOFA spatializers (LFE copied at half
# gain) mixed down to the headphones. The module lives in this pw-cli process,
# so it stays up while the game runs and goes when the process is killed.
_audio_spatial_start() {
    local sofa log pid args
    if ! command -v pw-cli >/dev/null 2>&1; then
        _audio_note "PLUTO_AUDIO_SPATIAL set but pw-cli is not installed; skipping the spatial sink"
        return 1
    fi
    if [[ "$(_audio_server)" != pipewire ]]; then
        _audio_note "PLUTO_AUDIO_SPATIAL needs PipeWire and this session is not PipeWire; skipping"
        return 1
    fi
    if [[ -n "${PLUTO_AUDIO_SOFA:-}" ]]; then
        sofa=$PLUTO_AUDIO_SOFA
        if [[ ! -f "$sofa" ]]; then
            _audio_note "PLUTO_AUDIO_SOFA is not a file: $sofa; skipping the spatial sink"
            return 1
        fi
    else
        if ! sofa=$(_audio_sofa_file); then
            _audio_note "PLUTO_AUDIO_SPATIAL set but no SOFA HRTF file was found (set PLUTO_AUDIO_SOFA); skipping"
            return 1
        fi
    fi
    log=${XDG_RUNTIME_DIR:-/tmp}/pluto-audio-spatial.$$.log
    IFS= read -r -d '' args <<JSON || true
{
    node.description = "Pluto spatial sink (7.1 HRTF)"
    filter.graph = {
        nodes = [
            { type = sofa name = sofa_FL label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 30.0 "Elevation" = 0.0 } }
            { type = sofa name = sofa_FR label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 330.0 "Elevation" = 0.0 } }
            { type = sofa name = sofa_FC label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 0.0 "Elevation" = 0.0 } }
            { type = sofa name = sofa_RL label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 135.0 "Elevation" = 0.0 } }
            { type = sofa name = sofa_RR label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 225.0 "Elevation" = 0.0 } }
            { type = sofa name = sofa_SL label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 90.0 "Elevation" = 0.0 } }
            { type = sofa name = sofa_SR label = spatializer config = { filename = "$sofa" } control = { "Azimuth" = 270.0 "Elevation" = 0.0 } }
            { type = builtin name = copyLFE label = copy }
            { type = builtin name = mixerL label = mixer control = { "Gain 1" = 1.0 "Gain 2" = 1.0 "Gain 3" = 1.0 "Gain 4" = 1.0 "Gain 5" = 1.0 "Gain 6" = 1.0 "Gain 7" = 1.0 "Gain 8" = 0.5 } }
            { type = builtin name = mixerR label = mixer control = { "Gain 1" = 1.0 "Gain 2" = 1.0 "Gain 3" = 1.0 "Gain 4" = 1.0 "Gain 5" = 1.0 "Gain 6" = 1.0 "Gain 7" = 1.0 "Gain 8" = 0.5 } }
        ]
        links = [
            { output = "sofa_FL:Out L" input = "mixerL:In 1" }
            { output = "sofa_FR:Out L" input = "mixerL:In 2" }
            { output = "sofa_FC:Out L" input = "mixerL:In 3" }
            { output = "sofa_RL:Out L" input = "mixerL:In 4" }
            { output = "sofa_RR:Out L" input = "mixerL:In 5" }
            { output = "sofa_SL:Out L" input = "mixerL:In 6" }
            { output = "sofa_SR:Out L" input = "mixerL:In 7" }
            { output = "copyLFE:Out" input = "mixerL:In 8" }
            { output = "sofa_FL:Out R" input = "mixerR:In 1" }
            { output = "sofa_FR:Out R" input = "mixerR:In 2" }
            { output = "sofa_FC:Out R" input = "mixerR:In 3" }
            { output = "sofa_RL:Out R" input = "mixerR:In 4" }
            { output = "sofa_RR:Out R" input = "mixerR:In 5" }
            { output = "sofa_SL:Out R" input = "mixerR:In 6" }
            { output = "sofa_SR:Out R" input = "mixerR:In 7" }
            { output = "copyLFE:Out" input = "mixerR:In 8" }
        ]
        inputs = [ "sofa_FL:In" "sofa_FR:In" "sofa_FC:In" "copyLFE:In" "sofa_RL:In" "sofa_RR:In" "sofa_SL:In" "sofa_SR:In" ]
        outputs = [ "mixerL:Out" "mixerR:Out" ]
    }
    capture.props = {
        node.name = "pluto-spatial"
        node.description = "Pluto spatial sink (7.1 HRTF)"
        media.class = "Audio/Sink"
        audio.channels = 8
        audio.position = [ FL FR FC LFE RL RR SL SR ]
    }
    playback.props = {
        node.name = "pluto-spatial-out"
        node.passive = true
        audio.channels = 2
        audio.position = [ FL FR ]
    }
}
JSON
    # -m keeps pw-cli in its main loop; without it the module dies with it.
    pw-cli -m load-module libpipewire-module-filter-chain "$args" >"$log" 2>&1 &
    pid=$!
    sleep 0.3
    if ! kill -0 "$pid" 2>/dev/null; then
        local last
        last=$(tail -n 1 "$log" 2>/dev/null) || last=
        if [[ -n "$last" ]]; then
            _audio_note "the spatial sink did not start (see $log): $last"
        else
            _audio_note "the spatial sink did not start (see $log)"
        fi
        rm -f "$log"
        return 1
    fi
    _audio_spatial_pid=$pid
    _audio_spatial_log=$log
    export PULSE_SINK=pluto-spatial
}

_audio_sink_env() {
    if [[ -n "${PLUTO_AUDIO_SINK:-}" ]]; then
        export PULSE_SINK=$PLUTO_AUDIO_SINK
    fi
}

# Set up the requested switches. Safe to call twice; returns 0 even when a
# switch is skipped (a skip is one line on stderr, never a failed launch).
audio_prepare() {
    if [[ ${_audio_prepared:-0} == 1 ]]; then
        return 0
    fi
    _audio_prepared=1
    _audio_torn_down=0
    _audio_spatial_pid=
    _audio_spatial_log=
    if [[ -n "${PLUTO_AUDIO_LATENCY_MSEC:-}" ]]; then
        _audio_latency_env || true
    fi
    if [[ ${PLUTO_AUDIO_SPATIAL:-0} == 1 ]]; then
        if ! _audio_spatial_start; then
            _audio_sink_env || true
        fi
    else
        _audio_sink_env || true
    fi
    return 0
}

# Undo what audio_prepare started. Idempotent, never fails.
audio_teardown() {
    if [[ ${_audio_torn_down:-0} == 1 ]]; then
        return 0
    fi
    _audio_torn_down=1
    if [[ -n "${_audio_spatial_pid:-}" ]]; then
        kill "$_audio_spatial_pid" 2>/dev/null || true
        wait "$_audio_spatial_pid" 2>/dev/null || true
        if [[ -n "${_audio_spatial_log:-}" ]]; then
            rm -f "$_audio_spatial_log"
        fi
        _audio_spatial_pid=
        _audio_spatial_log=
    fi
    return 0
}

# What the gate needs to read: server, default sink and its channels, the graph
# quantum, and the ERR (xrun) counters. Never part of a launch.
audio_probe() {
    printf 'server: %s\n' "$(_audio_server)"
    if command -v pactl >/dev/null 2>&1; then
        printf 'default sink: %s\n' "$(pactl get-default-sink 2>/dev/null || true)"
        pactl list sinks 2>/dev/null |
            grep -E '^[[:space:]]+(Name|Channel Map|Sample Specification):' |
            head -9 || true
    fi
    if command -v pw-metadata >/dev/null 2>&1; then
        pw-metadata -n settings 0 2>/dev/null |
            grep -E "clock\.(quantum|force-quantum)" || true
    fi
    if command -v pw-top >/dev/null 2>&1; then
        pw-top -b -n 1 2>/dev/null | awk 'NR == 1 || $10 + 0 > 0' | head -12 || true
    fi
}
