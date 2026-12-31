// On-demand product search — the "Find a store product" section at
// the top of the Add item sheet (add-sheet.js; it was the Search tab,
// then the top of Items → Add item).
//
// Speak or type a product (Spanish — the stores are); search every store; the
// user validates a candidate card (each with a link to see it). Nothing is
// auto-picked and nothing is written until you confirm:
//   - a term already on the list → "Use" opens a confirm row (zone / have /
//     target) and "Update item" posts /api/product-search/select, which fills
//     that row's `super` + `buscador`;
//   - a new term → "Use" pre-fills the sheet's Add by hand form below (name,
//     store, link, target 1) and the sheet's "Add item" creates the row — the
//     same POST /api/items shape /select would build.
import { readNumberRow, showNumberRow } from "../../_vendored/controls/row-control/number-row.js";
import { startPoll } from "../../_vendored/data/poll/poll.js";
import { formatElapsed } from "../../_vendored/controls/rec-wave/rec-wave.js";
import { safeUrl } from "../../_vendored/data/safe-link/safe-link.js";
import { fetchJson, jsonInit } from "../api.js";
import { c, defaultZone, items, state } from "../core.js";
import { chip, esc, fieldRow, html, icon, numberRow, pickRow, rowGroup, setPickerValue, text } from "../dom.js";
import { pickAudioMime } from "../media.js";
import { storeName } from "../stores/state.js";

// Local to this module — `items` holds the merged status entries (one per
// searched term, each with its candidate cards). `prefilled` is the candidate
// key last copied into the Add by hand form, marked Added once that form saves it.
const search = {
  term: "", running: false, items: [], error: "", startedAt: 0,
  pollTimer: null, recorder: null, chunks: [], recording: false, notice: "",
  resolved: {}, progress: "", pendingStart: false, confirming: "", draft: null,
  prefilled: null,
};

// A failed store's reason code → plain copy (the raw error stays in the
// server log — failure copy is sanitized). Display names come from the
// shared Stores registry (stores/state.js), not a hard-coded map.
const FAILURE_COPY = {
  session: "couldn't search — log in to the store again",
  timeout: "couldn't search — the site was too slow",
  stopped: "stopped before it finished",
  error: "couldn't search (network or site error)",
};

// Before /start returns, the server is still reading the text (an LLM call) —
// say so rather than claim the stores are being searched.
function searchStage(elapsed) {
  const t = formatElapsed(elapsed * 1000);
  return search.pendingStart ? `Reading “${search.term}”… (${t})` : `Starting the search… (${t})`;
}

// Renders into the #product-search host the Add item sheet lays out, never
// the whole sheet — a search poll must not wipe what you typed in the form.
// A closed sheet is skipped; opening it paints the run's latest state.
export function renderSearch() {
  const node = document.querySelector("#product-search");
  if (!node?.closest("dialog")?.open) return;
  const s = search;
  node.innerHTML = `
    <h3 class="card-title">${icon("search")}Find a store product</h3>
    <div class="hint">Say or type a product in Spanish to search Mercadona and Carrefour.</div>
    <div class="search-bar">
      <button id="search-record" data-track="add.search-mic" class="icon-button${s.recording ? " recording" : ""}" type="button" aria-pressed="${s.recording ? "true" : "false"}" aria-label="Dictate a product" title="Dictate">
        ${icon("mic")}
      </button>
      <input id="search-term" class="search-term" type="search" enterkeyhint="search" autocomplete="off"
             aria-label="Product to search" placeholder="e.g. sandía" value="${esc(s.term)}"${s.running ? " disabled" : ""} />
      <button id="search-run" data-track="add.search-run" class="icon-button"${s.running ? " disabled" : ""} type="button" aria-label="Search" title="Search">
        ${icon("search")}
      </button>
    </div>
    <div id="search-status" class="panel-status" role="status" aria-live="polite"></div>
    <button id="search-cancel" data-track="add.search-cancel" class="button-surface btn-block" type="button"${s.running ? "" : " hidden"}>Cancel</button>
    <div id="search-results"></div>`;
  renderSearchStatus();
  renderSearchResults();
}

