// Items → Prices: every item's
// per-store product links, a what-if store picker, and the monthly cost
// simulator priced from the latest
// supermarket-benchmark run. Picks are a local what-if — nothing is written to
// the spreadsheet until the Review & apply dialog posts them.
//
// The glance card leads: the monthly cost, its delta and the one
// action; its footer row opens the Benchmark sheet (the run's status, the
// plan actions, the cost breakdown). The per-item review: a row tap
// opens the item sheet on its Stores & prices page — every store's
// product / pack / price with your overrides beside the benchmark's values,
// and the server-side Checked mark; its Quantity check page has the quantity
// maths in real units — and the list filters to the items that still need
// checking.
//
// The view is split across this folder: state (shared what-if state + helpers), simulator
// (loading + the glance card), benchmark (the Benchmark sheet), list (rows), filters (the Filters & sort sheet), actions
// (import / plan / copy), dialog + dialogs (apply / baseline), review (the item sheet's two store
// pages). This file is the facade app.js imports and owns the pane render + event delegation.
import { emptyStateEl } from "../../_vendored/surfaces/empty-state/empty-state.js";
import { activePaneBody, render, state } from "../core.js";
import { icon } from "../dom.js";
import { copySteps, importLatest, loadRecommended, resetPicks } from "./actions.js";
import { openBenchmarkSheet, reviewValue } from "./benchmark.js";
import { openApplyReview, openSetBaselineConfirm, resetBaseline } from "./dialogs.js";
import { openFiltersSheet, paintFilters } from "./filters.js";
import { paintList, repaintRow } from "./list.js";
import { loadChecks, loadMeta, paintActions, paintSim, scheduleSimulate } from "./simulator.js";
import { FREQ_KEY, local, setPick, writeStored } from "./state.js";

export function renderStores() {
  const body = activePaneBody();
  if (local.metaState === "idle") loadMeta();
  if (!local.meta) {
    const failed = local.metaState === "error";
    const block = emptyStateEl(failed ? "circle-alert" : "refresh-cw",
      failed ? "Store data unavailable." : "Reading store links…",
      failed ? { actionLabel: "Retry", onAction: () => { local.metaState = "idle"; render(); } } : undefined);
    block.dataset.state = failed ? "error" : "loading";
    body.replaceChildren(block);
    return;
  }
  body.innerHTML = `
    <section id="stores-sim" class="card stores-glance" data-surface="items.prices-glance"></section>
    <section class="card stores-list-card">
      <div class="card-head">
        <h2 class="card-title">${icon("package")}Items</h2>
        <span class="card-head-meta" id="stores-list-count"></span>
      </div>
      <div class="stores-filter-row">
        <div id="stores-search-slot"></div>
        <button type="button" id="stores-filters-open" class="icon-button filters-btn" data-track="prices.filters-open" data-stores-action="filters" aria-haspopup="dialog">${icon("sliders-horizontal")}<span class="filters-count" aria-hidden="true" hidden></span></button>
      </div>
      <ul id="stores-list" class="action-rows store-rows"></ul>
    </section>`;
  paintSim();
  paintFilters();
  paintList();
  if (!local.sim && local.simState !== "empty") scheduleSimulate(0);
}

// Wired from app.js on .app; only acts on this view's own data-* hooks. The
// dialogs live at <body> level and carry their own listeners.
export async function onStoresClick(event) {
  if (state.mode !== "stores") return;
  const freq = event.target.closest("[data-stores-freq]");
  if (freq) {
    local.frequency = freq.dataset.storesFreq;
    writeStored(FREQ_KEY, local.frequency);
    document.querySelectorAll("[data-stores-freq]").forEach((b) => b.setAttribute("aria-pressed", String(b === freq)));
    scheduleSimulate();
    return;
  }
  const button = event.target.closest("[data-stores-action]");
  if (button) await runStoresAction(button);
}

// The view's one dispatcher for its data-stores-action buttons — the pane's
// (delegated from app.js) and the Benchmark sheet's (its own listener).
export async function runStoresAction(button) {
  const action = button.dataset.storesAction;
  if (action === "benchmark") openBenchmarkSheet();
  if (action === "filters") openFiltersSheet();
  if (action === "import") await importLatest(button);
  if (action === "copy-steps") await copySteps(button);
  if (action === "recommended") await loadRecommended();
  if (action === "reset") resetPicks();
  if (action === "review") await openApplyReview();
  if (action === "retry-sim") scheduleSimulate(0);
  if (action === "set-baseline") openSetBaselineConfirm();
  if (action === "reset-baseline") await resetBaseline();
}

// Search-only repaint: a keystroke in the shared search box must not
// rebuild the whole Stores pane — the Monthly cost card, the simulator call
// and the toolbar re-home all stay untouched. Just refilter the rows and the
// "N items · M with links" count.
export function repaintStoresList() {
  paintList();
}

// For Items' page header: what still needs checking, once the review
// state has been read; loadStoresChecks() reads it the first time Items opens.
export function storesNeedsChecking() {
  return local.checks?.counts?.needs_checking || 0;
}

export function loadStoresChecks() {
  if (!local.checks) loadChecks();
}

// For Home's Prices row: the next review only — the cost and the
// what-if stay on the Prices glance ("one home per fact"). A dash until
// the run status has been read; a failed read is retried on the next visit.
export function loadPricesReview() {
  if (local.metaState === "idle" || local.metaState === "error") loadMeta();
}

export function pricesReviewValue() {
  return local.meta ? reviewValue() : { text: "–" };
}

export function onStoresChange(event) {
  if (state.mode !== "stores" || !event.target.matches("[data-stores-pick]")) return;
  const id = Number(event.target.closest("[data-id]").dataset.id);
  setPick(id, event.target.value);
  repaintRow(id);
  paintActions();
  scheduleSimulate();
}
