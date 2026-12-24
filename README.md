# Household Inventory & Shopping Helper

Mobile-responsive web app for managing household grocery inventory with intelligent shopping list generation and real-time purchase tracking. The primary surface is a **FastAPI + vanilla-JS PWA** served on `:8502` over an Excel-backed `src/store/data.py` layer.

Audit current stock room-by-room (by hand or by dictating), edit target quantities, track shopping in real time, fill the supermarkets' online carts with browser automation, and compare store prices with a quality-locked benchmark.

## Install and run

Follow [docs/start-here.md](docs/start-here.md) to go from a fresh clone to a running app.

How it works once it runs (processes, ports, where state lives, what to restart after a change): [docs/quick-reference.md](docs/quick-reference.md). There is no hot reload, so restart the tray after changing `app/` or `src/`.

## Verification gate

```powershell
& .\.venv\Scripts\python.exe -m pytest
```

Unit + FastAPI `TestClient` + a Playwright e2e that drives the real buttons. The whole pre-ship gate is `& .\scripts\verify-before-ship.ps1`; every stage is described in [docs/running/testing.md](docs/running/testing.md). Where new code goes, and what the structure ratchet holds: [docs/layout.md](docs/layout.md).

## Typical workflow

1. **Set targets**: in **Items**, tap an item and set its target.
2. **Audit inventory**: walk through zones and update current stock, by hand or by voice.
3. **Shop**: check what to buy, fill the carts, mark items as bought.
4. Use the **already in cart** counters if items were put in the cart before you opened the app.
5. Use **quick-add** for anything not in the system.

## Certificate and review dates

- **Tailscale HTTPS certificate:** expires after 90 days; re-run `& .\.venv\Scripts\python.exe scripts\gen_tailscale_cert.py` (idempotent) and restart the webapp.
- **Self-signed certificate (remote access):** with no certificate pair in the folder the app makes its own, valid 397 days; the first start within 30 days of expiry replaces it, and a phone taps **Proceed** again. A pair the app did not make is never touched.
- **Self-signed certificate** (`src\web\gen_ssl_cert.py`): valid 10 years from generation; regenerate it whenever the PC's IP changes.
- **Supermarket benchmark:** the next price review is due 90 days after the latest run (the app shows *Review due* once it has passed).

## Documentation index

| Topic | Doc |
|---|---|
| Start here: install and first run, step by step | [docs/start-here.md](docs/start-here.md) |
| Quick reference: processes, ports, state, restart matrix | [docs/quick-reference.md](docs/quick-reference.md) |
| Launch, icons, Tailscale + Cloudflare access, phone access, HTTPS certificates, the design-review demo instance | [docs/running/running-and-access.md](docs/running/running-and-access.md) |
| The PWA: tabs, header, Settings, item sheet | [docs/running/pwa-overview.md](docs/running/pwa-overview.md) |
| UX surface map: every tab, view, sheet, dialog, Settings row and state, with a diagram per area; `python -m fleet_ratchets.ux_surface_map` writes it as a readable page (git-ignored) | [docs/ux-surfaces.yaml](docs/ux-surfaces.yaml) |
| Audit: manual counts and the voice audit | [docs/running/audit.md](docs/running/audit.md) |
| Items: editing, adding, finding a store product | [docs/shopping/items.md](docs/shopping/items.md) |
| Prices: choosing each item's store with the benchmark | [docs/shopping/prices.md](docs/shopping/prices.md) |
| Shop: the Carts card, fill history, the list | [docs/shopping/shopping.md](docs/shopping/shopping.md) |
| Order watch: was the order for a filled cart placed, and the alert when not | [docs/shopping/order-watch.md](docs/shopping/order-watch.md) |
| The cart-fill run's declared states: stopped, failed, dry run, missing | [docs/browser/cart-fill-run-state.md](docs/browser/cart-fill-run-state.md) |
| The product search's declared states: run and per-store | [docs/shopping/product-search-state.md](docs/shopping/product-search-state.md) |
| Cart automation: logins, cart modes, the cart guard | [docs/browser/browser-automation.md](docs/browser/browser-automation.md), [docs/browser/browser-automation-build.md](docs/browser/browser-automation-build.md), [src/automation/README.md](src/automation/README.md) |
| Supermarket benchmark, per-store links, the store API, overrides | [docs/shopping/benchmark-and-store-links.md](docs/shopping/benchmark-and-store-links.md), [docs/shopping/supermarket-benchmark.md](docs/shopping/supermarket-benchmark.md) |
| Home Assistant voice commands: the request/response contract, intents, auth, busy and error replies | [docs/shopping/voice-commands.md](docs/shopping/voice-commands.md) |
| Config (`src/config.json`), usage log, Telegram, Gmail check, spreadsheet columns | [docs/running/configuration.md](docs/running/configuration.md) |
| Repository layout | [docs/running/project-structure.md](docs/running/project-structure.md) |
| Tests and the gate | [docs/running/testing.md](docs/running/testing.md) |
| Troubleshooting | [docs/running/troubleshooting.md](docs/running/troubleshooting.md) |
| Architecture diagram | [docs/architecture.mmd](docs/architecture.mmd) |
