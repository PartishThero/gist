-- Gist Supabase Postgres Schema, Roles, Indexes, and RLS (Phase 1)
-- Safe to re-run: all statements are idempotent and contain no hardcoded passwords.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. Least-privilege application roles (non-owner, NOBYPASSRLS)
-- Passwords must be set out-of-band via ALTER ROLE ... WITH PASSWORD ...
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_backend') THEN
        CREATE ROLE app_backend LOGIN NOBYPASSRLS NOINHERIT;
    ELSE
        ALTER ROLE app_backend NOBYPASSRLS NOINHERIT;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_worker') THEN
        CREATE ROLE app_worker LOGIN NOBYPASSRLS NOINHERIT;
    ELSE
        ALTER ROLE app_worker NOBYPASSRLS NOINHERIT;
    END IF;
END
$$;

-- ---------------------------------------------------------------------------
-- 2. Application Tables (public schema; no triggers on auth schema)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.profiles (
    id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    email text NOT NULL DEFAULT '',
    display_name text NOT NULL DEFAULT '',
    timezone text NOT NULL DEFAULT 'Asia/Kolkata',
    info_archive_days integer NOT NULL DEFAULT 7 CHECK (info_archive_days >= 1),
    gemini_daily_limit integer NOT NULL DEFAULT 250 CHECK (gemini_daily_limit >= 1),
    group_title text NOT NULL DEFAULT 'Workspace',
    settings jsonb NOT NULL DEFAULT '{}'::jsonb,
    legacy_id integer,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.user_secrets (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    gemini_api_key_enc text NOT NULL DEFAULT '',
    gemini_key_hint text NOT NULL DEFAULT '',
    gemini_key_status text NOT NULL DEFAULT 'unset'
        CHECK (gemini_key_status IN ('unset', 'active', 'invalid')),
    last_error text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.telegram_connections (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    telegram_api_id bigint,
    telegram_api_hash_enc text NOT NULL DEFAULT '',
    telegram_session_string_enc text NOT NULL DEFAULT '',
    telegram_phone_hint text NOT NULL DEFAULT '',
    telegram_display_name text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'disconnected'
        CHECK (status IN ('active', 'needs_reauth', 'disconnected')),
    last_error text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.telegram_login_flows (
    flow_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    phone text NOT NULL,
    api_id bigint NOT NULL CHECK (api_id >= 1),
    api_hash_enc text NOT NULL,
    phone_code_hash text NOT NULL,
    temp_session_enc text NOT NULL,
    step text NOT NULL DEFAULT 'awaiting_code'
        CHECK (step IN ('awaiting_code', 'awaiting_password')),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS public.monitored_groups (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    chat_id text NOT NULL,
    title text NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    last_msg_id bigint NOT NULL DEFAULT 0,
    last_batch_tail jsonb NOT NULL DEFAULT '[]'::jsonb,
    last_synced_at timestamptz,
    legacy_id integer,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_monitored_groups_user_chat UNIQUE (user_id, chat_id)
);

CREATE TABLE IF NOT EXISTS public.updates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    group_id uuid REFERENCES public.monitored_groups(id) ON DELETE CASCADE,
    group_title text NOT NULL DEFAULT '',
    section text NOT NULL CHECK (section IN ('academic', 'events', 'lost_found')),
    tag text NOT NULL DEFAULT 'INFO',
    kind text NOT NULL DEFAULT 'info' CHECK (kind IN ('deadline', 'event', 'info')),
    subject text,
    title text NOT NULL,
    summary text NOT NULL DEFAULT '',
    urgency integer NOT NULL DEFAULT 3 CHECK (urgency BETWEEN 1 AND 5),
    due_date date,
    due_time time,
    confidence double precision NOT NULL DEFAULT 1.0
        CHECK (confidence >= 0.0 AND confidence <= 1.0),
    supersedes_id bigint,
    sender_name text NOT NULL DEFAULT '',
    sender_role text NOT NULL DEFAULT '',
    primary_msg_id bigint,
    source text CHECK (source IS NULL OR source IN ('telegram', 'personal', 'demo')),
    source_msg_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
    attachment_name text NOT NULL DEFAULT '',
    original_excerpt text NOT NULL DEFAULT '',
    telegram_link text NOT NULL DEFAULT '',
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'done', 'pinned')),
    is_demo boolean NOT NULL DEFAULT false,
    is_personal boolean NOT NULL DEFAULT false,
    manual_order integer,
    dismissed_at timestamptz,
    edited_by_user boolean NOT NULL DEFAULT false,
    acknowledged_at timestamptz,
    first_seen_at timestamptz,
    last_seen_at timestamptz,
    snoozed_until timestamptz,
    history jsonb NOT NULL DEFAULT '[]'::jsonb,
    suggested_change jsonb,
    legacy_id integer,
    msg_timestamp timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_updates_user_group_msg UNIQUE (user_id, group_id, primary_msg_id)
);

CREATE TABLE IF NOT EXISTS public.user_state (
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    key text NOT NULL,
    value text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS public.user_api_usage (
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    usage_date date NOT NULL,
    requests_count integer NOT NULL DEFAULT 0 CHECK (requests_count >= 0),
    messages_processed integer NOT NULL DEFAULT 0 CHECK (messages_processed >= 0),
    PRIMARY KEY (user_id, usage_date)
);

CREATE TABLE IF NOT EXISTS public.sync_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'quota_reached', 'needs_reauth')),
    requested_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    last_error text NOT NULL DEFAULT '',
    cursor_group_id uuid REFERENCES public.monitored_groups(id) ON DELETE CASCADE,
    result_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.sync_leases (
    lease_key text PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    holder_id text NOT NULL,
    acquired_at timestamptz NOT NULL DEFAULT now(),
    heartbeat_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS public.rate_limits (
    bucket_key text PRIMARY KEY,
    hits integer NOT NULL DEFAULT 0 CHECK (hits >= 0),
    window_started_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

-- ---------------------------------------------------------------------------
-- 3. Indexes for hot paths and foreign keys
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_telegram_login_flows_user
    ON public.telegram_login_flows (user_id);

CREATE INDEX IF NOT EXISTS idx_telegram_login_flows_expires
    ON public.telegram_login_flows (expires_at);

CREATE INDEX IF NOT EXISTS idx_monitored_groups_user_enabled
    ON public.monitored_groups (user_id, enabled);

CREATE INDEX IF NOT EXISTS idx_updates_user_status_due
    ON public.updates (user_id, status, due_date);

CREATE INDEX IF NOT EXISTS idx_updates_user_section
    ON public.updates (user_id, section);

CREATE INDEX IF NOT EXISTS idx_updates_group_id
    ON public.updates (group_id);

CREATE INDEX IF NOT EXISTS idx_updates_user_msg_ts
    ON public.updates (user_id, msg_timestamp DESC);

CREATE UNIQUE INDEX IF NOT EXISTS uq_updates_user_demo_msg
    ON public.updates (user_id, primary_msg_id)
    WHERE group_id IS NULL AND primary_msg_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_sync_jobs_user
    ON public.sync_jobs (user_id);

CREATE INDEX IF NOT EXISTS idx_sync_jobs_status_created
    ON public.sync_jobs (status, created_at);

CREATE UNIQUE INDEX IF NOT EXISTS uq_sync_jobs_active_user
    ON public.sync_jobs (user_id)
    WHERE status IN ('queued', 'running');

CREATE INDEX IF NOT EXISTS idx_sync_jobs_cursor_group
    ON public.sync_jobs (cursor_group_id);

CREATE INDEX IF NOT EXISTS idx_sync_leases_user
    ON public.sync_leases (user_id);

CREATE INDEX IF NOT EXISTS idx_sync_leases_expires
    ON public.sync_leases (expires_at);

CREATE INDEX IF NOT EXISTS idx_rate_limits_expires
    ON public.rate_limits (expires_at);

-- ---------------------------------------------------------------------------
-- 4. Revoke Data API access from anon/authenticated & grant least privilege
-- ---------------------------------------------------------------------------

REVOKE ALL ON TABLE
    public.profiles,
    public.user_secrets,
    public.telegram_connections,
    public.telegram_login_flows,
    public.monitored_groups,
    public.updates,
    public.user_state,
    public.user_api_usage,
    public.sync_jobs,
    public.sync_leases,
    public.rate_limits
FROM PUBLIC, anon, authenticated;

GRANT USAGE ON SCHEMA public TO app_backend, app_worker;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.profiles,
    public.user_secrets,
    public.telegram_connections,
    public.telegram_login_flows,
    public.monitored_groups,
    public.updates,
    public.user_state,
    public.user_api_usage,
    public.sync_jobs,
    public.rate_limits
TO app_backend;

GRANT SELECT ON TABLE public.profiles TO app_worker;
GRANT SELECT, UPDATE ON TABLE
    public.user_secrets,
    public.telegram_connections,
    public.monitored_groups
TO app_worker;
GRANT SELECT, INSERT, UPDATE ON TABLE
    public.updates,
    public.user_state,
    public.user_api_usage
TO app_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
    public.sync_jobs,
    public.sync_leases
TO app_worker;
GRANT SELECT, DELETE ON TABLE
    public.telegram_login_flows,
    public.rate_limits
TO app_worker;

-- ---------------------------------------------------------------------------
-- 5. Enable & force Row Level Security (defense in depth)
-- ---------------------------------------------------------------------------

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.profiles FORCE ROW LEVEL SECURITY;

ALTER TABLE public.user_secrets ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_secrets FORCE ROW LEVEL SECURITY;

ALTER TABLE public.telegram_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.telegram_connections FORCE ROW LEVEL SECURITY;

ALTER TABLE public.telegram_login_flows ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.telegram_login_flows FORCE ROW LEVEL SECURITY;

ALTER TABLE public.monitored_groups ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.monitored_groups FORCE ROW LEVEL SECURITY;

ALTER TABLE public.updates ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.updates FORCE ROW LEVEL SECURITY;

ALTER TABLE public.user_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_state FORCE ROW LEVEL SECURITY;

ALTER TABLE public.user_api_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_api_usage FORCE ROW LEVEL SECURITY;

ALTER TABLE public.sync_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_jobs FORCE ROW LEVEL SECURITY;

ALTER TABLE public.sync_leases ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_leases FORCE ROW LEVEL SECURITY;

ALTER TABLE public.rate_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.rate_limits FORCE ROW LEVEL SECURITY;

-- Backend policies (strict per-user isolation via transaction-local app.user_id)
DROP POLICY IF EXISTS backend_profiles_isolation ON public.profiles;
CREATE POLICY backend_profiles_isolation ON public.profiles
    FOR ALL TO app_backend
    USING (id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_user_secrets_isolation ON public.user_secrets;
CREATE POLICY backend_user_secrets_isolation ON public.user_secrets
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_telegram_connections_isolation ON public.telegram_connections;
CREATE POLICY backend_telegram_connections_isolation ON public.telegram_connections
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_telegram_login_flows_isolation ON public.telegram_login_flows;
CREATE POLICY backend_telegram_login_flows_isolation ON public.telegram_login_flows
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_monitored_groups_isolation ON public.monitored_groups;
CREATE POLICY backend_monitored_groups_isolation ON public.monitored_groups
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_updates_isolation ON public.updates;
CREATE POLICY backend_updates_isolation ON public.updates
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_user_state_isolation ON public.user_state;
CREATE POLICY backend_user_state_isolation ON public.user_state
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_user_api_usage_isolation ON public.user_api_usage;
CREATE POLICY backend_user_api_usage_isolation ON public.user_api_usage
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_sync_jobs_isolation ON public.sync_jobs;
CREATE POLICY backend_sync_jobs_isolation ON public.sync_jobs
    FOR ALL TO app_backend
    USING (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid))
    WITH CHECK (user_id = (SELECT NULLIF(current_setting('app.user_id', true), '')::uuid));

DROP POLICY IF EXISTS backend_rate_limits_access ON public.rate_limits;
CREATE POLICY backend_rate_limits_access ON public.rate_limits
    FOR ALL TO app_backend
    USING (true)
    WITH CHECK (true);

-- Worker policies (per-role access for background queue & purge)
DROP POLICY IF EXISTS worker_profiles_access ON public.profiles;
CREATE POLICY worker_profiles_access ON public.profiles
    FOR SELECT TO app_worker
    USING (true);

DROP POLICY IF EXISTS worker_user_secrets_access ON public.user_secrets;
CREATE POLICY worker_user_secrets_access ON public.user_secrets
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_telegram_connections_access ON public.telegram_connections;
CREATE POLICY worker_telegram_connections_access ON public.telegram_connections
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_monitored_groups_access ON public.monitored_groups;
CREATE POLICY worker_monitored_groups_access ON public.monitored_groups
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_updates_access ON public.updates;
CREATE POLICY worker_updates_access ON public.updates
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_user_state_access ON public.user_state;
CREATE POLICY worker_user_state_access ON public.user_state
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_user_api_usage_access ON public.user_api_usage;
CREATE POLICY worker_user_api_usage_access ON public.user_api_usage
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_sync_jobs_access ON public.sync_jobs;
CREATE POLICY worker_sync_jobs_access ON public.sync_jobs
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_sync_leases_access ON public.sync_leases;
CREATE POLICY worker_sync_leases_access ON public.sync_leases
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_telegram_login_flows_purge ON public.telegram_login_flows;
CREATE POLICY worker_telegram_login_flows_purge ON public.telegram_login_flows
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);

DROP POLICY IF EXISTS worker_rate_limits_purge ON public.rate_limits;
CREATE POLICY worker_rate_limits_purge ON public.rate_limits
    FOR ALL TO app_worker
    USING (true)
    WITH CHECK (true);
