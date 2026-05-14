"""TCP round-trip tests against a fake DL-EN1 server.

Validate the full client path from socket bytes to parsed Reading objects.
"""
from __future__ import annotations

import pytest

from keyence_pi_bridge.keyence_client import KeyenceClient, KeyenceError
from tests.fakes import FakeKeyenceServer


def test_happy_path_two_channels():
    with FakeKeyenceServer() as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()

    assert [(r.channel, r.raw_count) for r in readings] == [(1, 12345), (2, -67890)]
    assert srv.commands_received == ["MS"]


def test_over_range_decimal_sentinel_is_none():
    """Real DL-EN1 emits decimal -99999998-ish when the target is lost."""
    def responder(cmd: str) -> bytes:
        return b"MS,01,-99999998,02,+000010000\r\n"

    with FakeKeyenceServer(responder=responder) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()

    assert readings[0].raw_count is None
    assert readings[1].raw_count == 10000


def test_over_range_hex_sentinel_is_none():
    def responder(cmd: str) -> bytes:
        return b"MS,01,+FFFFFFFFF,02,+000010000\r\n"

    with FakeKeyenceServer(responder=responder) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()

    assert readings[0].raw_count is None
    assert readings[1].raw_count == 10000


def test_sensor_error_reply_raises():
    def responder(cmd: str) -> bytes:
        return b"ER,MS,01\r\n"

    with FakeKeyenceServer(responder=responder) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            with pytest.raises(KeyenceError, match="sensor returned error"):
                c.read_all_channels()


def test_client_reassembles_chunked_response():
    """DL-EN1 may not deliver the whole reply in one TCP segment; the client
    must keep reading until it sees the CR terminator."""
    with FakeKeyenceServer(chunk_size=1) as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            readings = c.read_all_channels()

    assert readings[0].raw_count == 12345
    assert readings[1].raw_count == -67890


def test_back_to_back_reads_share_one_connection():
    with FakeKeyenceServer() as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            for _ in range(5):
                c.read_all_channels()

    assert srv.connections_handled == 1
    assert srv.commands_received == ["MS"] * 5


def test_reconnect_after_peer_close():
    """Server drops after 1 request; the client surfaces the error, the caller
    closes and reconnects, and the next read succeeds (this matches the
    error-handling pattern in main.py)."""
    with FakeKeyenceServer(close_after=1) as srv:
        host, port = srv.address
        c = KeyenceClient(host, port, timeout_s=2.0)
        c.connect()
        first = c.read_all_channels()
        assert first[0].raw_count == 12345

        with pytest.raises(KeyenceError):
            c.read_all_channels()

        c.close()
        c.connect()
        second = c.read_all_channels()
        assert second[0].raw_count == 12345
        c.close()

    assert srv.connections_handled == 2


def test_command_framing_is_clean():
    """No stray empty/garbage commands between requests on the wire."""
    with FakeKeyenceServer() as srv:
        host, port = srv.address
        with KeyenceClient(host, port, timeout_s=2.0) as c:
            c.read_all_channels()
            c.read_all_channels()

    assert srv.commands_received == ["MS", "MS"]
