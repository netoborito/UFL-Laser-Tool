"""CSV writer for AVEVA PI ingestion via the UFL interface.

Long format only: `tag,timestamp,value`, one row per sample. Files rotate
every `rotation_seconds` and are written as `*.csv.tmp` then atomically
renamed to `*.csv` via `os.replace()`, so UFL (which scans for `*.csv`)
never sees a partially-written file.

The timestamp format string accepts the non-standard `%3f` token, which
expands to a 3-digit millisecond field. This matches the UFL INI
`FIELD(2).FORMAT="yyyy-MM-dd hh:mm:ss.nnn"` shape exactly. (UFL uses
`n` for fractional-second digits, not the .NET-style `f`.)
"""
from __future__ import annotations

import csv
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO


@dataclass
class TagSample:
    timestamp: datetime
    pi_tag: str
    value: float | None


class CsvWriter:
    def __init__(
        self,
        directory: Path,
        gw_id: str,
        rotation_seconds: int,
        timestamp_format: str,
    ):
        self._dir = directory
        self._gw_id = gw_id
        self._rotation_seconds = rotation_seconds
        self._ts_fmt = timestamp_format
        self._tmp_path: Path | None = None
        self._final_path: Path | None = None
        self._fh: IO[str] | None = None
        self._writer: csv.writer | None = None
        self._opened_at: float = 0.0

        self._dir.mkdir(parents=True, exist_ok=True)
        # Sweep orphaned .tmp from a prior crash/SIGKILL. Discard rather than
        # promote -- a torn last line would fail UFL parsing.
        for orphan in self._dir.glob(f"laser_{self._gw_id}_*.csv.tmp"):
            orphan.unlink()

    def write(self, samples: list[TagSample]) -> None:
        if not samples:
            return
        self._rotate_if_needed(samples[0].timestamp)
        assert self._writer is not None and self._fh is not None
        for s in samples:
            self._writer.writerow([
                s.pi_tag,
                _format_ts(s.timestamp, self._ts_fmt),
                "" if s.value is None else f"{s.value:.4f}",
            ])
        self._fh.flush()

    def close(self) -> None:
        if self._fh is None:
            return
        self._fh.close()
        self._fh = None
        self._writer = None
        if self._tmp_path is not None and self._final_path is not None:
            os.replace(self._tmp_path, self._final_path)
        self._tmp_path = None
        self._final_path = None

    def _rotate_if_needed(self, ts: datetime) -> None:
        now = time.monotonic()
        if self._fh is not None and (now - self._opened_at) < self._rotation_seconds:
            return
        self.close()
        self._open_new(ts)

    def _open_new(self, ts: datetime) -> None:
        stem = ts.strftime(f"laser_{self._gw_id}_%Y%m%d_%H%M%S")
        self._final_path = self._dir / f"{stem}.csv"
        self._tmp_path = self._dir / f"{stem}.csv.tmp"
        self._fh = open(self._tmp_path, "w", newline="", encoding="utf-8")
        self._writer = csv.writer(self._fh, lineterminator="\n")
        self._writer.writerow(["tag", "timestamp", "value"])
        self._opened_at = time.monotonic()


def _format_ts(ts: datetime, fmt: str) -> str:
    if "%3f" in fmt:
        ms = ts.microsecond // 1000
        fmt = fmt.replace("%3f", f"{ms:03d}")
    return ts.strftime(fmt)
