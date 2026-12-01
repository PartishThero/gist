# Campus Pulse — Telegram College Group Dashboard

A calm, structured dashboard that extracts **important academic updates, events, and lost & found** from a noisy college Telegram group using **Telethon** (regular member read-only access) + **Gemini Flash** (free-tier-safe batching).

## Why it works on Gemini Free Tier
- **Batching (`10–30 messages = 1 request`):** Instead of calling Gemini on every chat message, messages are pre-filtered locally (dropping `"ok"`, `"thanks"`, stickers, empty chatter) and sent together as one contextual transcript.
- **Hidden/Hinglish context aware:** Captures attached PDF filenames, reply chains, reaction counts, and casual Hinglish (`"jury ka pdf"`, `"kal 9 baje class room 204"`), and strips dramatic/sassy professor tone down to the actual deadline or rule.
- **3 clean sections:**
  1. **Academic & Important** (Classes, labs, juries, deadlines, PDFs/notes, forms, prof notices)
  2. **Events & Clubs**
  3. **Lost & Found**

---

## Quick Start (Local on Mac)

### 1. Configure `.env`
```bash
cp .env.example .env
```
Fill in:
- `TELEGRAM_API_ID` & `TELEGRAM_API_HASH` from [my.telegram.org](https://my.telegram.org)
- `GEMINI_API_KEY` from [Google AI Studio](https://aistudio.google.com/)
- `VIP_SENDERS` (optional), e.g. `Prof. Mehta:Prof,Ananya:@ananya_cr:CR`

### 2. Log in to Telegram once & get your Group ID
```bash
./backend/.venv/bin/python -m backend.scripts.auth_telegram
```
Copy the printed `TELEGRAM_GROUP_ID` for your college group into `.env` (and keep `TELEGRAM_SESSION_STRING` safe if deploying later).

### 3. Start Backend & Frontend
Terminal 1 (API):
```bash
./backend/.venv/bin/uvicorn backend.app.main:app --reload --port 8000
```
Terminal 2 (UI):
```bash
cd frontend && npm run dev
```
Open `http://localhost:5173`.

---

## ₹0 Always-On Cloud Deployment (No Mac Open, No Credit Card)
Because `sync_once()` runs as a quick stateless pull (not a 24/7 socket), you can host it for ₹0:
1. Build frontend (`cd frontend && npm run build`) — FastAPI automatically serves `frontend/dist`.
2. Deploy to **Render Free Web Service** (uses `render.yaml`) with `TELEGRAM_SESSION_STRING` & `GEMINI_API_KEY` set in Render environment variables.
3. Set `SECRET_SYNC_TOKEN` in Render, then add a free **cron-job.org** job to `POST https://<your-app>.onrender.com/api/sync` with header `X-Sync-Token: <token>` every 15–20 minutes.
   *(Note: Render's free filesystem resets on redeploy; for permanent cloud storage across redeploys, connect a free Supabase Postgres DB later.)*
