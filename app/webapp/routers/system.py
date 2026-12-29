"""App shell + local-machine actions: the PWA document, build identity,
install manifest, auth handshake, health, access URLs, and desktop actions
(open the spreadsheet, bootstrap a fresh store login session, check the
store logins)."""

import hashlib
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app import login_check_runner
from app.api_common import REPO_ROOT, STATIC_DIR, inventory_error
from app.middleware import client_address, is_pc_itself, require_authenticated
from app.static_files import BUILD_INFO
from src import password
from src.automation.bootstrap_session import launch_bootstrap_chrome
from src.health_routes import health_router
from src.login_lockout import LoginLockout, retry_after_header
from src.safe_files.safe_body import limited_json
from src.store.data import CONFIG
from src.store.data import open_spreadsheet as open_spreadsheet_file
from src.web.net import local_ip
from src.web.stream_tickets import TICKETS, TicketStoreFull, is_stream_path
from src.webapp_config import WebappConfig, append_auth_token

#: A password or a stream path; anything longer is no request of this page.
MAX_JSON_BYTES = 16 * 1024

router = APIRouter()
# The fleet's standard liveness and build identity routes (vendored).
# term-app-exempt: this app's fixed identifier
router.include_router(health_router(service="grocery-shopping-automation", identity=BUILD_INFO.as_dict()))


def _entry_etag(html: str) -> str:
    """Weak validator for the stamped entry document.

    The stamped HTML names only the directly-referenced assets, so a changed
    nested module leaves it byte-identical; the commit and the fleet asset hash
    are folded in so a stale copy is never answered 304. Weak because the wire
    bytes vary with ``Content-Encoding``.
    """
    digest = hashlib.sha256()
    for part in (html, BUILD_INFO.git_sha, BUILD_INFO.fleet_hash):
        digest.update(part.encode("utf-8"))
        digest.update(b"|")
    return f'W/"{digest.hexdigest()[:32]}"'


def _matches_etag(if_none_match: str, etag: str) -> bool:
    """Whether an ``If-None-Match`` header names ``etag`` (weak compare, ``*`` matches)."""
    wanted = etag.removeprefix("W/")
    for candidate in if_none_match.split(","):
        candidate = candidate.strip()
        if candidate == "*" or candidate.removeprefix("W/") == wanted:
            return True
    return False


