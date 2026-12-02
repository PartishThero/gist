-- Fix Supabase Splinter 0003_auth_rls_initplan warnings across backend_* isolation policies
-- by placing (SELECT current_setting('app.user_id', true)) as the direct subselect leaf.

DROP POLICY IF EXISTS backend_profiles_isolation ON public.profiles;
CREATE POLICY backend_profiles_isolation ON public.profiles
    FOR ALL TO app_backend
    USING (id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_user_secrets_isolation ON public.user_secrets;
CREATE POLICY backend_user_secrets_isolation ON public.user_secrets
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_telegram_connections_isolation ON public.telegram_connections;
CREATE POLICY backend_telegram_connections_isolation ON public.telegram_connections
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_telegram_login_flows_isolation ON public.telegram_login_flows;
CREATE POLICY backend_telegram_login_flows_isolation ON public.telegram_login_flows
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_monitored_groups_isolation ON public.monitored_groups;
CREATE POLICY backend_monitored_groups_isolation ON public.monitored_groups
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_updates_isolation ON public.updates;
CREATE POLICY backend_updates_isolation ON public.updates
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_user_state_isolation ON public.user_state;
CREATE POLICY backend_user_state_isolation ON public.user_state
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_user_api_usage_isolation ON public.user_api_usage;
CREATE POLICY backend_user_api_usage_isolation ON public.user_api_usage
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);

DROP POLICY IF EXISTS backend_sync_jobs_isolation ON public.sync_jobs;
CREATE POLICY backend_sync_jobs_isolation ON public.sync_jobs
    FOR ALL TO app_backend
    USING (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid)
    WITH CHECK (user_id = NULLIF((SELECT current_setting('app.user_id', true)), '')::uuid);