function renderSearchStatus() {
  const node = document.querySelector("#search-status");
  if (!node) return;
  const s = search;
  node.className = "panel-status";
  if (s.recording) { node.textContent = "Recording… tap the mic to stop"; return; }
  if (s.error) { node.className = "panel-status error"; node.textContent = s.error; return; }
  if (s.running) {
    const t = formatElapsed(Date.now() - s.startedAt);
    // Prefer the real backend phase (Searching Mercadona…, N results,
    // Preparing…) over the generic time-based stage text.
    node.textContent = s.progress ? `${s.progress} · ${t}` : searchStage(Math.floor((Date.now() - s.startedAt) / 1000));
    return;
  }
  if (s.notice) { node.className = "panel-status ok"; node.textContent = s.notice; return; }
  node.textContent = "";
}

function renderSearchResults() {
  const wrap = document.querySelector("#search-results");
  if (!wrap) return;
  const s = search;
  // Each store's cards and state show as soon as it reports, so
  // only a run with nothing reported yet renders empty.
  const anyReported = s.items.some((i) => (i.stores || []).length || (i.candidates || []).length);
  if (s.running && !anyReported) { wrap.replaceChildren(); return; }
  wrap.innerHTML = s.items.map(searchItemGroup).join("");
}

function searchItemGroup(item) {
  const cands = item.candidates || [];
  // The header names exactly what was looked up; a matched row is
  // only a hint — the query is never that row's name.
  const matched = item.inventory_idx != null;
  const tag = matched ? "" : chip("New");
  const hint = matched
    ? `<div class="meta search-group-hint">Matches your item <strong>${html(item.inventory_name || "on the list")}</strong> — pick one to update it, or add as new.</div>`
    : "";
  // security-exempt: html() is esc() over the shown text, so the value is escaped
  const header = `<div class="search-group-head"><span class="search-group-term">Results for “${html(item.term)}”</span>${tag}</div>${hint}`;
  const stores = item.stores || [];
  const states = storeStates(item, stores);
  const pending = search.running && stores.some((st) => st.in_flight);
  const failed = stores.some((st) => st.failed) || Object.keys(item.store_errors || {}).length;
  if (!cands.length) {
    // "No results" only when every store answered and none failed — a failed
    // or still-running store must never read as "nothing there".
    const empty = pending ? "" : failed
      ? `<div class="panel-status">No results from the stores that answered.</div>`
      // security-exempt: html() is esc() over the shown text, so the value is escaped
      : `<div class="panel-status">No results for “${html(item.term)}” — try another word.</div>`;
    return `<section class="search-group card">${header}${states}${empty}</section>`;
  }
  return `<section class="search-group card">${header}${states}
    <div class="candidate-list">${cands.map((cand) => candidateRow(cand, item)).join("")}</div></section>`;
}

// One line per store: waiting for the browser / searching / N results /
// no results / couldn't search. Older payloads without `stores`
// fall back to naming the stores in `store_errors`.
function storeStates(item, stores) {
  const rows = stores.length
    ? stores.map((st) => [st.failed, `${storeName(st.store)}: ${storeStateText(st)}`])
    : Object.keys(item.store_errors || {}).map((store) => [true, `${storeName(store)}: ${FAILURE_COPY.error}`]);
  if (!rows.length) return "";
  return `<ul class="search-store-states">${rows.map(([bad, line]) =>
    // security-exempt: html() is esc() over the shown text, so the value is escaped
    `<li class="panel-status${bad ? " error" : ""}">${html(line)}</li>`).join("")}</ul>`;
}

function storeStateText(st) {
  if (st.in_flight && !search.running) return FAILURE_COPY.stopped; // cancelled mid-store
  if (st.waiting) return "waiting for the browser…";
  if (st.in_flight) return "searching…";
  if (st.failed) return FAILURE_COPY[st.reason] || FAILURE_COPY.error;
  return st.count ? `${st.count} result${st.count === 1 ? "" : "s"}` : "no results";
}

function candidateKey(term, productUrl) {
  return `${term}::${productUrl}`;
}

