"""The Settings Security rows: ``GET``/``POST /api/security/password`` and ``GET /api/remote-access``.

Mounts the vendored ``src/security_routes.py`` behind the same bearer gate as every other
write route (the PC itself bypasses it). A factory, not a module-level router, because the
old plaintext value and the access token live in the config the app loaded at start.
"""

from typing import Any

from fastapi import APIRouter, FastAPI

from app.middleware import require_authenticated
from src import password, remote_bind
from src.security_routes import security_router
from src.web.certs import running_bind_state
from src.webapp_config import load_webapp_config, save_webapp_config

# The bind is fixed when the app starts, so these say what is still missing for it to open to a phone.
SAVE_AGAIN_HINT = "Save the password again in Settings to open this from your phone."
RESTART_HINT = "Restart the app to open this from your phone."


def build_router(app: FastAPI) -> APIRouter:
    """The password and remote-access routes, reading the old plaintext password and the access token from the live config."""
    router = security_router(
        guard=require_authenticated,
        # The bind is fixed at start: a first password only opens the app to the phone after a restart.
        restart_needed=lambda: running_bind_state() == remote_bind.STATE_NO_PASSWORD,
        legacy=lambda: app.state.webapp_config.auth_password,
        # Sign-in from another device also needs the access token; the first password save creates it.
        read_access_token=lambda: app.state.webapp_config.auth_token,
        store_access_token=lambda token: store_access_token(app, token),
    )

    @router.get("/api/remote-access")
    def remote_access() -> dict[str, Any]:
        """Whether other devices can open the app, for Settings; ``state`` is null when no launcher reported one."""
        return remote_status(app)

    return router


def remote_status(app: FastAPI) -> dict[str, Any]:
    """The bind this process started with, its one-line hint and what is missing when it stays on this PC.

    ``state`` is ``None`` when the app was not started through a launcher (a bare ``uvicorn``, a test):
    nothing is known, so nothing is claimed.
    """
    state = running_bind_state()
    if state is None:
        return {"state": None, "remote": False, "hint": ""}
    return {"state": state, "remote": state in remote_bind.REMOTE_STATES, "hint": _hint(app, state)}


def _hint(app: FastAPI, state: str) -> str:
    cfg = app.state.webapp_config
    if state == remote_bind.STATE_NO_PASSWORD and password.is_configured(legacy=cfg.auth_password):
        return RESTART_HINT if cfg.auth_token else SAVE_AGAIN_HINT
    return remote_bind.hint(state)


def store_access_token(app: FastAPI, token: str) -> None:
    """Persist a new access token and hand it to the running app, so sign-in works without a restart."""
    # Re-read the file so every other setting stays as it is on disk.
    cfg = load_webapp_config()
    cfg.auth_token = token
    save_webapp_config(cfg)
    app.state.webapp_config.auth_token = token
