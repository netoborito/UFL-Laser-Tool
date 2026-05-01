import time
from datetime import datetime
from pathlib import Path

from keyence_pi_bridge.csv_writer import CsvWriter, TagSample


def _writer(tmp_path: Path, rotation_seconds: int = 60) -> CsvWriter:
    return CsvWriter(
        directory=tmp_path,
        gw_id="GW1",
        rotation_seconds=rotation_seconds,
        timestamp_format="%Y-%m-%d %H:%M:%S.%3f",
    )


def test_long_format_writes_one_row_per_tag(tmp_path: Path):
    w = _writer(tmp_path)
    ts = datetime(2026, 5, 1, 14, 0, 0, 20000)  # 20 ms
    w.write([
        TagSample(ts, "BUILDING.GW1.LASER01.DISTANCE_MM", 5.5220),
        TagSample(ts, "BUILDING.GW1.LASER02.DISTANCE_MM", None),  # over-range
    ])
    w.close()

    files = list(tmp_path.glob("*.csv"))
    assert len(files) == 1 and files[0].name.startswith("laser_GW1_")
    lines = files[0].read_text(encoding="utf-8").strip().splitlines()
    assert lines[0] == "tag,timestamp,value"
    assert lines[1] == "BUILDING.GW1.LASER01.DISTANCE_MM,2026-05-01 14:00:00.020,5.5220"
    assert lines[2] == "BUILDING.GW1.LASER02.DISTANCE_MM,2026-05-01 14:00:00.020,"


def test_writes_to_tmp_until_close(tmp_path: Path):
    w = _writer(tmp_path)
    w.write([TagSample(datetime(2026, 5, 1, 14, 0, 0), "T", 1.0)])

    # Mid-write: file is *.csv.tmp, no *.csv yet -> UFL skips it.
    assert list(tmp_path.glob("*.csv.tmp"))
    assert not list(tmp_path.glob("laser_GW1_*.csv"))

    w.close()
    assert not list(tmp_path.glob("*.csv.tmp"))
    assert list(tmp_path.glob("laser_GW1_*.csv"))


def test_seconds_rotation_atomic_rename(tmp_path: Path):
    w = _writer(tmp_path, rotation_seconds=1)
    w.write([TagSample(datetime(2026, 5, 1, 14, 0, 0), "T", 1.0)])
    time.sleep(1.05)
    # Trigger rotation by writing again; first file gets renamed to .csv.
    w.write([TagSample(datetime(2026, 5, 1, 14, 0, 1), "T", 2.0)])

    csvs = sorted(tmp_path.glob("laser_GW1_*.csv"))
    tmps = list(tmp_path.glob("*.csv.tmp"))
    assert len(csvs) == 1, "first file should be renamed to .csv after rotation"
    assert len(tmps) == 1, "second file should still be .csv.tmp"

    w.close()
    csvs = sorted(tmp_path.glob("laser_GW1_*.csv"))
    tmps = list(tmp_path.glob("*.csv.tmp"))
    assert len(csvs) == 2 and not tmps


def test_close_with_no_writes_is_noop(tmp_path: Path):
    w = _writer(tmp_path)
    w.close()
    assert not list(tmp_path.iterdir())


def test_startup_sweeps_orphaned_tmp_from_prior_crash(tmp_path: Path):
    (tmp_path / "laser_GW1_20260501_140000.csv.tmp").write_text("partial,data\n")
    (tmp_path / "laser_GW2_20260501_140000.csv.tmp").write_text("other,gateway\n")
    _writer(tmp_path)  # GW1 only
    assert not list(tmp_path.glob("laser_GW1_*.csv.tmp"))
    # Other gateway's orphan is left for that gateway's writer to clean.
    assert list(tmp_path.glob("laser_GW2_*.csv.tmp"))


def test_filename_includes_gateway_id(tmp_path: Path):
    w = CsvWriter(tmp_path, gw_id="GW7", rotation_seconds=60, timestamp_format="%Y-%m-%d %H:%M:%S.%3f")
    w.write([TagSample(datetime(2026, 5, 1, 14, 0, 0), "T", 1.0)])
    w.close()
    assert any("laser_GW7_" in p.name for p in tmp_path.glob("*.csv"))
