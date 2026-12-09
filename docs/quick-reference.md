# Quick reference: how the grocery app works

A household inventory and shopping-list web app backed by one Excel workbook: audit the stock by hand or by voice, see what to buy, fill the supermarkets' online carts and compare store prices. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| Tray | `.\tray.bat` | Owns the web app: starts it, restarts it, stops it |
| Web app (FastAPI + PWA) | The tray, or `.\scripts\webapp.bat` with no tray | Serves the UI and the API; in the tray-started one only, polls Gmail for order confirmations |
| Browser-automation helper | The web app, for the length of one job, or you from a terminal | Cart fill, product search and store-login check: Playwright driving the installed Chrome on one shared profile, one job at a time |
| Store-login window | **Settings → Store logins**, or `src.automation.bootstrap_session` | A plain Chrome window on the same profile, for logging in by hand |
| Legacy Streamlit app | `scripts\launch_app.bat` | The older UI over the same data layer; the tray does not manage it |

The voice audit calls two sibling apps it does not start: `local-llm-hub` (transcription and extraction) and `voice-transcriber` (recording sessions). Cart behaviour: [browser-automation.md](browser-automation.md).

Each request to the hub names its caller as `X-Client-Id: grocery-shopping-automation/<feature>` (`hub_headers` in `src/hub_client.py`), so the hub's request and error rows say which feature sent it; the audio-health liveness probe sends none.

## Ports

| Port | Serves | Notes |
|---|---|---|
| 8502 | Web app | Binds all interfaces. Host and port follow `config/webapp_config.json`; HTTPS when a certificate pair exists |
| 8501 | Legacy Streamlit app | Only while you run it |
| 8000 | `local-llm-hub` | Another app; address set in `src/config.json` |
| 8443 | `voice-transcriber` | Another app; address set in `src/config.json` |

## Where state lives

Everything below except the usage log is inside the repo folder and git-ignored, so an update does not replace it.

| State | Location |
|---|---|
| Inventory, targets and store links | `data/list.xlsx` |
| App settings (workbook path, audio, logging) | `src/config.json`, copied from `config/config.example.json` on first start |
| Host, port, access token | `config/webapp_config.json` |
| App password hash | `config/app_password.json` |
| Telegram and Gmail settings, check log | `config/notify_config.json`, `config/gmail_config.json`, `config/gmail_processed_state.json`, `config/email_check_log.json` |
| Optional environment overrides | `.env` |
| Google token | `auth/google/` |
| HTTPS certificate | `certificates/` (or `webapp/certificates/`, which wins) |
| Store logins (Chrome profile) | `automation/chrome_user_data/` |
| Cart-run records and purchase logs | `purchase_logs/` |
| Benchmark runs and prices | `benchmark_runs/` |
| Voice-audit logs | `audio_audit_logs/` |
| Usage log | The fleet runtime-data folder, outside the repo |

Every setting and the workbook's columns: [configuration.md](configuration.md).

## Restart matrix

There is no hot reload. Restart with `.\tray.bat --restart`, which needs the shared tray helper that `fleet-config` installs; without it, quit from the tray icon and run `.\tray.bat` again.

| You changed | Restart |
|---|---|
| Anything under `app/` or `src/` (Python, static files, `src/config.json`) | The tray |
| `config/webapp_config.json`, a certificate | The tray |
| `requirements.txt` | The tray, after [installing the dependencies](start-here.md#4-install-the-dependencies) |
| `config/benchmark_stores.json` | The tray |
| `data/list.xlsx` | Nothing; the next read picks it up |
| The legacy Streamlit app | Its own window (`scripts\launch_app.bat`) |

`& .\.venv\Scripts\python.exe -m src.restart_check restart --port 8502` restarts the tray and exits non-zero unless a new process serves the checked-out commit (use the configured port). To look without restarting, compare `git_sha` from `GET /api/version` with `git rev-parse --short HEAD`; the app's footer shows the same build. A healthy `/healthz` alone does not show which code is running.

The app also checks once per start whether its checkout is behind `main`, and offers to pull and restart: [pwa-overview.md](pwa-overview.md).

## Go deeper

- [running-and-access.md](running-and-access.md): launchers, phone and remote access, HTTPS.
- [troubleshooting.md](troubleshooting.md): symptoms and fixes.
- [configuration.md](configuration.md): settings, Telegram, Gmail, spreadsheet columns.
- [project-structure.md](project-structure.md): what each folder and module does.
- [layout.md](layout.md): where new code goes.
- [testing.md](testing.md): the tests and the gate.
- [architecture.mmd](architecture.mmd): the internal structure as a diagram.
