# Start here: install and run the grocery app

This page takes the app from a fresh clone to a running web app, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. Commands are PowerShell, run from the repo root after step 2. How the app works once it runs: [quick-reference.md](quick-reference.md).

## 1. Check the prerequisites

You need Windows, [Git](https://git-scm.com/) and [Python](https://www.python.org/downloads/) 3.10 or newer. Filling store carts and searching store products also need an installed Google Chrome. The voice audit needs the `local-llm-hub` sibling app running; the rest of the app works without it.

```powershell
git --version; py -3 --version
```

- **Check:** both print a version, and Python's is 3.10 or newer.
- **If it fails:** install the missing tool, open a new terminal and run the check again.

## 2. Clone the repository

Replace `<repository-url>` with the address the repository page's **Code** button shows.

```powershell
git clone <repository-url> grocery; cd grocery
```

- **Check:** `git status` reports a clean working tree.
- **If it fails:** read Git's message. A folder of that name that already exists is the usual cause: `cd` into it if it is this repo, or clone somewhere else.

## 3. Create the virtual environment

```powershell
py -3 -m venv .venv
```

- **Check:** `Test-Path .\.venv\Scripts\python.exe` prints `True`.
- **If it fails:** confirm step 1's `py -3 --version` still works and that the folder is writable.

## 4. Install the dependencies

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

- **Check:** `& .\.venv\Scripts\python.exe -m pip check` prints `No broken requirements found.`
- **If it fails:** the last lines name the package that did not install. Fix that cause (network, proxy, a Python version with no wheel for it) and run the command again.

No `playwright install` is needed to run the app: the cart automation drives the installed Chrome.

## 5. Create your inventory file

This copies the sample list, and leaves an existing `data\list.xlsx` untouched.

```powershell
if (-not (Test-Path data\list.xlsx)) { Copy-Item data\list.example.xlsx data\list.xlsx }
```

- **Check:** `Test-Path data\list.xlsx` prints `True`.
- **If it fails:** confirm you are in the repo root. The columns a list of your own needs: [configuration.md](running/configuration.md#-data-format).

## 6. Start the app

```powershell
.\tray.bat
```

A tray icon appears and starts the web app on port 8502. `src\config.json` is created from its sample on the first start.

- **Check:** `curl.exe -s http://127.0.0.1:8502/healthz` answers JSON containing `"ok":true`. Once a password is set and the app restarted (step 9), it serves HTTPS: use `curl.exe -sk https://127.0.0.1:8502/healthz`.
- **If it fails:** the tray keeps no server log, so quit the tray from its icon and run `.\scripts\webapp.bat` to see the error in the terminal. A common cause is another program on port 8502.

## 7. Check the inventory loads

```powershell
curl.exe -s http://127.0.0.1:8502/api/inventory
```

Then open `http://127.0.0.1:8502` in a browser.

- **Check:** the reply is JSON that starts with `{"app":` and the page shows the items.
- **If it fails:** `Inventory file is missing or does not contain the configured columns.` means step 5 did not happen or a column is missing. More symptoms: [troubleshooting.md](running/troubleshooting.md).

## 8. Optional: log in to the supermarkets (human)

Needed only for filling carts. A plain Chrome window opens with one tab per store, using a profile of its own. Log in to each store, close that window completely, then press Enter in the terminal.

```powershell
& .\.venv\Scripts\python.exe -m src.automation.bootstrap_session
```

- **Check:** `& .\.venv\Scripts\python.exe -m src.automation.check_logins` reads `logged_in` for Ametller and Carrefour. Mercadona has no read-only check and reads `not_applicable`, which the command skips, so it exits 0 when both of those logins are good.
- **If it fails:** `logged_out` means log in again with the command above. Other errors and what they mean: [src/automation/README.md](../src/automation/README.md).

## 9. Optional: HTTPS and phone access (human)

The microphone on a phone needs HTTPS, and the app opens to other devices once a password is set (Settings → Security → Password, then restart): with no certificate it makes its own self-signed one and the phone's browser asks once to **Proceed**. For a certificate with no warning, use Tailscale (HTTPS certificates enabled in its admin console):

```powershell
& .\.venv\Scripts\python.exe scripts\gen_tailscale_cert.py
```

Then restart the app with `.\tray.bat --restart` (see the [restart matrix](quick-reference.md#restart-matrix)) and open `https://<host>.ts.net:8502` on the phone.

- **Check:** Settings → Security shows **Remote access: On**, and the phone opens the page (with no certificate warning when the Tailscale certificate is in `certificates\`).
- **If it fails:** the script names what Tailscale refused. The self-signed alternative, the firewall rule, remote access and the token that protects it: [running-and-access.md](running/running-and-access.md#https-setup-required-for-microphone-access-on-mobile).

## 10. Optional: Google sign-in for the email check (human)

Needed only to read order-confirmation emails. It uses the fleet's shared Google OAuth client file, which has to be in place first: [configuration.md](running/configuration.md#connecting-to-google). Run once; it opens Google's sign-in in a browser.

```powershell
& .\.venv\Scripts\python.exe -m src.google_oauth --token auth\google\gmail_token.json --scope gmail.readonly
```

- **Check:** `Test-Path auth\google\gmail_token.json` prints `True`, and **Settings → Google** shows **Gmail** as connected.
- **If it fails:** read the command's message; a missing client file is the usual cause. Which senders are watched is set up afterwards: [configuration.md](running/configuration.md#read-only-gmail-order-confirmation-check).

## For an agent

Work the steps in order, 1 to 7, and run each success check before the next step. Steps 8, 9 and 10 are optional: ask the owner which of them they want. Stop and hand over at every step marked **human**: step 8 (supermarket account logins), step 9 (the Tailscale admin console, certificates and the phone) and step 10 (the Google sign-in). Never type a password or a token for the owner, never overwrite `data\list.xlsx`, and never delete a file to get past a failed step.
