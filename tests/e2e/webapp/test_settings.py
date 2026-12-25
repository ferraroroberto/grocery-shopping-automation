"""Settings: the gear, store logins and email watch, text size, copy link, export and the usage log."""

from __future__ import annotations

import pytest

import app.webapp.routers.system as system_router
from app.api import app
from src import password, remote_bind
from src.web.certs import BIND_STATE_ENV
from tests.e2e._helpers import (
    LOADED_JS,
    RECORD_COPY,
    goto_mode,
)
from tests.e2e._surface import surface

E2E_PASSWORD = "an-invented-passphrase"


@pytest.mark.e2e
def test_settings_gear_groups_logins_copy_link_and_export(page, browser, server, monkeypatch):
    """#200: Settings is never a tab -- the gear beside the theme toggle opens it
    as a full page from every tab, and its close button or Esc returns there. #261: Settings is inset groups,
    every row showing its value; Store logins and Email watch open sheets, and
    the login check reports per store in its sheet, never the error toast.
    Data structure opens the usage log's tables."""
    for tab in ("inventory", "shopping", "audit", "items"):
        page.click(f"[data-tab='{tab}']")
        page.locator(f"#pane-{tab} .home-settings").click()
        assert page.locator("#settingsPage:modal").count() == 1
        assert page.locator("#settingsPage .settings-page-title").inner_text() == "Settings"
        page.locator("#settingsPage .settings-page-close").click()
        assert page.locator("#settingsPage").is_hidden()
        assert page.locator(f"#pane-{tab}").is_visible()
        assert page.locator(f"nav.tabs [data-tab='{tab}']").get_attribute("aria-selected") == "true"
    page.locator("#pane-items .home-settings").click()
    page.keyboard.press("Escape")
    assert page.locator("#settingsPage").is_hidden()
    assert page.locator("#pane-items").is_visible()

    # #261: no closed cards of buttons -- inset groups, every row valued.
    goto_mode(page, "settings")
    settings = page.locator("#settingsPage")
    page.wait_for_function("!document.querySelector('#autoUpdateRow').hidden")
    assert settings.locator(".settings-group-label").all_inner_texts() == ["Display", "Stores", "Google", "Security", "Data", "Data structure", "Updates"]
    assert settings.locator("details, .settings-actions").count() == 0
    page.wait_for_function("document.querySelector('#email-watch-value').textContent.trim() !== ''")
    for row in settings.locator("button.settings-row:visible").all():
        assert row.locator(".settings-row-value, .google-connection-chip").inner_text().strip(), row.inner_text()
    assert page.locator("#store-logins-value").inner_text() == "Not checked"
    # The component's cards are borderless and unpadded: a row spans its card.
    spans = settings.locator(".settings-group").evaluate_all(
        "cards => cards.map((c) => [c.getBoundingClientRect().width, c.querySelector('.settings-row').getBoundingClientRect().width])")
    assert all(card == row for card, row in spans), spans
    surface(page, "settings.main")
    _check_remote_access_row(page, monkeypatch)
    _check_security_group(page, server)
    _check_google_connection_row(page)
    _check_auto_update_row(page)

    # Email watch: its sheet holds what the folded card did.
    goto_mode(page, "settings")
    page.click("#open-email-watch")
    email = page.locator("#email-watch-sheet")
    email.locator("#email-check-now, .panel-status.error").first.wait_for()
    assert email.locator("#order-wait option").count() >= 6
    surface(page, "settings.email-watch")
    page.keyboard.press("Escape")
    email.wait_for(state="hidden")

    # Store logins: an invented check (never a real Chrome) lands in the sheet,
    # one row per store; logged out is an attention chip, the toast neutral.
    monkeypatch.setattr(system_router.login_check_runner, "run", lambda: {
        "mercadona": {"state": "logged_in", "detail": ""},
        "carrefour": {"state": "logged_out", "detail": "invented"},
        "ametller": {"state": "not_applicable", "detail": "invented"},
    })
    page.click("#open-store-logins")
    logins = page.locator("#store-logins-sheet")
    logins.wait_for()
    surface(page, "settings.store-logins")
    logins.locator("#check-logins").click()
    logins.locator(".login-rows .action-row").nth(2).wait_for()
    assert logins.locator(".login-rows .status-chip[data-tone='attention']").inner_text() == "Logged out"
    assert logins.locator(".login-ok").count() == 1
    assert logins.locator(".login-rows .status-chip[data-tone='neutral']").inner_text() == "No check"
    surface(page, "settings.store-logins-checked")
    page.wait_for_function("document.querySelector('#toast')?.textContent === '1 store logged out'")
    assert "error" not in (page.locator("#toast").get_attribute("class") or "")
    page.keyboard.press("Escape")
    logins.wait_for(state="hidden")
    assert page.locator("#store-logins-value").inner_text() == "1 logged out"
    assert page.locator("#store-logins-value").get_attribute("data-tone") == "attention"
    _check_copy_link_falls_back_without_a_secure_context(page)
    _check_data_structure(page, server)
    assert page._js_errors == [], f"JS errors: {page._js_errors}"
    # Last: it turns the server's token on, which the open page does not carry.
    _check_export_csv_downloads_with_a_token_configured(browser, server, monkeypatch)


