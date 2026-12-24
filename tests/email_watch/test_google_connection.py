"""This app's wiring of the vendored ``google_oauth`` component, with fakes only.

Which token is read before and after the consent, that the email check still
reads mail over the old one, and what Settings' Google group is told. No test
touches a real token, loads a Google library or opens a connection.
"""

from __future__ import annotations

import base64
import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

import app.webapp.routers.google as google_router
import src.settings.gmail_config as gmail_config
from src.automation.orders import email_check
from src.google_connection_routes import connection_payload
from src.google_oauth import GMAIL_READONLY, build_gmail_client
from src.settings.gmail_config import MonitoredSender

# Read at import, before the suite's isolation points it at a temp folder.
_DEFAULT_APP_TOKEN = gmail_config.APP_TOKEN_PATH
_DEFAULT_ORDERS_TOKEN = gmail_config.ORDERS_TOKEN_PATH


def _write_token(path: Path) -> Path:
    """A token file with nothing secret in it: the fake loader reads only the scopes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scopes": [GMAIL_READONLY]}), encoding="utf-8")
    return path


@pytest.fixture()
def tokens(tmp_path, monkeypatch):
    """The token paths in a temp folder, no file written yet."""
    paths = SimpleNamespace(app=tmp_path / "google" / "gmail_token.json", old=tmp_path / "gmail" / "token.json",
                            orders=tmp_path / "google" / "orders_gmail_token.json")
    monkeypatch.setattr(gmail_config, "APP_TOKEN_PATH", paths.app)
    monkeypatch.setattr(gmail_config, "LEGACY_TOKEN_PATH", paths.old)
    monkeypatch.setattr(gmail_config, "ORDERS_TOKEN_PATH", paths.orders)
    return paths


# --- which token is read ----------------------------------------------------


def test_old_token_is_read_only_while_the_apps_own_is_missing(tokens):
    assert gmail_config.fallback_token_path() is None
    assert gmail_config.token_path() == tokens.app  # neither: "run the consent", not a stray path

    _write_token(tokens.old)
    assert gmail_config.token_path() == tokens.old

    # Consented. A broken own token is reported as it is, never covered by the old one.
    tokens.app.parent.mkdir(parents=True)
    tokens.app.write_text("not json", encoding="utf-8")
    assert gmail_config.fallback_token_path() is None
    assert gmail_config.token_path() == tokens.app


def test_gmail_token_path_still_names_the_old_token(tokens, tmp_path, monkeypatch):
    elsewhere = _write_token(tmp_path / "elsewhere.json")
    monkeypatch.setenv("GMAIL_TOKEN_PATH", str(elsewhere))
    assert gmail_config.token_path() == elsewhere


def test_a_token_that_cannot_be_looked_at_is_not_taken_for_missing(tokens, monkeypatch):
    _write_token(tokens.old)
    real_stat = Path.stat

    def stat(self, **kwargs):
        if self == tokens.app:
            raise PermissionError("denied")
        return real_stat(self, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    assert gmail_config.fallback_token_path() is None


# --- the email check over the fake Gmail --------------------------------------


class _Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class _FakeGmailService:
    """The slice of the discovery service the read-only client calls."""

    def __init__(self, message):
        self._message = message

    def users(self):
        return self

    def getProfile(self, **_):
        return _Call({"emailAddress": "someone@example.invalid"})

    def labels(self):
        return SimpleNamespace(list=lambda **_: _Call({"labels": []}))

    def messages(self):
        return SimpleNamespace(
            list=lambda **_: _Call({"messages": [{"id": self._message["id"]}]}),
            get=lambda **_: _Call(self._message),
        )

    def new_batch_http_request(self, callback):
        queued = []
        return SimpleNamespace(
            add=lambda request, request_id: queued.append((request_id, request)),
            execute=lambda: [callback(rid, request.execute(), None) for rid, request in queued],
        )


def _fakes(message=None):
    return {
        "credential_loader": lambda data, scopes: SimpleNamespace(valid=True, refresh_token="fake"),
        "request_factory": object,
        "service_builder": lambda api, version, credentials: _FakeGmailService(message or {"id": "m1"}),
    }


def _confirmation():
    body = '<a style="color: #000000; text-decoration: none" href="#">Invented yogurt</a>'
    return {
        "id": "m1",
        "internalDate": "1790000000000",
        "payload": {
            "mimeType": "text/plain",
            "headers": [{"name": "Subject", "value": "La comanda està preparada!"}],
            "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()},
        },
    }


@pytest.fixture()
def watched(monkeypatch, tmp_path):
    """One invented sender, no notifier and a throwaway processed-state file."""
    monkeypatch.setattr(email_check, "load_monitored_senders", lambda: [MonitoredSender("shop@example.invalid")])
    monkeypatch.setattr(email_check, "build_notify_notifier", lambda: None)
    return partial(
        email_check.check_latest_confirmation,
        "ametller",
        processed_state_path=tmp_path / "state.json",
        purchase_logs_dir=tmp_path,
    )


def test_email_check_still_reads_mail_over_the_old_token(tokens, watched, monkeypatch):
    _write_token(tokens.old)
    monkeypatch.setattr(gmail_config, "build_gmail_client", partial(build_gmail_client, **_fakes(_confirmation())))

    result = watched()

    assert result.checked and result.message_id == "m1", result.reason
    assert result.match.unmatched_website_names == ["Invented yogurt"]


def test_email_check_without_any_token_says_to_run_the_consent(tokens, watched):
    result = watched()
    assert not result.checked
    assert result.reason == "Gmail connection failed: no Google token yet; run the app's consent"


# --- what Settings is told ----------------------------------------------------


def _rows(client):
    response = client.get("/api/google/connection")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.json()["connections"]


def test_no_token_is_a_missing_row_per_mailbox_with_its_consent_command(client, tokens):
    row, orders = _rows(client)
    assert (row["id"], row["state"], row["account"]) == ("gmail", "missing", None)
    assert row["consent_command"] == google_router.CONSENT_COMMAND
    assert (orders["id"], orders["state"]) == ("gmail-orders", "missing")
    assert orders["consent_command"] == google_router.ORDERS_CONSENT_COMMAND


def test_old_token_in_use_shows_beside_the_missing_own_one(client, tokens, monkeypatch):
    _write_token(tokens.old)
    monkeypatch.setattr(google_router, "connection_payload", partial(connection_payload, **_fakes()))

    own, old, _orders = _rows(client)

    assert (own["label"], own["state"]) == ("Gmail", "missing")
    assert (old["label"], old["state"]) == ("Gmail (old token)", "connected")
    assert old["account"] == "s***@example.invalid"
    assert old["scopes"] == ["gmail.readonly"]


def test_old_token_row_goes_once_the_consent_has_been_run(client, tokens, monkeypatch):
    _write_token(tokens.old)
    _write_token(tokens.app)
    monkeypatch.setattr(google_router, "connection_payload", partial(connection_payload, **_fakes()))

    row, _orders = _rows(client)

    assert (row["id"], row["state"]) == ("gmail", "connected")


@pytest.mark.parametrize(("command", "token"), [
    (google_router.CONSENT_COMMAND, _DEFAULT_APP_TOKEN),
    (google_router.ORDERS_CONSENT_COMMAND, _DEFAULT_ORDERS_TOKEN),
])
def test_the_documented_consent_commands_are_the_ones_settings_shows(command, token):
    repo = Path(__file__).resolve().parents[2]
    assert command in (repo / "docs" / "running" / "configuration.md").read_text(encoding="utf-8")
    token_arg = command.split("--token ")[1].split()[0]
    assert repo.joinpath(*token_arg.split("\\")) == token


def test_the_orders_mailbox_never_falls_back_to_the_apps_own(tokens):
    _write_token(tokens.app)
    _write_token(tokens.old)
    with pytest.raises(RuntimeError, match="no Google token yet"):
        gmail_config.build_orders_mailbox()
