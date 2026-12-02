import { createClient, type SupabaseClient } from '@supabase/supabase-js'

export interface MinimalSupabaseAuth {
  getSession: () => Promise<{ data: { session: { access_token: string; user?: Record<string, unknown> } | null }; error: unknown }>
  refreshSession: () => Promise<{ data: { session: { access_token: string; user?: Record<string, unknown> } | null }; error: unknown }>
  signOut: (options?: { scope?: 'global' | 'local' | 'others' }) => Promise<{ error: unknown }>
  onAuthStateChange: (
    callback: (event: string, session: { access_token: string; user?: Record<string, unknown> } | null) => void
  ) => { data: { subscription: { unsubscribe: () => void } } }
  signInWithPassword: (credentials: { email: string; password: string }) => Promise<{ data: unknown; error: { message?: string } | null }>
  signUp: (credentials: {
    email: string
    password: string
    options?: { emailRedirectTo?: string; data?: Record<string, unknown> }
  }) => Promise<{ data: { user?: unknown; session?: unknown } | null; error: { message?: string } | null }>
  signInWithOAuth: (credentials: {
    provider: 'google'
    options?: { redirectTo?: string }
  }) => Promise<{ data: unknown; error: { message?: string } | null }>
  resetPasswordForEmail: (
    email: string,
    options?: { redirectTo?: string }
  ) => Promise<{ data: unknown; error: { message?: string } | null }>
  updateUser: (attributes: { password: string }) => Promise<{ data: unknown; error: { message?: string } | null }>
  resend?: (params: {
    type: 'signup'
    email: string
    options?: { emailRedirectTo?: string }
  }) => Promise<{ data: unknown; error: { message?: string } | null }>
}

export interface SupabaseLikeClient {
  auth: MinimalSupabaseAuth
}

let cachedClient: SupabaseLikeClient | null = null
let testClientOverride: SupabaseLikeClient | null = null

export function getSupabaseConfig(): { url: string; key: string } {
  const env = (import.meta as unknown as { env?: Record<string, string | undefined> }).env ?? {}
  const url = String(env.VITE_SUPABASE_URL || '').trim().replace(/\/+$/, '')
  const key = String(env.VITE_SUPABASE_PUBLISHABLE_KEY || env.VITE_SUPABASE_ANON_KEY || '').trim()
  return { url, key }
}

export function isSupabaseConfigured(): boolean {
  if (testClientOverride) return true
  const { url, key } = getSupabaseConfig()
  return Boolean(url && key)
}

export function setSupabaseClientForTest(client: SupabaseLikeClient | null): void {
  testClientOverride = client
}

export function getSupabaseClient(): SupabaseLikeClient | null {
  if (testClientOverride) return testClientOverride
  if (cachedClient) return cachedClient
  const { url, key } = getSupabaseConfig()
  if (!url || !key) return null
  const real: SupabaseClient = createClient(url, key, {
    auth: {
      flowType: 'pkce',
      autoRefreshToken: true,
      persistSession: true,
      detectSessionInUrl: true,
    },
  })
  cachedClient = real as unknown as SupabaseLikeClient
  return cachedClient
}
