# Project Instructions

## Streamlit conventions

- `st.set_page_config(layout="wide", page_title="...")` MUST be the first Streamlit call.
- Use `width="stretch"` (and `width="content"` where appropriate) in new and modified code. **Never** introduce new `use_container_width=True` — deprecated; migrate existing uses when you touch that code.
- All mutable state in `st.session_state`. No module-level globals.
- `@st.cache_data` for DataFrames/files; `@st.cache_resource` for DB clients/models.
- Every widget needs a stable, explicit `key=`.
- UI code only in the UI directory (e.g. `app/`); data logic stays in the non-UI package (e.g. `src/`). Never import `streamlit` from non-UI code.
- User feedback via `st.error()` / `st.warning()` / `st.success()`, not `st.write()`.
- **App layout:** main file (e.g. `app.py`) handles only page config, shared state, sidebar, and tab/radio routing. Each tab/mode lives in its own file exposing a `main(...)` (or `render_*`) function. Default to `st.tabs()`; use a sidebar radio only when asked.

## UX surface
*The design-conformance gate the `/issue-{start,finish,yolo}` skills read (convention: `project-scaffolding#83`). Live, parseable block — the product is the FastAPI + static PWA under `app/webapp/static/`.*

- design spec applies: yes        # this repo serves a real PWA on :8502; the legacy Streamlit app on :8501 is exempt
- paths:
  - app/webapp/static/**/*.css
  - app/webapp/static/**/*.{js,html}
