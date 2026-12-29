# Project Instructions

## UX surface
*The design-conformance gate the `/issue-{start,finish,yolo}` skills read (convention: `project-scaffolding#83`). Live, parseable block — the product is the FastAPI + static PWA under `app/webapp/static/`.*

- design spec applies: yes        # this repo serves a real PWA on :8502
- paths:
  - app/webapp/static/**/*.css
  - app/webapp/static/**/*.{js,html}
- key views:                      # single tabbed SPA served at `/`
  - /          (Home · Shop · Audit · Items tabs, bottom-pill nav, Settings behind the header gear; Home is its This week card (audit, list, carts and prices rows) above a search over every item; Items is Items · Prices, Prices leading with its Monthly cost glance card and the Benchmark sheet, product search in the Add item sheet, Shop leading with its Carts glance card (Fill carts, Mark purchase done, the Options and Fill history sheets) above folded store groups and their store sheet, Audit opening on Voice (its glance, Record in its card, Pause and Resume within a take, matching on Stop, the Match results glance with Apply and Needs you, the transcript menu sheet) beside Manual, Settings as inset groups (Display: text size; Stores: the Store logins and Email watch sheets; Google: the connection rows and their sheet; Security: the Password row and its Set password sheet, the read-only Remote access row, Copy link; Data; Data structure: its rows and sheet))
- **Surface map.** A change to a surface updates `docs/ux-surfaces.yaml` in the same PR. A sheet built through `dialogShell` stamps its own constant id in its init callback; the shell is shared, so the ratchet cannot see a caller that forgets.

## This repository
Household grocery inventory + shopping list web app, backed by an Excel file. Primary surface: FastAPI + vanilla-JS PWA on `:8502` (`app/api.py`). Voice-narrated audit mode transcribes and matches through the `local-llm-hub` sibling's LLM hub. Windows + PowerShell. See `README.md`.

**Restart recipe:** the FastAPI/PWA webapp is owned by the **tray** (`tray.bat` → `scripts/launcher.py tray`, `:8502`; where it listens is `src/remote_bind.py`'s call, never a launcher's). No hot-reload across `app/`/`src/` edits: after changing either, run **`.\.venv\Scripts\python.exe -m src.restart_check restart --port 8502` (`./.venv/Scripts/python.exe` in Git Bash; same in every shell; run it in the foreground)** (pass the configured port when it differs from the default). It runs this checkout's `tray.bat --restart` by absolute path (kills the old tray subtree, reclaims `:8502` scoped to this repo's `.venv` by CommandLine, starts a fresh tray), then polls `GET /api/version` and exits non-zero unless a different process serves `HEAD` — `/healthz` 200 alone is not enough (a stale process passes). Never type the bare `tray.bat --restart`: it is not found from any shell here (by hand only `.\tray.bat` in PowerShell, `./tray.bat` in Git Bash), and Git Bash `cmd.exe /c "tray.bat --restart"` exits 0 having restarted nothing. The port (default `:8502`) follows `config/webapp_config.json` — `tray.bat` reads it for the reclaim list too; `.fleet.toml`'s `port` documents the default. `scripts/webapp.bat` is the manual/no-tray alternative (shares cert-resolution and uvicorn-invocation logic with `app/tray/manager.py`).

## Internal architecture

[`docs/architecture.mmd`](docs/architecture.mmd) is a hand-authored Mermaid diagram of this repo's internal structure (FastAPI/PWA front end, UI-free `src/` data layer, `src/automation/` Playwright cart automation, external `local-llm-hub`/`voice-transcriber` dependencies). Update it in the same PR as any material structural change (new mode/route, moved module, new external dependency) — same anti-staleness contract as `.fleet.toml`'s `description`. Not auto-generated, not covered by pytest.

