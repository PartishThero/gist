import type { FilterState } from '../components/FilterBar'
import type {
  DateMetaEntry,
  LifecycleBucket,
  MonitoredGroup,
  PulseUpdate,
  SectionCounts,
  SectionKey,
  StatusInfo,
  UpdateKind,
  UpdateStatus,
} from '../types'

const WORKSPACE_STORAGE_KEY = 'gist_workspace_v1'

export interface TelegramConfig {
  apiId: number | null
  apiHash: string
  sessionString: string
  phoneHint: string
  displayName: string
}

export interface LocalWorkspace {
  timezone: string
  geminiApiKey: string
  telegram: TelegramConfig
  groups: MonitoredGroup[]
  updates: PulseUpdate[]
  lastSyncedAt: string
  lastError: string
  lastSyncStatus: string
  lastVisitAt: string
}

const LIFECYCLE_ORDER: Record<LifecycleBucket, number> = {
  overdue: 0,
  today: 1,
  tomorrow: 2,
  this_week: 3,
  later: 4,
  undated: 5,
  past: 6,
}

export function createEmptyWorkspace(): LocalWorkspace {
  return {
    timezone: 'Asia/Kolkata',
    geminiApiKey: '',
    telegram: {
      apiId: null,
      apiHash: '',
      sessionString: '',
      phoneHint: '',
      displayName: '',
    },
    groups: [],
    updates: [],
    lastSyncedAt: '',
    lastError: '',
    lastSyncStatus: 'Not synced yet',
    lastVisitAt: '',
  }
}

export function loadWorkspace(): LocalWorkspace {
  try {
    const raw = localStorage.getItem(WORKSPACE_STORAGE_KEY)
    if (!raw) return createEmptyWorkspace()
    const parsed = JSON.parse(raw) as Partial<LocalWorkspace>
    const base = createEmptyWorkspace()
    return {
      ...base,
      ...parsed,
      telegram: {
        ...base.telegram,
        ...(parsed.telegram || {}),
      },
      groups: Array.isArray(parsed.groups) ? parsed.groups : [],
      updates: Array.isArray(parsed.updates) ? parsed.updates : [],
    }
  } catch {
    return createEmptyWorkspace()
  }
}

export function saveWorkspace(ws: LocalWorkspace): LocalWorkspace {
  try {
    localStorage.setItem(WORKSPACE_STORAGE_KEY, JSON.stringify(ws))
  } catch {
    // Ignore storage quota errors in restricted environments
  }
  return ws
}

export function maskSecret(value: string): string {
  const cleaned = (value || '').trim()
  if (!cleaned) return ''
  if (cleaned.length <= 7) return '••••'
  return `${cleaned.slice(0, 4)}••••${cleaned.slice(-3)}`
}

export function maskPhone(phone: string): string {
  const cleaned = (phone || '').trim()
  if (!cleaned) return ''
  if (cleaned.length <= 5) return '••••'
  return `${cleaned.slice(0, 4)}••••${cleaned.slice(-3)}`
}

