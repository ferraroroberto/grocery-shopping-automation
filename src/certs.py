"""Where the webapp listens and which HTTPS cert pair it serves.

The listen decision is the vendored fleet rule, ``src/remote_bind.py``: remote
access is on unless ``config/webapp_config.json`` turns it off, the app stays on
this PC until a password is set, and with remote access on it serves every
interface over HTTPS (a pair already in the folder, else a self-signed leaf the
rule makes). :func:`resolve_webapp_bind` feeds that rule this app's inputs, and
every launcher (the tray's manager, ``scripts/webapp.bat`` through
``src.uvicorn_launch``, the named-tunnel launcher) goes through it, so they
cannot disagree about host, scheme or certificate.

The pair lives in ``webapp/certificates`` first, falling back to the repo-root
``certificates/`` an older install used.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from pathlib import Path
from typing import Optional

from src import password, remote_bind
from src.webapp_config import WebappConfig, load_webapp_config

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# The launcher hands the server the state it resolved: the server cannot re-derive it (that would make a
# certificate as an import side effect), and a process started any other way has none to report.
BIND_STATE_ENV = "GROCERY_REMOTE_STATE"
_KNOWN_STATES = frozenset(remote_bind.HINTS)


def cert_paths(project_root: Optional[Path] = None) -> Optional[tuple[Path, Path]]:
    """The ``(cert.pem, key.pem)`` pair uvicorn should serve, or ``None``.

    A directory counts only when it holds both files: a cert without its key
    can't be served, so it must not switch the app to HTTPS.
    """
    root = project_root or PROJECT_ROOT
    cert_dir = root / "webapp" / "certificates"
    cert, key = cert_dir / "cert.pem", cert_dir / "key.pem"
    if not cert.exists():
        cert_dir = root / "certificates"
        cert, key = cert_dir / "cert.pem", cert_dir / "key.pem"
    if cert.exists() and key.exists():
        return cert, key
    return None


def cert_dir(project_root: Optional[Path] = None) -> Path:
    """The folder the bind rule reads its pair from: where a usable pair already is, else ``webapp/certificates``.

    An older install's pair in the repo-root ``certificates/`` keeps serving (the phone already trusts it);
    a fresh install gets the self-signed leaf in ``webapp/certificates``.
    """
    pair = cert_paths(project_root)
    return pair[0].parent if pair else (project_root or PROJECT_ROOT) / "webapp" / "certificates"


def resolve_webapp_bind(cfg: Optional[WebappConfig] = None, project_root: Optional[Path] = None) -> remote_bind.Bind:
    """The bind for ``cfg`` (the stored webapp config by default); makes the self-signed leaf when remote access needs one.

    The password counts as set only when the access token exists too: the sign-in
    gate is the token, so a password alone would open the app to every device
    with nothing in front of it.
    """
    cfg = cfg or load_webapp_config()
    password_set = password.is_configured(legacy=cfg.auth_password)
    if password_set and not cfg.auth_token:
        logger.warning("⚠️ a password is set but the access token is not, so the app stays on this PC: save the password again in Settings")
        password_set = False
    bind = remote_bind.resolve_bind(
        cfg.port,
        remote_access=cfg.remote_access,
        password_set=password_set,
        cert_dir=cert_dir(project_root),
    )
    logger.info(f"ℹ️ remote access: {bind.state} ({remote_bind.hint(bind.state)})")
    return bind


def loopback_bind(port: int, project_root: Optional[Path] = None) -> remote_bind.Bind:
    """This PC only, over the pair in the folder when there is one.

    The named tunnel's ``cloudflared`` dials the app over loopback, so that launch must never listen wider.
    """
    bind = remote_bind.resolve_bind(port, remote_access=False, password_set=False)
    pair = cert_paths(project_root)
    return replace(bind, cert=pair[0], key=pair[1]) if pair else bind


def running_bind_state() -> Optional[str]:
    """The state the launcher resolved for this process, or ``None`` when it was not started through one."""
    state = os.environ.get(BIND_STATE_ENV, "")
    return state if state in _KNOWN_STATES else None