def _check_auto_update_row(page):
    """The Updates group: Update automatically is off until tapped, and the switch
    shows what the server kept (the run's data dir is a temp folder)."""
    row = page.locator("#autoUpdateRow")
    row.wait_for()
    switch = row.locator("[data-auto-update-toggle]")
    assert switch.get_attribute("aria-checked") == "false"
    surface(page, "settings.auto-update")
    switch.click()
    page.wait_for_function("document.querySelector('[data-auto-update-toggle]').getAttribute('aria-checked') === 'true'")
    switch.click()
    page.wait_for_function("document.querySelector('[data-auto-update-toggle]').getAttribute('aria-checked') === 'false'")


def _check_remote_access_row(page, monkeypatch):
    """Remote access reports the bind the launcher started the app with, and claims nothing when none did."""
    row = page.locator("#securityRemoteRow")
    assert row.is_hidden()
    for state, value, hint_part in (
        (remote_bind.STATE_NO_PASSWORD, "Needs a password", "Set a password"),
        (remote_bind.STATE_SELF_SIGNED, "On", "tap Proceed"),
        (remote_bind.STATE_OFF, "Off", "this PC only"),
    ):
        monkeypatch.setenv(BIND_STATE_ENV, state)
        goto_mode(page, "shopping")  # Settings asks again each time it opens
        goto_mode(page, "settings")
        row.locator("[data-remote-access-state]").wait_for()
        page.wait_for_function(f"document.querySelector('[data-remote-access-state]').textContent === {value!r}")
        assert row.locator("[data-remote-access-hint]").inner_text().count(hint_part) == 1
    monkeypatch.delenv(BIND_STATE_ENV)
    goto_mode(page, "shopping")
    goto_mode(page, "settings")
    page.wait_for_function("document.querySelector('#securityRemoteRow').hidden")