// The staged confirm row under a tapped candidate for an item already on the
// list: zone combo + present/target quantities — supermarket and
// URL come from the candidate itself.
function candidateConfirmPanel() {
  const d = search.draft || { lugar: "", tenemos: 0, cantidad: 1 };
  const zones = state.payload?.summary?.zones || [];
  const zoneRow = zones.length
    ? pickRow("Zone", `<select class="settings-row-select" data-track="add.zone" data-confirm="lugar" aria-label="Zone">${zones.map((z) =>
        // security-exempt: html() is esc() over the shown text, so the value is escaped
        `<option value="${html(z)}"${z === d.lugar ? " selected" : ""}>${html(z)}</option>`).join("")}</select>`)
    : fieldRow("Zone", `<input class="row-control-input" data-confirm="lugar" value="${esc(d.lugar)}" placeholder="Zone" />`);
  return `<div class="candidate-confirm">
    ${rowGroup(zoneRow
      + numberRow("In stock", "confirm-stock-error", d.tenemos, `data-confirm="tenemos"`)
      + numberRow("Target", "confirm-target-error", d.cantidad, `data-confirm="cantidad"`))}
    <button class="button-tint candidate-confirm-add" type="button" data-track="add.confirm" data-action="search-confirm">Update item</button>
    <button class="button-surface candidate-confirm-new" type="button" data-track="add.add-new" data-action="search-add-new">Add as new item</button>
  </div>`;
}

function candidateRow(cand, item) {
  const key = candidateKey(item.term, cand.product_url);
  const done = search.resolved[key];
  const open = search.confirming === key;
  const isNew = item.inventory_idx == null;
  const match = cand.match === "strong" ? chip("Match") : "";
  const thumb = cand.thumbnail
    // security-exempt: html() is esc() over the shown text, so the value is escaped
    ? `<img class="candidate-thumb" src="${html(cand.thumbnail)}" alt="" loading="lazy" />`
    : `<div class="candidate-thumb candidate-thumb-empty" aria-hidden="true"></div>`;
  // New items hand off to the Add by hand form (no confirm row to expand).
  const useLabel = done ? `${isNew ? "Added" : "Updated"} ${icon("check")}` : "Use";
  const expanded = isNew ? "" : ` aria-expanded="${open}"`;
  // security-exempt: html() is esc() over the shown text, so the value is escaped
  return `<article class="candidate${open ? " confirming" : ""}" data-term="${html(item.term)}" data-idx="${isNew ? "" : item.inventory_idx}"
      data-store="${html(cand.store) /* security-exempt: html() escapes */}" data-url="${html(cand.product_url)}" data-name="${html(cand.name)}"
      data-inventory-name="${html(isNew ? "" : item.inventory_name || "")}">
    ${thumb}
    <div class="candidate-main">
      <div class="candidate-name">${html(cand.name) /* security-exempt: html() escapes */}${match}</div>
      <div class="meta">${html(cand.store) /* security-exempt: html() escapes */}${cand.price_text ? " · " + html(cand.price_text) : ""}</div>
    </div>
    <div class="candidate-actions">
      <a class="icon-button" href="${html(safeUrl(cand.product_url)) /* security-exempt: html() escapes */}" target="_blank" rel="noopener" aria-label="Open product" title="Open">
        ${icon("external-link")}
      </a>
      <button class="button-surface candidate-use" type="button" data-track="add.use" data-action="search-use"${expanded}${done ? " disabled" : ""}>${useLabel}</button>
    </div>
    ${open ? candidateConfirmPanel() : ""}
  </article>`;
}

export async function toggleSearchRecording(button) {
  const s = search;
  if (s.recording && s.recorder) { s.recorder.stop(); return; }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (_) {
    s.error = "Microphone permission denied"; renderSearchStatus(); return;
  }
  const mime = pickAudioMime();
  const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  s.chunks = [];
  rec.ondataavailable = (e) => { if (e.data && e.data.size) s.chunks.push(e.data); };
  rec.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop());
    s.recording = false;
    button.classList.remove("recording");
    button.setAttribute("aria-pressed", "false");
    await transcribeSearchClip(mime);
  };
  s.recorder = rec;
  s.recording = true;
  s.error = "";
  s.notice = "";
  button.classList.add("recording");
  button.setAttribute("aria-pressed", "true");
  renderSearchStatus();
  rec.start();
}

