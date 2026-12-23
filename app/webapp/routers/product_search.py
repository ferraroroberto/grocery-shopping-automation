"""On-demand product search — speak/type an item, search the
stores, validate a candidate card to fill its `buscador`. No automated
decision. Single-flight: one search runs at a time (it drives the shared
Chrome profile), tracked in this module's `_SEARCH_RUN`.

Each store's cards and state stream into `/status` as they land, so a slow
or failed store never hides another's results."""

import logging
import re
import time
import uuid
from typing import Any

import pandas as pd
from fastapi import APIRouter, File, UploadFile
from pydantic import BaseModel, Field

from app import audio_hub, product_search_runner
from app.api_common import (
    get_row,
    inventory_error,
    inventory_payload,
    load_inventory_or_error,
    save_or_error,
)
from src.automation.search_state import (
    SearchObservation,
    SearchState,
    StoreState,
    derive_search_state,
    derive_store_state,
)
from src.benchmark.build_basket import normalize
from src.store.data import COLUMNS, CONFIG, apply_item_edit, build_new_item_row
from src.voice.inventory_extract import ExtractionError
from src.voice.voice_command import VoiceItem, parse_voice_items

router = APIRouter()
logger = logging.getLogger(__name__)

_SEARCH_RUN: dict[str, Any] = {}

# The LLM parse only tidies the utterance ("añade dos de mascarpone" →
# "mascarpone"); the raw text is a usable fallback, so it gets a short budget
# with no SDK retries rather than the audit's 10-minute one. A slow or broken
# hub model held the whole search for 380 s before this.
_PARSE_TIMEOUT_DEFAULT_S = 20


class ProductSearchStartPayload(BaseModel):
    # Free Spanish text (spoken transcript or typed) — parsed into item term(s)
    # via the same LLM path as the HA voice bridge, then searched.
    text: str = ""
    model: str | None = None
    limit: int = 6


class ProductSearchSelectPayload(BaseModel):
    # Which product the user validated for which item. `inventory_idx` is the
    # existing row to fill (or null → create a new row named `term`).
    # `lugar` / `tenemos` / `cantidad` are the staged add-time parameters;
    # None keeps the original behavior so older clients still work.
    term: str
    store: str
    product_url: str
    name: str = ""
    inventory_idx: int | None = None
    inventory_name: str | None = None
    lugar: str | None = None
    tenemos: int | None = Field(None, ge=0)
    cantidad: int | None = Field(None, ge=0)


def _search_term(item: VoiceItem, text: str, only_item: bool) -> str:
    """The store query for one parsed item: the user's own words, never the
    matched inventory row's name — that match is only a hint about
    which row a pick would update. `phrase` is what the user said; a model that
    omitted it leaves the unmatched name (already as spoken) or, for a lone
    matched item, the typed text. Only a multi-item utterance with matched,
    phrase-less items falls back to the inventory name, loudly."""
    if item.phrase:
        return item.phrase
    if item.idx is None and item.name:
        return item.name
    if only_item:
        return text
    logger.warning("⚠️ parse returned no phrase for matched item %r; searching its inventory name", item.name)
    return item.name


