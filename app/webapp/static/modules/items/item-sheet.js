// The item sheet: one home for an item's facts, opened from every row
// that shows an item (design.md "editor modal", the detail sheet). The main
// page holds the in-stock and target steppers, then link rows (design.md
// "settings group": glyph, label, muted value, chevron) to pages of the same
// sheet — Zone, Store, Buy link, Fallback if short, Stores & prices, Quantity
// check, Name — and
// Delete as the in-body danger action behind the confirm sheet.
//
// The item's own cells are staged (design.md "dense collection"): Save is the
// one persistence boundary, posting the whole row exactly as the old Edit item
// form did, and Esc or × discards. The two store pages (stores/review.js) keep
// their per-store saves, which write at once as before.
import { showToast } from "../../_vendored/surfaces/toast/toast.js";
import { fetchJson, itemUrl, jsonInit } from "../api.js";
import { confirmSheet } from "../confirm.js";
import { c, render, state } from "../core.js";
import { esc, icon, pickerMarkup, syncPicker, text } from "../dom.js";
import { rowLink, stepper } from "../rows.js";
import { fallbackSummary, onFallbackClick, onFallbackSubmit, paintFallbackPage } from "./fallback.js";
import { dialogShell, setDialogStatus } from "../stores/dialog.js";
import { paintList } from "../stores/list.js";
import { afterReviewChange, closeReview, onReviewClick, onReviewSubmit, openReview, paintQuantity, reviewSummary } from "../stores/review.js";
import { itemById, storeName } from "../stores/state.js";
import { safeUrl } from "../../_vendored/data/safe-link/safe-link.js";

const SHEET_ID = "item-sheet";

// The cells Save posts: PUT /api/items/{id} takes the whole row.
const FIELDS = ["comida", "lugar", "super", "buscador", "cantidad", "tenemos", "units_per_pack"];
const NUMBERS = new Set(["cantidad", "tenemos"]);
const STEPPER_FIELD = { current: "tenemos", target: "cantidad" };

// The link rows, in the spec's order; Name is last, as in the fleet's
// other sheets, since it keeps the old Edit item's rename reachable.
const PAGES = [
  { page: "zone", glyph: "map-pin", label: "Zone" },
  { page: "store", glyph: "store", label: "Store" },
  { page: "link", glyph: "link", label: "Buy link" },
  { page: "pack", glyph: "package", label: "Units per pack" },
  { page: "fallback", glyph: "package", label: "Fallback if short" },
  { page: "prices", glyph: "tag", label: "Stores & prices" },
  { page: "quantity", glyph: "scale", label: "Quantity check" },
  { page: "name", glyph: "pencil", label: "Name" },
];
const PAGE_TITLE = Object.fromEntries(PAGES.map(({ page, label }) => [page, label]));

// `name` is the item as opened: a reload under the open sheet must not
// re-aim its writes at whatever row now holds this id.
const sheet = { id: null, name: "", page: "main", draft: {} };

function item() {
  return itemById(sheet.id);
}

// A cell as the spreadsheet holds it now — read from the latest payload, so a
// store page's own save (a new list-store link moves the buy link) is seen.
// `units_per_pack` is not one of the configured spreadsheet columns, so its record
// key is the field name itself.
function saved(field) {
  const raw = item()?.[c()[field] ?? field];
  return NUMBERS.has(field) ? Number(raw) || 0 : String(raw ?? "");
}

function value(field) {
  return field in sheet.draft ? sheet.draft[field] : saved(field);
}

function setDraft(field, next) {
  sheet.draft[field] = next;
  paintValues();
}

function changed() {
  return FIELDS.some((field) => field in sheet.draft && sheet.draft[field] !== saved(field));
}

function dialog() {
  return dialogShell(SHEET_ID, "", "Save", (shell) => {
    shell.dataset.surface = "items.item-sheet";
    shell.classList.add("item-sheet");
    shell.querySelector(".detail-header").insertAdjacentHTML("afterbegin",
      `<button type="button" class="icon-button detail-close item-sheet-back" aria-label="Back" data-track="item.back" data-sheet-back hidden>${icon("chevron-left")}</button>`);
    shell.querySelector(".stores-dialog-body").innerHTML = pagesMarkup();
    shell.querySelector(".detail-save-btn").addEventListener("click", save);
    shell.addEventListener("click", onSheetClick);
    shell.addEventListener("input", onSheetInput);
    shell.addEventListener("change", onSheetChange);
    shell.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!onFallbackSubmit(event, shell, sheet, afterFallbackWrite)) onReviewSubmit(event);
    });
    shell.addEventListener("close", onSheetClose);
  });
}

