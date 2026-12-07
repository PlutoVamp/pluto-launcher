#!/usr/bin/env bash
# gpu-sampler.sh: the GPU-side counters the runtime cannot print, one line a
# second. Out of process, so it adds no work to the measured game.
#
# `nvidia-smi dmon -c 1 -s pucm` gives, in one call: power, temperature, SM and
# memory utilisation, clocks and the fb/bar1/ccpm memory columns. Earlier
# versions used `-s m` (memory only), so no power claim could be scored. One
# `dmon -c 1` a second rather than a stream: no buffering, so a stopped sampler
# still has every row it took.
#
#   scripts/gpu-sampler.sh -o /tmp/arm.csv -s 400      # 400 s then stop
#   scripts/gpu-sampler.sh -o /tmp/arm.csv             # until killed
#
# Then: scripts/gpu-counters.py bench/bench-<arm>.log /tmp/arm.csv
set -euo pipefail

out=""
secs=""
while getopts "o:s:" opt; do
    case "$opt" in
    o) out="$OPTARG" ;;
    s) secs="$OPTARG" ;;
    *) echo "usage: gpu-sampler.sh -o <csv> [-s seconds]" >&2; exit 2 ;;
    esac
done
[[ -n "$out" ]] || { echo "gpu-sampler.sh: need -o <csv>" >&2; exit 2; }
command -v nvidia-smi >/dev/null || { echo "gpu-sampler.sh: no nvidia-smi" >&2; exit 2; }

mkdir -p "$(dirname "$out")"
printf 'utc,fb_mb,bar1_mb,ccpm_mb,power_w,gpu_temp_c,sm_pct,mem_util_pct,mclk_mhz,pclk_mhz\n' > "$out"

# dmon -s pucm column layout (after the gpu index):
#   $2 pwr W, $3 gtemp C, $4 mtemp C, $5 sm %, $6 mem %, $7 enc %, $8 dec %,
#   $9 jpg %, $10 ofa %, $11 mclk MHz, $12 pclk MHz, $13 fb MB, $14 bar1 MB,
#   $15 ccpm MB. A missing sensor prints '-'; treat it as 0, never as a gap.
# shellcheck disable=SC2016 # this is awk, not shell
row_awk='
function num(x) { return (x ~ /^-?[0-9]+(\.[0-9]+)?$/) ? x + 0 : 0 }
NR > 2 && $1 ~ /^[0-9]+$/ {
    printf "%d,%d,%d,%d,%d,%d,%d,%d,%d", \
        num($13), num($14), num($15), num($2), num($3), \
        num($5), num($6), num($11), num($12)
}'

end=$(( $(date +%s) + ${secs:-86400} ))
while (( $(date +%s) < end )); do
    line=$(nvidia-smi dmon -c 1 -s pucm 2>/dev/null | awk "$row_awk")
    [[ -n "$line" ]] && printf '%s,%s\n' "$(date -u +%FT%TZ)" "$line" >> "$out"
    sleep 1
done
