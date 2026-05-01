import pytest

from keyence_pi_bridge.keyence_client import (
    KeyenceError,
    _parse_ms_response,
    _parse_value,
)

SCALE = 0.001


def test_parse_ms_two_distinct_unit_ids():
    """Sanity case: amplifiers with hand-assigned IDs."""
    readings = _parse_ms_response("MS,01,+000012345,02,-000067890", SCALE)
    assert [(r.channel, r.unit_id, r.value_mm) for r in readings] == [
        (1, 1, 12.345),
        (2, 2, -67.89),
    ]


def test_parse_ms_chained_amps_same_unit_id():
    """Real capture: two chained IL-1050s both reporting unit_id 01.
    channel must be position-in-response, NOT the embedded ID."""
    readings = _parse_ms_response("MS,01,+000036820,01,+000008172", SCALE)
    assert [(r.channel, r.unit_id, r.value_mm) for r in readings] == [
        (1, 1, 36.820),
        (2, 1, 8.172),
    ]


def test_parse_ms_single_channel_real_capture():
    """Exact bytes captured from the real DL-EN1 at 10.1.1.101:64000."""
    readings = _parse_ms_response("MS,01,+000005522", SCALE)
    assert len(readings) == 1
    assert readings[0].channel == 1
    assert readings[0].unit_id == 1
    assert readings[0].value_mm == pytest.approx(5.522)


def test_parse_ms_handles_over_range():
    readings = _parse_ms_response("MS,01,+FFFFFFFFF,02,+000010000", SCALE)
    assert readings[0].value_mm is None
    assert readings[1].value_mm == 10.0


def test_parse_ms_rejects_bad_header():
    with pytest.raises(KeyenceError):
        _parse_ms_response("XX,01,+000001000", SCALE)


def test_parse_ms_rejects_unpaired_body():
    with pytest.raises(KeyenceError):
        _parse_ms_response("MS,01,+000001000,02", SCALE)


def test_parse_value_unparseable():
    with pytest.raises(KeyenceError):
        _parse_value("not a number", SCALE)


def test_parse_value_respects_scale():
    assert _parse_value("+000005522", 0.001) == pytest.approx(5.522)
    assert _parse_value("+000005522", 0.0001) == pytest.approx(0.5522)


def test_parse_value_decimal_oor_sentinel_low():
    """Exact bytes captured from the real DL-EN1 when the laser lost target."""
    assert _parse_value("-99999998", SCALE) is None
    assert _parse_value("-99999999", SCALE) is None
    assert _parse_value("-999999999", SCALE) is None


def test_parse_value_decimal_oor_sentinel_high():
    assert _parse_value("+99999998", SCALE) is None
    assert _parse_value("+99999999", SCALE) is None
    assert _parse_value("+999999999", SCALE) is None


def test_parse_ms_decimal_oor_in_one_channel():
    readings = _parse_ms_response("MS,01,-99999998,02,+000010000", SCALE)
    assert readings[0].value_mm is None
    assert readings[1].value_mm == 10.0


def test_parse_value_in_range_still_parses():
    assert _parse_value("+000005522", SCALE) == pytest.approx(5.522)
    assert _parse_value("-000010435", SCALE) == pytest.approx(-10.435)
