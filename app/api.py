"""FastAPI entrypoint for the PWA.

Composition root only: build the app, wire the middleware and the static
mount, and include one router per concern. Every route lives in
``app/webapp/routers/`` — add endpoints there, not here.
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.middleware import Middleware

from app import email_poller
from app.api_common import STATIC_DIR
from app.middleware import BearerTokenMiddleware, SecurityHeadersMiddleware
from app.static_files import BUILD_INFO, CachingStaticFiles
from app.webapp.routers import (
    audio,
    automation,
    data_structure,
    email,
    google,
    inventory,
    product_search,
    restart,
    security,
    stores,
    system,
    usage,
    voice,
)
from src.compression import StreamSafeGZipMiddleware
from src.login_alert import build_login_alert
from src.login_lockout import LoginLockout
from src.request_timing import RequestTimingMiddleware
from src.settings.log_setup import configure_logging
from src.settings.notify_config import build_alert_notifier
from src.store.data import CONFIG
from src.webapp_config import EMAIL_POLLER_ENV, load_webapp_config

configure_logging()
logger = logging.getLogger("email_poller")


@asynccontextmanager
async def _lifespan(_: FastAPI):
    # The poller is opt-in per process: only the tray sets EMAIL_POLLER_ENV, so a
    # worktree, fixture or dev instance never reads the real mailbox. The
    # pytest guard stays on top — a test run must never trigger a live Gmail
    # check, even with the flag inherited.
    if "PYTEST_CURRENT_TEST" in os.environ:
        pass
    elif os.environ.get(EMAIL_POLLER_ENV) == "1":
        email_poller.start_poller()
    else:
        logger.info(f"ℹ️ Email poller is off (not launched by the tray; set {EMAIL_POLLER_ENV}=1 to opt in)")
    yield


# The stack is declared here, outermost first, so the security-header layer is visibly the outermost one and an
# auth refusal or a 304 passes through GZip unchanged and still carries the headers.
app = FastAPI(
    title=CONFIG["app"]["title"],
    version=CONFIG["app"]["version"],
    description=CONFIG["app"]["description"],
    lifespan=_lifespan,
    middleware=[
        Middleware(SecurityHeadersMiddleware),
        Middleware(StreamSafeGZipMiddleware, bypass_paths=()),
        # Inside GZip, outside auth: every /api/ answer, refusals included, carries its Server-Timing split.
        Middleware(RequestTimingMiddleware),
        Middleware(
            BearerTokenMiddleware,
            get_token=lambda: getattr(app.state.webapp_config, "auth_token", ""),
        ),
    ],
)
app.state.webapp_config = load_webapp_config()
app.state.login_lockout = LoginLockout(on_alert=build_login_alert("grocery", build_alert_notifier))
app.mount("/static", CachingStaticFiles(directory=STATIC_DIR, build_info=BUILD_INFO), name="static")

for _router in (
    system.router,
    inventory.router,
    stores.router,
    automation.router,
    product_search.router,
    audio.router,
    voice.router,
    email.router,
    google.router,
    usage.router,
    data_structure.router,
    restart.router,
):
    app.include_router(_router)
app.include_router(security.build_router(app))
