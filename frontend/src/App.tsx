import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CalendarDays,
  Check,
  CheckCircle2,
  ChevronDown,
  Key,
  Layers,
  Link2,
  Loader2,
  MessageSquare,
  PackageSearch,
  RefreshCw,
  RotateCcw,
  Settings,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from 'motion/react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnalogClockCard } from './components/AnalogClockCard'
import { AnimatedRow, CountUp } from './components/AnimatedPrimitives'
import { ConnectionsModal } from './components/ConnectionsModal'
import { FilterBar, type FilterState } from './components/FilterBar'
import { MiniCalendarCard } from './components/MiniCalendarCard'
import { SettingsDrawer, type ThemeId } from './components/SettingsDrawer'
import { TodaySummaryCard } from './components/TodaySummaryCard'
import { type EditFieldsPayload, UpdateRow } from './components/UpdateRow'
import {
  type LocalWorkspace,
  type StatelessSyncResponse,
  computeBootstrap,
  createEmptyWorkspace,
  importWorkspaceBackup,
  loadWorkspace,
  mergeSyncResponse,
  saveWorkspace,
} from './lib/localStore'
import type { PulseUpdate, SectionKey, UpdateStatus } from './types'
import { formatRelativeAge, groupUpdatesByLifecycle } from './utils/grouping'

const DEFAULT_FILTERS: FilterState = {
  q: '',
  kind: 'all',
  subjects: [],
  urgentOnly: false,
  hasAttachment: false,
  sender: '',
  selectedDate: null,
  groupId: null,
  scope: 'focused',
}

const SECTION_TABS: { key: SectionKey; label: string; icon: typeof Layers }[] = [
  { key: 'all', label: 'All', icon: Layers },
  { key: 'academic', label: 'Academic', icon: BookOpen },
  { key: 'events', label: 'Events', icon: CalendarDays },
  { key: 'lost_found', label: 'Lost & Found', icon: PackageSearch },
]

const GROUP_CAP = 6
const EASE = [0.23, 1, 0.32, 1] as const
const AUTO_SYNC_INTERVAL_MS = 3 * 60 * 1000
const OPEN_SYNC_COOLDOWN_MS = 60 * 1000
const CHUNK_PACING_MS = 13000
const WAKE_SETTLE_DELAY_MS = 4000
const MAX_BACKFILL_CHUNKS = 30

function isWorkspaceSyncReady(ws: LocalWorkspace): boolean {
  return Boolean(
    ws.telegram.apiId &&
      ws.telegram.apiHash &&
      ws.telegram.sessionString &&
      ws.geminiApiKey.trim() &&
      ws.groups.some((g) => g.enabled)
  )
}

function loadBoolPref(key: string, fallback: boolean): boolean {
  try {
    const raw = localStorage.getItem(key)
    if (raw === null) return fallback
    return raw === '1'
  } catch {
    return fallback
  }
}

function loadJsonPref<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

function daysBetweenIso(laterIso: string, earlierIso: string): number {
  const a = new Date(`${laterIso}T00:00:00Z`).getTime()
  const b = new Date(`${earlierIso}T00:00:00Z`).getTime()
  return Math.round((a - b) / 86400000)
}

function formatIsoInTz(date: Date, tz: string): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(date)
  } catch {
    return date.toISOString().slice(0, 10)
  }
}

/* ------------------------------------------------------------------ */
/* Small presentational pieces                                         */
/* ------------------------------------------------------------------ */

