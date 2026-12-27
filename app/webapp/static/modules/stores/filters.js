// Stores: the Prices view's one Filters & sort sheet (status, store, "Only items I buy", "Show all
// stores") and its trigger beside the search. Everything applies as it changes; the trigger's badge
// counts the controls off their default, so a narrowed list never looks like the whole one.
import { setSwitch } from "../../_vendored/controls/switch/switch.js";
import { state } from "../core.js";
import { esc, switchMarkup } from "../dom.js";
import { dialogShell } from "./dialog.js";
import { inScope, paintList, selectedStores, storesInUse } from "./list.js";
import { FILTERS, FILTER_KEY, SHOW_ALL_KEY, STORE_FILTER_KEY, TARGET_ONLY_KEY, currentStore, local, storeName, writeStored } from "./state.js";

const SHEET_ID = "stores-filters";

// All · Needs checking (n) · Checked (n)
function statusMarkup() {
  const counts = local.checks?.counts;
  const count = { needs: counts?.needs_checking, checked: counts?.checked };
  return `<div class="filters-group"><span class="filters-label" id="stores-status-label">Show</span>
    <div class="segmented stores-filter" role="group" aria-labelledby="stores-status-label">${FILTERS.map(([key, label]) => {
      const n = count[key];
      return `<button type="button" class="segmented-item" aria-pressed="${key === local.filter}" data-track="prices.filter" data-stores-filter="${key}">${label}${n !== undefined ? ` <span class="segmented-count">${n}</span>` : ""}</button>`;
    }).join("")}</div></div>`;
}

// One toggle per store the list buys from, with its item count over the whole list — or, with
// "Only items I buy" on, over the items bought, so the count matches the rows. Several can be on
// at once; none on = every store.
function storeMarkup() {
  const inUse = storesInUse();
  const counts = {};
  for (const item of (state.payload?.items || []).filter(inScope)) {
    const key = currentStore(item);
    if (key) counts[key] = (counts[key] || 0) + 1;
  }
  const selected = selectedStores(inUse);
  const keys = [...inUse].sort((a, b) => storeName(a).localeCompare(storeName(b)));
  if (!keys.length) return "";
  return `<div class="filters-group"><span class="filters-label" id="stores-store-label">Store</span>
    <div class="chip-group" role="group" aria-labelledby="stores-store-label">${keys.map((key) =>
      `<button type="button" class="chip" aria-pressed="${selected.includes(key)}" data-track="prices.store-pill" data-stores-store="${esc(key)}">${esc(storeName(key))} <span class="chip-count">${counts[key] || 0}</span></button>`,
    ).join("")}</div></div>`;
}

function viewMarkup() {
  return `<div class="filters-group">
    <div class="flag-row">${switchMarkup(local.targetOnly, "Only items I buy", { "data-stores-targetonly": "", "data-track": "prices.target-only" })}<span>Only items I buy (target above 0)</span></div>
    <div class="flag-row">${switchMarkup(local.showAll, "Show all stores", { "data-stores-showall": "", "data-track": "prices.show-all" })}<span>Show all stores, not only the ones in your list</span></div>
  </div>`;
}

// The controls off their default, as the trigger's name spells them out.
function activeLabels() {
  const active = [];
  // Until the checks are read the list shows every status, whatever is remembered.
  if (local.checks && local.filter !== "all") active.push(FILTERS.find(([key]) => key === local.filter)[1]);
  const stores = selectedStores();
  if (stores.length) active.push(`Store ${stores.map(storeName).join(" and ")}`);
  if (local.targetOnly) active.push("Only items I buy");
  if (local.showAll) active.push("Show all stores");
  return active;
}

function paintTrigger() {
  const button = document.querySelector("#stores-filters-open");
  if (!button) return;
  const active = activeLabels();
  const name = active.length ? `Filters & sort, ${active.length} active: ${active.join(", ")}` : "Filters & sort";
  button.setAttribute("aria-label", name);
  button.title = name;
  const badge = button.querySelector(".filters-count");
  badge.textContent = String(active.length);
  badge.hidden = !active.length;
}

// Repaint the trigger and, once built, the sheet's controls; a repaint keeps keyboard focus.
export function paintFilters() {
  paintTrigger();
  const host = document.querySelector(`#${SHEET_ID} .stores-dialog-body`);
  if (!host) return;
  const focused = host.contains(document.activeElement) ? document.activeElement : null;
  const attr = focused && ["data-stores-filter", "data-stores-store", "data-stores-targetonly", "data-stores-showall"]
    .find((name) => focused.hasAttribute(name));
  host.innerHTML = statusMarkup() + storeMarkup() + viewMarkup();
  if (attr) host.querySelector(`[${attr}="${CSS.escape(focused.getAttribute(attr))}"]`)?.focus();
}

function set(key, storageKey, value) {
  local[key] = value;
  writeStored(storageKey, value);
}

function onClick(event) {
  const status = event.target.closest("[data-stores-filter]");
  const store = event.target.closest("[data-stores-store]");
  // A tap on a switch's knob leaves event.target detached once setSwitch rebuilds it: resolve first.
  const toggle = event.target.closest('.toggle[role="switch"]');
  if (status) {
    set("filter", FILTER_KEY, status.dataset.storesFilter);
  } else if (store) {
    const key = store.dataset.storesStore;
    set("stores", STORE_FILTER_KEY, local.stores.includes(key) ? local.stores.filter((k) => k !== key) : [...local.stores, key]);
  } else if (toggle) {
    const on = toggle.getAttribute("aria-checked") !== "true";
    setSwitch(toggle, on);
    if (toggle.hasAttribute("data-stores-targetonly")) set("targetOnly", TARGET_ONLY_KEY, on);
    else set("showAll", SHOW_ALL_KEY, on);
  } else if (event.target.closest("[data-filters-clear]")) {
    set("filter", FILTER_KEY, "all");
    set("stores", STORE_FILTER_KEY, []);
    set("targetOnly", TARGET_ONLY_KEY, false);
    set("showAll", SHOW_ALL_KEY, false);
  } else {
    return;
  }
  paintFilters();
  paintList();
}

export function openFiltersSheet() {
  const dialog = dialogShell(SHEET_ID, "Filters & sort", "Done", (el) => {
    el.dataset.surface = "items.prices-filters";
    el.classList.add("filters-dialog");
    el.querySelector(".detail-actions").innerHTML = `
      <button type="button" class="button-surface" data-track="stores-filters.clear" data-filters-clear>Clear</button>
      <button type="button" class="button-primary" data-track="stores-filters.done" data-filters-done>Done</button>`;
    el.querySelector("[data-filters-done]").addEventListener("click", () => el.close());
    el.addEventListener("click", onClick);
  });
  paintFilters();
  dialog.showModal();
}
