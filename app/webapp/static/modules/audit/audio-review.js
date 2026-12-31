// Audit → Voice's match review rows: "Needs you", the detected items by zone and
// the "Not mentioned" zero-list, drawn from one match result and the review's
// remembered choices. Pure markup; the view in audio.js owns the state.
import { c, items, state } from "../core.js";
import { esc, html, icon, sentence, switchMarkup, text, COUNT_RULE } from "../dom.js";
import { itemList, itemRow } from "../rows.js";

export function group(label, rows) {
  return `<section class="item-group" aria-label="${esc(label)}">
      <h3 class="overline item-group-head">${html(sentence(label))}</h3>
      ${itemList(rows)}
    </section>`;
}

function trail(markup) {
  return `<span class="action-row-trail">${markup}</span>`;
}

// What the match review reads from the payload, resolved once per render.
function matchContext(matches, picks) {
  const cols = c();
  const clamp = Number(state.payload.audio?.clamp ?? 5);
  const byId = new Map(items().map((item) => [item.id, item]));
  const matched = matches.items.filter((match) => byId.has(match.idx));
  const name = (item) => text(item[cols.comida]);

  // Mentions the speaker made that resolved to a row but carried no count —
  // either the LLM named the row or src/audit_resolve.py did. These
  // are *named* items: they get their own "type the count" row, and they must
  // never reach the zero-list below, which would zero what was just dictated.
  const matchedIdx = new Set(matched.map((m) => m.idx));
  const mentions = matches.unmatched_mentions || [];
  const needCount = mentions.filter((m) =>
    Number.isInteger(m.idx) && byId.has(m.idx) && !matchedIdx.has(m.idx),
  );
  const namedIdx = new Set([...matchedIdx, ...needCount.map((m) => m.idx)]);
  // Whatever is left really is unmatched — no row to apply to. Its row opens
  // Manual searching every zone for what was heard.
  const stillUnmatched = mentions.filter((m) => !Number.isInteger(m.idx) || !byId.has(m.idx));
  return { cols, picks, clamp, byId, matched, name, needCount, stillUnmatched, namedIdx, matches };
}

function needRowsMarkup({ cols, picks, byId, name, needCount, stillUnmatched }) {
  // "Needs you" comes first: typing a number *is* the accept on a count row —
  // an empty box leaves the row untouched, so a mention resolved wrongly costs
  // nothing.
  return needCount.map((m) => {
    const item = byId.get(m.idx);
    const heard = m.phrase && m.phrase.toLowerCase() !== name(item).toLowerCase() ? ` · heard “${m.phrase}”` : "";
    const value = picks.counts[m.idx] ?? (Number.isInteger(m.approx_count) ? m.approx_count : "");
    return itemRow({
      title: item[cols.comida],
      meta: `Count missing${heard}`,
      tail: `in stock ${Number(item[cols.tenemos]) || 0}`,
      trail: trail(`<span class="settings-row-number"><input class="settings-row-input" type="text" inputmode="numeric" pattern="[0-9]*"
        data-min="${COUNT_RULE.min}" data-max="${COUNT_RULE.max}" value="${esc(value)}" placeholder="?" aria-label="Count for ${esc(name(item))}"
        aria-describedby="count-error-${m.idx}" data-audio-count-idx="${m.idx}"></span>`),
      after: `<span class="row-control-error" id="count-error-${m.idx}" role="alert" hidden></span>`,
      className: "row-control",
      attrs: `data-id="${m.idx}"`,
    });
  }).concat(stillUnmatched.map((m) => itemRow({
    title: `“${m.phrase || "…"}”`,
    meta: m.note || "No item matched",
    trail: `<button type="button" class="icon-button action-row-verb action-row-trail voice-find" data-track="voice.find" data-action="audio-find" aria-label="Find “${esc(m.phrase)}” in Manual" title="Find “${esc(m.phrase)}” in Manual">${icon("search")}</button>`,
    attrs: `data-phrase="${esc(m.phrase)}"`,
    action: "audio-find",
  }))).join("");
}

function detectedGroups({ cols, picks, clamp, byId, matched, name }) {
  // Detected items, grouped by the zone the speaker was in (fall back to lugar).
  const byZone = {};
  matched.forEach((match) => {
    const zone = match.zone || byId.get(match.idx)[cols.lugar] || "—";
    (byZone[zone] ||= []).push(match);
  });
  const detectedRow = (match) => {
    const item = byId.get(match.idx);
    const current = Number(item[cols.tenemos]) || 0;
    const proposed = Math.min(Number(match.count) || 0, (Number(item[cols.cantidad]) || 0) + clamp);
    const listZone = match.zone && match.zone !== item[cols.lugar] ? `list: ${text(item[cols.lugar])}` : "";
    return itemRow({
      title: item[cols.comida],
      meta: [listZone, match.evidence].filter(Boolean).join(" · "),
      tail: `${current} → ${proposed}`,
      trail: trail(switchMarkup(picks.accept[match.idx] ?? true, `Accept ${name(item)}`, { "data-audio-idx": match.idx, "data-count": proposed })),
      attrs: `data-id="${match.idx}"`,
    });
  };
  return Object.keys(byZone).sort().map((zone) => group(zone, byZone[zone].map(detectedRow).join(""))).join("");
}

function unseenRowsMarkup({ cols, picks, name, namedIdx, matches }) {
  // "Not mentioned" — items in a walked zone with target>0 and current>0 that
  // the speaker didn't name. Tick to zero them.
  const zonesMentioned = new Set((matches.zones_mentioned || []).map((z) => String(z).toLowerCase().trim()));
  const unseen = items().filter((item) =>
    !namedIdx.has(item.id)
    && zonesMentioned.has(String(item[cols.lugar]).toLowerCase().trim())
    && Number(item[cols.cantidad]) > 0
    && Number(item[cols.tenemos]) > 0,
  );
  return unseen.map((item) => itemRow({
    title: item[cols.comida],
    meta: `Not mentioned · ${text(item[cols.lugar])}`,
    tail: `${Number(item[cols.tenemos])} → 0`,
    trail: trail(switchMarkup(picks.zero[item.id] ?? false, `Set ${name(item)} to zero`, { "data-audio-zero": item.id })),
    attrs: `data-id="${item.id}"`,
  })).join("");
}


// The review's three row groups for one match, and how many rows need the person.
export function reviewMarkup(matches, picks) {
  const ctx = matchContext(matches, picks);
  return {
    needRows: needRowsMarkup(ctx),
    zoneGroups: detectedGroups(ctx),
    unseenRows: unseenRowsMarkup(ctx),
    needYou: ctx.needCount.length + ctx.stillUnmatched.length,
  };
}
