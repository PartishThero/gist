import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AuthScreen } from '../components/AuthScreen'
import { SettingsDrawer } from '../components/SettingsDrawer'
import { UpdateRow } from '../components/UpdateRow'
import type { PulseUpdate, StatusInfo } from '../types'
import { formatDueChip, groupUpdatesByLifecycle, truncateAtWordBoundary } from '../utils/grouping'
import { parseQuickTodoInput } from '../utils/quickAddParser'
import { parseUrlState, serializeUrlState } from '../utils/urlState'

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

      if (url === '/api/auth/me') {
        return new Response(
          JSON.stringify({
            authenticated: true,
            user: {
              id: userId,
              identifier: 'pri',
              display_name: 'Pri',
              is_admin: true,
              timezone: 'Asia/Kolkata',
              telegram_connected: true,
              telegram_phone_hint: '+919••••210',
              telegram_display_name: 'Pri',
              gemini_configured: true,
              gemini_key_hint: 'AIza••••xyz',
            },
          }),
          { status: 200 }
        )
      }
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

    vi.unstubAllGlobals()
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

describe('Multi-user auth gate & multi-group UI', () => {
  it('shows AuthScreen with Claim workspace banner when unauthenticated with legacy admin', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/auth/me') {
        return new Response(
          JSON.stringify({
            authenticated: false,
            has_unclaimed_admin: true,
            group_title: 'FOD Batch 2026',
            update_count: 33,
            env_import_available: true,
          }),
          { status: 200 }
        )
      }
      return new Response(JSON.stringify({}), { status: 401 })
    })
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)
    expect(await screen.findByText(/Existing workspace ready/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Claim workspace & continue/i })).toBeInTheDocument()
    vi.unstubAllGlobals()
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

describe('Forgot password & admin password management UI', () => {
  it('supports forgot-password request and code reset in AuthScreen', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/auth/forgot-password' && init?.method === 'POST') {
        return new Response(
          JSON.stringify({
            ok: true,
            message: 'Reset request sent to admin.',
          }),
          { status: 200 }
        )
      }
      if (url === '/api/auth/reset-password' && init?.method === 'POST') {
        return new Response(
          JSON.stringify({
            ok: true,
            message: 'Password updated. You can now sign in with your new password.',
          }),
          { status: 200 }
        )
      }
      return new Response(JSON.stringify({}), { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <AuthScreen
        authInfo={{ authenticated: false, has_unclaimed_admin: false }}
        onAuthenticated={() => {}}
      />
    )

    fireEvent.click(screen.getByRole('button', { name: /Forgot password\?/i }))
    fireEvent.change(screen.getByLabelText(/Email or username/i), {
      target: { value: 'bob@campus.edu' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Send reset request/i }))

    expect(await screen.findByText(/Reset request sent to admin\./i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /I already have a reset code or recovery key/i }))
    fireEvent.change(screen.getByLabelText(/Reset code or personal recovery key/i), {
      target: { value: 'one-time-token-123' },
    })
    fireEvent.change(screen.getByLabelText(/^New password$/i), {
      target: { value: 'newpass123' },
    })
    fireEvent.change(screen.getByLabelText(/Confirm new password/i), {
      target: { value: 'newpass123' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Set new password/i }))

    expect(await screen.findByText(/Password updated\. You can now sign in/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Sign in$/i })).toBeInTheDocument()
    vi.unstubAllGlobals()
  })

  it('shows Admin Password Management in SettingsDrawer only for admins and issues reset codes', async () => {
    const baseStatus: StatusInfo = {
      ok: true,
      user: {
        id: 'user-1',
        identifier: 'admin@campus.edu',
        display_name: 'Admin',
        is_admin: true,
        timezone: 'Asia/Kolkata',
        telegram_connected: false,
        telegram_phone_hint: '',
        telegram_display_name: '',
        gemini_configured: false,
        gemini_key_hint: '',
        has_recovery_key: false,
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
      if (url === '/api/admin/password-resets') {
        return new Response(
          JSON.stringify({
            ok: true,
            users: [
              {
                id: 1,
                identifier: 'admin@campus.edu',
                display_name: 'Admin',
                is_admin: true,
                has_recovery_key: false,
                created_at: '2026-12-01T00:00:00Z',
              },
              {
                id: 2,
                identifier: 'bob@campus.edu',
                display_name: 'Bob',
                is_admin: false,
                has_recovery_key: false,
                created_at: '2026-12-01T01:00:00Z',
              },
            ],
            requests: [
              {
                id: 10,
                user_id: 2,
                identifier: 'bob@campus.edu',
                display_name: 'Bob',
                is_admin: false,
                status: 'pending',
                note: 'Forgot login',
                created_at: '2026-12-02T05:00:00Z',
                resolved_at: null,
              },
            ],
          }),
          { status: 200 }
        )
      }
      if (url === '/api/admin/users/2/reset-token' && init?.method === 'POST') {
        return new Response(
          JSON.stringify({
            ok: true,
            user_id: 2,
            identifier: 'bob@campus.edu',
            reset_token: 'RST-SECRET-CODE-999',
            expires_at: '2026-12-02T06:00:00Z',
            ttl_minutes: 30,
          }),
          { status: 200 }
        )
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const { rerender } = render(
      <SettingsDrawer
        open
        statusInfo={baseStatus}
        showAnalogClock
        onToggleAnalogClock={() => {}}
        onOpenConnections={() => {}}
        onUpdated={() => {}}
        onLogout={() => {}}
        onClose={() => {}}
      />
    )

    expect(await screen.findByText(/Admin · Password Management/i)).toBeInTheDocument()
    expect(await screen.findByText('Forgot login')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Issue reset code/i }))
    expect(await screen.findByText('RST-SECRET-CODE-999')).toBeInTheDocument()

    // Non-admin user does not see Admin · Password Management
    rerender(
      <SettingsDrawer
        open
        statusInfo={{
          ...baseStatus,
          user: { ...baseStatus.user!, id: 'user-2', identifier: 'bob@campus.edu', is_admin: false },
        }}
        showAnalogClock
        onToggleAnalogClock={() => {}}
        onOpenConnections={() => {}}
        onUpdated={() => {}}
        onLogout={() => {}}
        onClose={() => {}}
      />
    )
    expect(screen.queryByText(/Admin · Password Management/i)).not.toBeInTheDocument()
    vi.unstubAllGlobals()
  })
})
