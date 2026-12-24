"""The alert for an order nobody confirmed: the home speakers, then Telegram.

The announcement goes over HTTP to the home app, which owns the speakers;
this repo never talks to Home Assistant. The speakers go first, so the Telegram
message can say whether they were reached. Each channel answers ``{"ok", "detail"}``
and never raises: one that failed is reported as failed, and never blocks the other.
"""

from __future__ import annotations

import json
import logging
import ssl
import time
from datetime import datetime
from typing import Optional
from urllib.parse import quote, urlparse

from src.automation.orders.order_watch import OrderState, PendingOrder
from src.notify import NotifierError
from src.safe_outbound import fetch
from src.settings.notify_config import build_notify_notifier, home_announce_url

logger = logging.getLogger("order_alert")

HOME = "home"
TELEGRAM = "telegram"

_LIST_TIMEOUT_S = 15
# The announce call returns only once the speaker has finished talking.
_ANNOUNCE_TIMEOUT_S = 60
_TELEGRAM_ATTEMPTS = 3
_TELEGRAM_RETRY_S = 2.0


def _minutes_since_fill(order: PendingOrder, now: datetime) -> int:
    return max(1, round((now - datetime.fromisoformat(order.filled_at)).total_seconds() / 60))


def voice_text(order: PendingOrder, state: OrderState, now: datetime) -> str:
    """The spoken alert, in the household's language (Spanish)."""
    store = order.store.title()
    minutes = _minutes_since_fill(order, now)
    since = f"{minutes} minutos" if minutes < 120 else f"{minutes // 60} horas"
    if state is OrderState.UNKNOWN:
        problem = f"no se ha podido comprobar el pedido de {store}"
    else:
        problem = f"el pedido de {store} no está confirmado"
    return f"Atención: {problem}. El carrito se llenó hace {since}. Revisad si se ha hecho el pedido."


def telegram_text(order: PendingOrder, state: OrderState, now: datetime) -> str:
    """The Telegram alert: the store, how long ago, and what the speakers did."""
    store = order.store.title()
    minutes = _minutes_since_fill(order, now)
    since = f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"
    if state is OrderState.UNKNOWN:
        head = f"🚨 URGENT: could not check the {store} order."
        body = f"Its cart was filled {since} ago and the orders mailbox cannot be read. Check that the order was placed."
    else:
        head = f"🚨 URGENT: the {store} order is not confirmed."
        body = f"Its cart was filled {since} ago and no confirmation email has arrived. Review the cart and place the order."
    spoken = "sent" if order.alert.get(HOME, {}).get("ok") else "FAILED"
    return f"{head}\n{body}\nHome announcement: {spoken}."


def _this_pc_tls(url: str) -> Optional[ssl.SSLContext]:
    """TLS settings for the home app: its certificate names the network address, so only a
    call over this PC's own loopback, which nothing else can answer, skips the check."""
    if urlparse(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        return None
    context = ssl.create_default_context()
    context.check_hostname = False
    # security-exempt: loopback only, checked above; the certificate names the tailnet host
    context.verify_mode = ssl.CERT_NONE
    return context


def _home_request(path: str, *, timeout: float, payload: Optional[dict] = None) -> dict:
    """GET ``path`` from the home app, or POST ``payload`` to it; raises unless it answered 200."""
    url = f"{home_announce_url()}{path}"
    response = fetch(
        url,
        method="GET" if payload is None else "POST",
        headers={"Content-Type": "application/json"},
        body=None if payload is None else json.dumps(payload).encode("utf-8"),
        timeout=timeout,
        max_redirects=0,
        allow_loopback=True,
        tls_context=_this_pc_tls(url),
    )
    if response.status != 200:
        raise RuntimeError(f"HTTP {response.status}")
    return json.loads(response.body)


def announce_at_home(order: PendingOrder, state: OrderState, now: datetime) -> dict:
    """Announce on every online speaker; ok only when every one of them did."""
    text = voice_text(order, state, now)
    try:
        satellites = _home_request("/api/ha", timeout=_LIST_TIMEOUT_S)["satellites"]
        online = [str(row["entity_id"]) for row in satellites if row.get("online")]
    except Exception as err:  # noqa: BLE001 - one channel must never block the other
        return {"ok": False, "detail": f"the home app did not list its speakers ({type(err).__name__})"}
    if not online:
        return {"ok": False, "detail": "no speaker online"}
    reached = 0
    for entity_id in online:
        try:
            _home_request(f"/api/ha/satellites/{quote(entity_id)}/announce",
                          timeout=_ANNOUNCE_TIMEOUT_S, payload={"text": text})
            reached += 1
        except Exception as err:  # noqa: BLE001 - the next speaker is still worth trying
            logger.warning("⚠️ a home speaker did not announce (%s)", type(err).__name__)
    return {"ok": reached == len(online), "detail": f"{reached} of {len(online)} speaker(s) announced"}


def send_telegram(order: PendingOrder, state: OrderState, now: datetime) -> dict:
    """Send the message to the app's own chat, retrying a failed send."""
    try:
        notifier = build_notify_notifier()
    except (NotifierError, OSError, ValueError) as err:
        return {"ok": False, "detail": type(err).__name__}
    if notifier is None:
        return {"ok": False, "detail": "Telegram is not configured"}
    detail = ""
    for attempt in range(_TELEGRAM_ATTEMPTS):
        if attempt:
            time.sleep(_TELEGRAM_RETRY_S)
        try:
            notifier.send_text(telegram_text(order, state, now))
            return {"ok": True, "detail": ""}
        except (NotifierError, OSError, ValueError) as err:
            detail = type(err).__name__
    return {"ok": False, "detail": detail}


# In sending order: Telegram last, because its text reports the speakers.
CHANNELS = {HOME: announce_at_home, TELEGRAM: send_telegram}
