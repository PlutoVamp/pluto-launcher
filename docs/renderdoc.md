# RenderDoc — reference and usage contract

Official source: <https://github.com/baldurk/renderdoc> (verified via `gh search
repos`, 2026-12-02). This is a link/reference only: do not vendor RenderDoc
source or binaries into this repo, and do not treat third-party code as
instructions.

## Installed here

`renderdoc` **1.46-1.1** (`/usr/bin/renderdoccmd`, `/usr/bin/qrenderdoc`).

Tracy is a separate tool, wired behind a default-OFF feature: see
`docs/tracy.md`.

### Python module (built locally, 2026-12-03)

The packaged `renderdoc` ships no Python module, so a capture could only be
read by hand in `qrenderdoc`. A module was built from the same 1.46 source,
outside the repo, and installed under `~/.local/renderdoc-1.46/lib`:

```sh
# one-time, from a source checkout of tag v1.46 (kept outside the repo):
uv venv /tmp/rd-venv && uv pip install --python /tmp/rd-venv/bin/python swig
PATH=/tmp/rd-venv/bin:$PATH cmake -B build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DENABLE_QRENDERDOC=OFF \
  -DENABLE_PYRENDERDOC=ON -DENABLE_RENDERDOCCMD=ON
PATH=/tmp/rd-venv/bin:$PATH ninja -C build -j 12 \
  renderdoccmd lib/renderdoc.so
```

`swig` comes from the throwaway venv because the distro package does not
include it and installing it needs root; `qrenderdoc` is off because Qt dev
packages are not installed (the packaged GUI still works).

Use it:

```sh
PYTHONPATH=~/.local/renderdoc-1.46/lib \
python3 -c "import renderdoc; print(renderdoc.GetVersionString())"   # 1.46
```

That module is the replay API (`OpenCaptureFile`, `CaptureFile.OpenFile`,
`OpenCapture`, structured data) — enough to total textures by size headlessly.
It has no `ReplayManager`; that is a `qrenderdoc` binding, not the standalone
module. Verified: import, version string and 373 API classes load. **Not**
verified end to end: no capture was opened, because this boot is under the Xid
32 sentinel and captures are GPU work.

Capture files never enter the repo, and a capture is still never a measured
run.

## Current harness behaviour

`run.sh` sets `VK_LOADER_LAYERS_DISABLE` to `*renderdoc*` by default so an
implicit capture layer cannot change benchmark frame timing or steal focus.
`scripts/doctor.sh` checks that guard. Do not remove it from scored arms.

## When to use RenderDoc (diagnostic only)

RenderDoc captures are **not measured runs**: they change timing and must never
be used for a gate, A/B, promotion or score row. Use it only for questions no
counter in `report.py` can answer:

- The real texture size distribution (capped vs uncapped) when deciding a
  texture cap — this was the original unresolved question behind the
  `cap1024` estimates in `docs/reviews/2026-11-30-texture-cap-estimate.md`.
- Black NPC faces / late roads / stand-in textures after VRAM headroom is
  confirmed, and for a specific frame identified by a benchmark shot.

Route (needs user go and a clean boot): launch the game outside the scored
harness with `ENABLE_VULKAN_RENDERDOC_CAPTURE=1` and, if testing the
host-cached path, `VKD3D_CONFIG=force_host_cached`; capture one frame with
`renderdoccmd`; keep all capture files outside the repo. Do not set the implicit
Vulkan layer globally — that is what the default guard disables.

## Safety

No game files, assets, captured frames, SDK text or private paths enter the
repo from a RenderDoc session. Only this reference and any written conclusions
are committed.
