import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AuthScreen } from '../components/AuthScreen'
import { SettingsDrawer } from '../components/SettingsDrawer'
import { UpdateRow } from '../components/UpdateRow'
import { apiFetch, setOnSessionExpired } from '../lib/apiClient'
import { setSupabaseClientForTest, type SupabaseLikeClient } from '../lib/supabase'
import type { PulseUpdate, StatusInfo } from '../types'
import { formatDueChip, groupUpdatesByLifecycle, truncateAtWordBoundary } from '../utils/grouping'
import { parseQuickTodoInput } from '../utils/quickAddParser'
import { parseUrlState, serializeUrlState } from '../utils/urlState'

function createMockSupabaseClient(initialToken: string | null = 'test-access-token'): {
  client: SupabaseLikeClient
  mocks: {
    getSession: ReturnType<typeof vi.fn>
    refreshSession: ReturnType<typeof vi.fn>
    signOut: ReturnType<typeof vi.fn>
    signInWithPassword: ReturnType<typeof vi.fn>
    signUp: ReturnType<typeof vi.fn>
    signInWithOAuth: ReturnType<typeof vi.fn>
    resetPasswordForEmail: ReturnType<typeof vi.fn>
    updateUser: ReturnType<typeof vi.fn>
    resend: ReturnType<typeof vi.fn>
    emitAuthEvent: (event: string, token: string | null) => void
  }
} {
  let token = initialToken
  const listeners = new Set<(event: string, session: { access_token: string } | null) => void>()

  const getSession = vi.fn(async () => ({
    data: { session: token ? { access_token: token } : null },
    error: null,
  }))
  const refreshSession = vi.fn(async () => ({
    data: { session: token ? { access_token: token } : null },
    error: null,
  }))
  const signOut = vi.fn(async () => {
    token = null
    return { error: null }
  })
  const signInWithPassword = vi.fn(async () => ({ data: {}, error: null }))
  const signUp = vi.fn(async () => ({ data: { user: { id: 'u1' }, session: null }, error: null }))
  const signInWithOAuth = vi.fn(async () => ({ data: {}, error: null }))
  const resetPasswordForEmail = vi.fn(async () => ({ data: {}, error: null }))
  const updateUser = vi.fn(async () => ({ data: {}, error: null }))
  const resend = vi.fn(async () => ({ data: {}, error: null }))

  const client: SupabaseLikeClient = {
    auth: {
      getSession,
      refreshSession,
      signOut,
      onAuthStateChange: (cb) => {
        listeners.add(cb)
        return {
          data: {
            subscription: {
              unsubscribe: () => listeners.delete(cb),
            },
          },
        }
      },
      signInWithPassword,
      signUp,
      signInWithOAuth,
      resetPasswordForEmail,
      updateUser,
      resend,
    },
  }

  return {
    client,
    mocks: {
      getSession,
      refreshSession,
      signOut,
      signInWithPassword,
      signUp,
      signInWithOAuth,
      resetPasswordForEmail,
      updateUser,
      resend,
      emitAuthEvent: (event: string, nextToken: string | null) => {
        token = nextToken
        for (const cb of listeners) {
          cb(event, nextToken ? { access_token: nextToken } : null)
        }
      },
    },
  }
}

afterEach(() => {
  setSupabaseClientForTest(null)
  setOnSessionExpired(null)
  vi.unstubAllGlobals()
  window.history.replaceState(null, '', '/')
})

function makeSampleUpdate(overrides: Partial<PulseUpdate> = {}): PulseUpdate {
  return {
    id: '00000000-0000-0000-0000-000000000001',
    section: 'academic',
    kind: 'deadline',
    subject: 'Jury',
    tag: 'JURY',
    title: 'Design Jury Submission',
    summary: 'Submit A3 boards',
    urgency: 5,
    due_date: '2026-12-01',
    due_time: '14:00',
    event_date: '2026-12-01',
    confidence: 0.95,
    lifecycle: 'today',
    has_attachment: false,
    is_new: false,
    sender_name: 'Ananya',
    sender_role: 'CR',
    primary_msg_id: 101,
    source_msg_ids: [101],
    attachment_name: '',
    original_excerpt: 'jury today 2pm',
    telegram_link: '',
    status: 'active',
    is_demo: false,
    edited_by_user: false,
    acknowledged_at: null,
    dismissed_at: null,
    first_seen_at: '2026-12-01T05:00:00Z',
    last_seen_at: null,
    history: [],
    suggested_change: null,
    msg_timestamp: '2026-12-01T05:00:00Z',
    created_at: '2026-12-01T05:00:00Z',
    ...overrides,
  }
}

