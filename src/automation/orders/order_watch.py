"""Pending orders: did the order for a filled cart really go through?

A live cart run leaves the last step, placing the order, to a person. The run
records one pending order per store it put something in the cart of, with a
deadline. The app's email poller then calls :func:`tick`, which looks for the store's
order confirmation in the mailbox the orders are placed from and, past the deadline
with none, raises the alert (``order_alert.py``) once.

One JSON file per order under ``purchase_logs/state/orders/``: the run only ever
creates files and the app only ever updates them, so the two processes never write
the same one. A file holds the store, times and channel outcomes, never anything
read from an email beyond when it arrived.

See ``docs/shopping/order-watch.md`` for the states and the rules.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Optional

from src.automation.orders.item_matching import normalize
from src.google_oauth import GmailSearch
from src.settings.gmail_config import build_orders_mailbox
from src.store.atomic_json import write_json_atomic

logger = logging.getLogger("order_watch")

ORDERS_SUBDIR = Path("state") / "orders"
_STAMP = "%Y-%m-%dT%H%M%SZ"

# How far back order files are read. Longer than any likely outage of the app, so an
# order whose deadline passed while the app was off is still alerted on at its return.
_KEEP = timedelta(days=30)
# How long the app keeps showing an order.
_SHOW = timedelta(days=3)

# Mailbox reads: relaxed while the deadline is far, close together near it.
_CHECK_EVERY = timedelta(minutes=10)
_NEAR_WINDOW = timedelta(minutes=15)
_CHECK_EVERY_NEAR = timedelta(minutes=2)
# Past the alert a late order is still looked for, for a day.
_CHECK_EVERY_LATE = timedelta(minutes=15)
_LATE_WINDOW = timedelta(hours=24)
# One failed read at the deadline may be a network blip: retry this long before
# alerting that the mailbox cannot be read.
_UNREADABLE_GRACE = timedelta(minutes=5)

# Newest first, headers only: far above what a store sends in the days an order is
# watched, so promotions cannot push its confirmation out of the read.
_MAX_MESSAGES = 200

# The domains each store sends its order emails from; a subdomain counts too.
STORE_DOMAINS: dict[str, tuple[str, ...]] = {
    "ametller": ("ametllerorigen.cat", "ametllerorigen.com"),
    "carrefour": ("carrefour.es", "carrefour.com"),
    "mercadona": ("mercadona.es", "mercadona.com"),
}
# "The order was placed", on an accent-stripped lower-case subject. Being prepared or
# delivered is not it: that email can be about an earlier order.
_PLACED = re.compile(
    r"\b(pedido|comanda|compra)\b.*\b(confirmad[oa]|confirmat)\b"
    r"|\b(confirmacion|confirmacio)\b.*\b(pedido|comanda|compra)\b"
    r"|\b(hemos recibido|hem rebut)\b.*\b(pedido|comanda|compra)\b"
    # English, which Mercadona writes in. An apostrophe normalises to a space.
    r"|\bconfirmed order\b|\border\b.*\bconfirmed\b|\b(we have|we ve) received your order\b"
)
_NOT_PLACED = re.compile(r"\b(no|not|isn t|hasn t|falta|pending|pendiente|pendent|cancel\w*|anulad[oa])\b")


class OrderState(str, Enum):
    """Every state a filled cart's order can be in. The set is closed."""

    PENDING = "pending"  # before the deadline, no confirmation yet
    CONFIRMED = "confirmed"  # the store's confirmation email arrived
    OVERDUE = "overdue"  # past the deadline; the mailbox was read and holds none
    UNKNOWN = "unknown"  # past the deadline; the mailbox could not be read


