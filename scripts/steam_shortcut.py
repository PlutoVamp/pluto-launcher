#!/usr/bin/env python3
"""Add or remove Pluto Launcher as a non-Steam game in Steam.

Steam keeps non-Steam entries per account in a binary VDF file:

    userdata/<id>/config/shortcuts.vdf

This script edits that file directly. Because Steam rewrites the file when it
closes, it refuses to run while Steam is up (``--force`` overrides), makes a
timestamped backup before the first write and replaces the file atomically.
It never starts Steam or the game.

    scripts/steam_shortcut.py             add the entry (or update ours)
    scripts/steam_shortcut.py --remove    take our entry out again
    scripts/steam_shortcut.py --dry-run   say what would change, write nothing
    scripts/steam_shortcut.py --user ID   only this Steam account
    ... --force                           write even while Steam is running

The entry runs this checkout's ``play.sh`` with its working directory in the
repository. A bare ``play.sh`` opens Pluto Launcher, whose Play button starts
the game, so the entry works in Big Picture and in Steam Deck's game mode.

Standard library only; Python 3.10+.
"""

from __future__ import annotations

import argparse
import os
import shutil
import struct
import sys
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

APP_NAME = "Pluto Launcher"
ROOT = Path(__file__).resolve().parent.parent

# Binary VDF type bytes used in shortcuts.vdf.
T_MAP = 0x00
T_STRING = 0x01
T_INT32 = 0x02
T_END = 0x08
# Types this script can carry through unchanged (length in bytes where fixed).
_RAW_LEN = {0x03: 4, 0x04: 4, 0x06: 4, 0x07: 8, 0x0A: 8}

# The fields Steam writes for a non-Steam entry, in its own order. ``None``
# means "computed for this entry"; the others are defaults for a new entry and
# are left alone when an existing entry already has them (play time, a user's
# hidden flag, an icon, collection tags).
_STANDARD = (
    ("appid", "int32", None),
    ("AppName", "str", APP_NAME),
    ("Exe", "str", None),
    ("StartDir", "str", None),
    ("icon", "str", ""),
    ("ShortcutPath", "str", ""),
    ("LaunchOptions", "str", ""),
    ("IsHidden", "int32", 0),
    ("AllowDesktopConfig", "int32", 1),
    ("AllowOverlay", "int32", 1),
    ("OpenVR", "int32", 0),
    ("Devkit", "int32", 0),
    ("DevkitGameID", "str", ""),
    ("DevkitOverrideAppID", "int32", 0),
    ("LastPlayTime", "int32", 0),
    ("FlatpakAppID", "str", ""),
)
_DEFAULTS = {name: default for name, _, default in _STANDARD}


class VdfError(Exception):
    """The file is not a binary VDF we can read."""


class Field:
    """One named value inside a map. ``kind`` is map/str/int32/raw."""

    __slots__ = ("name", "kind", "value", "raw_type")

    def __init__(self, name, kind, value, raw_type=None):
        self.name = name
        self.kind = kind
        self.value = value
        self.raw_type = raw_type


class Entry:
    """One shortcut: its key ("0", "1", ...), parsed fields and exact bytes."""

    __slots__ = ("key", "fields", "raw")

    def __init__(self, key, fields, raw):
        self.key = key
        self.fields = fields
        self.raw = raw


class Document:
    """The whole file: the "shortcuts" map plus whatever followed it."""

    __slots__ = ("entries", "tail")

    def __init__(self, entries, tail=b"\x08"):
        self.entries = entries
        # Bytes after the root map's 0x08. Steam ends the file with a second
        # 0x08; keeping this verbatim is what makes an unchanged file
        # round-trip byte for byte.
        self.tail = tail

    def to_bytes(self) -> bytes:
        out = bytearray(b"\x00shortcuts\x00")
        for entry in self.entries:
            out += entry.raw
        out += b"\x08"
        out += self.tail
        return bytes(out)


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def u8(self) -> int:
        if self.pos >= len(self.data):
            raise VdfError("unexpected end of file")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def take(self, count: int) -> bytes:
        end = self.pos + count
        if end > len(self.data):
            raise VdfError("unexpected end of file")
        chunk = self.data[self.pos:end]
        self.pos = end
        return chunk

    def cstr(self) -> str:
        end = self.data.find(b"\x00", self.pos)
        if end < 0:
            raise VdfError("unterminated string")
        chunk = self.data[self.pos:end]
        self.pos = end + 1
        return chunk.decode("utf-8", "surrogateescape")

    def wstring_raw(self) -> bytes:
        """UTF-16LE up to and including its two-byte terminator, as bytes."""
        start = self.pos
        while True:
            if self.pos + 2 > len(self.data):
                raise VdfError("unterminated wide string")
            if self.data[self.pos:self.pos + 2] == b"\x00\x00":
                self.pos += 2
                return self.data[start:self.pos]
            self.pos += 2


