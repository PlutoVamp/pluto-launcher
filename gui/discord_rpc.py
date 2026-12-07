"""Optional Discord Rich Presence over the local IPC socket (default OFF).

The presence is one line in the user's own Discord profile: "Pluto Launcher",
with "In the launcher" or "Playing the game". It talks to the Discord client
on this machine's Unix socket (`discord-ipc-N`) and to nothing else: no
network connection, no bot token, no account, no secret.

Off unless `PLUTO_DISCORD_RPC=1` and a Discord application id is set in
`PLUTO_DISCORD_CLIENT_ID`. The id is public (it names the application in
Discord's developer portal; it is not a token). Without the Discord client
running the connection is retried quietly and nothing is shown.

The frame is Discord's own: a 4-byte little-endian opcode, a 4-byte
little-endian length, then UTF-8 JSON. Handshake (op 0) names the client id;
SET_ACTIVITY (op 1) carries the text.
"""
from __future__ import annotations

import json
import os
import select
import socket
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4

SOCKET_NAMES = tuple(f"discord-ipc-{i}" for i in range(10))
DETAILS = "Pluto Launcher"
STATE_LAUNCHER = "In the launcher"
STATE_PLAYING = "Playing the game"


def valid_client_id(value: str) -> bool:
    """A Discord application id is 17-20 digits (a snowflake), nothing else."""
    value = str(value).strip()
    return value.isdigit() and 17 <= len(value) <= 20


def encode_frame(op: int, payload: dict) -> bytes:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return struct.pack("<II", op, len(body)) + body


def _read_exact(sock: socket.socket, size: int) -> bytes | None:
    out = b""
    while len(out) < size:
        try:
            chunk = sock.recv(size - len(out))
        except (socket.timeout, BlockingIOError):
            return None
        if not chunk:
            return None
        out += chunk
    return out


def read_frame(sock: socket.socket) -> tuple[int, dict] | None:
    head = _read_exact(sock, 8)
    if head is None:
        return None
    op, length = struct.unpack("<II", head)
    body = _read_exact(sock, length)
    if body is None:
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return (op, payload) if isinstance(payload, dict) else None


def socket_candidates() -> list[Path]:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    dirs = (base, base / "app" / "com.discordapp.Discord",
            base / "app" / "com.discordapp.DiscordCanary", Path("/tmp"))
    return [directory / name for directory in dirs for name in SOCKET_NAMES]


class Presence:
    """One connection to the local Discord client; silent when it is absent."""

    def __init__(self, client_id: str, *, state: str = STATE_LAUNCHER,
                 socket_path: str | None = None,
                 note: Callable[[str], None] | None = None) -> None:
        self.client_id = str(client_id).strip()
        self._state = state
        self._socket_path = socket_path
        self._note = note or (lambda _message: None)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = int(time.time())
        self._sent: str | None = None

    def start(self) -> bool:
        if not valid_client_id(self.client_id) or self._thread is not None:
            return False
        self._thread = threading.Thread(target=self._run, name="discord-rpc", daemon=True)
        self._thread.start()
        return True

    def set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _find_path(self) -> str | None:
        if self._socket_path:
            return self._socket_path if Path(self._socket_path).exists() else None
        for path in socket_candidates():
            if path.exists():
                return str(path)
        return None

    def _activity(self) -> dict:
        return {"details": DETAILS, "state": self._state,
                "timestamps": {"start": self._started}}

    def _push(self, sock: socket.socket) -> bool:
        state = self._state
        if state == self._sent:
            return True
        frame = {"cmd": "SET_ACTIVITY",
                 "args": {"pid": os.getpid(), "activity": self._activity()},
                 "nonce": str(uuid.uuid4())}
        try:
            sock.sendall(encode_frame(OP_FRAME, frame))
        except OSError:
            return False
        self._sent = state
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            path = self._find_path()
            if path is None:
                if self._stop.wait(15.0):
                    return
                continue
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.settimeout(3.0)
                    sock.connect(path)
                    sock.sendall(encode_frame(OP_HANDSHAKE, {"v": 1, "client_id": self.client_id}))
                    ready = read_frame(sock)
                    if ready is None or ready[1].get("evt") != "READY":
                        self._note("Discord did not answer the handshake; retrying")
                        if self._stop.wait(15.0):
                            return
                        continue
                    self._sent = None
                    self._wake.clear()
                    while not self._stop.is_set():
                        if not self._push(sock):
                            break
                        try:
                            readable, _, _ = select.select([sock], [], [], 0.5)
                        except (OSError, ValueError):
                            break
                        if readable:
                            frame = read_frame(sock)
                            if frame is None:
                                break
                            op, payload = frame
                            if op == OP_PING:
                                try:
                                    sock.sendall(encode_frame(OP_PONG, payload))
                                except OSError:
                                    break
                            elif op == OP_CLOSE:
                                break
                        self._wake.clear()
            except OSError as error:
                self._note(f"Discord is not reachable ({error}); retrying")
            self._sent = None
            if self._stop.wait(15.0):
                return
