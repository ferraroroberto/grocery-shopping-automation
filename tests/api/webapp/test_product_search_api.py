"""API tests for the on-demand product search endpoints (issue #87).

The subprocess-backed search and the LLM parse are stubbed, so these run
offline against the fixture spreadsheet via the shared ``client`` fixture.
"""

import json

import pytest

import app.webapp.routers.product_search as search_api
from src.voice.voice_command import VoiceItem, VoiceParseResult


class FakeProc:
    """Stand-in for the search subprocess handle."""

    def __init__(self, alive, returncode=0):
        self._alive = alive
        self.returncode = returncode

    def poll(self):
        return None if self._alive else self.returncode


@pytest.fixture(autouse=True)
def _clear_search_run():
    search_api._SEARCH_RUN.clear()
    yield
    search_api._SEARCH_RUN.clear()


@pytest.fixture(autouse=True)
def _log_to_tmp(tmp_path, monkeypatch):
    # The run log (issue #211) must never land in the real checkout's logs/.
    monkeypatch.setattr(search_api.product_search_runner, "LOG_PATH", tmp_path / "product_search.log")


def test_start_parses_utterance_and_launches(client, monkeypatch):
    monkeypatch.setattr(
        search_api, "parse_voice_items",
        lambda *a, **k: VoiceParseResult(items=[VoiceItem(idx=None, name="sandia", qty=None)]),
    )
    seen = {}

    def fake_start(terms, limit):
        seen["terms"] = terms
        return FakeProc(alive=True), [], None

    monkeypatch.setattr(search_api.product_search_runner, "start", fake_start)
    resp = client.post("/api/product-search/start", json={"text": "añade sandia"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "running"
    assert seen["terms"] == ["sandia"]  # "añade" stripped by the parse
    assert body["items"][0]["term"] == "sandia"


def _capture_start(monkeypatch):
    seen = {}

    def fake_start(terms, limit):
        seen["terms"] = terms
        return FakeProc(alive=True), [], None

    monkeypatch.setattr(search_api.product_search_runner, "start", fake_start)
    return seen


def test_start_searches_typed_phrase_not_matched_inventory_name(client, monkeypatch):
    """Issue #214: the parse maps "<name> oferta" onto an existing row; the stores must
    still be queried with the typed words, the row kept only as a hint."""
    inv = client.get("/api/inventory").json()
    row = inv["items"][0]
    name = row[inv["columns"]["comida"]]
    monkeypatch.setattr(
        search_api, "parse_voice_items",
        lambda *a, **k: VoiceParseResult(items=[VoiceItem(idx=row["id"], name=name, qty=None)]),
    )
    seen = _capture_start(monkeypatch)
    body = client.post("/api/product-search/start", json={"text": f"{name} oferta"}).json()
    assert seen["terms"] == [f"{name} oferta"]
    item = body["items"][0]
    assert item["term"] == f"{name} oferta"
    assert item["inventory_idx"] == row["id"]
    assert item["inventory_name"] == name


def test_start_uses_each_spoken_phrase_for_a_multi_item_utterance(client, monkeypatch):
    inv = client.get("/api/inventory").json()
    row = inv["items"][0]
    name = row[inv["columns"]["comida"]]
    monkeypatch.setattr(
        search_api, "parse_voice_items",
        lambda *a, **k: VoiceParseResult(items=[
            VoiceItem(idx=row["id"], name=name, qty=None, phrase=f"{name} oferta"),
            VoiceItem(idx=None, name="sandia", qty=2, phrase="sandía"),
        ]),
    )
    seen = _capture_start(monkeypatch)
    body = client.post("/api/product-search/start", json={"text": f"añade {name} oferta y dos sandías"}).json()
    assert seen["terms"] == [f"{name} oferta", "sandía"]
    assert [i["inventory_idx"] for i in body["items"]] == [row["id"], None]
    assert body["items"][1]["inventory_name"] == ""


def test_start_rejects_empty_text(client):
    assert client.post("/api/product-search/start", json={"text": "  "}).status_code == 400


def test_start_conflicts_when_already_running(client):
    search_api._SEARCH_RUN.update({"id": "x", "process": FakeProc(alive=True)})
    assert client.post("/api/product-search/start", json={"text": "sandia"}).status_code == 409


def test_status_done_merges_results(client):
    search_api._SEARCH_RUN.update({
        "id": "r1",
        "process": FakeProc(alive=False, returncode=0),
        "chunks": [
            json.dumps({"event": "progress", "message": "Buscando en Mercadona…"}) + "\n",
            json.dumps({"event": "result", "result": {"results": [{
                "query": "sandia",
                "candidates": [{
                    "store": "mercadona", "name": "Sandía", "product_url": "u",
                    "price_text": "5,15 €", "price_eur": 5.15, "thumbnail": "",
                    "native_rank": 0, "score": 0.9, "match": "strong",
                }],
                "errors": {},
            }]}}) + "\n",
        ],
        "items": [{"term": "sandia", "inventory_idx": None, "existing_super": ""}],
        "started_at": 0.0,
    })
    body = client.get("/api/product-search/status").json()
    assert body["state"] == "done"
    assert body["items"][0]["candidates"][0]["name"] == "Sandía"


def test_select_creates_new_row(client):
    before = client.get("/api/inventory").json()["summary"]["total_items"]
    resp = client.post("/api/product-search/select", json={
        "term": "kiwi de prueba", "store": "mercadona",
        "product_url": "https://tienda.mercadona.es/product/1/kiwi",
        "name": "Kiwi", "inventory_idx": None,
    })
    assert resp.status_code == 200
    body = resp.json()
    cols = body["columns"]
    assert body["summary"]["total_items"] == before + 1
    new = [it for it in body["items"] if it[cols["comida"]] == "kiwi de prueba"][0]
    assert new[cols["buscador"]] == "https://tienda.mercadona.es/product/1/kiwi"
    assert new[cols["super"]] == "mercadona"
    assert new[cols["comprar"]] == 1  # target 1 → lands on the shopping list


def test_select_creates_new_row_with_zone_and_quantities(client):
    """Issue #92: the staged confirm row sends zone + present/target explicitly."""
    resp = client.post("/api/product-search/select", json={
        "term": "mango de prueba", "store": "mercadona",
        "product_url": "https://tienda.mercadona.es/product/2/mango",
        "name": "Mango", "inventory_idx": None,
        "lugar": "nevera", "tenemos": 1, "cantidad": 3,
    })
    assert resp.status_code == 200
    body = resp.json()
    cols = body["columns"]
    new = [it for it in body["items"] if it[cols["comida"]] == "mango de prueba"][0]
    assert new[cols["lugar"]] == "nevera"
    assert new[cols["tenemos"]] == 1
    assert new[cols["cantidad"]] == 3
    assert new[cols["comprar"]] == 2  # need = target − present


def test_select_existing_row_applies_zone_and_quantities(client):
    """Issue #92: explicit add-time parameters override the keep-existing defaults."""
    inv = client.get("/api/inventory").json()
    cols = inv["columns"]
    idx = inv["items"][0]["id"]
    resp = client.post("/api/product-search/select", json={
        "term": inv["items"][0][cols["comida"]], "store": "mercadona",
        "product_url": "https://tienda.mercadona.es/product/3/x",
        "name": "X", "inventory_idx": idx,
        "lugar": "despensa de prueba", "tenemos": 2, "cantidad": 4,
    })
    assert resp.status_code == 200
    updated = [it for it in resp.json()["items"] if it["id"] == idx][0]
    assert updated[cols["lugar"]] == "despensa de prueba"
    assert updated[cols["tenemos"]] == 2
    assert updated[cols["cantidad"]] == 4


def test_select_rejects_negative_quantities(client):
    resp = client.post("/api/product-search/select", json={
        "term": "x", "store": "mercadona", "product_url": "https://x/1",
        "inventory_idx": None, "tenemos": -1,
    })
    assert resp.status_code == 422


def test_select_updates_existing_row(client):
    inv = client.get("/api/inventory").json()
    cols = inv["columns"]
    item = inv["items"][0]
    idx = item["id"]
    resp = client.post("/api/product-search/select", json={
        "term": item[cols["comida"]], "store": "ametller",
        "product_url": "https://www.ametllerorigen.com/es/x/9.html",
        "name": "X", "inventory_idx": idx,
    })
    assert resp.status_code == 200
    updated = [it for it in resp.json()["items"] if it["id"] == idx][0]
    assert updated[cols["buscador"]] == "https://www.ametllerorigen.com/es/x/9.html"
    assert updated[cols["super"]] == "ametller"
    assert updated[cols["cantidad"]] >= 1  # never lowered below buyable


def test_select_with_stale_name_refuses_instead_of_overwriting(client):
    """Issue #339: a search runs for tens of seconds to minutes. If another
    device renamed/replaced the row at `inventory_idx` meanwhile, the pick
    must refuse (409, X-Inventory-Stale) instead of overwriting whatever now
    sits at that position — the same guard every other item route already has."""
    inv = client.get("/api/inventory").json()
    cols = inv["columns"]
    item = inv["items"][0]
    idx = item["id"]
    resp = client.post("/api/product-search/select", json={
        "term": "whatever", "store": "mercadona",
        "product_url": "https://tienda.mercadona.es/product/9/x",
        "name": "X", "inventory_idx": idx,
        "inventory_name": "a name that no longer matches this row",
    })
    assert resp.status_code == 409
    assert resp.headers.get("X-Inventory-Stale") == "1"
    after = client.get("/api/inventory").json()
    assert after["summary"]["total_items"] == inv["summary"]["total_items"]
    untouched = [it for it in after["items"] if it["id"] == idx][0]
    assert untouched[cols["buscador"]] == item[cols["buscador"]]


def test_select_with_idx_past_the_end_refuses_instead_of_creating(client):
    """Issue #339: an id past the end used to fall through to "create a new
    row" instead of refusing — the same 404 every other item route gives for
    an id that is not (or no longer) in the list."""
    inv = client.get("/api/inventory").json()
    out_of_range_idx = inv["summary"]["total_items"] + 50
    resp = client.post("/api/product-search/select", json={
        "term": "whatever", "store": "mercadona",
        "product_url": "https://tienda.mercadona.es/product/9/x",
        "name": "X", "inventory_idx": out_of_range_idx,
    })
    assert resp.status_code == 404
    after = client.get("/api/inventory").json()
    assert after["summary"]["total_items"] == inv["summary"]["total_items"]


# --- Per-store streaming + bounded parse (issue #211) ------------------------

_CAND = {
    "store": "mercadona", "name": "Mascarpone", "product_url": "u1",
    "price_text": "2,75 €", "price_eur": 2.75, "thumbnail": "",
    "native_rank": 0, "score": 0.8, "match": "strong",
}


def _store_event(store, state, **extra):
    return json.dumps({"event": "store", "query": "mascarpone", "store": store,
                       "state": state, "candidates": extra.pop("candidates", []),
                       "error": None, "reason": None, "elapsed_s": 1.0, **extra}) + "\n"


def test_status_running_shows_a_finished_store_while_another_still_searches(client):
    search_api._SEARCH_RUN.update({
        "id": "r2",
        "process": FakeProc(alive=True),
        "chunks": [
            _store_event("mercadona", "waiting"),
            _store_event("carrefour", "waiting"),
            _store_event("mercadona", "searching"),
            _store_event("mercadona", "done", candidates=[_CAND]),
            _store_event("carrefour", "searching"),
        ],
        "items": [{"term": "mascarpone", "inventory_idx": None, "existing_super": ""}],
        "started_at": 0.0,
    })
    body = client.get("/api/product-search/status").json()
    assert body["state"] == "running"
    item = body["items"][0]
    assert [c["name"] for c in item["candidates"]] == ["Mascarpone"]
    assert [(s["store"], s["state"], s["count"]) for s in item["stores"]] == [
        ("mercadona", "done", 1), ("carrefour", "searching", 0)]


def test_status_failed_store_is_distinct_from_no_results(client):
    search_api._SEARCH_RUN.update({
        "id": "r3",
        "process": FakeProc(alive=True),
        "chunks": [
            _store_event("mercadona", "done"),
            _store_event("carrefour", "failed", reason="timeout", error="Timeout 30000ms"),
        ],
        "items": [{"term": "mascarpone", "inventory_idx": None, "existing_super": ""}],
        "started_at": 0.0,
    })
    stores = {s["store"]: s for s in client.get("/api/product-search/status").json()["items"][0]["stores"]}
    assert stores["mercadona"]["state"] == "done" and stores["mercadona"]["count"] == 0
    assert stores["carrefour"]["state"] == "failed" and stores["carrefour"]["reason"] == "timeout"


def test_status_crashed_run_marks_unfinished_stores_failed(client):
    search_api._SEARCH_RUN.update({
        "id": "r4",
        "process": FakeProc(alive=False, returncode=1),
        "chunks": [
            _store_event("mercadona", "done", candidates=[_CAND]),
            _store_event("carrefour", "searching"),
        ],
        "items": [{"term": "mascarpone", "inventory_idx": None, "existing_super": ""}],
        "started_at": 0.0,
    })
    body = client.get("/api/product-search/status").json()
    assert body["state"] == "error"
    item = body["items"][0]
    assert item["candidates"][0]["name"] == "Mascarpone"  # what arrived is kept
    assert {s["store"]: s["state"] for s in item["stores"]} == {"mercadona": "done", "carrefour": "failed"}


def test_start_bounds_the_parse_and_falls_back_to_raw_text(client, monkeypatch):
    from src.voice.inventory_extract import ExtractionError
    seen = {}

    def slow_parse(*a, **k):
        seen.update(k)
        raise ExtractionError("Hub call failed: timed out")

    def fake_start(terms, limit):
        seen["terms"] = terms
        return FakeProc(alive=True), [], None

    monkeypatch.setattr(search_api, "parse_voice_items", slow_parse)
    monkeypatch.setattr(search_api.product_search_runner, "start", fake_start)
    resp = client.post("/api/product-search/start", json={"text": "mascarpone"})
    assert resp.status_code == 200
    # A slow or broken hub must not hold the store search hostage (#211): the
    # parse gets a short budget with no SDK retries, then the raw text is searched.
    assert seen["timeout"] <= 60
    assert seen["max_retries"] == 0
    assert seen["terms"] == ["mascarpone"]


def test_start_treats_a_model_match_sharing_no_word_as_a_new_item(client, monkeypatch):
    """The model once pointed "panes cristal" at an unrelated row, and picking a card
    then overwrote that row's link: a match is kept only when the spoken words
    share a word with the row's name."""
    inv = client.get("/api/inventory").json()
    row = inv["items"][0]
    name = row[inv["columns"]["comida"]]
    monkeypatch.setattr(
        search_api, "parse_voice_items",
        lambda *a, **k: VoiceParseResult(items=[VoiceItem(idx=row["id"], name=name, qty=None, phrase="panes cristal")]),
    )
    seen = _capture_start(monkeypatch)
    item = client.post("/api/product-search/start", json={"text": "panes cristal"}).json()["items"][0]
    assert seen["terms"] == ["panes cristal"]
    assert item["inventory_idx"] is None
    assert item["inventory_name"] == ""
    assert item["existing_super"] == ""
