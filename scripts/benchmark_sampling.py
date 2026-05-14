"""Measure achievable sampling rate against the real DL-EN1.

Runs for --duration seconds, polling MS at --target-ms cadence, writing CSV
through the production CsvWriter. Reports:

  - achieved rate (Hz)
  - per-cycle interval distribution (min / mean / p50 / p95 / p99 / max)
  - read-latency distribution (TCP round-trip + parse)
  - count of cycles that overran the target

Usage:
    PYTHONPATH=src python scripts/benchmark_sampling.py \
        --host 10.1.1.101 --port 64000 --target-ms 20 --duration 10
"""
from __future__ import annotations

import argparse
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from keyence_pi_bridge.csv_writer import CsvWriter, TagSample
from keyence_pi_bridge.keyence_client import KeyenceClient


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="10.1.1.101")
    p.add_argument("--port", type=int, default=64000)
    p.add_argument("--target-ms", type=float, default=20.0, help="Target cycle period in ms")
    p.add_argument("--duration", type=float, default=10.0, help="Test duration in seconds")
    p.add_argument("--output-dir", default="./samples")
    p.add_argument("--tag-prefix", default="KEYENCE.LASER",
                   help="PI tag prefix; per-laser tag is <prefix><N>.DISTANCE_MM")
    p.add_argument("--scale", type=float, default=0.001,
                   help="mm per raw count for the laser under test (S600=0.01, S100/S065=0.001)")
    p.add_argument("--no-csv", action="store_true", help="Skip CSV write to isolate network timing")
    args = p.parse_args()

    target_s = args.target_ms / 1000.0
    out_dir = Path(args.output_dir)
    writer: CsvWriter | None = None  # initialised lazily once we know how many lasers respond

    intervals_ms: list[float] = []
    read_latencies_ms: list[float] = []
    samples_written = 0
    overruns = 0

    end_at = time.monotonic() + args.duration
    next_deadline = time.monotonic()
    last_cycle_start: float | None = None

    print(
        f"benchmark: {args.host}:{args.port}  target={args.target_ms} ms  "
        f"duration={args.duration} s  csv={'off' if args.no_csv else 'on'}"
    )

    n_lasers: int | None = None
    tags: list[str] = []

    with KeyenceClient(args.host, args.port, timeout_s=2.0) as c:
        while time.monotonic() < end_at:
            cycle_start = time.monotonic()
            if last_cycle_start is not None:
                intervals_ms.append((cycle_start - last_cycle_start) * 1000.0)
            last_cycle_start = cycle_start

            t0 = time.monotonic()
            readings = c.read_all_channels()
            read_latencies_ms.append((time.monotonic() - t0) * 1000.0)

            if n_lasers is None:
                n_lasers = len(readings)
                tags = [f"{args.tag_prefix}{i + 1}.DISTANCE_MM" for i in range(n_lasers)]
                print(f"detected {n_lasers} laser(s); tags = {tags}")
                if not args.no_csv:
                    writer = CsvWriter(
                        directory=out_dir,
                        fmt="long",
                        rotation="hourly",
                        write_header=True,
                        timestamp_format="%Y-%m-%d %H:%M:%S.%f",
                        tag_order=tags,
                    )

            if writer is not None:
                ts = datetime.now(timezone.utc).astimezone()
                writer.write([
                    TagSample(
                        ts,
                        tags[i],
                        None if r.raw_count is None else r.raw_count * args.scale,
                    )
                    for i, r in enumerate(readings)
                ])
            samples_written += len(readings)

            next_deadline += target_s
            sleep_for = next_deadline - time.monotonic()
            if sleep_for < 0:
                overruns += 1
                next_deadline = time.monotonic()  # don't pile up if we fell behind
            else:
                # busy-wait final ~1ms because Windows time.sleep is coarse
                if sleep_for > 0.002:
                    time.sleep(sleep_for - 0.002)
                while time.monotonic() < next_deadline:
                    pass

    if writer is not None:
        writer.close()

    elapsed = sum(intervals_ms) / 1000.0 if intervals_ms else 0.0
    achieved_hz = (len(intervals_ms) / elapsed) if elapsed > 0 else 0.0

    print()
    print(f"samples written : {samples_written}")
    print(f"intervals seen  : {len(intervals_ms)}")
    print(f"achieved rate   : {achieved_hz:.2f} Hz  (target {1000.0 / args.target_ms:.2f} Hz)")
    print(f"overruns        : {overruns} cycles missed the deadline")
    if intervals_ms:
        print(f"interval ms     : "
              f"min={min(intervals_ms):.2f}  "
              f"mean={statistics.mean(intervals_ms):.2f}  "
              f"p50={statistics.median(intervals_ms):.2f}  "
              f"p95={_pct(intervals_ms, 95):.2f}  "
              f"p99={_pct(intervals_ms, 99):.2f}  "
              f"max={max(intervals_ms):.2f}")
    if read_latencies_ms:
        print(f"read RTT ms     : "
              f"min={min(read_latencies_ms):.2f}  "
              f"mean={statistics.mean(read_latencies_ms):.2f}  "
              f"p50={statistics.median(read_latencies_ms):.2f}  "
              f"p95={_pct(read_latencies_ms, 95):.2f}  "
              f"p99={_pct(read_latencies_ms, 99):.2f}  "
              f"max={max(read_latencies_ms):.2f}")
    return 0


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1)))))
    return s[k]


if __name__ == "__main__":
    raise SystemExit(main())
