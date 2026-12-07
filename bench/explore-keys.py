#!/usr/bin/env python3
"""explore-keys-v3.py --seed N --secs S [--start-at T]

Round-3 explorer input for bench.sh's key file (scratch copy; NOT the live
bench/explore-keys.py). Same line format as the live script: each line is
`<key> <hold s> <after s>` (after counted from when the game reads the line),
appended in-world just like BENCH_SCENARIO_KEYS.

v3 is v2 with exactly the three fixes the user asked for after round 2 (camera
pointing at sky/ground; no Lucia switch in any arm):

  1. Camera pitch. `I`/`K` are gone from `_sprint` entirely: a sprint keeps the
     view level. `_look` now nudges: `I` 0.2 s at +3.5, then `K` 0.2 s at
     +13.5, same length, so the view returns level. No single I/K hold is ever
     longer than 0.3 s. A nudge pair is emitted all-or-nothing, never split by
     a batch boundary (otherwise I without its K would pitch the view up).
  2. Lucia switch. Hold D-pad `Right` for 2.0 s at t, then tap RB (`E`) for
     0.2 s at t + SWITCH_OPEN (1.0 s default) while `Right` is still held. The
     old `Right`+`C` chord is gone: C is RT and on foot that is attack/fire.
     `E` stays in FORBIDDEN and `add()` raises on any `E` except inside this
     chord (it also re-checks the Right window and the >= 0.8 s gap at add
     time). A chord that a batch boundary would cut is skipped whole, never
     half-fed.
  3. SWITCH_OPEN is a named constant so the gap is easy to tune after the
     first smoke.

Unchanged from v2: fixed seeded macro blocks on an absolute timeline
(sprint/look/switch, plus the old vehicle slot now running a sprint), no
`Y`/`Z`/`Left`/`Up`/`Down`/`B`/menu keys, `S` as the on-foot unstuck (reverse),
seeded determinism, --seed/--secs/--start-at, a row that ends exactly on
--secs, EXPLORE_BLOCK_LOG JSONL, and per-batch straddle clamping.

Structured blocks (round 2/3). The input is a fixed sequence of macro blocks
laid on an absolute timeline, not per-second random picks, so an arm does not
wander to a parked car it cannot hotwire:

  sprint  (150-210 s)  run with W held, gentle A/D steering, one full 360
                       degree camera pan every ~20 s (four quarter turns in a
                       single direction, chosen once per segment), unstuck
                       routine (S backs up: left stick down). No I/K at all.
  look    (120-180 s)  stand still: slow 360 degree pan (four 2 s quarter turns
                       in one direction), short I/K nudge (0.2 s each) per
                       segment. Streams a full ring at eye level.
  switch  (150-210 s)  one Lucia switch (D-pad `Right` 2.0 s, RB `E` 0.2 s at
                       +SWITCH_OPEN), then a sprint tour from t+5 s.
  sprint  (120-180 s)  the slot that used to be the vehicle block: a sprint
                       tour, same duration range, so plan timing is unchanged.
                       No `Y` is ever pressed. The input layout has only a
                       `[foot]` section, so in a car `W` would not accelerate
                       (RT `C` does) and `C` on foot is attack/fire; driving
                       load comes back later in a state-aware version.

Order: each cycle shuffles sprint/look/switch with an RNG seeded from
(seed, cycle), then puts the extra sprint slot right after the sprint block.
Same seed -> same order and durations in every batch. The plan/action RNG tag
strings are kept from v2 ("explore-v2-plan"/"explore-v2-act") on purpose, so
v3's block order, durations, pan directions and steering are identical to the
v2 that was reviewed; only the tilt and the switch chord differ.

Never emitted: D-pad Left (opens the in-game phone), D-pad Up/Down, B/Backspace
(pad B), Esc/Tab/Menu/View/Back, Q (LB), X/Enter/F (combat, sprint-tap and
stick-click spam that aggravates NPCs), Z (LT, which on foot is aim and draws a
weapon), Y (enters a car the [foot]-only layout cannot drive), and C (RT: on
foot attack/fire). `E` (RB) exists only as the switch-chord tap; `Right` exists
only as the chord's D-pad hold.

`--start-at T` resumes the same absolute timeline at in-world second T: plans
and per-block RNGs are keyed by absolute time, so two 540 s batches produce the
same input as one 1080 s batch, holds that straddle the boundary are clamped to
it (movement is continuous), and the >= 60 s Lucia gap is carried across
batches. The one deliberate exception: an I/K nudge pair or a switch chord that
a boundary would split is dropped whole in both batches, so the camera can
never be left pitched and E can never be tapped into a wheel the boundary cut
short. The game reader caps `after` at 600 s, so a long arm is fed in batches
(g1stress.sh does that).

If EXPLORE_BLOCK_LOG names a file, main() appends one JSON line per block whose
start falls inside this batch (seed, block, start, dur, batch_start,
batch_secs); with the variable unset nothing is written. build()/plan() do no
I/O, so they are safe to import and test offline. Nothing here starts a game,
reads a save or touches the GPU.
"""
import argparse
import json
import os
import random
import sys

