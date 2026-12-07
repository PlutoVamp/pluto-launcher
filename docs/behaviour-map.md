# Behaviour map (clean room)

A shared map of **what each subsystem does**, not a map of the title binary.
No function names, addresses, offsets, call graphs, bytes or extracted tables
from the title appear here. Labels are ours. Evidence is a test or a counter.

## Rules

- Describe behaviour in words: input, action, output, failure.
- A name is a hypothesis until a black-box test or a counted counter confirms it.
- Every row carries an evidence tag and a reproduction command or test.
- Never paste a name, offset or annotation from a binary-annotation project.
- Code-internal per-build hook data stays in private code/config; it is never
  copied into this file, a prompt, a log or a report.

Evidence tags follow `docs/asset-policy.md` / the board: `PROBED`, `LOG`,
`READ-FROM-CODE`, `CLAIMED`, `INFERRED`.

## Template

| ID | Subsystem | Observable behaviour | Trigger / input | Expected output | Counter or test | Evidence | Status |
|---|---|---|---|---|---|---|---|
| BM-001 | GPU submission | Submitting a batch of command lists completes before the next frame's work reads the result | submit N lists, then read a known buffer | read returns the submitted bytes | `submit_ms`, readback test | PROBED | open |
| BM-002 | Memory / write watch | A page is reported dirty only after a write, and a clean page stays clean | write one byte, query; then query without writing | one dirty report, then none | dirty-page count | PROBED | open |
| BM-003 | Texture upload | A changed texture reaches the card once per frame, not once per draw | change a texture, draw it twice | one upload, both draws see the new pixels | upload count, SSIM | LOG | open |

## How to add a row

1. Write the behaviour without naming a binary symbol.
2. Add the smallest black-box test or counter that would falsify it.
3. Mark it `CLAIMED` until the test or counter exists.
4. If the behaviour changes, add a new row; do not silently edit an old claim.
5. If a proposed label cannot be tested, leave it out.

## What stays out

- per-build offsets, byte patterns, function addresses, decompiled code;
- names taken from a public annotation repository;
- original title files, saves, shaders, textures, strings or screenshots;
- a call graph or “this function calls that function” derived from the binary.

Those belong in private code or not at all.
