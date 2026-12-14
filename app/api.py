"""FastAPI entrypoint for the PWA.

Composition root only: build the app, wire the middleware and the static
mount, and include one router per concern. Every route lives in
``app/webapp/routers/`` — add endpoints there, not here.
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import email_poller
from app.api_common import STATIC_DIR
from app.middleware import BearerTokenMiddleware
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
from src.data import CONFIG
from src.log_setup import configure_logging
from src.login_alert import build_login_alert
from src.login_lockout import LoginLockout
from src.notify_config import build_alert_notifier
from src.request_timing import RequestTimingMiddleware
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


app = FastAPI(
    title=CONFIG["app"]["title"],
    version=CONFIG["app"]["version"],
    description=CONFIG["app"]["description"],
    lifespan=_lifespan,
)
app.state.webapp_config = load_webapp_config()
app.state.login_lockout = LoginLockout(on_alert=build_login_alert("grocery", build_alert_notifier))
app.add_middleware(
    BearerTokenMiddleware,
    get_token=lambda: getattr(app.state.webapp_config, "auth_token", ""),
)
# Inside GZip, outside auth: every /api/ answer, refusals included, carries its Server-Timing split.
app.add_middleware(RequestTimingMiddleware)
# Added last so it is the outermost layer: an auth refusal or a 304 passes through unchanged.
app.add_middleware(StreamSafeGZipMiddleware, bypass_paths=())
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
app.include_router(security.build_router(lambda: app.state.webapp_config.auth_password))