async function transcribeSearchClip(mime) {
  const s = search;
  const status = document.querySelector("#search-status");
  if (status) { status.className = "panel-status"; status.textContent = "Transcribing…"; }
  try {
    const form = new FormData();
    form.append("file", new Blob(s.chunks, { type: mime || "audio/webm" }),
      mime && mime.includes("mp4") ? "query.mp4" : "query.webm");
    const body = await fetchJson("/api/product-search/transcribe", { method: "POST", body: form });
    s.term = (body.transcript || "").trim();
    renderSearch();
    if (s.term) startProductSearch(); // speak, then auto-search, per the on-demand flow
  } catch (err) {
    s.error = `Couldn't transcribe: ${err.message}`;
    renderSearchStatus();
  }
}

export async function startProductSearch() {
  const s = search;
  const term = (document.querySelector("#search-term")?.value ?? s.term).trim();
  if (!term) { s.error = "Say or type a product"; renderSearchStatus(); return; }
  Object.assign(s, {
    term, error: "", notice: "", items: [], resolved: {}, running: true,
    startedAt: Date.now(), progress: "", pendingStart: true, confirming: "", draft: null, prefilled: null,
  });
  renderSearch();
  startSearchPoll();
  try {
    const status = await fetchJson("/api/product-search/start", jsonInit("POST", { text: term }));
    s.pendingStart = false;
    applySearchStatus(status);
  } catch (err) {
    s.pendingStart = false;
    s.running = false; stopSearchPoll(); s.error = err.message; renderSearch();
  }
}

function startSearchPoll() {
  stopSearchPoll();
  const tick = async () => {
    renderSearchStatus();
    // Until /start returns, /status still describes the PREVIOUS run — applying
    // it would resurrect the old term's results under the new search.
    if (search.pendingStart) return;
    const status = await fetchJson("/api/product-search/status").catch(() => null);
    if (status) applySearchStatus(status);
  };
  // 1 s spacing is the live-progress feel of a running search; it stops by
  // itself once the run settles, so it never polls an idle page.
  search.pollTimer = startPoll(tick, 1000, { activeWhile: () => search.running });
}

function stopSearchPoll() {
  if (search.pollTimer) { search.pollTimer.stop(); search.pollTimer = null; }
}

function applySearchStatus(status) {
  const s = search;
  // "idle" = the run isn't registered yet (the /start call is still parsing the
  // utterance). Keep our optimistic running state; don't stop the poll early.
  if (!status || status.idle) return;
  s.progress = status.progress || "";
  const changed = JSON.stringify(status.items || []) !== JSON.stringify(s.items);
  s.items = status.items || [];
  if (status.running) {
    s.running = true;
    // Re-render cards only when a store reported something new, so the 1 s
    // poll never wipes an open confirm row mid-edit.
    if (changed) renderSearchResults();
    renderSearchStatus();
    return;
  }
  s.running = false;
  stopSearchPoll();
  if (status.failed) s.error = status.error || "The search failed";
  renderSearch();
}

export async function cancelProductSearch() {
  search.running = false;
  stopSearchPoll();
  await fetchJson("/api/product-search/cancel", { method: "POST" }).catch(() => null);
  search.notice = "Search cancelled";
  renderSearch();
}

// "Use" on a card: a new term pre-fills the Add by hand form; an item already on
// the list opens (or closes) its confirm row, prefilled from the current row.
export function useCandidateClick(cardEl) {
  if (!cardEl) return;
  if (cardEl.dataset.idx === "") prefillAddForm(cardEl);
  else toggleCandidateConfirm(cardEl);
}

// "Add as new item" on a matched card's confirm row: same hand-off as a new term.
export function addCandidateAsNew(cardEl) {
  if (cardEl) prefillAddForm(cardEl);
}

// Copy the candidate into the Add by hand form: the name is the searched term
// (what /select names a new row), the store and link come from the card, and
// the target starts at 1 — a target of 0 would leave it unbuyable. The zone
// and quantities stay yours to set; nothing is saved until "Add item".
function prefillAddForm(cardEl) {
  const form = document.querySelector("#add-form");
  if (!form) return;
  const f = form.elements;
  f.comida.value = cardEl.dataset.term;
  setPickerValue(f.super.closest("[data-picker]"), cardEl.dataset.store.toLowerCase());
  f.buscador.value = cardEl.dataset.url;
  if (!(Number(f.cantidad.value) > 0)) showNumberRow(f.cantidad, 1);
  search.prefilled = { key: candidateKey(cardEl.dataset.term, cardEl.dataset.url), url: cardEl.dataset.url, name: cardEl.dataset.name, store: cardEl.dataset.store };
  search.confirming = "";
  search.draft = null;
  search.error = "";
  search.notice = `Filled in Add by hand below with ${cardEl.dataset.name} (${cardEl.dataset.store}) — pick a zone, then tap Add item.`;
  renderSearchStatus();
  (form.closest("section") || form).scrollIntoView({ behavior: "smooth", block: "start" });
}