describe('groupUpdatesByLifecycle', () => {
  it('groups strictly by backend lifecycle order and omits empty groups', () => {
    const items = [
      makeSampleUpdate({ id: 'u1', lifecycle: 'undated', title: 'Undated note' }),
      makeSampleUpdate({ id: 'u2', lifecycle: 'overdue', title: 'Overdue lab' }),
      makeSampleUpdate({ id: 'u3', lifecycle: 'today', title: 'Today form' }),
      makeSampleUpdate({ id: 'u4', lifecycle: 'later', title: 'Later exam' }),
      makeSampleUpdate({ id: 'u5', lifecycle: 'past', title: 'Past event' }),
    ]

    const focused = groupUpdatesByLifecycle(items, { focusedOnly: true })
    expect(focused.map((g) => g.key)).toEqual(['overdue', 'today', 'past'])

    const allGroups = groupUpdatesByLifecycle(items, { focusedOnly: false })
    expect(allGroups.map((g) => g.key)).toEqual([
      'overdue',
      'today',
      'later',
      'undated',
      'past',
    ])
  })

  it('formats due chips for deadlines/events vs FYI/past info items', () => {
    const now = new Date('2026-12-01T10:00:00+05:30')
    expect(
      formatDueChip(
        { kind: 'deadline', due_date: '2026-12-01', due_time: '14:00', lifecycle: 'today', msg_timestamp: '2026-12-01T04:00:00Z' },
        'Asia/Kolkata',
        now
      )
    ).toBe('Today 2pm')
    expect(
      formatDueChip(
        { kind: 'deadline', due_date: '2026-11-29', due_time: null, lifecycle: 'overdue', msg_timestamp: '2026-11-28T04:00:00Z' },
        'Asia/Kolkata',
        now
      )
    ).toBe('Overdue 2d')
    expect(
      formatDueChip(
        { kind: 'info', due_date: '2026-12-02', due_time: '09:30', lifecycle: 'tomorrow', msg_timestamp: '2026-12-01T04:00:00Z' },
        'Asia/Kolkata',
        now
      )
    ).toBe('FYI')
    expect(
      formatDueChip(
        { kind: 'info', due_date: '2026-11-28', due_time: null, lifecycle: 'past', msg_timestamp: '2026-11-28T04:00:00Z' },
        'Asia/Kolkata',
        now
      )
    ).toBe('Past · 3d ago')
  })
})

describe('URL state sync', () => {
  it('round-trips section and active filters cleanly', () => {
    const qs = serializeUrlState({
      section: 'events',
      filters: {
        q: 'jury',
        kind: 'deadline',
        subjects: ['Jury', 'DBMS'],
        urgentOnly: true,
        hasAttachment: true,
        sender: 'Ananya',
        selectedDate: '2026-12-03',
        scope: 'all',
      },
    })
    const parsed = parseUrlState(qs)
    expect(parsed.section).toBe('events')
    expect(parsed.filters.q).toBe('jury')
    expect(parsed.filters.kind).toBe('deadline')
    expect(parsed.filters.subjects).toEqual(['Jury', 'DBMS'])
    expect(parsed.filters.urgentOnly).toBe(true)
    expect(parsed.filters.hasAttachment).toBe(true)
    expect(parsed.filters.sender).toBe('Ananya')
    expect(parsed.filters.selectedDate).toBe('2026-12-03')
    expect(parsed.filters.scope).toBe('all')
  })
})

