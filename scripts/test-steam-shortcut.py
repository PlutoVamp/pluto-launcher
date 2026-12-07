#!/usr/bin/env python3
"""Tests for scripts/steam_shortcut.py.

Run with: python3 scripts/test-steam-shortcut.py

Every write goes to a temporary directory; the real Steam config is never
touched. The functions that find Steam and check for a running Steam process
are patched, so the tests do not depend on this machine's Steam setup.
"""

from __future__ import annotations

import io
import struct
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import steam_shortcut  # noqa: E402


def _str_field(name: str, value: str) -> bytes:
    return b"\x01" + name.encode() + b"\x00" + value.encode() + b"\x00"


def _int_field(name: str, value: int) -> bytes:
    return b"\x02" + name.encode() + b"\x00" + struct.pack("<i", value)


def _map_field(name: str, body: bytes) -> bytes:
    return b"\x00" + name.encode() + b"\x00" + body + b"\x08"


def _entry(key: str, fields: list[bytes]) -> bytes:
    return b"\x00" + key.encode() + b"\x00" + b"".join(fields) + b"\x08"


# A hand-built entry for another game. The tests check that its bytes survive
# an edit unchanged, so it is built here rather than with the module's writer.
OTHER_APPID = 123456789
OTHER_BYTES = _entry(
    "0",
    [
        _int_field("appid", OTHER_APPID),
        _str_field("AppName", "Another Game"),
        _str_field("Exe", '"/opt/another-game/run.sh"'),
        _str_field("StartDir", '"/opt/another-game"'),
        _str_field("icon", ""),
        _str_field("ShortcutPath", ""),
        _str_field("LaunchOptions", "--fullscreen"),
        _int_field("IsHidden", 0),
        _int_field("AllowDesktopConfig", 1),
        _int_field("AllowOverlay", 1),
        _int_field("OpenVR", 0),
        _int_field("Devkit", 0),
        _str_field("DevkitGameID", ""),
        _int_field("DevkitOverrideAppID", 0),
        _int_field("LastPlayTime", 1700000000),
        _str_field("FlatpakAppID", ""),
        _map_field("tags", _str_field("0", "Favourites")),
    ],
)

FIXTURE = b"\x00shortcuts\x00" + OTHER_BYTES + b"\x08\x08"


