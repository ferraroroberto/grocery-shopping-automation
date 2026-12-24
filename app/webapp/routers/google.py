"""``GET /api/google/connection``: the rows of Settings' Google group.

The app's own route over the vendored ``connection_payload``, because the list is
not fixed: while the app's token is missing and the old one stands in for it, a
second row says so, and it goes once the consent has been run.
"""

from typing import Any

from fastapi import APIRouter, Depends, Response

from app.middleware import require_authenticated
from src.google_connection_routes import GoogleConnection, connection_payload
from src.google_oauth import GMAIL_READONLY
from src.settings import gmail_config

# Shown in Settings and given in docs/running/configuration.md: relative to the app's
# folder, so it names no user and no machine.
_CONSENT = (
    r".venv\Scripts\python.exe -m src.google_oauth "
    r"--token auth\google\{token} --scope gmail.readonly"
)
CONSENT_COMMAND = _CONSENT.format(token="gmail_token.json")
# Signed in to with the account the orders are placed from.
ORDERS_CONSENT_COMMAND = _CONSENT.format(token="orders_gmail_token.json")

router = APIRouter(dependencies=[Depends(require_authenticated)])


def _connections() -> list[GoogleConnection]:
    def gmail(connection_id: str, label: str, token_path, command: str = CONSENT_COMMAND) -> GoogleConnection:
        return GoogleConnection(connection_id, label, token_path, (GMAIL_READONLY,), command)

    rows = [gmail("gmail", "Gmail", gmail_config.APP_TOKEN_PATH)]
    old = gmail_config.fallback_token_path()
    if old is not None:
        rows.append(gmail("gmail-old", "Gmail (old token)", old))
    rows.append(gmail("gmail-orders", "Gmail (orders)", gmail_config.ORDERS_TOKEN_PATH, ORDERS_CONSENT_COMMAND))
    return rows


# A plain `def`: each probe blocks on the network, so it runs off the event loop.
@router.get("/api/google/connection")
def google_connection(response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return {"connections": [connection_payload(connection) for connection in _connections()]}
