"""Shared webapp process lifecycle: the ``app.webapp.serve`` command line and the
stop sequence every launcher that spawns it — the tray (``app/tray/manager.py``),
the named-tunnel launcher (``scripts/run_named_tunnel.py``) and the manual
``scripts/webapp.bat`` (through :func:`main`) — needs the same way. Each caller keeps
its own spawn call (different cwd/env/stdout handling) and adopt-or-spawn policy;
where it listens is the bind ``src.web.certs.resolve_webapp_bind`` returns.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from src.remote_bind import Bind
from src.web.certs import BIND_STATE_ENV, PROJECT_ROOT, resolve_webapp_bind
from src.webapp_config import load_webapp_config

logger = logging.getLogger(__name__)


def build_webapp_command(
    bind: Bind,
    *,
    python: Optional[Path] = None,
    server: str = "hypercorn",
) -> List[str]:
    """``<python> -m app.webapp.serve --app app.api:app <bind flags> --log-level warning --server <server>``.

    ``<bind flags>`` are ``bind.serve_args()``: ``--host``/``--port``, plus ``--ssl-certfile``/
    ``--ssl-keyfile`` when the bind serves HTTPS.
    """
    return [
        str(python or sys.executable),
        "-m",
        "app.webapp.serve",
        "--app",
        "app.api:app",
        *bind.serve_args(),
        "--log-level",
        "warning",
        "--server",
        server,
    ]


def stop_process(proc: subprocess.Popen, name: str) -> None:
    """Stop ``proc``: CTRL_BREAK (Windows) → terminate → kill after 5s.
    Best-effort; any failure is logged at debug, never raised."""
    try:
        logger.info(f"Stopping {name} (pid={proc.pid})")
        if sys.platform == "win32":
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            except Exception:  # noqa: BLE001
                pass
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"{name} stop failed: {exc}")


def main() -> int:
    """Serve the webapp in the foreground where the fleet bind rule says (``src/remote_bind.py``),
    on the port and server that ``config/webapp_config.json`` names.

    This is ``scripts/webapp.bat``'s serve step: the same command the tray builds, so
    the manual launcher cannot drift from it. The server inherits this console,
    which is the point of a manual launch.
    """
    cfg = load_webapp_config()
    bind = resolve_webapp_bind(cfg)
    cmd = build_webapp_command(bind, server=cfg.server)
    print(
        f"[INFO] Starting {bind.scheme.upper()} FastAPI webapp on {bind.host}:{bind.port} "
        f"({cfg.server}), remote access: {bind.state}.",
        flush=True,
    )
    env = {**os.environ, BIND_STATE_ENV: bind.state}
    try:
        # no-window-exempt: a manual launch serves in the operator's own console
        # subprocess-timeout-exempt: the server runs until the operator stops it
        return subprocess.call(cmd, cwd=str(PROJECT_ROOT), env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