// The Add item sheet opened with a fresh form: a pre-fill the last one held
// was discarded with it, so its "Filled in…" notice goes too.
export function forgetPrefill() {
  if (!search.prefilled) return;
  search.prefilled = null;
  search.notice = "";
}

// Called after the Add by hand form saved: if it saved the pre-filled candidate
// (same link), mark that card Added so it can't be added twice.
export function markPrefillAdded(savedUrl) {
  const p = search.prefilled;
  search.prefilled = null;
  if (!p || String(savedUrl || "").trim() !== p.url) return;
  search.resolved[p.key] = true;
  search.error = "";
  search.notice = `Added: ${p.name} (${p.store})`;
  renderSearch();
}

function toggleCandidateConfirm(cardEl) {
  const s = search;
  const key = candidateKey(cardEl.dataset.term, cardEl.dataset.url);
  if (s.confirming === key) {
    s.confirming = "";
    s.draft = null;
  } else {
    const cols = c();
    const existing = items().find((it) => it.id === Number(cardEl.dataset.idx));
    s.confirming = key;
    s.draft = existing
      ? {
          lugar: text(existing[cols.lugar]) === "-" ? defaultZone() : existing[cols.lugar],
          tenemos: Number(existing[cols.tenemos]) || 0,
          cantidad: Math.max(Number(existing[cols.cantidad]) || 0, 1),
        }
      : { lugar: defaultZone(), tenemos: 0, cantidad: 1 };
  }
  renderSearchResults();
}

// Confirm row → /select: fills the existing row's `super` + `buscador` and
// applies the staged zone and quantities.
export async function useCandidate(cardEl) {
  if (!cardEl) return;
  const s = search;
  const idxRaw = cardEl.dataset.idx;
  const refused = [...document.querySelectorAll(".candidate-confirm .settings-row-input")]
    .find((input) => readNumberRow(input) === undefined);
  if (refused) {
    refused.focus();
    return;
  }
  const d = s.draft || { lugar: defaultZone(), tenemos: 0, cantidad: 1 };
  const payload = {
    term: cardEl.dataset.term,
    store: cardEl.dataset.store,
    product_url: cardEl.dataset.url,
    name: cardEl.dataset.name,
    inventory_idx: idxRaw === "" ? null : Number(idxRaw),
    inventory_name: idxRaw === "" ? null : cardEl.dataset.inventoryName,
    lugar: String(d.lugar ?? ""),
    tenemos: Math.max(Number(d.tenemos) || 0, 0),
    cantidad: Math.max(Number(d.cantidad) || 0, 0),
  };
  const btn = cardEl.querySelector(".candidate-confirm-add");
  if (btn) { btn.disabled = true; btn.textContent = "Saving…"; }
  try {
    state.payload = await fetchJson("/api/product-search/select", jsonInit("POST", payload));
    s.resolved[candidateKey(payload.term, payload.product_url)] = true;
    s.confirming = "";
    s.draft = null;
    s.notice = `Updated: ${payload.name} (${payload.store}), zone ${payload.lugar || "none"} · ${payload.tenemos}/${payload.cantidad}`;
    renderSearch();
  } catch (err) {
    s.error = `Couldn't save: ${err.message}`;
    if (btn) { btn.disabled = false; btn.textContent = "Update item"; }
    renderSearchStatus();
  }
}

// The term box and the staged confirm-row fields live inside this module's
// state, so app.js's input delegation hands their edits straight here.
export function handleSearchInput(target) {
  if (target.id === "search-term") search.term = target.value;
  const field = target.dataset?.confirm;
  if (field && search.draft) search.draft[field] = target.value;
}
