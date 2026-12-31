// The Orders rows of Shop's carts glance: was the order for each filled cart placed?
//
// The server records one pending order per store a fill put something in, clears it on
// the store's confirmation email and alerts past the deadline (GET /api/automation/fills
// `orders`, docs/shopping/order-watch.md). The state is the server's: nothing here
// compares a time to decide one.
import { html } from "../dom.js";
import { metaLine } from "../rows.js";

const STATUS = {
  pending: { label: "Pending", tone: "neutral" },
  confirmed: { label: "Confirmed", tone: "success" },
  overdue: { label: "Overdue", tone: "danger" },
  unknown: { label: "Unknown", tone: "attention" },
};
const CHANNEL_NAMES = { home: "home speakers", telegram: "Telegram" };

function clock(iso) {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

// One line under the row, for what needs a person: nothing while all is well.
function note(order) {
  if (order.state === "confirmed") return "";
  const failed = Object.entries(order.alert).filter(([, ok]) => !ok).map(([name]) => CHANNEL_NAMES[name] || name);
  const lines = [];
  if (order.mailbox_ok === false) lines.push("The orders mailbox cannot be read: see Settings, Gmail (orders).");
  if (failed.length) lines.push(`Alert not delivered: ${failed.join(" and ")}.`);
  // security-exempt: html() is esc() over the shown text, so the value is escaped
  return lines.map((line) => `<div class="panel-status warn">${html(line)}</div>`).join("");
}

function when(order) {
  if (order.state === "confirmed") return `email ${clock(order.confirmed_at)}`;
  return `due ${clock(order.deadline)}`;
}

function orderRow(order, label) {
  // security-exempt: html() is esc() over the shown text, so the value is escaped
  return `<li class="action-row" data-order-state="${html(order.state)}">
      <div class="action-row-main">
        <span class="action-row-title">${html(label) /* security-exempt: html() escapes */} order</span>
        ${metaLine({ text: `Cart filled ${clock(order.filled_at)}`, tail: when(order), status: STATUS[order.state] })}
        ${note(order)}
      </div>
    </li>`;
}

export function ordersMarkup(orders, storeLabel) {
  return orders.map((order) => orderRow(order, storeLabel(order.store))).join("");
}