# Menu keys leave the world; B is the pad's B (Backspace in the built-in table);
# Q/E are LB/RB (E is the switch-chord tap and is let through only there); X/
# Enter/F are the old aggression spam; Z is LT, which on foot is aim (drawing a
# weapon); C is RT, on foot attack/fire (the old switch used it); Y would enter
# a car the [foot]-only layout cannot then drive, so no Y at all.
FORBIDDEN = {
    "Esc", "Escape", "Tab", "Back", "Backspace", "Menu", "View",
    "B", "b", "Q", "E", "X", "Enter", "F", "Z", "Y", "C",
}
# D-pad Left opens the in-game phone on this title; nothing here closes it.
PHONE = {"Left"}
# D-pad Up/Down taps proved useless noise (and Up is close to the phone key).
DEADPAD = {"Up", "Down"}

BLOCK_KINDS = ("sprint", "look", "switch")
# Seconds per block; 2-4 minutes as the user asked.
DURATION = {
    "sprint": (150.0, 210.0),
    "look": (120.0, 180.0),
    "switch": (150.0, 210.0),
    # The slot that used to be the vehicle block keeps its duration range so the
    # plan timing is unchanged; it runs a sprint tour and never presses Y.
    "vehicle_slot": (120.0, 180.0),
}
SEG = 20.0           # sprint/look segment: one 360 degree pan per segment

# Camera pitch (v3): a nod up then back down, same length, always paired.
NUDGE = 0.2          # seconds per I/K hold; must stay <= 0.3
NUDGE_UP_AT = 3.5    # I goes down this far into a look segment
NUDGE_DOWN_AT = 13.5  # K follows here: the same 0.2 s, back to level

# Lucia switch (v3): hold D-pad Right until the wheel shows, tap RB (E) while
# Right is still held, then release. C (RT) is no longer part of it.
SWITCH_AT = 2.0          # chord start, seconds into a switch block
SWITCH_RIGHT_HOLD = 2.0  # D-pad Right hold that opens the character wheel
SWITCH_OPEN = 1.0        # RB tap this long after Right went down (tune here)
SWITCH_TAP_HOLD = 0.2    # RB (E) tap length
SWITCH_MIN_OPEN = 0.8    # a tap sooner than this is too early for the wheel
SWITCH_GAP = 60.0        # never two Lucia switches closer than this, across batches

# Fail at import, not mid-run, if the chord constants are tuned into nonsense.
if not 0.0 < SWITCH_TAP_HOLD <= 0.5:
    raise ValueError("SWITCH_TAP_HOLD out of range")
if SWITCH_OPEN < SWITCH_MIN_OPEN:
    raise ValueError("SWITCH_OPEN is sooner than SWITCH_MIN_OPEN")
if SWITCH_OPEN + SWITCH_TAP_HOLD > SWITCH_RIGHT_HOLD:
    raise ValueError("the RB tap must end while D-pad Right is still held")
if NUDGE <= 0.0 or NUDGE > 0.3:
    raise ValueError("NUDGE must be positive and <= 0.3 s")


def fmt(v):
    # Three decimals: a fractional batch still ends exactly on --secs.
    return f"{v:.3f}".rstrip("0").rstrip(".")


