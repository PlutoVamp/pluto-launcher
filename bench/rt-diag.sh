#!/usr/bin/env bash
# rt-diag.sh: the title's ray tracing on foxhound, for diagnosis, not speed.
# Run it watched: it can fill the card (a full card has stalled the desktop
# before). Each run is a bench.sh run standing still, with shots, ending on
# a crash; ./play.sh --stop ends one early.
#   ./rt-diag.sh            builder only (never measured alone)
#   ./rt-diag.sh resolve    builder and RT_RESOLVE (as measured before: black)
#   ./rt-diag.sh validate   builder with Vulkan validation (very slow)
# The report's "ray tracing" section counts the structure pages read as
# zeros; vkd3d-proton's own warnings and device faults land in the log.
cd "$(dirname "$0")" || exit 1
rt=(PLUTO_BVH_BUILDER=1 VKD3D_CONFIG=fault VKD3D_DEBUG=warn)
case "${1:-builder}" in
    builder) name="rt-builder" ;;
    resolve) name="rt-resolve"; rt+=(PLUTO_RT_RESOLVE=1) ;;
    validate) name="rt-validate"; rt+=(VK_INSTANCE_LAYERS=VK_LAYER_KHRONOS_validation) ;;
    *) echo "rt-diag.sh: builder, resolve or validate" >&2; exit 2 ;;
esac
BENCH_WALK=0 BENCH_SHOTS="15 60 120" ./bench.sh "$name" PLUTO_PORT_CONSTANTS=1 "${rt[@]}"
echo "== vkd3d-proton's ray-tracing warnings and device faults"
grep -a -iE 'rtas|acceleration|device fault|DEVICE_LOST|vk_error|validation' "bench-$name.log.txt" |
    sed -E 's/^[0-9.:a-f]+:[0-9a-f]+:[0-9a-f]+://' | cut -c1-200 | sort | uniq -c | sort -rn | head -15
