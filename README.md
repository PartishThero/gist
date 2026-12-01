# Campus Pulse — Multi-User BYOK Telegram Planner

A calm, time-aware planner dashboard that turns noisy Telegram class, club, and announcement group chats into a unified planner using **Telethon** (user-authenticated read-only sync) and **Gemini Flash** (free-tier batch extraction).

## Features
- **Public Multi-User Workspaces (Strict BYOK):** Users register/sign in with isolated accounts and enter their own Google AI Studio **Gemini API key**, their own `my.telegram.org` **Telegram API ID & Hash** (Phone + OTP + optional 2FA), and pick **multiple group chats**.
- **Encrypted at Rest:** User Telegram `StringSession`s, API hashes, and Gemini keys are Fernet-encrypted via `APP_ENCRYPTION_KEY`.
- **Time-Aware Planner Feed:** Lifecycles (`Overdue`, `Today`, `Tomorrow`, `Next 7 days`, `Later`, `No date / FYI`, `Done & Past`), urgency proximity & decay, supersede follow-ups, multi-group filtering & source badges, quick personal todo (`↵`), intra-bucket reorder, Focus mode, and `⌘K` search.

---

## Local Quick Start (Mac / Linux)

1. Install backend & frontend dependencies:
```bash
python3 -m venv backend/.venv
./backend/.venv/bin/pip install -r backend/requirements.txt
cd frontend && npm install && npm run build && cd ..
```

2. Optional `.env` (for defaults or admin workspace import):
```bash
cp .env.example .env
```

3. Start the app:
```bash
./backend/.venv/bin/uvicorn backend.app.main:app --reload --port 8000
```
Open `http://127.0.0.1:8000`, create your account, click **Connections** (`Connect setup`), add your Gemini API key, log in with Telegram, and select one or more group chats to sync.

*(For frontend hot-reload dev: run `cd frontend && npm run dev` alongside Uvicorn on port `8000`.)*

---

## Cloud Deployment (Render / VPS)
1. Deploy via `render.yaml` (`pip install -r backend/requirements.txt && cd frontend && npm install && npm run build` -> `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`).
2. Ensure `APP_ENCRYPTION_KEY` is set (generated automatically by `render.yaml`).
3. For persistent multi-user storage across deploys on cloud PaaS, mount a persistent disk for `DATABASE_PATH=/var/data/campus_pulse.db`.
