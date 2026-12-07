#!/usr/bin/env bash
# ./play.sh --report: one plain-text file a tester can share. It says what the
# PC is, what the launcher was set to and how the last session went, with the
# user's name, home folder and host name taken out. Read-only: it starts no
# game and changes no setting.
#
# Written to $PLUTO_STATE_DIR/report-<UTC time>.txt and printed. Tracks E
# (AMD testers) and G (lower-spec testers) in the gate record read these.
#
# PLUTO_REPORT_LOG: the session log to read (default: the last play.log).
# PLUTO_REPORT_SETTINGS: a file holding the settings dump (tests); default:
# run.sh's own PLUTO_SHOW_SETTINGS=1 dump, which starts nothing.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/config.sh
source "$ROOT/scripts/config.sh"
load_config 2>/dev/null || true

stamp=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$PLUTO_STATE_DIR"
out="$PLUTO_STATE_DIR/report-$stamp.txt"
session_log="${PLUTO_REPORT_LOG:-$PLUTO_STATE_DIR/play.log}"

# Private details out: home folder, user name, host name.
redact() {
    local host user
    host=$(uname -n 2>/dev/null || true)
    user=$(id -un 2>/dev/null || true)
    local winhome=${HOME//\//\\\\}    # /home/x as Wine writes it: \home\x
    sed -e "s#${HOME//#/\\#}#~#g" -e "s#${winhome}#~#g" \
        ${user:+-e "s#\\b${user}\\b#<user>#g"} \
        ${host:+-e "s#\\b${host}\\b#<host>#g"}
}

field() { printf '%-22s %s\n' "$1" "${2:-unknown}"; }

{
    echo "Pluto Launcher report, $(date -u +%FT%TZ)"
    field "launcher" "$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null) ($(git -C "$ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null))"
    echo
    echo "== This PC"
    field "system" "$(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-}")"
    field "kernel" "$(uname -r)"
    field "CPU" "$(lscpu 2>/dev/null | sed -nE 's/^Model name:[[:space:]]+//p' | head -1)"
    field "RAM, swap (GB)" "$(awk '/^MemTotal:/ {t=$2} /^SwapTotal:/ {s=$2} END {printf "%d, %d", t/1048576+0.5, s/1048576+0.5}' /proc/meminfo)"
    field "desktop session" "${XDG_SESSION_TYPE:-unknown}, ${XDG_CURRENT_DESKTOP:-unknown}"
    vendor=$(gpu_vendor 2>/dev/null || echo none)
    field "graphics card" "$vendor"
    case "$vendor" in
        nvidia)
            field "  card, driver, MB" "$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>/dev/null | head -1)" ;;
        amd)
            field "  card" "$(lspci 2>/dev/null | grep -iE 'VGA|Display|3D' | grep -iE 'AMD|ATI' | sed -E 's/^[^:]+: //' | head -1)"
            field "  card memory (MB)" "$(amd_card_mb total)"
            field "  Mesa" "$(vulkaninfo --summary 2>/dev/null | sed -nE 's/^[[:space:]]*driverInfo[[:space:]]*=[[:space:]]*//p' | head -1)" ;;
    esac
    field "experimental AMD" "${PLUTO_EXPERIMENTAL_AMD:-0}"
    echo
    echo "== Launcher settings (run.sh's dump; nothing was started)"
    if [[ -n "${PLUTO_REPORT_SETTINGS:-}" ]]; then
        cat "$PLUTO_REPORT_SETTINGS"
    else
        fake=$(mktemp --suffix=.exe); : > "$fake"
        PLUTO_SHOW_SETTINGS=1 "$ROOT/run.sh" "$fake" 2>/dev/null || echo "(run.sh refused to show settings on this PC: see ./play.sh --doctor)"
        rm -f "$fake"
    fi
    echo
    echo "== Last session ($(basename "$session_log"))"
    if [[ -s "$session_log" ]]; then
        field "ended" "$(date -u -d "@$(stat -c %Y "$session_log")" +%FT%TZ)"
        python3 -I - "$session_log" <<'PY'
import re, statistics, sys
ansi = re.compile(r"\x1b\[[0-9;]*m")
win = re.compile(r"frame times: (\d+) frames, median ([\d.]+) ms, p95 ([\d.]+)")
meds, p95s, frames = [], [], 0
with open(sys.argv[1], encoding="utf-8", errors="replace") as fh:
    for line in fh:
        m = win.search(ansi.sub("", line))
        if m:
            n = int(m.group(1)); frames += n
            meds += [float(m.group(2))] * n
            p95s.append(float(m.group(3)))
if not meds:
    print("frame times            none in this log (the session ended before the world?)")
else:
    med = statistics.median(meds)
    print(f"frame time             {med:.1f} ms median ({1000/med:.1f} fps) over {frames} frames")
    print(f"slow seconds           {sum(p > 50 for p in p95s)} of {len(p95s)} one-second windows had p95 over 50 ms")
    print("                       (a session summary from the runtime's own log, not a bench result)")
PY
        lost=$(grep -ciE 'device (removed|lost)|DXGI_ERROR_DEVICE' "$session_log" 2>/dev/null || true)
        field "device lost lines" "${lost:-0}"
    else
        echo "no session log yet: play once, then run ./play.sh --report"
    fi
    echo
    echo "== Driver faults since this boot"
    klog=$(journalctl -k -b --no-pager 2>/dev/null || true)
    case "$vendor" in
        amd) faults=$(amd_faults <<< "$klog") ;;
        *) faults=$(grep -E 'NVRM: (Xid|.*NV_ERR_NO_MEMORY)' <<< "$klog" || true) ;;
    esac
    if [[ -z "$klog" ]]; then
        echo "the kernel log could not be read (journal access: see ./setup.sh)"
    elif [[ -z "$faults" ]]; then
        echo "none"
    else
        echo "$faults" | tail -20
    fi
} 2>&1 | redact > "$out"

# A triage summary at the end: what failed and what to do (scripts/triage.py).
# Guarded: a missing or broken triage never stops the report from completing.
triage_rc=0
triage_summary=""
if [[ -f "$ROOT/scripts/triage.py" ]]; then
    triage_summary=$(python3 -I "$ROOT/scripts/triage.py" --report "$out" 2>&1) || triage_rc=$?
else
    triage_rc=2
fi
{
    echo
    echo "== Triage (scripts/triage.py)"
    if (( triage_rc <= 1 )); then
        printf '%s\n' "$triage_summary" | redact
    else
        echo "(triage could not read this report: exit $triage_rc); the sections above are complete."
    fi
} >> "$out"

cat "$out"
echo
echo "report.sh: saved to $out (names and paths taken out; read it before you share it)" >&2
