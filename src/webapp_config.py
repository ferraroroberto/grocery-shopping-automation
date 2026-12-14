"""Persisted FastAPI/PWA access configuration."""

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode, urlparse, urlunparse

from src.atomic_json import write_json_atomic

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "webapp_config.json"
# security-exempt: every interface on purpose, so the phone reaches the app over LAN or Tailscale. With
# auth_token set, BearerTokenMiddleware requires it from every caller but this PC; with none set the
# home network is trusted and tunnel requests are still refused.
DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8502
# The tray sets this in the webapp's environment; only then does the process
# poll the mailbox. Any other boot (worktree, fixture instance, scripts/webapp.bat) stays off.
EMAIL_POLLER_ENV = "GROCERY_EMAIL_POLLER"


@dataclass
class WebappConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    # hypercorn serves HTTP/2 over the certificate; uvicorn is the HTTP/1.1 fallback.
    server: str = "hypercorn"
    auth_token: str = ""
    auth_password: str = ""


def load_webapp_config(path: Optional[Path] = None) -> WebappConfig:
    """Return the persisted config, or defaults when none exists yet.

    An existing-but-unreadable file is not "nothing configured": it is a
    broken config that would otherwise lose the configured host/port the next
    time something calls :func:`save_webapp_config` over the defaults, so this
    logs the failure and raises rather than falling back silently.
    """
    target = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not target.exists():
        return WebappConfig()

    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("⚠️ Could not read %s (%s)", target, exc)
        raise

    cfg = WebappConfig(
        host=str(raw.get("host", DEFAULT_HOST)),
        port=int(raw.get("port", DEFAULT_PORT)),
        server=str(raw.get("server", "hypercorn")),
        auth_token=str(raw.get("auth_token", "")),
        auth_password=str(raw.get("auth_password", "")),
    )
    _validate(cfg)
    return cfg


def save_webapp_config(cfg: WebappConfig, path: Optional[Path] = None) -> Path:
    target = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    payload = {
        "host": cfg.host,
        "port": cfg.port,
        "server": cfg.server,
        "auth_token": cfg.auth_token,
        "auth_password": cfg.auth_password,
    }
    write_json_atomic(target, payload)
    return target


def append_auth_token(url: str, token: Optional[str]) -> str:
    if not token:
        return url
    parsed = urlparse(url)
    extra = urlencode({"token": token})
    query = f"{parsed.query}&{extra}" if parsed.query else extra
    return urlunparse(parsed._replace(query=query))


def _validate(cfg: WebappConfig) -> None:
    if not (1 <= cfg.port <= 65535):
        raise ValueError(f"port out of range: {cfg.port}")
    if cfg.server not in ("hypercorn", "uvicorn"):
        raise ValueError(f"invalid server: {cfg.server!r}")


if __name__ == "__main__":
    # ``scripts/webapp.bat`` / ``tray.bat`` read the bind address from here: "<host> <port>".
    _cfg = load_webapp_config()
    print(_cfg.host, _cfg.port)