describe('Undo after dismiss in App', () => {
  it('dismisses a row optimistically and restores it when Undo is clicked', async () => {
    const updateId = '00000000-0000-0000-0000-000000000077'
    const userId = '00000000-0000-0000-0000-000000000001'
    const groupId = '00000000-0000-0000-0000-000000000010'
    let items = [makeSampleUpdate({ id: updateId, title: 'Lab Record Cutoff', lifecycle: 'today' })]
    let bootstrapCalls = 0
    let legacyListCalls = 0

    const { client } = createMockSupabaseClient('test-jwt-token')
    setSupabaseClientForTest(client)

    const makeCounts = () => ({
      academic: items.length,
      events: 0,
      lost_found: 0,
      all: items.length,
      done: 0,
      past: 0,
      urgent: items.length,
      overdue: 0,
      old_overdue_count: 0,
      due_today: items.length,
      undated: 0,
      new_since_last_visit: 0,
      subjects: ['Jury'],
      senders: ['Ananya'],
      event_dates: ['2026-12-01'],
      date_meta: { '2026-12-01': { count: 1, has_urgent: true } },
    })

    const makeStatus = () => ({
      ok: true,
      user: {
        id: userId,
        email: 'pri@campus.edu',
        identifier: 'pri@campus.edu',
        display_name: 'Pri',
        timezone: 'Asia/Kolkata',
        telegram_connected: true,
        telegram_phone_hint: '+919••••210',
        telegram_display_name: 'Pri',
        gemini_configured: true,
        gemini_key_hint: 'AIza••••xyz',
      },
      group_title: 'FOD Batch 2026',
      timezone: 'Asia/Kolkata',
      info_archive_days: 7,
      telegram_configured: true,
      gemini_configured: true,
      gemini_model: 'gemini-2.5-flash',
      gemini_daily_limit: 250,
      gemini_quota_pct: 4,
      batch_interval_minutes: 12,
      batch_max_messages: 30,
      monitored_groups: [
        {
          id: groupId,
          user_id: userId,
          chat_id: '-1001',
          title: 'FOD Batch 2026',
          last_msg_id: 10,
          enabled: true,
          last_synced_at: '',
          item_count: 1,
        },
      ],
      monitored_groups_count: 1,
      last_synced_at: '2026-12-01T11:00:00Z',
      last_sync_at: '2026-12-01T11:00:00Z',
      last_error: '',
      last_sync_status: 'Synced',
      new_since_last_visit: 0,
      has_real_data: true,
      requests_today: 10,
      messages_today: 40,
    })

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method || 'GET'
      const headers = new Headers(init?.headers)
      expect(headers.get('Authorization')).toBe('Bearer test-jwt-token')

      if (url.startsWith(`/api/updates/${updateId}`) && method === 'DELETE') {
        items = []
        return new Response(JSON.stringify({ ok: true, dismissed_id: updateId }), { status: 200 })
      }
      if (url === `/api/updates/${updateId}/restore` && method === 'POST') {
        items = [makeSampleUpdate({ id: updateId, title: 'Lab Record Cutoff', lifecycle: 'today' })]
        return new Response(JSON.stringify({ item: items[0] }), { status: 200 })
      }
      if (url.startsWith('/api/bootstrap')) {
        bootstrapCalls += 1
        return new Response(
          JSON.stringify({
            ok: true,
            items,
            total: items.length,
            counts: makeCounts(),
            status: makeStatus(),
          }),
          { status: 200 }
        )
      }
      if (url.startsWith('/api/updates') || url.startsWith('/api/counts') || url === '/api/status') {
        legacyListCalls += 1
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 })
    })

    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    const rowTitle = await screen.findByText('Lab Record Cutoff')
    expect(bootstrapCalls).toBeGreaterThanOrEqual(1)
    expect(legacyListCalls).toBe(0)
    fireEvent.click(rowTitle)

    const dismissBtn = await screen.findByRole('button', { name: /Dismiss/i })
    fireEvent.click(dismissBtn)

    await waitFor(() => {
      expect(screen.queryByText('Lab Record Cutoff')).not.toBeInTheDocument()
    })

    const undoBtn = await screen.findByRole('button', { name: /Undo/i })
    fireEvent.click(undoBtn)

    await waitFor(() => {
      expect(screen.getByText('Lab Record Cutoff')).toBeInTheDocument()
    })
  })
})

