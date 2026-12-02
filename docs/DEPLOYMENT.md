# Gist Deployment, Security & Disaster Recovery Guide

Gist runs on **Supabase Postgres + Supabase Auth**, a stateless **FastAPI API** (`backend/main.py` on Vercel), an independent **sync worker** (`python -m worker.sync` on GitHub Actions or any always-on Linux/container host), and a **Vite React SPA** (`frontend/`).

---

## 1. Prerequisites & Key Management

Before deploying, generate a dedicated Fernet encryption key and save it in your **password manager**:

```bash
./backend/.venv/bin/python scripts/setup_supabase_roles.py --generate-key
```

> **CRITICAL:** `APP_ENCRYPTION_KEY` encrypts every user's stored Telegram session string, Telegram API hash, and Gemini API key at rest via `MultiFernet`. Losing `APP_ENCRYPTION_KEY` makes all stored user credentials permanently unrecoverable. To rotate keys safely later, set `APP_ENCRYPTION_KEY=<new>` and `APP_ENCRYPTION_KEY_OLD=<old>`, run `python scripts/rotate_secrets.py --apply`, and remove `APP_ENCRYPTION_KEY_OLD` after verification.

---

## 2. Supabase Project Provisioning & Database Setup

1. **Create Supabase Project:**
   - Note your **Project URL** (`https://<project-ref>.supabase.co`), **Publishable/Anon key** (`sb_publishable_...`), and **Secret/Service Role key** (`sb_secret_...`).
   - Direct `db.<project-ref>.supabase.co` resolves to IPv6 unless IPv4 add-on is enabled. Use the **Supavisor Pooler host** shown under *Connect -> Connection String* (for example `aws-1-ap-northeast-2.pooler.supabase.com`):
     - **Transaction Pooler (port `6543`)** for `DATABASE_URL_BACKEND` (`prepare_threshold=None` already enabled in `Database`).
     - **Session Pooler (port `5432`)** for `DATABASE_URL_WORKER`, `supabase db push`, `pg_dump`, and migration scripts on IPv4 runners (Vercel & GitHub Actions).

2. **Push Idempotent Migrations:**
   ```bash
   supabase link --project-ref <project-ref>
   supabase db push
   supabase db lint --level warning
   ```

3. **Set Passwords on Least-Privilege Roles (`app_backend`, `app_worker`):**
   ```bash
   ADMIN_DATABASE_URL="postgresql://postgres.<project-ref>:<DB_ADMIN_PASSWORD>@<POOLER_HOST>:5432/postgres" \
   APP_BACKEND_PASSWORD="<strong-random-password-1>" \
   APP_WORKER_PASSWORD="<strong-random-password-2>" \
     ./backend/.venv/bin/python scripts/setup_supabase_roles.py
   ```
   Build runtime URIs using those passwords:
   - `DATABASE_URL_BACKEND`: `postgresql://app_backend.<project-ref>:<APP_BACKEND_PASSWORD>@<POOLER_HOST>:6543/postgres`
   - `DATABASE_URL_WORKER`: `postgresql://app_worker.<project-ref>:<APP_WORKER_PASSWORD>@<POOLER_HOST>:5432/postgres`

