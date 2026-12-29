# Running the app and reaching it

## Launch the app (FastAPI/PWA — recommended)

`tray.bat` is the recommended launcher — it puts a tray icon in the notification area that owns the webapp's lifecycle (idempotent start, orphan-proof `--restart`, single-instance guard). Drop a shortcut to it in your Startup folder for an always-on service across reboots, or just double-click it:

```powershell
.\tray.bat              # start (no-op if already running)
.\tray.bat --restart    # stop + start, to pick up new code
```

First install: [start-here.md](../start-here.md).

Tray menu: **Open grocery** · **Copy local URL** · **Restart webapp** · **Status** · **Quit**. **Open grocery** and **Copy local URL** use the address other devices open when the tray started the app for them — `https://<host>.ts.net:8502` when the served cert names a Tailscale host (read straight off that cert's SAN, never hardcoded), else this PC's own address — and the loopback URL (`http://127.0.0.1:8502`) while the app listens on this PC only (see [Remote access](#remote-access)). Same mechanism as the sibling `facilitation-suite` tray. `scripts\webapp.bat` remains available as the manual/no-tray alternative — same app, no tray icon, no lifecycle management:

```powershell
.\scripts\webapp.bat
```

**Email poller (which launch runs it).** The background confirmation-email poller (Settings → Email watch) is opt-in per process: only the tray-launched webapp starts it, because `tray.bat` sets `GROCERY_EMAIL_POLLER=1` in the environment of the webapp it spawns. Every other boot — `scripts\webapp.bat`, the named-tunnel launcher, a git worktree, a design-review or fixture instance — logs `Email poller is off` and never reads the mailbox on its own (**Check now** in Settings still works there). Pytest never starts it either, flag or not. To run the poller from a manual `scripts\webapp.bat` run, opt in deliberately for that shell first: `$env:GROCERY_EMAIL_POLLER = "1"; .\scripts\webapp.bat`.

The FastAPI app on `:8502` covers the inventory dashboard, audit, target editing, item editing, item creation, shopping mode, automation controls, and the audio-audit workflow against the Excel-backed `src/store/data.py` layer. Open `http://127.0.0.1:8502` on this PC; the app answers there whatever else it serves. Where else it listens is the [remote access](#remote-access) rule, the same for the tray and `scripts\webapp.bat`.

## Remote access

Remote access is on unless `config/webapp_config.json` sets `"remote_access": false`. The vendored `src/remote_bind.py` decides where the app listens each time it starts, and the tray and `scripts\webapp.bat` both ask it through `src/web/certs.py`, so neither has a bind of its own.

| State | Listens on | Settings shows |
|---|---|---|
| password and access token set, a certificate pair in the folder | every interface, HTTPS (`tailnet`) | On |
| password and access token set, no pair | every interface, HTTPS, with a self-signed certificate the app makes once in `webapp/certificates/` (`self-signed`) | On |
| no password, or a password with no access token | this PC only, HTTP (`no-password`) | Needs a password, with what is missing |
| the pair is unreadable or half there, or a certificate could not be made | this PC only, HTTP (`no-cert`) | This PC only |
| `remote_access` off | this PC only, HTTP (`off`) | Off |

A phone opens `https://<this PC's address>:8502`. With the self-signed certificate the browser warns once; tap **Proceed**. What an untrusted certificate still blocks (installing the app to the home screen, the service worker) needs the Tailscale certificate below, which is used whenever a pair is in the folder; a pair the app did not make is never changed, and the app's own certificate is replaced only within a month of expiring. An older install's pair in `certificates/` keeps serving.

This PC (loopback) never signs in; every other device does, with the app password. The password and its access token are created together by the first save in Settings → Security → Password; the bind is fixed when the app starts, so that save asks for a restart before the phone can open the app. A password set before the access token existed keeps the app on this PC until it is saved again there.

## Regenerate application icons

All external icon surfaces derive from the canonical Lucide `shopping-basket` master in the sibling `project-scaffolding` repository. The generated files are committed and used by the PWA, Windows tray, shortcuts, and Stream Deck:

```powershell
& .\.venv\Scripts\python.exe scripts\gen_icons.py
```

The command writes the PWA files under `app/webapp/static/`, `assets/tray/grocery-shopping-automation.ico`, and `assets/stream-deck/grocery-shopping-automation-144.png`. Set `PROJECT_SCAFFOLDING_ROOT` if the sibling repository is not checked out next to this one. <!-- term-app-exempt: this app's fixed identifier -->

## Design-review demo instance

`scripts/demo/design_review_synthetic.py` boots a throwaway copy of this checkout on **invented data** (a temp workbook and two benchmark runs, made-up products and `demo.invalid` links) so the design review and the redesign can click through every tab, mode and dialog without touching the household's list. It is what fleet-config's `design_review measure grocery-shopping-automation --synthetic` runs (declared in `.fleet.toml` under `[design.review.synthetic]`); to look at it yourself: <!-- term-app-exempt: this app's fixed identifier -->

```powershell
& .\.venv\Scripts\python.exe scripts\demo\design_review_synthetic.py   # prints ROOT= and URL=; stops (and deletes its temp tree) when stdin closes
```

Nothing real is reachable from it: the copy leaves out the gitignored real data, `config` points at the temp tree and at a closed port, the cart automation, product search, store logins, Chrome launch, "open spreadsheet", the email poll, the voice transcriber, whisper and the LLM hub are all replaced by invented answers (`synthetic_demo_app.py`), and a runtime audit-hook guard (`synthetic_demo_guard.py`) refuses any process launch, non-loopback or real-service connection, open of the real data, or write outside the temp tree, logging it to `<root>/guard.log`. It copies the working tree (tracked and untracked-unignored files), so a redesign in progress is what gets walked. Its server holds an idle connection for 10 minutes instead of 5 s, so a walk reuses the browser's connections instead of pausing for closed ones to expire. `tests/unit/webapp/test_design_review_synthetic.py` boots it and proves all of the above, with a canary file standing in for the real spreadsheet.

## FastAPI remote access: Tailscale + Cloudflare

The FastAPI preview follows the same access mechanics as `voice-transcriber` and `app-launcher`: local/LAN/Tailscale traffic reaches the app directly on `:8502`, and `scripts\webapp_tunnel_named.bat` can start the app plus a named Cloudflare tunnel using `webapp/cloudflared.yml`. The committed `webapp/cloudflared.sample.yml` points Cloudflare at `https://localhost:8502` with `noTLSVerify: true`, matching the sibling apps where Cloudflare terminates public TLS and the local origin uses a self-signed cert.

One-time Cloudflare setup:

```powershell
winget install Cloudflare.cloudflared
cloudflared tunnel login
cloudflared tunnel create grocery
cloudflared tunnel route dns grocery grocery.<your-domain>
copy webapp\cloudflared.sample.yml webapp\cloudflared.yml
notepad webapp\cloudflared.yml
```

Then run:

```powershell
.\scripts\webapp_tunnel_named.bat
```

App-level auth matches the sibling pattern. `auth_token` is off by default, which leaves this PC and the LAN open but refuses every API call that arrives through the Cloudflare tunnel, so set a token before using `scripts\webapp_tunnel_named.bat`. When set, every API call that does not come straight from this PC (a loopback request that a local proxy or tunnel forwarded counts as remote) needs `Authorization: Bearer <token>`; an API call never takes the token in its query string. Opening the page at a `?token=...` bootstrap URL stores the token in `localStorage` and removes it from the visible URL. The two event streams (the run's progress, the audit's live transcript) cannot send a header, so the page trades its token for a single-use ticket (`POST /api/stream-ticket`, valid 30 seconds, for that one stream path and caller) and opens the stream with `?ticket=...`. A password can also be set so a fresh phone can unlock by typing the password, then the server hands back the bearer token.

```powershell
& .\.venv\Scripts\python.exe scripts\gen_token.py
& .\.venv\Scripts\python.exe -m src.password set
```

The everyday way to set the password is **Settings → Security → Password** in the app, which needs no restart. The command is the fallback for when the page cannot be reached; both write the same file, so each accepts what the other set.

The password command prompts twice and stores only a salted hash in `config/app_password.json` (git-ignored), through the vendored `src/password.py` every fleet app shares; any non-empty password works. Until it has run, an older plaintext `auth_password` in `webapp_config.json` still signs in; after, that value is ignored and can be deleted. Re-run `scripts\gen_token.py --force` to rotate the token and `scripts\gen_token.py --clear` to disable bearer auth.

## Mobile Access (same Wi-Fi network)
Launch `scripts\webapp.bat` and open `http://<local-ip>:8502` or `https://<local-ip>:8502` if local certs are present. The app binds to all network interfaces automatically, so the same URL also works over Tailscale when the device can reach this PC.

> **Firewall:** if the phone cannot connect on first use, run this once in PowerShell (admin):
> ```powershell
> New-NetFirewallRule -DisplayName "Grocery Web Apps" -Direction Inbound -Protocol TCP -LocalPort 8502 -Action Allow
> ```

## HTTPS setup (required for microphone access on mobile)

Mobile browsers block microphone access on plain HTTP. The app serves over HTTPS using a certificate stored in `certificates/` (gitignored). `scripts\webapp.bat` picks the cert up automatically and starts uvicorn with TLS on `:8502`.

There are two certificate options — pick one:

### Option A: Tailscale HTTPS cert (recommended — no cert installation on any device)

If you access the app over Tailscale, provision a real Let's Encrypt certificate via the Tailscale CLI. Browsers on every device trust it automatically — no manual cert installation, no "Not secure" warning anywhere.

**Prerequisites (one-time):**
1. Enable HTTPS in the Tailscale admin console: go to **DNS → HTTPS Certificates** and toggle it on.
2. `tailscale` must be running and authenticated on this machine.

**Run once from the repo root:**
```powershell
& .\.venv\Scripts\python.exe scripts\gen_tailscale_cert.py
```

The script auto-detects your Tailscale hostname and writes `certificates/cert.pem` and `certificates/key.pem`. Restart `scripts\webapp.bat`, then open:
```
https://<host>.ts.net:8502
```

**Renewal:** Tailscale certs expire after 90 days. Re-run the script when they expire (the script is idempotent — it renews if needed).

**Note:** after switching to the Tailscale cert, `https://localhost:8502` will show a cert hostname-mismatch warning (the cert is issued for the Tailscale domain, not `localhost`). Use `http://localhost:8502` for plain local desktop access when not on Tailscale.

### Option B: local CA and server cert (optional)

The app already makes its own self-signed certificate when remote access needs one, so this is only for a certificate that this PC and its devices can trust once. It generates a local CA and a self-signed server cert that covers `localhost` and all LAN IPs. Requires installing the CA once on this PC; mobile devices need a one-time "Proceed to … (unsafe)" tap per device.

**First-time setup** (run once from the repo root):
```powershell
& .\.venv\Scripts\python.exe src\web\gen_ssl_cert.py
```

This detects all local IP addresses and writes three files to `certificates/` (valid 10 years):
- `ca.pem` — local CA certificate, installed into Windows `CurrentUser\Root` (no admin required)
- `cert.pem` — server certificate signed by that CA
- `key.pem` — server private key

Chrome and Edge on this PC will show no security warning because the CA is trusted.

**Accepting the cert on mobile (one-time per device):** open `https://<local-ip>:8502` — the browser will warn "Not secure". Tap **Advanced → Proceed to … (unsafe)**. You won't be asked again on that device.

**If your PC's IP changes**, regenerate and reinstall with the same command above, then restart the app.