@router.get("/", include_in_schema=False)
def index(request: Request) -> Response:
    """Serve the PWA shell.

    Stamp the directly-referenced asset URLs with their content hash and
    force the entry document to revalidate (``no-cache``), so an app restart
    after an edit is always picked up — no stale iOS PWA cache. A phone that
    already holds this build gets a body-less 304.
    """
    html = BUILD_INFO.stamp_html((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
    headers = {"Cache-Control": "no-cache, must-revalidate", "ETag": _entry_etag(html)}
    if _matches_etag(request.headers.get("if-none-match", ""), headers["ETag"]):
        return Response(status_code=304, headers=headers)
    return HTMLResponse(html, headers=headers)


@router.get("/manifest.json", include_in_schema=False)
def manifest() -> JSONResponse:
    """Return install metadata for the generated fleet-standard icon family."""
    return JSONResponse(
        {
            "name": CONFIG["app"]["title"],
            "short_name": "Grocery",
            "description": CONFIG["app"]["description"],
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#ffffff",
            "theme_color": "#ffffff",
            "icons": [
                {
                    "src": "/static/icons/icon-192.png",
                    "sizes": "192x192",
                    "type": "image/png",
                    "purpose": "any",
                },
                {
                    "src": "/static/icons/icon-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "any",
                },
                {
                    "src": "/static/icons/icon-512-maskable.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "maskable",
                },
            ],
        }
    )


@router.post("/api/login")
async def login(request: Request) -> dict[str, str]:
    """Swap the configured password for the bearer token."""
    cfg: WebappConfig = request.app.state.webapp_config
    lockout: Optional[LoginLockout] = getattr(request.app.state, "login_lockout", None)
    if lockout is None:
        # Refuse rather than sign in with no limit on guessing.
        raise HTTPException(status_code=503, detail="sign-in lock-out not configured")
    client = client_address(request)
    exempt = is_pc_itself(request)
    wait = 0.0 if exempt else lockout.retry_after(client)
    if wait > 0:
        raise HTTPException(status_code=429, detail="too many attempts", headers=retry_after_header(wait))
    if not password.is_configured(legacy=cfg.auth_password):
        raise HTTPException(status_code=503, detail="password auth not configured")
    if not cfg.auth_token:
        raise HTTPException(status_code=503, detail="bearer token not configured")

    try:
        body = await limited_json(request, MAX_JSON_BYTES)
    except ValueError:
        body = {}
    presented = str(body.get("password") or "")
    if not password.check_password(presented, legacy=cfg.auth_password):
        if not exempt:
            lockout.record_failure(client)
        raise HTTPException(status_code=401, detail="bad password")
    lockout.reset(client)
    return {"token": cfg.auth_token}


@router.post("/api/stream-ticket", dependencies=[Depends(require_authenticated)])
async def stream_ticket(request: Request) -> dict[str, str]:
    """Mint a single-use ticket that opens one event stream, for a page that cannot send a header."""
    try:
        body = await limited_json(request, MAX_JSON_BYTES)
    except ValueError:
        body = {}
    path = str(body.get("path") or "") if isinstance(body, dict) else ""
    if not is_stream_path(path):
        raise HTTPException(status_code=422, detail="not an event stream")
    try:
        return {"ticket": TICKETS.mint(path, client_address(request))}
    except TicketStoreFull:
        raise HTTPException(status_code=503, detail="too many stream tickets outstanding") from None


@router.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/access")
def access_urls(request: Request) -> dict[str, Any]:
    cfg: WebappConfig = request.app.state.webapp_config
    # The page's own scheme: the app serves TLS or not as its bind decided at start.
    scheme = request.url.scheme
    local = f"{scheme}://127.0.0.1:{cfg.port}"
    lan = f"{scheme}://{local_ip()}:{cfg.port}"
    cloudflare_url = ""
    tunnel_file = REPO_ROOT / "webapp" / "last_tunnel_url.txt"
    if tunnel_file.exists():
        cloudflare_url = tunnel_file.read_text(encoding="utf-8").strip()
    token = cfg.auth_token

    return {
        "local": append_auth_token(local, token),
        "lan": append_auth_token(lan, token),
        "cloudflare": cloudflare_url,
        "auth_enabled": bool(token),
    }


@router.post("/api/actions/open-spreadsheet")
def open_spreadsheet_route() -> dict[str, str]:
    try:
        open_spreadsheet_file()
    except FileNotFoundError as exc:
        raise inventory_error(404, str(exc)) from exc
    return {"status": "opened"}


@router.post("/api/actions/bootstrap-session")
def bootstrap_session() -> dict[str, str]:
    """Launch the plain Chrome window used to (re)log into each store.

    Non-blocking — returns as soon as the process is spawned. The frontend
    tells the user to log in and close the window; there's no terminal here
    to run the CLI script's interactive confirmation pause.
    """
    try:
        launch_bootstrap_chrome()
    except FileNotFoundError as exc:
        raise inventory_error(404, str(exc)) from exc
    return {"status": "opened"}


@router.post("/api/actions/check-logins")
def check_logins() -> dict[str, Any]:
    """Run the read-only store-login check — never touches a cart.

    Blocking (sync handler, so FastAPI runs it in its threadpool): returns once
    the child has checked every store, up to the runner's timeout.
    """
    try:
        return {"stores": login_check_runner.run()}
    except login_check_runner.LoginCheckError as exc:
        raise inventory_error(502, str(exc)) from exc