def plan(seed, until):
    """Blocks from second 0 up to at least `until`.

    Depends only on (seed, cycle index), never on `until`, so any prefix is
    identical whatever batch asks for it: the timeline is shared by all batches.
    """
    blocks = []
    t = 0.0
    cycle = 0
    while t < until:
        rng = random.Random(f"explore-v2-plan:{seed}:{cycle}")
        order = list(BLOCK_KINDS)
        rng.shuffle(order)
        # The old vehicle slot, now a sprint block with the same duration.
        slots = [(k, k) for k in order]
        slots.insert(order.index("sprint") + 1, ("sprint", "vehicle_slot"))
        for kind, dur_key in slots:
            lo, hi = DURATION[dur_key]
            dur = round(rng.uniform(lo, hi), 1)
            blocks.append({"kind": kind, "start": round(t, 1), "dur": dur})
            t = round(t + dur, 1)
        cycle += 1
    return blocks


def _rng(seed, tag):
    """Per-block RNG keyed by absolute time, so a block is batch-independent."""
    return random.Random(f"explore-v2-act:{seed}:{tag}")


def _emitters(rows, start_at, end):
    """add()/pair() bound to one batch window; see the module docstring.

    `rows` collects (after, key, hold). add() raises on every forbidden key and
    lets `E` through only inside a D-pad `Right` hold of a switch chord (it
    re-checks the Right window and the >= SWITCH_MIN_OPEN gap itself). pair()
    emits both keys or neither.
    """
    secs = end - start_at

    def add(key, hold, at, allow_e=False):
        if allow_e and key != "E":
            raise ValueError("allow_e is only for the RB tap (E)")
        if (key in FORBIDDEN and not allow_e) or key in PHONE or key in DEADPAD:
            raise ValueError(f"key {key!r} is not allowed")
        if at + hold <= start_at:          # wholly before this batch
            return False
        if at < start_at:                  # straddles the start: keep the rest
            hold -= start_at - at
            at = start_at
        after = at - start_at
        if after >= secs:                  # no room left in this batch
            return False
        remaining = secs - after
        if hold > remaining:               # never run past the batch end
            hold = remaining
        if allow_e:
            lo, hi = after, after + hold
            holders = [(a, h) for a, k, h in rows
                       if k == "Right" and a <= lo and a + h >= hi]
            if not holders:
                raise ValueError("RB tap outside a D-pad Right hold")
            if lo - holders[0][0] < SWITCH_MIN_OPEN - 1e-9:
                raise ValueError("RB tap too soon after D-pad Right went down")
        rows.append((after, key, hold))
        return True

    def pair(key_a, hold_a, at_a, key_b, hold_b, at_b):
        """Both holds or neither: a split would leave the view pitched."""
        lo = min(at_a, at_b)
        hi = max(at_a + hold_a, at_b + hold_b)
        if lo < start_at or hi > end + 1e-9:   # a boundary would split it
            return False
        if not (add(key_a, hold_a, at_a) and add(key_b, hold_b, at_b)):
            raise ValueError("paired hold half-emitted")
        return True

    return add, pair


def _sprint(add, start, end, rng):
    """Run on, panning a full 360 every ~20 s, with the unstuck routine.

    No I/K: the camera stays level while running (v3 fix 1).
    """
    seg = start
    while seg < end - 2.0:
        span = min(SEG, end - seg)
        add("W", max(0.5, min(15.0, span - 1.0)), seg)       # run straight
        add(rng.choice(("A", "D")), 1.2, seg + span * 0.35)  # gentle steering
        pan_dir = rng.choice(("L", "J"))                     # one direction
        for i in range(4):                                   # full 360 degree pan
            at = seg + 1.0 + i * 2.5
            if at + 1.0 <= seg + span:
                add(pan_dir, 1.0, at)
        # Unstuck: back up (S is left stick down; LT would aim a weapon), turn, go.
        if seg + 17.5 <= seg + span:
            add("S", 2.0, seg + 15.5)
        if seg + 18.5 <= seg + span:
            add(rng.choice(("A", "D")), 1.0, seg + 17.5)
        if seg + 20.0 <= seg + span:
            add("W", 2.0, seg + 18.0)
        seg += SEG