@dataclass
class PendingOrder:
    """One store's cart, filled at ``filled_at``. Every time is a UTC ISO string."""

    store: str
    filled_at: str
    deadline: str
    path: Path
    checked_at: Optional[str] = None  # the last attempt to read the mailbox
    check_ok: Optional[bool] = None  # whether that attempt could read it
    confirmed_at: Optional[str] = None  # when the confirmation email arrived
    superseded: bool = False  # the same store's cart was filled again
    # Channel name -> {"ok": bool, "detail": str}, written as each one finishes.
    alert: dict[str, dict] = field(default_factory=dict)

    def save(self) -> None:
        doc = asdict(self)
        doc.pop("path")
        write_json_atomic(self.path, doc)


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def record_pending_orders(
    stores: Iterable[str], logs_dir: Path, wait_minutes: int, *, now: Optional[datetime] = None
) -> list[PendingOrder]:
    """Record one pending order per distinct store, due ``wait_minutes`` after ``now``."""
    filled = (now or _utc_now()).astimezone(timezone.utc)
    orders = []
    for store in sorted({s.strip().lower() for s in stores}):
        order = PendingOrder(
            store=store,
            filled_at=_iso(filled),
            deadline=_iso(filled + timedelta(minutes=wait_minutes)),
            path=logs_dir / ORDERS_SUBDIR / f"{filled.strftime(_STAMP)}_{store}.json",
        )
        order.save()
        logger.info("ℹ️ [%s] order pending: a confirmation is due by %s", store, order.deadline)
        orders.append(order)
    return orders


def load_orders(logs_dir: Path, *, now: Optional[datetime] = None) -> list[PendingOrder]:
    """The recent orders, oldest first; a broken file is logged and skipped."""
    oldest = ((now or _utc_now()) - _KEEP).strftime(_STAMP)
    names = {f.name for f in fields(PendingOrder)} - {"path"}
    orders = []
    for path in sorted((logs_dir / ORDERS_SUBDIR).glob("*_*.json")):
        if path.name < oldest:
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            order = PendingOrder(**{k: v for k, v in raw.items() if k in names}, path=path)
            _time(order.filled_at), _time(order.deadline)
        except (OSError, ValueError, TypeError, AttributeError) as err:
            logger.error("❌ order record %s unreadable, not watched: %s", path.name, type(err).__name__)
            continue
        orders.append(order)
    return orders


def order_state(order: PendingOrder, now: datetime) -> OrderState:
    """The one derive function. Past the deadline only a read made since then says overdue."""
    if order.confirmed_at:
        return OrderState.CONFIRMED
    deadline = _time(order.deadline)
    if now < deadline:
        return OrderState.PENDING
    if order.check_ok and order.checked_at and _time(order.checked_at) >= deadline:
        return OrderState.OVERDUE
    return OrderState.UNKNOWN


def orders_status(logs_dir: Path, *, now: Optional[datetime] = None) -> list[dict]:
    """Each store's latest order of the last days, for the app: state, times, alert outcome."""
    moment = now or _utc_now()
    latest = {order.store: order for order in load_orders(logs_dir, now=moment)}
    return [
        {
            "store": order.store,
            "state": order_state(order, moment).value,
            "filled_at": order.filled_at,
            "deadline": order.deadline,
            "confirmed_at": order.confirmed_at,
            "mailbox_ok": order.check_ok,
            "alert": {name: bool(result.get("ok")) for name, result in order.alert.items()},
        }
        for order in sorted(latest.values(), key=lambda o: o.store)
        if moment - _time(order.filled_at) <= _SHOW
    ]


# ------------------------------------------------------------- the confirmation


def is_order_confirmation(subject: str) -> bool:
    """True when a subject says an order was placed (confirmed or received by the store)."""
    text = normalize(subject)
    return bool(_PLACED.search(text)) and not _NOT_PLACED.search(text)


def _from_store(address: str, store: str) -> bool:
    domain = (address or "").strip().lower().rpartition("@")[2]
    return any(domain == d or domain.endswith(f".{d}") for d in STORE_DOMAINS[store])


def find_confirmation(mailbox, store: str, after: datetime, *, now: datetime) -> Optional[str]:
    """When the store's first confirmation after ``after`` arrived, or ``None``.

    Reads headers only, never a body. Raises whatever the mailbox raises: "could not
    look" is the caller's to record, never "no email".
    """
    if store not in STORE_DOMAINS:
        raise ValueError("no known sender for this store")
    search = GmailSearch(query=f"from:({' OR '.join(STORE_DOMAINS[store])})", lookback_days=(now - after).days + 2)
    arrived = [
        mail.timestamp
        for mail in mailbox.metadata(search, limit=_MAX_MESSAGES)
        if _time(mail.timestamp) > after
        and _from_store(mail.sender_address, store)
        and is_order_confirmation(mail.subject or "")
    ]
    return min(arrived, key=_time, default=None)


