import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { ConnectionsModal } from '../components/ConnectionsModal'
import { SettingsDrawer } from '../components/SettingsDrawer'
import { UpdateRow } from '../components/UpdateRow'
import {
  WORKSPACE_STORAGE_KEY,
  computeBootstrap,
  createEmptyWorkspace,
  loadWorkspace,
  mergeSyncResponse,
  saveWorkspace,
  type LocalWorkspace,
  type StatelessSyncResponse,
} from '../lib/localStore'
import type { PulseUpdate } from '../types'
import { formatDueChip, groupUpdatesByLifecycle, truncateAtWordBoundary } from '../utils/grouping'
import { parseQuickTodoInput } from '../utils/quickAddParser'
import { parseUrlState, serializeUrlState } from '../utils/urlState'

afterEach(() => {
  localStorage.clear()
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
        {
          kind: 'deadline',
          due_date: '2026-12-01',
          due_time: '14:00',
          lifecycle: 'today',
          msg_timestamp: '2026-12-01T04:00:00Z',
        },
        'Asia/Kolkata',
        now
      )
    ).toBe('Today 2pm')
    expect(
      formatDueChip(
        {
          kind: 'deadline',
          due_date: '2026-11-29',
          due_time: null,
          lifecycle: 'overdue',
          msg_timestamp: '2026-11-28T04:00:00Z',
        },
        'Asia/Kolkata',
        now
      )
    ).toBe('Overdue 2d')
    expect(
      formatDueChip(
        {
          kind: 'info',
          due_date: '2026-12-02',
          due_time: '09:30',
          lifecycle: 'tomorrow',
          msg_timestamp: '2026-12-01T04:00:00Z',
        },
        'Asia/Kolkata',
        now
      )
    ).toBe('FYI')
    expect(
      formatDueChip(
        {
          kind: 'info',
          due_date: '2026-11-28',
          due_time: null,
          lifecycle: 'past',
          msg_timestamp: '2026-11-28T04:00:00Z',
        },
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

describe('Stateless localStorage planner & Undo after dismiss in App', () => {
  it('opens directly into the planner without login and restores dismissed rows on Undo', async () => {
    const todayIso = new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(new Date())

    const ws = createEmptyWorkspace()
    ws.updates = [
      makeSampleUpdate({
        id: 'local-u-1',
        title: 'Lab Record Cutoff',
        due_date: todayIso,
        due_time: '23:59',
        event_date: todayIso,
        lifecycle: 'today',
      }),
    ]
    saveWorkspace(ws)

    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    render(<App />)

    // Renders planner directly without auth gate and with zero network calls
    const rowTitle = await screen.findByText('Lab Record Cutoff')
    expect(fetchMock).not.toHaveBeenCalled()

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

  it('adds a personal quick-add task directly into localStorage', async () => {
    render(<App />)

    const input = await screen.findByLabelText(/Add a personal todo/i)
    fireEvent.change(input, { target: { value: 'Buy drafting tape tomorrow 5pm' } })
    fireEvent.submit(input.closest('form')!)

    expect(await screen.findByText('Buy drafting tape')).toBeInTheDocument()

    const persisted = loadWorkspace()
    expect(persisted.updates.some((u) => u.title === 'Buy drafting tape' && u.source === 'personal')).toBe(
      true
    )
    expect(localStorage.getItem(WORKSPACE_STORAGE_KEY)).toContain('Buy drafting tape')
  })
})

describe('localStore mergeSyncResponse & computeBootstrap', () => {
  it('respects dismissed/edited items, attaches supersede suggestions, and advances group cursors', () => {
    const ws = createEmptyWorkspace()
    ws.groups = [
      {
        id: '-1001',
        chat_id: '-1001',
        title: 'FOD Batch',
        last_msg_id: 100,
        enabled: true,
        last_synced_at: null,
        item_count: 3,
      },
    ]
    ws.updates = [
      makeSampleUpdate({
        id: 'existing-auto',
        group_id: '-1001',
        primary_msg_id: 95,
        title: 'Studio Jury Room 204',
        due_date: '2026-12-10',
        due_time: '14:00',
        edited_by_user: false,
      }),
      makeSampleUpdate({
        id: 'existing-edited-superseded',
        group_id: '-1001',
        primary_msg_id: 96,
        title: 'User Pinned Jury Time',
        due_date: '2026-12-10',
        due_time: '13:00',
        edited_by_user: true,
      }),
      makeSampleUpdate({
        id: 'existing-edited',
        group_id: '-1001',
        primary_msg_id: 99,
        title: 'Custom User Title',
        edited_by_user: true,
      }),
    ]

    const syncRes: StatelessSyncResponse = {
      ok: true,
      items: [
        {
          group_chat_id: '-1001',
          group_title: 'FOD Batch',
          section: 'academic',
          kind: 'deadline',
          subject: 'Jury',
          tag: 'JURY',
          title: 'Should NOT overwrite edited title',
          summary: 'Ignored',
          urgency: 4,
          due_date: '2026-12-12',
          due_time: '15:00',
          confidence: 0.9,
          sender_name: 'CR',
          sender_role: 'CR',
          primary_msg_id: 99,
          source_msg_ids: [99],
          attachment_name: '',
          original_excerpt: 'updated jury',
          telegram_link: '',
          msg_timestamp: '2026-12-07T08:00:00Z',
        },
        {
          group_chat_id: '-1001',
          group_title: 'FOD Batch',
          section: 'academic',
          kind: 'deadline',
          subject: 'Jury',
          tag: 'JURY',
          title: 'Studio Jury moved to 4pm',
          summary: 'Room 301',
          urgency: 5,
          due_date: '2026-12-10',
          due_time: '16:00',
          confidence: 0.95,
          supersedes_local_id: 'existing-auto',
          change_note: 'Shifted from 2pm to 4pm',
          sender_name: 'CR',
          sender_role: 'CR',
          primary_msg_id: 112,
          source_msg_ids: [112],
          attachment_name: '',
          original_excerpt: 'jury now at 4pm',
          telegram_link: '',
          msg_timestamp: '2026-12-07T09:00:00Z',
        },
        {
          group_chat_id: '-1001',
          group_title: 'FOD Batch',
          section: 'academic',
          kind: 'deadline',
          subject: 'Jury',
          tag: 'JURY',
          title: 'Jury shifted again to 5pm',
          summary: 'Hall B',
          urgency: 5,
          due_date: '2026-12-10',
          due_time: '17:00',
          confidence: 0.95,
          supersedes_local_id: 'existing-edited-superseded',
          change_note: 'New note for user-edited item',
          sender_name: 'CR',
          sender_role: 'CR',
          primary_msg_id: 113,
          source_msg_ids: [113],
          attachment_name: '',
          original_excerpt: 'jury now 5pm',
          telegram_link: '',
          msg_timestamp: '2026-12-07T09:01:00Z',
        },
      ],
      group_cursors: {
        '-1001': {
          title: 'FOD Batch 2026',
          last_msg_id: 113,
          last_batch_tail: [{ id: 113, sender: 'CR', text: 'jury now 5pm' }],
        },
      },
      groups_synced: 1,
      last_synced_at: '2026-12-07T09:05:00Z',
    }

    const merged = mergeSyncResponse(ws, syncRes)
    expect(merged.groups[0].last_msg_id).toBe(113)
    expect(merged.groups[0].title).toBe('FOD Batch 2026')
    expect(merged.updates.find((u) => u.id === 'existing-edited')?.title).toBe('Custom User Title')

    const autoUpdated = merged.updates.find((u) => u.id === 'existing-auto')
    expect(autoUpdated?.due_time).toBe('16:00')
    expect(autoUpdated?.history[0]?.note).toBe('Shifted from 2pm to 4pm')

    const suggested = merged.updates.find((u) => u.id === 'existing-edited-superseded')
    expect(suggested?.title).toBe('User Pinned Jury Time')
    expect(suggested?.suggested_change?.due_time).toBe('17:00')
    expect(suggested?.suggested_change?.note).toBe('New note for user-edited item')
  })

  it('computes bootstrap counts and respects timezone boundaries', () => {
    const ws = createEmptyWorkspace()
    ws.timezone = 'Asia/Kolkata'
    ws.updates = [
      makeSampleUpdate({
        id: 't1',
        due_date: '2026-12-01',
        due_time: '20:00',
        urgency: 5,
      }),
    ]
    const res = computeBootstrap(ws, {
      section: 'all',
      filters: {
        q: '',
        kind: 'all',
        subjects: [],
        urgentOnly: false,
        hasAttachment: false,
        sender: '',
        selectedDate: null,
        scope: 'focused',
      },
      now: new Date('2026-12-01T10:00:00+05:30'),
    })
    expect(res.counts.due_today).toBe(1)
    expect(res.items[0].lifecycle).toBe('today')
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

    expect(screen.queryByText('Urgent')).not.toBeInTheDocument()
    expect(screen.getByText('Today 2pm')).toBeInTheDocument()

    fireEvent.click(screen.getByText('Design Jury Submission'))
    expect(screen.getByText('Show full message')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Show full message'))
    expect(screen.getByText('Show less')).toBeInTheDocument()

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

    const t = truncateAtWordBoundary('one two three four five', 12)
    expect(t.isTruncated).toBe(true)
    expect(t.text).toBe('one two…')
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

describe('Part A quick-add local date/time parser', () => {
  it('parses tomorrow, weekday, and 12h/24h times without any API call', () => {
    const now = new Date('2026-12-01T10:00:00+05:30')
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

describe('ConnectionsModal & SettingsDrawer local workflows', () => {
  it('completes stateless Telegram OTP + 2FA login, saves Gemini key, and saves groups locally', async () => {
    let ws: LocalWorkspace = createEmptyWorkspace()
    const updateWorkspace = (updater: (prev: LocalWorkspace) => LocalWorkspace): LocalWorkspace => {
      ws = updater(ws)
      return ws
    }

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const body = JSON.parse(String(init?.body || '{}'))
      if (url === '/api/telegram/start') {
        expect(body.api_id).toBe(12345)
        return new Response(
          JSON.stringify({
            ok: true,
            phone_code_hash: 'hash-1',
            temp_session: 'temp-sess-1',
            step: 'awaiting_code',
          }),
          { status: 200 }
        )
      }
      if (url === '/api/telegram/verify' && body.step === 'awaiting_code') {
        return new Response(
          JSON.stringify({
            ok: true,
            status: 'password_required',
            temp_session: 'temp-sess-2',
          }),
          { status: 200 }
        )
      }
      if (url === '/api/telegram/verify' && body.step === 'awaiting_password') {
        return new Response(
          JSON.stringify({
            ok: true,
            status: 'connected',
            session_string: 'final-session-abc',
            display_name: 'Partish',
          }),
          { status: 200 }
        )
      }
      return new Response('{}', { status: 404 })
    })
    vi.stubGlobal('fetch', fetchMock)

    const onSyncNow = vi.fn(async () => {})

    const { rerender } = render(
      <ConnectionsModal
        open
        initialTab="telegram"
        workspace={ws}
        statusInfo={null}
        onClose={() => {}}
        onUpdateWorkspace={updateWorkspace}
        onSyncNow={onSyncNow}
      />
    )

    fireEvent.change(screen.getByPlaceholderText('e.g. 12345678'), { target: { value: '12345' } })
    fireEvent.change(screen.getByPlaceholderText('32-char hex string'), {
      target: { value: 'hashval' },
    })
    fireEvent.change(screen.getByPlaceholderText('+91 98765 43210'), {
      target: { value: '+919876543210' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Send Telegram Code/i }))

    const codeInput = await screen.findByPlaceholderText('12345')
    fireEvent.change(codeInput, { target: { value: '77889' } })
    fireEvent.click(screen.getByRole('button', { name: /Verify Code/i }))

    const pwdInput = await screen.findByPlaceholderText('Enter 2FA password')
    fireEvent.change(pwdInput, { target: { value: 'secret-2fa' } })
    fireEvent.click(screen.getByRole('button', { name: /Verify 2FA Password/i }))

    await waitFor(() => {
      expect(ws.telegram.sessionString).toBe('final-session-abc')
      expect(ws.telegram.displayName).toBe('Partish')
    })

    // Switch to Gemini API tab and save key locally
    fireEvent.click(screen.getByRole('button', { name: /Gemini API/i }))
    fireEvent.change(screen.getByPlaceholderText('AIzaSy...'), {
      target: { value: 'AIzaTestKey123' },
    })
    fireEvent.click(screen.getByRole('button', { name: /Save Gemini Key/i }))
    expect(ws.geminiApiKey).toBe('AIzaTestKey123')

    // Re-render on Groups tab, add manual group, Save & Sync Now
    rerender(
      <ConnectionsModal
        open
        initialTab="groups"
        workspace={ws}
        statusInfo={null}
        onClose={() => {}}
        onUpdateWorkspace={updateWorkspace}
        onSyncNow={onSyncNow}
      />
    )
    fireEvent.change(screen.getByPlaceholderText(/@group_username or -1001234567890/i), {
      target: { value: '@design_batch' },
    })
    fireEvent.click(screen.getByRole('button', { name: /^Add$/i }))
    fireEvent.click(screen.getByRole('button', { name: /Save & Sync Now/i }))

    await waitFor(() => {
      expect(ws.groups.some((g) => g.chat_id === '@design_batch' && g.enabled)).toBe(true)
      expect(onSyncNow).toHaveBeenCalledTimes(1)
    })
  })

  it('supports timezone updates, analog clock toggle, and local data reset in SettingsDrawer', () => {
    const ws = createEmptyWorkspace()
    const onToggleClock = vi.fn()
    const onChangeTimezone = vi.fn()
    const onClearWorkspace = vi.fn()
    const onClose = vi.fn()

    render(
      <SettingsDrawer
        open
        workspace={ws}
        analogClockEnabled
        onToggleAnalogClock={onToggleClock}
        onChangeTimezone={onChangeTimezone}
        onClearWorkspace={onClearWorkspace}
        onOpenConnections={() => {}}
        onClose={onClose}
      />
    )

    fireEvent.change(screen.getByLabelText(/Planner Timezone/i), { target: { value: 'UTC' } })
    expect(onChangeTimezone).toHaveBeenCalledWith('UTC')

    fireEvent.click(screen.getByRole('checkbox'))
    expect(onToggleClock).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: /Clear Local Data/i }))
    fireEvent.click(screen.getByRole('button', { name: /^Confirm$/i }))
    expect(onClearWorkspace).toHaveBeenCalledTimes(1)
  })
})