def _check_security_group(page, server):
    """The Security group: set a password in the sheet, then sign in with it.
    The run's hash file is a temp one (tests/conftest.py)."""
    row = page.locator("#securityPasswordRow")
    value = row.locator("[data-security-password-state]")
    page.wait_for_function("document.querySelector('[data-security-password-state]').textContent === 'Not set'")
    assert value.get_attribute("data-tone") == "attention"
    assert page.locator("#settingsPage [data-surface='shared.security'] #copy-link").count() == 1
    surface(page, "shared.security")

    row.click()
    sheet = page.locator(".security-password")
    sheet.wait_for()
    surface(page, "shared.set-password")
    sheet.locator(".security-password-new").fill(E2E_PASSWORD)
    sheet.locator(".security-password-confirm").fill(E2E_PASSWORD + "x")
    sheet.locator(".security-password-save").click()
    assert sheet.locator(".security-password-error").inner_text() == "The two passwords differ"
    sheet.locator(".security-password-confirm").fill(E2E_PASSWORD)
    sheet.locator(".security-password-save").click()
    sheet.locator(".security-password-done").wait_for()
    # A new password applies at once here, so no restart is ever offered; the app
    # booted with no access token, so this first save also creates it.
    assert sheet.locator(".security-password-restart").is_hidden()
    assert sheet.locator(".security-password-hint").inner_text() == (
        "Sign-ins use the new password from now on. Sign-in from other devices is set up too."
    )
    sheet.locator(".security-password-done").click()
    sheet.wait_for(state="hidden")
    assert value.inner_text() == "Set"

    _check_new_password_signs_in(page.context.browser, server)


def _check_new_password_signs_in(browser, server):
    """A tunnel visitor (the cf-ray header, no stored token) meets the sign-in
    sheet and gets in with the password just set."""
    cfg = app.state.webapp_config
    token = cfg.auth_token
    cfg.auth_token = "e2e-token"
    pg = browser.new_page(viewport={"width": 390, "height": 844}, extra_http_headers={"cf-ray": "e2e-LHR"})
    try:
        pg.goto(server.url)
        sign_in = pg.locator("dialog.sign-in")
        sign_in.wait_for()
        sign_in.locator(".sign-in-input").fill(E2E_PASSWORD)
        sign_in.locator(".sign-in-submit").click()
        sign_in.wait_for(state="hidden")
        pg.wait_for_function(LOADED_JS)
        assert pg.evaluate("localStorage.getItem('grocery.authToken')") == "e2e-token"
    finally:
        pg.close()
        cfg.auth_token = token
        password.password_file().unlink()


def _check_google_connection_row(page):
    """The Google group, with no token on this machine (tests/conftest.py): one
    Missing row per mailbox, whose sheet gives the consent command."""
    rows = page.locator("#googleConnection .google-connection-row[data-state='missing']")
    row = rows.first
    row.wait_for()
    assert rows.locator(".settings-row-label").all_inner_texts() == ["Gmail", "Gmail (orders)"]
    assert row.locator(".settings-row-label").inner_text() == "Gmail"
    assert row.locator(".google-connection-chip").inner_text() == "Missing"
    surface(page, "settings.google")
    row.click()
    sheet = page.locator(".google-connection-sheet")
    sheet.wait_for()
    assert "src.google_oauth" in sheet.locator(".google-connection-command").inner_text()
    surface(page, "settings.google-detail")
    sheet.locator(".google-connection-done").click()
    sheet.wait_for(state="hidden")


def _check_copy_link_falls_back_without_a_secure_context(page):
    """The documented plain-HTTP LAN access (docs/running/running-and-access.md)
    has no secure context, so `navigator.clipboard` is undefined there and
    "Copy link" used to throw unhandled with nothing on screen, instead of
    falling back to a selected textarea + `execCommand('copy')` the way
    Prices' "Copy steps" already does."""
    goto_mode(page, "settings")
    page.evaluate("() => Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true })")
    page.click("#copy-link")
    page.wait_for_function("document.querySelector('#toast')?.textContent === 'Link copied'")
    assert "error" not in (page.locator("#toast").get_attribute("class") or "")


