"""Test double for the Keyence DL-EN1 in no-protocol TCP mode.

Listens on 127.0.0.1 with an OS-assigned port. Reads CR-terminated ASCII
commands and replies with whatever `responder(cmd)` returns.

Knobs that exist purely to exercise client robustness:
    chunk_size    -- send the reply in N-byte chunks instead of all at once,
                     so the client's line-assembly path is forced to splice.
    close_after   -- close the connection after N completed requests, so a
                     subsequent read raises and the client must reconnect.
"""
from __future__ import annotations

import socket
import threading
from typing import Callable


def default_responder(cmd: str) -> bytes:
    # Wire format observed against the real DL-EN1 with chained amplifiers.
    # Both amps default to unit ID 01, so position-in-response is the only
    # reliable laser identifier. 12345 -> 12.345 mm; -67890 -> -67.890 mm.
    if cmd == "MS":
        return b"MS,01,+000012345,01,-000067890\r\n"
    return f"ER,{cmd},01\r\n".encode("ascii")


class FakeKeyenceServer:
    def __init__(
        self,
        responder: Callable[[str], bytes] | None = None,
        chunk_size: int | None = None,
        close_after: int | None = None,
    ):
        self._responder = responder or default_responder
        self._chunk_size = chunk_size
        self._close_after = close_after
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.connections_handled = 0
        self.commands_received: list[str] = []

    @property
    def address(self) -> tuple[str, int]:
        assert self._sock is not None, "server not started"
        host, port = self._sock.getsockname()
        return host, port

    def __enter__(self) -> "FakeKeyenceServer":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    def start(self) -> None:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(5)
        s.settimeout(0.2)
        self._sock = s
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            assert self._sock is not None
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._lock:
                self.connections_handled += 1
            t = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            t.start()

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(0.2)
        try:
            buf = bytearray()
            handled = 0
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(256)
                except socket.timeout:
                    continue
                if not chunk:
                    return
                buf.extend(chunk)
                while b"\r" in buf:
                    idx = buf.index(b"\r")
                    cmd = bytes(buf[:idx]).decode("ascii", errors="replace").strip()
                    del buf[: idx + 1]
                    with self._lock:
                        self.commands_received.append(cmd)
                    reply = self._responder(cmd)
                    self._send(conn, reply)
                    handled += 1
                    if self._close_after is not None and handled >= self._close_after:
                        return
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _send(self, conn: socket.socket, payload: bytes) -> None:
        if self._chunk_size:
            for i in range(0, len(payload), self._chunk_size):
                conn.sendall(payload[i : i + self._chunk_size])
        else:
            conn.sendall(payload)
