"""Read-only Gmail token and sender whitelist for this app.

Wires the app's own config layer to the vendored, domain-free
``src.google_oauth`` package (one shared OAuth client fleet-wide, one token per
app; scope ``gmail.readonly``). This app's token is :data:`APP_TOKEN_PATH`,
minted by the consent command in ``docs/running/configuration.md``. While that file does
not exist the old token (:data:`LEGACY_TOKEN_PATH`, or ``GMAIL_TOKEN_PATH``) is
read instead, so the email check keeps working until the owner has consented.
The sender whitelist comes from the gitignored ``config/gmail_config.json``; a
missing file just resolves to an empty whitelist.
``config/gmail_config.sample.json`` is the committed template.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from src.google_oauth import GmailMailbox, build_gmail_client
from src.store.atomic_json import write_json_atomic

logger = logging.getLogger("gmail_config")

_REPO_ROOT = Path(__file__).resolve().parents[2]
APP_TOKEN_PATH = _REPO_ROOT / "auth" / "google" / "gmail_token.json"
# The mailbox the orders are placed from, which may be another person's: its own token.
ORDERS_TOKEN_PATH = _REPO_ROOT / "auth" / "google" / "orders_gmail_token.json"
LEGACY_TOKEN_PATH = _REPO_ROOT / "auth" / "gmail" / "token.json"
DEFAULT_WHITELIST_PATH = _REPO_ROOT / "config" / "gmail_config.json"


DEFAULT_POLLER_INTERVAL_MINUTES = 60
# Floor keeps the poller from hammering the Gmail API; the ceiling is one day, so a
# typo'd interval can't silently park the watch.
MIN_POLL_INTERVAL_MINUTES = 5
MAX_POLL_INTERVAL_MINUTES = 1440

# How long after a cart is filled its order must be confirmed. The floor leaves time to
# review and pay; past a day the alert would come too late to be one.
DEFAULT_ORDER_WAIT_MINUTES = 60
MIN_ORDER_WAIT_MINUTES = 15
MAX_ORDER_WAIT_MINUTES = 1440


@dataclass
class MonitoredSender:
    """One whitelisted sender plus its Auto-tab monitoring metadata."""

    address: str
    name: str = ""
    store: str = ""
    enabled: bool = True


@dataclass
class PollerSettings:
    """Background email-poller switch + cadence, and the wait before an order alert."""

    enabled: bool = False
    interval_minutes: int = DEFAULT_POLLER_INTERVAL_MINUTES
    order_wait_minutes: int = DEFAULT_ORDER_WAIT_MINUTES


def _read_config(target: Path) -> dict:
    if not target.exists():
        return {}
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("⚠️ Could not read %s (%s); treating config as empty", target, exc)
        return {}
    if not isinstance(raw, dict):
        logger.warning("⚠️ %s is not a JSON object; treating config as empty", target)
        return {}
    return raw


def load_monitored_senders(path: Optional[Path] = None) -> list[MonitoredSender]:
    """Return the senders with their store mapping + per-sender enable flag."""

    target = Path(path) if path is not None else DEFAULT_WHITELIST_PATH
    senders = _read_config(target).get("senders") or []
    return [
        MonitoredSender(
            address=str(entry.get("address") or ""),
            name=str(entry.get("name") or ""),
            store=str(entry.get("store") or ""),
            enabled=bool(entry.get("enabled", True)),
        )
        for entry in senders
        if isinstance(entry, dict) and entry.get("address")
    ]


def _clamped(value: object, default: int, low: int, high: int) -> int:
    """``value`` as minutes within ``low``..``high``; ``default`` when it is not a number."""
    try:
        minutes = int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError):
        minutes = default
    return max(low, min(high, minutes))


def load_poller_settings(path: Optional[Path] = None) -> PollerSettings:
    """Return the poller switch + cadence; defaults to off / hourly."""

    target = Path(path) if path is not None else DEFAULT_WHITELIST_PATH
    raw = _read_config(target).get("poller") or {}
    if not isinstance(raw, dict):
        raw = {}
    return PollerSettings(
        enabled=bool(raw.get("enabled", False)),
        interval_minutes=_clamped(raw.get("interval_minutes"), DEFAULT_POLLER_INTERVAL_MINUTES,
                                  MIN_POLL_INTERVAL_MINUTES, MAX_POLL_INTERVAL_MINUTES),
        order_wait_minutes=_clamped(raw.get("order_wait_minutes"), DEFAULT_ORDER_WAIT_MINUTES,
                                    MIN_ORDER_WAIT_MINUTES, MAX_ORDER_WAIT_MINUTES),
    )


def save_gmail_monitor_config(
    senders: list[MonitoredSender],
    settings: PollerSettings,
    path: Optional[Path] = None,
) -> Path:
    """Persist the full monitoring config (senders + poller), atomically."""

    target = Path(path) if path is not None else DEFAULT_WHITELIST_PATH
    payload = {
        "senders": [
            {"address": s.address, "name": s.name, "store": s.store, "enabled": s.enabled}
            for s in senders
        ],
        "poller": {
            "enabled": settings.enabled,
            "interval_minutes": settings.interval_minutes,
            "order_wait_minutes": settings.order_wait_minutes,
        },
    }
    write_json_atomic(target, payload)
    return target


def legacy_token_path() -> Path:
    """Where the token from before the shared client is: ``GMAIL_TOKEN_PATH``, else the default."""
    load_dotenv(override=True)
    override = os.getenv("GMAIL_TOKEN_PATH")
    return Path(override) if override else LEGACY_TOKEN_PATH


def _confirmed_absent(path: Path) -> bool:
    """True only when there is no file; one that cannot be looked at is not an absent one."""
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError as exc:
        # security-exempt: logs the exception class name only, never the token or its path
        logger.warning("⚠️ A Gmail token could not be looked at (%s)", type(exc).__name__)
    return False


def fallback_token_path() -> Optional[Path]:
    """The old token while it stands in for a missing app token, else ``None``.

    Only a confirmed absence of the app's own token falls back: one that is there
    but expired or unreadable is reported as it is, never covered by the old one.
    """
    if not _confirmed_absent(APP_TOKEN_PATH):
        return None
    legacy = legacy_token_path()
    return None if _confirmed_absent(legacy) else legacy


def token_path() -> Path:
    """The token the email check reads right now."""
    legacy = fallback_token_path()
    if legacy is None:
        return APP_TOKEN_PATH
    logger.info("ℹ️ Gmail: reading the old token until this app's consent has been run")
    return legacy


def build_gmail_mailbox() -> GmailMailbox:
    """Return a ready-to-use read-only :class:`GmailMailbox` over the current token."""

    return GmailMailbox(build_gmail_client(token_path()))


def build_orders_mailbox() -> GmailMailbox:
    """Return the read-only mailbox the orders are placed from, over its own token.

    Never falls back to :func:`build_gmail_mailbox`: a mailbox the orders do not reach
    would read as "no confirmation", when nobody could look.
    """

    return GmailMailbox(build_gmail_client(ORDERS_TOKEN_PATH))