- key views:                      # single tabbed SPA served at `/`
  - /          (Home · Shop · Audit · Items tabs, bottom-pill nav, Settings behind the header gear; Home is its This week card (audit, list, carts and prices rows) above a search over every item; Items is Items · Prices, Prices leading with its Monthly cost glance card and the Benchmark sheet, product search in the Add item sheet, Shop leading with its Carts glance card (Fill carts, Mark purchase done, the Options and Fill history sheets) above folded store groups and their store sheet, Audit opening on Voice (its glance, Record pinned at the pane's foot and matching on Stop, the Match results glance with Apply and Needs you, the transcript menu sheet) beside Manual, Settings as inset groups (Display: text size; Stores: the Store logins and Email watch sheets; Google: the connection rows and their sheet; Data; Data structure: its rows and sheet))
- **Surface map.** A change to a surface updates `docs/ux-surfaces.yaml` in the same PR. A sheet built through `dialogShell` stamps its own constant id in its init callback; the shell is shared, so the ratchet cannot see a caller that forgets.

## This repository
Household grocery inventory + shopping list web app, backed by an Excel file. Primary surface: FastAPI + vanilla-JS PWA on `:8502` (`app/api.py`); legacy Streamlit app on `:8501` (`app/app.py`) drives the same modes. Voice-narrated audit mode transcribes and matches through the `local-llm-hub` sibling's LLM hub. Windows + PowerShell. See `README.md`.

**Restart recipe:** the FastAPI/PWA webapp is owned by the **tray** (`tray.bat` → `scripts/launcher.py tray`, `:8502`, HTTPS when `certificates/cert.pem` exists). No hot-reload across `app/`/`src/` edits: after changing either, run **`.\.venv\Scripts\python.exe -m src.restart_check restart --port 8502` (`./.venv/Scripts/python.exe` in Git Bash; same in every shell; run it in the foreground)** (pass the configured port when it differs from the default). It runs this checkout's `tray.bat --restart` by absolute path (kills the old tray subtree, reclaims `:8502` scoped to this repo's `.venv` by CommandLine, starts a fresh tray), then polls `GET /api/version` and exits non-zero unless a different process serves `HEAD` — `/healthz` 200 alone is not enough (a stale process passes). Never type the bare `tray.bat --restart`: it is not found from any shell here (by hand only `.\tray.bat` in PowerShell, `./tray.bat` in Git Bash), and Git Bash `cmd.exe /c "tray.bat --restart"` exits 0 having restarted nothing. The port (default `:8502`) follows `config/webapp_config.json` — `tray.bat` reads it for the reclaim list too; `.fleet.toml`'s `port` documents the default. `scripts/webapp.bat` is the manual/no-tray alternative (shares cert-resolution and uvicorn-invocation logic with `app/tray/manager.py`). The legacy Streamlit app on `:8501` is unaffected: separate manual launch via `scripts/launch_app.bat`, not tray-managed.

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's internal structure (FastAPI/PWA and legacy Streamlit front ends, UI-free `src/` data layer, `src/automation/` Playwright cart automation, external `local-llm-hub`/`voice-transcriber` dependencies). Update it in the same PR as any material structural change (new mode/route, moved module, new external dependency) — same anti-staleness contract as `.fleet.toml`'s `description`. Not auto-generated, not covered by pytest.

## CI expectations
- No hosted workflow. The Mac nightly is the one CI: project-scaffolding's `nightly-mac` run reads `[ci.nightly]` in `.fleet.toml`, builds a fresh `.venv` from `requirements.txt` with only the committed `config/*.sample.*` seeded, then runs the unit tests (without `windows_only`), the e2e suite on WebKit and an iOS Simulator Safari smoke. It runs when `main` has moved since the last green night, and every Sunday.
- The nightly is **advisory, not a merge gate**, so `/issue-finish` has no CI run to wait on. A red night opens a `main's nightly gate is red` issue here, which the next green night closes.
- The local gate is the contract, and the only cover for `windows_only` tests, Chromium and the ratchets: `& .\scripts\verify-before-ship.ps1` = `pytest` (unit, then e2e routed by the diff) then the ratchets below and the runtime-write and usage-track checks (every stage: [`docs/testing.md`](docs/testing.md)). Each ratchet is a vendored script with a `.fleet.toml` table and a `.ratchets/<name>.json` baseline, called only through `python -m scripts.<name>_ratchet_gate` unless `docs/testing.md` says otherwise; the rule, its exit codes and how to fix a hit are in `docs/<name>-ratchet.md`.
  - `[static_ratchet]`: `docs/static-ratchet.md`. Needs Node and ruff in the `.venv`.
  - `[comment_ratchet]`: `docs/comment-ratchet.md`.
  - `[docs_ratchet]`: `docs/docs-ratchet.md`.
  - `[structure_ratchet]`: `docs/structure-ratchet.md`. Where new code goes: `docs/layout.md`; a new root folder needs a line there plus an `extra_roots` entry.
  - `[instruction_ratchet]`: `docs/instruction-ratchet.md`.
  - `[doc_refs_ratchet]`: `docs/doc-refs-ratchet.md`.
  - `[dead_code_ratchet]`: `docs/dead-code-ratchet.md`.
  - `[conventions_ratchet]`: `docs/conventions-ratchet.md`. The rule list and the `must_use` helper routing live in the table; `secret-compare` and `git-wrapper` stay off because the repo has no helper to route through.
  - `[runtime_write_ratchet]`: `docs/runtime-write-ratchet.md`.
  - `[usage_track_ratchet]`: `docs/usage-track-ratchet.md`.
  - `[ux_surface_ratchet]`: `docs/ux-surface-ratchet.md`.
  - `[design_lint_ratchet]`: `docs/design-lint-ratchet.md`.
  - `[request_budget_ratchet]`: `docs/request-budget-ratchet.md`.
  - `[windows_only_ratchet]`: `docs/windows-only-ratchet.md`.
  - `[probe_fake_ratchet]`: `docs/probe-fake-ratchet.md`. A `MAC_NIGHTLY: unverified` line goes into the finish report as unverified.
  - `[personal_data_ratchet]`: `docs/personal-data-ratchet.md`. `LICENSE` is excluded.
  - `[glossary_ratchet]`: `docs/glossary-ratchet.md`.
- Tests never read live state (Gmail config, processed state, the real spreadsheet); the `smoke_*.py` / `automation_smoke_*.py` scripts drive real stores and stay out of the gate and the nightly.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`scripts/glossary_ratchet.py`) in the gate fails a new use of a word either lists under _Avoid_.
