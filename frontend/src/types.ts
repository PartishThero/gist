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

export interface AuthUser {
  id: string
  email?: string
  identifier: string
  display_name: string
  is_admin?: boolean
  timezone: string
  telegram_connected: boolean
  telegram_status?: 'active' | 'needs_reauth' | 'disconnected'
  telegram_phone_hint: string
  telegram_display_name: string
  gemini_configured: boolean
  gemini_key_hint: string
  gemini_key_status?: 'unset' | 'active' | 'invalid'
  has_recovery_key?: boolean
}

export interface AdminUserSummary {
  id: number
  identifier: string
  display_name: string
  is_admin: boolean
  has_recovery_key: boolean
  created_at: string
}

export interface PasswordResetRequestItem {
  id: number
  user_id: number
  identifier: string
  display_name: string
  is_admin: boolean
  status: 'pending' | 'issued' | 'completed' | 'dismissed'
  note: string
  created_at: string
  resolved_at: string | null
}

export interface AuthMeResponse {
  authenticated: boolean
  user?: AuthUser
  has_unclaimed_admin?: boolean
  env_import_available?: boolean
  group_title?: string
  update_count?: number
}

export interface MonitoredGroup {
  id: string
  user_id: string
  chat_id: string
  title: string
  last_msg_id: number
  enabled: boolean
  last_synced_at: string | null
  item_count: number
}

export interface TelegramDialogItem {
  chat_id: string
  title: string
  username: string
  kind: 'group' | 'channel'
  unread_count: number
  is_monitored: boolean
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
  source?: 'telegram' | 'personal' | 'demo' | null
  source_msg_ids: number[]
  attachment_name: string
  original_excerpt: string
  telegram_link: string
  status: UpdateStatus
  is_demo: boolean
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
  active_section?: string
  subjects: string[]
  senders: string[]
  event_dates: string[]
  date_meta: Record<string, DateMetaEntry>
}

export interface SyncJobSummary {
  id: string
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'quota_reached' | 'needs_reauth'
  requested_at: string
  started_at: string | null
  finished_at: string | null
  last_error: string
}

export interface StatusInfo {
  ok: boolean
  user?: AuthUser
  group_title: string
  timezone: string
  info_archive_days: number
  telegram_configured: boolean
  telegram_status?: 'active' | 'needs_reauth' | 'disconnected'
  telegram_last_error?: string
  telegram_phone_hint?: string
  telegram_display_name?: string
  gemini_configured: boolean
  gemini_key_hint?: string
  gemini_key_status?: 'unset' | 'active' | 'invalid'
  gemini_last_error?: string
  gemini_model: string
  gemini_daily_limit: number
  gemini_quota_pct: number
  batch_interval_minutes: number
  batch_max_messages: number
  monitored_groups?: MonitoredGroup[]
  monitored_groups_count?: number
  last_synced_at: string
  last_sync_at: string
  last_error: string
  last_sync_status: string
  sync_job?: SyncJobSummary | null
  new_since_last_visit: number
  has_real_data: boolean
  requests_today: number
  messages_today: number
}

export interface BootstrapResponse {
  ok: boolean
  items: PulseUpdate[]
  total: number
  counts: SectionCounts
  status: StatusInfo
}
