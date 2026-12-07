#!/usr/bin/env bash
# Offline tests for scripts/audio.sh. No real sound server, sink or device is
# touched: pw-cli and pactl are stubs on PATH, and the "PipeWire" socket is a
# file made by python3. Run: bash scripts/test-audio.sh
#
# Each case runs in its own subshell on purpose: its environment must not leak
# into the next case. shellcheck reads that isolation as a mistake.
# shellcheck disable=SC2030,SC2031
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

tmp=$(mktemp -d)
trap 'rm -rf "${tmp:?}"' EXIT

pass=0
fail=0
check() {
    local desc=$1
    shift
    if "$@"; then
        pass=$(( pass + 1 ))
        printf 'ok   %s\n' "$desc"
    else
        fail=$(( fail + 1 ))
        printf 'FAIL %s\n' "$desc" >&2
    fi
}

if ! command -v python3 >/dev/null 2>&1; then
    echo "test-audio.sh: python3 is needed to make the fake PipeWire socket" >&2
    exit 1
fi

mkdir -p "$tmp/rt" "$tmp/bin" "$tmp/bin-no-pwcli" "$tmp/bin-bad-cli" "$tmp/core"
# audio.sh's socket check, without a command being run.
python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.bind(sys.argv[1])' "$tmp/rt/pipewire-0"
export XDG_RUNTIME_DIR="$tmp/rt"
export AUDIO_STUB_LOG="$tmp/commands.log"
: >"$AUDIO_STUB_LOG"

# The reduced-PATH case still needs the coreutils audio.sh and this test call,
# just not pw-cli.
for t in wc grep awk sleep tail head rm cat; do
    ln -s "$(command -v "$t")" "$tmp/core/$t"
done

cat >"$tmp/bin/pw-cli" <<'SH'
#!/usr/bin/env bash
printf 'pw-cli' >>"$AUDIO_STUB_LOG"
printf ' %s' "$@" >>"$AUDIO_STUB_LOG"
printf '\n' >>"$AUDIO_STUB_LOG"
# The real pw-cli with -m stays in its main loop; so does this.
exec sleep 20
SH
# Guard: if the socket check ever fails, the server probe must not reach the
# real one.
cat >"$tmp/bin/pactl" <<'SH'
#!/usr/bin/env bash
printf 'pactl' >>"$AUDIO_STUB_LOG"
printf ' %s' "$@" >>"$AUDIO_STUB_LOG"
printf '\n' >>"$AUDIO_STUB_LOG"
[[ ${1:-} == info ]] && echo 'Server Name: PulseAudio (on PipeWire 1.6.12)'
exit 0
SH
chmod +x "$tmp/bin/pw-cli" "$tmp/bin/pactl"
cp "$tmp/bin/pactl" "$tmp/bin-no-pwcli/"
cp "$tmp/bin/pactl" "$tmp/bin-bad-cli/"
printf '#!/usr/bin/env bash\nexit 1\n' >"$tmp/bin-bad-cli/pw-cli"
chmod +x "$tmp/bin-bad-cli/pw-cli"
export PATH="$tmp/bin:$PATH"

reset_log() { : >"$AUDIO_STUB_LOG"; }
log_has() { grep -Fq -- "$1" "$AUDIO_STUB_LOG"; }
log_count() { grep -Fc -- "$1" "$AUDIO_STUB_LOG" || true; }

# -- 1. sourcing changes nothing and runs nothing -------------------------
case_source_only() (
    unset PLUTO_AUDIO_LATENCY_MSEC PLUTO_AUDIO_SPATIAL PLUTO_AUDIO_SINK PULSE_SINK
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    [[ ! -v PULSE_SINK ]]
)
reset_log
check "sourcing audio.sh runs no command" case_source_only
check "sourcing audio.sh exports no PULSE_SINK" test ! -s "$AUDIO_STUB_LOG"

# -- 2. no switch: prepare and teardown change nothing --------------------
case_unset() (
    unset PLUTO_AUDIO_LATENCY_MSEC PLUTO_AUDIO_SPATIAL PLUTO_AUDIO_SINK PULSE_SINK PULSE_LATENCY_MSEC
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    audio_prepare
    audio_teardown
    [[ ! -v PULSE_SINK && ! -v PULSE_LATENCY_MSEC ]]
)
reset_log
check "unset switches: prepare/teardown change no variable" case_unset
check "unset switches: no command runs" test ! -s "$AUDIO_STUB_LOG"

# -- 3. PLUTO_AUDIO_SINK: one env var, no command -------------------------
case_sink() (
    unset PLUTO_AUDIO_LATENCY_MSEC PLUTO_AUDIO_SPATIAL PULSE_SINK PULSE_LATENCY_MSEC
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SINK=pluto-test
    audio_prepare
    [[ $PULSE_SINK == pluto-test ]]
)
reset_log
check "PLUTO_AUDIO_SINK exports PULSE_SINK" case_sink
check "PLUTO_AUDIO_SINK runs no command" test ! -s "$AUDIO_STUB_LOG"

# -- 4. PLUTO_AUDIO_LATENCY_MSEC: one env var, no command ----------------
case_latency() (
    unset PLUTO_AUDIO_SPATIAL PLUTO_AUDIO_SINK PULSE_SINK PULSE_LATENCY_MSEC
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_LATENCY_MSEC=60
    audio_prepare
    audio_teardown
    [[ $PULSE_LATENCY_MSEC == 60 ]]
)
reset_log
check "PLUTO_AUDIO_LATENCY_MSEC exports PULSE_LATENCY_MSEC=60" case_latency
check "PLUTO_AUDIO_LATENCY_MSEC runs no command" test ! -s "$AUDIO_STUB_LOG"

