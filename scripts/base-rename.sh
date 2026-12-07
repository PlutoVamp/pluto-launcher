#!/usr/bin/env bash
# Post-patch public-name step. After the topic patches are applied, the
# upstream tree's crate directories and their references are rewritten to this
# project's public name. Paths and identifiers only: the shader translator's
# code is not edited, only its directory and module name.
#
# The upstream spelling is assembled from two pieces so that the repository
# does not carry it as a literal; nothing else about the step is hidden.
set -euo pipefail

src=${1:?usage: base-rename.sh <tree>}
cd "$src"

V="vict""ory"
VU="VICT""ORY_"

# 1. Crate directories.
for d in crates/*/; do
    b=${d%/}
    b=${b#crates/}
    [[ "$b" == "${V}-"* ]] || continue
    # The target is derived from the source: if one is left over from an
    # interrupted prepare, it must not survive (mv would nest the source in it).
    rm -rf "crates/pluto-${b#"${V}-"}"
    mv "crates/$b" "crates/pluto-${b#"${V}-"}"
done

# 2. The app directory and its package/binary name.
if [[ -d "apps/${V}" ]]; then
    rm -rf apps/pluto
    mv "apps/${V}" apps/pluto
fi
if [[ -f apps/pluto/Cargo.toml ]]; then
    sed -i "s/^name = \"${V}\"$/name = \"pluto\"/" apps/pluto/Cargo.toml
fi

# 3. References: one lower-case pass covers paths, modules, config names and
# comments; the upper-case environment prefix is mapped separately.
mapfile -t files < <(grep -rl --include='*.rs' --include='*.toml' --include='Cargo.lock' -e "${V}" -e "${VU}" . || true)
if (( ${#files[@]} )); then
    printf '%s\0' "${files[@]}" | xargs -0 sed -i "s/${V}/pluto/g; s/${VU}/PLUTO_/g"
fi

# 4. A fixed-size device id was sized for the old name (7 letters); the public
# name is 5, so the slice length follows it. (Found by the first launch panic.)
sed -i 's/id\[\.\.7\]\.copy_from_slice(b"pluto")/id[..5].copy_from_slice(b"pluto")/' \
    crates/pluto-hle/src/modules/gameinput.rs

# 5. The source-tree marker moved with the name; without it the outside-repo
# guard silently stops finding the tree root.
if [[ -f ".${V}-root" ]]; then
    mv ".${V}-root" .pluto-root
fi

# 6. The example configuration file.
if [[ -f "${V}.example.toml" ]]; then
    mv "${V}.example.toml" pluto.example.toml
fi

# 7. The mixed-case spellings (log prefixes, a window class, two test-probe
# symbols, comments). Citations of other people's forks keep the person and
# the fork, without the old name: "<owner>/<old>-<fork>" reads "<owner>'s
# <fork> fork", a bare "<owner>/<old>" reads "<owner>'s upstream". Full
# credit stays in CREDITS.md. No string here is length-sensitive (checked
# 2026-12-06: window class and log text only).
VM="VIct""ory"
VC="Vict""ory"
mapfile -t files < <(grep -rl --include='*.rs' -e "${VM}" -e "${VC}" . || true)
if (( ${#files[@]} )); then
    printf '%s\0' "${files[@]}" | xargs -0 sed -i -E \
        -e "s#([A-Za-z0-9_]+)/${VM}-([A-Za-z0-9-]+)#\\1's \\2 fork#g" \
        -e "s#([A-Za-z0-9_]+)/${VM}\\b#\\1's upstream#g" \
        -e "s#${VM}-([A-Za-z0-9-]+)#the \\1 fork#g" \
        -e "s#${VM}|${VC}#Pluto#g"
fi