function pagesMarkup() {
  const links = PAGES.map(({ page, glyph, label }) => `<li class="action-row">
      <button type="button" class="action-row-main sheet-link" data-track="item.page" data-page-to="${page}">
        ${icon(glyph, "sheet-link-icon")}
        <span class="action-row-title">${label}</span>
        <span class="sheet-link-value" data-link-value="${page}"></span>
        ${icon("chevron-right", "sheet-link-chevron")}
      </button>${page === "link" ? "<span data-open-link-row></span>" : ""}
    </li>`).join("");
  return `<div class="item-sheet-page" data-page="main">
      <div class="item-sheet-qty" data-sheet-qty="tenemos"><span class="item-sheet-label">In stock</span></div>
      <div class="item-sheet-qty" data-sheet-qty="cantidad"><span class="item-sheet-label">Target</span></div>
      <ul class="action-rows item-sheet-links">${links}</ul>
      <button type="button" class="button-tint danger item-sheet-delete" data-track="item.delete" data-sheet-delete>${icon("trash-2")}Delete item</button>
    </div>
    <div class="item-sheet-page" data-page="zone" data-surface="items.item-sheet-zone" hidden></div>
    <div class="item-sheet-page" data-page="store" data-surface="items.item-sheet-store" hidden></div>
    <div class="item-sheet-page" data-page="link" data-surface="items.item-sheet-link" hidden></div>
    <div class="item-sheet-page" data-page="pack" data-surface="items.item-sheet-pack" hidden></div>
    <div class="item-sheet-page" data-page="fallback" data-surface="items.item-sheet-fallback" hidden></div>
    <div class="item-sheet-page" data-page="name" data-surface="items.item-sheet-name" hidden></div>
    <div class="item-sheet-page" data-page="quantity" data-surface="items.item-sheet-quantity" hidden></div>
    <div class="item-sheet-page" data-page="prices" data-surface="items.item-sheet-prices" hidden></div>`;
}

// The four field pages, filled from the sheet's values each time it opens.
// Zone and Store are the Add item pickers: the sheet's values, plus a
// "New…" escape for a first-time one.
function paintFieldPages() {
  const d = dialog();
  const summary = state.payload.summary;
  const options = (list, current) => [...new Set([...list, current].filter(Boolean))];
  d.querySelector('[data-page="zone"]').innerHTML =
    pickerMarkup("lugar", "Zone", options(summary.zones, value("lugar")), value("lugar"), "New zone…");
  d.querySelector('[data-page="store"]').innerHTML =
    pickerMarkup("super", "Store", options(summary.supermarkets, value("super")), value("super"), "New store…");
  d.querySelector('[data-page="link"]').innerHTML = `<label class="field-label">Buy link
      <input class="field" name="buscador" value="${esc(value("buscador"))}" placeholder="https://…"
             inputmode="url" autocomplete="off" spellcheck="false" data-sheet-field="buscador">
    </label>
    <span data-open-link-page></span>`;
  d.querySelector('[data-page="pack"]').innerHTML = `<label class="field-label">Units per pack
      <input class="field" name="units_per_pack" value="${esc(value("units_per_pack"))}" placeholder="1" inputmode="decimal"
             autocomplete="off" data-sheet-field="units_per_pack">
    </label>
    <p class="hint">How many of the units you count one store pack holds (a 1 kg bag of apples is about 5). The cart buys whole packs, rounded up. Leave empty for 1.</p>`;
  d.querySelector('[data-page="name"]').innerHTML = `<label class="field-label">Name
      <input class="field" name="comida" value="${esc(value("comida"))}" autocomplete="off" data-sheet-field="comida" required>
    </label>`;
}

function paintSteppers() {
  const d = dialog();
  const name = text(value("comida"));
  for (const [kind, field] of Object.entries(STEPPER_FIELD)) {
    const row = d.querySelector(`[data-sheet-qty="${field}"]`);
    row.querySelector(".stepper")?.remove();
    row.insertAdjacentHTML("beforeend", stepper(kind, value(field), name));
  }
}