case_latency_bad() (
    unset PULSE_LATENCY_MSEC
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_LATENCY_MSEC=60ms
    audio_prepare 2>"$tmp/err-latency"
    [[ ! -v PULSE_LATENCY_MSEC ]] || return 1
    (( $(wc -l <"$tmp/err-latency") == 1 ))
)
reset_log
check "a non-numeric PLUTO_AUDIO_LATENCY_MSEC is one stderr line" case_latency_bad
check "a non-numeric PLUTO_AUDIO_LATENCY_MSEC runs no command" test ! -s "$AUDIO_STUB_LOG"

case_latency_range() (
    unset PULSE_LATENCY_MSEC
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_LATENCY_MSEC=2000
    audio_prepare 2>"$tmp/err-range"
    [[ ! -v PULSE_LATENCY_MSEC ]] || return 1
    (( $(wc -l <"$tmp/err-range") == 1 ))
)
reset_log
check "an out-of-range PLUTO_AUDIO_LATENCY_MSEC is one stderr line" case_latency_range
check "an out-of-range PLUTO_AUDIO_LATENCY_MSEC runs no command" test ! -s "$AUDIO_STUB_LOG"

# -- 5. PLUTO_AUDIO_SPATIAL: one helper process, killed at teardown -------
case_spatial() (
    unset PLUTO_AUDIO_SINK PLUTO_AUDIO_SOFA PULSE_SINK PULSE_LATENCY_MSEC
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SPATIAL=1
    audio_prepare
    [[ $PULSE_SINK == pluto-spatial ]] || return 1
    log_has 'pw-cli -m load-module libpipewire-module-filter-chain' || return 1
    log_has 'node.name = "pluto-spatial"' || return 1
    log_has 'audio.channels = 8' || return 1
    pid=$_audio_spatial_pid
    kill -0 "$pid" || return 1
    audio_teardown
    ! kill -0 "$pid" 2>/dev/null
)
reset_log
check "PLUTO_AUDIO_SPATIAL creates the 7.1 sink and kills it" case_spatial
check "PLUTO_AUDIO_SPATIAL starts exactly one pw-cli" \
    test "$(grep -Fc 'pw-cli -m load-module' "$AUDIO_STUB_LOG")" -eq 1

case_spatial_twice() (
    unset PULSE_SINK
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SPATIAL=1
    audio_prepare
    audio_prepare
    (( $(log_count 'pw-cli -m load-module') == 1 )) || return 1
    audio_teardown
)
reset_log
check "prepare twice starts one sink" case_spatial_twice

case_spatial_beats_sink() (
    unset PLUTO_AUDIO_SOFA PULSE_SINK
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SPATIAL=1
    PLUTO_AUDIO_SINK=ignored-sink
    audio_prepare
    [[ $PULSE_SINK == pluto-spatial ]] || return 1
    audio_teardown
)
reset_log
check "PLUTO_AUDIO_SPATIAL wins over PLUTO_AUDIO_SINK" case_spatial_beats_sink

case_spatial_no_pwcli() (
    export PATH="$tmp/bin-no-pwcli:$tmp/core"
    unset PULSE_SINK
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SPATIAL=1
    audio_prepare 2>"$tmp/err-no-cli"
    [[ ! -v PULSE_SINK ]] || return 1
    (( $(wc -l <"$tmp/err-no-cli") == 1 ))
)
reset_log
check "missing pw-cli: clean skip, PULSE_SINK unset, one line" case_spatial_no_pwcli
check "missing pw-cli: no command runs" test ! -s "$AUDIO_STUB_LOG"

case_spatial_dead_pwcli() (
    export PATH="$tmp/bin-bad-cli:$tmp/core"
    unset PULSE_SINK
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SPATIAL=1
    audio_prepare 2>"$tmp/err-dead-cli"
    [[ ! -v PULSE_SINK ]] || return 1
    (( $(wc -l <"$tmp/err-dead-cli") == 1 ))
)
reset_log
check "a pw-cli that exits: clean skip, one line" case_spatial_dead_pwcli

case_spatial_bad_sofa() (
    unset PULSE_SINK
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    PLUTO_AUDIO_SPATIAL=1
    PLUTO_AUDIO_SOFA=/nonexistent/pluto-hrtf.sofa
    audio_prepare 2>"$tmp/err-sofa"
    [[ ! -v PULSE_SINK ]] || return 1
    (( $(wc -l <"$tmp/err-sofa") == 1 ))
)
reset_log
check "missing SOFA file: clean skip, one line" case_spatial_bad_sofa
check "missing SOFA file: no command runs" test ! -s "$AUDIO_STUB_LOG"

# -- 6. teardown alone is a no-op ----------------------------------------
case_teardown_only() (
    # shellcheck source=audio.sh
    source "$ROOT/scripts/audio.sh"
    audio_teardown
    audio_teardown
)
reset_log
check "teardown without prepare is a no-op" case_teardown_only
check "teardown without prepare runs no command" test ! -s "$AUDIO_STUB_LOG"

printf '\n%d passed, %d failed\n' "$pass" "$fail"
(( fail == 0 ))
