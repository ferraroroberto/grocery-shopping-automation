"""CLI entry point: report each store's saved login on the shared Chrome profile.

Usage:
    python -m src.automation.check_logins [--store STORE] [--json] [--headless]

Read-only: opens the shared profile once (waiting with the
profile backoff if a sibling job holds it) and, for every store handler that
exposes ``check_login(page)``, loads the storefront and asks the store's own
session signal. It never reads or writes a cart, and never logs in or out.

Each store reports ``logged_in``, ``logged_out``, ``unknown`` or
``not_applicable`` with a detail line. ``unknown`` means the signal could not be
read (a bot challenge, an unexpected API answer, a timeout); ``not_applicable``
means the store declares no read-only check, so there is nothing to read.
``--json`` prints ``{store: {"state", "detail"}}`` to stdout for the app; the
log lines go to stderr. Exits 0 when every store that has a check is logged in
(and at least one was confirmed), else 1.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from types import ModuleType
from typing import Optional

from playwright.sync_api import Page

from src.automation.run_automation import HANDLERS
from src.automation.stores.browser import (
    NotLoggedInError,
    SessionExpiredError,
    launch_context,
)
from src.safe_files.safe_redact import redact

logger = logging.getLogger("automation.check_logins")

LOGGED_IN = "logged_in"
LOGGED_OUT = "logged_out"
UNKNOWN = "unknown"
NOT_APPLICABLE = "not_applicable"


def check_store(handler: ModuleType, page: Page) -> dict[str, str]:
    """Classify one store's login → ``{"state", "detail"}``. Never raises."""
    check = getattr(handler, "check_login", None)
    if check is None:
        return {"state": NOT_APPLICABLE, "detail": "no read-only login check for this store"}
    try:
        check(page)
    except (NotLoggedInError, SessionExpiredError) as err:
        logger.warning("⚠️ login check: %s", redact(err))
        return {"state": LOGGED_OUT, "detail": "the store reports no logged-in session"}
    except Exception as err:  # noqa: BLE001 — any other failure means "can't tell"
        # The answer reaches the app's client, so the cause stays in the log.
        logger.warning("⚠️ login check failed: %s: %s", type(err).__name__, redact(err))
        return {"state": UNKNOWN, "detail": "the login state could not be read, see the check log"}
    return {"state": LOGGED_IN, "detail": ""}


def check_all(stores: list[str], *, headless: bool = False) -> dict[str, dict[str, str]]:
    """Check ``stores`` over one Chrome context on the shared profile."""
    playwright, context, page = launch_context(headless=headless, wait_for_profile=True)
    try:
        results = {}
        for store in stores:
            results[store] = check_store(HANDLERS[store], page)
            logger.info("🔐 [%s] %s %s", store, results[store]["state"], results[store]["detail"])
        return results
    finally:
        context.close()
        playwright.stop()


def exit_code(results: dict[str, dict[str, str]]) -> int:
    """0 only when every store with a check is logged in; ``unknown`` never passes.

    A store with no check is skipped, but a run that confirmed no login at all
    (nothing but such stores, or no stores) is not a pass.
    """
    states = [r["state"] for r in results.values() if r["state"] != NOT_APPLICABLE]
    return 0 if states and all(state == LOGGED_IN for state in states) else 1


def main(argv: Optional[list[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Report each store's saved login (read-only).")
    parser.add_argument("--store", choices=sorted(HANDLERS), help="Only check this store.")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON on stdout.")
    parser.add_argument("--headless", action="store_true", help="Run Chrome headless (default: headed).")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    results = check_all([args.store] if args.store else list(HANDLERS), headless=args.headless)
    if args.json:
        print(json.dumps(results, ensure_ascii=False))
    else:
        for store, result in results.items():
            print(f"{store:<10} {result['state']:<10} {result['detail']}")
    return exit_code(results)


if __name__ == "__main__":
    raise SystemExit(main())
