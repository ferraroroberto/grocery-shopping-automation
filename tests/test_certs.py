"""One cert lookup and one bind for the tray manager, the manual launcher and the tunnel launcher,
and one serve command builder they all share; where the app listens is the fleet rule in
``src/remote_bind.py``, fed by ``src.web.certs.resolve_webapp_bind``."""

from pathlib import Path

import pytest

import app.tray.manager as manager
import scripts.run_named_tunnel as tunnel
import src.uvicorn_launch as uvicorn_launch
from src import password, remote_bind
from src.web import certs
from src.web.certs import (
    BIND_STATE_ENV,
    cert_dir,
    cert_paths,
    loopback_bind,
    resolve_webapp_bind,
    running_bind_state,
)
from src.webapp_config import WebappConfig

PASSWORD = "a-long-enough-passphrase"
TOKEN = "bearer-token-value"


def _write_pair(directory: Path, *, key: bool = True) -> Path:
    directory.mkdir(parents=True)
    (directory / "cert.pem").write_text("cert")
    if key:
        (directory / "key.pem").write_text("key")
    return directory


def test_webapp_certificates_win_over_repo_root(tmp_path):
    _write_pair(tmp_path / "webapp" / "certificates")
    _write_pair(tmp_path / "certificates")
    assert cert_paths(tmp_path) == (
        tmp_path / "webapp" / "certificates" / "cert.pem",
        tmp_path / "webapp" / "certificates" / "key.pem",
    )


def test_falls_back_to_repo_root_certificates(tmp_path):
    _write_pair(tmp_path / "certificates")
    assert cert_paths(tmp_path) == (tmp_path / "certificates" / "cert.pem", tmp_path / "certificates" / "key.pem")


def test_cert_without_key_is_not_https(tmp_path):
    """The router used to look at cert.pem alone and advertise https:// for a
    pair uvicorn could not serve."""
    _write_pair(tmp_path / "certificates", key=False)
    assert cert_paths(tmp_path) is None


def test_no_certificates_is_not_https(tmp_path):
    assert cert_paths(tmp_path) is None


def test_every_launcher_shares_the_one_bind_and_command_builder():
    # The tray, the manual launcher and the tunnel build their serve command through
    # one helper and take the bind from src.web.certs, never from a rule of their own.
    assert manager.resolve_webapp_bind is resolve_webapp_bind
    assert uvicorn_launch.resolve_webapp_bind is resolve_webapp_bind
    assert tunnel.loopback_bind is loopback_bind
    assert manager.build_webapp_command is uvicorn_launch.build_webapp_command
    assert tunnel.build_webapp_command is uvicorn_launch.build_webapp_command
    assert manager.stop_process is uvicorn_launch.stop_process
    assert tunnel.stop_process is uvicorn_launch.stop_process


def test_access_urls_follow_the_scheme_the_page_was_served_on(client):
    assert client.get("/api/access").json()["local"].startswith("http://")
    assert client.get("https://testserver/api/access").json()["local"].startswith("https://")


@pytest.fixture()
def stored_password(monkeypatch, tmp_path):
    """A password stored in a temp file, so a run never reads or writes the live one."""
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))
    password.set_password(PASSWORD)


@pytest.fixture()
def no_password(monkeypatch, tmp_path):
    monkeypatch.setenv(password.ENV_VAR, str(tmp_path / "app_password.json"))


def test_a_password_and_token_open_the_app_over_https_with_its_own_certificate(stored_password, tmp_path):
    bind = resolve_webapp_bind(WebappConfig(port=18502, auth_token=TOKEN), tmp_path)
    assert (bind.host, bind.port, bind.state, bind.scheme) == (
        remote_bind.EVERY_INTERFACE, 18502, remote_bind.STATE_SELF_SIGNED, "https")
    assert (bind.cert, bind.key) == (tmp_path / "webapp" / "certificates" / "cert.pem", tmp_path / "webapp" / "certificates" / "key.pem")
    assert bind.cert.is_file() and bind.key.is_file()


