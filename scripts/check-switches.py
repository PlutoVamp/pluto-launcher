#!/usr/bin/env python3
"""Every switch the runtime reads has one row in docs/switches.tsv, and back.

The switch list used to live in a spreadsheet: 543 rows of prose, generated
from some other tree, with no key back to the code.  It drifted by ~20 % in a
week.  This check owns the part a spreadsheet cannot: the set of names, where
each one is read, and whether its description still resolves.

Source of truth is the patched tree scripts/base.sh compiles (the base under
$PLUTO_CACHE/bases/), because the b90 patches add switches that upstream
does not have.  `--write` refreshes `source` and the row set while keeping each
row's description, so the prose stays reviewable as a diff.

    scripts/check-switches.py            # gate
    scripts/check-switches.py --write    # after a base/patches change
    scripts/check-switches.py --self-test
"""
import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "docs" / "switches.tsv"
SKIP = {"PLUTO_", "PLUTO_A", "PLUTO_B"}  # test fixtures, not switches
NAME = re.compile(r"^PLUTO_[A-Z0-9_]+$")
LITERAL = re.compile(r'"(PLUTO_[A-Z0-9_]+)"')
HEADER = (
    "# Switches the runtime reads, one row each.\n"
    "# Checked by scripts/check-switches.py against the patched tree; --write refreshes it.\n"
    "# source: file that reads the name. player: yes when the F1 menu exposes it.\n"
    "# Empty description: internal switch no one has written up yet.\n"
    "# switch\tsource\tplayer\tdescription\n"
)


def default_base():
    """The tree matching scripts/base.sh's pinned commit, else the newest."""
    text = (ROOT / "scripts" / "base.sh").read_text(encoding="utf-8")
    m = re.search(r"^\s*commit=([0-9a-f]{40})", text, re.M)
    commit = m.group(1) if m else ""
    cache = Path(os.environ.get("PLUTO_CACHE")
                 or Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "pluto")
    # The shipping base first: an opt-in build beside it (e.g.
    # pluto-nvidia-alloctrace) reads switches the table does not carry, and
    # sorting alone would pick it.
    if commit:
        exact = cache / "bases" / f"pluto-nvidia-{commit[:12]}"
        if exact.is_dir():
            return exact
    bases = sorted((cache / "bases").glob("pluto-nvidia-*"))
    for base in bases:
        if commit and commit[:12] in base.name:
            return base
    return bases[-1] if bases else None


def live_switches(base):
    """Names read as string literals in Rust sources, and the best place each is read."""
    names = set()
    best = {}
    files = [p for p in base.rglob("*.rs") if "target" not in p.parts]
    for path in files:
        rel = path.relative_to(base)
        is_test = ("test" in path.name.lower() or "tests" in rel.parts)
        for n, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            for name in LITERAL.findall(line):
                names.add(name)
                rank = (is_test, "env::" not in line, rel.parts[0] != "crates", str(rel), n)
                if name not in best or rank < best[name][0]:
                    best[name] = (rank, str(rel))
    names -= SKIP
    source = {k: v[1] for k, v in best.items() if k in names}
    return names, source


def read_rows(path):
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t", 3)
        if len(parts) != 4:
            raise ValueError(f"{path}: not 4 tab-separated fields: {line[:80]!r}")
        rows.append(tuple(parts))
    return rows


