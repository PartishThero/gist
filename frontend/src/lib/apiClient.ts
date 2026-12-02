import { getSupabaseClient } from './supabase'

type SessionExpiredHandler = (message: string) => void

let onSessionExpiredHandler: SessionExpiredHandler | null = null
let activeRefreshPromise: Promise<string | null> | null = null
let activeSignOutPromise: Promise<void> | null = null

export function setOnSessionExpired(handler: SessionExpiredHandler | null): void {
  onSessionExpiredHandler = handler
}

async function refreshAccessTokenOnce(): Promise<string | null> {
  const client = getSupabaseClient()
  if (!client) return null
  if (!activeRefreshPromise) {
    activeRefreshPromise = (async () => {
      try {
        const { data, error } = await client.auth.refreshSession()
        if (error || !data.session?.access_token) {
          return null
        }
        return data.session.access_token
      } catch {
        return null
      } finally {
        activeRefreshPromise = null
      }
    })()
  }
  return activeRefreshPromise
}

async function signOutExpiredSession(): Promise<void> {
  const client = getSupabaseClient()
  if (!activeSignOutPromise) {
    activeSignOutPromise = (async () => {
      try {
        if (client) {
          await client.auth.signOut({ scope: 'local' })
        }
      } catch {
        // Ignore sign-out errors during expired-session cleanup
      } finally {
        activeSignOutPromise = null
        onSessionExpiredHandler?.('Your session expired. Please sign in again.')
      }
    })()
  }
  return activeSignOutPromise
}

function buildAuthHeaders(initHeaders: HeadersInit | undefined, token: string | null): Headers {
  const headers = new Headers(initHeaders)
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  return headers
}

/**
 * Perform an authenticated fetch against the backend API.
 * Attaches Supabase Bearer token; on 401 refreshes session once and retries once.
 */
export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const client = getSupabaseClient()
  let accessToken: string | null = null
  if (client) {
    try {
      const { data } = await client.auth.getSession()
      accessToken = data.session?.access_token ?? null
    } catch {
      accessToken = null
    }
  }

  const firstResponse = await fetch(input, {
    ...init,
    headers: buildAuthHeaders(init.headers, accessToken),
  })

  if (firstResponse.status !== 401) {
    return firstResponse
  }

  const refreshedToken = await refreshAccessTokenOnce()
  if (!refreshedToken) {
    await signOutExpiredSession()
    return firstResponse
  }

  const retryResponse = await fetch(input, {
    ...init,
    headers: buildAuthHeaders(init.headers, refreshedToken),
  })

  if (retryResponse.status === 401) {
    await signOutExpiredSession()
  }
  return retryResponse
}