# --------------------------------------------------------------------- the tick


def _check_due(order: PendingOrder, now: datetime) -> bool:
    deadline = _time(order.deadline)
    if order.checked_at is None:
        return True
    since = now - _time(order.checked_at)
    if now >= deadline:
        if not order.alert:
            return True  # the alert is decided on a fresh read only
        return now < deadline + _LATE_WINDOW and since >= _CHECK_EVERY_LATE
    return since >= (_CHECK_EVERY_NEAR if now >= deadline - _NEAR_WINDOW else _CHECK_EVERY)


def _check_one(order: PendingOrder, now: datetime, mailbox, failure: Optional[Exception]) -> None:
    """Record what the mailbox says about one order; ``failure`` when it could not be opened."""
    if failure is None:
        try:
            order.confirmed_at = find_confirmation(mailbox, order.store, _time(order.filled_at), now=now)
        except Exception as err:  # noqa: BLE001 - any failure means "could not look"
            failure = err
    order.checked_at, order.check_ok = _iso(now), failure is None
    order.save()
    if failure is not None:
        # The class only: a Gmail error's text can carry the search or the account.
        logger.warning("⚠️ [%s] orders mailbox could not be read (%s)", order.store, type(failure).__name__)
    elif order.confirmed_at:
        logger.info("✅ [%s] order confirmed by the email of %s", order.store, order.confirmed_at)
    else:
        logger.info("ℹ️ [%s] no order confirmation yet, due by %s", order.store, order.deadline)


def _check(orders: list[PendingOrder], now: datetime, open_mailbox: Callable) -> None:
    """Open the mailbox once and check every one of ``orders`` against it."""
    mailbox, failure = None, None
    try:
        mailbox = open_mailbox()
    except Exception as err:  # noqa: BLE001 - any failure means "could not look"
        failure = err
    try:
        for order in orders:
            _check_one(order, now, mailbox, failure)
    finally:
        if mailbox is not None:
            mailbox.close()


def _alert_due(order: PendingOrder, now: datetime) -> bool:
    state = order_state(order, now)
    if state is OrderState.UNKNOWN:
        return bool(order.alert) or now >= _time(order.deadline) + _UNREADABLE_GRACE
    return state is OrderState.OVERDUE


def _alert(order: PendingOrder, now: datetime, channels: dict[str, Callable]) -> None:
    state = order_state(order, now)
    for name, send in channels.items():
        if name in order.alert:
            continue
        result = send(order, state, now)
        order.alert[name] = result
        order.save()
        if result["ok"]:
            logger.info("✅ [%s] %s order alert sent by %s", order.store, state.value, name)
        else:
            logger.error("❌ [%s] %s order alert by %s failed: %s", order.store, state.value, name, result["detail"])


def tick(
    logs_dir: Path,
    channels: dict[str, Callable[[PendingOrder, OrderState, datetime], dict]],
    *,
    now: Optional[datetime] = None,
    open_mailbox: Callable = build_orders_mailbox,
) -> None:
    """One pass: check the orders that are due, then alert on the ones past their deadline.

    ``channels`` are tried in order and each outcome is saved as it lands, so an app
    that dies between two of them resumes with the one left.
    """
    moment = now or _utc_now()
    newest: dict[str, PendingOrder] = {}
    for order in load_orders(logs_dir, now=moment):
        older = newest.get(order.store)
        if older is not None and not (older.confirmed_at or older.superseded):
            older.superseded = True
            older.save()
            logger.info("ℹ️ [%s] the cart was filled again: watching the newer order", order.store)
        newest[order.store] = order
    watched = [order for order in newest.values() if not order.confirmed_at]
    due = [order for order in watched if _check_due(order, moment)]
    if due:
        _check(due, moment, open_mailbox)
    for order in watched:
        if _alert_due(order, moment):
            _alert(order, moment, channels)
