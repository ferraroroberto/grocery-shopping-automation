"""Shared pytest fixtures for the grocery PWA test suite.

Every fixture points the data layer at a throwaway copy of the committed Excel
fixture and redirects the audio-audit logs and the cart-run records to a temp
dir, so tests never read or write the real grocery spreadsheet, the real
`purchase_logs/`, or litter `audio_audit_logs/`.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# The usage log (#276) resolves its SQLite path when app.api is imported, so the
# redirect must come first: a test run (the e2e's page loads included) never
# writes the owner's real usage.sqlite3. Idempotent, because tests also import
# this file as `tests.conftest` (a second import must keep the first one's dir,
# the one the already-imported router holds).
_USAGE_DIR_ENV = "GROCERY_SHOPPING_AUTOMATION_DATA_DIR"
if not Path(os.environ.get(_USAGE_DIR_ENV, "")).name.startswith("grocery-usage-"):
    os.environ[_USAGE_DIR_ENV] = tempfile.mkdtemp(prefix="grocery-usage-")

# The login password hash (src/password.py) is read on every login, so a run
# must never see the live config/app_password.json: point it at a file that
# does not exist. Assigned, not defaulted, so no outer value reaches the live
# file; servers the suite spawns inherit it.
os.environ["APP_PASSWORD_FILE"] = str(Path(tempfile.mkdtemp(prefix="grocery-password-")) / "app_password.json")

import src.self_restart as self_restart  # noqa: E402

# The router's startup handler runs on every app start, a TestClient's included, and
# would fetch (and with the setting on, pull) the checkout the suite runs from. The
# handler is bound when app.api is imported, so the patch comes first. The test that
# proves the handler runs swaps in its own recorder.
self_restart.StartupCheck.start = lambda self: None  # type: ignore[method-assign]

import src.data as data  # noqa: E402
import src.gmail_config as gmail_config  # noqa: E402
from app.api import app  # noqa: E402
from src.inventory_extract import ExtractionResult
from tests.e2e._surface import pytest_collection_modifyitems  # noqa: E402,F401

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "list_test_fixture.xlsx"
# A folder no token is ever written to.
_NO_GOOGLE_TOKENS = Path(tempfile.mkdtemp(prefix="grocery-google-"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Keep each phase's report on the item so a fixture can tell, at teardown, that its test failed."""
    report = (yield).get_result()
    setattr(item, f"rep_{report.when}", report)


@pytest.fixture(autouse=True)
def no_live_google_token(monkeypatch):
    """No test reads a real Google token: opening Settings would then call Google."""
    monkeypatch.setattr(gmail_config, "load_dotenv", lambda **_: False)
    monkeypatch.delenv("GMAIL_TOKEN_PATH", raising=False)
    monkeypatch.setattr(gmail_config, "APP_TOKEN_PATH", _NO_GOOGLE_TOKENS / "gmail_token.json")
    monkeypatch.setattr(gmail_config, "LEGACY_TOKEN_PATH", _NO_GOOGLE_TOKENS / "token.json")


@pytest.fixture(autouse=True)
def no_cart_run_notifications(monkeypatch):
    """The cart run never messages anyone from a test — its notifier is always off."""
    monkeypatch.setattr("src.automation.run_automation.build_notify_notifier", lambda: None, raising=False)


@pytest.fixture()
def temp_env(tmp_path: Path):
    """Redirect the data layer, audit logs and cart-run records at a throwaway temp dir."""
    xlsx = tmp_path / "inv.xlsx"
    shutil.copyfile(FIXTURE, xlsx)
    orig_xlsx = data.CONFIG["data"]["xlsx_file"]
    orig_logs = data.CONFIG["audio_audit"]["logs_dir"]
    orig_purchase = data.CONFIG["automation"].get("purchase_logs_dir")
    data.CONFIG["data"]["xlsx_file"] = str(xlsx)
    data.CONFIG["audio_audit"]["logs_dir"] = str(tmp_path / "logs")
    data.CONFIG["automation"]["purchase_logs_dir"] = str(tmp_path / "purchase_logs")
    try:
        yield tmp_path
    finally:
        data.CONFIG["data"]["xlsx_file"] = orig_xlsx
        data.CONFIG["audio_audit"]["logs_dir"] = orig_logs
        if orig_purchase is None:
            data.CONFIG["automation"].pop("purchase_logs_dir", None)
        else:
            data.CONFIG["automation"]["purchase_logs_dir"] = orig_purchase


@pytest.fixture()
def client(temp_env):
    """A TestClient with auth disabled, pointed at the fixture data."""
    cfg = app.state.webapp_config
    orig_token, orig_pw = cfg.auth_token, cfg.auth_password
    cfg.auth_token = ""
    cfg.auth_password = ""
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        cfg.auth_token = orig_token
        cfg.auth_password = orig_pw


def stub_extract_result() -> ExtractionResult:
    """A deterministic match result used to stub out the LLM hub in tests."""
    return ExtractionResult(
        items=[{"idx": 0, "count": 2, "zone": "nevera", "evidence": "dos yogures"}],
        zones_mentioned=["nevera"],
        # Full post-#132 mention shape — a stub that omits the resolved-row
        # fields would hide exactly the plumbing bug that issue was about.
        unmatched_mentions=[{
            "phrase": "algo raro", "idx": None, "approx_count": None,
            "note": "ambiguous", "comida": "", "resolved_by": "", "match_score": None,
        }],
        raw_text="{}",
    )
