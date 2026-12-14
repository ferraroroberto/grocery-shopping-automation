"""Set a password from Settings, then sign in with it; the terminal setter shares the store."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from app.api import app
from src import password, webapp_config
from src.login_lockout import LoginLockout

OLD = "old-plaintext-value"
NEW = "brand-new-passphrase"
FROM_TERMINAL = "set-in-a-terminal"
TOKEN = "bearer-token-value"
BEARER = {"Authorization": f"Bearer {TOKEN}"}
LAN_CLIENT = ("192.168.1.50", 50000)
ROUTE = "/api/security/password"


@pytest.fixture()
def fresh_lockout():
    """An empty lock-out for one test, with the app's own put back afterwards."""
    # Plain assignment: State keeps attributes outside __dict__, so monkeypatch's undo deletes them.
    saved = app.state.login_lockout
    app.state.login_lockout = LoginLockout()
    yield
    app.state.login_lockout = saved


@pytest.fixture()
def lan(monkeypatch, tmp_path, fresh_lockout):
    """A caller on the LAN, on an app whose only password is the old plaintext one."""
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))
    monkeypatch.setattr(app.state.webapp_config, "auth_password", OLD)
    monkeypatch.setattr(app.state.webapp_config, "auth_token", TOKEN)
    with TestClient(app, client=LAN_CLIENT) as client:
        yield client


def _sign_in(client: TestClient, candidate: str) -> int:
    return client.post("/api/login", json={"password": candidate}).status_code


def test_a_password_set_from_settings_signs_in_at_once(lan, caplog):
    caplog.set_level("DEBUG")
    reply = lan.post(ROUTE, json={"password": NEW}, headers=BEARER)

    assert reply.status_code == 200
    assert reply.json() == {"restart_needed": False, "access_token_created": False}
    assert lan.get(ROUTE, headers=BEARER).json() == {"configured": True}
    assert _sign_in(lan, NEW) == 200
    assert _sign_in(lan, OLD) == 401
    assert NEW not in caplog.text
    assert NEW not in password.password_file().read_text(encoding="utf-8")


def test_the_terminal_setter_and_the_route_share_one_store(lan, monkeypatch):
    assert lan.post(ROUTE, json={"password": NEW}, headers=BEARER).status_code == 200

    monkeypatch.setattr("sys.stdin", io.StringIO(FROM_TERMINAL + "\n"))
    assert password.main(["set", "--stdin"]) == 0

    assert _sign_in(lan, FROM_TERMINAL) == 200
    assert _sign_in(lan, NEW) == 401


def test_a_caller_with_no_token_can_neither_read_nor_set(lan):
    assert lan.get(ROUTE).status_code == 401
    assert lan.post(ROUTE, json={"password": NEW}).status_code == 401
    assert not password.password_file().exists()


def test_the_first_password_creates_the_access_token(monkeypatch, tmp_path, caplog, fresh_lockout):
    caplog.set_level("DEBUG")
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))
    monkeypatch.setattr(webapp_config, "DEFAULT_CONFIG_PATH", tmp_path / "webapp_config.json")
    monkeypatch.setattr(app.state.webapp_config, "auth_password", "")
    monkeypatch.setattr(app.state.webapp_config, "auth_token", "")
    # With no token only this PC reaches the app, so the save comes from loopback.
    with TestClient(app, client=("127.0.0.1", 50000)) as this_pc, TestClient(app, client=LAN_CLIENT) as phone:
        reply = this_pc.post(ROUTE, json={"password": NEW})
        assert reply.json() == {"restart_needed": False, "access_token_created": True}

        token = app.state.webapp_config.auth_token
        assert token and token not in reply.text and token not in caplog.text
        assert webapp_config.load_webapp_config().auth_token == token
        assert phone.post("/api/login", json={"password": NEW}).json() == {"token": token}
