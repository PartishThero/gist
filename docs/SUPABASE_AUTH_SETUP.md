# Gist Supabase Auth & Security Configuration

This guide lists the exact Supabase Auth configuration required for production (`https://gist-steel.vercel.app`) and local development.

## 1. URL Configuration (Supabase Dashboard -> Authentication -> URL Configuration)

- **Site URL:** `https://gist-steel.vercel.app`
- **Additional Redirect URLs (Allowlist):**
  - `https://gist-steel.vercel.app/**`
  - `https://gist-steel.vercel.app/auth/confirm`
  - `https://gist-steel.vercel.app/auth/callback`
  - `https://gist-steel.vercel.app/reset-password`
  - `http://localhost:5173/**`
  - `http://127.0.0.1:8000/**`

## 2. Google OAuth Provider (Authentication -> Sign In / Providers -> Google)

- **Authorized Redirect URI in Google Cloud Console:**
  - `https://maqbyooopnciyxqameku.supabase.co/auth/v1/callback`
- Enable **Google** in the Supabase Auth Providers dashboard with the Google OAuth Client ID and Client Secret (`SUPABASE_AUTH_EXTERNAL_GOOGLE_CLIENT_ID` / `SUPABASE_AUTH_EXTERNAL_GOOGLE_SECRET`).
- Frontend calls `supabase.auth.signInWithOAuth({ provider: 'google', options: { redirectTo: window.location.origin + '/auth/callback' } })` over PKCE (`flowType: 'pkce'`).

## 3. Email Confirmation & Custom SMTP (Critical for Production)

Supabase's built-in email sender only delivers to project team members and is capped at **2 emails/hour**, which breaks public sign-ups and password resets.

1. Keep **Confirm email** enabled (`enable_confirmations = true`).
2. Keep Supabase Auth **Rate Limits** enabled (`sign_in_sign_ups = 30 / 5m`, `token_refresh = 150 / 5m`, `token_verifications = 30 / 5m`, `max_frequency = 60s`).
3. Configure **Authentication -> SMTP Settings -> Custom SMTP** (e.g., Resend, Postmark, AWS SES, or SendGrid) with verified domain DKIM/SPF records before opening public sign-ups.
4. *(Optional future hardening)* For open public sign-ups, enable Cloudflare Turnstile under **Authentication -> Bot and Abuse Protection** (`[auth.captcha]`).

## 4. Database Pooler & Roles (`aws-1-ap-northeast-2`)

- **Vercel / Serverless FastAPI (`DATABASE_URL_BACKEND`):** Supavisor **Transaction Mode** on port `6543` (`user=app_backend.maqbyooopnciyxqameku`, `prepare_threshold=None`).
- **GitHub Actions Sync Worker (`DATABASE_URL_WORKER`):** Supavisor **Session Mode** on port `5432` (`user=app_worker.maqbyooopnciyxqameku`).
- **Admin CLI / Migrations (`supabase db push`):** Supavisor **Session Mode** on port `5432` (`user=postgres.maqbyooopnciyxqameku`, since `db.maqbyooopnciyxqameku.supabase.co` is IPv6-only).

## 5. Required Environment Variables

| Variable | Where | Purpose |
| :--- | :--- | :--- |
| `VITE_SUPABASE_URL` | Frontend build / Vercel | `https://maqbyooopnciyxqameku.supabase.co` |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | Frontend build / Vercel | Supabase publishable (`sb_publishable_...`) key |
| `SUPABASE_URL` | Backend (Vercel) | Used for JWKS URL (`.../auth/v1/.well-known/jwks.json`), `iss`, and Admin API |
| `SUPABASE_SERVICE_ROLE_KEY` | Backend only (Vercel secret) | Server-side `DELETE /api/me` Auth Admin deletion (`NEVER` expose to frontend) |
| `ALLOWED_ORIGINS` | Backend (Vercel) | Explicit comma-separated CORS origins (e.g. `https://gist-steel.vercel.app`) |
| `DATABASE_URL_BACKEND` | Backend (Vercel) | Postgres Transaction Pooler URI for `app_backend` role |
| `APP_ENCRYPTION_KEY` | Backend + Worker | Fernet key for encrypting Telegram sessions and Gemini API keys |
