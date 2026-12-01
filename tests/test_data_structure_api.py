"""Settings > Data structure: ``GET /api/schema`` over this app's own SQLite
file. The reading itself is the vendored module's (tested in project-scaffolding);
this proves which file the app shows, what leaves the process and who may ask."""

from __future__ import annotations

import os
from pathlib import Path

from app.api import app

# A control id that lands in a row, so its absence from the reply means no row left.
ROW_VALUE = "shop.schema-row-value"
BATCH = {
    "session_id": "6f9619ff-8b86-4011-b42d-00c04fc964ff",
    "device_class": "phone",
    "os_class": "ios",
    "events": [{"kind": "tap", "id": ROW_VALUE, "view": "shopping"}],
}


def _data_dir() -> Path:
    return Path(os.environ["GROCERY_SHOPPING_AUTOMATION_DATA_DIR"])


def _files() -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in _data_dir().iterdir() if path.is_file()}


def test_the_route_sends_the_usage_logs_structure_and_writes_nothing(client):
    assert client.post("/api/usage/events", json=BATCH).json()["accepted"] == 1
    # A closed WAL database: a plain read-only open would write -wal and -shm beside it.
    before = _files()
    assert "usage.sqlite3" in before and "usage.sqlite3-wal" not in before

    reply = client.get("/api/schema")

    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    (usage,) = reply.json()["databases"]
    assert (usage["id"], usage["label"], usage["state"]) == ("usage", "Usage log", "ok")
    (events,) = usage["tables"]
    assert events["name"] == "events" and "control_id" in [column["name"] for column in events["columns"]]
    assert ROW_VALUE not in reply.text and BATCH["session_id"] not in reply.text
    assert _data_dir().name not in reply.text
    assert _files() == before


def test_a_tunnel_request_without_the_token_is_refused(client, monkeypatch):
    monkeypatch.setattr(app.state.webapp_config, "auth_token", "secret")
    tunnel = {"cf-ray": "test-LHR"}
    assert client.get("/api/schema", headers=tunnel).status_code == 401
    assert client.get("/api/schema", headers={**tunnel, "Authorization": "Bearer secret"}).status_code == 200