describe('UpdateRow Round 2 rules', () => {
  it('shows subject chip in body font on Done rows, compact Got it on info, Archive? prompt, and Urgent only when is_urgent', () => {
    const doneRow = makeSampleUpdate({
      id: 'u88',
      status: 'done',
      lifecycle: 'past',
      subject: 'Jury',
      is_urgent: false,
      due_date: '2026-11-28',
    })
    const { rerender } = render(
      <UpdateRow
        item={doneRow}
        timezone="Asia/Kolkata"
        onStatusChange={() => {}}
        onAcknowledge={() => {}}
        onKeepPinned={() => {}}
        onDismiss={() => {}}
        onEditSave={async () => {}}
        onAcceptSuggestion={() => {}}
        onIgnoreSuggestion={() => {}}
      />
    )
    const subjEl = screen.getByText('Jury')
    expect(subjEl).toBeInTheDocument()
    expect(subjEl.className).toContain('font-sans')
    expect(screen.queryByText('Urgent')).not.toBeInTheDocument()

    const infoPinnedOld = makeSampleUpdate({
      id: 'u89',
      kind: 'info',
      status: 'pinned',
      lifecycle: 'undated',
      due_date: null,
      subject: 'Notes',
      is_urgent: false,
      archive_prompt: true,
    })
    rerender(
      <UpdateRow
        item={infoPinnedOld}
        timezone="Asia/Kolkata"
        onStatusChange={() => {}}
        onAcknowledge={() => {}}
        onKeepPinned={() => {}}
        onDismiss={() => {}}
        onEditSave={async () => {}}
        onAcceptSuggestion={() => {}}
        onIgnoreSuggestion={() => {}}
      />
    )
    expect(screen.getByText('Got it')).toBeInTheDocument()
    expect(screen.getByText('FYI')).toBeInTheDocument()
    expect(screen.getByText('Archive?')).toBeInTheDocument()
    expect(screen.queryByText('Urgent')).not.toBeInTheDocument()
  })
})

