"""Remote-control security contract: this app's redirect and ticket behaviour.

The app has no webhook route, so the replay check is not wired. Contract: docs/security-ratchet.md
("Safe remote control"); the checks: tests/security/_security_contract.py.
"""

from __future__ import annotations

import app.api as api
from src.safe_outbound import OutboundRefused, fetch
from tests.security._security_contract import (
    assert_redirect_to_metadata_refused,
    assert_ticket_single_use,
)

STREAM = "/api/automation/events"


def test_a_redirect_to_the_metadata_address_is_refused() -> None:
    assert_redirect_to_metadata_refused(lambda url: fetch(url, allow_loopback=True), refused=OutboundRefused)


def test_a_stream_ticket_opens_one_stream(client) -> None:
    cfg = api.app.state.webapp_config
    orig_token = cfg.auth_token
    cfg.auth_token = "contract-token"
    try:
        def mint() -> str:
            resp = client.post(
                "/api/stream-ticket", json={"path": STREAM}, headers={"Authorization": "Bearer contract-token"},
            )
            return resp.json()["ticket"]

        def redeem(ticket: str) -> bool:
            return client.get(STREAM, params={"ticket": ticket}).status_code == 200

        assert_ticket_single_use(mint, redeem)
    finally:
        cfg.auth_token = orig_token