function SyncPill({
  syncing,
  label,
  error,
  className = '',
}: {
  syncing: boolean
  label: string
  error?: string | null
  className?: string
}) {
  const tone = error
    ? 'bg-[var(--theme-danger-ink)]'
    : syncing
      ? 'bg-[var(--theme-accent-light)] animate-pulse'
      : 'bg-[var(--theme-accent-light)]'
  return (
    <span
      title={error || label}
      className={`inline-flex min-w-0 items-center gap-2 rounded-full bg-[var(--theme-surface-soft)] px-3 py-1.5 text-[12px] text-[var(--theme-ink-muted)] tabular-nums ${className}`}
    >
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${tone}`} aria-hidden="true" />
      <span className="truncate">{syncing ? 'Syncing…' : label}</span>
    </span>
  )
}

/* ------------------------------------------------------------------ */
/* App                                                                 */
/* ------------------------------------------------------------------ */

export default function App() {
  const reducedMotion = useReducedMotion()

  const [workspace, setWorkspace] = useState<LocalWorkspace>(() => loadWorkspace())
  const workspaceRef = useRef<LocalWorkspace>(workspace)
  workspaceRef.current = workspace
  const [section, setSection] = useState<SectionKey>('all')
  const [theme, setTheme] = useState<ThemeId>(() => {
    try {
      return (localStorage.getItem('gist_theme') as ThemeId) || 'default'
    } catch {
      return 'default'
    }
  })

  useEffect(() => {
    if (theme === 'default') {
      document.documentElement.removeAttribute('data-theme')
    } else {
      document.documentElement.setAttribute('data-theme', theme)
    }
    try {
      localStorage.setItem('gist_theme', theme)
    } catch {
      // Ignore storage quota errors
    }
  }, [theme])
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS)
  const [analogClockEnabled, setAnalogClockEnabled] = useState(() =>
    loadBoolPref('gist_analog_clock', true)
  )
  const [collapsePrefs, setCollapsePrefs] = useState<Record<string, boolean>>(() =>
    loadJsonPref<Record<string, boolean>>('gist_collapse_prefs', {})
  )
  const [expandedCaps, setExpandedCaps] = useState<Record<string, boolean>>({})

  const [syncing, setSyncing] = useState(false)
  const [toast, setToast] = useState<{ message: string; undoUpdate?: PulseUpdate } | null>(null)
  const [connectionsModal, setConnectionsModal] = useState<{
    open: boolean
    tab: 'telegram' | 'gemini' | 'groups'
  }>({ open: false, tab: 'telegram' })
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [mobileCalendarOpen, setMobileCalendarOpen] = useState(false)
  const [nowTick, setNowTick] = useState(() => new Date())

  useEffect(() => {
    const id = window.setInterval(() => setNowTick(new Date()), 30000)
    return () => window.clearInterval(id)
  }, [])

  const [focusedIndex, setFocusedIndex] = useState(-1)
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [dragOverId, setDragOverId] = useState<string | null>(null)
  const [editTrigger, setEditTrigger] = useState(0)
  const [animateInitial, setAnimateInitial] = useState(true)

  useEffect(() => {
    const id = window.setTimeout(() => setAnimateInitial(false), 450)
    return () => window.clearTimeout(id)
  }, [])

  const searchRef = useRef<HTMLInputElement | null>(null)
  const toastTimerRef = useRef<number | null>(null)
  const syncingRef = useRef(false)
  const backoffUntilRef = useRef(0)
  const consecutiveFailuresRef = useRef(0)
  const connectionsModalOpenRef = useRef(connectionsModal.open)
  connectionsModalOpenRef.current = connectionsModal.open

  const updateWorkspace = useCallback(
    (updater: (prev: LocalWorkspace) => LocalWorkspace): LocalWorkspace => {
      const next = saveWorkspace(updater(workspaceRef.current))
      workspaceRef.current = next
      setWorkspace(next)
      return next
    },
    []
  )

  const showToast = useCallback((message: string, undoUpdate?: PulseUpdate) => {
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current)
    }
    setToast({ message, undoUpdate })
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null)
    }, undoUpdate ? 6500 : 4000)
  }, [])

  const { items, counts, statusInfo } = useMemo(
    () => computeBootstrap(workspace, { section, filters }),
    [workspace, section, filters]
  )

  const timezone = workspace.timezone || 'Asia/Kolkata'

  const hasNarrowingFilter = Boolean(
    filters.q.trim() ||
      filters.kind !== 'all' ||
      filters.subjects.length > 0 ||
      filters.urgentOnly ||
      filters.hasAttachment ||
      filters.sender.trim() ||
      filters.selectedDate ||
      filters.groupId
  )

  const hasAnyActiveFilter = hasNarrowingFilter || filters.scope === 'all'

  const grouped = useMemo(
    () =>
      groupUpdatesByLifecycle(items, {
        focusedOnly: !hasNarrowingFilter && filters.scope === 'focused',
      }),
    [items, hasNarrowingFilter, filters.scope]
  )

  const flatVisibleItems = useMemo(() => {
    const out: PulseUpdate[] = []
    for (const g of grouped) {
      const isOpen =
        g.key === 'overdue'
          ? true
          : collapsePrefs[g.key] !== undefined
            ? Boolean(collapsePrefs[g.key])
            : g.key === 'past'
              ? false
              : g.key === 'undated'
                ? g.items.length <= 5
                : true
      if (!isOpen) continue
      const showAllInGroup = Boolean(expandedCaps[g.key]) || g.items.length <= GROUP_CAP
      const slice = showAllInGroup ? g.items : g.items.slice(0, GROUP_CAP)
      out.push(...slice)
    }
    return out
  }, [grouped, collapsePrefs, expandedCaps])

  const updateFilters = useCallback((patch: Partial<FilterState>) => {
    setFilters((prev) => ({ ...prev, ...patch }))
  }, [])

  const clearAllFilters = useCallback(() => {
    setFilters(DEFAULT_FILTERS)
  }, [])

  const runSync = useCallback(
    async (overrideWorkspace?: LocalWorkspace, opts?: { silent?: boolean }) => {
      if (syncingRef.current) return
      const silent = Boolean(opts?.silent)
      if (silent && Date.now() < backoffUntilRef.current) {
        return
      }
      if (!silent) {
        backoffUntilRef.current = 0
      }
      const targetWs = overrideWorkspace || workspaceRef.current

      if (
        !targetWs.telegram.apiId ||
        !targetWs.telegram.apiHash ||
        !targetWs.telegram.sessionString
      ) {
        if (!silent) {
          setConnectionsModal({ open: true, tab: 'telegram' })
          showToast('Connect Telegram first to sync group messages.')
        }
        return
      }
      if (!targetWs.geminiApiKey.trim()) {
        if (!silent) {
          setConnectionsModal({ open: true, tab: 'gemini' })
          showToast('Add your Gemini API key first.')
        }
        return
      }
      const enabledGroups = targetWs.groups.filter((g) => g.enabled)
      if (enabledGroups.length === 0) {
        if (!silent) {
          setConnectionsModal({ open: true, tab: 'groups' })
          showToast('Select at least one Telegram group to monitor.')
        }
        return
      }

      syncingRef.current = true
      setSyncing(true)
      try {
        let currentWs = targetWs
        let totalItems = 0
        let groupsSynced = enabledGroups.length

        for (let chunk = 0; chunk < MAX_BACKFILL_CHUNKS; chunk += 1) {
          const openItems = currentWs.updates
            .filter((u) => !u.dismissed_at && u.status !== 'done')
            .map((u) => ({
              id: u.id,
              group_id: u.group_id || null,
              kind: u.kind,
              subject: u.subject,
              due_date: u.due_date,
              due_time: u.due_time,
              title: u.title,
            }))

          const res = await fetch('/api/sync', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              api_id: currentWs.telegram.apiId,
              api_hash: currentWs.telegram.apiHash,
              session_string: currentWs.telegram.sessionString,
              gemini_api_key: currentWs.geminiApiKey.trim(),
              groups: currentWs.groups.map((g) => ({
                chat_id: g.chat_id,
                title: g.title,
                enabled: g.enabled,
                last_msg_id: g.last_msg_id || 0,
                backfill_done: Boolean(g.backfill_done),
                backfill_min_id: g.backfill_min_id || 0,
                last_batch_tail: g.last_batch_tail || [],
              })),
              open_items: openItems,
              timezone: currentWs.timezone || 'Asia/Kolkata',
              mode: silent ? 'auto' : 'manual',
            }),
          })

          const data = await res.json().catch(() => ({}))
          if (!res.ok) {
            const err = new Error(data.detail || data.message || `Telegram sync failed (${res.status})`)
            ;(err as Error & { status?: number }).status = res.status
            throw err
          }

          const syncRes = data as StatelessSyncResponse
          consecutiveFailuresRef.current = 0
          backoffUntilRef.current = 0
          currentWs = updateWorkspace((prev) => mergeSyncResponse(prev, syncRes))
          totalItems += syncRes.items.length
          groupsSynced = syncRes.groups_synced

          if (!syncRes.needs_more_backfill) {
            break
          }
          await new Promise((r) => window.setTimeout(r, CHUNK_PACING_MS))
        }

        if (!silent) {
          showToast(`Synced ${totalItems} item(s) across ${groupsSynced} group(s).`)
        } else if (totalItems > 0) {
          showToast(`Synced ${totalItems} new item(s) across ${groupsSynced} group(s).`)
        }
      } catch (err) {
        const status = (err as Error & { status?: number }).status
        const msg = err instanceof Error ? err.message : 'Sync failed'
        const isRateLimit = status === 429 || msg.toLowerCase().includes('rate limit')
        consecutiveFailuresRef.current += 1
        const backoffMs = isRateLimit
          ? 15 * 60 * 1000
          : Math.min(30, 2 ** Math.min(4, consecutiveFailuresRef.current)) * 60 * 1000
        backoffUntilRef.current = Date.now() + backoffMs

        updateWorkspace((prev) => ({
          ...prev,
          lastError: msg,
          lastSyncStatus: isRateLimit ? 'Rate limit pause' : 'Sync failed',
        }))
        if (!silent || isRateLimit) {
          showToast(msg)
        }
      } finally {
        syncingRef.current = false
        setSyncing(false)
      }
    },
    [updateWorkspace, showToast]
  )

  const handleSyncNow = useCallback(
    (overrideWorkspace?: LocalWorkspace) => runSync(overrideWorkspace, { silent: false }),
    [runSync]
  )

  // Auto-sync once when opening the site (after cached items render), plus resume any incomplete 6-month backfill
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const ws = workspaceRef.current
      if (!isWorkspaceSyncReady(ws) || syncingRef.current || Date.now() < backoffUntilRef.current) return
      const hasPendingBackfill = ws.groups.some((g) => g.enabled && !g.backfill_done)
      const lastMs = ws.lastSyncedAt ? new Date(ws.lastSyncedAt).getTime() : 0
      if (hasPendingBackfill || !lastMs || Date.now() - lastMs >= OPEN_SYNC_COOLDOWN_MS) {
        void runSync(undefined, { silent: true })
      }
    }, 250)
    return () => window.clearTimeout(timer)
  }, [runSync])

  // Automated 2-minute Telegram check while tab is pinned/open, plus debounced catch-up on wake / tab focus
  useEffect(() => {
    let wakeTimerId: number | null = null

    const checkAndSync = () => {
      const ws = workspaceRef.current
      if (
        !isWorkspaceSyncReady(ws) ||
        syncingRef.current ||
        connectionsModalOpenRef.current ||
        Date.now() < backoffUntilRef.current ||
        (typeof navigator !== 'undefined' && navigator.onLine === false)
      ) {
        return
      }
      const hasPendingBackfill = ws.groups.some((g) => g.enabled && !g.backfill_done)
      const lastMs = ws.lastSyncedAt ? new Date(ws.lastSyncedAt).getTime() : 0
      if (hasPendingBackfill || !lastMs || Date.now() - lastMs >= AUTO_SYNC_INTERVAL_MS) {
        void runSync(undefined, { silent: true })
      }
    }

    const scheduleWakeSync = () => {
      if (wakeTimerId !== null) {
        window.clearTimeout(wakeTimerId)
      }
      wakeTimerId = window.setTimeout(() => {
        wakeTimerId = null
        checkAndSync()
      }, WAKE_SETTLE_DELAY_MS)
    }

    const onVisibility = () => {
      if (document.visibilityState === 'visible') {
        scheduleWakeSync()
      }
    }

    const intervalId = window.setInterval(checkAndSync, 60_000)
    window.addEventListener('focus', scheduleWakeSync)
    window.addEventListener('online', scheduleWakeSync)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      if (wakeTimerId !== null) {
        window.clearTimeout(wakeTimerId)
      }
      window.clearInterval(intervalId)
      window.removeEventListener('focus', scheduleWakeSync)
      window.removeEventListener('online', scheduleWakeSync)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [runSync])

  const handleStatusChange = useCallback(
    (id: string, nextStatus: UpdateStatus) => {
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          u.id === id ? { ...u, status: nextStatus, edited_by_user: true } : u
        ),
      }))
    },
    [updateWorkspace]
  )

  const handleAcknowledge = useCallback(
    (id: string) => {
      const nowIso = new Date().toISOString()
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          u.id === id ? { ...u, acknowledged_at: nowIso } : u
        ),
      }))
    },
    [updateWorkspace]
  )

  const handleKeepPinned = useCallback(
    (id: string) => {
      const nowIso = new Date().toISOString()
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          u.id === id
            ? { ...u, status: 'pinned', acknowledged_at: nowIso, edited_by_user: true }
            : u
        ),
      }))
      showToast('Kept pinned to your board.')
    },
    [updateWorkspace, showToast]
  )

  const handleDismiss = useCallback(
    (item: PulseUpdate) => {
      const nowIso = new Date().toISOString()
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          u.id === item.id ? { ...u, dismissed_at: nowIso } : u
        ),
      }))
      showToast(`Dismissed "${item.title}"`, item)
    },
    [updateWorkspace, showToast]
  )

  const handleUndoDismiss = useCallback(
    (item: PulseUpdate) => {
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          u.id === item.id ? { ...u, dismissed_at: null } : u
        ),
      }))
      setToast(null)
    },
    [updateWorkspace]
  )

  const handleEditSave = useCallback(
    async (id: string, fields: EditFieldsPayload) => {
      const nowIso = new Date().toISOString()
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) => {
          if (u.id !== id) return u
          const changed =
            u.title !== fields.title ||
            u.due_date !== fields.due_date ||
            u.due_time !== fields.due_time
          const history = changed
            ? [
                ...u.history,
                {
                  changed_at: nowIso,
                  note: 'Edited manually',
                  old_title: u.title,
                  old_due_date: u.due_date,
                  old_due_time: u.due_time,
                  new_due_date: fields.due_date,
                  new_due_time: fields.due_time,
                },
              ]
            : u.history
          return {
            ...u,
            title: fields.title,
            due_date: fields.due_date,
            due_time: fields.due_time,
            event_date: fields.due_date,
            section: fields.section,
            kind: fields.kind,
            subject: fields.subject,
            edited_by_user: true,
            history,
          }
        }),
      }))
      showToast('Saved changes')
    },
    [updateWorkspace, showToast]
  )

  const handleAcceptSuggestion = useCallback(
    (id: string) => {
      const nowIso = new Date().toISOString()
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) => {
          if (u.id !== id || !u.suggested_change) return u
          const s = u.suggested_change
          return {
            ...u,
            title: s.title,
            summary: s.summary,
            due_date: s.due_date,
            due_time: s.due_time,
            event_date: s.due_date,
            urgency: s.urgency,
            history: [
              ...u.history,
              {
                changed_at: nowIso,
                note: s.note || 'Accepted updated message change',
                old_due_date: u.due_date,
                old_due_time: u.due_time,
                new_due_date: s.due_date,
                new_due_time: s.due_time,
                source_msg_id: s.source_msg_id,
              },
            ],
            suggested_change: null,
            edited_by_user: true,
          }
        }),
      }))
      showToast('Applied suggested update.')
    },
    [updateWorkspace, showToast]
  )

  const handleIgnoreSuggestion = useCallback(
    (id: string) => {
      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          u.id === id ? { ...u, suggested_change: null } : u
        ),
      }))
    },
    [updateWorkspace]
  )

  const handleReorderBucket = useCallback(
    (bucketItems: PulseUpdate[], draggedId: string, targetId: string) => {
      if (draggedId === targetId) return
      const fromIdx = bucketItems.findIndex((x) => x.id === draggedId)
      const toIdx = bucketItems.findIndex((x) => x.id === targetId)
      if (fromIdx === -1 || toIdx === -1) return

      const reordered = [...bucketItems]
      const [moved] = reordered.splice(fromIdx, 1)
      reordered.splice(toIdx, 0, moved)

      const orderMap = new Map<string, number>()
      reordered.forEach((item, idx) => orderMap.set(item.id, (idx + 1) * 10))

      updateWorkspace((prev) => ({
        ...prev,
        updates: prev.updates.map((u) =>
          orderMap.has(u.id) ? { ...u, manual_order: orderMap.get(u.id)! } : u
        ),
      }))
    },
    [updateWorkspace]
  )

  const handleDismissOldOverdue = useCallback(() => {
    const now = new Date()
    const todayIso = formatIsoInTz(now, timezone)
    const nowIso = now.toISOString()
    let count = 0
    updateWorkspace((prev) => ({
      ...prev,
      updates: prev.updates.map((u) => {
        if (!u.dismissed_at && u.kind === 'deadline' && u.status !== 'done' && u.due_date) {
          if (daysBetweenIso(todayIso, u.due_date) >= 14) {
            count += 1
            return { ...u, dismissed_at: nowIso }
          }
        }
        return u
      }),
    }))
    if (count > 0) {
      showToast(`Dismissed ${count} old overdue item(s).`)
    }
  }, [timezone, updateWorkspace, showToast])

  const handleClearPast = useCallback(() => {
    const nowIso = new Date().toISOString()
    const pastIds = new Set(items.filter((u) => u.lifecycle === 'past').map((u) => u.id))
    if (pastIds.size === 0) return
    updateWorkspace((prev) => ({
      ...prev,
      updates: prev.updates.map((u) =>
        pastIds.has(u.id) ? { ...u, dismissed_at: nowIso } : u
      ),
    }))
    showToast(`Cleared ${pastIds.size} past item(s).`)
  }, [items, updateWorkspace, showToast])

  const handleMarkNewSeen = useCallback(() => {
    updateWorkspace((prev) => ({
      ...prev,
      lastVisitAt: new Date().toISOString(),
    }))
  }, [updateWorkspace])

  function toggleGroupOpen(key: string, currentOpen: boolean) {
    setCollapsePrefs((prev) => {
      const next = { ...prev, [key]: !currentOpen }
      try {
        localStorage.setItem('gist_collapse_prefs', JSON.stringify(next))
      } catch {
        // Ignore storage quota errors
      }
      return next
    })
  }

  function handleToggleAnalogClock() {
    setAnalogClockEnabled((prev) => {
      const next = !prev
      try {
        localStorage.setItem('gist_analog_clock', next ? '1' : '0')
      } catch {
        // Ignore storage quota errors
      }
      return next
    })
  }

  // Global keyboard navigation & shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      const inInput =
        target?.tagName === 'INPUT' ||
        target?.tagName === 'TEXTAREA' ||
        target?.tagName === 'SELECT' ||
        target?.isContentEditable

      if (inInput || connectionsModal.open || settingsOpen) return

      if (e.key === '/') {
        e.preventDefault()
        searchRef.current?.focus()
      } else if (e.key.toLowerCase() === 's') {
        e.preventDefault()
        void handleSyncNow()
      } else if (e.key === 'ArrowDown' || e.key.toLowerCase() === 'j') {
        if (flatVisibleItems.length === 0) return
        e.preventDefault()
        setFocusedIndex((prev) => Math.min(prev + 1, flatVisibleItems.length - 1))
      } else if (e.key === 'ArrowUp' || e.key.toLowerCase() === 'k') {
        if (flatVisibleItems.length === 0) return
        e.preventDefault()
        setFocusedIndex((prev) => Math.max(prev - 1, 0))
      } else if (e.key.toLowerCase() === 'e' && focusedIndex >= 0) {
        e.preventDefault()
        setEditTrigger((t) => t + 1)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [
    connectionsModal.open,
    settingsOpen,
    flatVisibleItems.length,
    focusedIndex,
    handleSyncNow,
  ])

  const showGroupBadges = (statusInfo?.monitored_groups_count || 0) > 1
  const setupIncomplete =
    !statusInfo.telegram_configured ||
    !statusInfo.gemini_configured ||
    statusInfo.monitored_groups_count === 0
  const syncAgeLabel = statusInfo.last_synced_at
    ? `Synced ${formatRelativeAge(statusInfo.last_synced_at, nowTick)}`
    : statusInfo.last_sync_status || 'Not synced yet'

  const setupSteps = [
    { key: 'telegram' as const, label: 'Telegram', done: statusInfo.telegram_configured, icon: MessageSquare },
    { key: 'gemini' as const, label: 'Gemini key', done: statusInfo.gemini_configured, icon: Key },
    {
      key: 'groups' as const,
      label: statusInfo.monitored_groups_count > 0 ? `${statusInfo.monitored_groups_count} group(s)` : 'Groups',
      done: statusInfo.monitored_groups_count > 0,
      icon: Users,
    },
  ]
  const setupDone = setupSteps.filter((s) => s.done).length
  const nextSetupStep = setupSteps.find((s) => !s.done)

  const iconBtn =
    'inline-flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-xl ui-btn-tonal'

  return (
    <div className="min-h-dvh w-full app-viewport glass-shell">
      <div className="w-full min-h-dvh app-shell-grid">
        {/* Left sidebar: clock + calendar */}
        <aside className="flex flex-col gap-3.5 app-sidebar-scroll">
          <div className="flex flex-col gap-3.5 tablet-widgets-grid">
            {analogClockEnabled ? (
              <AnalogClockCard
                timezone={timezone}
                overdueCount={counts.overdue}
                dueTodayCount={counts.due_today}
                urgentCount={counts.urgent}
                onFilterOverdue={() => {
                  updateFilters({ selectedDate: null, urgentOnly: false, scope: 'focused' })
                }}
                onFilterToday={() => {
                  updateFilters({ selectedDate: formatIsoInTz(new Date(), timezone) })
                }}
                onFilterUrgent={() => {
                  updateFilters({ urgentOnly: !filters.urgentOnly })
                }}
              />
            ) : (
              <TodaySummaryCard
                timezone={timezone}
                overdueCount={counts.overdue}
                dueTodayCount={counts.due_today}
                urgentCount={counts.urgent}
                onFilterOverdue={() => {
                  updateFilters({ selectedDate: null, urgentOnly: false, scope: 'focused' })
                }}
                onFilterToday={() => {
                  updateFilters({ selectedDate: formatIsoInTz(new Date(), timezone) })
                }}
                onFilterUrgent={() => {
                  updateFilters({ urgentOnly: !filters.urgentOnly })
                }}
              />
            )}

            {/* Mobile calendar toggle (< 640px) */}
            <div className="flex sm:hidden items-center justify-between gap-2">
              <SyncPill syncing={syncing} label={syncAgeLabel} error={statusInfo.last_error} />
              <button
                type="button"
                data-active={mobileCalendarOpen || Boolean(filters.selectedDate)}
                onClick={() => setMobileCalendarOpen((v) => !v)}
                aria-expanded={mobileCalendarOpen}
                className="inline-flex min-h-[34px] items-center gap-1.5 rounded-xl px-3 py-1.5 text-[12px] font-medium ui-btn-tonal"
              >
                <CalendarDays className="h-3.5 w-3.5" />
                <span>{mobileCalendarOpen ? 'Hide calendar' : 'Calendar'}</span>
              </button>
            </div>

            <div className={mobileCalendarOpen ? 'block' : 'hidden sm:block'}>
              <MiniCalendarCard
                timezone={timezone}
                selectedDate={filters.selectedDate}
                dateMeta={counts.date_meta}
                undatedCount={counts.undated}
                onSelectDate={(iso) => updateFilters({ selectedDate: iso, scope: 'all' })}
              />
            </div>
          </div>
        </aside>

        {/* Main pane */}
        <main className="flex min-w-0 flex-1 flex-col rounded-[22px] glass-panel p-3.5 sm:p-5 app-main-pane">
          <div className="flex w-full flex-1 flex-col min-h-0">
            {/* Top bar: tabs left, status + actions right */}
            <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
              <LayoutGroup id="section-tabs">
                <nav
                  className="mobile-tabs-scroll ui-rail inline-flex max-w-full items-center gap-1 self-start rounded-2xl p-1"
                  aria-label="Sections"
                >
                  {SECTION_TABS.map((t) => {
                    const Icon = t.icon
                    const active = section === t.key
                    const countVal = counts[t.key] ?? 0
                    return (
                      <button
                        key={t.key}
                        type="button"
                        onClick={() => setSection(t.key)}
                        aria-current={active ? 'page' : undefined}
                        className={`relative shrink-0 inline-flex min-h-[34px] items-center gap-1.5 rounded-xl px-3 py-1 text-[13px] font-semibold transition-colors duration-150 cursor-pointer ${
                          active
                            ? 'text-[var(--theme-accent-ink)]'
                            : 'text-[var(--theme-ink-body)] hover:text-[var(--theme-ink)]'
                        }`}
                      >
                        {active && (
                          <motion.span
                            layoutId="active-section-pill"
                            transition={{ duration: reducedMotion ? 0 : 0.22, ease: EASE }}
                            className="absolute inset-0 rounded-xl bg-[var(--theme-accent)] shadow-xs"
                            aria-hidden="true"
                          />
                        )}
                        <Icon className="relative z-10 h-3.5 w-3.5" aria-hidden="true" />
                        <span className="relative z-10">{t.label}</span>
                        <span
                          className={`relative z-10 rounded-md px-1.5 py-0.5 font-mono text-[11px] tabular-nums ${
                            active
                              ? 'bg-[var(--theme-accent-ink)]/20 text-[var(--theme-accent-ink)]'
                              : 'bg-[var(--theme-surface-tint)] text-[var(--theme-ink-body)]'
                          }`}
                        >
                          <CountUp value={countVal} />
                        </span>
                      </button>
                    )
                  })}
                </nav>
              </LayoutGroup>

              <div className="flex items-center gap-2 lg:justify-end">
                {counts.new_since_last_visit > 0 && (
                  <button
                    type="button"
                    onClick={handleMarkNewSeen}
                    className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl bg-[var(--theme-badge-bg)] px-3 text-[12px] font-semibold text-[var(--theme-accent-mid)] transition-colors hover:bg-[var(--theme-chip-active-bg)] cursor-pointer tabular-nums"
                  >
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    {counts.new_since_last_visit} new
                  </button>
                )}

                <SyncPill
                  syncing={syncing}
                  label={syncAgeLabel}
                  error={statusInfo.last_error}
                  className="hidden sm:inline-flex"
                />

                <div className="ml-auto flex items-center gap-1.5 lg:ml-0">
                  <button
                    type="button"
                    onClick={() => setConnectionsModal({ open: true, tab: 'telegram' })}
                    title="Connections & Sources"
                    aria-label="Open connections"
                    className={iconBtn}
                  >
                    <Link2 className="h-4 w-4" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    onClick={() => setSettingsOpen(true)}
                    title="Settings"
                    aria-label="Open settings"
                    className={iconBtn}
                  >
                    <Settings className="h-4 w-4" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleSyncNow()}
                    disabled={syncing}
                    title="Sync (S)"
                    className="inline-flex min-h-[38px] items-center gap-2 rounded-xl px-4 py-1.5 text-[12.5px] ui-btn-primary shadow-xs"
                  >
                    {syncing ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" aria-hidden="true" />
                    ) : (
                      <RefreshCw className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    )}
                    <span>{syncing ? 'Syncing' : 'Sync'}</span>
                  </button>
                </div>
              </div>
            </div>

            {/* Search + filters */}
            <div className="mt-3">
              <FilterBar
                filters={filters}
                availableSubjects={counts.subjects}
                availableSenders={counts.senders}
                availableGroups={statusInfo.monitored_groups}
                searchRef={searchRef}
                onChange={updateFilters}
                onClearAll={clearAllFilters}
              />
            </div>

            {/* Setup progress (non-blocking) */}
            {setupIncomplete && (
              <section
                aria-label="Finish setup"
                className="mt-3 rounded-2xl border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] p-3.5"
              >
                <div className="flex items-center justify-between gap-3">
                  <p className="text-[13px] font-semibold text-[var(--theme-ink)]">Finish setup</p>
                  <p className="text-[12px] tabular-nums text-[var(--theme-ink-muted)]">
                    {setupDone} of {setupSteps.length}
                  </p>
                </div>
                <div className="mt-2.5 flex gap-1.5" aria-hidden="true">
                  {setupSteps.map((s) => (
                    <span
                      key={s.key}
                      className={`h-1 flex-1 rounded-full transition-colors ${
                        s.done ? 'bg-[var(--theme-accent)]' : 'bg-[var(--theme-border-subtle)]'
                      }`}
                    />
                  ))}
                </div>
                <div className="mt-3 grid gap-2 sm:grid-cols-3">
                  {setupSteps.map((s) => {
                    const Icon = s.icon
                    const isNext = nextSetupStep?.key === s.key
                    return (
                      <button
                        key={s.key}
                        type="button"
                        onClick={() => setConnectionsModal({ open: true, tab: s.key })}
                        className={`group flex min-h-[44px] items-center gap-2.5 rounded-xl border px-3 py-2 text-left transition cursor-pointer ${
                          s.done
                            ? 'border-transparent bg-[var(--theme-badge-bg)] text-[var(--theme-accent-mid)]'
                            : isNext
                              ? 'border-[var(--theme-accent)] bg-[var(--theme-surface-elevated)] text-[var(--theme-ink)] shadow-xs'
                              : 'border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-body)] hover:border-[var(--theme-border-strong)]'
                        }`}
                      >
                        <span
                          className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${
                            s.done
                              ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
                              : 'bg-[var(--theme-surface-tint)] text-[var(--theme-ink-body)]'
                          }`}
                        >
                          {s.done ? (
                            <Check className="h-3.5 w-3.5" strokeWidth={3} aria-hidden="true" />
                          ) : (
                            <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                        </span>
                        <span className="min-w-0 flex-1 truncate text-[12.5px] font-semibold">{s.label}</span>
                        {!s.done && (
                          <ArrowRight
                            className="h-3.5 w-3.5 shrink-0 text-[var(--theme-ink-subtle)] transition-transform group-hover:translate-x-0.5"
                            aria-hidden="true"
                          />
                        )}
                      </button>
                    )
                  })}
                </div>
              </section>
            )}

            {/* Toast */}
            <AnimatePresence>
              {toast && (
                <motion.div
                  role="status"
                  initial={reducedMotion ? { opacity: 1 } : { opacity: 0, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={reducedMotion ? { opacity: 0 } : { opacity: 0, y: 12 }}
                  transition={{ duration: reducedMotion ? 0 : 0.2, ease: EASE }}
                  className="fixed left-3 right-3 sm:left-auto sm:right-5 bottom-[max(1rem,env(safe-area-inset-bottom))] z-40"
                >
                  <div className="flex items-center justify-between gap-3 rounded-2xl bg-[var(--theme-accent)] py-2.5 pl-4 pr-2.5 text-[12.5px] font-medium text-[var(--theme-accent-ink)] shadow-xl sm:max-w-sm">
                    <span className="min-w-0 truncate">{toast.message}</span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {toast.undoUpdate && (
                        <button
                          type="button"
                          onClick={() => handleUndoDismiss(toast.undoUpdate!)}
                          className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-elevated)] px-2.5 py-1 text-[12px] font-semibold text-[var(--theme-ink)] hover:bg-[var(--theme-chip-active-bg)] cursor-pointer"
                        >
                          <RotateCcw className="h-3 w-3" />
                          Undo
                        </button>
                      )}
                      <button
                        type="button"
                        aria-label="Close notification"
                        onClick={() => setToast(null)}
                        className="rounded-lg p-1.5 text-[var(--theme-accent-ink)]/80 transition hover:text-[var(--theme-accent-ink)] cursor-pointer"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            {/* Feed */}
            <motion.div layoutScroll className="mt-4 flex-1 app-feed-scroll">
              {grouped.length === 0 ? (
                <div className="rounded-2xl glass-card px-6 py-12 text-center sm:py-16">
                  <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--theme-surface-tint)] text-[var(--theme-accent-mid)]">
                    <CheckCircle2 className="h-6 w-6" aria-hidden="true" />
                  </div>
                  <p className="mt-4 text-[16px] font-semibold tracking-tight text-[var(--theme-ink)]">
                    {hasAnyActiveFilter
                      ? 'No updates match'
                      : filters.scope === 'focused'
                        ? 'All caught up'
                        : 'No updates yet'}
                  </p>
                  <p className="mt-1 text-[12.5px] text-[var(--theme-ink-muted)]">
                    {hasAnyActiveFilter
                      ? 'Clear a filter to see more.'
                      : filters.scope === 'focused'
                        ? 'Nothing due in the next 7 days.'
                        : 'Sync a group to get started.'}
                  </p>
                  <div className="mt-5 flex flex-wrap justify-center gap-2">
                    {hasAnyActiveFilter && (
                      <button
                        type="button"
                        onClick={clearAllFilters}
                        className="min-h-[38px] rounded-xl px-4 py-1.5 text-[12.5px] font-medium ui-btn-tonal"
                      >
                        Clear filters
                      </button>
                    )}
                    {!hasAnyActiveFilter && setupIncomplete && nextSetupStep && (
                      <button
                        type="button"
                        onClick={() => setConnectionsModal({ open: true, tab: nextSetupStep.key })}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl px-4 py-1.5 text-[12.5px] ui-btn-primary"
                      >
                        Set up {nextSetupStep.key === 'gemini' ? 'Gemini' : nextSetupStep.key}
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                    {filters.scope === 'focused' && counts.undated > 0 && (
                      <button
                        type="button"
                        onClick={() => updateFilters({ scope: 'all' })}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl px-4 py-1.5 text-[12.5px] font-medium ui-btn-tonal"
                      >
                        <span>{counts.undated} undated</span>
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <LayoutGroup key={section} id={`feed-layout-${section}`}>
                  <div className="space-y-5">
                    {grouped.map((group) => {
                      const isOpen =
                        group.key === 'overdue'
                          ? true
                          : collapsePrefs[group.key] !== undefined
                            ? Boolean(collapsePrefs[group.key])
                            : group.key === 'past'
                              ? false
                              : group.key === 'undated'
                                ? group.items.length <= 5
                                : true

                      const showAllInGroup =
                        Boolean(expandedCaps[group.key]) || group.items.length <= GROUP_CAP
                      const visibleSlice = showAllInGroup
                        ? group.items
                        : group.items.slice(0, GROUP_CAP)
                      const remainingCount = group.items.length - visibleSlice.length
                      const canReorder = group.key !== 'past'
                      const isPastSection = group.key === 'past'

                      return (
                        <motion.section
                          key={group.key}
                          layout={reducedMotion ? false : 'position'}
                          transition={{ layout: { duration: reducedMotion ? 0 : 0.24, ease: EASE } }}
                          aria-label={group.label}
                          className={
                            group.isAmber
                              ? 'rounded-2xl bg-[var(--theme-warning-bg)]/50 p-2.5 sm:p-3'
                              : isPastSection
                                ? 'opacity-80'
                                : ''
                          }
                        >
                          <div
                            className={`sticky-section-header ${
                              group.isAmber ? 'sticky-section-header-amber' : ''
                            } mb-2.5 flex items-center gap-2.5`}
                          >
                            <button
                              type="button"
                              aria-expanded={isOpen}
                              onClick={() => toggleGroupOpen(group.key, isOpen)}
                              className={`flex items-center gap-2 rounded-lg px-1 py-0.5 text-[15px] font-semibold tracking-tight cursor-pointer sm:text-[15.5px] ${
                                group.isAmber
                                  ? 'text-[var(--theme-warning-ink)]'
                                  : isPastSection
                                    ? 'text-[var(--theme-ink-muted)]'
                                    : 'text-[var(--theme-ink-strong)]'
                              }`}
                            >
                              {group.key !== 'overdue' && (
                                <ChevronDown
                                  className={`h-4 w-4 transition-transform duration-200 ${
                                    isOpen ? '' : '-rotate-90'
                                  }`}
                                  aria-hidden="true"
                                />
                              )}
                              {group.isAmber && <AlertTriangle className="h-4 w-4" aria-hidden="true" />}
                              <span>{group.label}</span>
                              <span
                                className={`rounded-full px-2 py-0.5 font-mono text-[11.5px] tabular-nums ${
                                  group.isAmber
                                    ? 'bg-[var(--theme-warning-bg)] text-[var(--theme-warning-ink)]'
                                    : 'bg-[var(--theme-surface-soft)] text-[var(--theme-ink-body)]'
                                }`}
                              >
                                {group.items.length}
                              </span>
                            </button>

                            <span
                              className={`h-px flex-1 ${
                                group.isAmber
                                  ? 'bg-[var(--theme-warning-border)]/40'
                                  : 'bg-[var(--theme-border-subtle)]'
                              }`}
                              aria-hidden="true"
                            />

                            {group.key === 'overdue' && counts.old_overdue_count > 0 && (
                              <button
                                type="button"
                                onClick={handleDismissOldOverdue}
                                title="Dismiss overdue deadlines older than 14 days"
                                className="inline-flex min-h-[32px] shrink-0 items-center gap-1.5 rounded-lg bg-[var(--theme-surface-elevated)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-muted)] transition-colors hover:bg-[var(--theme-danger-bg)] hover:text-[var(--theme-danger-ink)] cursor-pointer"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                                Dismiss 14d+
                              </button>
                            )}

                            {group.key === 'past' && isOpen && (
                              <button
                                type="button"
                                onClick={handleClearPast}
                                className="inline-flex min-h-[32px] shrink-0 items-center gap-1.5 rounded-lg bg-[var(--theme-surface-soft)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-muted)] transition-colors hover:bg-[var(--theme-danger-bg)] hover:text-[var(--theme-danger-ink)] cursor-pointer"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                                Clear past
                              </button>
                            )}
                          </div>

                          <AnimatePresence initial={false}>
                            {isOpen && (
                              <motion.div
                                initial={reducedMotion ? { opacity: 1 } : { height: 0, opacity: 0 }}
                                animate={{ height: 'auto', opacity: 1 }}
                                exit={reducedMotion ? { opacity: 0 } : { height: 0, opacity: 0 }}
                                transition={{ duration: reducedMotion ? 0 : 0.22, ease: EASE }}
                                style={{ overflow: 'hidden' }}
                              >
                                <div className="space-y-2.5 pb-0.5">
                                  <AnimatePresence initial={false}>
                                  {visibleSlice.map((item, idx) => (
                                    <AnimatedRow
                                      key={item.id}
                                      rowId={item.id}
                                      index={idx}
                                      animateOnMount={animateInitial}
                                      isElevated={draggingId === item.id || item.status === 'pinned'}
                                    >
                                      <UpdateRow
                                        item={item}
                                        timezone={timezone}
                                        availableSubjects={counts.subjects}
                                        showGroupBadge={showGroupBadges}
                                        isFocused={
                                          focusedIndex >= 0 &&
                                          flatVisibleItems[focusedIndex]?.id === item.id
                                        }
                                        isDragging={draggingId === item.id}
                                        isDropTarget={
                                          draggingId !== null &&
                                          draggingId !== item.id &&
                                          dragOverId === item.id
                                        }
                                        draggableEnabled={canReorder}
                                        forceEditTrigger={editTrigger}
                                        onStatusChange={handleStatusChange}
                                        onAcknowledge={handleAcknowledge}
                                        onKeepPinned={handleKeepPinned}
                                        onDismiss={handleDismiss}
                                        onEditSave={handleEditSave}
                                        onAcceptSuggestion={handleAcceptSuggestion}
                                        onIgnoreSuggestion={handleIgnoreSuggestion}
                                        onDragStartItem={(id) => {
                                          setDraggingId(id)
                                          setDragOverId(null)
                                        }}
                                        onDragEnterItem={(id) => setDragOverId(id)}
                                        onDragEndItem={() => {
                                          setDraggingId(null)
                                          setDragOverId(null)
                                        }}
                                        onDropOnItem={(targetId) => {
                                          if (draggingId !== null) {
                                            handleReorderBucket(group.items, draggingId, targetId)
                                          }
                                          setDraggingId(null)
                                          setDragOverId(null)
                                        }}
                                        onMoveStep={(id, dir) => {
                                          const curIdx = group.items.findIndex((x) => x.id === id)
                                          const swapIdx = dir === 'up' ? curIdx - 1 : curIdx + 1
                                          if (
                                            curIdx !== -1 &&
                                            swapIdx >= 0 &&
                                            swapIdx < group.items.length
                                          ) {
                                            handleReorderBucket(
                                              group.items,
                                              id,
                                              group.items[swapIdx].id
                                            )
                                          }
                                        }}
                                      />
                                    </AnimatedRow>
                                  ))}
                                  </AnimatePresence>

                                  {remainingCount > 0 && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setExpandedCaps((c) => ({ ...c, [group.key]: true }))
                                      }
                                      className="inline-flex w-full min-h-[40px] items-center justify-center gap-1.5 rounded-xl text-[12.5px] font-medium ui-btn-tonal"
                                    >
                                      Show {remainingCount} more
                                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                                    </button>
                                  )}
                                </div>
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </motion.section>
                      )
                    })}

                    {/* Quiet footer */}
                    <motion.div layout={reducedMotion ? false : 'position'} className="pb-4 pt-2">
                      <div className="flex items-center justify-center gap-2 text-[12px] text-[var(--theme-ink-muted)] tabular-nums">
                        <CheckCircle2
                          className="h-3.5 w-3.5 shrink-0 text-[var(--theme-accent-mid)]"
                          aria-hidden="true"
                        />
                        <span>{syncAgeLabel}</span>
                      </div>
                    </motion.div>
                  </div>
                </LayoutGroup>
              )}
            </motion.div>
          </div>
        </main>
      </div>

      <ConnectionsModal
        open={connectionsModal.open}
        initialTab={connectionsModal.tab}
        workspace={workspace}
        statusInfo={statusInfo}
        onClose={() => setConnectionsModal((prev) => ({ ...prev, open: false }))}
        onUpdateWorkspace={updateWorkspace}
        onSyncNow={handleSyncNow}
      />

      <SettingsDrawer
        open={settingsOpen}
        workspace={workspace}
        theme={theme}
        onChangeTheme={setTheme}
        analogClockEnabled={analogClockEnabled}
        onToggleAnalogClock={handleToggleAnalogClock}
        onChangeTimezone={(tz) => updateWorkspace((prev) => ({ ...prev, timezone: tz }))}
        onImportBackup={(rawJson) => {
          const imported = importWorkspaceBackup(workspaceRef.current, rawJson)
          const saved = saveWorkspace(imported.workspace)
          workspaceRef.current = saved
          setWorkspace(saved)
          showToast(`Imported ${imported.itemCount} item(s) across ${imported.groupCount} group(s).`)
        }}
        onClearWorkspace={() => {
          const fresh = saveWorkspace(createEmptyWorkspace())
          setWorkspace(fresh)
          showToast('Cleared local browser workspace.')
        }}
        onOpenConnections={(tab) => setConnectionsModal({ open: true, tab })}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  )
}