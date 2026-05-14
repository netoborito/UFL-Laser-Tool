"""End-to-end pipe test: TCP bytes from a fake DL-EN1 -> CSV file on disk."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from keyence_pi_bridge.config import (
    AppConfig,
    GatewayConfig,
    LaserConfig,
    MODEL_VALUE_SCALE,
    OutputConfig,
    SamplingConfig,
    SensorConfig,
)
from keyence_pi_bridge.csv_writer import CsvWriter
from keyence_pi_bridge.keyence_client import KeyenceClient
from keyence_pi_bridge.main import _build_samples, _run_gateway
from tests.fakes import FakeKeyenceServer


def _laser(index: int, tag: str, model: str = "IL-S100") -> LaserConfig:
    return LaserConfig(
        index=index,
        pi_tag=tag,
        model=model,
        range_min_mm=0.0,
        range_max_mm=1000.0,
        value_scale=MODEL_VALUE_SCALE[model],
    )


def _writer(directory: Path, gw_id: str = "GW1") -> CsvWriter:
    return CsvWriter(
        directory=directory,
        gw_id=gw_id,
        rotation_seconds=60,
        timestamp_format="%Y-%m-%d %H:%M:%S.%3f",
    )


def test_full_pipeline_long_format(tmp_path: Path):
    gw = GatewayConfig(
        gw_id="GW1",
        host="ignored",
        port=0,
        lasers=(_laser(1, "KEYENCE.ILS100.CH1"), _laser(2, "KEYENCE.ILS100.CH2")),
    )
    writer = _writer(tmp_path)

    with FakeKeyenceServer() as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()
            samples = _build_samples(readings, gw, set())
            writer.write(samples)
    writer.close()

    files = list(tmp_path.glob("*.csv"))
    assert len(files) == 1
    lines = files[0].read_text(encoding="utf-8").strip().splitlines()
    assert lines[0] == "tag,timestamp,value"
    assert len(lines) == 3
    assert any(line.startswith("KEYENCE.ILS100.CH1,") and line.endswith(",12.3450") for line in lines[1:])
    assert any(line.startswith("KEYENCE.ILS100.CH2,") and line.endswith(",-67.8900") for line in lines[1:])


def test_full_pipeline_s600_scale_regression(tmp_path: Path):
    """Bug from v0.1.0: a single global VALUE_SCALE=0.001 was applied to every
    head, but the IL-S600 emits at 0.01 mm/count, so S600 readings landed at
    1/10 of field value (e.g. 800 mm at the head showed up as 80 in the CSV).
    Pin the fix end-to-end: raw 80000 counts on an IL-S600 channel must write
    '800.0000', not '80.0000'."""
    def responder(cmd: str) -> bytes:
        return b"MS,01,+000080000\r\n"

    gw = GatewayConfig(
        gw_id="GW1",
        host="ignored",
        port=0,
        lasers=(_laser(1, "KEYENCE.ILS600.CH1", model="IL-S600"),),
    )
    writer = _writer(tmp_path)

    with FakeKeyenceServer(responder=responder) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            samples = _build_samples(c.read_all_channels(), gw, set())
            writer.write(samples)
    writer.close()

    lines = next(tmp_path.glob("*.csv")).read_text(encoding="utf-8").strip().splitlines()
    assert lines[1].startswith("KEYENCE.ILS600.CH1,") and lines[1].endswith(",800.0000")


def test_full_pipeline_marks_over_range_as_blank(tmp_path: Path):
    def responder(cmd: str) -> bytes:
        return b"MS,01,+FFFFFFFFF\r\n"

    gw = GatewayConfig(gw_id="GW1", host="ignored", port=0, lasers=(_laser(1, "KEYENCE.ILS100.CH1"),))
    writer = _writer(tmp_path)

    with FakeKeyenceServer(responder=responder) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()
            samples = _build_samples(readings, gw, set())
            writer.write(samples)
    writer.close()

    lines = next(tmp_path.glob("*.csv")).read_text(encoding="utf-8").strip().splitlines()
    assert lines[0] == "tag,timestamp,value"
    assert lines[1].endswith(",")  # value column empty


def test_full_pipeline_skips_unmapped_channels(tmp_path: Path):
    def responder(cmd: str) -> bytes:
        return b"MS,01,+000001000,02,+000002000,03,+000003000\r\n"

    gw = GatewayConfig(gw_id="GW1", host="ignored", port=0, lasers=(_laser(2, "ONLY.CH2"),))
    writer = _writer(tmp_path)

    with FakeKeyenceServer(responder=responder) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()
            samples = _build_samples(readings, gw, set())
            writer.write(samples)
    writer.close()

    lines = next(tmp_path.glob("*.csv")).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert lines[1].startswith("ONLY.CH2,") and lines[1].endswith(",2.0000")


def test_shutdown_renames_in_progress_tmp(tmp_path: Path):
    """SIGINT-style shutdown mid-rotation: the .tmp file must become .csv."""
    writer = _writer(tmp_path)
    with FakeKeyenceServer() as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            gw = GatewayConfig(gw_id="GW1", host="ignored", port=0, lasers=(_laser(1, "T"),))
            samples = _build_samples(c.read_all_channels(), gw, set())
            writer.write(samples)
            assert list(tmp_path.glob("*.csv.tmp"))
            writer.close()  # graceful shutdown path
    assert not list(tmp_path.glob("*.csv.tmp"))
    assert list(tmp_path.glob("laser_GW1_*.csv"))


def test_two_gateways_produce_distinct_streams(tmp_path: Path):
    """Two gateway threads run in parallel, each writes its own file stream."""
    stop = threading.Event()
    app_cfg = AppConfig(
        sensor=SensorConfig(timeout_s=2.0, reconnect_backoff_s=0.5),
        sampling=SamplingConfig(interval_s=0.05),
        output=OutputConfig(directory=tmp_path, rotation_seconds=60, timestamp_format="%Y-%m-%d %H:%M:%S.%3f"),
        gateways=(),
        log_level="INFO",
    )
    with FakeKeyenceServer() as srv1, FakeKeyenceServer() as srv2:
        h1, p1 = srv1.address
        h2, p2 = srv2.address
        gw1 = GatewayConfig(gw_id="GW1", host=h1, port=p1, lasers=(_laser(1, "GW1.T1"), _laser(2, "GW1.T2")))
        gw2 = GatewayConfig(gw_id="GW2", host=h2, port=p2, lasers=(_laser(1, "GW2.T1"), _laser(2, "GW2.T2")))
        t1 = threading.Thread(target=_run_gateway, args=(gw1, app_cfg, stop), name="gw-GW1")
        t2 = threading.Thread(target=_run_gateway, args=(gw2, app_cfg, stop), name="gw-GW2")
        t1.start()
        t2.start()
        # Poll until both gateways have produced a .tmp file (proves the worker loop ran).
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if list(tmp_path.glob("laser_GW1_*.csv.tmp")) and list(tmp_path.glob("laser_GW2_*.csv.tmp")):
                break
            time.sleep(0.05)
        stop.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        assert not t1.is_alive() and not t2.is_alive(), "workers did not exit on stop"

    gw1_files = list(tmp_path.glob("laser_GW1_*.csv"))
    gw2_files = list(tmp_path.glob("laser_GW2_*.csv"))
    assert gw1_files, "GW1 produced no output"
    assert gw2_files, "GW2 produced no output"
    assert not list(tmp_path.glob("*.csv.tmp")), "shutdown should rename all .tmp files"

    gw1_text = gw1_files[0].read_text(encoding="utf-8")
    gw2_text = gw2_files[0].read_text(encoding="utf-8")
    assert "GW1.T1" in gw1_text and "GW2.T1" in gw2_text
    assert "GW2.T1" not in gw1_text and "GW1.T1" not in gw2_text
