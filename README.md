# Gist — Personal BYOK Telegram Group Planner

A calm, time-aware planner dashboard that turns noisy Telegram group chats into a unified planner using **Telethon** (user-authenticated read-only sync) and **Gemini Flash** (free-tier batch extraction).

## Features
- **Public Multi-User Workspaces (Strict BYOK):** Users register/sign in with isolated accounts and connect their own Google AI Studio **Gemini API key**, their own `my.telegram.org` **Telegram API ID & Hash** (Phone + OTP + optional 2FA), and **multiple group chats**.
- **Encrypted at Rest:** User Telegram sessions, API hashes, and Gemini keys are Fernet-encrypted via `APP_ENCRYPTION_KEY`.
- **Time-Aware Planner Feed:** Lifecycles (`Overdue`, `Today`, `Tomorrow`, `Next 7 days`, `Later`, `No date / FYI`, `Done & Past`), urgency proximity & decay, supersede follow-ups, multi-group filtering & source badges, quick personal todo (`↵`), intra-bucket reorder, Focus mode, and `⌘K` search.

---

## Deploying to Vercel

1. Import `PartishThero/gist` into [Vercel](https://vercel.com/new) (uses `vercel.json`, `api/index.py`, and root `requirements.txt`).
2. Add Environment Variable in Vercel Project Settings:
   - `APP_ENCRYPTION_KEY`: any strong random passphrase (keeps encrypted user credentials readable across deployments).
3. Deploy — Vercel builds `frontend/dist` and exposes FastAPI under `/api/*`.

> **Persistence note for Vercel:** Vercel serverless functions use an ephemeral `/tmp` filesystem (`/tmp/gist.db` by default when `VERCEL=1`), so SQLite data resets when serverless instances recycle. For permanent multi-user persistence, host on a persistent server (`render.yaml` with a persistent disk mounted at `DATABASE_PATH`) or wire `DATABASE_PATH` to persistent storage.

---

## Local Quick Start (Mac / Linux)

```bash
python3 -m venv backend/.venv
./backend/.venv/bin/pip install -r backend/requirements.txt
cd frontend && npm install && npm run build && cd ..
./backend/.venv/bin/uvicorn backend.app.main:app --reload --port 8000
```
Open `http://127.0.0.1:8000`, create an account, click **Connect setup**, add your Gemini API key, log in with Telegram, and choose the group chats you want to monitor.
