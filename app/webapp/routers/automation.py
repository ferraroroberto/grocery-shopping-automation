"""Cart-automation control: start/stop the Playwright run, preview its argv,
and stream its output. One run at a time — it drives the shared Chrome
profile — tracked in this module's `_AUTOMATION_RUN`."""

import asyncio
import json
import uuid
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import automation_runner
from app.api_common import inventory_error
from app.webapp.routers.stores import store_directory
from src.automation.orders.order_watch import orders_status
from src.automation.orders.purchase_log import (
    read_fill_cleared,
    read_fill_history,
    read_last_fill,
    write_fill_cleared,
)
from src.automation.run_state import RunState
from src.store.data import purchase_logs_dir

router = APIRouter()

_AUTOMATION_RUN: dict[str, Any] = {}

HISTORY_DAYS = 10


class FillClearPayload(BaseModel):
    run: str


class AutomationStartPayload(BaseModel):
    store: str = "all"
    dry_run: bool = True
    cart_mode: str = "keep"


@router.post("/api/automation/start")
def automation_start(payload: AutomationStartPayload) -> dict[str, Any]:
    process = _AUTOMATION_RUN.get("process")
    if automation_runner.is_running(process):
        raise inventory_error(409, "automation already running")
    if payload.cart_mode not in {"keep", "clean"}:
        raise inventory_error(400, "cart_mode must be keep or clean")
    process, output_lines, reader_thread = automation_runner.start_run(
        payload.store,
        payload.dry_run,
        payload.cart_mode,
    )
    run_id = str(uuid.uuid4())
    _AUTOMATION_RUN.clear()
    _AUTOMATION_RUN.update(
        {
            "id": run_id,
            "process": process,
            "output_lines": output_lines,
            "reader_thread": reader_thread,
            "store": payload.store,
            "dry_run": payload.dry_run,
            "cart_mode": payload.cart_mode,
            "stop_requested": False,
        }
    )
    return automation_status()


@router.post("/api/automation/stop")
def automation_stop() -> dict[str, Any]:
    process = _AUTOMATION_RUN.get("process")
    # Only a run that is still going is stopped on purpose; a stop that finds it
    # already finished must not rewrite how it ended.
    if automation_runner.is_running(process):
        _AUTOMATION_RUN["stop_requested"] = True
    automation_runner.stop_run(process)
    return automation_status()


@router.post("/api/automation/reset")
def automation_reset() -> dict[str, Any]:
    """Dismiss a finished run — clears server state so the panel can start fresh."""
    if not automation_runner.is_running(_AUTOMATION_RUN.get("process")):
        _AUTOMATION_RUN.clear()
    return automation_status()


@router.get("/api/automation/fills")
def automation_fills() -> dict[str, Any]:
    """Shop's carts glance: the stores Fill carts knows, the last fill's outcome per store,
    whether the owner marked that fill done, and whether each store's order was placed."""
    logs_dir = purchase_logs_dir()
    last = read_last_fill(logs_dir)
    cleared = last is not None and last["run"] in read_fill_cleared(logs_dir)
    return {
        "stores": store_directory(),
        "last_fill": last,
        "cleared": cleared,
        "orders": orders_status(logs_dir),
    }


@router.get("/api/automation/fills/history")
def automation_fill_history() -> dict[str, Any]:
    """Fill history: the last ten fill days, newest first, each flagged when marked done."""
    logs_dir = purchase_logs_dir()
    cleared = read_fill_cleared(logs_dir)
    days = [{**day, "cleared": day["run"] in cleared} for day in read_fill_history(logs_dir, HISTORY_DAYS)]
    return {"days": days}


@router.post("/api/automation/fills/clear")
def automation_fill_clear(payload: FillClearPayload) -> dict[str, Any]:
    """Mark the latest fill done. ``run`` is the stamp the client saw: a newer fill is a 409."""
    logs_dir = purchase_logs_dir()
    last = read_last_fill(logs_dir)
    if last is None:
        raise inventory_error(404, "no fill to mark done")
    if payload.run != last["run"]:
        raise inventory_error(409, "a newer fill exists")
    write_fill_cleared(logs_dir, last["run"])
    return {"cleared": True, "run": last["run"]}


@router.get("/api/automation/status")
def automation_status() -> dict[str, Any]:
    process = _AUTOMATION_RUN.get("process")
    lines = list(_AUTOMATION_RUN.get("output_lines") or [])
    dry_run = bool(_AUTOMATION_RUN.get("dry_run", True))
    derived, returncode = automation_runner.run_state(
        process, lines, dry_run=dry_run, stop_requested=bool(_AUTOMATION_RUN.get("stop_requested"))
    )
    return {
        "id": _AUTOMATION_RUN.get("id"),
        "state": derived.state.value,
        "reason": derived.reason,
        # `running` and `returncode` stay for older clients; both come from the
        # same reading as `state`.
        "running": derived.state is RunState.RUNNING,
        "returncode": returncode,
        "store": _AUTOMATION_RUN.get("store", "all"),
        "dry_run": dry_run,
        "cart_mode": _AUTOMATION_RUN.get("cart_mode", "keep"),
        "lines": lines,
    }


@router.get("/api/automation/events")
async def automation_events():
    async def event_stream():
        last_count = -1
        while True:
            status = automation_status()
            lines = status["lines"]
            if len(lines) != last_count or not status["running"]:
                last_count = len(lines)
                yield f"data: {json.dumps(status, ensure_ascii=False)}\n\n"
            if not status["running"]:
                break
            await asyncio.sleep(0.75)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