def _write_older_leaf(directory: Path) -> None:
    """A real pair this module did not make: another subject, as a CA-issued or ``tailscale cert`` leaf is."""
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    directory.mkdir(parents=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "an older install")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now)
            .not_valid_after(now + datetime.timedelta(days=30)).sign(key, hashes.SHA256()))
    (directory / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (directory / "key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def test_an_older_installs_pair_in_the_repo_root_keeps_serving_untouched(stored_password, tmp_path):
    older = tmp_path / "certificates"
    _write_older_leaf(older)
    before = (older / "cert.pem").read_bytes(), (older / "key.pem").read_bytes()
    bind = resolve_webapp_bind(WebappConfig(port=18502, auth_token=TOKEN), tmp_path)
    assert (bind.host, bind.state, bind.cert, bind.key) == (
        remote_bind.EVERY_INTERFACE, remote_bind.STATE_TAILNET, older / "cert.pem", older / "key.pem")
    assert ((older / "cert.pem").read_bytes(), (older / "key.pem").read_bytes()) == before
    assert not (tmp_path / "webapp").exists()


def test_no_password_keeps_the_app_on_this_pc_and_makes_no_certificate(no_password, tmp_path):
    bind = resolve_webapp_bind(WebappConfig(port=18502, auth_token=TOKEN), tmp_path)
    assert (bind.host, bind.scheme, bind.state) == ("127.0.0.1", "http", remote_bind.STATE_NO_PASSWORD)
    assert not (tmp_path / "webapp").exists()


def test_a_password_without_its_access_token_keeps_the_app_on_this_pc(stored_password, tmp_path, caplog):
    caplog.set_level("INFO")
    bind = resolve_webapp_bind(WebappConfig(port=18502, auth_token=""), tmp_path)
    assert (bind.host, bind.state) == ("127.0.0.1", remote_bind.STATE_NO_PASSWORD)
    assert "access token is not" in caplog.text


def test_the_old_plaintext_password_counts_as_set(no_password, tmp_path):
    cfg = WebappConfig(port=18502, auth_token=TOKEN, auth_password="old-plaintext")
    assert resolve_webapp_bind(cfg, tmp_path).remote is True


def test_remote_access_off_keeps_the_app_on_this_pc_even_with_a_password(stored_password, tmp_path):
    bind = resolve_webapp_bind(WebappConfig(port=18502, auth_token=TOKEN, remote_access=False), tmp_path)
    assert (bind.host, bind.state) == ("127.0.0.1", remote_bind.STATE_OFF)


def test_a_half_pair_keeps_the_app_on_this_pc(stored_password, tmp_path):
    _write_pair(tmp_path / "webapp" / "certificates", key=False)
    bind = resolve_webapp_bind(WebappConfig(port=18502, auth_token=TOKEN), tmp_path)
    assert (bind.host, bind.state) == ("127.0.0.1", remote_bind.STATE_NO_CERT)


def test_cert_dir_is_where_a_pair_is_else_the_apps_own_folder(tmp_path):
    assert cert_dir(tmp_path) == tmp_path / "webapp" / "certificates"
    _write_pair(tmp_path / "certificates")
    assert cert_dir(tmp_path) == tmp_path / "certificates"


def test_the_tunnel_bind_is_this_pc_only_over_the_pair_when_there_is_one(tmp_path):
    assert loopback_bind(18502, tmp_path).serve_args() == ["--host", "127.0.0.1", "--port", "18502"]
    _write_pair(tmp_path / "certificates")
    pair = loopback_bind(18502, tmp_path)
    assert pair.host == "127.0.0.1" and pair.cert == tmp_path / "certificates" / "cert.pem"


def test_the_running_state_is_what_the_launcher_reported(monkeypatch):
    monkeypatch.delenv(BIND_STATE_ENV, raising=False)
    assert running_bind_state() is None
    monkeypatch.setenv(BIND_STATE_ENV, remote_bind.STATE_SELF_SIGNED)
    assert running_bind_state() == remote_bind.STATE_SELF_SIGNED
    monkeypatch.setenv(BIND_STATE_ENV, "bogus")
    assert running_bind_state() is None


def test_the_certificates_folder_is_git_ignored():
    """The app's own leaf and key are written there, so it must never be committable."""
    ignore = (Path(certs.PROJECT_ROOT) / ".gitignore").read_text(encoding="utf-8")
    assert "webapp/certificates/" in ignore.splitlines()