class SteamShortcutTest(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.home = Path(self._temporary.name) / "home"
        self.userdata = self.home / ".local/share/Steam/userdata"
        self.user = self.userdata / "123"
        self.config = self.user / "config"
        self.config.mkdir(parents=True)
        self.shortcuts = self.config / "shortcuts.vdf"

    # helpers ---------------------------------------------------------

    def _run(self, *args: str, running: bool = False):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(
                steam_shortcut, "find_userdata_dirs", return_value=[self.userdata]
            ),
            mock.patch.object(steam_shortcut, "steam_running", return_value=running),
            redirect_stdout(stdout),
            redirect_stderr(stderr),
        ):
            code = steam_shortcut.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def _entries(self, path: Path | None = None):
        return steam_shortcut.parse_document(
            (path or self.shortcuts).read_bytes()
        ).entries

    def _ours(self, path: Path | None = None):
        return [
            entry
            for entry in self._entries(path)
            if steam_shortcut._string_field(entry, "AppName") == "Pluto Launcher"
        ]

    def _field(self, entry, name):
        value = steam_shortcut._field(entry, name)
        self.assertIsNotNone(value, name)
        return value.value

    # tests -----------------------------------------------------------

    def test_create_from_empty_account(self):
        self.assertFalse(self.shortcuts.exists())
        code, out, err = self._run()
        self.assertEqual(code, 0, err)
        self.assertTrue(self.shortcuts.exists())
        entries = self._entries()
        self.assertEqual(len(entries), 1)
        entry = entries[0]
        exe = str((steam_shortcut.ROOT / "play.sh").resolve())
        self.assertEqual(self._field(entry, "AppName"), "Pluto Launcher")
        self.assertEqual(self._field(entry, "Exe"), f'"{exe}"')
        self.assertEqual(self._field(entry, "StartDir"), f'"{steam_shortcut.ROOT}"')
        self.assertEqual(self._field(entry, "LaunchOptions"), "")
        self.assertEqual(self._field(entry, "IsHidden"), 0)
        self.assertEqual(self._field(entry, "AllowDesktopConfig"), 1)
        self.assertEqual(self._field(entry, "AllowOverlay"), 1)
        self.assertEqual(self._field(entry, "tags"), [])
        # Nothing existed, so nothing was backed up.
        self.assertEqual(list(self.config.glob("shortcuts.vdf.pluto-bak-*")), [])
        self.assertIn("grid id", out)

    def test_appid_is_steam_scheme_and_stored_signed(self):
        expected = (
            zlib.crc32(('"/opt/pluto/play.sh"' + "Pluto Launcher").encode("utf-8"))
            | 0x80000000
        )
        self.assertEqual(steam_shortcut.shortcut_appid('"/opt/pluto/play.sh"'), expected)
        # A fixed vector so a change to the hashing input cannot pass silently.
        self.assertEqual(expected, 3221012510)
        self.assertEqual(expected - 2**32, -1073954786)

        self._run()
        entry = self._entries()[0]
        exe_field = self._field(entry, "Exe")
        # The id is computed from the Exe string as stored (its quotes included).
        expected = (
            zlib.crc32((exe_field + "Pluto Launcher").encode("utf-8")) | 0x80000000
        )
        stored = self._field(entry, "appid")
        self.assertEqual(stored & 0xFFFFFFFF, expected)
        self.assertEqual(stored, expected - 2**32)
        self.assertLess(stored, 0, "appid must be stored as a negative int32")
        # The same number names the artwork in Steam's grid folder.
        self.assertIn(str(expected), self._run()[1])

    def test_other_entry_preserved_byte_for_byte(self):
        self.shortcuts.write_bytes(FIXTURE)
        code, _, err = self._run()
        self.assertEqual(code, 0, err)
        data = self.shortcuts.read_bytes()
        self.assertIn(OTHER_BYTES, data)
        entries = self._entries()
        self.assertEqual(entries[0].raw, OTHER_BYTES)
        self.assertEqual(len(self._ours()), 1)
        self.assertEqual(self._field(entries[0], "appid"), OTHER_APPID)

    def test_idempotent_re_run(self):
        self.shortcuts.write_bytes(FIXTURE)
        self.assertEqual(self._run()[0], 0)
        first = self.shortcuts.read_bytes()
        backups_after_first = list(self.config.glob("shortcuts.vdf.pluto-bak-*"))
        self.assertEqual(len(backups_after_first), 1)

        code, out, err = self._run()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.shortcuts.read_bytes(), first)
        self.assertEqual(len(self._ours()), 1)
        self.assertIn("already up to date", out)
        self.assertEqual(
            list(self.config.glob("shortcuts.vdf.pluto-bak-*")), backups_after_first
        )

    def test_remove_deletes_only_ours(self):
        self.shortcuts.write_bytes(FIXTURE)
        self.assertEqual(self._run()[0], 0)
        self.assertEqual(len(self._ours()), 1)

        code, out, err = self._run("--remove")
        self.assertEqual(code, 0, err)
        self.assertEqual(self._ours(), [])
        entries = self._entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].raw, OTHER_BYTES)
        self.assertIn("removed", out)

        # Removing again changes nothing and is not an error.
        before = self.shortcuts.read_bytes()
        code, out, err = self._run("--remove")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.shortcuts.read_bytes(), before)
        self.assertIn("not in", out)

    def test_remove_when_file_is_absent(self):
        self.assertFalse(self.shortcuts.exists())
        code, _, err = self._run("--remove")
        self.assertEqual(code, 0, err)
        self.assertFalse(self.shortcuts.exists())

    def test_round_trip_is_byte_identical(self):
        document = steam_shortcut.parse_document(FIXTURE)
        self.assertEqual(document.to_bytes(), FIXTURE)
        self.assertEqual(document.entries[0].raw, OTHER_BYTES)
        # An empty but valid file also round-trips.
        empty = b"\x00shortcuts\x00\x08\x08"
        self.assertEqual(steam_shortcut.parse_document(empty).to_bytes(), empty)
        # Absent file: the document the caller starts from is a valid empty one.
        self.assertEqual(
            steam_shortcut.parse_document(b"").to_bytes(),
            b"\x00shortcuts\x00\x08\x08",
        )

    def test_refuses_while_steam_is_running(self):
        self.shortcuts.write_bytes(FIXTURE)
        code, _, err = self._run(running=True)
        self.assertEqual(code, 1)
        self.assertIn("Steam is running", err)
        self.assertEqual(self.shortcuts.read_bytes(), FIXTURE)
        self.assertEqual(list(self.config.glob("shortcuts.vdf.pluto-bak-*")), [])

    def test_force_writes_while_steam_is_running(self):
        self.shortcuts.write_bytes(FIXTURE)
        code, _, err = self._run("--force", running=True)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self._ours()), 1)

    def test_dry_run_writes_nothing(self):
        self.shortcuts.write_bytes(FIXTURE)
        code, out, err = self._run("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.shortcuts.read_bytes(), FIXTURE)
        self.assertEqual(list(self.config.glob("shortcuts.vdf.pluto-bak-*")), [])
        self.assertIn("would add", out)

        self.shortcuts.unlink()
        code, _, err = self._run("--dry-run")
        self.assertEqual(code, 0, err)
        self.assertFalse(self.shortcuts.exists())

    def test_backup_has_previous_bytes(self):
        self.shortcuts.write_bytes(FIXTURE)
        code, _, err = self._run()
        self.assertEqual(code, 0, err)
        backups = list(self.config.glob("shortcuts.vdf.pluto-bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), FIXTURE)

    def test_user_selection_touches_one_account(self):
        other = self.userdata / "456"
        (other / "config").mkdir(parents=True)
        self.shortcuts.write_bytes(FIXTURE)

        code, _, err = self._run("--user", "456")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.shortcuts.read_bytes(), FIXTURE)  # 123 untouched
        self.assertEqual(len(self._ours(other / "config/shortcuts.vdf")), 1)

        # The default is every account.
        code, _, err = self._run()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self._ours()), 1)

    def test_unknown_user_is_an_error(self):
        code, _, err = self._run("--user", "999")
        self.assertEqual(code, 1)
        self.assertIn("999", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
