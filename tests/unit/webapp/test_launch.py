"""The webapp child launches through ``app.webapp.serve``: HTTP/2 first, uvicorn as fallback."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.tray.manager import WebappManager, WebappManagerConfig
from scripts import launcher
from src.no_window import NO_WINDOW
from src.remote_bind import STATE_NO_PASSWORD, STATE_SELF_SIGNED, Bind
from src.uvicorn_launch import build_webapp_command
from src.web.certs import BIND_STATE_ENV

LOOPBACK_BIND = Bind("127.0.0.1", 18502, STATE_NO_PASSWORD)
HTTPS_BIND = Bind("0.0.0.0", 18502, STATE_SELF_SIGNED, Path("c.pem"), Path("k.pem"))
from src.webapp_config import WebappConfig, load_webapp_config, save_webapp_config


def test_command_runs_the_serve_module_against_the_api_app(tmp_path: Path) -> None:
    cmd = build_webapp_command(LOOPBACK_BIND)
    assert cmd[cmd.index("-m") + 1] == "app.webapp.serve"
    assert cmd[cmd.index("--app") + 1] == "app.api:app"
    assert cmd[cmd.index("--server") + 1] == "hypercorn"
    assert build_webapp_command(LOOPBACK_BIND, server="uvicorn")[-1] == "uvicorn"


def test_command_carries_the_binds_host_port_and_certificate() -> None:
    plain = build_webapp_command(LOOPBACK_BIND)
    assert (plain[plain.index("--host") + 1], plain[plain.index("--port") + 1]) == ("127.0.0.1", "18502")
    assert "--ssl-certfile" not in plain
    secure = build_webapp_command(HTTPS_BIND)
    assert (secure[secure.index("--host") + 1], secure[secure.index("--port") + 1]) == ("0.0.0.0", "18502")
    assert (secure[secure.index("--ssl-certfile") + 1], secure[secure.index("--ssl-keyfile") + 1]) == ("c.pem", "k.pem")


def test_manager_passes_the_configured_server() -> None:
    cmd = WebappManager(WebappManagerConfig(port=18502, server="uvicorn"))._build_command(LOOPBACK_BIND)
    assert cmd[cmd.index("--server") + 1] == "uvicorn"


def test_config_server_defaults_round_trips_and_rejects_unknown_values(tmp_path: Path) -> None:
    path = tmp_path / "webapp_config.json"
    assert load_webapp_config(path).server == "hypercorn"
    save_webapp_config(WebappConfig(server="uvicorn"), path)
    assert load_webapp_config(path).server == "uvicorn"
    path.write_text('{"server": "gunicorn"}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_webapp_config(path)


def test_webapp_bat_serves_through_the_shared_launcher() -> None:
    """``scripts/webapp.bat`` must not rebuild the cert lookup or the serve command line.

    A second copy once ignored ``server`` in ``webapp_config.json``; the batch
    file now delegates to ``src.uvicorn_launch``, so any cert, flag or server
    knowledge showing up in it again is the same drift.
    """
    bat = (Path(__file__).resolve().parents[3] / "scripts" / "webapp.bat").read_text(encoding="utf-8")
    assert "-m src.uvicorn_launch" in bat
    for duplicated in ("cert.pem", "key.pem", "--ssl-", "app.webapp.serve", "src.webapp_config"):
        assert duplicated not in bat, f"webapp.bat re-implements {duplicated!r}"


def test_manual_launcher_runs_the_tray_command_for_the_configured_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import src.uvicorn_launch as launch

    save_webapp_config(WebappConfig(port=18502, server="uvicorn"), tmp_path / "w.json")
    monkeypatch.setattr(launch, "load_webapp_config", lambda: load_webapp_config(tmp_path / "w.json"))
    monkeypatch.setattr(launch, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(launch, "resolve_webapp_bind", lambda cfg: LOOPBACK_BIND)
    ran: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(launch.subprocess, "call", lambda cmd, **kwargs: ran.append((cmd, kwargs)) or 0)

    assert launch.main() == 0
    assert [cmd for cmd, _ in ran] == [build_webapp_command(LOOPBACK_BIND, server="uvicorn")]
    # The server reports the bind it was started with in Settings, so it is handed the state.
    assert ran[0][1]["env"][BIND_STATE_ENV] == STATE_NO_PASSWORD


def test_tray_entrypoint_runs_as_a_script_from_scripts(tmp_path: Path) -> None:
    """``tray.bat`` runs the file by path, so it must find the repo root itself."""
    repo_root = Path(__file__).resolve().parents[3]
    assert launcher.REPO_ROOT == repo_root
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "launcher.py"), "bogus"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=NO_WINDOW,
    )
    assert result.returncode == 2, result.stderr
    assert "usage: launcher.py" in result.stderr