def validate(live, source, rows, base):
    """Return human-readable errors; empty means the table matches the tree."""
    errors = []
    seen = set()
    for name, where, player, desc in rows:
        if not NAME.match(name):
            errors.append(f"bad switch name: {name!r}")
        if name in seen:
            errors.append(f"duplicate row: {name}")
        seen.add(name)
        if player not in ("yes", "no"):
            errors.append(f"{name}: player must be yes or no, not {player!r}")
        if player == "yes" and not desc:
            errors.append(f"{name}: player-facing row has no description")
        try:
            if f'"{name}"' not in (base / where).read_text(errors="ignore"):
                errors.append(f"{name}: {where} does not read {name}")
        except OSError:
            errors.append(f"{name}: source {where!r} is not a readable file")
        for ref in re.findall(r"PLUTO_[A-Z0-9_]+", desc):
            if ref not in live:
                errors.append(f"{name}: description names {ref}, which the tree does not read")
        if re.search(r"darner", desc, re.I):
            errors.append(f"{name}: description still says Darner")
    missing = sorted(live - seen)
    extra = sorted(seen - live)
    if missing:
        errors.append(f"{len(missing)} switches read by the tree but absent from the table: "
                      + ", ".join(missing[:12]) + (" ..." if len(missing) > 12 else ""))
    if extra:
        errors.append(f"{len(extra)} table rows the tree does not read: "
                      + ", ".join(extra[:12]) + (" ..." if len(extra) > 12 else ""))
    return errors


def write_table(live, source, rows, path):
    old = {name: (player, desc) for name, _, player, desc in rows}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(HEADER)
        for name in sorted(live):
            player, desc = old.get(name, ("no", ""))
            fh.write(f"{name}\t{source[name]}\t{player}\t{desc}\n")
    return sum(1 for n in live if old.get(n, ("", ""))[1])


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "crates").mkdir()
        (base / "crates" / "a.rs").write_text('let a = "PLUTO_ONE";\nlet b = "PLUTO_TWO";\n')
        live, source = live_switches(base)
        good = [("PLUTO_ONE", "crates/a.rs", "yes", "The first switch."),
                ("PLUTO_TWO", "crates/a.rs", "no", "")]
        assert not validate(live, source, good, base), validate(live, source, good, base)
        cases = {
            "missing row": good[:1],
            "extra row": good + [("PLUTO_THREE", "crates/a.rs", "no", "")],
            "wrong file": [("PLUTO_ONE", "crates/missing.rs", "yes", "x"), good[1]],
            "player without text": [("PLUTO_ONE", "crates/a.rs", "yes", ""), good[1]],
            "dead reference": [("PLUTO_ONE", "crates/a.rs", "yes", "See PLUTO_NINE."), good[1]],
            "old brand": [("PLUTO_ONE", "crates/a.rs", "yes", "Darner does it."), good[1]],
        }
        for label, rows in cases.items():
            if not validate(live, source, rows, base):
                raise AssertionError(f"self-test: {label} was accepted")
        out = base / "out.tsv"
        write_table(live, source, good, out)
        assert read_rows(out) == good, read_rows(out)
    print("check-switches.py: self-test ok")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", type=Path, help="patched tree to read (default: the pinned base)")
    ap.add_argument("--write", action="store_true", help="refresh the row set and sources")
    ap.add_argument("--allow-missing", action="store_true", help="pass when no base is built")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()

    base = args.base or default_base()
    if base is None or not base.is_dir():
        if args.allow_missing:
            print("check-switches.py: skip (no patched base; run scripts/base.sh)")
            return 0
        print("check-switches.py: no patched base; pass --base or run scripts/base.sh", file=sys.stderr)
        return 1

    live, source = live_switches(base)
    if not live:
        print(f"check-switches.py: no PLUTO_* reads under {base}", file=sys.stderr)
        return 1
    rows = read_rows(TABLE)
    if args.write:
        described = write_table(live, source, rows, TABLE)
        print(f"check-switches.py: wrote {len(live)} switches ({described} described) to {TABLE}")
        return 0

    errors = validate(live, source, rows, base)
    if errors:
        for error in errors:
            print(f"check-switches.py: {error}", file=sys.stderr)
        print(f"check-switches.py: {len(errors)} error(s); run with --write to refresh sources",
              file=sys.stderr)
        return 1
    undocumented = sum(1 for _, _, _, desc in rows if not desc)
    print(f"check-switches.py: ok ({len(rows)} switches, {undocumented} without a description)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
