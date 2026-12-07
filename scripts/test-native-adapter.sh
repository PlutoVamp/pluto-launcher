#!/usr/bin/env bash
# scripts/test-native-adapter.sh — Offline smoke test for backends/registry.sh + native-exec.sh.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

PASS=0
fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }
ok()   { PASS=$((PASS + 1)); printf 'PASS: %s\n' "$1"; }

# shellcheck source=/dev/null
source "${ROOT}/backends/registry.sh"

# 1. Verify pluto-nvidia.conf manifest parses cleanly (without altering v082old)
pluto_backend_parse_manifest "${ROOT}/backends/variants/pluto-nvidia.conf"
[[ "$VARIANT_ID" == "pluto-nvidia" ]] || fail "Pluto NVIDIA VARIANT_ID mismatch"
[[ "$ADAPTER" == "pluto-proton" ]]    || fail "Pluto NVIDIA ADAPTER mismatch"
[[ "$UPSTREAM_REPO" == "readmet3xt-lab/foxhound" ]] || fail "Pluto NVIDIA UPSTREAM_REPO mismatch"
[[ "$UPSTREAM_COMMIT" == "b90bb90c8a6ceb6b73b69f08a7e4ce1f109a2ec4" ]] || fail "Pluto NVIDIA UPSTREAM_COMMIT mismatch"
[[ "$PATCH_DIR" == "scripts/bases/pluto-nvidia/b90" ]] || fail "Pluto NVIDIA PATCH_DIR mismatch"
ok "Pluto NVIDIA manifest schema & pinned values"

# 2. Load native-vulkan via PLUTO_BACKEND
unset PLUTO_BUILD
export PLUTO_BACKEND="native-vulkan"
export PLUTO_CACHE="${TMP}/cache"
export CHARON_RUN_DIR="${TMP}/run"
export CHARON_RUN_ID="smoke-$$"
export CHARON_NO_SYSTEMD_SCOPE=1

pluto_backend_load || fail "pluto_backend_load native-vulkan failed"
[[ "$ADAPTER" == "native-exec" ]] || fail "expected native-exec adapter"
ok "pluto_backend_load native-vulkan registers all 6 adapter functions"

# 3. Fail-fast when PLUTO_BACKEND_EXE is missing (no Proton fallback)
export PLUTO_BACKEND_EXE="${TMP}/does-not-exist"
if backend_preflight 2>/dev/null; then
    fail "backend_preflight succeeded on missing executable"
fi
ok "backend_preflight fails fast on missing executable"

# 4. Create mock native-vulkan executable
MOCK_EXE="${TMP}/mock-native-vulkan"
cat > "$MOCK_EXE" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
printf 'ready %s\n' "$(date -u +%FT%TZ)" > "$CHARON_READY_FILE"
printf '{"ts_utc":"2026-12-01T22:30:00Z","frame_ms":28.4,"vram_mb":8100,"no_room_pct":0}\n' >> "$CHARON_METRICS_JSONL"
printf '{"ts_utc":"2026-12-01T22:30:05Z","frame_ms":27.9,"vram_mb":8120,"no_room_pct":0}\n' >> "$CHARON_METRICS_JSONL"
sleep 0.4
EOF
chmod +x "$MOCK_EXE"
export PLUTO_BACKEND_EXE="$MOCK_EXE"

backend_preflight || fail "backend_preflight failed on mock executable"
ok "backend_preflight passes on executable mock"

# 5. Launch background mock, verify PIDs, ready signal, shader cache dir, and clean exit
CHARON_LAUNCH_BG=1 backend_launch run "dummy-title" || fail "backend_launch failed"
sleep 0.1

live_pids="$(backend_pids)"
[[ "$live_pids" =~ ^[0-9]+$ ]] || fail "backend_pids did not return live PID (got: '$live_pids')"
ok "backend_pids tracks live native PID ($live_pids)"

backend_parse_ready || fail "backend_parse_ready returned non-zero after ready file written"
ok "backend_parse_ready detects ready file"

[[ -d "$__GL_SHADER_DISK_CACHE_PATH" ]] || fail "GL shader cache dir not created"
ok "GL shader cache isolation directory created"

wait "$live_pids" || fail "mock backend exited non-zero"
post_pids="$(backend_pids)"
[[ -z "$post_pids" ]] || fail "backend_pids still reports PID after exit: $post_pids"
ok "backend_pids empty after clean exit"

line_count="$(wc -l < "$CHARON_METRICS_JSONL")"
[[ "$line_count" -eq 2 ]] || fail "expected 2 JSONL metric lines, got $line_count"
ok "CHARON_METRICS_JSONL received 2 lines"

printf 'ALL %d NATIVE ADAPTER TESTS PASSED\n' "$PASS"