function buyLinkValue() {
  const url = value("buscador").trim();
  if (!url) return { text: "No link", tone: "attention" };
  try {
    return { text: new URL(url).hostname.replace(/^www\./, "") };
  } catch (_) {
    return { text: url }; // a plain search term, as some rows hold
  }
}

// The buy link as a page to open: only a real http(s) URL qualifies — a blank
// cell or a plain search term (some rows hold one) has nothing to open.
function openableUrl(raw) {
  try {
    const url = new URL(raw.trim());
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
  } catch (_) {
    return "";
  }
}

// The two ways out to the product page, repainted with the field: a trailing
// icon beside the Buy link row (its own target, apart from the row's tap that
// edits the link) and an Open link action on the link page.
function paintOpenLink(d) {
  const url = openableUrl(value("buscador"));
  const name = text(value("comida"));
  d.querySelector("[data-open-link-row]").outerHTML = url
    ? rowLink(url, `Open buy link for ${name}`).replace("<a ", "<a data-open-link-row ")
    : "<span data-open-link-row></span>";
  d.querySelector("[data-open-link-page]").outerHTML = url
    ? `<a class="button-tint" data-open-link-page href="${esc(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${icon("external-link")}Open link</a>`
    : "<span data-open-link-page></span>";
}

// Everything that shows a value: the steppers' figures, each link row's muted
// value, the title, and whether there is anything to Save.
function paintValues() {
  const d = dialog();
  for (const field of Object.values(STEPPER_FIELD)) {
    const output = d.querySelector(`[data-sheet-qty="${field}"] .stepper-value`);
    if (output) output.textContent = value(field);
  }
  const review = reviewSummary();
  const values = {
    zone: { text: value("lugar") },
    store: { text: storeName(value("super").trim().toLowerCase()) },
    link: buyLinkValue(),
    pack: { text: value("units_per_pack").trim() ? `${value("units_per_pack").trim()} per pack` : "Not set" },
    fallback: fallbackSummary(item()),
    prices: review.prices,
    quantity: review.quantity,
    name: { text: value("comida") },
  };
  for (const [page, { text: label, tone }] of Object.entries(values)) {
    const node = d.querySelector(`[data-link-value="${page}"]`);
    node.textContent = label;
    if (tone) node.dataset.tone = tone;
    else delete node.dataset.tone;
  }
  paintOpenLink(d);
  paintTitle();
  d.querySelector(".detail-save-btn").disabled = !changed();
}

function paintTitle() {
  const d = dialog();
  const title = d.querySelector(`#${SHEET_ID}-title`);
  const isName = sheet.page === "main";
  title.textContent = isName ? text(value("comida")) : PAGE_TITLE[sheet.page];
  // The main page's title is the item's own name, not an app label, so TYPE-06 skips it.
  title.toggleAttribute("data-user-content", isName);
}

// One page at a time (home-automation's unit sheet): a link row opens
// its page, whose header then names it and carries Back.
function showPage(page) {
  const d = dialog();
  sheet.page = page;
  d.dataset.page = page;
  d.querySelectorAll(".item-sheet-page").forEach((node) => { node.hidden = node.dataset.page !== page; });
  d.querySelector("[data-sheet-back]").hidden = page === "main";
  if (page === "quantity") paintQuantity();
  paintTitle();
}

function openPage(page) {
  showPage(page);
  const d = dialog();
  (d.querySelector(`[data-page="${page}"] :is(input:not([hidden]), select)`) || d.querySelector("[data-sheet-back]")).focus();
}

function backToMain() {
  const from = sheet.page;
  showPage("main");
  dialog().querySelector(`[data-page-to="${from}"]`)?.focus();
}

// Open the sheet on an item, on its main page or straight onto one of its
// pages (the Stores list's pencil opens Stores & prices).
export async function openItemSheet(id, page = "main") {
  if (!itemById(id)) return;
  const d = dialog();
  sheet.id = id;
  sheet.name = item()[c().comida];
  sheet.draft = {};
  setDialogStatus(d, "");
  paintFieldPages();
  paintSteppers();
  paintFallbackPage(d, item());
  showPage(page);
  if (!d.open) d.showModal();
  if (page !== "main") openPage(page);
  await openReview(id, { dialog: d, name: sheet.name, value, setDraft, onDetail: paintValues });
  // The store picker needs the registry names openReview just made sure of.
  if (sheet.id === id && !d.querySelector("[data-fallback-form]")?.hasAttribute("data-touched")) paintFallbackPage(d, item());
}

