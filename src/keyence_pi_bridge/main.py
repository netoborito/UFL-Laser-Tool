from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from datetime import datetime, timezone

from . import config as cfg
from .csv_writer import CsvWriter, TagSample
from .keyence_client import KeyenceClient, KeyenceError, Reading

log = logging.getLogger("keyence_pi_bridge")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Keyence IL-series (S600/S100/S065) -> AVEVA PI CSV bridge")
    parser.add_argument("--env-file", default=".env", help="Path to .env file (default: .env)")
    args = parser.parse_args(argv)

    app_cfg = cfg.load_from_env(args.env_file)

    logging.basicConfig(
        level=getattr(logging, app_cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    stop = threading.Event()

    def _stop(signum, _frame):
        log.info("received signal %s, shutting down", signum)
        stop.set()

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _stop)

    _log_startup(app_cfg)

    threads = [
        threading.Thread(
            target=_run_gateway,
            args=(gw, app_cfg, stop),
            name=f"gw-{gw.gw_id}",
            daemon=False,
        )
        for gw in app_cfg.gateways
    ]
    for t in threads:
        t.start()
    try:
        while any(t.is_alive() for t in threads) and not stop.is_set():
            stop.wait(0.5)
    finally:
        stop.set()
        for t in threads:
            t.join()
        log.info("stopped")

    return 0


def _run_gateway(gw: cfg.GatewayConfig, app_cfg: cfg.AppConfig, stop: threading.Event) -> None:
    writer = CsvWriter(
        directory=app_cfg.output.directory,
        gw_id=gw.gw_id,
        rotation_seconds=app_cfg.output.rotation_seconds,
        timestamp_format=app_cfg.output.timestamp_format,
    )
    client = KeyenceClient(
        host=gw.host,
        port=gw.port,
        timeout_s=app_cfg.sensor.timeout_s,
    )
    warned_missing: set[int] = set()

    log.info("[%s] worker started: %s:%d (%d lasers)", gw.gw_id, gw.host, gw.port, len(gw.lasers))
    try:
        while not stop.is_set():
            cycle_start = time.monotonic()
            try:
                if client._sock is None:  # noqa: SLF001 - intentional reconnect check
                    client.connect()
                    log.info("[%s] connected", gw.gw_id)
                readings = client.read_all_channels()
                samples = _build_samples(readings, gw, warned_missing)
                if samples:
                    writer.write(samples)
            except KeyenceError as e:
                log.error(
                    "[%s] sensor error: %s; backing off %.1fs",
                    gw.gw_id, e, app_cfg.sensor.reconnect_backoff_s,
                )
                client.close()
                if stop.wait(app_cfg.sensor.reconnect_backoff_s):
                    break
                continue

            elapsed = time.monotonic() - cycle_start
            remaining = app_cfg.sampling.interval_s - elapsed
            if remaining > 0 and stop.wait(remaining):
                break
    finally:
        client.close()
        writer.close()
        log.info("[%s] worker stopped", gw.gw_id)


def _build_samples(
    readings: list[Reading],
    gw: cfg.GatewayConfig,
    warned_missing: set[int],
) -> list[TagSample]:
    by_index = {r.channel: r for r in readings}
    ts = datetime.now(timezone.utc).astimezone()
    samples: list[TagSample] = []
    for laser in gw.lasers:
        r = by_index.get(laser.index)
        if r is None:
            if laser.index not in warned_missing:
                log.warning(
                    "[%s] no laser at position %d (mapped to %s); silent until it appears",
                    gw.gw_id, laser.index, laser.pi_tag,
                )
                warned_missing.add(laser.index)
            continue
        if laser.index in warned_missing:
            log.info("[%s] laser at position %d (%s) is now reporting", gw.gw_id, laser.index, laser.pi_tag)
            warned_missing.discard(laser.index)
        value_mm = None if r.raw_count is None else r.raw_count * laser.value_scale
        samples.append(TagSample(timestamp=ts, pi_tag=laser.pi_tag, value=value_mm))
    return samples


def _log_startup(app_cfg: cfg.AppConfig) -> None:
    log.info(
        "starting bridge: %d gateways -> %s (interval=%.3fs, rotation=%ds)",
        len(app_cfg.gateways),
        app_cfg.output.directory,
        app_cfg.sampling.interval_s,
        app_cfg.output.rotation_seconds,
    )
    for gw in app_cfg.gateways:
        for laser in gw.lasers:
            log.info(
                "[%s] L%d %s model=%s scale=%g mm/count zero/span=%g/%g mm",
                gw.gw_id, laser.index, laser.pi_tag, laser.model,
                laser.value_scale, laser.range_min_mm, laser.range_max_mm,
            )


if __name__ == "__main__":
    sys.exit(main())
