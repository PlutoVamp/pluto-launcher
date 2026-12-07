#!/usr/bin/env bash
# Builds a runtime base other than this checkout and prints the path of its
# release pluto.exe, for run.sh (PLUTO_BUILD) and scripts/proton-run.sh
# (PLUTO_EXE):
#
#   scripts/base.sh pluto-nvidia  # readmet3xt-lab/foxhound: NVIDIA cards
#   scripts/base.sh protonida       # deynesdev/Protonida: Linux and Wine, NVIDIA cards
#
# Each base is fetched at a fixed commit into ~/.cache/pluto/bases,
# patched with scripts/bases/<name>/*.patch (fixes for Proton) and built
# with cargo-xwin. These bases compile their own HLSL with methods Wine's
# compiler lacks (RWByteAddressBuffer), so Microsoft's d3dcompiler_47.dll is
# put next to the exe: from D3DCOMPILER_47 when set, else
# ~/.local/share/pluto/d3dcompiler_47.dll (copied from a Windows install's
# System32).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=config.sh
source "$ROOT/scripts/config.sh"
name="${1:?usage: scripts/base.sh pluto-nvidia|pluto-nvidia-g1b|pluto-nvidia-refresh|pluto-nvidia-cbcensus|pluto-nvidia-hdr|pluto-nvidia-rt|pluto-nvidia-memattrib|pluto-nvidia-nulluav|pluto-nvidia-alloctrace|pluto-nvidia-watchcensus|pluto-nvidia-v082|pluto-nvidia-sandbar|protonida}"
# The public id is pluto-nvidia; the patch directories keep their original
# names, and the old id is accepted as another spelling of the same base.
case "$name" in
esac
extra_patches=()
# A base whose upstream is gone can still be taken from a source archive,
# pinned by the commit's tree hash instead of the commit itself (which
# needs its parent to exist). Only the foxhound bases set these.
tree=""
archive=""
case "$name" in
    pluto-nvidia|pluto-nvidia-g1b|pluto-nvidia-refresh|pluto-nvidia-cbcensus|pluto-nvidia-hdr|pluto-nvidia-rt|pluto-nvidia-memattrib|pluto-nvidia-nulluav|pluto-nvidia-alloctrace|pluto-nvidia-watchcensus)
        # readmet3xt-lab/foxhound at b90bb90 (2026-11-29): 97f379e plus
        # 1660515 (dynamic descriptor slots) and PR #54 (tightest-hole-first
        # texture packing, resting pieces excluded from room). The patches in
        # b90/ are generated against this commit, so a plain apply reproduces
        # the merged tree exactly; the 9f8838b-era patches one directory up
        # are kept for history and are not applied.
        repo=https://github.com/readmet3xt-lab/foxhound
        commit=b90bb90c8a6ceb6b73b69f08a7e4ce1f109a2ec4
        # The upstream is gone (2026-12-06), so this commit may have to come
        # from a source archive instead of a fetch. A git archive of it cannot
        # recreate the commit hash (the shallow parent is missing), so the same
        # content is pinned by the commit's tree hash, asserted below.
        tree=ebb41c4b0c53e046177066cc669a2a5f88b35f8f
        # The archive of last resort: PLUTO_BASE_ARCHIVE (a local .tar.gz or
        # an https URL), else the git-archive copy in the cache when present.
        archive="${PLUTO_BASE_ARCHIVE:-}"
        if [[ -z "$archive" && -f "$PLUTO_CACHE/foxhound-b90bb90.tar.gz" ]]; then
            archive="$PLUTO_CACHE/foxhound-b90bb90.tar.gz"
        fi
        patch_dir="$ROOT/scripts/bases/pluto-nvidia/b90"
        # Human-gated G1b shader fix: same base + one signed patch, in its own
        # source/target dir so the v082old binary and cache are untouched.
        if [[ "$name" == pluto-nvidia-g1b ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia/opt-in/sweep3/ct-1b0c2d15c7.patch")
        fi
        # The refresh walk, batched per buffer: one journal read and one lock a
        # shadow per flush instead of one each a range (I-0006). Same stack,
        # one patch, its own build so the control's binary stays untouched.
        if [[ "$name" == pluto-nvidia-refresh ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia-refresh/1-refresh-batch.patch")
        fi
        # I-0014: a per-resource copy-back census, default OFF behind
        # PLUTO_COPY_BACK_CENSUS=1. Diagnostic: it counts what the title never
        # reads, it does not change a copy.
        if [[ "$name" == pluto-nvidia-cbcensus ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia-cbcensus/1-copy-back-census.patch")
        fi
        # HDR output (docs/reviews/2026-12-05-hdr-plan.md): same stack plus the
        # opt-in patch, default OFF behind PLUTO_HDR=1. Its own source/target
        # dir so the control's binary and cache stay untouched.
        if [[ "$name" == pluto-nvidia-hdr ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia/opt-in/hdr/01-hdr-output.patch")
        fi
        # RT C2 (docs/reviews/2026-12-05-rt-plan.md, I-0051): runtime-only RT
        # fixes, each default OFF behind its own switch; its own source/target
        # dir so the shipping binary stays untouched until an A/B passes.
        # I-0067: card memory attribution beside the census, default OFF
        # behind PLUTO_MEM_ATTRIB=1; its own source/target dir.
        if [[ "$name" == pluto-nvidia-memattrib ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia/opt-in/mem-attrib/01-mem-attrib.patch")
        fi
        # I-0069: the raw null of an unordered buffer view (a bug fix, no
        # switch); its own build until its arm passes, then into b90/.
        if [[ "$name" == pluto-nvidia-nulluav ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia/opt-in/null-uav-raw/01-null-uav-raw.patch")
        fi
        # I-0080: logging-only allocation tracer (PLUTO_ALLOC_TRACE_KB, default
        # OFF), beside the plain stack; changes no allocation or budget.
        if [[ "$name" == pluto-nvidia-alloctrace ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia/opt-in/alloc-trace/01-alloc-trace.patch")
        fi
        # I-0084: watch/guard census (PLUTO_WATCH_CENSUS=1, default OFF),
        # counting only; docs/reviews/2026-12-08-serial-wall-attribution.md.
        if [[ "$name" == pluto-nvidia-watchcensus ]]; then
            extra_patches=(
                "$ROOT/scripts/bases/pluto-nvidia/opt-in/watch-census/01-watch-census.patch"
                "$ROOT/scripts/bases/pluto-nvidia/opt-in/watch-census/02-watch-census-thread-split.patch"
            )
        fi
        if [[ "$name" == pluto-nvidia-rt ]]; then
            extra_patches=("$ROOT/scripts/bases/pluto-nvidia-rt/"*.patch)
        fi
        ;;
    pluto-nvidia-v082)
        # Rebased foxhound tree (07:23Z GO A5), persisted on disk in A3. The
        # b90 patches are already merged in the tree, so no patch_dir files;
        # build flags and run.sh settings are shared with pluto-nvidia.
        repo=${HOME}/.cache/pluto/foxhound-v082-rebase/rebase-src.git
        commit=74a06754e09a6a39b4ff869e3f93ecae4b4a7907
        patch_dir="$ROOT/scripts/bases/pluto-nvidia-v082"
        ;;
    pluto-nvidia-sandbar)
        # The upstream SandBar fork at 251f681 (2026-12-01): card pools
        # (ReBAR GPU_UPLOAD), pool mirror, heap hooks, arena upload-on-write,
        # land-in-place, no-guards + submit-ahead. Isolated checkout & target.
        repo=https://github.com/SandBar-developer/VIctory-SandBar
        commit=251f6813a2218380be903ac2d3c85b7573d1956e
        patch_dir="$ROOT/scripts/bases/pluto-nvidia-sandbar"
        ;;
    protonida)
        repo=https://github.com/deynesdev/Protonida
        commit=943277455bd905c19647ffed22b88b2e8a2efb53
        patch_dir="$ROOT/scripts/bases/$name"
        ;;
    *) echo "base.sh: unknown base $name (pluto-nvidia, pluto-nvidia-g1b, pluto-nvidia-refresh, pluto-nvidia-cbcensus, pluto-nvidia-hdr, pluto-nvidia-rt, pluto-nvidia-memattrib, pluto-nvidia-nulluav, pluto-nvidia-alloctrace, pluto-nvidia-watchcensus, pluto-nvidia-v082, pluto-nvidia-sandbar or protonida)" >&2; exit 2 ;;
esac

src="$PLUTO_CACHE/bases/$name-${commit:0:12}"
# PLUTO_BASE_PATH_ONLY=1: print the exe path this build would use and stop.
# The preflight needs the path run.sh will launch, without fetching, patching
# or building (a missing base would otherwise start a multi-minute build).
if [[ "${PLUTO_BASE_PATH_ONLY:-0}" == 1 ]]; then
    _feat="${PLUTO_BASE_FEATURES:-}"
    [[ "$name" == pluto-nvidia* ]] || _feat=""
    echo "$src/target${_feat:+-${_feat//,/-}}/x86_64-pc-windows-msvc/release/pluto.exe"
    exit 0
fi
shopt -s nullglob
patches=("$patch_dir"/*.patch "${extra_patches[@]}")
# The patches applied, by content: a changed or new one is applied again
# over a clean checkout (the build directory stays).
# The public-name step is part of the prepared state: a change to it re-applies
# the patches too.
want="$(cat /dev/null "${patches[@]}" "$ROOT/scripts/base-rename.sh" | sha256sum | cut -d' ' -f1)"
if [[ "$(cat "$src/.prepared" 2>/dev/null)" != "$want" ]]; then
    # A checkout with no commit (a fetch that failed half way) is no checkout.
    # (The .git test first: git -C on a folder that is not a checkout would
    # answer for a repository above it.)
    if [[ ! -d "$src/.git" ]] || ! git -C "$src" rev-parse -q --verify HEAD >/dev/null 2>&1; then
        echo "base.sh: fetching $name at ${commit:0:12}" >&2
        rm -rf "${src:?}"
        mkdir -p "$src"
        git -C "$src" init -q
        if git -C "$src" fetch -q --depth 1 "$repo" "$commit"; then
            git -C "$src" checkout -q "$commit"
        else
            # The upstream can be gone (2026-12-06: the foxhound repository
            # answers "not found"). The same commit from another prepared tree
            # of this base is the same source; HEAD is asserted below.
            mirror=""
            for d in "$PLUTO_CACHE"/bases/*-"${commit:0:12}"; do
                [[ "$d" != "$src" && -d "$d/.git" ]] || continue
                git -C "$d" cat-file -e "$commit^{commit}" 2>/dev/null && { mirror=$d; break; }
            done
            if [[ -n "$mirror" ]]; then
                echo "base.sh: $repo unreachable; taking ${commit:0:12} from $mirror" >&2
                git -C "$src" fetch -q "$mirror" "$commit"
                git -C "$src" checkout -q "$commit"
            elif [[ -n "$archive" ]]; then
                # No mirror either: the source archive (a git archive of the
                # pinned commit). base_from_archive commits it under a fixed
                # identity and refuses any tree but the pinned one.
                echo "base.sh: $repo unreachable and no local tree has ${commit:0:12}; taking the source archive" >&2
                if ! base_from_archive "$archive" "$src" "$tree"; then
                    # A rejected archive must not leave a checkout the next
                    # run would take as prepared and reapply over.
                    rm -rf "${src:?}"
                    echo "base.sh: the source archive fallback for $name failed (set PLUTO_BASE_ARCHIVE to a good archive)" >&2
                    exit 1
                fi
            else
                echo "base.sh: cannot fetch $repo and no local tree has ${commit:0:12}" >&2
                exit 1
            fi
        fi
    else
        echo "base.sh: applying $name's patches again" >&2
        git -C "$src" reset -q --hard
        git -C "$src" clean -fdq -e '/target*' -e /.prepared
    fi
    # Never infer the checked-out base from FETCH_HEAD (a second fetch
    # overwrites it): assert the exact commit before applying patches.
    # An archive-made checkout cannot carry the pinned commit (its parent
    # is gone with the upstream), so a base that records a tree accepts a
    # checkout whose content matches it instead.
    head="$(git -C "$src" rev-parse HEAD)"
    if [[ "$head" != "$commit" ]]; then
        if [[ -z "$tree" || "$(git -C "$src" rev-parse 'HEAD^{tree}')" != "$tree" ]]; then
            echo "base.sh: $src is at $head, expected $commit${tree:+ (tree $tree)}" >&2
            exit 1
        fi
    fi
    # Public names first: the patches below are written against the renamed
    # tree (crates/pluto-*, apps/pluto).
    # Unconditional, like CI: the file is hashed into .prepared whether or
    # not it carries the executable bit (a checkout on a noexec mount).
    if [[ -f "$ROOT/scripts/base-rename.sh" ]]; then
        bash "$ROOT/scripts/base-rename.sh" "$src"
    fi
    for patch in "${patches[@]}"; do
        git -C "$src" apply --check "$patch"
        git -C "$src" apply "$patch"
    done
    echo "$want" >"$src/.prepared"
    rm -f "$src"/target*/x86_64-pc-windows-msvc/release/pluto.exe
    rm -f "$src"/target*/.built-manifest
fi

# Code generation: pluto-nvidia is built for AVX2 CPUs (the title needs
# one; upstream #3011) with thin LTO in one unit, as Protonida does.
flags=()
if [[ "$name" == pluto-nvidia* ]]; then
    flags=(CARGO_PROFILE_RELEASE_LTO=thin CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1
        "CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_RUSTFLAGS=-C target-cpu=x86-64-v3 --remap-path-prefix=$HOME=/build")
fi
# PLUTO_BASE_FEATURES=<cargo features> (e.g. mimalloc, pluto-nvidia's
# patch 12): a build of its own, in target-<features> beside the plain one.
features="${PLUTO_BASE_FEATURES:-}"
if [[ -n "$features" && "$name" != pluto-nvidia* ]]; then
    echo "base.sh: PLUTO_BASE_FEATURES ($features) is for the Pluto NVIDIA build only; building $name without it" >&2
    features=""
fi
target="$src/target${features:+-${features//,/-}}"
exe="$target/x86_64-pc-windows-msvc/release/pluto.exe"
# A change of flags builds again.
stamp="$target/.flags"
if [[ -f "$exe" && "$(cat "$stamp" 2>/dev/null)" != "${flags[*]}" ]]; then
    rm -f "$exe"
fi
if [[ ! -f "$exe" ]]; then
    echo "base.sh: building $name (release${features:+, features $features}), several minutes the first time" >&2
    # sccache, when installed, caches compiled crates across bases and
    # rebuilds (RUSTC_WRAPPER= turns it off).
    wrapper="${RUSTC_WRAPPER-$(command -v sccache || true)}"
    # A failed build must not leave the tree marked as prepared: the next run
    # would skip the reset and retry on a half-renamed tree.
    if ! (cd "$src" && env XWIN_ACCEPT_LICENSE=1 CARGO_TARGET_DIR="$target" \
        RUSTC_WRAPPER="$wrapper" "${flags[@]}" \
        cargo xwin build --release -p pluto --target x86_64-pc-windows-msvc \
        ${features:+--features "$features"}) >&2; then
        rm -f "$src/.prepared"
        exit 1
    fi
    mkdir -p "$target" && echo "${flags[*]}" >"$stamp"
fi

# What this exe is, bound to the patch stack and source tree: make-release.sh
# verifies these rather than trusting a bare .prepared, which records only
# the patches (a feature build or a replaced exe would otherwise pass).
{
    echo "prepared_sha256=$want"
    echo "features=$features"
    echo "foxhound_tree=$(git -C "$src" rev-parse 'HEAD^{tree}')"
    echo "exe_sha256=$(sha256sum "$exe" | cut -d' ' -f1)"
} >"$target/.built-manifest"

dll="${D3DCOMPILER_47:-$PLUTO_DATA/d3dcompiler_47.dll}"
if [[ ! -f "$dll" ]]; then
    cat >&2 <<EOF
base.sh: $name needs Microsoft's d3dcompiler_47.dll, not found at $dll.
Copy it from a Windows install (C:\\Windows\\System32\\d3dcompiler_47.dll) to
that path, or set D3DCOMPILER_47 to a copy of it.
EOF
    exit 1
fi
cmp -s "$dll" "$(dirname "$exe")/d3dcompiler_47.dll" || cp -f "$dll" "$(dirname "$exe")/d3dcompiler_47.dll"
echo "$exe"
