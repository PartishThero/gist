import type { LifecycleBucket, PulseUpdate } from '../types'

export interface LifecycleGroupMeta {
  key: LifecycleBucket
  label: string
  isAmber?: boolean
}

const LIFECYCLE_GROUPS: LifecycleGroupMeta[] = [
  { key: 'overdue', label: 'Overdue', isAmber: true },
  { key: 'today', label: 'Today' },
  { key: 'tomorrow', label: 'Tomorrow' },
  { key: 'this_week', label: 'Next 7 days' },
  { key: 'later', label: 'Later' },
  { key: 'undated', label: 'No date / FYI' },
  { key: 'past', label: 'Done & Past' },
]

const FOCUSED_BUCKETS = new Set<LifecycleBucket>([
  'overdue',
  'today',
  'tomorrow',
  'this_week',
])

export interface GroupedUpdates {
  key: LifecycleBucket
  label: string
  isAmber: boolean
  items: PulseUpdate[]
}

/**
 * Group updates strictly using the backend-computed `lifecycle` field.
 * Empty groups are omitted.
 */
export function groupUpdatesByLifecycle(
  updates: PulseUpdate[],
  options: { focusedOnly?: boolean } = {}
): GroupedUpdates[] {
  const { focusedOnly = false } = options
  const buckets = new Map<LifecycleBucket, PulseUpdate[]>()

  for (const item of updates) {
    const lc: LifecycleBucket = item.lifecycle || 'undated'
    if (focusedOnly && !FOCUSED_BUCKETS.has(lc) && lc !== 'past') {
      continue
    }
    const list = buckets.get(lc)
    if (list) {
      list.push(item)
    } else {
      buckets.set(lc, [item])
    }
  }

  const result: GroupedUpdates[] = []
  for (const meta of LIFECYCLE_GROUPS) {
    const items = buckets.get(meta.key)
    if (items && items.length > 0) {
      result.push({
        key: meta.key,
        label: meta.label,
        isAmber: Boolean(meta.isAmber),
        items,
      })
    }
  }
  return result
}

function formatDueTime12h(dueTime: string | null): string {
  if (!dueTime) return ''
  const parts = dueTime.split(':')
  if (parts.length !== 2) return dueTime
  const hh = Number(parts[0])
  const mm = Number(parts[1])
  if (Number.isNaN(hh) || Number.isNaN(mm)) return dueTime
  const suffix = hh >= 12 ? 'pm' : 'am'
  const hour12 = hh % 12 === 0 ? 12 : hh % 12
  return mm === 0 ? `${hour12}${suffix}` : `${hour12}:${String(mm).padStart(2, '0')}${suffix}`
}

/**
 * Format the single due/date chip:
 * - info items: "FYI" when active, "Past · Nd ago" when past
 * - deadline / event items: "Today 2pm", "Tomorrow", "Fri, 5 Dec", "Overdue 2d", or "Past · Nd ago"
 */
export function formatDueChip(
  item: Pick<PulseUpdate, 'kind' | 'due_date' | 'due_time' | 'lifecycle' | 'msg_timestamp'>,
  timezone = 'Asia/Kolkata',
  now = new Date()
): string | null {
  const todayTzStr = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(now)
  const todayMs = new Date(`${todayTzStr}T00:00:00Z`).getTime()

  if (item.lifecycle === 'past') {
    const refIso = item.due_date
      ? `${item.due_date}T00:00:00Z`
      : item.msg_timestamp
    const refDayStr = item.due_date
      ? item.due_date
      : new Intl.DateTimeFormat('en-CA', {
          timeZone: timezone,
          year: 'numeric',
          month: '2-digit',
          day: '2-digit',
        }).format(new Date(refIso))
    const refMs = new Date(`${refDayStr}T00:00:00Z`).getTime()
    const daysAgo = Math.max(0, Math.round((todayMs - refMs) / 86400000))
    return daysAgo === 0 ? 'Past · today' : `Past · ${daysAgo}d ago`
  }

  if (item.kind === 'info') {
    return 'FYI'
  }

  if (!item.due_date) return null
  const timeStr = formatDueTime12h(item.due_time)

  if (item.lifecycle === 'today') {
    return timeStr ? `Today ${timeStr}` : 'Today'
  }
  if (item.lifecycle === 'tomorrow') {
    return timeStr ? `Tomorrow ${timeStr}` : 'Tomorrow'
  }

  const dueMs = new Date(`${item.due_date}T00:00:00Z`).getTime()
  const diffDays = Math.round((dueMs - todayMs) / 86400000)

  if (item.lifecycle === 'overdue') {
    if (diffDays === 0) {
      return timeStr ? `Overdue (${timeStr})` : 'Overdue today'
    }
    const daysLate = Math.max(1, -diffDays)
    return `Overdue ${daysLate}d`
  }

  const d = new Date(`${item.due_date}T12:00:00Z`)
  if (Number.isNaN(d.getTime())) return item.due_date
  const dateLabel = new Intl.DateTimeFormat('en-US', {
    timeZone: 'UTC',
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  }).format(d)

  return timeStr ? `${dateLabel} ${timeStr}` : dateLabel
}

