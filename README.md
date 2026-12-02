# Gist — Personal BYOK Telegram Group Planner

A calm, time-aware planner dashboard that turns noisy Telegram group chats into a unified planner using **Telethon** (user-authenticated read-only sync), **Gemini Flash** (free-tier batch extraction), **Supabase Auth + Postgres (with forced RLS)**, and an async background **sync worker**.

---

## Architecture

- **Frontend (`frontend/`):** React + TypeScript + Tailwind + `@supabase/supabase-js` (PKCE sign-in, Google OAuth, password reset, bearer auth with single-flight refresh).
- **Backend (`backend/`):** Stateless FastAPI (`backend/main.py` -> `backend/app/main.py`) on Vercel; verifies Supabase JWKS JWTs, connects via Supavisor Transaction Pooler (`app_backend` least-privilege `NOBYPASSRLS` role), and enqueues `sync_jobs`.
- **Sync Worker (`worker/sync.py`):** Runs on GitHub Actions every 10 minutes (`.github/workflows/sync.yml`, plus on-demand `workflow_dispatch`) or continuously via `--loop`; claims jobs with `SKIP LOCKED`, respects daily Gemini quotas, handles Telegram `FloodWait`/`needs_reauth`, and purges expired rows daily.
- **Encrypted at Rest:** User Telegram sessions, API hashes, and Gemini keys are Fernet-encrypted via `APP_ENCRYPTION_KEY` (`MultiFernet` supported with `scripts/rotate_secrets.py`).

---

## Local Quick Start (Mac / Linux)

1. Configure `.env` from `.env.example` (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL_BACKEND`, `DATABASE_URL_WORKER`, `APP_ENCRYPTION_KEY`, `ALLOWED_ORIGINS`, `VITE_SUPABASE_URL`, `VITE_SUPABASE_PUBLISHABLE_KEY`).
2. Install dependencies & build frontend:
   ```bash
   python3 -m venv backend/.venv
   ./backend/.venv/bin/pip install -r backend/requirements.txt
   cd frontend && npm install && npm run build && cd ..
   ```
3. Run tests and dev server:
   ```bash
   ./backend/.venv/bin/pytest -v
   ./backend/.venv/bin/uvicorn backend.app.main:app --reload --port 8000
   ```

---

## Production Deployment & Backups

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) and [docs/SUPABASE_AUTH_SETUP.md](docs/SUPABASE_AUTH_SETUP.md) for:
- Supabase project creation, `supabase db push`, and `scripts/setup_supabase_roles.py`
- Environment variable tables for Frontend, Backend, Worker, and Backups
- CI secret-leak check (`scripts/check_frontend_bundle.py`) and throwaway Postgres migration tests
- Daily encrypted `pg_dump` backups (`.github/workflows/backup.yml`) and verified `pg_restore` procedure (`scripts/backup_restore.py`)
