// Pure presentation helpers: escaping, formatting, and the small markup
// fragments every view builds strings out of. Nothing here reads app state,
// so this module sits at the bottom of the graph and imports only vendored
// components.
import { switchEl } from "../_vendored/controls/switch/switch.js";
import { icon } from "../_vendored/shell/icons/icons.js";

// The fleet's one icon helper (vendored); re-exported so view modules keep a single import site.
export { icon };

export function text(value) {
  return value === null || value === undefined || value === "" ? "-" : String(value);
}

// Raw HTML escape: null/undefined become "", never the "-" placeholder. Use it
// for editable `value=` attributes, where a "-" would be posted back as data.
// `html()` is for read-only display text.
export function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

// A stored name (a zone is typed in lower case) as a header: sentence case, like every other header.
export function sentence(value) {
  const words = text(value);
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function html(value) {
  return esc(text(value));
}

// The one status chip (design.md "status chip"): one class, the tone in
// data-tone — neutral (a plain fact), accent (work in progress), attention
// (needs you soon) or danger (broken). Exceptions only: a normal state gets no
// chip, and success is never one. `title` carries the longer reason, if any.
export function chip(label, tone = "neutral", title = "") {
  return `<span class="status-chip" data-tone="${tone}"${title ? ` title="${esc(title)}"` : ""}>${esc(label)}</span>`;
}

// The fleet's borderless field rows (_vendored/controls/row-control). `label`
// and `control` are trusted markup; a run of rows sits in one rowGroup().
export function fieldRow(label, control, attrs = "") {
  return `<label class="settings-row row-control"${attrs}><span class="settings-row-label">${label}</span>${control}</label>`;
}

// `select` is a whole <select class="settings-row-select">.
export function pickRow(label, select, attrs = "") {
  return fieldRow(label, `${select}${icon("chevron-down", "settings-row-chevron")}`, attrs);
}

// A whole number of 0 or more that may not be left blank; bindNumberRow or
// readNumberRow (number-row.js) checks it. `errorId` is unique in the page.
export const COUNT_RULE = { min: 0, max: 99999, decimal: false };

export function numberRow(label, errorId, value, attrs = "", inputClass = "") {
  return fieldRow(label, `<span class="settings-row-number"><input class="settings-row-input ${inputClass}" type="text"
      inputmode="numeric" pattern="[0-9]*" data-min="${COUNT_RULE.min}" data-max="${COUNT_RULE.max}" value="${esc(value)}"
      aria-describedby="${esc(errorId)}" ${attrs}></span><span class="row-control-error" id="${esc(errorId)}" role="alert" hidden></span>`);
}

export function rowGroup(rows, attrs = "") {
  return `<div class="row-control-group" data-row-surface="edit"${attrs}>${rows}</div>`;
}

// A pick-from-a-list field with a "New…" escape hatch, for values that live in
// the sheet (zone, supermarket) so nobody types them on a phone. The
// named text input is the one source of truth the form posts; the <select>
// only fills it, and its row stays hidden until "New…" is chosen. A required
// input that is hidden would silently block submit, so `required` follows
// visibility.
const PICKER_NEW = "__new__";

export function pickerMarkup(name, caption, values, selected, newLabel) {
  const known = values.includes(selected) ? selected : (values[0] ?? PICKER_NEW);
  const options = values.map((v) => `<option value="${esc(v)}"${v === known ? " selected" : ""}>${html(v)}</option>`).join("")
    + `<option value="${PICKER_NEW}"${known === PICKER_NEW ? " selected" : ""}>${html(newLabel)}</option>`;
  const isNew = known === PICKER_NEW;
  const select = `<select class="settings-row-select" data-track="form.picker" aria-label="${esc(caption)}">${options}</select>`;
  const input = `<input class="row-control-input" name="${name}" value="${isNew ? "" : esc(known)}" placeholder="Name" aria-label="${esc(newLabel)}"${isNew ? " required" : ""} />`;
  return rowGroup(pickRow(caption, select) + fieldRow("New", input, isNew ? "" : " hidden"), " data-picker");
}

function showNewRow(input, isNew) {
  input.closest(".row-control").hidden = !isNew;
  input.required = isNew;
}

// Mirror the <select> into its text input: a listed value is copied in, "New…"
// empties the input and reveals it for typing.
export function syncPicker(picker) {
  const select = picker.querySelector("select");
  const input = picker.querySelector("input");
  const isNew = select.value === PICKER_NEW;
  showNewRow(input, isNew);
  input.value = isNew ? "" : select.value;
  if (isNew) input.focus();
}

// Programmatic fill (a product-search pick): select the matching option, or
// fall through to "New…" with the value typed in when the list doesn't have it.
export function setPickerValue(picker, value) {
  const select = picker.querySelector("select");
  const input = picker.querySelector("input");
  const match = [...select.options].find((o) => o.value === value && o.value !== PICKER_NEW);
  select.value = match ? match.value : PICKER_NEW;
  showNewRow(input, !match);
  input.value = value;
}

// String-building renderers can't attach listeners, so switches render as
// canonical vendored markup (switchEl → outerHTML) and one delegated click
// handler on .app flips them via setSwitch — the single write path.
export function switchMarkup(on, label, attrs = {}) {
  const btn = switchEl(on, { label });
  for (const [key, value] of Object.entries(attrs)) btn.setAttribute(key, value);
  return btn.outerHTML;
}

export function switchOn(selector) {
  return document.querySelector(selector)?.getAttribute("aria-checked") === "true";
}

// A day as the glance cards show it: "Tue 6 Oct".
export function shortDate(iso) {
  return new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
}

export function formatBytes(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}