def _check_data_structure(page, server):
    """Settings > Data structure: the usage log's row, its sheet's list and
    diagram, and Copy Mermaid over plain HTTP while the modal sheet is open. The
    viewer's own behaviour is proven in project-scaffolding; this proves the
    app's wiring leaves it whole."""
    batch = {"session_id": "6f9619ff-8b86-4011-b42d-00c04fc964ff", "device_class": "desktop",
             "os_class": "windows", "events": [{"kind": "session_start"}]}
    assert page.request.post(f"{server.url}/api/usage/events", data=batch).ok
    goto_mode(page, "shopping")
    goto_mode(page, "settings")
    row = page.locator("#dataStructure .data-structure-row[data-state='ok']")
    row.wait_for()
    assert row.locator(".settings-row-label").inner_text() == "Usage log"
    assert row.locator(".settings-row-value").inner_text() == "1 table"
    surface(page, "settings.data-structure")

    row.click()
    sheet = page.locator(".data-structure-sheet")
    sheet.locator(".schema-row", has_text="events").wait_for()
    page.evaluate(RECORD_COPY)
    sheet.locator(".schema-copy").click()
    page.wait_for_function("window.__copied !== null")
    assert page.evaluate("window.__copied").startswith("erDiagram")
    sheet.locator("[data-view='diagram']").click()
    assert sheet.locator(".schema-box[data-table='events']").count() == 1
    surface(page, "settings.data-structure-sheet")

    desktop = page.viewport_size
    page.set_viewport_size({"width": 390, "height": 844})
    for part in (".data-structure-sheet", ".data-structure-sheet .detail-card", ".data-structure-sheet .schema-done"):
        box = page.locator(part).bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390, (part, box)
        assert box["y"] >= 0 and box["y"] + box["height"] <= 844, (part, box)
    assert page.evaluate("(b => b.scrollWidth <= b.clientWidth)(document.querySelector('.schema-body'))")
    page.set_viewport_size(desktop)
    sheet.locator(".schema-done").click()
    sheet.wait_for(state="hidden")


def _check_export_csv_downloads_with_a_token_configured(browser, server, monkeypatch):
    """Export CSV was a bare navigation carrying no bearer token, so off the
    PC (the cf-ray header makes the loopback test server look like tunnel
    traffic) it landed on a 401 JSON page. It must fetch with the stored token
    and save the file."""
    cfg = app.state.webapp_config
    monkeypatch.setattr(cfg, "auth_token", "e2e-token")
    pg = browser.new_page(viewport={"width": 1100, "height": 950}, extra_http_headers={"cf-ray": "e2e-LHR"})
    pg.add_init_script("localStorage.setItem('grocery.authToken', 'e2e-token')")
    try:
        pg.goto(server.url)
        pg.wait_for_function(LOADED_JS)
        goto_mode(pg, "settings")
        with pg.expect_download() as download:
            pg.click("#export-csv")
        assert download.value.suggested_filename == "inventory.csv"
        with open(download.value.path(), encoding="utf-8") as saved:
            assert saved.readline().strip()
    finally:
        pg.close()


# Computed font-size (px) of every visible text-bearing element in the visible
# pane, in DOM order -- identical DOM at every size, so the lists line up.
_TEXT_PROBE = """() => {
  const pane = [...document.querySelectorAll('main.app > .pane')].find((p) => !p.hidden);
  const out = [];
  for (const node of pane.querySelectorAll('*')) {
    if (!node.getClientRects().length) continue;
    const own = [...node.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own) continue;
    out.push([node.tagName.toLowerCase() + '.' + node.className, parseFloat(getComputedStyle(node).fontSize)]);
  }
  return out;
}"""

_ALL_MODES = ["dashboard", "shopping", "audit", "audio", "list", "stores", "settings"]


def _sample_view_at(page, mode, size):
    """The view's text sizes with <html data-textsize> stamped to `size` -- the
    exact attribute the control sets -- so both samples come from one visit and
    the same DOM (a second visit could differ in zone / open state)."""
    goto_mode(page, mode)
    page.wait_for_timeout(250)
    page.evaluate("s => { document.documentElement.dataset.textsize = s; }", size)
    return page.evaluate(_TEXT_PROBE)


