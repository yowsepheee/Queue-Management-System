# Smart Queue — Deployment Guide (free, no credit card)

This guide takes the app from this folder to a permanent public HTTPS address that
you can print as a QR code. It is written for a first-time deployer.

**Host used:** [PythonAnywhere](https://www.pythonanywhere.com/) **Beginner (free)**
plan. It supports Flask + SQLite, gives you `https://YOURNAME.pythonanywhere.com`,
free SSL, a persistent disk, and does **not** ask for a credit card.

> Free-plan facts checked on the PythonAnywhere pricing page:
> 1 web app, 1 web worker, 512 MB disk, free SSL, no custom domain,
> a 100 CPU-seconds/day account CPU budget, and restricted outbound
> internet. Our app needs no outbound internet, and a small queue uses very
> little CPU — but do not expect this plan to absorb heavy traffic.

---

## 1. What you are deploying

```
Customer phone ──scan QR──►  https://YOURNAME.pythonanywhere.com/join
                                      │
                                      │ POST /api/public/join
                                      ▼
                            ┌─────────────────────┐
                            │  Flask app (app.py) │
                            │  queue_logic.py     │
                            └──────────┬──────────┘
                                       │ SQLite
                                       ▼
                            instance/queue.db  (shared queue)

Staff computer ──► /staff  ──► same Flask app + same database
Display screen ──► /display ─► same Flask app + same database
```

The customer and the staff dashboard use **one shared server-side queue**.
Ticket numbers are assigned on the server inside a database transaction, so two
people joining at the same moment cannot receive the same number.

### Files that matter

| File | Purpose |
|---|---|
| `app.py` | Flask app: pages, public API, admin API, QR generation, security headers |
| `queue_logic.py` | Queue rules + SQLite schema + atomic ticket numbering |
| `requirements.txt` | Python packages |
| `.env.example` | Configuration template (copy to `.env`) |
| `js/store.js` | Browser API client (replaces the old localStorage layer) |
| `js/join.js`, `js/ticket.js`, `js/staff.js`, `js/home.js`, `js/display.js` | Page logic |
| `tests/test_app.py` | Automated backend tests |
| `instance/queue.db` | **Your live data.** Created automatically. Never delete it. |

---

## 2. Before you start

You need:

1. A free PythonAnywhere account.
2. This project folder on your computer.
3. A way to make a `.zip` file (Windows: right-click → Send to → Compressed folder,
   or the PowerShell command below).

You do **not** need Node.js, npm, Docker, Git, or a credit card.

---

## 3. Create the free PythonAnywhere account

1. Go to <https://www.pythonanywhere.com/registration/register/beginner/>.
2. Choose the **Beginner / free** plan.
3. Pick a username. Your public address will be:

   ```
   https://YOURNAME.pythonanywhere.com
   ```

   Write it down exactly — you will paste it into the configuration.
4. Verify your email if asked, then log in.

> Free accounts occasionally ask you to log in and confirm that you still use the
> account. Watch for that email; if the account is not renewed, the web app can be
> disabled. Logging in and clicking their renewal link keeps it alive.

---

## 4. Make a zip of the project (on your computer)

**Do not include** these in the zip:

- `instance/` (contains the database and secret key)
- `.env` (contains your secrets)
- `.venv/`, `venv/`, `__pycache__/`
- `.git/`

On Windows PowerShell, from the project folder:

```powershell
$items = Get-ChildItem -Force | Where-Object {
  $_.Name -notin @('instance', '.venv', 'venv', '__pycache__', '.git', '.env', 'smartqueue.zip')
}
Compress-Archive -Path $items.FullName -DestinationPath smartqueue.zip -Force
```

You should now have `smartqueue.zip`.

---

## 5. Upload and unpack

1. In PythonAnywhere, open the **Files** tab.
2. Click **Upload a file** and upload `smartqueue.zip` to your home directory
   (`/home/YOURNAME/`).
3. Open a **Bash console** (Consoles tab → Bash).
4. Run:

   ```bash
   cd ~
   unzip -o smartqueue.zip -d smartqueue
   cd smartqueue
   ls
   ```

   You should see `app.py`, `queue_logic.py`, `requirements.txt`, `index.html`,
   `js/`, `css/`, `tests/`, etc.

If your zip contained a folder inside a folder, adjust the path so that
`/home/YOURNAME/smartqueue/app.py` exists.

---

## 6. Create the Python environment and install packages

In the same Bash console:

```bash
cd ~/smartqueue
mkvirtualenv --python=/usr/bin/python3.10 smartqueue-venv
pip install -r requirements.txt
```

- Replace `3.10` with any Python version PythonAnywhere offers that is **3.10 or
  newer**. Check with `ls /usr/bin/python3*` if unsure.
- If `mkvirtualenv` is not found, use:

  ```bash
  python3 -m venv venv
  source venv/bin/activate
  pip install -r requirements.txt
  ```

  Then your virtualenv path in step 8 is `/home/YOURNAME/smartqueue/venv`.

Test the imports:

```bash
python -c "import flask, qrcode, dotenv; print('packages OK')"
```

---

## 7. Create the configuration file

In the Bash console:

```bash
cd ~/smartqueue
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
```

Copy the long random string printed by the last command. Now open `.env` in the
PythonAnywhere editor (Files tab → `smartqueue` → `.env` → Edit) and fill it in:

```ini
APP_BASE_URL=https://YOURNAME.pythonanywhere.com

SECRET_KEY=paste-the-long-random-string-here

ADMIN_PIN=choose-a-private-pin-not-1234

COOKIE_SECURE=1

SERVICE_NAME=General Service
QUEUE_SLUG=main
MAX_QUEUE_SIZE=200
DATABASE_PATH=instance/queue.db
```

Rules:

- **`APP_BASE_URL`** must be your real public address, with `https://` and **no
  trailing slash**. This is exactly what the QR code encodes.
- **`SECRET_KEY`** must be long and random. Never share it. Changing it logs all
  staff out (harmless).
- **`ADMIN_PIN`** must not stay `1234`. On a public URL, staff login is
  automatically disabled while the default PIN is still in use. Use a long PIN
  or passphrase. This PIN is a shared staff password; there are no per-person
  accounts in this version.
- **`COOKIE_SECURE=1`** on PythonAnywhere (HTTPS). Use `0` only for local testing
  over `http://localhost`.
- **`SERVICE_NAME`** is shown to customers. Change it to your business name.
- **`DATABASE_PATH`** keeps the database inside the project. Leave it as is.

Save the file.

> Security: `.env` contains secrets. Do not upload it to a public Git repository or
> send it to customers. `.gitignore` already excludes it.

---

## 8. Create the web app

1. Open the **Web** tab.
2. Click **Add a new web app**.
3. Choose **Manual configuration** (not “Flask” — manual is more predictable).
4. Choose the same Python version you used for the virtualenv.
5. On the web app configuration page:

   | Field | Value |
   |---|---|
   | Source code | `/home/YOURNAME/smartqueue` |
   | Working directory | `/home/YOURNAME/smartqueue` |
   | Virtualenv | `/home/YOURNAME/.virtualenvs/smartqueue-venv` (or your `venv` path) |

6. Find the **WSGI configuration file** link
   (`/var/www/YOURNAME_pythonanywhere_com_wsgi.py`) and click it.
7. Delete everything in the file and paste this, replacing `YOURNAME`:

   ```python
   import sys

   project = "/home/YOURNAME/smartqueue"
   if project not in sys.path:
       sys.path.insert(0, project)

   from app import app as application
   ```

8. Save the WSGI file.
9. Click the big green **Reload** button.

> The app loads `APP_BASE_URL`, `SECRET_KEY`, etc. from `.env` itself, so you do
> not need to duplicate them in the WSGI file.

---

## 9. First live checks

Open these in a browser:

| URL | Expected |
|---|---|
| `https://YOURNAME.pythonanywhere.com/api/health` | `{"ok": true, "service": "smart-queue"}` |
| `https://YOURNAME.pythonanywhere.com/` | Home page |
| `https://YOURNAME.pythonanywhere.com/join` | Mobile-friendly join page, QR visible |
| `https://YOURNAME.pythonanywhere.com/staff` | Staff PIN gate |
| `https://YOURNAME.pythonanywhere.com/display` | Public display board |

If a page is blank or you get a 502, see **Troubleshooting** below.

### Confirm the QR points at your public URL

1. Open `/staff` and sign in with your `ADMIN_PIN`.
2. In the **Customer QR code** card, check the address under the QR image. It must
   be `https://YOURNAME.pythonanywhere.com/join?q=main`.
3. If you see the yellow “local address” warning, `APP_BASE_URL` is wrong or the
   app was not reloaded.

### Download / print the QR

- **Download PNG** — best for slides, posters and WhatsApp.
- **Download SVG** — best for professional printing (infinite resolution).
- **Print** — prints a clean page with the QR and URL only.

The server generates the QR; it never uses an external QR website. The code is
regenerated automatically whenever the public address changes.

---

## 10. Test with a real phone (required)

You must do this yourself; the developer cannot scan your printed code.

1. Make sure your phone is on **mobile data**, not the office Wi-Fi. This proves
   the site is public and not just working on your computer.
2. Scan the printed/downloaded QR with the phone camera.
3. The join page should open over `https://`.
4. Enter a name and tap **Join Queue**.
5. You should get a ticket number and position.
6. On the computer, open `/staff`, sign in, and click **Call next**. The phone
   ticket page should update within about 5 seconds.
7. Check `/display` on a third screen: it should show the same “Now serving”
   number and **no names**.

Also test:

- Two phones joining at almost the same time → two different ticket numbers.
- Double-tap **Join Queue** → only **one** ticket is created.
- Airplane mode on the phone → the join page shows a friendly connection error.
- Rotate the phone / small screen → the form is usable.
- Print the QR and scan the paper copy.

---

## 11. Updating the live site later

1. Change files on your computer.
2. Upload only the changed files (Files tab → Upload) **or** upload a new zip
   that does **not** contain `instance/` or `.env`, then unzip over the project.
3. If `requirements.txt` changed, in Bash:

   ```bash
   cd ~/smartqueue
   workon smartqueue-venv      # or: source venv/bin/activate
   pip install -r requirements.txt
   ```

4. Web tab → **Reload**.
5. Hard-refresh the browser (Ctrl+F5 / Cmd+Shift+R).

Never overwrite or delete `/home/YOURNAME/smartqueue/instance/`. That is the live
queue database.

---

## 12. Changing the address or regenerating the QR

1. Edit `.env` and change `APP_BASE_URL`.
2. Web tab → **Reload**.
3. Open `/staff` and sign in.
4. The QR card now shows the new address. Click **Refresh code**, then
   **Download PNG/SVG** and print the new code.
5. Destroy old printed copies if the old address no longer works.

If you only change the PIN or service name, the QR does not change.

---

## 13. Database: persistence, backup, restore

### Where is the data?

```
/home/YOURNAME/smartqueue/instance/queue.db
```

It survives web-app reloads, code uploads, and PythonAnywhere restarts. It is
deleted only if you delete the `instance` folder or reset the queue from the
staff dashboard.

### Backup (do this before updates)

Bash console:

```bash
cd ~/smartqueue
mkdir -p backups
sqlite3 instance/queue.db ".backup 'backups/queue-$(date +%F-%H%M).db'"
ls -lh backups
```

Then download the backup from the Files tab. A backup contains customer names and
optional phone numbers — store it privately.

### Restore

1. Ideally do this when the queue is empty.
2. Web tab → Reload is not a stop button; just be quick.
3. Upload your backup and copy it over:

   ```bash
   cd ~/smartqueue
   cp backups/queue-YYYY-MM-DD-HHMM.db instance/queue.db
   rm -f instance/queue.db-wal instance/queue.db-shm
   ```

4. Web tab → **Reload**.

### Reset the queue

On `/staff`, **Reset demo data** clears every ticket and loads sample data. In a
real deployment, use it only when you intend to wipe the queue.

### Schema changes / migrations

This version creates its tables automatically (`schema_version` is stored in the
`meta` table). There is one release so far, so there is no migration to run. For
future schema changes: back up the database first, then apply the updated code;
if a future release includes a migration script, run it before reloading.

---

## 14. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `Request failed (405)` or `501` locally | Site opened through VS Code Live Server, `npx serve`, or `python -m http.server` (static only) | Stop it, run `python app.py`, open `http://localhost:5000`. The site shows a red banner if it detects this. |
| `500 Internal Server Error` locally | A stale/broken `python app.py` process is still holding port 5000, or its database file was deleted while running | Stop every Python server, run `python app.py` again. Only delete `instance/queue.db` if you want to wipe the queue. |
| `Address already in use` on port 5000 | Another server is already running there | Stop it first, or set `PORT=5001` and open `http://localhost:5001`. |
| `Ran 18 tests in ... OK` but buttons fail locally | Same as above: Flask API is not the server being used | Same as above. |
| `502 Bad Gateway` / “Something went wrong” | Python error at startup | Web tab → **Error log**. Usually a wrong `Source code`, virtualenv path, or missing package. |
| `ModuleNotFoundError: flask` / `qrcode` | Packages installed in the wrong environment | `cd ~/smartqueue; workon smartqueue-venv; pip install -r requirements.txt`; check the virtualenv path on the Web tab. |
| Login says the default PIN is disabled | `ADMIN_PIN=1234` on a public URL | Set a private `ADMIN_PIN` in `.env`, reload, try again. |
| `Incorrect PIN` even though it looks right | Stale value, whitespace, or app not reloaded | Edit `.env`, save, Web tab → Reload, hard-refresh `/staff`. |
| QR still contains `localhost` | `APP_BASE_URL` missing/wrong, or no reload | Set `APP_BASE_URL=https://YOURNAME.pythonanywhere.com`, reload, check `/staff` QR card. |
| “This QR code points to a local address” | Same as above | Same fix. |
| Staff login works, then randomly logs out | App restarted and `SECRET_KEY` changed, or browser blocks cookies | Set a fixed `SECRET_KEY` in `.env`; allow cookies for the site. |
| “Your session expired. Please reload…” | CSRF token missing after an app reload | Reload `/staff` and sign in again. |
| Customer ticket page says “No ticket found” | Link was opened on a different device, or local storage was cleared | The secret is in the ticket link. Re-open the original link or ask staff. |
| Ticket page never updates | Phone asleep / browser tab frozen / server down | Keep the tab open; check `/api/health`; pull to refresh. |
| `attempt to write a readonly database` | Database path outside your home or wrong permissions | Keep `DATABASE_PATH=instance/queue.db`; ensure the `instance` folder is inside `/home/YOURNAME/smartqueue`. |
| Changes do not appear | Browser cache or web app not reloaded | Web tab → Reload, then hard-refresh. |
| Everything is slow | Free plan: 1 web worker, low bandwidth | Fine for a small queue; upgrade if you need more simultaneous users. |
| Site works on computer but not phone | Not actually deployed, or QR encodes localhost | Use the `https://` address, fix `APP_BASE_URL`. |
| Free account disabled | Not renewed when PythonAnywhere asked | Log in and follow the renewal prompt/email. |

Logs live on the Web tab: **Error log** (Python errors) and **Server log**
(requests). Check the error log first.

---

## 15. Free-plan limits you should know

- **1 web app**, **1 web worker**, **512 MB disk**, **low bandwidth**.
- No custom domain on the free plan (you get `YOURNAME.pythonanywhere.com`).
- No scheduled tasks on the free plan. The app does not need them.
- Restricted outbound internet on free accounts. This app makes no outbound
  requests (QR codes are generated locally, no CDN or QR service).
- Free accounts may need periodic renewal. Watch for PythonAnywhere emails.
- The in-memory rate limiter assumes one worker, which matches the free plan. If
  you later upgrade and add workers, move rate limiting to the database or a
  shared cache.

If you outgrow the free plan, the same code runs on any Python host that supports
Flask and a persistent disk. Keep `instance/queue.db` backed up before migrating.

---

## 16. Security checklist before go-live

- [ ] `APP_BASE_URL` is the real `https://` address.
- [ ] `ADMIN_PIN` is not `1234`, is not your name, and is not guessable.
- [ ] `SECRET_KEY` is a long random value and is not shared.
- [ ] `COOKIE_SECURE=1`.
- [ ] The site opens over HTTPS (padlock).
- [ ] `/staff` requires the PIN; `/api/admin/state` returns 401 without login.
- [ ] `/display` and `/` show ticket numbers only, never names.
- [ ] The ticket URL (`/ticket?id=...#token=...`) is treated as private.
- [ ] `.env`, `instance/`, and backups are not in a public repo.
- [ ] You have downloaded a database backup.
- [ ] You have scanned the printed QR from a phone on mobile data.

### Known security limitations (honest list)

- Staff auth is **one shared PIN**, not individual user accounts. Anyone with the
  PIN has full queue control. Rotate it if staff leave.
- The ticket secret is stored in the browser and in the URL fragment. Anyone with
  the full ticket link can view that ticket. Do not post ticket links publicly.
- SQLite is not encrypted at rest. Protect the PythonAnywhere account and the
  database backups.
- Rate limiting is per IP and in memory. Many customers behind one venue Wi-Fi
  share a public IP; limits are set high enough for normal use, but a determined
  attacker with many IPs can still send traffic.
- The app stores optional phone numbers but **does not send SMS**. The field is
  for staff reference only.
- The “AI camera” is a local browser demo (motion sampling), not a trained
  people-detection model. No video is uploaded.
- One queue only (`QUEUE_SLUG=main`). Multiple counters/services would need a
  schema and API change.
- Free hosting is suitable for a small venue. It is not a high-availability
  system; if the host is down, the queue is unavailable.

---

## 17. Go-live checklist

- [ ] Account created and web app reloaded.
- [ ] `/api/health` returns `ok`.
- [ ] QR card shows the public URL (no localhost warning).
- [ ] QR downloaded and printed/displayed at the entrance.
- [ ] Staff PIN changed and tested.
- [ ] Two phones joined at the same time; numbers were different.
- [ ] Double-tap created only one ticket.
- [ ] Staff **Call next / Mark served / Skip / Recall / Remove** all tested.
- [ ] Phone ticket updated after staff action.
- [ ] Display board showed ticket numbers only.
- [ ] Phone test done on mobile data.
- [ ] Database backup downloaded.
- [ ] Staff know the PIN and the `/staff` URL.
- [ ] Someone knows how to reload the app and restore a backup.

---

## 18. What was tested automatically vs. what you must test

**Automated (run locally with `python -m unittest discover -s tests -v`):**

- Sequential and concurrent ticket assignment (20 parallel joins → 20 unique
  sequential numbers).
- Server-side validation and input sanitisation.
- Idempotency (retry returns the same ticket, no duplicate).
- Ticket access requires the secret token.
- Public status contains no names/phones.
- Admin login, CSRF protection, logout, and default-PIN lockout.
- Call next / serve / skip / recall / remove.
- Feedback storage.
- Rate limiting.
- QR SVG/PNG generation.
- Static page routing and that private files (`.env`, `app.py`, `queue_logic.py`)
  are not downloadable.
- Security headers and `Cache-Control: no-store` on API responses.

**Not tested by the developer (you must do these):**

- Real deployment on your PythonAnywhere account.
- Scanning a physical printed QR with an Android/iPhone camera.
- Cross-device sync over mobile data (developer tested separate browser tabs on
  one machine against the shared server, not two physical networks).
- Printing quality on your printer.
- Your real camera permission prompt and lighting conditions.
- Free-tier bandwidth/worker behaviour under your actual crowd size.
- Long-term account renewal and data retention on the host.