4. **Configure Auth URLs, Google OAuth & Custom SMTP:**
   - See [SUPABASE_AUTH_SETUP.md](file:///Users/partish/Downloads/VS%20Code/Pri's%20projects/campus-pulse/docs/SUPABASE_AUTH_SETUP.md) for the exact Site URL (`https://gist-steel.vercel.app`), PKCE redirect allowlist, Google OAuth configuration, and **Custom SMTP** requirements (required for public sign-ups because Supabase's built-in mailer is capped at 2 emails/hour).

5. **Free-Tier Pausing Note:**
   - Supabase pauses Free Plan projects after **7 days** of low database query activity (restorable within 1 year in the dashboard). `.github/workflows/sync.yml` runs `python -m worker.sync` every 10 minutes via the Session Pooler, generating steady Postgres queries that keep the database active while also performing daily maintenance purges (`00:00-00:14 UTC`).

---

## 3. Environment Variables by Deployment Surface

Never expose `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL_BACKEND`, `DATABASE_URL_WORKER`, or `APP_ENCRYPTION_KEY` to Vite frontend builds (`scripts/check_frontend_bundle.py` enforces this in CI).

### Frontend (`frontend/` built by Vite on Vercel)
| Variable | Required | Description |
| :--- | :--- | :--- |
| `VITE_SUPABASE_URL` | Yes | Public Supabase Project URL (`SUPABASE_URL`, e.g. `https://<ref>.supabase.co`) |
| `VITE_SUPABASE_PUBLISHABLE_KEY` *(or `VITE_SUPABASE_ANON_KEY`)* | Yes | Public Supabase publishable / `anon` key only (never `service_role`) |

### Backend API (`backend/` on Vercel / ASGI Host)
| Variable | Required | Description |
| :--- | :--- | :--- |
| `APP_ENV` | Yes (prod) | `production` (Vercel sets `VERCEL=1` / `VERCEL_ENV=production`) |
| `DATABASE_URL_BACKEND` | Yes | Supavisor Transaction Pooler URL (port `6543`, `app_backend` role) |
| `SUPABASE_URL` | Yes | `https://<project-ref>.supabase.co` (JWKS + Admin API endpoint) |
| `SUPABASE_SERVICE_ROLE_KEY` | Yes | Server-only Supabase secret key for `DELETE /api/me` |
| `APP_ENCRYPTION_KEY` | Yes | Valid Fernet key from password manager (`APP_ENCRYPTION_KEY_OLD` during rotation) |
| `ALLOWED_ORIGINS` | Yes | Explicit comma-separated origins (e.g. `https://gist-steel.vercel.app`; `*` is rejected) |
| `GITHUB_DISPATCH_TOKEN` | Recommended | Fine-grained PAT (`actions:write` only) to wake the sync workflow on `POST /api/sync` |
| `GITHUB_REPO` | Recommended | `<owner>/<repo>` (e.g. `PartishThero/gist`) paired with `GITHUB_DISPATCH_TOKEN` |
| `TRUSTED_PROXIES` | Optional | Comma-separated proxy IP/CIDRs permitted to supply `X-Forwarded-For` |

### Sync Worker (`.github/workflows/sync.yml` or Always-On Host)
| Variable | Required | Description |
| :--- | :--- | :--- |
| `DATABASE_URL_WORKER` | Yes | Supavisor Session Pooler URL (port `5432`, `app_worker` role) |
| `APP_ENCRYPTION_KEY` | Yes | Same Fernet key as backend (`APP_ENCRYPTION_KEY_OLD` supported for rotation) |

### Encrypted Backup Job (`.github/workflows/backup.yml`)
| Secret | Required | Description |
| :--- | :--- | :--- |
| `DATABASE_BACKUP_URL` | Yes | Session Pooler URI (port `5432`, owner/`postgres` role) for `pg_dump` |
| `BACKUP_ENCRYPTION_KEY` | Yes | Dedicated Fernet key (stored separately from DB; falls back to `APP_ENCRYPTION_KEY` if omitted) |

---

## 4. CI & Deployment Guardrails

`.github/workflows/ci.yml` executes on every push and pull request:
1. **Lint & Type Checks:** `ruff check`, `mypy`, Vite `tsc --noEmit`, `vite build`, and `vitest run`.
2. **Bundle Secret Scan:** `python scripts/check_frontend_bundle.py --dist frontend/dist` fails immediately if `service_role`, `sb_secret_`, Postgres URLs, or backend secrets appear in built JS/CSS/HTML assets.
3. **Throwaway Postgres Migration & Integration Suite:** Boots a clean `postgres:17` container, applies `supabase/migrations/` twice cleanly to verify idempotency, and runs the full `pytest` suite including RLS isolation, JWT verification, concurrency/SKIP LOCKED, API hardening, and encrypted backup/restore round-trip verification.

Enable **GitHub Branch Protection** requiring both `frontend` and `backend-migrations-and-tests` checks (and Vercel **Deployment Checks**) so failed migrations or tests block production deploys.

---

## 5. Encrypted Backups & Tested Restore Procedure

Because Supabase Free plans do not include automated Point-in-Time Recovery (PITR), `.github/workflows/backup.yml` runs `pg_dump` daily (`02:15 UTC`), encrypts the dump in-memory/streamed with Fernet (`scripts/backup_restore.py`), and uploads only `.dump.enc` to GitHub Actions artifacts (30-day retention).

### Manual Backup
```bash
DATABASE_BACKUP_URL="postgresql://postgres.<ref>:<PW>@<POOLER_HOST>:5432/postgres" \
BACKUP_ENCRYPTION_KEY="<BACKUP_FERNET_KEY>" \
  python scripts/backup_restore.py backup --output gist-public.dump.enc
```

### Verified Restore Procedure (Disaster Recovery / Throwaway Verification)
> This procedure is continuously verified against a fresh Postgres instance in `backend/tests/test_api_hardening_phase7.py`.

1. Provision a target Postgres database and run migrations first:
   ```bash
   supabase db push
   ```
2. Decrypt and restore `public` table data atomically onto the migrated schema:
   ```bash
   DATABASE_RESTORE_URL="postgresql://postgres.<ref>:<PW>@<POOLER_HOST>:5432/postgres" \
   BACKUP_ENCRYPTION_KEY="<BACKUP_FERNET_KEY>" \
     python scripts/backup_restore.py restore \
       --input gist-public.dump.enc \
       --data-only
   ```
   *(On an empty self-hosted Postgres database containing both `auth` and `public`, run `backup --include-auth` and `restore --clean` directly without `--data-only`.)*
3. Re-run `./backend/.venv/bin/python scripts/setup_supabase_roles.py` to confirm `app_backend` and `app_worker` passwords/grants remain intact, then call `GET /api/health` (`{"ok": true, "db": "ok"}`).
