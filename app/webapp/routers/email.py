"""Email-monitor config + manual checks — the Settings pane's Email Watch card,
backed by the server-side poller in `app/email_poller`."""

from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app import email_poller
from src.settings.gmail_config import (
    MAX_ORDER_WAIT_MINUTES,
    MAX_POLL_INTERVAL_MINUTES,
    MIN_ORDER_WAIT_MINUTES,
    MIN_POLL_INTERVAL_MINUTES,
)

router = APIRouter()


class MonitorSenderPayload(BaseModel):
    address: str
    enabled: bool


class EmailMonitorConfigPayload(BaseModel):
    enabled: bool
    interval_minutes: int = Field(..., ge=MIN_POLL_INTERVAL_MINUTES, le=MAX_POLL_INTERVAL_MINUTES)
    # Left out by a page loaded before the setting existed: the saved wait is kept.
    order_wait_minutes: Optional[int] = Field(None, ge=MIN_ORDER_WAIT_MINUTES, le=MAX_ORDER_WAIT_MINUTES)
    senders: list[MonitorSenderPayload] = []


class EmailCheckPayload(BaseModel):
    # force=True re-processes the latest email even if already seen — the
    # Settings pane's end-to-end test path.
    force: bool = False


@router.get("/api/email-monitor/status")
def email_monitor_status() -> dict[str, Any]:
    """Config + last-check log for the Settings pane's Email Watch card."""
    return email_poller.status()


@router.put("/api/email-monitor/config")
def email_monitor_config(payload: EmailMonitorConfigPayload) -> dict[str, Any]:
    email_poller.update_config(
        enabled=payload.enabled,
        interval_minutes=payload.interval_minutes,
        order_wait_minutes=payload.order_wait_minutes,
        sender_flags={s.address: s.enabled for s in payload.senders},
    )
    return email_poller.status()


@router.post("/api/email-monitor/check")
def email_monitor_check(payload: EmailCheckPayload) -> dict[str, Any]:
    """Run one check now (sync — Gmail fetch takes a few seconds)."""
    email_poller.run_checks(force=payload.force, trigger="manual")
    return email_poller.status()