const SUBJECT_DOT_VARS = [
  'var(--theme-accent)',
  'var(--theme-accent-hover)',
  'var(--theme-accent-mid)',
  'var(--theme-accent-bright)',
  'var(--theme-warning-accent)',
  'var(--theme-ink-muted)',
]

/**
 * Deterministic theme dot color per subject for dot + label category display.
 */
export function getSubjectDotColor(subject: string | null): string {
  if (!subject) return 'var(--theme-ink-muted)'
  let hash = 0
  for (let i = 0; i < subject.length; i++) {
    hash = (hash * 31 + subject.charCodeAt(i)) >>> 0
  }
  return SUBJECT_DOT_VARS[hash % SUBJECT_DOT_VARS.length]
}

const SUBJECT_PALETTES = [
  'bg-[var(--theme-badge-bg)] border-[var(--theme-badge-border)] text-[var(--theme-accent-hover)]',
  'bg-[var(--theme-surface-tint)] border-[var(--theme-border)] text-[var(--theme-ink-body)]',
  'bg-[var(--theme-chip-active-bg)] border-[var(--theme-border-strong)] text-[var(--theme-ink)]',
  'bg-[var(--theme-surface-soft)] border-[var(--theme-border-strong)] text-[var(--theme-accent-mid)]',
  'bg-[var(--theme-surface-tint)] border-[var(--theme-badge-border)] text-[var(--theme-ink-strong)]',
  'bg-[var(--theme-badge-bg)] border-[var(--theme-border)] text-[var(--theme-ink-body)]',
]

/**
 * Deterministic muted botanical tint per subject (max 6) so subjects scan cleanly without competing with amber.
 */
export function getSubjectChipClass(subject: string | null): string {
  if (!subject) return 'bg-[var(--theme-surface-tint)] border-[var(--theme-border)] text-[var(--theme-ink-body)]'
  let hash = 0
  for (let i = 0; i < subject.length; i++) {
    hash = (hash * 31 + subject.charCodeAt(i)) >>> 0
  }
  return SUBJECT_PALETTES[hash % SUBJECT_PALETTES.length]
}

export function formatRelativeAge(iso: string, now = new Date()): string {
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return ''
  const diffMin = Math.max(0, Math.round((now.getTime() - ts) / 60000))
  if (diffMin < 1) return 'just now'
  if (diffMin < 60) return `${diffMin}m ago`
  const diffHr = Math.round(diffMin / 60)
  if (diffHr < 24) return `${diffHr}h ago`
  const diffDays = Math.round(diffHr / 24)
  if (diffDays < 7) return `${diffDays}d ago`
  return new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

export function truncateAtWordBoundary(
  text: string,
  maxLen = 140
): { text: string; isTruncated: boolean } {
  const clean = (text || '').trim()
  if (clean.length <= maxLen) {
    return { text: clean, isTruncated: false }
  }
  const slice = clean.slice(0, maxLen)
  const lastSpace = slice.lastIndexOf(' ')
  const cut = lastSpace > Math.floor(maxLen * 0.5) ? slice.slice(0, lastSpace) : slice
  return { text: `${cut.replace(/[.,;:\s]+$/, '')}…`, isTruncated: true }
}
