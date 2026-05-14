import pytest

from keyence_pi_bridge.keyence_client import (
    KeyenceError,
    _parse_count,
    _parse_ms_response,
)


def test_parse_ms_two_distinct_unit_ids():
    """Sanity case: amplifiers with hand-assigned IDs."""
    readings = _parse_ms_response("MS,01,+000012345,02,-000067890")
    assert [(r.channel, r.unit_id, r.raw_count) for r in readings] == [
        (1, 1, 12345),
        (2, 2, -67890),
    ]


def test_parse_ms_chained_amps_same_unit_id():
    """Real capture: two chained IL-1050s both reporting unit_id 01.
    channel must be position-in-response, NOT the embedded ID."""
    readings = _parse_ms_response("MS,01,+000036820,01,+000008172")
    assert [(r.channel, r.unit_id, r.raw_count) for r in readings] == [
        (1, 1, 36820),
        (2, 1, 8172),
    ]


def test_parse_ms_single_channel_real_capture():
    """Exact bytes captured from the real DL-EN1 at 10.1.1.101:64000."""
    readings = _parse_ms_response("MS,01,+000005522")
    assert len(readings) == 1
    assert readings[0].channel == 1
    assert readings[0].unit_id == 1
    assert readings[0].raw_count == 5522


def test_parse_ms_handles_over_range():
    readings = _parse_ms_response("MS,01,+FFFFFFFFF,02,+000010000")
    assert readings[0].raw_count is None
    assert readings[1].raw_count == 10000


def test_parse_ms_rejects_bad_header():
    with pytest.raises(KeyenceError):
        _parse_ms_response("XX,01,+000001000")


def test_parse_ms_rejects_unpaired_body():
    with pytest.raises(KeyenceError):
        _parse_ms_response("MS,01,+000001000,02")


def test_parse_count_unparseable():
    with pytest.raises(KeyenceError):
        _parse_count("not a number")


def test_parse_count_decimal_oor_sentinel_low():
    """Exact bytes captured from the real DL-EN1 when the laser lost target."""
    assert _parse_count("-99999998") is None
    assert _parse_count("-99999999") is None
    assert _parse_count("-999999999") is None


def test_parse_count_decimal_oor_sentinel_high():
    assert _parse_count("+99999998") is None
    assert _parse_count("+99999999") is None
    assert _parse_count("+999999999") is None


def test_parse_ms_decimal_oor_in_one_channel():
    readings = _parse_ms_response("MS,01,-99999998,02,+000010000")
    assert readings[0].raw_count is None
    assert readings[1].raw_count == 10000


def test_parse_count_in_range_still_parses():
    assert _parse_count("+000005522") == 5522
    assert _parse_count("-000010435") == -10435


def test_parse_count_s600_field_value():
    """IL-S600 reading 800.00 mm at the head = 80000 counts on the wire
    (10 µm/count). Regression for the pre-0.1.1 global-scale bug that
    truncated S600 readings to 1/10 of field value."""
    assert _parse_count("+000080000") == 80000
