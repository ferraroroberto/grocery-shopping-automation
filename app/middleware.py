"""Auth middleware for remote FastAPI/PWA access."""

import hmac
from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src import remote_bind
from src.web.stream_tickets import TICKETS

_AUTH_EXEMPT_PREFIXES = ("/static/",)
_AUTH_EXEMPT_EXACT = frozenset(
    {"/", "/manifest.json", "/healthz", "/api/health", "/api/login"}
)

# Cloudflare's edge stamps these on every request it proxies through a
# tunnel — their presence means the connection genuinely crossed the public
# internet before `cloudflared` handed it to uvicorn over loopback, so it
# must not be treated as a trusted same-machine caller (see
# scripts/run_named_tunnel.py, which binds uvicorn to 127.0.0.1 for the
# named-tunnel launch path). Same signal app-launcher's middleware uses.
_CLOUDFLARE_HEADERS = ("cf-ray", "cf-connecting-ip")
# An IPv6 literal is at most 45 characters; the cap keeps a forged header out of the lock table and the alert.
_MAX_ADDRESS_LEN = 64


def _via_cloudflare(headers) -> bool:
    return any(h in headers for h in _CLOUDFLARE_HEADERS)


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# The app is only ever opened as a top-level page, so no other site gets to frame it; `nosniff` keeps a
# browser from running an upload or a JSON answer as script; same-origin referrers keep a followed link
# from handing the app's address to the store it opens.
_SECURITY_HEADERS = (
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
)


class SecurityHeadersMiddleware:
    """Stamp the framing, sniffing and referrer headers on every HTTP answer.

    Pure ASGI, so a live stream (the SSE routes) is never buffered. A header a route already set is kept.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _SECURITY_HEADERS:
                    if name not in headers:
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_headers)


def is_cross_site_write(request: Request) -> bool:
    """Whether a state-changing request was sent by a page from another origin.

    A browser stamps ``Sec-Fetch-Site`` (and ``Origin`` on a write) itself, so a page cannot forge
    them. Another site's page open in this PC's browser can post to this app as this PC, so a write
    must come from this app's own origin. A caller that sends neither header (a script, ``curl``,
    the tray) is not a page and is not refused here.
    """
    if request.method in _SAFE_METHODS:
        return False
    fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if fetch_site:
        return fetch_site not in ("same-origin", "none")
    origin = request.headers.get("origin", "").strip()
    if not origin:
        return False
    return urlsplit(origin).netloc.lower() != request.headers.get("host", "").strip().lower()


def is_pc_itself(request: Request) -> bool:
    """Whether the request came straight from this machine, not through a proxy or tunnel.

    The one trust check: it lets the PC skip the bearer token and the login
    lock-out. The fleet rule decides what "this PC" is
    (``remote_bind.requires_sign_in`` with the request headers): a loopback peer
    carrying a forwarding header is a local proxy's hop, not the caller.
    ``cf-ray`` is held out as well, since the shared header list does not name it.
    """
    client_host = request.client.host if request.client else None
    return not remote_bind.requires_sign_in(client_host, request.headers) and not _via_cloudflare(request.headers)


def client_address(request: Request) -> str:
    """The address a login attempt is counted against.

    Behind the tunnel every public caller reaches uvicorn over loopback, so the
    socket address names nobody; the edge's ``cf-connecting-ip`` does. It is
    believed only from a loopback socket (the tunnel's own hop), so a LAN
    caller cannot mint addresses by forging the header.
    """
    host = request.client.host if request.client else "?"
    forwarded = request.headers.get("cf-connecting-ip", "").strip()
    if forwarded and remote_bind.is_loopback(host):
        return forwarded[:_MAX_ADDRESS_LEN]
    return host


def require_authenticated(request: Request) -> None:
    """Route dependency: refuse unless :class:`BearerTokenMiddleware` let this call in.

    The middleware marks a request it admitted by auth (no token configured off
    the public tunnel, the PC itself, or a matching token); the exempt paths
    (``/``, ``/static/*``, login) are admitted without that mark. A route that
    must never be reachable on an exempt path, such as the restart, depends on
    this so it cannot be mounted open, and an app built without the middleware
    refuses it too.
    """
    if not getattr(request.state, "auth_passed", False):
        raise HTTPException(status_code=401, detail="missing or invalid bearer token")


class BearerTokenMiddleware(BaseHTTPMiddleware):
    """Require a bearer token on non-loopback API calls when configured; with
    none configured, refuse API calls that arrived through the tunnel."""

    def __init__(self, app, get_token: Callable[[], str]) -> None:
        super().__init__(app)
        self._get_token = get_token

    async def dispatch(self, request: Request, call_next):
        token = (self._get_token() or "").strip()
        via_cloudflare = _via_cloudflare(request.headers)
        path = request.url.path
        exempt = path in _AUTH_EXEMPT_EXACT or any(
            path.startswith(prefix) for prefix in _AUTH_EXEMPT_PREFIXES
        )

        if is_cross_site_write(request):
            return JSONResponse(status_code=403, content={"detail": "cross-site write refused"})

        if not token:
            # No token keeps the gate open for this machine and the LAN, but a
            # tunnel request came from the public internet: with nothing to
            # check it against, it gets only the exempt app shell.
            if via_cloudflare and not exempt:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "tunnel access refused: no auth_token is configured on this server"},
                    headers={"WWW-Authenticate": 'Bearer realm="grocery"'},
                )
            if not via_cloudflare:
                request.state.auth_passed = True
            return await call_next(request)

        if is_pc_itself(request):
            request.state.auth_passed = True
            return await call_next(request)

        if exempt:
            return await call_next(request)

        presented = ""
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            presented = auth_header[7:].strip()

        # Compare bytes: compare_digest raises TypeError on non-ASCII str operands.
        if presented and hmac.compare_digest(presented.encode("utf-8"), token.encode("utf-8")):
            request.state.auth_passed = True
            return await call_next(request)

        # An EventSource cannot send the header: it opens its stream on a single-use ticket instead.
        ticket = request.query_params.get("ticket", "").strip()
        if (
            not presented
            and ticket
            and request.method == "GET"
            and TICKETS.redeem(ticket, path, client_address(request))
        ):
            request.state.auth_passed = True
            return await call_next(request)

        return JSONResponse(
            status_code=401,
            content={"detail": "missing or invalid bearer token"},
            headers={"WWW-Authenticate": 'Bearer realm="grocery"'},
        )
