# Order watch

Filling a cart leaves the last step to a person: reviewing the store's cart and placing the order. The order watch checks that this happened, by the store's confirmation email, and raises an urgent alert when it did not.

## How an order is followed

1. A live cart run that put something in a store's cart records one pending order for that store when it ends, with a deadline: the end of the run plus the wait. The wait is **Settings → Email watch → Orders** (default 1 hour, `poller.order_wait_minutes` in `config/gmail_config.json`) and applies from the next fill. A dry run, or a store whose cart got nothing, records none.
2. The app's email poller looks in the orders mailbox: every 10 minutes at first, every 2 minutes in the last 15 before the deadline, and once more at the deadline.
3. A confirmation that arrived after the run ended clears the order. An older one does not.
4. With none by the deadline, one alert goes out on the home speakers and one on Telegram.
5. After the alert the poller keeps looking every 15 minutes for a day, so an order placed late still turns to confirmed. The alert is not repeated.

Filling the same store's cart again replaces its unconfirmed order with a new one and a new deadline.

The watch runs in the tray-launched app only, like the email poller, and does not depend on the **Poll automatically** switch: that switch is about dropped items.

## States

`src/automation/orders/order_watch.py` declares `OrderState`, and `order_state` is the only function that derives it.

| State | Meaning |
|---|---|
| `pending` | Before the deadline, no confirmation yet. |
| `confirmed` | The store's confirmation arrived after the cart was filled. |
| `overdue` | Past the deadline: the mailbox was read since, and holds no confirmation. |
| `unknown` | Past the deadline: the mailbox could not be read. It alerts too, after five minutes of retries. |

Shop's **Carts** card shows each store's latest order for three days.

## What counts as a confirmation

An email from the store's own domain (`STORE_DOMAINS`) whose subject says an order was confirmed or received, in Spanish, Catalan or English. "Prepared" and "delivered" do not count, because they can be about an earlier order. Only headers are read, never a body, and nothing in the mailbox is changed.

The rule errs toward a false alarm: a confirmation it does not recognise leaves the order overdue. The wordings checked against real emails are Ametller's *"Comanda confirmada!"*, Carrefour's *"Hemos recibido tu pedido"* and Mercadona's *"Confirmed order in Mercadona"*. If a placed order still alerts, extend `_PLACED`.

## The orders mailbox

It has its own read-only token, because the orders can be placed from another person's account: see [Connecting to Google](../running/configuration.md#connecting-to-google). It never falls back to the app's own mailbox, where "no email" would only mean the wrong mailbox was read.

## The alert

`order_alert.py` announces first and sends Telegram second, so the message can say whether the speakers were reached.

- **Home speakers:** the home app's announce API over HTTP (`GET /api/ha`, then `POST /api/ha/satellites/{entity_id}/announce` for each online speaker). Its address is `home_announce_url` in `config/notify_config.json` or `HOME_ANNOUNCE_URL`, by default this PC's port 8447. It counts as sent only when every online speaker announced.
- **Telegram:** the app's own chat, with three attempts.

Each channel's outcome is saved with the order. A failed one is logged as an error and named under the order in Shop. The texts hold the store and the times, nothing from the mailbox.

## Tests

`tests/email_watch/test_order_watch.py` covers the states, the confirmation rule and both channels with fakes: no test reads a mailbox, sends a message or reaches a speaker.
