import pytest

from keyence_pi_bridge import config as cfg


def _set_minimal_env(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("CSV_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("IL_S600_RANGE_MIN_MM", "200")
    monkeypatch.setenv("IL_S600_RANGE_MAX_MM", "1000")
    monkeypatch.setenv("IL_S100_RANGE_MIN_MM", "65")
    monkeypatch.setenv("IL_S100_RANGE_MAX_MM", "135")
    monkeypatch.setenv("IL_S065_RANGE_MIN_MM", "55")
    monkeypatch.setenv("IL_S065_RANGE_MAX_MM", "75")


def _clear_gateway_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Make sure stray real-environment GW vars don't leak into the test.
    for n in range(1, 20):
        monkeypatch.delenv(f"GW{n}_HOST", raising=False)
        monkeypatch.delenv(f"GW{n}_PORT", raising=False)
        for i in range(1, 20):
            monkeypatch.delenv(f"GW{n}_LASER{i}_TAG", raising=False)
            monkeypatch.delenv(f"GW{n}_LASER{i}_MODEL", raising=False)


def test_load_single_gateway(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GW1_HOST", "10.1.1.101")
    monkeypatch.setenv("GW1_LASER1_TAG", "B.GW1.L1")
    monkeypatch.setenv("GW1_LASER1_MODEL", "IL-S600")
    monkeypatch.setenv("GW1_LASER2_TAG", "B.GW1.L2")
    monkeypatch.setenv("GW1_LASER2_MODEL", "IL-S100")

    c = cfg.load_from_env(env_file=None)

    assert len(c.gateways) == 1
    gw = c.gateways[0]
    assert (gw.gw_id, gw.host, gw.port) == ("GW1", "10.1.1.101", 64000)
    assert [(las.index, las.pi_tag, las.model) for las in gw.lasers] == [
        (1, "B.GW1.L1", "IL-S600"),
        (2, "B.GW1.L2", "IL-S100"),
    ]
    assert gw.lasers[0].range_min_mm == 200 and gw.lasers[0].range_max_mm == 1000
    # S600 has 10 µm/count, S100 has 1 µm/count -- chained heads cannot share one scale.
    assert gw.lasers[0].value_scale == 0.01
    assert gw.lasers[1].value_scale == 0.001


def test_load_two_gateways(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GW1_HOST", "10.1.1.101")
    monkeypatch.setenv("GW1_LASER1_TAG", "B.GW1.L1")
    monkeypatch.setenv("GW1_LASER1_MODEL", "IL-S600")
    monkeypatch.setenv("GW2_HOST", "10.1.1.102")
    monkeypatch.setenv("GW2_PORT", "64001")
    monkeypatch.setenv("GW2_LASER1_TAG", "B.GW2.L1")
    monkeypatch.setenv("GW2_LASER1_MODEL", "IL-S065")

    c = cfg.load_from_env(env_file=None)

    assert [g.gw_id for g in c.gateways] == ["GW1", "GW2"]
    assert c.gateways[1].port == 64001
    assert c.gateways[1].lasers[0].model == "IL-S065"


def test_laser_numbering_stops_at_first_gap(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GW1_HOST", "10.1.1.101")
    monkeypatch.setenv("GW1_LASER1_TAG", "B.GW1.L1")
    monkeypatch.setenv("GW1_LASER1_MODEL", "IL-S600")
    monkeypatch.setenv("GW1_LASER2_TAG", "B.GW1.L2")
    monkeypatch.setenv("GW1_LASER2_MODEL", "IL-S100")
    # Gap at LASER3, but LASER4 set -- should be ignored.
    monkeypatch.setenv("GW1_LASER4_TAG", "B.GW1.L4")
    monkeypatch.setenv("GW1_LASER4_MODEL", "IL-S600")

    c = cfg.load_from_env(env_file=None)
    assert [las.index for las in c.gateways[0].lasers] == [1, 2]


def test_missing_csv_output_dir_raises(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    monkeypatch.delenv("CSV_OUTPUT_DIR", raising=False)
    monkeypatch.setenv("GW1_HOST", "10.0.0.1")
    monkeypatch.setenv("GW1_LASER1_TAG", "T")
    monkeypatch.setenv("GW1_LASER1_MODEL", "IL-S600")
    monkeypatch.setenv("IL_S600_RANGE_MIN_MM", "200")
    monkeypatch.setenv("IL_S600_RANGE_MAX_MM", "1000")
    with pytest.raises(ValueError, match="CSV_OUTPUT_DIR"):
        cfg.load_from_env(env_file=None)


def test_no_gateways_raises(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="no gateways"):
        cfg.load_from_env(env_file=None)


def test_missing_model_for_laser_raises(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GW1_HOST", "10.0.0.1")
    monkeypatch.setenv("GW1_LASER1_TAG", "T")
    # No GW1_LASER1_MODEL.
    with pytest.raises(ValueError, match="GW1_LASER1_MODEL"):
        cfg.load_from_env(env_file=None)


def test_unknown_model_raises(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GW1_HOST", "10.0.0.1")
    monkeypatch.setenv("GW1_LASER1_TAG", "T")
    monkeypatch.setenv("GW1_LASER1_MODEL", "IL-X999")
    with pytest.raises(ValueError, match="IL-X999"):
        cfg.load_from_env(env_file=None)


def test_model_without_range_block_raises(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    monkeypatch.setenv("CSV_OUTPUT_DIR", str(tmp_path))
    # IL-S600 has no range block.
    monkeypatch.delenv("IL_S600_RANGE_MIN_MM", raising=False)
    monkeypatch.delenv("IL_S600_RANGE_MAX_MM", raising=False)
    monkeypatch.setenv("GW1_HOST", "10.0.0.1")
    monkeypatch.setenv("GW1_LASER1_TAG", "T")
    monkeypatch.setenv("GW1_LASER1_MODEL", "IL-S600")
    with pytest.raises(ValueError, match="no range block"):
        cfg.load_from_env(env_file=None)


def test_gateway_with_no_lasers_raises(monkeypatch, tmp_path):
    _clear_gateway_env(monkeypatch)
    _set_minimal_env(monkeypatch, tmp_path)
    monkeypatch.setenv("GW1_HOST", "10.0.0.1")
    # No GW1_LASER1_TAG.
    with pytest.raises(ValueError, match="no lasers"):
        cfg.load_from_env(env_file=None)
