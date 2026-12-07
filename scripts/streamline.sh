#!/usr/bin/env bash
# Fetches the NVIDIA files DLSS and DLSS Frame Generation need, once, from
# NVIDIA's own release of its Streamline SDK on GitHub (NVIDIA RTX SDK
# licence, saved beside them), and prints the folder that holds them, for
# PLUTO_STREAMLINE_DIR (run.sh, PLUTO_DLSS).
#
#   scripts/streamline.sh            fetch the default pin if missing; print the folder
#   scripts/streamline.sh 2.12.0     that pin instead (PLUTO_STREAMLINE_VERSION)
#   scripts/streamline.sh --check    only say whether they are there
#
# Two releases are pinned, each unpacked into its own folder beside the
# other. The default, 2.14.16, is the one the launcher measures with. The
# older, 2.12.0 (run.sh: PLUTO_STREAMLINE_VERSION=2.12.0, unset = the
# default), exists for DLSS frame generation under Proton: Streamline's
# Reflex-Sync push, which Proton's nvapi64 (dxvk-nvapi) does not implement,
# first appears in v2.14.1, so 2.12.0's DLSS-G paces on the classic Reflex
# calls dxvk-nvapi does implement (F-0117/F-0119;
# docs/research/2026-12-06-framegen-reflex-sync-route.md, route 1). Both
# releases carry the same eight DLLs (2.12.0 has sl.pcl.dll too), and every
# header the runtime's ABI module reads is byte-identical between them
# except for changes that move no byte our layer writes (checked
# 2026-12-06 against streamline.rs/abi.rs). 2.12.0's DLSS models are the
# older ones, which the version switch isolates per launch.
# Of an archive only what is loaded at run time is kept (about 70 MB):
# Streamline's interposer and plugins, DLSS and its frame generation model.
# The archive is checked against the SHA-256 GitHub gives for it, then
# deleted. Nothing of NVIDIA's is in this repository.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"

# The pins, one line each: version (as PLUTO_STREAMLINE_VERSION spells it),
# the GitHub release tag, the SHA-256 of the release asset
# streamline-sdk-<tag>.zip as GitHub lists it, and the asset's size in MB
# (for the message). The first line is the default.
pins=(
    "2.14.16 v2.14.16 32041e51db0cab709a271b72a352281b690c2abbd669a827809401a5dd23956b 276"
    "2.12.0 v2.12.0 f5c0a3d870707dddc3570fb4bcd3655cf48a8a68c3a9d342910cfa21b77dcf48 232"
)
dlls=(sl.interposer.dll sl.common.dll sl.dlss.dll sl.dlss_g.dll sl.reflex.dll sl.pcl.dll nvngx_dlss.dll nvngx_dlssg.dll)

# The pin to work on: the first pin unless a version names another one.
# An unknown version is refused (run.sh refuses it even earlier).
check_only=0
version=${pins[0]%% *}
for arg; do
    if [[ "$arg" == --check ]]; then
        check_only=1
    elif [[ -n "$arg" ]]; then
        version=$arg
    fi
done
pin=""
for p in "${pins[@]}"; do
    [[ "${p%% *}" == "$version" ]] && pin=$p
done
if [[ -z "$pin" ]]; then
    echo "streamline.sh: $version is not one of the pinned Streamline versions: ${pins[*]%% *}" >&2
    exit 2
fi
read -r _ tag sum mb <<<"$pin"
url="https://github.com/NVIDIA-RTX/Streamline/releases/download/$tag/streamline-sdk-$tag.zip"
dir="$PLUTO_DATA/streamline-$tag"

complete() {
    local dll
    for dll in "${dlls[@]}"; do [[ -s "$dir/$dll" ]] || return 1; done
}
if complete; then echo "$dir"; exit 0; fi
if (( check_only )); then
    echo "streamline.sh: NVIDIA's Streamline $version files are not in $dir" >&2
    exit 1
fi

zip="$PLUTO_CACHE/streamline-sdk-$tag.zip"
mkdir -p "$(dirname "$zip")" "$dir"
echo "streamline.sh: downloading NVIDIA's Streamline SDK $tag ($mb MB, once; NVIDIA RTX SDK licence)" >&2
curl -fL --retry 3 -o "$zip.part" "$url"
if ! echo "$sum  $zip.part" | sha256sum --quiet -c - >/dev/null 2>&1; then
    rm -f "$zip.part"
    echo "streamline.sh: the download is not the file GitHub lists for $tag (SHA-256); nothing kept" >&2
    exit 1
fi
mv "$zip.part" "$zip"
# bin/x64 holds the release files (not development/); and the licence.
python3 -I - "$zip" "$dir" "${dlls[@]}" <<'PY'
import os, sys, zipfile
zip_path, out, *wanted = sys.argv[1:]
with zipfile.ZipFile(zip_path) as z:
    names = z.namelist()
    for dll in wanted:
        hits = [n for n in names if n.replace("\\", "/").endswith("bin/x64/" + dll) and "/development/" not in n]
        if not hits:
            sys.exit(f"streamline.sh: {dll} is not in the archive")
        with z.open(sorted(hits, key=len)[0]) as src, open(os.path.join(out, dll), "wb") as dst:
            dst.write(src.read())
    for n in names:
        if os.path.basename(n).lower() in ("license.txt", "license.md"):
            with z.open(n) as src, open(os.path.join(out, "NVIDIA-" + os.path.basename(n)), "wb") as dst:
                dst.write(src.read())
            break
PY
rm -f "$zip"
complete || { echo "streamline.sh: files missing after unpacking" >&2; exit 1; }
echo "$dir"
