"""Remote access: who counts as this PC, what Settings reports, and when a new password asks for a restart."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import app
from app.webapp.routers.security import RESTART_HINT, SAVE_AGAIN_HINT
from src import password, remote_bind, webapp_config
from src.web.certs import BIND_STATE_ENV

TOKEN = "bearer-token-value"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
NEW = "brand-new-passphrase"
PC = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50000)
ROUTE = "/api/remote-access"
# A route behind the bearer gate that answers without reading any data.
GUARDED = "/api/access"


@pytest.fixture()
def configured(monkeypatch, tmp_path):
    """The app with an access token, an empty password store and a temp config file, so a run never touches the live ones."""
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))
    monkeypatch.setattr(webapp_config, "DEFAULT_CONFIG_PATH", tmp_path / "webapp_config.json")
    monkeypatch.setattr(app.state.webapp_config, "auth_token", TOKEN)
    monkeypatch.setattr(app.state.webapp_config, "auth_password", "")
    monkeypatch.delenv(BIND_STATE_ENV, raising=False)


def _as(address: tuple[str, int], **headers: str) -> TestClient:
    return TestClient(app, client=address, headers=headers)


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_this_pc_needs_no_token_in_any_loopback_spelling(configured, address):
    with _as((address, 1)) as client:
        assert client.get(GUARDED).status_code == 200


def test_a_name_is_not_a_peer_address(configured):
    """A socket's peer is an address; a caller that only parses as a name signs in."""
    with _as(("localhost", 1)) as client:
        assert client.get(GUARDED).status_code == 401


def test_every_other_caller_signs_in(configured):
    with _as(LAN) as client:
        assert client.get(GUARDED).status_code == 401
        assert client.get(GUARDED, headers=BEARER).status_code == 200


def test_a_tunnel_request_over_loopback_is_not_this_pc(configured):
    with _as(PC, **{"cf-ray": "abc"}) as client:
        assert client.get(GUARDED).status_code == 401


def test_settings_claims_nothing_when_no_launcher_started_the_app(configured):
    with _as(PC) as client:
        assert client.get(ROUTE).json() == {"state": None, "remote": False, "hint": ""}


@pytest.mark.parametrize(
    ("state", "remote"),
    [
        (remote_bind.STATE_TAILNET, True),
        (remote_bind.STATE_SELF_SIGNED, True),
        (remote_bind.STATE_OFF, False),
        (remote_bind.STATE_NO_CERT, False),
    ],
)
def test_settings_reports_the_state_the_launcher_started_the_app_in(configured, monkeypatch, state, remote):
    monkeypatch.setenv(BIND_STATE_ENV, state)
    with _as(PC) as client:
        assert client.get(ROUTE).json() == {"state": state, "remote": remote, "hint": remote_bind.hint(state)}


def test_with_no_password_settings_says_to_set_one(configured, monkeypatch):
    monkeypatch.setenv(BIND_STATE_ENV, remote_bind.STATE_NO_PASSWORD)
    with _as(PC) as client:
        answer = client.get(ROUTE).json()
    assert answer == {"state": "no-password", "remote": False, "hint": remote_bind.hint(remote_bind.STATE_NO_PASSWORD)}
    assert "Set a password" in answer["hint"]


def test_a_password_without_its_token_says_to_save_it_again(configured, monkeypatch):
    monkeypatch.setenv(BIND_STATE_ENV, remote_bind.STATE_NO_PASSWORD)
    monkeypatch.setattr(app.state.webapp_config, "auth_token", "")
    monkeypatch.setattr(app.state.webapp_config, "auth_password", "old-plaintext-value")
    with _as(PC) as client:
        assert client.get(ROUTE).json()["hint"] == SAVE_AGAIN_HINT


def test_a_password_saved_since_the_app_started_says_to_restart(configured, monkeypatch):
    monkeypatch.setenv(BIND_STATE_ENV, remote_bind.STATE_NO_PASSWORD)
    password.set_password(NEW)
    with _as(PC) as client:
        assert client.get(ROUTE).json()["hint"] == RESTART_HINT


def test_the_first_password_asks_for_a_restart_when_the_app_started_on_this_pc_only(configured, monkeypatch):
    monkeypatch.setenv(BIND_STATE_ENV, remote_bind.STATE_NO_PASSWORD)
    with _as(PC) as client:
        reply = client.post("/api/security/password", json={"password": NEW})
    assert reply.status_code == 200
    assert reply.json()["restart_needed"] is True


@pytest.mark.parametrize("state", [remote_bind.STATE_SELF_SIGNED, remote_bind.STATE_TAILNET, remote_bind.STATE_OFF])
def test_a_new_password_needs_no_restart_when_the_bind_will_not_change(configured, monkeypatch, state):
    monkeypatch.setenv(BIND_STATE_ENV, state)
    with _as(PC) as client:
        assert client.post("/api/security/password", json={"password": NEW}).json()["restart_needed"] is False