def _words(value: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", normalize(value)) if len(w) >= 3]


def _names_the_row(term: str, row_name: str) -> bool:
    """Whether the spoken ``term`` shares a word (by its first four letters,
    so "panes" meets "pan") with the inventory row the model matched it to.
    A pick on a matched row overwrites that row's link, and the model alone
    once pointed "panes cristal" at an unrelated row."""
    row_words = _words(row_name)
    return any(
        t.startswith(r[:4]) or r.startswith(t[:4])
        for t in _words(term) for r in row_words
    )


def _search_status() -> dict[str, Any]:
    """Build the current search run's status, merging term metadata with results."""
    run = _SEARCH_RUN
    process = run.get("process")
    running = product_search_runner.is_running(process)
    started = run.get("started_at")
    if not running and started and "finished_at" not in run:
        run["finished_at"] = time.time()  # freeze elapsed on first observed completion
    end = run.get("finished_at") or time.time()
    elapsed = round(end - started, 1) if started else 0.0

    result_seen, result_error = False, None
    progress = None
    results_by_term: dict[str, dict] = {}
    streamed: dict[str, dict[str, dict]] = {}
    has_run = bool(run.get("id"))
    if has_run:
        chunks = run.get("chunks") or []
        progress = product_search_runner.latest_progress(chunks)
        streamed = product_search_runner.store_states(chunks)
        if not running:
            parsed = product_search_runner.parse_result(chunks)
            result_seen = parsed is not None
            # e.g. the stores aren't logged in — surface the reason.
            result_error = (parsed or {}).get("error") or None
            if result_seen and not result_error:
                for entry in parsed.get("results", []):
                    results_by_term[entry.get("query", "")] = entry
    outcome = derive_search_state(SearchObservation(has_run, running, result_seen, result_error))

    merged = []
    for meta in run.get("items") or []:
        entry = results_by_term.get(meta["term"])
        stores = _store_rows(streamed.get(meta["term"], {}), finished=not running)
        if entry is not None:  # the final result is authoritative once it lands
            candidates, store_errors = entry.get("candidates", []), entry.get("errors", {})
        else:  # still running (or crashed): what each store has sent so far
            candidates = [c for ev in streamed.get(meta["term"], {}).values()
                          if ev.get("state") == StoreState.DONE for c in ev.get("candidates") or []]
            store_errors = {r["store"]: r["error"] or "" for r in stores if r["failed"]}
        merged.append({
            "term": meta["term"],
            "inventory_idx": meta.get("inventory_idx"),
            "existing_super": meta.get("existing_super", ""),
            "inventory_name": meta.get("inventory_name", ""),
            "candidates": candidates,
            "store_errors": store_errors,
            "stores": stores,
        })
    # idle / running / failed are the same reading as `state`, for clients that
    # branch on them instead of spelling a state string.
    return {"id": run.get("id"), "state": outcome.state.value, "elapsed_s": elapsed,
            "idle": outcome.state is SearchState.IDLE, "running": outcome.state is SearchState.RUNNING,
            "failed": outcome.state is SearchState.ERROR,
            "items": merged, "error": outcome.error, "progress": progress}


def _store_rows(events: dict[str, dict], *, finished: bool) -> list[dict[str, Any]]:
    """One display row per store from its latest streamed event.

    `state` is a :class:`StoreState`; a run that ended (crash, cancel) with a
    store still in flight reports it `failed` with reason `stopped`, so it never
    reads as still searching. `in_flight`, `waiting` and `failed` are the same
    reading for clients that branch on them.
    """
    rows = []
    for store, ev in events.items():
        got = derive_store_state(ev.get("state"), ev.get("reason"), ev.get("error"), run_finished=finished)
        rows.append({
            "store": store, "state": got.state.value, "count": len(ev.get("candidates") or []),
            "reason": got.reason, "error": got.error, "elapsed_s": ev.get("elapsed_s"),
            "in_flight": got.in_flight, "waiting": got.waiting, "failed": got.failed,
        })
    return rows


@router.post("/api/product-search/transcribe")
async def product_search_transcribe(file: UploadFile = File(...)) -> dict[str, str]:
    """Transcribe a short spoken product query — whisper with no audit prompt.

    Unlike the audio-audit transcribe, this passes no Spanish audit prompt:
    the user speaks a bare product name and we want the raw term.
    """
    transcript = await audio_hub.transcode_and_transcribe(file, feature="product-search-transcribe")
    return {"transcript": transcript}


@router.post("/api/product-search/start")
def product_search_start(payload: ProductSearchStartPayload) -> dict[str, Any]:
    """Parse the spoken/typed text into item term(s) and start the store search."""
    if product_search_runner.is_running(_SEARCH_RUN.get("process")):
        raise inventory_error(409, "a product search is already running")
    text = payload.text.strip()
    if not text:
        raise inventory_error(400, "text is required")

    df = load_inventory_or_error()
    cfg = CONFIG["audio_audit"]
    model = payload.model or cfg["llm_model"]

    # Same LLM parse as the HA voice bridge — strips "añade"/quantities and maps
    # to an existing row when possible; the row is kept as a hint, the query is
    # the user's own phrase. If the hub is down, fall back to the raw
    # text as a single term so a typed query still works.
    items_meta: list[dict[str, Any]] = []
    budget = cfg.get("product_search_parse_timeout", _PARSE_TIMEOUT_DEFAULT_S)
    t0 = time.monotonic()
    try:
        parsed = parse_voice_items(
            text, df, feature="product-search-parse", base_url=cfg["llm_base_url"], model=model,
            max_tokens=cfg["llm_max_tokens"], timeout=budget, max_retries=0,
        )
        raw_items = [(_search_term(it, text, len(parsed.items) == 1), it.idx) for it in parsed.items]
        msg = f"parse model={model} {time.monotonic() - t0:.1f}s → {[n for n, _ in raw_items]}"
        logger.info("ℹ️ %s", msg)
    except ExtractionError as err:
        msg = (f"parse model={model} failed after {time.monotonic() - t0:.1f}s "
               f"(budget {budget}s), searching raw text {text!r}: {err}")
        logger.warning("⚠️ %s", msg)
        raw_items = [(text, None)]
    product_search_runner.note(msg)

    seen: set[str] = set()
    for term, idx in raw_items:
        term = (term or "").strip()
        if not term or term.lower() in seen:
            continue
        seen.add(term.lower())
        existing_super = inventory_name = ""
        if idx is not None and idx in df.index:
            inventory_name = str(df.at[idx, COLUMNS["comida"]] or "").strip()
            if _names_the_row(term, inventory_name):
                existing_super = str(df.at[idx, COLUMNS["super"]] or "").strip()
                logger.info("ℹ️ product search %r matched row %s %r", term, idx, inventory_name)
            else:
                logger.warning("⚠️ product search %r: the model matched row %s %r, which shares no word with it; treated as a new item", term, idx, inventory_name)
                idx, inventory_name = None, ""
        items_meta.append({"term": term, "inventory_idx": idx, "existing_super": existing_super,
                           "inventory_name": inventory_name})

    if not items_meta:
        raise inventory_error(422, "could not find an item to search in what you said")

    terms = [m["term"] for m in items_meta]
    product_search_runner.note(f"start terms={terms}")
    process, chunks, reader = product_search_runner.start(terms, max(1, payload.limit))
    _SEARCH_RUN.clear()
    _SEARCH_RUN.update({
        "id": str(uuid.uuid4()), "process": process, "chunks": chunks,
        "reader": reader, "items": items_meta, "started_at": time.time(),
    })
    return _search_status()


@router.get("/api/product-search/status")
def product_search_status() -> dict[str, Any]:
    return _search_status()


@router.post("/api/product-search/cancel")
def product_search_cancel() -> dict[str, Any]:
    product_search_runner.stop(_SEARCH_RUN.get("process"))
    return _search_status()


@router.post("/api/product-search/select")
def product_search_select(payload: ProductSearchSelectPayload) -> dict[str, Any]:
    """Fill `buscador` (+ `super`) from the validated card — the human's pick.

    Updates the existing row when `inventory_idx` is given, else creates a new
    row named `term`. A search runs for tens of seconds to minutes; `idx` is
    resolved through `get_row(df, idx, inventory_name)` so a row another
    device deleted or repurposed in the meantime refuses with the same 409
    `X-Inventory-Stale` every other item route uses, rather than overwriting
    whatever now sits at that position or silently creating a new row past
    the end. The staged add-time parameters (`lugar` / `tenemos` /
    `cantidad`) apply when sent; when omitted, the existing row's values hold
    with its target raised to at least 1, or a zone-less present 0 / target 1
    for a new row.
    """
    store = payload.store.strip().lower()
    url = payload.product_url.strip()
    if not url:
        raise inventory_error(400, "product_url is required")

    df = load_inventory_or_error()
    idx = payload.inventory_idx
    if idx is not None:
        row = get_row(df, idx, payload.inventory_name)
        # The chosen card's store is authoritative (the user picked *that*
        # product). Without an explicit target, ensure the item is actually on
        # a shopping list: a target of 0 leaves it unbuyable, so raise it to 1
        # — never lower an existing one. An explicit choice always wins.
        df = apply_item_edit(
            df, idx,
            super_value=store or str(row[COLUMNS["super"]] or ""),
            lugar=payload.lugar if payload.lugar is not None
            else str(row[COLUMNS["lugar"]] if pd.notna(row[COLUMNS["lugar"]]) else ""),
            comida=str(row[COLUMNS["comida"]] or ""),
            cantidad=payload.cantidad if payload.cantidad is not None
            else max(int(row[COLUMNS["cantidad"]]), 1),
            tenemos=payload.tenemos if payload.tenemos is not None
            else int(row[COLUMNS["tenemos"]]),
            buscador=url,
        )
    else:
        term = payload.term.strip() or payload.name.strip()
        if not term:
            raise inventory_error(400, "term or name is required to create an item")
        new_row = build_new_item_row(
            super_value=store,
            lugar=payload.lugar or "",
            comida=term,
            cantidad=1 if payload.cantidad is None else payload.cantidad,
            tenemos=payload.tenemos or 0,
            buscador=url,
        )
        df = pd.concat([df, pd.DataFrame([new_row])], ignore_index=True)

    save_or_error(df)
    return inventory_payload(load_inventory_or_error())
