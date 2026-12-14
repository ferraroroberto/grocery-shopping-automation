"""The Settings Password row: ``GET``/``POST /api/security/password``.

Mounts the vendored ``src/security_routes.py`` behind the same bearer gate as every other
write route (the PC itself bypasses it). A factory, not a module-level router, because the
old plaintext value and the access token live in the config the app loaded at start.
"""

from fastapi import APIRouter, FastAPI

from app.middleware import require_authenticated
from src.security_routes import security_router
from src.webapp_config import load_webapp_config, save_webapp_config


def build_router(app: FastAPI) -> APIRouter:
    """The password routes, reading the old plaintext password and the access token from the live config."""
    return security_router(
        guard=require_authenticated,
        # Every login reads the stored hash, so a new password never waits for a restart.
        restart_needed=lambda: False,
        legacy=lambda: app.state.webapp_config.auth_password,
        # Sign-in from another device also needs the access token; the first password save creates it.
        read_access_token=lambda: app.state.webapp_config.auth_token,
        store_access_token=lambda token: store_access_token(app, token),
    )


def store_access_token(app: FastAPI, token: str) -> None:
    """Persist a new access token and hand it to the running app, so sign-in works without a restart."""
    # Re-read the file so every other setting stays as it is on disk.
    cfg = load_webapp_config()
    cfg.auth_token = token
    save_webapp_config(cfg)
    app.state.webapp_config.auth_token = token
