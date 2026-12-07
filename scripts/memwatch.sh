#!/usr/bin/env bash
# memwatch.sh - read-only memory sampler for long runtime sessions (leak hunting).
#
# Benches keep only peaks; a leak shows as a steady slope over 10-30 min.
# Every INTERVAL seconds this logs, for the running pluto.exe:
#   card memory used (whole card, and the game's own per nvidia-smi),
#   game RSS / private dirty (smaps_rollup), PC MemAvailable, swap used,
#   GPU busy %, and (with --log) the fps of the latest per-second line.
# On exit (Ctrl-C, the game ending, or --minutes) it prints each column's
# growth in MB/min after the warm-up (least squares), and flags anything
# that keeps growing.
#
# Usage: scripts/memwatch.sh [--interval S] [--minutes M] [--warmup M]
#                            [--log runtime-log-file] [--out file.csv]
# Touches nothing: no game input, no driver settings, no files but --out.
set -u

interval=10 minutes=0 warmup=3 log="" out=""
while (( $# )); do
    case "$1" in
        --interval) interval=$2; shift ;;
        --minutes) minutes=$2; shift ;;
        --warmup) warmup=$2; shift ;;
        --log) log=$2; shift ;;
        --out) out=$2; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) echo "memwatch: unknown argument $1" >&2; exit 2 ;;
    esac
    shift
done
[[ -n "$out" ]] || out="memwatch-$(date +%Y%m%d-%H%M%S).csv"
# Minutes may be decimals (0.5); bash arithmetic is integer-only.
limit_s=$(awk -v m="$minutes" 'BEGIN {printf "%d", m * 60}')
warmup_s=$(awk -v m="$warmup" 'BEGIN {printf "%d", m * 60}')

game_pid() { pgrep -f 'pluto\.exe run' | while read -r p; do
    # The Wine process itself (not start.exe or the launcher shell).
    [[ "$(cat /proc/"$p"/comm 2>/dev/null)" != start.exe ]] && grep -qaE 'pluto\.exe' /proc/"$p"/cmdline 2>/dev/null && echo "$p"
done | tail -1; }

echo "memwatch: waiting for pluto.exe ..." >&2
pid=""
for _ in $(seq 1 120); do pid=$(game_pid); [[ -n "$pid" ]] && break; sleep 1; done
[[ -n "$pid" ]] || { echo "memwatch: no pluto.exe running" >&2; exit 1; }
echo "memwatch: pid $pid, every ${interval}s -> $out" >&2

echo "t_s,card_used_mb,game_card_mb,rss_mb,private_mb,avail_mb,swap_mb,gpu_busy,fps" > "$out"
start=$(date +%s)

summary() {
    echo
    echo "memwatch: $(($(wc -l < "$out") - 1)) samples in $out"
    awk -F, -v w="$warmup_s" '
        NR == 1 { for (i = 2; i <= NF; i++) name[i] = $i; next }
        $1 >= w {
            n++; x = $1 / 60
            for (i = 2; i <= 7; i++) if ($i != "") {
                sx[i] += x; sy[i] += $i; sxx[i] += x * x; sxy[i] += x * $i; c[i]++
                if (!(i in first)) first[i] = $i; last[i] = $i
            }
        }
        END {
            if (n < 3) { print "  too few samples after the warm-up (" w " s)"; exit }
            for (i = 2; i <= 7; i++) {
                if (c[i] < 3) continue
                d = c[i] * sxx[i] - sx[i] * sx[i]
                s = d ? (c[i] * sxy[i] - sx[i] * sy[i]) / d : 0
                flag = ""
                # avail_mb falling is the leak direction; the rest rising.
                if ((i == 6 && s < -10) || (i != 6 && s > 10)) flag = "  <-- keeps moving: possible leak"
                printf "  %-13s %8.0f -> %8.0f MB   %+7.1f MB/min%s\n", name[i], first[i], last[i], s, flag
            }
        }' "$out"
}
trap 'summary; exit 0' INT TERM

while kill -0 "$pid" 2>/dev/null; do
    t=$(( $(date +%s) - start ))
    (( limit_s > 0 && t >= limit_s )) && break
    read -r used busy < <(nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits 2>/dev/null | head -1 | tr -d ' ' | tr ',' ' ')
    gcard=$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits 2>/dev/null | awk -F', *' -v p="$pid" '$1 == p {print $2}')
    read -r rss priv < <(awk '/^Rss:/ {r = $2} /^Private_Dirty:/ {p = $2} END {printf "%d %d\n", r / 1024, p / 1024}' /proc/"$pid"/smaps_rollup 2>/dev/null)
    read -r avail swap < <(awk '/^MemAvailable:/ {a = $2} /^SwapTotal:/ {t = $2} /^SwapFree:/ {f = $2} END {printf "%d %d\n", a / 1024, (t - f) / 1024}' /proc/meminfo)
    fps=""
    [[ -n "$log" && -r "$log" ]] && fps=$(tail -c 200000 "$log" | sed 's/\x1b\[[0-9;]*m//g' | grep -oE 'pluto_gpu::host: [0-9.]+ fps' | tail -1 | grep -oE '[0-9.]+ fps' | cut -d' ' -f1)
    echo "$t,${used:-},${gcard:-},${rss:-},${priv:-},${avail:-},${swap:-},${busy:-},${fps:-}" >> "$out"
    sleep "$interval"
done
summary
