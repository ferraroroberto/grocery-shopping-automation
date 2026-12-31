"""The read-only store-login check (issue #217): per-store classification."""

from types import SimpleNamespace

import pytest

from src.automation import check_logins
from src.automation.stores.browser import (
    BotChallengeError,
    NotLoggedInError,
    SessionExpiredError,
    StoreApiError,
)


def _handler(raises=None):
    def check_login(page):
        if raises is not None:
            raise raises
    return SimpleNamespace(check_login=check_login)


def test_logged_in():
    assert check_logins.check_store(_handler(), object()) == {"state": "logged_in", "detail": ""}


@pytest.mark.parametrize("err", [
    NotLoggedInError("carrefour", "header API returned 200 with an empty user.email"),
    SessionExpiredError("carrefour", "https://www.carrefour.es/access"),
])
def test_logged_out(err):
    result = check_logins.check_store(_handler(err), object())
    assert result == {"state": "logged_out", "detail": "the store reports no logged-in session"}


@pytest.mark.parametrize("err", [
    BotChallengeError("carrefour", "header API returned 403 with an HTML page"),
    StoreApiError("carrefour", "header API returned an unexpected 500"),
    TimeoutError("navigation timed out"),
])
def test_unknown_when_the_signal_cannot_be_read(err):
    result = check_logins.check_store(_handler(err), object())
    assert result["state"] == "unknown"
    assert str(err) not in result["detail"]
    assert result["detail"]


def test_store_without_a_check_is_not_applicable():
    result = check_logins.check_store(SimpleNamespace(), object())
    assert result["state"] == "not_applicable"
    assert result["detail"]


def _state(state):
    return {"state": state, "detail": ""}


def test_exit_code_passes_when_every_store_with_a_check_is_logged_in():
    results = {"a": _state("logged_in"), "b": _state("logged_in"), "m": _state("not_applicable")}
    assert check_logins.exit_code(results) == 0


@pytest.mark.parametrize("bad", ["logged_out", "unknown"])
def test_exit_code_fails_when_a_store_with_a_check_is_not_logged_in(bad):
    results = {"a": _state("logged_in"), "b": _state(bad), "m": _state("not_applicable")}
    assert check_logins.exit_code(results) == 1


def test_exit_code_never_passes_when_nothing_was_confirmed():
    assert check_logins.exit_code({"m": _state("not_applicable")}) == 1
    assert check_logins.exit_code({}) == 1


def test_all_stores_can_exit_0_over_the_real_registry(monkeypatch):
    """Every registered store with a check logged in → exit 0, whatever has no check."""
    from src.automation.run_automation import HANDLERS

    def fake_check_all(stores, headless=False):
        return {
            store: check_logins.check_store(
                _handler() if hasattr(HANDLERS[store], "check_login") else HANDLERS[store], object())
            for store in stores
        }

    monkeypatch.setattr(check_logins, "check_all", fake_check_all)
    assert check_logins.main(["--json"]) == 0
