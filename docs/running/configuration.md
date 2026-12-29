# Configuration and data format

Edit `src/config.json` to customize:
- **Data Paths** — Excel file location and column mappings
- **UI Settings** — Page config, mode labels, layout
- **Logging** — Log level and format
- **Benchmark runs** *(optional)* — `benchmark.runs_dir`, the one directory every benchmark CLI writes to and the store-links simulator reads from (default `benchmark_runs/` in the repo; set it and the runs, `_state/` mappings, history and per-store Chrome profiles all live there)
- **Usage log** *(automatic)* — the PWA records which views and `data-track` controls get used, and on which device class, into `usage.sqlite3` under the fleet runtime-data directory (`C:\sqlite\grocery-shopping-automation\` on Windows; `GROCERY_SHOPPING_AUTOMATION_DATA_DIR` redirects it), never into the repo. Only constant ids, a per-visit session id, device class and timestamps are stored: no item names, quantities, prices, list contents or search text. Read it with project-scaffolding's `scripts/usage_summary.py --app grocery-shopping-automation --days 30`. Tests and the design-review demo instance set the same variable to a temp directory. <!-- term-app-exempt: this app's fixed identifier -->
- **Served port and remote access** *(optional)* — `config/webapp_config.json` (`port`, default `8502`; `remote_access`, on unless `false`) is what `tray.bat`, `scripts/webapp.bat`, `/api/access` and the named tunnel all follow; the `:8502` quoted throughout this README is that default

## Telegram notifications

The app can push short Telegram messages through the universal `src/notify/`
component, vendored verbatim from `project-scaffolding` (see
`src/notify/README.md`). Two senders are wired to it: every cart run's
summary, including every item **not** in the cart with its reason
(`src/automation/run_automation.py`'s `_notify`, see
[Browser Automation](../browser/browser-automation.md)), and the Gmail
order-confirmation check — a scheduled or manual check that finds
a dropped or unrecognized item in the confirmation email, and the Settings
**Email watch** sheet's *Test last email* action. See the "Read-only Gmail
order-confirmation check" section further down for what triggers that second
notification.

Configure credentials by copying `config/notify_config.sample.json` to
gitignored `config/notify_config.json` and filling in `bot_token` + `chat_id`
(or set `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` in `.env`, which take
precedence). With no credentials configured, `build_notify_notifier()` returns
`None` and every send is a silent no-op.

A third key, `alert_chat_id` (or `TELEGRAM_ALERT_CHAT_ID`), names the chat for
the sign-in guessing alert: the fleet's `coding alerts` chat. Unset, the alert
falls back to `chat_id`.

### Sign-in lock-out and guessing alert

`POST /api/login` counts wrong passwords per client address in memory (the
vendored `src/login_lockout.py`; a restart clears it). Five wrong passwords are
free; each further one makes that client wait 2 s, doubling to 300 s, answered
as `429` with `Retry-After` before the password is read. A correct password
clears the count. The PC itself (`is_pc_itself` in `app/middleware.py`, the same
check that lets it skip the bearer token; a loopback request carrying a proxy's
forwarding header is not the PC) is never counted. A request through
the public tunnel is counted by Cloudflare's `cf-connecting-ip`, believed only
from a loopback socket. Three wrong passwords in a row from one client send one
Telegram message (app name, client address, count; never a password or token)
from a thread, at most one per five minutes across all clients, through the
vendored `src/login_alert.py` shared by every fleet app. With no Telegram
channel configured the alert is logged as `unconfigured` at warning level.

Manual smoke check:

```powershell
& .\.venv\Scripts\python.exe tests\smoke_notify.py ["optional custom message"]
```

## Read-only Gmail order-confirmation check

The app can read order-confirmation emails (read-only `gmail.readonly` scope)
to catch items a store dropped from an order, via the vendored
`src/google_oauth/` component (see `src/automation/README.md`'s "Order-confirmation
email check" section for matching and notification details). Copy
`config/gmail_config.sample.json` → gitignored `config/gmail_config.json`, and
connect the app to Google (below).

The PWA's ⚙️ Settings (the header gear) drives this via the **Email watch** row and its sheet: pick the
monitored senders (each mapped to a store), switch automatic polling on/off
and set its frequency, run a one-off *Check now* or an end-to-end *Test last
email*, and review the last-check log. Scheduled checks alert only when the
confirmation drops an ordered item (a clean order stays silent), and
already-processed emails are never re-checked or re-notified.

Manual smoke check:

```powershell
& .\.venv\Scripts\python.exe tests\smoke_email_check.py [store]
```

### Connecting to Google

The fleet has one Google OAuth client, and each app holds its own token. The
client is a Google Cloud **Desktop app** file kept outside every repo at
`~/.config/fleet/google/oauth_client.json`; this app carries no copy of it
(location, overrides and rules:
[google-oauth.md](https://github.com/ferraroroberto/project-scaffolding/blob/main/docs/shared-code/google-oauth.md)).

Run the consent once, from the app's folder on the computer it runs on. It opens
Google's sign-in in a browser and saves the app's own token with the one scope
it needs, `gmail.readonly`:

```powershell
.venv\Scripts\python.exe -m src.google_oauth --token auth\google\gmail_token.json --scope gmail.readonly
```

**Until it has been run**, the app reads the old token, `auth/gmail/token.json`
(or the file `GMAIL_TOKEN_PATH` in `.env` names), so the email check keeps
working. Only a missing `auth/google/gmail_token.json` falls back: an expired or
unreadable one is shown as it is. Once the new token is there the old one is
never read, and `auth/gmail/` can be deleted.

**The orders mailbox.** The [order watch](../shopping/order-watch.md) reads the mailbox the
supermarket orders are placed from, which can belong to someone else in the
household, so it has a token of its own. Run this once, signing in to that account:

```powershell
.venv\Scripts\python.exe -m src.google_oauth --token auth\google\orders_gmail_token.json --scope gmail.readonly
```

Until then an order cannot be checked: it is reported as unknown and alerts, never
as confirmed.

**Settings → Google** shows the state, asked each time Settings opens: **Gmail**
is this app's own connection (`Missing` until the consent), and **Gmail (old
token)** appears under it while the old token stands in, and **Gmail (orders)** is
the orders mailbox. A row opens the masked
account, the permission, the last use and, when not connected, the command
above.

## 📊 Data Format

Excel file columns:

| Column | Description | Notes |
|--------|-------------|-------|
| `super` | Supermarket name (e.g., `mercadona`, `ametller`, `carrefour`) | Required |
| `buscador` | Product URL for online shopping | Optional |
| `lugar` | Zone in the house (e.g., `fridge`, `pantry`) | Required |
| `comida` | Item name | Required |
| `cantidad` | Target quantity to maintain | Required |
| `tenemos` | Current quantity on hand | Required |
| `comprar` | Auto-calculated: `max(0, cantidad − tenemos)` | Auto |
| `url_<store>` (one per store key in `config/benchmark_stores.json`) | Per-store product link, seeded from the benchmark or picked manually | Optional — see [Store links](../shopping/benchmark-and-store-links.md) |
| `fallback_super` / `fallback_url` | Store and product link the cart run sends short units to when the item's own product comes up short | Optional, added together — see [Fallback if short](../shopping/items.md) |
| `units_per_pack` | Units-per-pack conversion so the cart run buys whole packs | Optional — see [Units per pack](../shopping/items.md) |

