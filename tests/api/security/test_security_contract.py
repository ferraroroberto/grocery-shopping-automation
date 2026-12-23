"""Remote-control security contract: this app's redirect and ticket behaviour.

Contract: docs/ratchets/safety/security-ratchet.md ("Safe remote control"); the checks:
fleet_ratchets.security_contract.
"""

from __future__ import annotations

from fleet_ratchets.security_contract import (
    assert_redirect_to_metadata_refused,
    assert_ticket_single_use,
)

import app.api as api
from src.safe_outbound import OutboundRefused, fetch

# security-contract-exempt: replay: the app registers no webhook route, so no signed delivery arrives to replay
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
