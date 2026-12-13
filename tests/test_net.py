"""Unit tests for src.net's LAN-IP and port probes and its whisper host-hint and audio-health helpers."""

from unittest.mock import MagicMock

import httpx
import pytest

from src.hub_client import hub_headers
from src.net import is_port_open, local_ip, whisper_host_hint, whisper_route_ok


def _response(status_code: int, **kwargs) -> httpx.Response:
    # httpx.Response.raise_for_status() requires `.request` to be set (even on
    # a 2xx) — real responses from httpx.get() always carry it; a bare
    # constructed Response doesn't unless given one here.
    return httpx.Response(status_code, request=httpx.Request("GET", "http://hub:8000/admin/api/models"), **kwargs)


def test_returns_host_on_match(monkeypatch):
    def fake_get(url, headers, timeout):
        assert url == "http://hub:8000/admin/api/models"
        assert headers == hub_headers("audio-health")
        return _response(200, json={"models": [
            {"id": "whisper", "display_name": "whisper-large-v3-turbo", "host": "gaming"},
        ]})

    monkeypatch.setattr("src.net.httpx.get", fake_get)
    assert whisper_host_hint("http://hub:8000", "whisper-large-v3-turbo") == "gaming"


def test_returns_none_when_no_match(monkeypatch):
    def fake_get(url, headers, timeout):
        return _response(200, json={"models": [
            {"id": "parakeet", "display_name": "parakeet-tdt-0.6b-v3", "host": "mac-mini-m4"},
        ]})

    monkeypatch.setattr("src.net.httpx.get", fake_get)
    assert whisper_host_hint("http://hub:8000", "whisper-large-v3-turbo") is None


def test_returns_none_on_connection_error(monkeypatch):
    def fake_get(url, headers, timeout):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("src.net.httpx.get", fake_get)
    assert whisper_host_hint("http://hub:8000", "whisper-large-v3-turbo") is None


def test_returns_none_on_http_error(monkeypatch):
    def fake_get(url, headers, timeout):
        return _response(500)

    monkeypatch.setattr("src.net.httpx.get", fake_get)
    assert whisper_host_hint("http://hub:8000", "whisper-large-v3-turbo") is None


def test_returns_none_on_bad_json(monkeypatch):
    def fake_get(url, headers, timeout):
        return _response(200, content=b"not json")

    monkeypatch.setattr("src.net.httpx.get", fake_get)
    assert whisper_host_hint("http://hub:8000", "whisper-large-v3-turbo") is None


def _route_get(status_code: int, **kwargs):
    def fake_get(url, timeout):
        assert url == "http://hub:8000/v1/audio/health"
        return _response(status_code, **kwargs)

    return fake_get


def test_route_ok_when_hub_audio_health_is_ok(monkeypatch):
    monkeypatch.setattr("src.net.httpx.get", _route_get(200, json={"status": "ok", "backends": []}))
    assert whisper_route_ok("http://hub:8000/") is True


def test_route_not_ok_when_not_the_hub_or_backend_failing(monkeypatch):
    for status in (404, 502, 503):
        monkeypatch.setattr("src.net.httpx.get", _route_get(status))
        assert whisper_route_ok("http://hub:8000") is False


def test_route_not_ok_when_health_reply_is_not_ok(monkeypatch):
    for kwargs in ({"json": {"status": "degraded"}}, {"json": ["ok"]}, {"content": b"not json"}):
        monkeypatch.setattr("src.net.httpx.get", _route_get(200, **kwargs))
        assert whisper_route_ok("http://hub:8000") is False


def test_route_not_ok_when_nothing_listens(monkeypatch):
    def fake_get(url, timeout):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("src.net.httpx.get", fake_get)
    assert whisper_route_ok("http://hub:8000") is False


# What `socket.create_connection` does per platform: connects, raises the platform's
# refused error, or times out.
@pytest.mark.parametrize(
    ("platform", "error", "is_open"),
    [
        ("win32", None, True),
        ("win32", ConnectionRefusedError(10061, "No connection could be made"), False),
        ("win32", TimeoutError("timed out"), False),
        ("darwin", None, True),
        ("darwin", ConnectionRefusedError(61, "Connection refused"), False),
        ("darwin", TimeoutError("timed out"), False),
        ("linux", None, True),
        ("linux", ConnectionRefusedError(111, "Connection refused"), False),
        ("linux", TimeoutError("timed out"), False),
    ],
)
def test_is_port_open_reads_each_platforms_connect_outcome(monkeypatch, platform, error, is_open):
    fake_socket = MagicMock()
    fake_socket.create_connection.side_effect = error
    monkeypatch.setattr("src.net.socket", fake_socket)

    assert is_port_open("http://127.0.0.1:8000") is is_open
    fake_socket.create_connection.assert_called_once_with(("127.0.0.1", 8000), timeout=1.5)


# What the UDP route lookup does per platform: names the LAN address, or raises
# that platform's "network is unreachable".
@pytest.mark.parametrize(
    ("platform", "error", "expected"),
    [
        ("win32", None, "192.0.2.10"),
        ("win32", OSError(10051, "A socket operation was attempted to an unreachable network"), "127.0.0.1"),
        ("darwin", None, "192.0.2.10"),
        ("darwin", OSError(51, "Network is unreachable"), "127.0.0.1"),
        ("linux", None, "192.0.2.10"),
        ("linux", OSError(101, "Network is unreachable"), "127.0.0.1"),
    ],
)
def test_local_ip_reads_each_platforms_route_outcome(monkeypatch, platform, error, expected):
    fake_socket = MagicMock()
    sock = fake_socket.socket.return_value
    sock.connect.side_effect = error
    sock.getsockname.return_value = ("192.0.2.10", 50000)
    monkeypatch.setattr("src.net.socket", fake_socket)

    assert local_ip() == expected
