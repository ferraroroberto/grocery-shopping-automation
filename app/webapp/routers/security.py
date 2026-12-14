"""The Settings Password row: ``GET``/``POST /api/security/password``.

Mounts the vendored ``src/security_routes.py`` behind the same bearer gate as every other
write route (the PC itself bypasses it). A factory, not a module-level router, because the
old plaintext value lives in the config the app loaded at start.
"""

from collections.abc import Callable

from fastapi import APIRouter

from app.middleware import require_authenticated
from src.security_routes import security_router


def build_router(legacy: Callable[[], str]) -> APIRouter:
    """The password routes; ``legacy`` answers with the old plaintext password, "" when none."""
    return security_router(
        guard=require_authenticated,
        # Every login reads the stored hash, so a new password never waits for a restart.
        restart_needed=lambda: False,
        legacy=legacy,
    )
