"""Webapp process manager — adopt-or-spawn for the HTTP/2 webapp.

- ``status()`` checks ``GET /healthz`` and a low-level TCP probe.
- ``start()`` adopts an already-listening uvicorn (no second spawn) or
  spawns ``python -m app.webapp.serve --app app.api:app`` from this venv, listening
  where the fleet bind rule says (``src.web.certs.resolve_webapp_bind`` over
  ``src/remote_bind.py``): every interface over HTTPS once a password is set,
  this PC over HTTP until then.
- ``stop()`` only terminates a process this manager spawned. An
  externally started uvicorn is left alone.

Used by the tray so launching ``tray.bat`` brings up the webapp. Standalone
``scripts/webapp.bat`` is the "server only, no tray" alternative.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from app.tray.single_instance import cross_process_lock
from src.no_window import NEW_GROUP_NO_WINDOW, NO_WINDOW
from src.remote_bind import DEFAULT_REMOTE_ACCESS, LOOPBACK, Bind
from src.uvicorn_launch import build_webapp_command, stop_process
from src.web.certs import BIND_STATE_ENV, cert_paths, resolve_webapp_bind
from src.web.net import local_ip
from src.webapp_config import (
    DEFAULT_PORT,
    EMAIL_POLLER_ENV,
    load_webapp_config,
)

logger = logging.getLogger(__name__)

OWNERSHIP_NONE = "none"
OWNERSHIP_OURS = "ours"
OWNERSHIP_EXTERNAL = "external"

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# Tailscale's own ACME round-trip is typically sub-second (cache hit, no
# renewal due); 60s covers a full issuance/renewal against Let's Encrypt
# without blocking tray startup indefinitely on a hung network call.
_CERT_RENEW_TIMEOUT_S = 60


@dataclass(frozen=True)
class WebappManagerConfig:
    """Runtime knobs for the tray-owned webapp. ``port``/``remote_access`` come from
    ``config/webapp_config.json`` (``src.webapp_config``) via :func:`load_config`;
    the defaults match that file's own. Where the webapp listens is not a knob:
    ``src/remote_bind.py`` decides it at each start."""

    port: int = DEFAULT_PORT
    remote_access: bool = DEFAULT_REMOTE_ACCESS
    startup_timeout_seconds: float = 15.0
    request_timeout_seconds: float = 1.0
    poll_interval_seconds: float = 0.4
    # hypercorn serves HTTP/2 over the certificate; uvicorn is the HTTP/1.1 fallback.
    server: str = "hypercorn"


@dataclass
class WebappStatus:
    running: bool
    ownership: str
    pid: Optional[int]
    port: int
    base_url: str  # the loopback URL, https:// when the webapp serves TLS
    detail: str


def load_config() -> WebappManagerConfig:
    """The tray's port and remote-access setting from ``webapp_config`` — the same
    values ``/api/access``, the named tunnel and ``scripts/webapp.bat`` read."""
    cfg = load_webapp_config()
    return WebappManagerConfig(port=cfg.port, remote_access=cfg.remote_access, server=cfg.server)


def cert_hostname(project_root: Optional[Path] = None) -> Optional[str]:
    """The ``.ts.net`` DNS SAN of the served cert — the URL other devices use.

    ``None`` when there is no cert pair, no ``.ts.net`` name in it, or the
    ``cryptography`` package (the generator's own dependency) is unavailable.
    Mirrors ``facilitation-suite``'s ``src/web/certs.py::cert_hostname``.
    """
    pair = cert_paths(project_root or PROJECT_ROOT)
    if pair is None:
        return None
    try:
        from cryptography import x509

        cert = x509.load_pem_x509_certificate(pair[0].read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        for name in san.value.get_values_for_type(x509.DNSName):
            if name.endswith(".ts.net"):
                return name
    except Exception as exc:  # noqa: BLE001 — a display convenience, never load-bearing
        logger.debug(f"cert_hostname: {exc}")
    return None


def _renew_tailscale_cert() -> None:
    """Best-effort auto-renew of the Tailscale (Let's Encrypt) cert before
    spawn. Mirrors ``scripts/webapp.bat``'s own ``--check`` call; never raises."""
    script = PROJECT_ROOT / "scripts" / "gen_tailscale_cert.py"
    if not script.exists():
        return
    try:
        result = subprocess.run(
            [sys.executable, str(script), "--check"],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=_CERT_RENEW_TIMEOUT_S,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f"⚠️  Tailscale cert renew check failed: {exc}")
        return
    output = f"{result.stdout or ''}{result.stderr or ''}".strip()
    if result.returncode != 0:
        logger.warning(f"⚠️  Tailscale cert --check exited {result.returncode}: {output}")
    elif output:
        logger.info(f"ℹ️  Tailscale cert --check: {output}")


def _probe_url(scheme: str, port: int) -> str:
    """Probes dial loopback whatever the webapp listens on: every bind answers there."""
    return f"{scheme}://{LOOPBACK}:{port}"


class WebappManager:
    """Start / stop / health-check the webapp process."""

    def __init__(self, config: Optional[WebappManagerConfig] = None) -> None:
        self.config = config or WebappManagerConfig()
        self._proc: Optional[subprocess.Popen] = None
        # What this manager last started the webapp with, and the scheme that last answered a probe.
        self._bind: Optional[Bind] = None
        self._scheme: Optional[str] = None
        self._session = requests.Session()
        # Loopback probe against a cert issued for the .ts.net name (or a
        # legacy self-signed one) — hostname never matches 127.0.0.1.
        # probe-fake-exempt: comment-only change, the probe itself is untouched
        # security-exempt: this app's own server on 127.0.0.1, whose certificate names the tailnet host
        self._session.verify = False
        try:
            import urllib3
            from urllib3.exceptions import InsecureRequestWarning
            urllib3.disable_warnings(InsecureRequestWarning)
        except Exception:
            pass

    @property
    def base_url(self) -> str:
        """The loopback URL: the scheme that last answered, else the one this manager started the webapp with."""
        scheme = self._scheme or (self._bind.scheme if self._bind else "https" if cert_paths(PROJECT_ROOT) else "http")
        return _probe_url(scheme, self.config.port)

    @property
    def public_url(self) -> str:
        """The URL to open / share: when this manager started the webapp for other devices,
        ``https://<host>.ts.net:<port>`` if the served cert names the tailnet host (no browser
        warning), else this PC's address; :attr:`base_url` (loopback) when it listens on this PC only."""
        if self._bind is None or not self._bind.remote:
            return self.base_url
        return f"https://{cert_hostname() or local_ip()}:{self.config.port}"

    def is_reachable(self) -> bool:
        for scheme in ("https", "http"):
            url = _probe_url(scheme, self.config.port) + "/healthz"
            try:
                # security-exempt: _probe_url builds a loopback URL from the configured port, never from input
                # probe-fake-exempt: comment-only change, the probe itself is untouched
                r = self._session.get(url, timeout=self.config.request_timeout_seconds)
                if r.status_code == 200:
                    self._scheme = scheme
                    return True
            except requests.RequestException:
                continue
        return False

    def is_port_in_use(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.2)
            return s.connect_ex((LOOPBACK, self.config.port)) == 0

    def status(self) -> WebappStatus:
        running_here = self._proc is not None and self._proc.poll() is None
        reachable = self.is_reachable() or self.is_port_in_use()

        if running_here and reachable:
            return WebappStatus(
                running=True,
                ownership=OWNERSHIP_OURS,
                pid=self._proc.pid,
                port=self.config.port,
                base_url=self.base_url,
                detail="running (started by this process)",
            )
        if reachable:
            return WebappStatus(
                running=True,
                ownership=OWNERSHIP_EXTERNAL,
                pid=None,
                port=self.config.port,
                base_url=self.base_url,
                detail="running (external — adopted)",
            )
        return WebappStatus(
            running=False,
            ownership=OWNERSHIP_NONE,
            pid=None,
            port=self.config.port,
            base_url=self.base_url,
            detail="not running",
        )

    def start(self, wait: bool = True) -> WebappStatus:
        # Race-safe adopt-or-spawn: serialize the
        # status()-then-Popen critical section across processes so two trays
        # starting at once cannot both spawn uvicorn. The loser blocks, then
        # re-checks below and adopts the now-listening webapp. cross_process_lock
        # fails open (mutex glitch / non-Windows), so it never blocks startup.
        # term-app-exempt: this app's fixed identifier
        with cross_process_lock(rf"Global\grocery-shopping-automation-webapp-start-{self.config.port}"):
            current = self.status()
            if current.running and current.ownership == OWNERSHIP_OURS:
                logger.info(f"ℹ️  Webapp already {current.detail}")
                return current
            if current.running:
                logger.info(f"🔗 Adopting external webapp at {current.base_url}")
                return current

            _renew_tailscale_cert()
            bind = self._resolve_bind()
            self._bind, self._scheme = bind, None
            cmd = self._build_command(bind)
            logger.info(f"🚀 Starting webapp: {' '.join(cmd)}")

            env = os.environ.copy()
            env[BIND_STATE_ENV] = bind.state
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            env[EMAIL_POLLER_ENV] = "1"  # the tray-owned webapp is the one that polls Gmail

            try:
                popen_kwargs: Dict[str, Any] = dict(
                    cwd=str(PROJECT_ROOT),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    creationflags=NEW_GROUP_NO_WINDOW,
                )
                self._proc = subprocess.Popen(cmd, **popen_kwargs)
            except FileNotFoundError as exc:
                raise RuntimeError(f"❌ python launcher not found: {exc}") from exc
            except Exception as exc:
                raise RuntimeError(f"❌ failed to launch webapp: {exc}") from exc

            if wait:
                self._wait_until_ready()
            return self.status()

    def restart(self, wait: bool = True) -> WebappStatus:
        """Stop (if we own it) and start again. Used by the tray to pick up code changes."""
        status = self.status()
        if status.running and status.ownership == OWNERSHIP_EXTERNAL:
            raise RuntimeError(
                "Webapp is running but was started externally — cannot restart from here"
            )
        if status.running:
            self.stop()
        return self.start(wait=wait)

    def stop(self) -> WebappStatus:
        status = self.status()
        if status.ownership == OWNERSHIP_EXTERNAL:
            logger.info("✋ Leaving external webapp running (not ours)")
            return status
        if not status.running or self._proc is None:
            return status

        p = self._proc
        try:
            stop_process(p, "webapp")
        finally:
            self._proc = None

        return WebappStatus(
            running=False,
            ownership=OWNERSHIP_NONE,
            pid=None,
            port=self.config.port,
            base_url=self.base_url,
            detail="stopped",
        )

    def _resolve_bind(self) -> Bind:
        """The fleet bind rule for the stored config (a password saved since the last start counts), on this manager's port."""
        cfg = replace(load_webapp_config(), port=self.config.port, remote_access=self.config.remote_access)
        return resolve_webapp_bind(cfg, PROJECT_ROOT)

    def _build_command(self, bind: Bind) -> List[str]:
        return build_webapp_command(bind, server=self.config.server)

    def _wait_until_ready(self) -> None:
        deadline = time.time() + self.config.startup_timeout_seconds
        while time.time() < deadline:
            if self._proc is None or self._proc.poll() is not None:
                raise RuntimeError("❌ webapp uvicorn exited before becoming ready")
            if self.is_reachable():
                logger.info(f"✅ Webapp ready at {self.base_url}")
                return
            time.sleep(self.config.poll_interval_seconds)
        raise RuntimeError(
            f"❌ webapp did not become ready within "
            f"{self.config.startup_timeout_seconds}s"
        )
