"""The start smoke of the clean-tree ratchet: boot this checkout's webapp without touching live state.

``fleet_ratchets.clean_tree_ratchet`` (``[clean_tree_ratchet]`` in ``.fleet.toml``) runs this, polls
``/healthz``, stops it and fails when ``git status`` changed. The app runs from the checkout itself,
so a write it makes on start is seen; a copy of the checkout would hide it. Everything that would
reach the household's data or another service is redirected before ``app.api`` loads:

* the workbook, benchmark, purchase-log and audio-log paths point into ``--data-dir``;
* every sibling-service URL points at a closed loopback port;
* the webapp config is read from ``--data-dir`` (absent, so the defaults: no token, no certificate);
* the startup update check (``git fetch``, maybe a pull) and the email poller are off.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.demo.design_review_synthetic import CLOSED_URL  # noqa: E402


def isolate(data_dir: Path) -> None:
    """Point every data path at ``data_dir`` and every sibling service at a closed port."""
    from src import self_restart, webapp_config
    from src.store import data

    data.CONFIG["data"]["xlsx_file"] = str(data_dir / "list.xlsx")
    data.CONFIG.setdefault("audio_audit", {}).update({
        "whisper_url": CLOSED_URL, "llm_base_url": CLOSED_URL, "voice_transcriber_url": CLOSED_URL,
        "logs_dir": str(data_dir / "audio_audit_logs"),
    })
    data.CONFIG.setdefault("automation", {})["purchase_logs_dir"] = str(data_dir / "purchase_logs")
    data.CONFIG.setdefault("benchmark", {})["runs_dir"] = str(data_dir / "benchmark_runs")
    webapp_config.DEFAULT_CONFIG_PATH = data_dir / "webapp_config.json"
    os.environ.pop(webapp_config.EMAIL_POLLER_ENV, None)
    self_restart.StartupCheck.start = lambda self: None  # type: ignore[method-assign]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Boot the webapp for the clean-tree ratchet.")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data-dir", type=Path, required=True)
    args = ap.parse_args(argv)
    isolate(args.data_dir)

    from app.webapp import serve

    return serve.main(["--app", "app.api:app", "--host", "127.0.0.1", "--port", str(args.port)])


if __name__ == "__main__":
    sys.exit(main())
