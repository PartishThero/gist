# Gist — Simple Stateless Telegram Group Planner

A clean, database-free planner dashboard hosted on **Vercel** that turns Telegram group chats into an organized planner using **Telethon** and **Gemini Flash**.

Everything (your Telegram session, monitored group chats, Gemini API key, personal todos, edits, and synced items) is stored right in your browser (`localStorage`). The FastAPI backend on Vercel is completely stateless — no database, no sign-up, and zero required environment variables.

## Deploy to Vercel

1. Push/import this repo into Vercel (`vercel.json` automatically serves `frontend/` via Vite and `backend/` via FastAPI under `/api/*`).
2. Open your deployed URL, follow **1. Telegram / 2. Gemini Key / 3. Groups** (or click the Connections icon), log in with Telegram (API ID, API Hash, phone + OTP), add your Gemini key & groups, and click **Sync**.

## Local Development

```bash
python3 -m venv backend/.venv
./backend/.venv/bin/pip install -r backend/requirements.txt
cd frontend && npm install && npm run build && cd ..
./backend/.venv/bin/uvicorn backend.app.main:app --reload --port 8000
```

Or run backend (`:8000`) and Vite dev server (`:5173`) separately:

```bash
./backend/.venv/bin/uvicorn backend.app.main:app --reload --port 8000
cd frontend && npm run dev
```