// A fallback write replaced the payload: repaint its page and the link row's value.
function afterFallbackWrite() {
  paintFallbackPage(dialog(), item());
  paintValues();
}

async function onSheetClick(event) {
  if (await onReviewClick(event)) return;
  const target = event.target;
  if (onFallbackClick(event, dialog(), sheet, afterFallbackWrite)) return;
  const to = target.closest("[data-page-to]");
  if (to) {
    openPage(to.dataset.pageTo);
    return;
  }
  if (target.closest("[data-sheet-back]")) {
    backToMain();
    return;
  }
  if (target.closest("[data-sheet-delete]")) {
    await remove();
    return;
  }
  const action = target.closest(".stepper [data-action]")?.dataset.action;
  if (action) {
    const [kind, step] = action.split("-");
    const field = STEPPER_FIELD[kind];
    setDraft(field, Math.max(0, value(field) + (step === "plus" ? 1 : -1)));
  }
}

function onSheetInput(event) {
  event.target.closest("[data-fallback-form]")?.setAttribute("data-touched", "");
  const field = event.target.dataset.sheetField || event.target.closest("[data-picker]")?.querySelector("input[name]")?.name;
  if (field && event.target.matches("input")) setDraft(field, event.target.value);
}

function onSheetChange(event) {
  const picker = event.target.closest("[data-picker]");
  if (!picker || !event.target.matches("select")) return;
  syncPicker(picker);
  const input = picker.querySelector("input[name]");
  setDraft(input.name, input.value);
}

// The typed units per pack: a positive number (a comma decimal is fine), null
// when empty, NaN when it is neither.
function parseUnitsPerPack(raw) {
  const typed = String(raw).trim().replace(",", ".");
  if (!typed) return null;
  const number = Number(typed);
  return Number.isFinite(number) && number > 0 ? number : Number.NaN;
}

async function save() {
  const d = dialog();
  const button = d.querySelector(".detail-save-btn");
  const row = Object.fromEntries(FIELDS.map((field) => [field, value(field)]));
  for (const [field, label] of [["comida", "Name"], ["lugar", "Zone"], ["super", "Store"]]) {
    if (!String(row[field]).trim()) {
      setDialogStatus(d, `${label} can't be empty.`);
      openPage(field === "comida" ? "name" : field === "lugar" ? "zone" : "store");
      return;
    }
  }
  const perPack = parseUnitsPerPack(row.units_per_pack);
  if (Number.isNaN(perPack)) {
    setDialogStatus(d, "Units per pack must be a number above 0, or empty.");
    openPage("pack");
    return;
  }
  row.units_per_pack = perPack;
  button.disabled = true;
  setDialogStatus(d, "");
  try {
    state.payload = await fetchJson(itemUrl(sheet.id, sheet.name), jsonInit("PUT", row));
    sheet.draft = {};
    d.close();
    showToast("Saved");
    // A target moving to or from 0 moves the item in or out of the what-if.
    afterReviewChange();
  } catch (error) {
    // e.g. 423 — the spreadsheet is open in Excel; the server's hint says so.
    setDialogStatus(d, error.message);
    button.disabled = !changed();
  }
}

async function remove() {
  const d = dialog();
  const name = text(saved("comida"));
  const yes = await confirmSheet({
    title: "Delete item?",
    message: `${name} is removed from the spreadsheet. This cannot be undone.`,
    confirmLabel: "Delete",
    danger: true,
  });
  if (!yes) return;
  setDialogStatus(d, "");
  try {
    state.payload = await fetchJson(itemUrl(sheet.id, sheet.name), { method: "DELETE" });
    sheet.draft = {};
    d.close();
    showToast(`${name} deleted`);
    afterReviewChange();
  } catch (error) {
    setDialogStatus(d, error.message);
  }
}

// Esc, × and Save all close here. A staged change not saved is dropped; the
// list behind repaints (a store page may have saved), and focus goes back to
// the row that opened the sheet — a repaint may have replaced it.
function onSheetClose() {
  const id = sheet.id;
  sheet.draft = {};
  closeReview();
  showPage("main");
  if (state.mode === "stores") paintList();
  else render();
  document.querySelector(`.item-row[data-id="${id}"] .action-row-main`)?.focus();
}
