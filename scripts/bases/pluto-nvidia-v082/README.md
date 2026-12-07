# pluto-nvidia-v082 base (A5, 2026-12-01)

The rebased foxhound v0.8.2 tree already contains all ten `b90/*.patch` fixes,
merged and resolved; there are deliberately **no `.patch` files here**. The
source is fetched from the local bare repo persisted in A3:

`~/.cache/pluto/foxhound-v082-rebase/rebase-src.git` at
`03589f6f2540e8ea6a1df7d823d8d893b0a93883`.

`scripts/base.sh` gives this base the same AVX2/thin-LTO flags as
`pluto-nvidia`, and `run.sh` gives it the same settings, so an A/B arm changes
only `PLUTO_BUILD` plus the documented OFF pins. Landing it into the real
stack is still gated; this base is only for the A/B.