## CI expectations
- No hosted workflow. The Mac nightly is the one CI: project-scaffolding's `nightly-mac` run reads `[ci.nightly]` in `.fleet.toml`, builds a fresh `.venv` from `requirements.txt` with only the committed `config/*.sample.*` seeded, then runs the unit tests (without `windows_only`), the e2e suite on WebKit and an iOS Simulator Safari smoke. It runs when `main` has moved since the last green night, and every Sunday.
- The nightly is **advisory, not a merge gate**, so `/issue-finish` has no CI run to wait on. A red night opens a `main's nightly gate is red` issue here, which the next green night closes.
- The local gate is the contract, and the only cover for `windows_only` tests, Chromium and the ratchets: `& .\scripts\verify-before-ship.ps1` = `pytest` (unit, then e2e routed by the diff) then the ratchets below and the runtime-write and usage-track checks (every stage: [`docs/running/testing.md`](docs/running/testing.md)). Each ratchet is a vendored script with a `.fleet.toml` table and a `.ratchets/<name>.json` baseline, called only through `python -m scripts.<name>_ratchet_gate` unless `docs/running/testing.md` says otherwise; the rule, its exit codes and how to fix a hit are in `docs/<name>-ratchet.md`.
  - `[static_ratchet]`: `docs/ratchets/code/static-ratchet.md`. Needs Node and ruff in the `.venv`.
  - `[comment_ratchet]`: `docs/ratchets/code/comment-ratchet.md`.
  - `[docs_ratchet]`: `docs/ratchets/writing/docs-ratchet.md`.
  - `[structure_ratchet]`: `docs/ratchets/code/structure-ratchet.md`. Where new code goes: `docs/layout.md`; a new root folder needs a line there plus an `extra_roots` entry.
  - `[instruction_ratchet]`: `docs/ratchets/writing/instruction-ratchet.md`.
  - `[doc_refs_ratchet]`: `docs/ratchets/writing/doc-refs-ratchet.md`.
  - `[dead_code_ratchet]`: `docs/ratchets/code/dead-code-ratchet.md`.
  - `[conventions_ratchet]`: `docs/ratchets/code/conventions-ratchet.md`. The rule list and the `must_use` helper routing live in the table; `secret-compare` and `git-wrapper` stay off because the repo has no helper to route through.
  - `[runtime_write_ratchet]`: `docs/ratchets/safety/runtime-write-ratchet.md`.
  - `[usage_track_ratchet]`: `docs/ratchets/web/usage-track-ratchet.md`.
  - `[ux_surface_ratchet]`: `docs/ratchets/web/ux-surface-ratchet.md`.
  - `[design_lint_ratchet]`: `docs/ratchets/web/design-lint-ratchet.md`.
  - `[request_budget_ratchet]`: `docs/ratchets/web/request-budget-ratchet.md`.
  - `[windows_only_ratchet]`: `docs/ratchets/testing/windows-only-ratchet.md`.
  - `[probe_fake_ratchet]`: `docs/ratchets/testing/probe-fake-ratchet.md`. A `MAC_NIGHTLY: unverified` line goes into the finish report as unverified.
  - `[personal_data_ratchet]`: `docs/ratchets/safety/personal-data-ratchet.md`. `LICENSE` is excluded.
  - `[glossary_ratchet]`: `docs/ratchets/writing/glossary-ratchet.md`.
  - `[port_host_ratchet]`: `docs/ratchets/machine/port-host-ratchet.md`.
  - `[clean_tree_ratchet]`: `docs/ratchets/machine/clean-tree-ratchet.md`. Its start smoke is `scripts/demo/clean_tree_smoke.py`.
- Tests never read live state (Gmail config, processed state, the real spreadsheet); the `smoke_*.py` / `automation_smoke_*.py` scripts drive real stores and stay out of the gate and the nightly.

## Naming

Before naming anything, read the fleet glossary (`docs/fleet-glossary.md`) and this repo's `GLOSSARY.md`. The glossary ratchet (`fleet_ratchets.glossary_ratchet`) in the gate fails a new use of a word either lists under _Avoid_.
