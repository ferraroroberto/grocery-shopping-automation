// The one item row: every list that shows an inventory item draws it
// here, on the vendored action-row (design.md "action-row", "One renderer").
// A row is an optional leading check, the name with one muted line, and one
// trailing item — a stepper, a value or a link. Tapping the row opens the
// item (app.js "open-item"), the hook the item sheet plugs into. Pure markup:
// nothing here reads app state.
import { chip, esc, html, icon } from "./dom.js";
import { safeUrl } from "../_vendored/data/safe-link/safe-link.js";

// The split meta line of the vendored action-row ("The split meta"): the words
// truncate on one line, the `tail` figure (a count, a quantity, a change) sits
// whole beside them, and a status chip follows outside both. Empty when there
// is nothing to say.
export function metaLine({ text = "", tail = "", status = null }) {
  if (!text && !tail && !status) return "";
  const figure = tail ? `<span class="action-row-meta-tail">${esc(tail)}</span>` : "";
  const flag = status ? chip(status.label, status.tone, status.title) : "";
  return `<span class="action-row-meta"><span class="action-row-meta-text">${esc(text)}</span>${figure}${flag}</span>`;
}

// `meta`: the words of the muted line; `tail`: the figure that must stay
// whole beside them. `lead`: { pressed, action, label } for the leading check
// (an item got), or null. `chip`: { label, tone, title? } closing the meta
// line, for an exception only. `trail`: the markup of the one trailing item
// (stepper(), rowValue(), rowLink(), a picker). `attrs`: the row's data-*
// hooks. `open: false` keeps the row inert (a free-text quick-add has no item
// to open). Optional, for Prices: `page`, the item sheet page a row tap
// opens; `className`, an extra class on the row; `after`, a full-width line
// under the row (the store reference pills). Optional, for Audit's "Needs
// you": `action`, what a row tap does instead of opening the item sheet.
export function itemRow({ title, meta = "", tail = "", chip: status = null, lead = null, trail = "", attrs = "", open = true, struck = false, page = "", className = "", after = "", action = "open-item" }) {
  // security-exempt: html() is esc() over the shown text, so the value is escaped
  const name = struck ? `<s>${html(title)}</s>` : html(title);
  const body = `<span class="action-row-title">${name}</span>${metaLine({ text: meta, tail, status })}`;
  const main = open
    // dynamic-id-exempt: `action` is one of the fixed row actions dispatched by app.js (open-item, audio-find, ...)
    ? `<button type="button" class="action-row-main" data-track="row.${action}" data-action="${action}"${page ? ` data-sheet-page="${page}"` : ""}${action === "open-item" ? ' aria-haspopup="dialog"' : ""}>${body}</button>`
    : `<div class="action-row-main">${body}</div>`;
  const check = lead
    // dynamic-id-exempt: `lead.action` is one of the fixed row actions dispatched by app.js
    ? `<button type="button" class="icon-button action-row-check" data-track="row.${lead.action}" data-action="${lead.action}" aria-pressed="${lead.pressed}" aria-label="${esc(lead.label)}">
        ${icon("circle", "action-row-check-off")}${icon("circle-check", "action-row-check-on")}
      </button>`
    : "";
  return `<li class="action-row item-row${className ? ` ${className}` : ""}" ${attrs}>${check}${main}${trail}${after}</li>`;
}

// The list the rows sit in: a full-bleed action-list card, or bare rows when
// the host is already a card (a disclosure body).
export function itemList(rows, { bare = false } = {}) {
  const list = `<ul class="action-rows">${rows}</ul>`;
  return bare ? list : `<div class="card action-list">${list}</div>`;
}

// The one stepper: − value +, each button a real 44px target, sized so
// the row's name keeps its width (design-review J-01/J-10). `kind` is
// "current" (in stock) or "target"; the actions are app.js's mutate hooks.
const STEPPER_LABEL = { current: "in stock", target: "target" };

export function stepper(kind, value, name) {
  const label = STEPPER_LABEL[kind];
  // dynamic-id-exempt: `kind` is one of the two STEPPER_LABEL keys (current, target)
  const step = (dir, verb) => `<button type="button" class="icon-button" data-track="row.${kind}-${dir}" data-action="${kind}-${dir}" aria-label="${verb} ${label}" title="${verb} ${label}">${icon(dir)}</button>`;
  return `<div class="stepper action-row-trail" role="group" aria-label="${esc(`${name}: ${label}`)}">
    ${step("minus", "Decrease")}
    <output class="stepper-value">${esc(value)}</output>
    ${step("plus", "Increase")}
  </div>`;
}

// What a row still needs: the counted shortfall, and for an item sold in packs
// the packs the cart run will buy for it ("14 units → 3 packs").
export function buyText(item, cols) {
  const units = Number(item[cols.comprar]) || 0;
  const perPack = Number(item.units_per_pack) || 0;
  if (!perPack || perPack === 1 || units <= 0) return String(units);
  const packs = Number(item.packs) || 0;
  return `${units} ${units === 1 ? "unit" : "units"} → ${packs} ${packs === 1 ? "pack" : "packs"}`;
}

// A read-only trailing figure (a count, a stock/target pair).
export function rowValue(value) {
  return `<span class="action-row-trail action-row-value">${esc(value)}</span>`;
}

// A trailing link out (a product page), opened in a new tab.
export function rowLink(url, label, glyph = "external-link") {
  return `<a class="icon-button action-row-trail" href="${esc(safeUrl(url))}" target="_blank" rel="noopener noreferrer" aria-label="${esc(label)}" title="${esc(label)}">${icon(glyph)}</a>`;
}
