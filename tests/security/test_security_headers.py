"""Every answer the app gives carries the framing, sniffing and referrer headers."""

from __future__ import annotations

import pytest

EXPECTED = {
    "x-frame-options": "DENY",
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
}


def _assert_headers(resp) -> None:
    for name, value in EXPECTED.items():
        assert resp.headers.get(name) == value, name


@pytest.mark.parametrize("path", ["/", "/healthz", "/static/app.js", "/api/no-such-route"])
def test_answers_carry_the_security_headers(client, path):
    _assert_headers(client.get(path))


def test_an_auth_refusal_carries_the_security_headers(client):
    from app.api import app

    cfg = app.state.webapp_config
    cfg.auth_token = "t" * 32
    resp = client.get("/api/items", headers={"cf-ray": "x"})
    assert resp.status_code == 401
    _assert_headers(resp)