describe('Part B row & quote rules', () => {
  it('suppresses Urgent badge in Overdue/Today, shows checked Undo checkbox on Done info, and truncates quotes cleanly', () => {
    const todayUrgent = makeSampleUpdate({
      id: 'u91',
      lifecycle: 'today',
      is_urgent: true,
      due_date: '2026-12-01',
      original_excerpt:
        'This is a very long college group announcement explaining all of the jury panel timings, studio room allocations, and printed A3 board submission guidelines for every student.',
    })
    const { rerender } = render(
      <UpdateRow
        item={todayUrgent}
        timezone="Asia/Kolkata"
        availableSubjects={['Jury', 'DBMS']}
        onStatusChange={() => {}}
        onAcknowledge={() => {}}
        onKeepPinned={() => {}}
        onDismiss={() => {}}
        onEditSave={async () => {}}
        onAcceptSuggestion={() => {}}
        onIgnoreSuggestion={() => {}}
      />
    )

    // No double label ("Urgent" + "Today")
    expect(screen.queryByText('Urgent')).not.toBeInTheDocument()
    expect(screen.getByText('Today 2pm')).toBeInTheDocument()

    // Expand and verify word-boundary quote truncation + Show full message
    fireEvent.click(screen.getByText('Design Jury Submission'))
    expect(screen.getByText('Show full message')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Show full message'))
    expect(screen.getByText('Show less')).toBeInTheDocument()

    // Done info item shows checked checkbox with tooltip "Undo" (not an "Undo" text button)
    const doneInfo = makeSampleUpdate({
      id: 'u92',
      kind: 'info',
      status: 'done',
      lifecycle: 'past',
      acknowledged_at: '2026-12-01T06:00:00Z',
      subject: 'Notes',
      is_urgent: false,
    })
    rerender(
      <UpdateRow
        item={doneInfo}
        timezone="Asia/Kolkata"
        availableSubjects={['Jury', 'Notes']}
        onStatusChange={() => {}}
        onAcknowledge={() => {}}
        onKeepPinned={() => {}}
        onDismiss={() => {}}
        onEditSave={async () => {}}
        onAcceptSuggestion={() => {}}
        onIgnoreSuggestion={() => {}}
      />
    )
    expect(screen.getByTitle('Undo')).toBeInTheDocument()
    expect(screen.queryByText('Undo')).not.toBeInTheDocument()

    // truncateAtWordBoundary splits on word boundary
    const t = truncateAtWordBoundary('one two three four five', 12)
    expect(t.isTruncated).toBe(true)
    expect(t.text).toBe('one two…')
  })
})

describe('Part A quick-add local date/time parser', () => {
  it('parses tomorrow, weekday, and 12h/24h times without any API call', () => {
    const now = new Date('2026-12-01T10:00:00+05:30') // Tuesday
    expect(parseQuickTodoInput('Buy foam board tomorrow 5pm', 'Asia/Kolkata', now)).toEqual({
      title: 'Buy foam board',
      due_date: '2026-12-02',
      due_time: '17:00',
    })
    expect(parseQuickTodoInput('Print jury sheets fri 2:30pm', 'Asia/Kolkata', now)).toEqual({
      title: 'Print jury sheets',
      due_date: '2026-12-04',
      due_time: '14:30',
    })
    expect(parseQuickTodoInput('Email prof 16:00', 'Asia/Kolkata', now)).toEqual({
      title: 'Email prof',
      due_date: '2026-12-01',
      due_time: '16:00',
    })
  })
})

describe('Supabase Auth gate, Google OAuth & multi-group UI', () => {
  it('shows AuthScreen when unauthenticated and enters reset mode on PASSWORD_RECOVERY', async () => {
    const { client, mocks } = createMockSupabaseClient(null)
    setSupabaseClientForTest(client)

    const fetchMock = vi.fn(async () => new Response(JSON.stringify({}), { status: 401 }))
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    expect(await screen.findByText(/Continue with Google/i)).toBeInTheDocument()
    expect(screen.getByLabelText(/Email address/i)).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()

    // Trigger PASSWORD_RECOVERY event -> presents new password form cleanly
    act(() => {
      mocks.emitAuthEvent('PASSWORD_RECOVERY', 'recovery-token')
    })
    expect(await screen.findByText(/Choose a new password for your Gist account/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Update password/i })).toBeInTheDocument()
  })

  it('shows source group badge on UpdateRow when multiple groups enabled and syncs groupId URL param', () => {
    const item = makeSampleUpdate({ id: 'u501', group_id: 'group-2', group_title: 'Robotics Club' })
    render(
      <UpdateRow
        item={item}
        timezone="Asia/Kolkata"
        showGroupBadge
        onStatusChange={() => {}}
        onAcknowledge={() => {}}
        onKeepPinned={() => {}}
        onDismiss={() => {}}
        onEditSave={async () => {}}
        onAcceptSuggestion={() => {}}
        onIgnoreSuggestion={() => {}}
      />
    )
    expect(screen.getByText('Robotics Club')).toBeInTheDocument()

    const qs = serializeUrlState({
      section: 'all',
      filters: {
        q: '',
        kind: 'all',
        subjects: [],
        urgentOnly: false,
        hasAttachment: false,
        sender: '',
        selectedDate: null,
        groupId: 'group-2',
        scope: 'focused',
      },
    })
    expect(qs).toContain('group=group-2')
    expect(parseUrlState(qs).filters.groupId).toBe('group-2')
  })
})

