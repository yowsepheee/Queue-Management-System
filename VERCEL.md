# Deploy Smart Queue to Vercel + Supabase

This keeps the same frontend, pages, QR codes, admin controls, and queue rules.
Only persistent storage changes: SQLite is replaced by Supabase PostgreSQL when
`DATABASE_URL` is set. Local SQLite still works when it is unset.

## 1. Create the Supabase database

1. Create a free project at <https://supabase.com>.
2. Open **SQL Editor → New query**.
3. Paste the entire contents of [`supabase/schema.sql`](supabase/schema.sql).
4. Click **Run**. It is safe to re-run.

Optional: to copy an existing local `instance/queue.db`, run:

```powershell
python -m pip install -r requirements.txt
$env:DATABASE_URL = "postgresql://..."
python supabase/migrate_sqlite_to_postgres.py
```

Skip that command to start with an empty queue.

## 2. Get the connection string

In Supabase: **Project Settings → Database → Connection string → URI**.

Prefer the **transaction pooler** address (usually port `6543`). It works best
with Vercel serverless functions. Keep the password private.

## 3. Import into Vercel

1. Push this folder to a Git repository (GitHub/GitLab/Bitbucket).
2. In Vercel, choose **Add New → Project** and import that repository.
3. Framework preset: **Other**. Root directory: the folder containing
   `api/index.py`, `app.py`, and `vercel.json`.
4. Add these Environment Variables:

| Variable | Example | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres.PROJECT:PASSWORD@aws-0-REGION.pooler.supabase.com:6543/postgres` | Required. Use Supabase URI, never a JSON API URL. |
| `SECRET_KEY` | 64 random hex characters | Generate with `python -c "import secrets; print(secrets.token_hex(32))"`. Set for Production, Preview, and Development. |
| `ADMIN_PIN` | `865241` | Private staff PIN. Do **not** use `1234` in production. |
| `COOKIE_SECURE` | `1` | Required so the admin cookie is HTTPS-only. |
| `APP_BASE_URL` | `https://YOUR-PROJECT.vercel.app` | Your real Vercel URL, no trailing slash. Use a custom domain if you have one. |
| `SERVICE_NAME` | `General Service` | Optional. |
| `QUEUE_SLUG` | `main` | Optional. |
| `MAX_QUEUE_SIZE` | `200` | Optional safety cap. |

5. Deploy. Vercel installs `requirements.txt`, then `api/index.py` exports the
   same Flask `app` used locally.

## 4. Verify the deployment

Open each URL and check:

| URL | Expected |
|---|---|
| `/api/health` | `{"ok":true,"service":"smart-queue"}` |
| `/join` | Join page loads and submits without `405` |
| `/staff` | PIN gate appears; staff PIN works |
| `/display` | Public display loads |
| `/api/public/qr.svg` | QR image appears |
| `/api/public/status` | Shows `joinUrl` with your Vercel domain, never localhost |

Then complete the manual flow in [`DEPLOYMENT.md`](DEPLOYMENT.md): join on a
phone, open the ticket, call/serve/skip from staff, and watch the display update.
Scan the printed/downloaded QR with a real phone on mobile data.

## 5. Database behavior

- All queue data is stored in Supabase, so it survives Vercel deployments and
  cold starts.
- Ticket numbering is serialized with a PostgreSQL transaction advisory lock.
  `queue.ticket_num` also has a unique constraint as a final guard.
- Ticket secrets are stored only as SHA-256 hashes. Public status never returns
  names, phone numbers, notes, or token hashes.
- Connections are opened per operation and explicitly closed. No `/var/task`
  or `/tmp` database writes happen in the serverless runtime.
- The rate limiter is in-process, so limits apply per active serverless instance
  rather than globally. Supabase/Postgres still protects queue integrity.

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `OSError: Read-only file system: '/var/task/instance'` | `DATABASE_URL` missing, so SQLite is still active | Add `DATABASE_URL` and redeploy. |
| `relation "queue" does not exist` | `supabase/schema.sql` was not run | Run it in Supabase SQL Editor. |
| `password authentication failed` | Wrong pooler password or user | Copy the URI again from Supabase. |
| `Admin login is disabled` | `ADMIN_PIN=1234` on a public URL | Set a private `ADMIN_PIN`. |
| QR points to localhost | `APP_BASE_URL` missing or still local | Set `APP_BASE_URL=https://YOUR-PROJECT.vercel.app`. |
| `500` after deploy | Check Vercel runtime logs | Confirm `SECRET_KEY` and `DATABASE_URL` exist for Production. |

## 7. Local development after this change

Without `DATABASE_URL`, nothing changes:

```powershell
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

Open <http://localhost:5000>. To test the exact production backend locally, set
`DATABASE_URL` in `.env` and run the optional tests:

```powershell
$env:DATABASE_URL = "postgresql://..."
python -m unittest tests.test_postgres_backend -v
```