function makeId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `id_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
}

function formatDateInTz(d: Date, tz: string): string {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(d)
}

function formatTimeInTz(d: Date, tz: string): string {
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: tz,
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
    .formatToParts(d)
    .reduce<Record<string, string>>((acc, p) => {
      if (p.type !== 'literal') acc[p.type] = p.value
      return acc
    }, {})
  return `${parts.hour || '00'}:${parts.minute || '00'}`
}

function daysBetweenIsoDates(aIso: string, bIso: string): number {
  const aMs = new Date(`${aIso}T00:00:00Z`).getTime()
  const bMs = new Date(`${bIso}T00:00:00Z`).getTime()
  return Math.round((aMs - bMs) / 86400000)
}

function computeLifecycle(
  item: Pick<PulseUpdate, 'kind' | 'status' | 'due_date' | 'due_time' | 'msg_timestamp' | 'acknowledged_at'>,
  timezone = 'Asia/Kolkata',
  now = new Date(),
  infoArchiveDays = 14
): LifecycleBucket {
  if (item.status === 'done' || item.acknowledged_at) {
    return 'past'
  }
  const todayIso = formatDateInTz(now, timezone)
  const nowHm = formatTimeInTz(now, timezone)

  if (item.due_date) {
    const diffDays = daysBetweenIsoDates(item.due_date, todayIso)
    if (item.kind === 'deadline') {
      const deadlinePassed =
        diffDays < 0 || (diffDays === 0 && Boolean(item.due_time) && nowHm > String(item.due_time).slice(0, 5))
      if (deadlinePassed) return 'overdue'
    } else if (diffDays < 0) {
      return 'past'
    }
    if (diffDays === 0) return 'today'
    if (diffDays === 1) return 'tomorrow'
    if (diffDays >= 2 && diffDays <= 7) return 'this_week'
    return 'later'
  }

  if (item.kind === 'info') {
    if (item.status === 'pinned') return 'undated'
    const msgIso = item.msg_timestamp ? formatDateInTz(new Date(item.msg_timestamp), timezone) : todayIso
    if (daysBetweenIsoDates(todayIso, msgIso) >= infoArchiveDays) {
      return 'past'
    }
  }
  return 'undated'
}

function computeUrgency(
  item: Pick<PulseUpdate, 'kind' | 'urgency' | 'due_date' | 'due_time'>,
  lifecycle: LifecycleBucket,
  timezone = 'Asia/Kolkata',
  now = new Date()
): { effective_urgency: number; is_urgent: boolean } {
  const baseUrg = Math.max(1, Math.min(5, Number(item.urgency || 3)))
  if (lifecycle === 'past') {
    return { effective_urgency: Math.max(1, baseUrg - 2), is_urgent: false }
  }
  if (!item.due_date) {
    const capped = item.kind === 'info' ? Math.min(baseUrg, 3) : Math.min(baseUrg, 4)
    return { effective_urgency: capped, is_urgent: false }
  }

  const todayIso = formatDateInTz(now, timezone)
  const nowHm = formatTimeInTz(now, timezone)
  const [nh, nm] = nowHm.split(':').map(Number)
  const [dh, dm] = (item.due_time || '23:59').slice(0, 5).split(':').map(Number)
  const dayDiff = daysBetweenIsoDates(item.due_date, todayIso)
  const hoursUntil = dayDiff * 24 + ((dh - nh) + (dm - nm) / 60)

  let eff = baseUrg
  if (lifecycle === 'overdue' || hoursUntil < 0) {
    const overdueDays = Math.max(0, -hoursUntil / 24)
    if (overdueDays <= 3) {
      eff = item.kind === 'deadline' ? Math.max(baseUrg, 4) : baseUrg
    } else if (overdueDays <= 7) {
      eff = Math.max(1, baseUrg - 1)
    } else {
      eff = Math.max(1, baseUrg - 2)
    }
    return { effective_urgency: eff, is_urgent: eff >= 4 && lifecycle === 'overdue' }
  }

  if (hoursUntil <= 24) {
    eff = item.kind === 'deadline' ? Math.min(5, baseUrg + 1) : baseUrg
  } else if (hoursUntil <= 48) {
    eff = item.kind === 'deadline' && baseUrg >= 3 ? Math.max(baseUrg, 4) : baseUrg
  } else if (hoursUntil > 168) {
    eff = Math.min(baseUrg, 3)
  }
  return { effective_urgency: eff, is_urgent: eff >= 4 && hoursUntil <= 48 }
}

export function computeBootstrap(
  ws: LocalWorkspace,
  options: { section: SectionKey; filters: FilterState; now?: Date }
): { items: PulseUpdate[]; counts: SectionCounts; statusInfo: StatusInfo } {
  const now = options.now || new Date()
  const tz = ws.timezone || 'Asia/Kolkata'
  const todayIso = formatDateInTz(now, tz)
  const lastVisitMs = ws.lastVisitAt ? new Date(ws.lastVisitAt).getTime() : 0

  const enriched = ws.updates
    .filter((u) => !u.dismissed_at)
    .map((u) => {
      const lifecycle = computeLifecycle(u, tz, now)
      const { effective_urgency, is_urgent } = computeUrgency(u, lifecycle, tz, now)
      const msgIso = u.msg_timestamp ? formatDateInTz(new Date(u.msg_timestamp), tz) : todayIso
      const archivePrompt =
        lifecycle === 'undated' &&
        u.kind === 'info' &&
        u.status === 'pinned' &&
        daysBetweenIsoDates(todayIso, msgIso) >= 30
      const firstSeenMs = u.first_seen_at ? new Date(u.first_seen_at).getTime() : 0
      const isNew = Boolean(lastVisitMs && firstSeenMs && firstSeenMs > lastVisitMs && lifecycle !== 'past')
      return {
        ...u,
        lifecycle,
        effective_urgency,
        is_urgent,
        archive_prompt: archivePrompt,
        has_attachment: Boolean(u.attachment_name),
        is_new: isNew,
      }
    })

  // Scoped to selected group if group filter is active
  const groupScoped = options.filters.groupId
    ? enriched.filter((u) => u.group_id === options.filters.groupId)
    : enriched

  const activeNonPast = groupScoped.filter((u) => u.lifecycle !== 'past')
  const sectionScoped =
    options.section === 'all' ? groupScoped : groupScoped.filter((u) => u.section === options.section)

  const subjects = new Set<string>()
  const senders = new Set<string>()
  const dateMeta: Record<string, DateMetaEntry> = {}
  let done = 0
  let past = 0
  let urgent = 0
  let overdue = 0
  let oldOverdue = 0
  let dueToday = 0
  let undated = 0
  let newSinceLast = 0

  for (const u of sectionScoped) {
    if (u.lifecycle === 'past') {
      past += 1
      if (u.status === 'done') done += 1
      continue
    }
    if (u.subject) subjects.add(u.subject)
    if (u.sender_name) senders.add(u.sender_name)
    if (u.is_urgent) urgent += 1
    if (u.lifecycle === 'overdue') {
      overdue += 1
      if (u.due_date && daysBetweenIsoDates(todayIso, u.due_date) >= 14) {
        oldOverdue += 1
      }
    }
    if (u.lifecycle === 'today') dueToday += 1
    if (u.lifecycle === 'undated') undated += 1
    if (u.is_new) newSinceLast += 1
    if (u.due_date) {
      const prev = dateMeta[u.due_date] || { count: 0, has_urgent: false }
      dateMeta[u.due_date] = {
        count: prev.count + 1,
        has_urgent: prev.has_urgent || Boolean(u.is_urgent),
      }
    }
  }

  const counts: SectionCounts = {
    academic: activeNonPast.filter((u) => u.section === 'academic').length,
    events: activeNonPast.filter((u) => u.section === 'events').length,
    lost_found: activeNonPast.filter((u) => u.section === 'lost_found').length,
    all: activeNonPast.length,
    done,
    past,
    urgent,
    overdue,
    old_overdue_count: oldOverdue,
    due_today: dueToday,
    undated,
    new_since_last_visit: newSinceLast,
    subjects: Array.from(subjects).sort(),
    senders: Array.from(senders).sort(),
    event_dates: Object.keys(dateMeta).sort(),
    date_meta: dateMeta,
  }

  // Apply filter criteria
  const qLower = options.filters.q.trim().toLowerCase()
  const subjectSet = new Set(options.filters.subjects.map((s) => s.toLowerCase()))
  const filtered = sectionScoped.filter((u) => {
    if (options.filters.kind !== 'all' && u.kind !== options.filters.kind) return false
    if (subjectSet.size > 0 && !subjectSet.has((u.subject || '').toLowerCase())) return false
    if (options.filters.selectedDate) {
      if (options.filters.selectedDate === 'undated') {
        if (u.due_date !== null) return false
      } else if (u.due_date !== options.filters.selectedDate) {
        return false
      }
    }
    if (options.filters.urgentOnly && !(Number(u.effective_urgency || 0) >= 4)) return false
    if (options.filters.hasAttachment && !u.attachment_name) return false
    if (
      options.filters.sender &&
      !u.sender_name.toLowerCase().includes(options.filters.sender.trim().toLowerCase())
    ) {
      return false
    }
    if (qLower) {
      const haystack = [
        u.title,
        u.summary,
        u.sender_name,
        u.attachment_name,
        u.original_excerpt,
        u.subject || '',
        u.group_title || '',
      ]
        .join('\n')
        .toLowerCase()
      if (!haystack.includes(qLower)) return false
    }
    return true
  })

  filtered.sort((a, b) => {
    const la = LIFECYCLE_ORDER[a.lifecycle] ?? 6
    const lb = LIFECYCLE_ORDER[b.lifecycle] ?? 6
    if (la !== lb) return la - lb

    const pa = a.status === 'pinned' ? 0 : 1
    const pb = b.status === 'pinned' ? 0 : 1
    if (pa !== pb) return pa - pb

    const moa = a.manual_order ?? Number.MAX_SAFE_INTEGER
    const mob = b.manual_order ?? Number.MAX_SAFE_INTEGER
    if (moa !== mob) return moa - mob

    const da = a.due_date || '9999-12-31'
    const db = b.due_date || '9999-12-31'
    if (da !== db) {
      return a.lifecycle === 'overdue' ? db.localeCompare(da) : da.localeCompare(db)
    }

    const ta = a.due_time || (a.lifecycle === 'overdue' ? '00:00' : '23:59')
    const tb = b.due_time || (b.lifecycle === 'overdue' ? '00:00' : '23:59')
    if (ta !== tb) {
      return a.lifecycle === 'overdue' ? tb.localeCompare(ta) : ta.localeCompare(tb)
    }

    return new Date(b.msg_timestamp).getTime() - new Date(a.msg_timestamp).getTime()
  })

  // Attach live item counts per monitored group
  const countsByGroup = new Map<string, number>()
  for (const u of enriched) {
    if (u.group_id) {
      countsByGroup.set(u.group_id, (countsByGroup.get(u.group_id) || 0) + 1)
    }
  }
  const monitoredGroups = ws.groups.map((g) => ({
    ...g,
    item_count: countsByGroup.get(g.chat_id) || 0,
  }))

  const enabledGroups = monitoredGroups.filter((g) => g.enabled)
  const statusInfo: StatusInfo = {
    ok: true,
    group_title:
      enabledGroups.length === 1
        ? enabledGroups[0].title
        : enabledGroups.length > 1
          ? `${enabledGroups.length} groups`
          : 'Workspace',
    timezone: tz,
    info_archive_days: 7,
    telegram_configured: Boolean(ws.telegram.apiId && ws.telegram.apiHash && ws.telegram.sessionString),
    telegram_phone_hint: ws.telegram.phoneHint,
    telegram_display_name: ws.telegram.displayName,
    gemini_configured: Boolean(ws.geminiApiKey.trim()),
    gemini_key_hint: maskSecret(ws.geminiApiKey),
    gemini_model: 'gemini-2.5-flash',
    monitored_groups: monitoredGroups,
    monitored_groups_count: enabledGroups.length,
    last_synced_at: ws.lastSyncedAt,
    last_error: ws.lastError,
    last_sync_status: ws.lastSyncStatus,
    new_since_last_visit: newSinceLast,
  }

  return { items: filtered, counts, statusInfo }
}

export function createPersonalTodoItem(input: {
  title: string
  due_date: string | null
  due_time: string | null
  section: 'academic' | 'events' | 'lost_found'
  subject?: string | null
}): PulseUpdate {
  const nowIso = new Date().toISOString()
  return {
    id: makeId(),
    group_id: null,
    group_title: 'Personal',
    section: input.section,
    kind: input.due_date ? 'deadline' : 'info',
    subject: input.subject || 'Personal',
    tag: 'TASK',
    title: input.title.trim(),
    summary: '',
    urgency: input.due_date ? 4 : 3,
    due_date: input.due_date,
    due_time: input.due_time,
    event_date: input.due_date,
    confidence: 1,
    lifecycle: 'undated',
    has_attachment: false,
    sender_name: 'You',
    sender_role: 'Personal',
    primary_msg_id: null,
    source: 'personal',
    source_msg_ids: [],
    attachment_name: '',
    original_excerpt: '',
    telegram_link: '',
    status: 'active',
    is_personal: true,
    manual_order: null,
    edited_by_user: true,
    acknowledged_at: null,
    dismissed_at: null,
    first_seen_at: nowIso,
    last_seen_at: nowIso,
    history: [],
    suggested_change: null,
    msg_timestamp: nowIso,
    created_at: nowIso,
  }
}

export interface StatelessSyncResponse {
  ok: boolean
  items: Array<{
    group_chat_id: string
    group_title: string
    section: 'academic' | 'events' | 'lost_found'
    kind: UpdateKind
    subject: string | null
    tag: string
    title: string
    summary: string
    urgency: number
    due_date: string | null
    due_time: string | null
    confidence: number
    supersedes_local_id?: string | null
    change_note?: string
    sender_name: string
    sender_role: string
    primary_msg_id: number
    source_msg_ids: number[]
    attachment_name: string
    original_excerpt: string
    telegram_link: string
    msg_timestamp: string
  }>
  group_cursors: Record<
    string,
    {
      last_msg_id: number
      backfill_done?: boolean
      backfill_min_id?: number
      title: string
      last_batch_tail: Record<string, unknown>[]
    }
  >
  groups_synced: number
  gemini_calls?: number
  needs_more_backfill?: boolean
  last_synced_at: string
}

export function mergeSyncResponse(ws: LocalWorkspace, syncRes: StatelessSyncResponse): LocalWorkspace {
  const nowIso = syncRes.last_synced_at || new Date().toISOString()
  const nextUpdates = [...ws.updates]

  for (const incoming of syncRes.items || []) {
    // 1. Check supersede target first
    if (incoming.supersedes_local_id) {
      const idx = nextUpdates.findIndex((u) => u.id === incoming.supersedes_local_id && !u.dismissed_at)
      if (idx !== -1) {
        const target = nextUpdates[idx]
        const alreadyRecorded = target.history.some((h) => h.source_msg_id === incoming.primary_msg_id)
        if (alreadyRecorded) continue

        if (target.edited_by_user) {
          nextUpdates[idx] = {
            ...target,
            last_seen_at: nowIso,
            suggested_change: {
              title: incoming.title,
              summary: incoming.summary,
              due_date: incoming.due_date,
              due_time: incoming.due_time,
              urgency: incoming.urgency,
              note: incoming.change_note || 'Detected follow-up update',
              source_msg_id: incoming.primary_msg_id,
              detected_at: nowIso,
            },
          }
        } else {
          const incomingMs = new Date(incoming.msg_timestamp).getTime()
          const targetMs = new Date(target.msg_timestamp).getTime()
          const useIncomingSource =
            !Number.isNaN(incomingMs) && (Number.isNaN(targetMs) || incomingMs >= targetMs)
          nextUpdates[idx] = {
            ...target,
            title: incoming.title,
            summary: incoming.summary || target.summary,
            due_date: incoming.due_date,
            event_date: incoming.due_date,
            due_time: incoming.due_time,
            urgency: incoming.urgency,
            msg_timestamp: useIncomingSource ? incoming.msg_timestamp : target.msg_timestamp,
            original_excerpt: useIncomingSource
              ? incoming.original_excerpt || target.original_excerpt
              : target.original_excerpt,
            sender_name: useIncomingSource ? incoming.sender_name || target.sender_name : target.sender_name,
            telegram_link: useIncomingSource
              ? incoming.telegram_link || target.telegram_link
              : target.telegram_link,
            last_seen_at: nowIso,
            history: [
              ...target.history,
              {
                changed_at: nowIso,
                note: incoming.change_note || 'Updated from follow-up message',
                old_title: target.title,
                old_due_date: target.due_date,
                old_due_time: target.due_time,
                new_due_date: incoming.due_date,
                new_due_time: incoming.due_time,
                source_msg_id: incoming.primary_msg_id,
              },
            ],
          }
        }
        continue
      }
    }

    // 2. Deduplicate by (group_id, primary_msg_id), preserving dismissed & user-edited items
    const existingIdx = nextUpdates.findIndex(
      (u) => u.group_id === incoming.group_chat_id && u.primary_msg_id === incoming.primary_msg_id
    )
    if (existingIdx !== -1) {
      const existing = nextUpdates[existingIdx]
      if (existing.dismissed_at || existing.edited_by_user) {
        continue
      }
      nextUpdates[existingIdx] = {
        ...existing,
        group_title: incoming.group_title,
        section: incoming.section,
        tag: incoming.tag,
        kind: incoming.kind,
        subject: incoming.subject,
        title: incoming.title,
        summary: incoming.summary,
        urgency: incoming.urgency,
        due_date: incoming.due_date,
        event_date: incoming.due_date,
        due_time: incoming.due_time,
        confidence: incoming.confidence,
        source_msg_ids: incoming.source_msg_ids,
        attachment_name: incoming.attachment_name,
        original_excerpt: incoming.original_excerpt,
        telegram_link: incoming.telegram_link,
        last_seen_at: nowIso,
      }
      continue
    }

    // 2b. Deduplicate identical auto-forwarded channel announcements across monitored groups
    const normExcerpt = (incoming.original_excerpt || '').trim().toLowerCase()
    const normAtt = (incoming.attachment_name || '').trim().toLowerCase()
    const inMs = new Date(incoming.msg_timestamp).getTime()
    if ((normExcerpt.length >= 24 || normAtt) && !Number.isNaN(inMs)) {
      const dupForward = nextUpdates.some((u) => {
        if (u.group_id === incoming.group_chat_id) return false
        const uMs = new Date(u.msg_timestamp).getTime()
        if (Number.isNaN(uMs) || Math.abs(inMs - uMs) > 15 * 60 * 1000) return false
        const sameExcerpt =
          normExcerpt.length >= 24 && (u.original_excerpt || '').trim().toLowerCase() === normExcerpt
        const sameAtt = Boolean(normAtt) && (u.attachment_name || '').trim().toLowerCase() === normAtt
        return sameExcerpt || sameAtt
      })
      if (dupForward) {
        continue
      }
    }

    // 3. Insert fresh extracted item
    nextUpdates.push({
      id: makeId(),
      group_id: incoming.group_chat_id,
      group_title: incoming.group_title,
      section: incoming.section,
      kind: incoming.kind,
      subject: incoming.subject,
      tag: incoming.tag,
      title: incoming.title,
      summary: incoming.summary,
      urgency: incoming.urgency,
      due_date: incoming.due_date,
      due_time: incoming.due_time,
      event_date: incoming.due_date,
      confidence: incoming.confidence,
      lifecycle: 'undated',
      has_attachment: Boolean(incoming.attachment_name),
      sender_name: incoming.sender_name,
      sender_role: incoming.sender_role,
      primary_msg_id: incoming.primary_msg_id,
      source: 'telegram',
      source_msg_ids: incoming.source_msg_ids,
      attachment_name: incoming.attachment_name,
      original_excerpt: incoming.original_excerpt,
      telegram_link: incoming.telegram_link,
      status: 'active' as UpdateStatus,
      is_personal: false,
      manual_order: null,
      edited_by_user: false,
      acknowledged_at: null,
      dismissed_at: null,
      first_seen_at: nowIso,
      last_seen_at: nowIso,
      history: [],
      suggested_change: null,
      msg_timestamp: incoming.msg_timestamp,
      created_at: nowIso,
    })
  }

  const nextGroups = ws.groups.map((g) => {
    const cur = syncRes.group_cursors?.[g.chat_id]
    if (!cur) return g
    return {
      ...g,
      title: cur.title || g.title,
      last_msg_id: Math.max(g.last_msg_id || 0, cur.last_msg_id || 0),
      backfill_done: cur.backfill_done !== undefined ? Boolean(cur.backfill_done) : g.backfill_done,
      backfill_min_id:
        cur.backfill_min_id !== undefined ? cur.backfill_min_id : g.backfill_min_id,
      last_batch_tail: cur.last_batch_tail || g.last_batch_tail,
      last_synced_at: nowIso,
    }
  })

  return {
    ...ws,
    groups: nextGroups,
    updates: nextUpdates,
    lastSyncedAt: nowIso,
    lastError: '',
    lastSyncStatus: `Synced ${syncRes.items.length} item(s) across ${syncRes.groups_synced} group(s)`,
  }
}

export function importWorkspaceBackup(
  currentWs: LocalWorkspace,
  rawJson: string
): { workspace: LocalWorkspace; itemCount: number; groupCount: number } {
  let parsed: Record<string, unknown>
  try {
    parsed = JSON.parse(rawJson) as Record<string, unknown>
  } catch {
    throw new Error('Selected file is not valid JSON.')
  }

  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('Invalid Gist backup format.')
  }
  if (!Array.isArray(parsed.updates) || !Array.isArray(parsed.groups)) {
    throw new Error('This file is missing Gist groups or updates.')
  }

  const sanitizedGroups: MonitoredGroup[] = parsed.groups
    .filter((g): g is Record<string, unknown> => Boolean(g && typeof g === 'object'))
    .map((g) => {
      const chatId = String(g.chat_id || g.id || '').trim()
      return {
        id: String(g.id || chatId),
        chat_id: chatId,
        title: String(g.title || chatId),
        last_msg_id: Number(g.last_msg_id || 0) || 0,
        backfill_done: Boolean(g.backfill_done),
        backfill_min_id: Number(g.backfill_min_id || 0) || 0,
        enabled: g.enabled !== false,
        last_synced_at: typeof g.last_synced_at === 'string' ? g.last_synced_at : null,
        last_batch_tail: Array.isArray(g.last_batch_tail)
          ? (g.last_batch_tail as Record<string, unknown>[])
          : [],
        item_count: Number(g.item_count || 0) || 0,
      }
    })
    .filter((g) => g.chat_id.length > 0)

  const sanitizedUpdates: PulseUpdate[] = parsed.updates
    .filter((u): u is Record<string, unknown> => Boolean(u && typeof u === 'object' && u.title))
    .map((u) => ({
      ...(u as unknown as PulseUpdate),
      id: String(u.id || makeId()),
      history: Array.isArray(u.history) ? (u.history as PulseUpdate['history']) : [],
      source_msg_ids: Array.isArray(u.source_msg_ids) ? (u.source_msg_ids as number[]) : [],
    }))

  const importedLastSyncedAt =
    typeof parsed.lastSyncedAt === 'string' && parsed.lastSyncedAt
      ? parsed.lastSyncedAt
      : typeof parsed.exported_at === 'string' && parsed.exported_at
        ? parsed.exported_at
        : currentWs.lastSyncedAt

  const nextWorkspace: LocalWorkspace = {
    ...currentWs,
    timezone:
      typeof parsed.timezone === 'string' && parsed.timezone.trim()
        ? parsed.timezone.trim()
        : currentWs.timezone,
    groups: sanitizedGroups,
    updates: sanitizedUpdates,
    lastSyncedAt: importedLastSyncedAt,
    lastError: '',
    lastSyncStatus: `Imported ${sanitizedUpdates.length} item(s)`,
  }

  return {
    workspace: nextWorkspace,
    itemCount: sanitizedUpdates.length,
    groupCount: sanitizedGroups.filter((g) => g.enabled).length,
  }
}
