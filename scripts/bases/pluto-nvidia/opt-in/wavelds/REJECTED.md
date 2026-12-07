# REJECTED — do not build or enable

This folder holds the static LDS-disjointness proof and its IR adapter for
lowering `group=64` programs to two 32-lane host waves. The lever was already
dropped by its own gate (`I-0074`, F-0137/F-0138: 0 of 7 real containers
accepted), and the independent soundness review of 2026-12-07 found it
**unsound as a proof** — several accepted programs would let the two host
waves race on the same LDS dword.

Verdict: **REJECT**. The `pluto-nvidia-wavelds` build was removed from
`scripts/base.sh`; there is no switch or build that compiles this code. The
patches stay as the record of the rejected approach.

Confirmed defects to fix before any re-enable (details in
`docs/reviews/2026-12-07-wavelds-soundness-review.md`):

1. `Operand::Scalar` keys a uniform value by its physical SGPR code, not by
   the SSA value, so two different values that reuse `s0` share a base and
   look disjoint.
2. `add` maps `Some(x) + Some(x)` to `Some(x)` (x + x is not x).
3. `eval_or` uses `hia | hib` as the offset bound, which is not an upper
   bound, and never checks that the lane bits sit below `half_coeff`.
4. `v_add_lshl_u32` is evaluated as `a + (b << k)` instead of `(a + b) << k`;
   `bfe`, `and_range`, `*_co_ci_*`, `v_ashr*` and `v_madmk_f32` have their own
   unsound or missing cases.
5. DS decoding: `name.contains("_2")` never matches `ds_read2_*`/`ds_write2_*`
   (dual offsets dropped, and `offset1 << 8` on single-offset ops dropped);
   `width()` skips `ds_read_u8/i8/u16/i16` and the `_u32`/`_i32`/`_f32`/`_u64`
   atomics; `writes()` misses `ds_wrxchg_*`/`ds_cmpst_*`.
6. `atom_for_half` applies signed `i64` intervals to `*_i32` compares and
   ignores 32-bit wraparound.

Also: `operand` calls `value_inner` directly, bypassing `value()`'s memo and
its `CrossLanePoison` for cross-lane sources, so the 2D/3D tid seeding is not
reached as intended.
