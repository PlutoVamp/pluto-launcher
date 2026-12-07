"""Offline tests for the optional Discord Rich Presence client (no Discord)."""
from __future__ import annotations

import select
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GUI))

import config_table  # noqa: E402
import discord_rpc  # noqa: E402


class FakeDiscord(threading.Thread):
    """A local stand-in for the Discord client's IPC socket."""

    def __init__(self, path: Path):
        super().__init__(daemon=True)
        self.path = path
        self.handshake: dict | None = None
        self.activities: list[dict] = []
        self.error: Exception | None = None
        self.ready = threading.Event()
        self._stop = threading.Event()

    def run(self) -> None:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(str(self.path))
                server.listen(1)
                self.ready.set()
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(5)
                    frame = discord_rpc.read_frame(conn)
                    if frame is not None:
                        self.handshake = frame[1]
                    conn.sendall(discord_rpc.encode_frame(1, {"evt": "READY", "data": {}}))
                    while not self._stop.is_set():
                        readable, _, _ = select.select([conn], [], [], 0.2)
                        if not readable:
                            continue
                        frame = discord_rpc.read_frame(conn)
                        if frame is None:
                            break
                        payload = frame[1]
                        if payload.get("cmd") == "SET_ACTIVITY":
                            self.activities.append(payload["args"]["activity"])
        except Exception as exc:  # the test asserts this stays None
            self.error = exc

    def stop(self) -> None:
        self._stop.set()


def _wait_for(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class ClientIdTest(unittest.TestCase):
    def test_snowflake_shape(self) -> None:
        self.assertTrue(discord_rpc.valid_client_id("123456789012345678"))
        self.assertTrue(discord_rpc.valid_client_id(" 12345678901234567 "))
        self.assertFalse(discord_rpc.valid_client_id("123"))
        self.assertFalse(discord_rpc.valid_client_id("1234567890123456x8"))
        self.assertFalse(discord_rpc.valid_client_id(""))


class ConfigTest(unittest.TestCase):
    def test_keys_are_savable(self) -> None:
        for key, value in (("PLUTO_DISCORD_RPC", "1"),
                           ("PLUTO_DISCORD_CLIENT_ID", "123456789012345678")):
            ok, why = config_table.validate(key, value)
            self.assertTrue(ok, why)
        self.assertFalse(config_table.validate("PLUTO_DISCORD_TOKEN", "x")[0])


class FrameTest(unittest.TestCase):
    def test_round_trip(self) -> None:
        left, right = socket.socketpair()
        try:
            left.sendall(discord_rpc.encode_frame(1, {"cmd": "SET_ACTIVITY", "n": 1}))
            frame = discord_rpc.read_frame(right)
        finally:
            left.close()
            right.close()
        self.assertEqual(frame, (1, {"cmd": "SET_ACTIVITY", "n": 1}))


class PresenceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = Path(self.tmp.name) / "discord-ipc-0"
        self.server = FakeDiscord(self.sock)
        self.server.start()
        self.assertTrue(self.server.ready.wait(2.0))

    def tearDown(self) -> None:
        self.server.stop()
        self.server.join(timeout=2.0)
        self.tmp.cleanup()

    def test_handshake_and_activity(self) -> None:
        presence = discord_rpc.Presence("123456789012345678", socket_path=str(self.sock))
        self.assertTrue(presence.start())
        try:
            self.assertTrue(_wait_for(lambda: self.server.handshake is not None))
            self.assertEqual(self.server.handshake.get("v"), 1)
            self.assertEqual(self.server.handshake.get("client_id"), "123456789012345678")
            self.assertTrue(_wait_for(lambda: bool(self.server.activities)))
            first = self.server.activities[0]
            self.assertEqual(first["details"], "Pluto Launcher")
            self.assertEqual(first["state"], discord_rpc.STATE_LAUNCHER)
            self.assertIsInstance(first["timestamps"]["start"], int)

            presence.set_state(discord_rpc.STATE_PLAYING)
            self.assertTrue(_wait_for(
                lambda: any(a["state"] == discord_rpc.STATE_PLAYING for a in self.server.activities)))
        finally:
            presence.stop()
        self.assertIsNone(self.server.error)

    def test_no_connection_stays_quiet(self) -> None:
        presence = discord_rpc.Presence("123456789012345678", socket_path=str(self.sock) + ".missing")
        self.assertTrue(presence.start())
        presence.stop()  # must return without waiting 15 s
        self.assertEqual(self.server.activities, [])

    def test_bad_id_does_not_connect(self) -> None:
        presence = discord_rpc.Presence("not-an-id", socket_path=str(self.sock))
        self.assertFalse(presence.start())
        self.assertIsNone(self.server.handshake)


if __name__ == "__main__":
    unittest.main()
