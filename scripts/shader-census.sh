#!/usr/bin/env bash
# Offline shader-corpus census: translate every dumped container with the
# runtime's own translator and tally refusals by reason. CPU only: no game,
# no GPU, no build of the runtime.
#
#   scripts/shader-census.sh <dir-of-.cdxil-dumps>
#
# The dumps come from a play run with PLUTO_SHADER_SAVE=<dir>, which must be a
# cache_dir (docs/asset-policy.md): they are the title's own shaders and never
# enter the repo, a log, a prompt or a reply.
#
# The translator runs on this PC at host wave 32 (what the card has), through
# a test-only file written into the prepared base tree; the next base.sh build
# cleans it up. Cargo is needed (the shader crate builds for the host).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
dir="${1:?usage: scripts/shader-census.sh <dir-of-.cdxil-dumps>}"
[[ -d "$dir" ]] || { echo "shader-census: no such directory: $dir" >&2; exit 2; }
compgen -G "$dir/*.cdxil" >/dev/null \
    || { echo "shader-census: no .cdxil containers in $dir (was PLUTO_SHADER_SAVE set to a cache_dir?)" >&2; exit 2; }

exe=$(env -u PLUTO_BASE_FEATURES PLUTO_BASE_PATH_ONLY=1 bash "$ROOT/scripts/base.sh" pluto-nvidia)
src=$(dirname "$(dirname "$(dirname "$(dirname "$exe")")")")
[[ -f "$src/crates/pluto-shader/Cargo.toml" ]] \
    || { echo "shader-census: not a prepared base tree: $src" >&2; exit 2; }

mkdir -p "$src/crates/pluto-shader/tests"
cat > "$src/crates/pluto-shader/tests/probe.rs" <<'EOF'
#[test]
fn probe_a_directory() {
    let Ok(dir) = std::env::var("PLUTO_PROBE_DIR") else { return };
    pluto_shader::emit::set_host_max_wave(32);
    let mut ok = 0usize;
    let mut errs: std::collections::BTreeMap<String, usize> = Default::default();
    let mut total = 0usize;
    for entry in std::fs::read_dir(&dir).unwrap() {
        let path = entry.unwrap().path();
        if path.extension().and_then(|e| e.to_str()) != Some("cdxil") {
            continue;
        }
        total += 1;
        let bytes = std::fs::read(&path).unwrap();
        match pluto_shader::emit::translate(&bytes) {
            Ok(_) => ok += 1,
            Err(e) => {
                let text = e.to_string();
                // Drop the per-shader offset so equal reasons group.
                let key = text
                    .split_once(": ")
                    .map(|(_, r)| r.to_string())
                    .unwrap_or(text);
                *errs.entry(key).or_default() += 1;
            }
        }
    }
    println!("CENSUS total={total} ok={ok} refused={}", total - ok);
    for (why, n) in errs {
        println!("CENSUS {n} x {why}");
    }
}
EOF

(cd "$src" && PLUTO_PROBE_DIR="$dir" cargo test -q -p pluto-shader --test probe probe_a_directory -- --nocapture)
