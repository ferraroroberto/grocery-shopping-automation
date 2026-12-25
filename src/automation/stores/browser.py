"""Playwright browser factory for grocery-store cart automation.

Drives **real Chrome** (``channel="chrome"``) with a single **dedicated,
shared** persistent profile under ``automation/chrome_user_data/`` — created by
``bootstrap_session.py``. The user's normal Chrome profile is never opened,
read, or written.

Why real Chrome + a persistent profile (instead of cookie-export JSON):
Mercadona and Ametller both fingerprint Playwright's bundled Chromium and can
challenge or block the session. Real Chrome with a stable on-disk profile
presents a normal browser environment, and the human-driven bootstrap login
persists across runs without re-prompting.
"""

from __future__ import annotations

import logging
import random
import time
from pathlib import Path
from typing import Callable, Optional

from playwright.sync_api import (
    BrowserContext,
    Page,
    Playwright,
    sync_playwright,
)
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

logger = logging.getLogger(__name__)

# Single shared profile for every store. It stays at the repo root's
# gitignored automation/chrome_user_data/, where the logged-in store sessions
# live, rather than following this package's folder.
USER_DATA_DIR = Path(__file__).resolve().parents[3] / "automation" / "chrome_user_data"

# Chrome launch config — disable the flag that automation-aware sites sniff.
_LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-features=Translate",
    "--no-default-browser-check",
    "--no-first-run",
]
_VIEWPORT = {"width": 1280, "height": 900}

# Playwright adds `--enable-automation` by default — that switch is what makes
# Chrome show the "automated test software is controlling Chrome" infobar and
# is a trivial bot tell. Dropping it makes the window present as a normal
# browser; `--disable-blink-features=AutomationControlled` above already clears
# the `navigator.webdriver` flag.
_IGNORE_DEFAULT_ARGS = ["--enable-automation", "--enable-blink-features=IdleDetection"]

# URL substrings that mark a "logged out / please sign in" redirect, per store.
# Checked case-insensitively against the URL after navigation settles.
_LOGIN_URL_MARKERS: dict[str, tuple[str, ...]] = {
    "mercadona": ("/login", "/signin", "/sign-in"),
    "ametller": ("/login", "/iniciar-sesion", "/account/login"),
    # /access is the "Identifícate" page (verified 2026-09-28).
    "carrefour": ("/access", "/login"),
}


class ProfileNotInitializedError(RuntimeError):
    """Raised when the shared Chrome profile has not been bootstrapped yet."""


class ProfileBusyError(RuntimeError):
    """Raised when the shared Chrome profile stayed held by another job
    through the whole wait-with-backoff schedule."""


_RELOGIN_HINT = (
    "Log in again via Settings → 'Log in to stores' "
    "(or `python -m src.automation.bootstrap_session`)."
)


class StoreAccessError(RuntimeError):
    """A store's saved session could not be used. Each subclass names one cause,
    so the run log never reports one failure as another."""

    def __init__(self, store: str, message: str) -> None:
        super().__init__(message)
        self.store = store


class SessionExpiredError(StoreAccessError):
    """Raised when a store redirects a navigation to its login page."""

    def __init__(self, store: str, url: str = "") -> None:
        where = f" ({url})" if url else ""
        super().__init__(
            store,
            f"'{store}' redirected to a login page{where} — the saved Chrome "
            f"profile session has expired. {_RELOGIN_HINT}",
        )


class NotLoggedInError(StoreAccessError):
    """Raised when the store's own session signal reports no logged-in account."""

    def __init__(self, store: str, detail: str) -> None:
        super().__init__(store, f"'{store}' reports no logged-in account ({detail}). {_RELOGIN_HINT}")


class NavigationTimeoutError(StoreAccessError):
    """Raised when a page navigation outlasts its timeout — the site is slow or
    throttling the tab, which is neither a login problem nor a broken product."""

    def __init__(self, store: str, url: str, elapsed_s: float) -> None:
        super().__init__(store, f"'{store}' did not load {url} within {elapsed_s:.0f}s")
        self.url = url
        self.elapsed_s = elapsed_s