def _cstr(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape") + b"\x00"


def _parse_fields(reader: _Reader) -> list[Field]:
    fields: list[Field] = []
    while True:
        kind = reader.u8()
        if kind == T_END:
            return fields
        name = reader.cstr()
        if kind == T_MAP:
            fields.append(Field(name, "map", _parse_fields(reader)))
        elif kind == T_STRING:
            fields.append(Field(name, "str", reader.cstr()))
        elif kind == T_INT32:
            fields.append(Field(name, "int32", struct.unpack("<i", reader.take(4))[0]))
        elif kind == 0x05:  # wide string: rare here, carried as raw bytes
            fields.append(Field(name, "raw", reader.wstring_raw(), 0x05))
        elif kind in _RAW_LEN:
            fields.append(Field(name, "raw", reader.take(_RAW_LEN[kind]), kind))
        else:
            raise VdfError(f"unsupported VDF type 0x{kind:02x} for field {name!r}")


def _write_field(out: bytearray, field: Field) -> None:
    if field.kind == "map":
        out += b"\x00"
        out += _cstr(field.name)
        for child in field.value:
            _write_field(out, child)
        out += b"\x08"
    elif field.kind == "str":
        out += b"\x01"
        out += _cstr(field.name)
        out += field.value.encode("utf-8", "surrogateescape")
        out += b"\x00"
    elif field.kind == "int32":
        out += b"\x02"
        out += _cstr(field.name)
        out += struct.pack("<i", field.value)
    elif field.kind == "raw":
        out.append(field.raw_type)
        out += _cstr(field.name)
        out += field.value
    else:  # pragma: no cover - only this module builds Field objects
        raise VdfError(f"cannot write field kind {field.kind!r}")


def _serialize_entry(key: str, fields: list[Field]) -> bytes:
    out = bytearray(b"\x00")
    out += _cstr(key)
    for field in fields:
        _write_field(out, field)
    out += b"\x08"
    return bytes(out)


def parse_document(data: bytes) -> Document:
    """Parse a shortcuts.vdf. Raises VdfError if it is not one."""
    if not data:
        return Document([], b"\x08")
    reader = _Reader(data)
    root_type = reader.u8()
    root_key = reader.cstr()
    if root_type != T_MAP or root_key != "shortcuts":
        raise VdfError("not a Steam shortcuts file (root is not 'shortcuts')")
    entries: list[Entry] = []
    while True:
        start = reader.pos
        kind = reader.u8()
        if kind == T_END:
            break
        if kind != T_MAP:
            raise VdfError(
                f"shortcut entry {len(entries)} is not a map (type 0x{kind:02x})"
            )
        key = reader.cstr()
        fields = _parse_fields(reader)
        entries.append(Entry(key, fields, data[start:reader.pos]))
    return Document(entries, data[reader.pos:])


def _field(entry: Entry, name: str) -> Field | None:
    for field in entry.fields:
        if field.name == name:
            return field
    return None


def _string_field(entry: Entry, name: str) -> str:
    field = _field(entry, name)
    return field.value if field is not None and field.kind == "str" else ""


def _quoted(path: Path | str) -> str:
    text = str(path)
    if '"' in text:
        raise VdfError(f"cannot write a path containing a double quote: {text!r}")
    return f'"{text}"'


def unquote(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1]
    return text


def shortcut_appid(exe_field: str, app_name: str = APP_NAME) -> int:
    """Steam's id for a non-Steam shortcut, as an unsigned 32-bit integer.

    Steam hashes the ``Exe`` string exactly as stored (with its quotes)
    followed by ``AppName``, then sets the high bit. The stored ``appid``
    field is the same number as a signed int32.
    """
    crc = zlib.crc32((exe_field + app_name).encode("utf-8")) & 0xFFFFFFFF
    return crc | 0x80000000


def _as_int32(value: int) -> int:
    return value - 0x100000000 if value >= 0x80000000 else value


def _same_path(left: str, right: str) -> bool:
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except OSError:
        return os.path.abspath(left) == os.path.abspath(right)


def _is_ours(entry: Entry, exe_field: str) -> bool:
    """An entry this script wrote: the same Exe, or ours from a moved checkout.

    The second test (name and play.sh basename) lets a checkout that moved
    update or remove the entry it made before instead of adding a second one.
    """
    current = unquote(_string_field(entry, "Exe"))
    if not current:
        return False
    if _same_path(current, unquote(exe_field)):
        return True
    return (
        _string_field(entry, "AppName") == APP_NAME
        and Path(current).name == "play.sh"
    )


def _next_key(entries: list[Entry]) -> str:
    numbers = [int(e.key) for e in entries if e.key.isdigit()]
    return str(max(numbers) + 1) if numbers else "0"


def _build_entry(
    key: str,
    exe_field: str,
    startdir_field: str,
    appid: int,
    existing: Entry | None = None,
) -> Entry:
    """A complete entry, reusing the user's own values when updating."""
    old = {f.name: f for f in existing.fields} if existing is not None else {}
    fields: list[Field] = []
    for name, kind, default in _STANDARD:
        if name == "appid":
            fields.append(Field(name, "int32", _as_int32(appid)))
        elif name == "AppName":
            fields.append(Field(name, "str", APP_NAME))
        elif name == "Exe":
            fields.append(Field(name, "str", exe_field))
        elif name == "StartDir":
            fields.append(Field(name, "str", startdir_field))
        elif name in old and old[name].kind == kind:
            fields.append(Field(name, kind, old[name].value))
        else:
            fields.append(Field(name, kind, default))
    known = set(_DEFAULTS) | {"tags"}
    if existing is not None:
        for field in existing.fields:
            if field.name not in known:
                fields.append(field)
    tags = old.get("tags")
    if tags is None or tags.kind != "map":
        tags = Field("tags", "map", [])
    fields.append(Field("tags", "map", tags.value))
    return Entry(key, fields, _serialize_entry(key, fields))


def find_userdata_dirs(home: Path | None = None) -> list[Path]:
    """Every existing Steam userdata directory, duplicates by real path removed."""
    home = Path(home) if home is not None else Path.home()
    candidates = [
        home / ".local/share/Steam/userdata",
        home / ".steam/steam/userdata",
        home / ".steam/root/userdata",
        home / ".var/app/com.valvesoftware.Steam/.local/share/Steam/userdata",
    ]
    found: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        key = os.path.realpath(candidate)
        if key in seen:
            continue
        seen.add(key)
        found.append(candidate)
    return found


def find_users(dirs: list[Path]) -> list[Path]:
    """The numeric account directories inside the Steam userdata directories."""
    users: list[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        try:
            children = list(directory.iterdir())
        except OSError:
            continue
        for child in children:
            if not (child.is_dir() and child.name.isdigit()):
                continue
            key = os.path.realpath(child)
            if key in seen:
                continue
            seen.add(key)
            users.append(child)
    users.sort(key=lambda p: int(p.name))
    return users


def steam_running() -> bool:
    """True when a process whose command name is exactly 'steam' exists."""
    try:
        processes = list(Path("/proc").iterdir())
    except OSError:
        return False
    for process in processes:
        if not process.name.isdigit():
            continue
        try:
            comm = (process / "comm").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if comm.strip() == "steam":
            return True
    return False


def _backup(path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = path.with_name(f"{path.name}.pluto-bak-{stamp}")
    destination = base
    suffix = 1
    while destination.exists():
        destination = base.with_name(f"{base.name}-{suffix}")
        suffix += 1
    shutil.copy2(path, destination)
    return destination


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            os.chmod(temporary, path.stat().st_mode & 0o7777)
        else:
            os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _process_user(
    user: Path,
    exe_field: str,
    startdir_field: str,
    remove: bool,
    dry_run: bool,
) -> bool:
    """Apply the change for one account. Returns True when something changed."""
    config = user / "config"
    path = config / "shortcuts.vdf"
    try:
        original = path.read_bytes()
    except FileNotFoundError:
        original = b""
    document = parse_document(original) if original else Document([], b"\x08")

    if remove:
        # Keys are labels, not indices: leaving a gap ("0", "2") keeps every
        # other entry's bytes exactly as they were.
        kept = [entry for entry in document.entries if not _is_ours(entry, exe_field)]
        if len(kept) == len(document.entries):
            print(f"steam-shortcut: not in {path}")
            return False
        document.entries = kept
        verb, past = "remove", "removed"
    else:
        appid = shortcut_appid(exe_field)
        match = next(
            (entry for entry in document.entries if _is_ours(entry, exe_field)),
            None,
        )
        if match is None:
            document.entries.append(
                _build_entry(
                    _next_key(document.entries),
                    exe_field,
                    startdir_field,
                    appid,
                )
            )
            verb, past = "add", "added"
        else:
            index = document.entries.index(match)
            document.entries[index] = _build_entry(
                match.key, exe_field, startdir_field, appid, existing=match
            )
            verb, past = "update", "updated"
        grid = appid & 0xFFFFFFFF
        print(f"steam-shortcut: grid id {grid}")
        print(
            f"steam-shortcut: artwork goes in {config / 'grid'}: "
            f"{grid}.png, {grid}p.png, {grid}_hero.png, {grid}_logo.png"
        )

    new_bytes = document.to_bytes()
    if new_bytes == original and path.exists():
        print(f"steam-shortcut: already up to date: {path}")
        return False

    if dry_run:
        print(f"steam-shortcut: would {verb} in {path}")
        return True

    config.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = _backup(path)
        print(f"steam-shortcut: backup {backup}")
    _atomic_write(path, new_bytes)
    print(f"steam-shortcut: {past}: {path}")
    return True


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="play.sh --steam-shortcut",
        description=(
            "Add or remove Pluto Launcher as a non-Steam game in every Steam "
            "account found on this PC. Close Steam first."
        ),
    )
    parser.add_argument(
        "--remove", action="store_true", help="remove the entry we added"
    )
    parser.add_argument(
        "--user", metavar="ID", help="only this Steam account id (userdata/<ID>)"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="write even while Steam is running (Steam may overwrite it)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would change and write nothing",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        exe_field = _quoted(ROOT / "play.sh")
        startdir_field = _quoted(ROOT)
    except VdfError as error:
        print(f"steam-shortcut: {error}", file=sys.stderr)
        return 1

    dirs = find_userdata_dirs()
    users = find_users(dirs)
    if args.user is not None:
        users = [user for user in users if user.name == args.user]
    if not users:
        where = ", ".join(str(path) for path in dirs) or "no Steam userdata directory"
        if args.user is not None:
            print(
                f"steam-shortcut: no Steam account {args.user} in {where}; "
                "check the id under userdata/.",
                file=sys.stderr,
            )
        else:
            print(
                f"steam-shortcut: no Steam account found ({where}); "
                "open Steam once, then try again.",
                file=sys.stderr,
            )
        return 1

    running = steam_running()
    if running and not args.dry_run and not args.force:
        print(
            "steam-shortcut: Steam is running; close it first, or pass --force "
            "to write anyway (Steam may overwrite shortcuts.vdf when it exits).",
            file=sys.stderr,
        )
        return 1
    if running and args.dry_run:
        print(
            "steam-shortcut: Steam is running; a real run would refuse "
            "without --force.",
            file=sys.stderr,
        )

    failures = 0
    for user in users:
        try:
            _process_user(
                user, exe_field, startdir_field, args.remove, args.dry_run
            )
        except (OSError, VdfError) as error:
            print(f"steam-shortcut: {user}: {error}", file=sys.stderr)
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
