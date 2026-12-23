"""UI-free network helpers for the FastAPI app.

The routers need to discover the LAN IP of this machine and probe whether a
local service (LLM hub / voice-transcriber) is reachable. The
logic is UI-agnostic, so it lives here rather than in a router.
"""

from __future__ import annotations

import http.client
import json
import logging
import socket
from urllib.parse import urlparse

from src.safe_outbound import OutboundRefused, fetch
from src.voice.hub_client import hub_headers

# What a hub probe can raise besides a refusal: a refused or reset connection, a timeout, a malformed reply.
_PROBE_ERRORS = (OSError, http.client.HTTPException)

log = logging.getLogger(__name__)


def local_ip(fallback: str = "127.0.0.1") -> str:
    """Return this machine's LAN IP via the Google-DNS UDP trick.

    Opens a UDP socket toward ``8.8.8.8:80`` (no packets are actually sent) and
    reads back the local address the OS picked for that route. Returns
    ``fallback`` if the lookup fails (e.g. no network).
    """
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except OSError:
        return fallback


def is_port_open(url: str, timeout: float = 1.5) -> bool:
    """TCP reachability probe for a service URL (hub / voice-transcriber)."""
    parsed = urlparse(url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def whisper_route_ok(whisper_url: str, timeout: float = 10.0) -> bool:
    """Whether the hub's audio service answers at ``whisper_url``.

    An open port only proves something listens: the hub stays up when its
    whisper placement is down, and a stale per-machine whisper port can still pass a
    TCP check on some other process. The hub's own ``GET /v1/audio/health``
    answers 200 with ``status: ok`` when the audio service is up; a 404 means
    the URL is not the hub, and a connection error or 5xx means it is down.
    Probing a POST-only route instead would make the hub count every poll as a
    failed request. The hub checks every backend before it answers (about four
    seconds), so the default timeout is generous. Nothing is uploaded.
    """
    try:
        # hub-client-id-exempt: liveness probe of the hub, not a feature's request
        resp = fetch(f"{whisper_url.rstrip('/')}/v1/audio/health", timeout=timeout, allow_loopback=True)
    except OutboundRefused as exc:
        log.debug("ℹ️ audio health probe: refused (%s)", exc)
        return False
    except _PROBE_ERRORS as exc:
        log.debug("ℹ️ audio health probe: hub unreachable (%s)", exc)
        return False
    if resp.status == 404:
        log.debug("ℹ️ audio health probe: 404, %s is not the hub", whisper_url)
        return False
    if resp.status >= 500:
        log.debug("ℹ️ audio health probe: hub answered %s", resp.status)
        return False
    try:
        status = json.loads(resp.body).get("status")
    except (ValueError, AttributeError):
        log.debug("ℹ️ audio health probe: reply was not the hub's health JSON")
        return False
    if status != "ok":
        log.debug("ℹ️ audio health probe: status %r", status)
    return status == "ok"


def whisper_host_hint(hub_base_url: str, whisper_model: str, timeout: float = 2.0) -> str | None:
    """Which host local-llm-hub currently has ``whisper_model`` running on, if any.

    Called only after a direct probe against whisper's own static port has
    already reported "unreachable": local-llm-hub can fail whisper over to a
    different physical host (e.g. a "gaming" satellite machine), and a bare
    port check only sees whichever host ``whisper_url`` happens to be
    configured for. This turns a bare "unreachable" into an actionable hint
    ("it's running on X instead") pointing at the hub's placement UI, without
    changing what gets probed or how transcription itself is routed — best-effort
    only, so any failure (hub down, bad JSON, no match) returns ``None`` rather
    than raising.
    """
    try:
        resp = fetch(f"{hub_base_url.rstrip('/')}/admin/api/models",
                     headers=hub_headers("audio-health"), timeout=timeout, allow_loopback=True)
        if resp.status >= 400:
            return None
        rows = json.loads(resp.body).get("models", [])
        for row in rows:
            if row.get("display_name") == whisper_model:
                host = row.get("host")
                return host if isinstance(host, str) and host else None
        return None
    except Exception:  # noqa: BLE001 — a diagnostic hint must never break the health check
        return None