def _look(add, pair, start, end, rng):
    """Stand still: slow 360 degree pan plus a short paired I/K nod."""
    seg = start
    while seg < end - 2.0:
        span = min(SEG, end - seg)
        pan_dir = rng.choice(("L", "J"))         # one direction: a full 360
        for i in range(4):                       # 2 s quarter turns: slow 360
            at = seg + 1.0 + i * 5.0
            if at + 2.0 <= seg + span:
                add(pan_dir, 2.0, at)
        # I 0.2 s then K 0.2 s: a small nod and back, so the view stays level.
        # All or nothing, and only when both ends fit inside this segment.
        if seg + NUDGE_DOWN_AT + NUDGE <= seg + span:
            pair("I", NUDGE, seg + NUDGE_UP_AT,
                 "K", NUDGE, seg + NUDGE_DOWN_AT)
        seg += SEG


def build(seed, secs, start_at=0.0):
    """Return the key lines for one batch, sorted by their 'after' time."""
    if secs <= 0:
        raise ValueError("--secs must be > 0")
    end = start_at + secs
    rows = []
    add, pair = _emitters(rows, start_at, end)

    last_switch = -1e9                     # absolute time, carried over batches
    for b in plan(seed, end):
        kind, start, dur = b["kind"], b["start"], b["start"] + b["dur"]
        if kind == "switch":
            at = start + SWITCH_AT
            if at - last_switch >= SWITCH_GAP:   # absolute timeline, batch-free
                last_switch = at
                # Only a chord wholly inside this batch: never tap E into a
                # wheel that a batch boundary cut short.
                if at >= start_at and at + SWITCH_RIGHT_HOLD <= end + 1e-9:
                    add("Right", SWITCH_RIGHT_HOLD, at)
                    add("E", SWITCH_TAP_HOLD, at + SWITCH_OPEN, allow_e=True)
            _sprint(add, start + 5.0, dur, _rng(seed, start))
        elif kind == "sprint":
            _sprint(add, start, dur, _rng(seed, start))
        elif kind == "look":
            _look(add, pair, start, dur, _rng(seed, start))
        else:  # a plan kind nobody emits keys for is a bug, not a no-op
            raise ValueError(f"unknown block kind {kind!r}")

    # Land exactly on the batch end so a unit test can check total duration.
    add("W", min(1.0, secs), end - min(1.0, secs))

    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return [f"{key} {fmt(hold_s)} {fmt(after)}" for after, key, hold_s in rows]


def block_log(seed, secs, start_at):
    """Blocks whose start falls inside this batch, as JSON-ready dicts."""
    end = start_at + secs
    out = []
    for b in plan(seed, end):
        if start_at <= b["start"] < end:
            out.append({
                "seed": seed,
                "block": b["kind"],
                "start": b["start"],
                "dur": b["dur"],
                "batch_start": start_at,
                "batch_secs": secs,
            })
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, required=True,
                    help="RNG seed; identical seeds give byte-identical files")
    ap.add_argument("--secs", type=float, required=True,
                    help="batch length in seconds (keep <= 599 for the layer's after cap)")
    ap.add_argument("--start-at", type=float, default=0.0,
                    help="in-world second this batch resumes the timeline (default 0)")
    a = ap.parse_args(argv)
    if a.secs <= 0:
        ap.error("--secs must be > 0")
    if a.start_at < 0:
        ap.error("--start-at must be >= 0")
    if a.secs >= 600:
        print("explore-keys-v3: warning: secs >= 600; the reader caps 'after' at 600 s, "
              "split the run into batches", file=sys.stderr)
    for line in build(a.seed, a.secs, a.start_at):
        print(line)
    log = os.environ.get("EXPLORE_BLOCK_LOG")
    if log:
        try:
            with open(log, "a", encoding="utf-8") as f:
                for row in block_log(a.seed, a.secs, a.start_at):
                    f.write(json.dumps(row, sort_keys=True) + "\n")
        except OSError as e:
            print(f"explore-keys-v3: block log not written: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
