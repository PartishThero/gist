export type SectionKey = 'academic' | 'events' | 'lost_found' | 'all'

export type UpdateKind = 'deadline' | 'event' | 'info'

export type UpdateStatus = 'active' | 'done' | 'pinned'

export type LifecycleBucket =
  | 'overdue'
  | 'today'
  | 'tomorrow'
  | 'this_week'
  | 'later'
  | 'undated'
  | 'past'

export interface UpdateHistoryEntry {
  changed_at: string
  note: string
  old_title?: string
  old_due_date?: string | null
  old_due_time?: string | null
  new_due_date?: string | null
  new_due_time?: string | null
  source_msg_id?: number
}

export interface SuggestedChange {
  title: string
  summary: string
  due_date: string | null
  due_time: string | null
  urgency: number
  note: string
  source_msg_id: number
  detected_at: string
}

export interface MonitoredGroup {
  id: string
  chat_id: string
  title: string
  last_msg_id: number
  backfill_done?: boolean
  backfill_min_id?: number
  enabled: boolean
  last_synced_at: string | null
  last_batch_tail?: Record<string, unknown>[]
  item_count: number
}

export interface TelegramDialogItem {
  chat_id: string
  title: string
  username: string
  kind: 'group' | 'channel'
  unread_count: number
  is_monitored?: boolean
}

export interface PulseUpdate {
  id: string
  group_id?: string | null
  group_title?: string
  section: 'academic' | 'events' | 'lost_found'
  kind: UpdateKind
  subject: string | null
  tag: string
  title: string
  summary: string
  urgency: number
  due_date: string | null
  due_time: string | null
  event_date: string | null
  confidence: number
  effective_urgency?: number
  is_urgent?: boolean
  archive_prompt?: boolean
  lifecycle: LifecycleBucket
  has_attachment: boolean
  is_new?: boolean
  sender_name: string
  sender_role: string
  primary_msg_id: number | null
  source?: 'telegram' | 'personal' | null
  source_msg_ids: number[]
  attachment_name: string
  original_excerpt: string
  telegram_link: string
  status: UpdateStatus
  is_personal?: boolean
  manual_order?: number | null
  edited_by_user: boolean
  acknowledged_at: string | null
  dismissed_at: string | null
  first_seen_at: string | null
  last_seen_at: string | null
  history: UpdateHistoryEntry[]
  suggested_change: SuggestedChange | null
  msg_timestamp: string
  created_at: string
}

export interface DateMetaEntry {
  count: number
  has_urgent: boolean
}

export interface SectionCounts {
  academic: number
  events: number
  lost_found: number
  all: number
  done: number
  past: number
  urgent: number
  overdue: number
  old_overdue_count: number
  due_today: number
  undated: number
  new_since_last_visit: number
  subjects: string[]
  senders: string[]
  event_dates: string[]
  date_meta: Record<string, DateMetaEntry>
}

export interface StatusInfo {
  ok: boolean
  group_title: string
  timezone: string
  info_archive_days: number
  telegram_configured: boolean
  telegram_phone_hint?: string
  telegram_display_name?: string
  gemini_configured: boolean
  gemini_key_hint?: string
  gemini_model: string
  monitored_groups: MonitoredGroup[]
  monitored_groups_count: number
  last_synced_at: string
  last_error: string
  last_sync_status: string
  new_since_last_visit: number
}
