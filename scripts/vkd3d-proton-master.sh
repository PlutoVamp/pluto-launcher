#!/usr/bin/env bash
# Puts vkd3d-proton's build of one master commit (its CI's package) into
# ~/.local/share/pluto/vkd3d-proton and prints that folder, which
# scripts/proton-run.sh then uses (PLUTO_VKD3D_DIR).
#
# The commit is pinned (below), and its two DLLs are checked against their
# SHA-256: everyone runs what was tested. They come from vkd3d-proton's CI
# with the GitHub CLI (`gh`) logged in (GitHub serves CI packages to
# signed-in users only, and keeps them about 90 days), else from the copy
# attached to the upstream project's release `vkd3d-proton-master` (the same
# commit; the archive is checked against its SHA-256 too).
#
#   VKD3D_PROTON_COMMIT=<sha>     another commit (from CI only; no checksum
#                                 to compare with, which is said)
#   VKD3D_PROTON_COMMIT=master    the newest master package, unchecked
#
# Why master at all: Proton Experimental 11.0-20261112 ships a dxil-spirv
# (vkd3d-proton's DXIL to SPIR-V translation) that recurses without end on
# some of the programs the upstream runtime makes, which ends the thread making
# pipelines. dxil-spirv fixed it (its pull request #371, in vkd3d-proton
# master since 2026-11-23); 71cae091 is the first build tested with it.
set -euo pipefail
# shellcheck source=config.sh
source "$(dirname "$0")/config.sh"
repo=HansKristian-Work/vkd3d-proton
dir="$PLUTO_DATA/vkd3d-proton"
me=vkd3d-proton-master.sh

pinned=71cae091b06571e51446cf2a937f0b04c237c04d
pinned_d3d12=53cafdc4809e043c80b99ca42fb283c9f3b2737b3b84418f24982ee2ebc68700
pinned_d3d12core=01b1d650649ef4c972518ef08011e171713d66ef0413626d5a22d709da865d8c
release=https://github.com/BrayanOfficiel/VIctory-linux/releases/download/vkd3d-proton-master/vkd3d-proton-master.tar.gz
release_sha256=0f35d8d8671b016c0f26b937d1336f76a8938bd314feea285652ef445dbcd92f
release_commit=$pinned

want="${VKD3D_PROTON_COMMIT:-$pinned}"

# Whether the DLLs in $1 are the pinned build's (true for another commit:
# there is nothing to compare with).
dlls_ok() {
    [[ "$want" == "$pinned" ]] || return 0
    echo "$pinned_d3d12  $1/d3d12.dll
$pinned_d3d12core  $1/d3d12core.dll" | sha256sum --quiet -c - >/dev/null 2>&1
}

# $1: a folder with d3d12.dll and d3d12core.dll; $2: their commit.
install_dlls() {
    if ! dlls_ok "$1"; then
        echo "$me: the downloaded DLLs are not the build of ${pinned:0:12} (SHA-256 differs); nothing installed" >&2
        exit 1
    fi
    rm -rf "${dir:?}"
    mkdir -p "$dir"
    install -m 644 "$1/d3d12.dll" "$1/d3d12core.dll" "$dir/"
    echo "$2" >"$dir/.commit"
}

tmp=""
trap 'if [[ -n "$tmp" ]]; then rm -rf "${tmp:?}"; fi' EXIT

# Already there and whole: nothing to fetch.
if [[ "$want" != master && "$(cat "$dir/.commit" 2>/dev/null)" == "$want" ]] && dlls_ok "$dir"; then
    echo "$dir"
    exit 0
fi

have_gh=0
command -v gh >/dev/null && gh auth status >/dev/null 2>&1 && have_gh=1

# The release's copy (the pinned commit only).
from_release() {
    if [[ "$want" != "$release_commit" ]]; then
        echo "$me: ${want:0:12} is only on vkd3d-proton's CI, which needs a signed-in gh (gh auth login)" >&2
        exit 1
    fi
    echo "$me: downloading vkd3d-proton ${want:0:12} (the copy in the upstream project's release)" >&2
    tmp=$(mktemp -d)
    curl -fsSL "$release" -o "$tmp/package.tar.gz"
    if ! echo "$release_sha256  $tmp/package.tar.gz" | sha256sum --quiet -c - >/dev/null 2>&1; then
        echo "$me: the release's archive changed (SHA-256 differs from the one tested); nothing installed" >&2
        exit 1
    fi
    tar -xzf "$tmp/package.tar.gz" -C "$tmp"
    install_dlls "$tmp/vkd3d-proton-master" "$want"
    echo "$dir"
    exit 0
}

if (( ! have_gh )); then
    from_release
fi

# vkd3d-proton's CI: the package run of that commit (or master's newest).
if [[ "$want" == master ]]; then
    query="branch=master&status=success&per_page=20"
else
    query="head_sha=$want&status=success"
fi
run=$(gh api "repos/$repo/actions/runs?$query" \
    --jq '[.workflow_runs[] | select(.name == "Artifacts (Package)")][0] | "\(.id) \(.head_sha)"' 2>/dev/null || true)
read -r id sha <<<"$run" || true
artifact=""
if [[ -n "${id:-}" && "$id" != null ]]; then
    artifact=$(gh api "repos/$repo/actions/runs/$id/artifacts" \
        --jq '[.artifacts[] | select(.expired | not)][0].id // empty' 2>/dev/null || true)
fi
if [[ -z "$artifact" ]]; then
    # Gone from CI (kept ~90 days) or not built there: the release's copy.
    [[ "$want" == master ]] && { echo "$me: no master package found on vkd3d-proton's CI" >&2; exit 1; }
    from_release
fi
if [[ "$want" == master && "$(cat "$dir/.commit" 2>/dev/null)" == "$sha" ]]; then
    echo "$dir"
    exit 0
fi
case "$want" in
    master) note="master's newest, unchecked" ;;
    "$pinned") note=pinned ;;
    *) note="not the pinned commit: no checksum to compare with" ;;
esac
echo "$me: downloading vkd3d-proton ${sha:0:12} from its CI ($note)" >&2
tmp=$(mktemp -d)
gh api "repos/$repo/actions/artifacts/$artifact/zip" >"$tmp/package.zip"
unzip -q "$tmp/package.zip" -d "$tmp/package"
install_dlls "$tmp/package/x64" "$sha"
echo "$dir"