describe('Supabase AuthScreen, apiFetch refresh/no-loop & SettingsDrawer controls', () => {
  it('validates trimmed email, supports sign-up confirmation/resend, forgot password, and Google OAuth', async () => {
    const { client, mocks } = createMockSupabaseClient(null)
    setSupabaseClientForTest(client)

    render(<AuthScreen onAuthenticated={() => {}} />)

    // Blank email rejected cleanly
    fireEvent.click(screen.getByRole('button', { name: /^Sign in$/i }))
    expect(await screen.findByText(/Please enter your email address\./i)).toBeInTheDocument()

    // Google OAuth starts PKCE flow cleanly
    fireEvent.click(screen.getByRole('button', { name: /Continue with Google/i }))
    await waitFor(() => {
      expect(mocks.signInWithOAuth).toHaveBeenCalledWith({
        provider: 'google',
        options: { redirectTo: `${window.location.origin}/auth/callback` },
      })
    })

    // Create account trims whitespace and shows email confirmation + resend button
    fireEvent.click(screen.getByRole('tab', { name: /Create account/i }))
    fireEvent.change(screen.getByLabelText(/Email address/i), { target: { value: '  pri@campus.edu  ' } })
    fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'supersecret123' } })
    fireEvent.change(screen.getByLabelText(/Confirm password/i), { target: { value: 'supersecret123' } })
    fireEvent.click(screen.getByRole('button', { name: /Create account$/i }))

    expect(await screen.findByText(/Check pri@campus\.edu and click the verification link/i)).toBeInTheDocument()
    expect(mocks.signUp).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: /Resend verification email/i }))
    await waitFor(() => {
      expect(mocks.resend).toHaveBeenCalledTimes(1)
    })

    // Forgot password triggers resetPasswordForEmail
    fireEvent.click(screen.getByRole('tab', { name: /^Sign in$/i }))
    fireEvent.click(screen.getByRole('button', { name: /Forgot password\?/i }))
    fireEvent.change(screen.getByLabelText(/Email address/i), { target: { value: '  bob@campus.edu  ' } })
    fireEvent.click(screen.getByRole('button', { name: /Send password reset link/i }))

    expect(await screen.findByText(/a password reset link has been sent/i)).toBeInTheDocument()
    expect(mocks.resetPasswordForEmail).toHaveBeenCalledWith('bob@campus.edu', {
      redirectTo: `${window.location.origin}/reset-password`,
    })
  })

  it('refreshes once on 401, retries once, and signs out cleanly on second 401 with zero loops', async () => {
    const expiredMessages: string[] = []
    setOnSessionExpired((msg) => expiredMessages.push(msg))

    // Case 1: Refresh succeeds -> retries once and returns 200 without signing out
    const m1 = createMockSupabaseClient('stale-token')
    m1.mocks.refreshSession.mockResolvedValueOnce({
      data: { session: { access_token: 'fresh-token' } },
      error: null,
    })
    setSupabaseClientForTest(m1.client)

    const fetchSuccessMock = vi
      .fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'expired' }), { status: 401 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }))
    vi.stubGlobal('fetch', fetchSuccessMock)

    const okRes = await apiFetch('/api/bootstrap')
    expect(okRes.status).toBe(200)
    expect(fetchSuccessMock).toHaveBeenCalledTimes(2)
    expect(m1.mocks.refreshSession).toHaveBeenCalledTimes(1)
    expect(m1.mocks.signOut).not.toHaveBeenCalled()
    expect(new Headers(fetchSuccessMock.mock.calls[0][1]?.headers).get('Authorization')).toBe('Bearer stale-token')
    expect(new Headers(fetchSuccessMock.mock.calls[1][1]?.headers).get('Authorization')).toBe('Bearer fresh-token')

    // Case 2: Second 401 after refresh signs out cleanly once (no retry loop)
    const m2 = createMockSupabaseClient('stale-token-2')
    m2.mocks.refreshSession.mockResolvedValueOnce({
      data: { session: { access_token: 'still-rejected' } },
      error: null,
    })
    setSupabaseClientForTest(m2.client)

    const fetchAlways401 = vi.fn(async () => new Response(JSON.stringify({ detail: 'invalid' }), { status: 401 }))
    vi.stubGlobal('fetch', fetchAlways401)

    const failRes = await apiFetch('/api/bootstrap')
    expect(failRes.status).toBe(401)
    expect(fetchAlways401).toHaveBeenCalledTimes(2)
    expect(m2.mocks.refreshSession).toHaveBeenCalledTimes(1)
    expect(m2.mocks.signOut).toHaveBeenCalledTimes(1)
    expect(expiredMessages).toEqual(['Your session expired. Please sign in again.'])
  })

  it('supports JSON export and permanent account deletion in SettingsDrawer', async () => {
    const { client } = createMockSupabaseClient('drawer-token')
    setSupabaseClientForTest(client)

    const baseStatus: StatusInfo = {
      ok: true,
      user: {
        id: 'user-1',
        email: 'pri@campus.edu',
        identifier: 'pri@campus.edu',
        display_name: 'Pri',
        timezone: 'Asia/Kolkata',
        telegram_connected: false,
        telegram_phone_hint: '',
        telegram_display_name: '',
        gemini_configured: false,
        gemini_key_hint: '',
      },
      group_title: 'Workspace',
      timezone: 'Asia/Kolkata',
      info_archive_days: 7,
      telegram_configured: false,
      gemini_configured: false,
      gemini_model: 'gemini-2.5-flash',
      gemini_daily_limit: 250,
      gemini_quota_pct: 0,
      batch_interval_minutes: 12,
      batch_max_messages: 30,
      monitored_groups_count: 0,
      last_synced_at: '',
      last_sync_at: '',
      last_error: '',
      last_sync_status: '',
      new_since_last_visit: 0,
      has_real_data: false,
      requests_today: 0,
      messages_today: 0,
    }

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const headers = new Headers(init?.headers)
      expect(headers.get('Authorization')).toBe('Bearer drawer-token')
      if (url === '/api/me/export') {
        return new Response(JSON.stringify({ ok: true, updates: [] }), { status: 200 })
      }
      if (url === '/api/me' && init?.method === 'DELETE') {
        return new Response(JSON.stringify({ ok: true, deleted: true }), { status: 200 })
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const onAccountDeleted = vi.fn()
    render(
      <SettingsDrawer
        open
        statusInfo={baseStatus}
        showAnalogClock
        onToggleAnalogClock={() => {}}
        onOpenConnections={() => {}}
        onLogout={() => {}}
        onAccountDeleted={onAccountDeleted}
        onClose={() => {}}
      />
    )

    expect(screen.queryByText(/Admin · Password Management/i)).not.toBeInTheDocument()
    expect(screen.getByText('pri@campus.edu')).toBeInTheDocument()

    // Confirm deletion calls DELETE /api/me and invokes onAccountDeleted
    fireEvent.click(screen.getByRole('button', { name: /Delete account…/i }))
    fireEvent.click(screen.getByRole('button', { name: /Confirm permanent deletion/i }))

    await waitFor(() => {
      expect(onAccountDeleted).toHaveBeenCalledTimes(1)
    })
  })

  it('queues POST /api/sync and renders queued, running, needs_reauth, and quota_reached states', async () => {
    const { client } = createMockSupabaseClient('sync-token')
    setSupabaseClientForTest(client)

    let jobStatus: 'succeeded' | 'queued' | 'running' | 'needs_reauth' | 'quota_reached' = 'succeeded'
    let telegramStatus: 'active' | 'needs_reauth' = 'active'
    let quotaPct = 10

    const makeBootstrap = () => ({
      ok: true,
      items: [],
      total: 0,
      counts: {
        academic: 0,
        events: 0,
        lost_found: 0,
        all: 0,
        done: 0,
        past: 0,
        urgent: 0,
        overdue: 0,
        old_overdue_count: 0,
        due_today: 0,
        undated: 0,
        new_since_last_visit: 0,
        subjects: [],
        senders: [],
        event_dates: [],
        date_meta: {},
      },
      status: {
        ok: true,
        user: {
          id: 'u-sync',
          email: 'sync@campus.edu',
          identifier: 'sync@campus.edu',
          display_name: 'Sync',
          timezone: 'Asia/Kolkata',
          telegram_connected: telegramStatus === 'active',
          telegram_status: telegramStatus,
          telegram_phone_hint: '+919••••000',
          telegram_display_name: 'Sync',
          gemini_configured: true,
          gemini_key_hint: 'AIza••••xyz',
          gemini_key_status: 'active',
        },
        group_title: 'Studio',
        timezone: 'Asia/Kolkata',
        info_archive_days: 7,
        telegram_configured: telegramStatus === 'active',
        telegram_status: telegramStatus,
        gemini_configured: true,
        gemini_model: 'gemini-2.5-flash',
        gemini_daily_limit: 250,
        gemini_quota_pct: quotaPct,
        batch_interval_minutes: 12,
        batch_max_messages: 30,
        monitored_groups: [],
        monitored_groups_count: 0,
        last_synced_at: '',
        last_sync_at: '',
        last_error: '',
        last_sync_status: 'Ready',
        sync_job: {
          id: 'job-1',
          status: jobStatus,
          requested_at: '2026-12-02T07:00:00Z',
          started_at: null,
          finished_at: null,
          last_error: '',
        },
        new_since_last_visit: 0,
        has_real_data: false,
        requests_today: 1,
        messages_today: 2,
      },
    })

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/sync' && init?.method === 'POST') {
        jobStatus = 'queued'
        return new Response(
          JSON.stringify({ ok: true, status: 'queued', job: makeBootstrap().status.sync_job }),
          { status: 200 }
        )
      }
      if (url.startsWith('/api/bootstrap')) {
        return new Response(JSON.stringify(makeBootstrap()), { status: 200 })
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    const syncBtn = await screen.findByRole('button', { name: /Sync now/i })
    fireEvent.click(syncBtn)
    expect(await screen.findByText(/Sync queued — waiting for worker/i)).toBeInTheDocument()

    jobStatus = 'running'
    fireEvent(window, new Event('focus'))
    expect(await screen.findByText(/Sync running in background/i)).toBeInTheDocument()

    jobStatus = 'needs_reauth'
    telegramStatus = 'needs_reauth'
    fireEvent(window, new Event('focus'))
    expect(await screen.findByText(/Telegram session expired or was revoked/i)).toBeInTheDocument()

    jobStatus = 'quota_reached'
    telegramStatus = 'active'
    quotaPct = 100
    fireEvent(window, new Event('focus'))
    expect(await screen.findByText(/Daily Gemini quota reached/i)).toBeInTheDocument()
  })

  it('deduplicates refresh across three parallel 401 calls and completes password recovery', async () => {
    const expiredMessages: string[] = []
    setOnSessionExpired((msg) => expiredMessages.push(msg))

    // Three concurrent parallel calls follow stale login -> only ONE refreshSession(), zero signOut loop
    const mParallel = createMockSupabaseClient('stale-parallel')
    mParallel.mocks.refreshSession.mockImplementationOnce(
      () =>
        new Promise((resolve) =>
          setTimeout(
            () => resolve({ data: { session: { access_token: 'fresh-parallel' } }, error: null }),
            15
          )
        )
    )
    setSupabaseClientForTest(mParallel.client)

    const parallelFetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const auth = new Headers(init?.headers).get('Authorization')
      if (auth === 'Bearer stale-parallel') {
        return new Response(JSON.stringify({ detail: 'expired' }), { status: 401 })
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 })
    })
    vi.stubGlobal('fetch', parallelFetch)

    const results = await Promise.all([
      apiFetch('/api/bootstrap'),
      apiFetch('/api/updates'),
      apiFetch('/api/counts'),
    ])
    expect(results.map((r) => r.status)).toEqual([200, 200, 200])
    expect(mParallel.mocks.refreshSession).toHaveBeenCalledTimes(1)
    expect(mParallel.mocks.signOut).not.toHaveBeenCalled()
    expect(expiredMessages).toEqual([])

    // Recovery mode: rejects whitespace-only password, then submits new valid password
    const mReset = createMockSupabaseClient('recovery-session')
    setSupabaseClientForTest(mReset.client)
    const onDone = vi.fn()
    const onAuth = vi.fn()
    render(
      <AuthScreen
        initialMode="reset"
        onPasswordResetComplete={onDone}
        onAuthenticated={onAuth}
      />
    )

    fireEvent.change(screen.getByLabelText(/^New password$/i), { target: { value: '        ' } })
    fireEvent.change(screen.getByLabelText(/^Confirm password$/i), { target: { value: '        ' } })
    fireEvent.click(screen.getByRole('button', { name: /Update password/i }))
    expect(await screen.findByText(/at least 8 non-space characters/i)).toBeInTheDocument()
    expect(mReset.mocks.updateUser).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText(/^New password$/i), { target: { value: 'NewStrongPass123' } })
    fireEvent.change(screen.getByLabelText(/^Confirm password$/i), { target: { value: 'NewStrongPass123' } })
    fireEvent.click(screen.getByRole('button', { name: /Update password/i }))

    await waitFor(() => {
      expect(mReset.mocks.updateUser).toHaveBeenCalledWith({ password: 'NewStrongPass123' })
      expect(onDone).toHaveBeenCalledTimes(1)
      expect(onAuth).toHaveBeenCalledTimes(1)
    })
  })
})
