"""TCP client for the Keyence DL-EN1 in 'no-protocol' mode.

Wire format observed against the real DL-EN1 firmware (2 chained amplifiers):

  Send (CRLF terminator):
      MS\r\n   -> read measured value of all enabled amplifiers
                  (M0..M9 are NOT supported by this firmware)

  Response (one line, CRLF terminated):
      MS,<unit_id>,<sign><9-digit>[,<unit_id>,<sign><9-digit>]*\r\n

  e.g.  MS,01,+000036820,01,+000008172\r\n   <- two chained IL-1050s

  Important: <unit_id> is the IL-1050's per-amplifier ID. By default every
  amplifier ships with ID '01', so chained units all report '01' and the
  unit_id is NOT a unique laser identifier. The reliable identifier is the
  pair's *position* in the response (1st pair = laser 1, 2nd = laser 2, ...).
  Reading.channel reflects that position. unit_id is also exposed for
  diagnostics, in case you've hand-assigned distinct IDs in IL-Navigator.

  Values are signed 9-digit integers in the amplifier's display unit. Default
  scale for IL-series is 0.001, i.e. integer 5522 == 5.522 mm.

  Errors:
      ER,<cmd>,<code>\r\n

  Out-of-range / lost-target indicators observed in the field:
      decimal: raw integer near ±99999999 or ±999999999 (varies by firmware)
      hex:     +FFFFFFFFF / -FFFFFFFFF (when amplifier is in hex output mode)
  Anything with |raw| >= OUT_OF_RANGE_MAGNITUDE is surfaced as None so that
  the CSV writer emits an empty value cell (PI UFL maps that to a digital
  state like 'Bad Input' or skips the row, per its config).
"""
from __future__ import annotations

import socket
from dataclasses import dataclass

TERMINATOR = b"\r\n"
ENCODING = "ascii"
DEFAULT_VALUE_SCALE = 0.001  # 9-digit integer counts -> mm
# Real measurements are bounded by sensor head range (varies by model:
# IL-S600 ≈ ±400 mm, IL-S100 ≈ ±35 mm, IL-S065 ≈ ±10 mm). Any raw count
# this large is the amplifier's out-of-range sentinel, not data.
OUT_OF_RANGE_MAGNITUDE = 99_000_000


class KeyenceError(RuntimeError):
    pass


@dataclass
class Reading:
    channel: int   # 1-based position in the MS response (= laser index on the chain)
    unit_id: int   # IL-1050 amplifier ID echoed by the device (default 01 for all)
    value_mm: float | None  # None if the sensor reported over/under range


class KeyenceClient:
    def __init__(self, host: str, port: int, timeout_s: float, value_scale: float = DEFAULT_VALUE_SCALE):
        self._host = host
        self._port = port
        self._timeout_s = timeout_s
        self._value_scale = value_scale
        self._sock: socket.socket | None = None
        self._buf = bytearray()

    def __enter__(self) -> "KeyenceClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def connect(self) -> None:
        if self._sock is not None:
            return
        s = socket.create_connection((self._host, self._port), timeout=self._timeout_s)
        s.settimeout(self._timeout_s)
        self._sock = s
        self._buf.clear()

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None
                self._buf.clear()

    def read_all_channels(self) -> list[Reading]:
        line = self._command("MS")
        return _parse_ms_response(line, self._value_scale)

    def _command(self, cmd: str) -> str:
        if self._sock is None:
            raise KeyenceError("not connected")
        payload = cmd.encode(ENCODING) + TERMINATOR
        try:
            self._sock.sendall(payload)
            line = self._read_line()
        except (socket.timeout, OSError) as e:
            self.close()
            raise KeyenceError(f"i/o error talking to {self._host}:{self._port}: {e}") from e

        if line.startswith("ER,"):
            raise KeyenceError(f"sensor returned error: {line!r}")
        return line

    def _read_line(self) -> str:
        assert self._sock is not None
        while b"\r\n" not in self._buf:
            chunk = self._sock.recv(256)
            if not chunk:
                raise KeyenceError("connection closed by peer")
            self._buf.extend(chunk)
        idx = self._buf.index(b"\r\n")
        line = bytes(self._buf[:idx])
        del self._buf[: idx + 2]
        return line.decode(ENCODING).strip()


def _parse_ms_response(line: str, scale: float) -> list[Reading]:
    parts = line.split(",")
    if not parts or parts[0] != "MS":
        raise KeyenceError(f"unexpected response (expected 'MS,...'): {line!r}")

    body = parts[1:]
    if len(body) % 2 != 0:
        raise KeyenceError(f"expected (channel,value) pairs after 'MS,...': {line!r}")

    readings: list[Reading] = []
    position = 0
    for i in range(0, len(body), 2):
        position += 1
        unit_raw, val_raw = body[i].strip(), body[i + 1].strip()
        try:
            unit_id = int(unit_raw)
        except ValueError as e:
            raise KeyenceError(f"could not parse unit id {unit_raw!r}") from e
        readings.append(
            Reading(
                channel=position,
                unit_id=unit_id,
                value_mm=_parse_value(val_raw, scale),
            )
        )
    return readings


def _parse_value(raw: str, scale: float) -> float | None:
    raw = raw.strip()
    # Hex-mode sentinel (string of F's, optionally signed).
    if raw.lstrip("+-").upper().strip("F") == "":
        return None
    try:
        n = int(raw)
    except ValueError as e:
        raise KeyenceError(f"could not parse value {raw!r}") from e
    if abs(n) >= OUT_OF_RANGE_MAGNITUDE:
        return None
    return n * scale