class BotChallengeError(StoreAccessError):
    """Raised when a store answers with a Cloudflare/bot challenge, not its data."""

    def __init__(self, store: str, detail: str) -> None:
        super().__init__(
            store,
            f"'{store}' answered with a Cloudflare/bot challenge ({detail}) — not a "
            f"login problem. Open the store via Settings → 'Log in to stores', pass "
            f"the check, then retry.",
        )


class StoreApiError(StoreAccessError):
    """Raised when a store API answers with a status or shape the code does not expect."""

    def __init__(self, store: str, detail: str) -> None:
        super().__init__(
            store, f"'{store}' {detail} — the store's endpoint may have changed.",
        )


def _profile_initialized(user_data_dir: Path) -> bool:
    """A persistent profile is ready once Chrome has written its Default subdir."""
    return user_data_dir.exists() and (user_data_dir / "Default").exists()


def _open_context(
    playwright: Playwright, *, headless: bool, user_data_dir: Path = USER_DATA_DIR
) -> tuple[BrowserContext, Page]:
    """Launch the persistent Chrome context and return its context + first page.

    Shared by :func:`launch_context`, the bootstrap script and
    :mod:`src.benchmark.browser_fetch` (which passes its own per-store
    ``user_data_dir`` so it never touches the shared store-login profile). Does
    **not** check whether the profile is initialized — the bootstrap
    deliberately runs against an empty profile directory.
    """
    context = playwright.chromium.launch_persistent_context(
        user_data_dir=str(user_data_dir),
        channel="chrome",
        headless=headless,
        args=_LAUNCH_ARGS,
        ignore_default_args=_IGNORE_DEFAULT_ARGS,
        # Playwright defaults chromium_sandbox to False, which injects
        # `--no-sandbox` and makes Chrome show a "this flag is not supported,
        # it affects stability and security" infobar — a bot tell. Enable the
        # sandbox so the window presents as a normal, sandboxed Chrome session.
        chromium_sandbox=True,
        viewport=_VIEWPORT,
    )
    context.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
    )
    # launch_persistent_context already opens one default page.
    page = context.pages[0] if context.pages else context.new_page()
    return context, page


def human_delay(min_s: float = 0.5, max_s: float = 2.0) -> None:
    """Sleep a random duration to space out actions like a human would.

    Store handlers call this between navigations and clicks.
    """
    time.sleep(random.uniform(min_s, max_s))


# Wait-with-backoff schedule (seconds) when the shared profile is busy — a live
# sibling job (cart automation ↔ product search) holds it. The fleet rule is
# *wait, never kill the holder*: 60→120→240→480s, a >15-min holder treated as
# genuinely hung (fleet-config docs/standards/recurring-gotchas.md, "Shared Chrome
# profiles: serialize access, never kill a live holder").
_PROFILE_WAIT_BACKOFF_S = (60, 120, 240, 480)

# Chrome's own message when launch_persistent_context's target profile is
# already open under a live process — the fleet rule's documented signature
# (recurring-gotchas.md, same section).
_PROFILE_LOCK_SIGNATURE = "Opening in existing browser session"


def _is_profile_lock_error(err: Exception) -> bool:
    """True when ``err`` is Chrome's own "profile already open" signature.

    Anything else — a missing Chrome, a bad profile directory, a Playwright
    driver error — is a different failure that waiting cannot fix, so it must
    not be retried as if the profile were merely busy.
    """
    return _PROFILE_LOCK_SIGNATURE in str(err)