def _watch_usage_requests(page, server):
    sent: list[str] = []
    page.on("request", lambda r: sent.append(r.post_data or "") if "/api/usage/events" in r.url else None)
    off_origin: list[str] = []
    page.on("request", lambda r: off_origin.append(r.url) if "usage" in r.url and not r.url.startswith(server.url) else None)
    return sent, off_origin


def _check_usage_events_stay_on_origin(page, server, sent, off_origin):
    """The vendored usage log posts view and tap events, constant ids
    only, to this app's own origin -- and nothing else leaves the page. Driven
    through the real UI (every tab and segment, Settings, a tracked control), flushed
    the way a page hide flushes, and read back through the summary route."""
    page.evaluate("""() => {
      Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    for _ in range(50):
        summary = page.request.get(f"{server.url}/api/usage/summary?days=1").json()
        if "settings" in summary["views"] and "settings.text-default" in summary["controls"]:
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError(f"events never arrived: {summary}")

    assert {"shopping", "items", "items:prices", "settings"} <= set(summary["views"]), summary["views"]
    assert summary["controls"]["settings.text-default"] >= 1
    assert off_origin == [], f"usage events left the app's origin: {off_origin}"
    payload = " ".join(sent)
    assert "Authorization" not in payload and "burguer" not in payload.lower(), "only ids, classes and a session id are posted"


@pytest.mark.e2e
def test_text_size_scales_every_view_and_usage_is_logged(page, server):
    """The vendored Small / Default / Large control in
    Settings scales the text of every view. Proven with a computed-style probe:
    the root font-size steps 15 / 16 / 18px and, per view, every text element
    drawn in rem grows by the Large step (geometry stays px by design), and the
    choice survives a reload. Visiting every view that way also feeds the vendored usage
    log, which must post only constant ids to this app's own origin and nothing else."""
    sent, off_origin = _watch_usage_requests(page, server)
    root_px = lambda: page.evaluate("parseFloat(getComputedStyle(document.documentElement).fontSize)")  # noqa: E731
    assert page.evaluate("document.documentElement.dataset.textsize") == "default"
    assert root_px() == 16
    goto_mode(page, "settings")
    control = page.locator("#settingsPage #textSizeControl")
    assert control.locator("[data-textsize]").count() == 3
    assert control.locator("[data-textsize='default']").get_attribute("aria-pressed") == "true"
    control.locator("[data-textsize='small']").click()
    assert root_px() == 15
    control.locator("[data-textsize='large']").click()
    assert root_px() == 18
    assert control.locator("[data-textsize='large']").get_attribute("aria-pressed") == "true"
    assert page.evaluate("localStorage.getItem('grocery.textsize')") == "large"

    for mode in _ALL_MODES:
        large = _sample_view_at(page, mode, "large")
        default = _sample_view_at(page, mode, "default")
        page.evaluate("document.documentElement.dataset.textsize = 'large'")
        before, after = default, large
        assert before, f"{mode}: nothing to measure"
        assert [name for name, _ in before] == [name for name, _ in after], f"{mode}: DOM differs between sizes"
        grown = [name for (name, a), (_, b) in zip(before, after) if b > a]
        shrunk = [name for (name, a), (_, b) in zip(before, after) if b < a]
        fixed = sorted({name for (name, a), (_, b) in zip(before, after) if b == a})
        assert not shrunk, f"{mode}: text shrank at Large: {shrunk}"
        assert len(grown) / len(before) >= 0.9, f"{mode}: only {len(grown)}/{len(before)} elements grew; fixed: {fixed}"

    page.reload()
    page.wait_for_selector("[data-tab='audit']")
    assert page.evaluate("document.documentElement.dataset.textsize") == "large"
    assert root_px() == 18
    # restore, so a later test sharing this origin starts at Default
    goto_mode(page, "settings")
    page.locator("#settingsPage [data-textsize='default']").click()
    assert root_px() == 16
    _check_usage_events_stay_on_origin(page, server, sent, off_origin)
    assert page._js_errors == [], f"JS errors: {page._js_errors}"
