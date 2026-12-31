// The Add item sheet: Items' list opens it from its Add item button.
// The store product search comes first (search.js renders into
// #product-search; a picked new product pre-fills the form below it), then
// adding by hand. The sheet's one primary submits that form with the same
// POST /api/items the retired Add item mode used. Esc or × discards.
//
// The sheet lives at <body> level like the item sheet, outside .app, so it
// carries its own listeners for the search and the form instead of app.js's
// delegation.
import { bindNumberRow, readNumberRow } from "../../_vendored/controls/row-control/number-row.js";
import { showToast } from "../../_vendored/surfaces/toast/toast.js";
import { fetchJson, jsonInit } from "../api.js";
import { defaultZone, render, state } from "../core.js";
import { icon, pickerMarkup, syncPicker, fieldRow, numberRow, rowGroup } from "../dom.js";
import {
  addCandidateAsNew,
  cancelProductSearch,
  forgetPrefill,
  handleSearchInput,
  markPrefillAdded,
  renderSearch,
  startProductSearch,
  toggleSearchRecording,
  useCandidate,
  useCandidateClick,
} from "./search.js";
import { dialogShell, setDialogStatus } from "../stores/dialog.js";

const SHEET_ID = "add-sheet";

// A text row: the wrapping <label> names the input.
const textRow = (caption, attrs) => fieldRow(caption, `<input class="row-control-input" autocomplete="off" ${attrs} />`);

function dialog() {
  return dialogShell(SHEET_ID, "Add item", "Add item", (shell) => {
    shell.dataset.surface = "items.add-sheet";
    shell.classList.add("add-sheet");
    const add = shell.querySelector(".detail-save-btn");
    add.type = "submit";
    add.setAttribute("form", "add-form");
    add.disabled = false;
    shell.addEventListener("click", onSheetClick);
    shell.addEventListener("input", (event) => handleSearchInput(event.target));
    shell.addEventListener("change", (event) => {
      if (event.target.matches("[data-picker] select")) syncPicker(event.target.closest("[data-picker]"));
    });
    shell.addEventListener("keydown", (event) => {
      if (event.target.id === "search-term" && event.key === "Enter") {
        event.preventDefault();
        startProductSearch();
      }
    });
    shell.addEventListener("submit", onSubmit);
    shell.addEventListener("close", () => document.querySelector("#items-add")?.focus());
  });
}

// The form, fresh on every open: what a closed sheet staged is gone.
function formMarkup() {
  const zones = state.payload.summary.zones;
  const stores = state.payload.summary.supermarkets;
  return `<section id="product-search" class="add-sheet-section" aria-label="Find a store product" data-surface="items.product-search"></section>
    <section class="add-sheet-section" aria-labelledby="add-by-hand-title">
      <h3 class="card-title" id="add-by-hand-title">${icon("pencil")}Add by hand</h3>
      <form id="add-form" class="form">
        ${rowGroup(textRow("Item", `name="comida" placeholder="Item name" required`))}
        ${pickerMarkup("super", "Supermarket", stores, stores[0], "New supermarket…")}
        ${pickerMarkup("lugar", "Zone", zones, defaultZone(), "New zone…")}
        ${rowGroup(numberRow("Target", "add-target-error", 0, `name="cantidad"`)
          + numberRow("In stock", "add-stock-error", 0, `name="tenemos"`)
          + textRow("Units per pack", `name="units_per_pack" inputmode="decimal" placeholder="1"`)
          + textRow("URL", `name="buscador" placeholder="https://…" inputmode="url" spellcheck="false"`))}
      </form>
    </section>`;
}

export function openAddSheet() {
  const d = dialog();
  d.querySelector(".stores-dialog-body").innerHTML = formMarkup();
  setDialogStatus(d, "");
  forgetPrefill();
  for (const input of d.querySelectorAll("#add-form .settings-row-input")) bindNumberRow(input, () => {});
  d.showModal();
  renderSearch();
}

async function onSheetClick(event) {
  // Buttons carry inline sprite icons, so the click target can be the <svg>
  // — resolve the owning button before dispatching on id.
  const button = event.target.closest("button");
  if (!button) return;
  if (button.id === "search-record") await toggleSearchRecording(button);
  if (button.id === "search-run") await startProductSearch();
  if (button.id === "search-cancel") await cancelProductSearch();
  const card = button.closest(".candidate");
  if (button.dataset.action === "search-use") useCandidateClick(card);
  if (button.dataset.action === "search-confirm") await useCandidate(card);
  if (button.dataset.action === "search-add-new") addCandidateAsNew(card);
}

async function onSubmit(event) {
  event.preventDefault();
  if (!event.target.matches("#add-form")) return;
  const d = dialog();
  const button = d.querySelector(".detail-save-btn");
  const data = Object.fromEntries(new FormData(event.target).entries());
  for (const name of ["cantidad", "tenemos"]) {
    const n = readNumberRow(event.target.elements[name]);
    if (n === undefined) {
      event.target.elements[name].focus();
      return;
    }
    data[name] = n;
  }
  const perPack = Number(String(data.units_per_pack).trim().replace(",", "."));
  if (String(data.units_per_pack).trim() && !(perPack > 0)) {
    setDialogStatus(d, "Units per pack must be a number above 0, or empty.");
    return;
  }
  data.units_per_pack = String(data.units_per_pack).trim() ? perPack : null;
  button.disabled = true;
  setDialogStatus(d, "");
  try {
    state.payload = await fetchJson("/api/items", jsonInit("POST", data));
  } catch (error) {
    // e.g. 423 — the spreadsheet is open in Excel; the server's hint says so.
    setDialogStatus(d, error.message);
    return;
  } finally {
    button.disabled = false;
  }
  markPrefillAdded(data.buscador); // a product-search pick that filled this form → Added
  d.close();
  render();
  showToast(`${data.comida} added`);
}