def launch_context(
    *,
    headless: bool = False,
    wait_for_profile: bool = False,
    on_wait: Optional[Callable[[int, int, int], None]] = None,
) -> tuple[Playwright, BrowserContext, Page]:
    """Launch real Chrome on the shared persistent profile.

    Args:
        headless: Run without a visible window. Defaults to ``False`` — the
            store sites are best driven headed.
        wait_for_profile: When True, a launch that fails with Chrome's own
            "already open" signature (:func:`_is_profile_lock_error` — the
            shared profile is held by a live sibling job: cart automation ↔
            product search) is retried with exponential backoff
            (:data:`_PROFILE_WAIT_BACKOFF_S`) rather than raising immediately —
            the fleet "serialize access, never kill a live holder" rule. Any
            other launch failure raises immediately regardless of this flag.
            Off by default; the cart run, product search and login check opt
            in.
        on_wait: Optional ``(delay_s, attempt, total)`` callback fired before
            each backoff sleep, so a caller can tell the user it is waiting on
            the profile rather than searching.

    Returns:
        ``(playwright, context, page)``. The caller owns cleanup: call
        ``context.close()`` then ``playwright.stop()`` (or use a try/finally).

    Raises:
        ProfileNotInitializedError: the profile has not been bootstrapped.
        ProfileBusyError: ``wait_for_profile`` was set and every backoff retry
            still failed to open the profile.
    """
    if not _profile_initialized(USER_DATA_DIR):
        raise ProfileNotInitializedError(
            f"Chrome profile at {USER_DATA_DIR} is empty or missing. "
            f"Run `python -m src.automation.bootstrap_session` first."
        )

    schedule = _PROFILE_WAIT_BACKOFF_S if wait_for_profile else ()
    attempt = 0
    while True:
        playwright = sync_playwright().start()
        try:
            # Pass the dir explicitly: the default is bound at definition time,
            # so the dir checked and logged here must be the one Chrome opens.
            context, page = _open_context(playwright, headless=headless, user_data_dir=USER_DATA_DIR)
        except Exception as err:  # noqa: BLE001 — distinguished below by signature
            playwright.stop()
            if not _is_profile_lock_error(err):
                # Not a busy-profile signature — surface it as itself (a
                # missing Chrome, a bad profile, a driver error) instead of
                # burning the whole wait schedule on something waiting can't
                # fix, and instead of relabelling it as ProfileBusyError.
                raise
            if attempt >= len(schedule):
                if not schedule:
                    raise
                raise ProfileBusyError(
                    f"The shared Chrome profile is still held by another job after waiting "
                    f"{sum(schedule)}s (last launch error: {type(err).__name__}: {err}). "
                    f"Let that job finish, then run this again."
                ) from err
            delay = schedule[attempt]
            attempt += 1
            logger.warning(
                "⚠️ Chrome profile busy (%s) — waiting %ds before retry %d/%d "
                "(a live sibling job holds it; never killed)",
                type(err).__name__, delay, attempt, len(schedule),
            )
            if on_wait is not None:
                on_wait(delay, attempt, len(schedule))
            time.sleep(delay)
            continue
        logger.info(
            "🌐 Chrome context started (channel=chrome, headless=%s, profile=%s)",
            headless,
            USER_DATA_DIR,
        )
        return playwright, context, page


def goto_with_login_check(
    page: Page, store: str, url: str, *, timeout_ms: int = 30000
) -> None:
    """Navigate ``page`` to ``url``, raising on a login redirect.

    Args:
        page: The page to navigate.
        store: Store key — selects which login-URL markers to check against.
        url: Destination URL.
        timeout_ms: Navigation timeout in milliseconds.

    Raises:
        SessionExpiredError: the store bounced the request to a sign-in page.
        NavigationTimeoutError: the page did not load within ``timeout_ms``.
    """
    logger.debug("➡️ [%s] navigating to %s", store, url)
    started = time.monotonic()
    try:
        # security-exempt: a store page from the owner's own inventory or the store's own search
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
    except PlaywrightTimeoutError as err:
        raise NavigationTimeoutError(store, url, time.monotonic() - started) from err
    current = (page.url or "").lower()
    markers = _LOGIN_URL_MARKERS.get(store.lower(), ())
    if any(marker in current for marker in markers):
        logger.warning("⚠️ [%s] navigation to %s landed on a login page: %s", store, url, page.url)
        raise SessionExpiredError(store, page.url)
