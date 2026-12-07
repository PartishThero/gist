import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  CalendarDays,
  ChevronDown,
  Layers,
  Link2,
  Maximize2,
  Minimize2,
  PackageSearch,
  RefreshCw,
  RotateCcw,
  Search,
  Settings,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnalogClockCard } from './components/AnalogClockCard'
import { AnimatedRow, CountUp } from './components/AnimatedPrimitives'
import { CommandPalette } from './components/CommandPalette'
import { ConnectionsModal } from './components/ConnectionsModal'
import { FilterBar, type FilterState } from './components/FilterBar'
import { MiniCalendarCard } from './components/MiniCalendarCard'
import { QuickAddInput } from './components/QuickAddInput'
import { SettingsDrawer } from './components/SettingsDrawer'
import { TodaySummaryCard } from './components/TodaySummaryCard'
import { type EditFieldsPayload, UpdateRow } from './components/UpdateRow'
import {
  type LocalWorkspace,
  type StatelessSyncResponse,
  computeBootstrap,
  createEmptyWorkspace,
  createPersonalTodoItem,
  loadWorkspace,
  mergeSyncResponse,
  saveWorkspace,
} from './lib/localStore'
import type { PulseUpdate, SectionKey, UpdateStatus } from './types'
import { groupUpdatesByLifecycle } from './utils/grouping'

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

export default function App() {
  const reducedMotion = useReducedMotion()

  const [workspace, setWorkspace] = useState<LocalWorkspace>(() => loadWorkspace())
  const workspaceRef = useRef<LocalWorkspace>(workspace)
  workspaceRef.current = workspace
  const [section, setSection] = useState<SectionKey>('all')
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS)
  const [focusMode, setFocusMode] = useState(false)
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
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [mobileCalendarOpen, setMobileCalendarOpen] = useState(false)

  const [focusedIndex, setFocusedIndex] = useState(-1)
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [editTrigger, setEditTrigger] = useState(0)
  const [animateInitial] = useState(true)

  const searchRef = useRef<HTMLInputElement | null>(null)
  const toastTimerRef = useRef<number | null>(null)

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

  const visibleItems = useMemo(() => {
    if (!focusMode) return items
    return items.filter((item) => item.lifecycle === 'overdue' || item.lifecycle === 'today')
  }, [items, focusMode])

  const grouped = useMemo(
    () =>
      groupUpdatesByLifecycle(visibleItems, {
        focusedOnly: !focusMode && !hasNarrowingFilter && filters.scope === 'focused',
      }),
    [visibleItems, focusMode, hasNarrowingFilter, filters.scope]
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
    setFocusMode(false)
  }, [])

  const handleSyncNow = useCallback(
    async (overrideWorkspace?: LocalWorkspace) => {
      const targetWs = overrideWorkspace || workspace
      if (
        !targetWs.telegram.apiId ||
        !targetWs.telegram.apiHash ||
        !targetWs.telegram.sessionString
      ) {
        setConnectionsModal({ open: true, tab: 'telegram' })
        showToast('Connect Telegram first to sync group messages.')
        return
      }
      if (!targetWs.geminiApiKey.trim()) {
        setConnectionsModal({ open: true, tab: 'gemini' })
        showToast('Add your Gemini API key first.')
        return
      }
      const enabledGroups = targetWs.groups.filter((g) => g.enabled)
      if (enabledGroups.length === 0) {
        setConnectionsModal({ open: true, tab: 'groups' })
        showToast('Select at least one Telegram group to monitor.')
        return
      }

      setSyncing(true)
      try {
        const openItems = targetWs.updates
          .filter((u) => !u.dismissed_at && u.status !== 'done')
          .map((u) => ({
            id: u.id,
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
            api_id: targetWs.telegram.apiId,
            api_hash: targetWs.telegram.apiHash,
            session_string: targetWs.telegram.sessionString,
            gemini_api_key: targetWs.geminiApiKey.trim(),
            groups: targetWs.groups.map((g) => ({
              chat_id: g.chat_id,
              title: g.title,
              enabled: g.enabled,
              last_msg_id: g.last_msg_id || 0,
              last_batch_tail: g.last_batch_tail || [],
            })),
            open_items: openItems,
            timezone: targetWs.timezone || 'Asia/Kolkata',
          }),
        })

        const data = await res.json().catch(() => ({}))
        if (!res.ok) {
          throw new Error(data.detail || data.message || 'Telegram sync failed')
        }

        const syncRes = data as StatelessSyncResponse
        updateWorkspace((prev) => mergeSyncResponse(prev, syncRes))
        showToast(
          `Synced ${syncRes.items.length} item(s) across ${syncRes.groups_synced} group(s).`
        )
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Sync failed'
        updateWorkspace((prev) => ({
          ...prev,
          lastError: msg,
          lastSyncStatus: 'Sync failed',
        }))
        showToast(msg)
      } finally {
        setSyncing(false)
      }
    },
    [workspace, updateWorkspace, showToast]
  )

  const handleAddPersonalTodo = useCallback(
    async (payload: { title: string; due_date: string | null; due_time: string | null }) => {
      const targetSection = section === 'all' ? 'academic' : section
      const item = createPersonalTodoItem({
        title: payload.title,
        due_date: payload.due_date,
        due_time: payload.due_time,
        section: targetSection,
      })
      updateWorkspace((prev) => ({
        ...prev,
        updates: [item, ...prev.updates],
      }))
      showToast(`Added "${item.title}"`)
    },
    [section, updateWorkspace, showToast]
  )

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

      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((open) => !open)
        return
      }

      if (inInput || connectionsModal.open || settingsOpen || paletteOpen) return

      if (e.key === '/') {
        e.preventDefault()
        searchRef.current?.focus()
      } else if (e.key.toLowerCase() === 'n') {
        const quickAddInput = document.querySelector<HTMLInputElement>(
          'input[aria-label="Add a personal todo"]'
        )
        if (quickAddInput) {
          e.preventDefault()
          quickAddInput.focus()
        }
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
    paletteOpen,
    flatVisibleItems.length,
    focusedIndex,
    handleSyncNow,
  ])

  const showGroupBadges = (statusInfo?.monitored_groups_count || 0) > 1
  const setupIncomplete =
    !statusInfo.telegram_configured ||
    !statusInfo.gemini_configured ||
    statusInfo.monitored_groups_count === 0

  return (
    <div className="min-h-screen w-full app-viewport">
      <div className="mx-auto max-w-[1440px] rounded-[28px] glass-shell p-3 sm:p-4 app-shell-grid">
        {/* Left Sidebar */}
        <aside className="flex flex-col gap-3.5 app-sidebar-scroll">
          {/* Brand & Workspace Header */}
          <div className="rounded-[20px] glass-card px-4 py-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <span className="inline-flex h-6 w-6 items-center justify-center rounded-lg bg-[var(--theme-accent)] text-white">
                    <Sparkles className="h-3.5 w-3.5" />
                  </span>
                  <h1 className="truncate text-[16px] font-bold tracking-tight text-[var(--theme-ink)]">
                    Gist
                  </h1>
                </div>
                <p className="mt-1 truncate text-[11.5px] text-[var(--theme-ink-subtle)]">
                  {statusInfo.group_title || 'Telegram Planner'} · Local Browser
                </p>
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setConnectionsModal({ open: true, tab: 'telegram' })}
                  title="Connections & API Keys"
                  aria-label="Open connections"
                  className="rounded-xl border border-[var(--theme-border)] bg-white p-2 text-[var(--theme-ink-muted)] transition hover:border-[var(--theme-accent-mid)] hover:text-[var(--theme-ink)] cursor-pointer"
                >
                  <Link2 className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  onClick={() => setSettingsOpen(true)}
                  title="Settings"
                  aria-label="Open settings"
                  className="rounded-xl border border-[var(--theme-border)] bg-white p-2 text-[var(--theme-ink-muted)] transition hover:border-[var(--theme-accent-mid)] hover:text-[var(--theme-ink)] cursor-pointer"
                >
                  <Settings className="h-4 w-4" />
                </button>
              </div>
            </div>

            {/* Sync Status & Action */}
            <div className="mt-3 flex items-center justify-between gap-2 border-t border-[var(--theme-border-subtle)] pt-2.5">
              <div className="min-w-0 text-[11px] text-[var(--theme-ink-subtle)]">
                <p className="truncate font-medium text-[var(--theme-ink-body)]">
                  {statusInfo.last_sync_status}
                </p>
                {statusInfo.last_error && (
                  <p className="truncate text-[#DC2626]" title={statusInfo.last_error}>
                    {statusInfo.last_error}
                  </p>
                )}
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                <button
                  type="button"
                  onClick={() => setMobileCalendarOpen((v) => !v)}
                  className={`inline-flex sm:hidden items-center gap-1 rounded-xl border px-2.5 py-1.5 text-[12px] font-medium transition cursor-pointer ${
                    mobileCalendarOpen || filters.selectedDate
                      ? 'border-[var(--theme-accent-mid)] bg-[var(--theme-chip-active-bg)] text-[var(--theme-ink)]'
                      : 'border-[var(--theme-border)] bg-white text-[var(--theme-ink-body)]'
                  }`}
                >
                  <CalendarDays className="h-3.5 w-3.5" />
                  <span>{filters.selectedDate ? 'Date' : 'Cal'}</span>
                </button>
                <button
                  type="button"
                  onClick={() => void handleSyncNow()}
                  disabled={syncing}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-[var(--theme-accent)] px-3 py-1.5 text-[12px] font-semibold text-white transition hover:bg-[var(--theme-accent-hover)] disabled:opacity-50 cursor-pointer"
                >
                  <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin' : ''}`} />
                  {syncing ? 'Syncing…' : 'Sync'}
                </button>
              </div>
            </div>
          </div>

          <div className="flex flex-col gap-3.5 tablet-widgets-grid">
            {/* Clock / Today Card */}
            {analogClockEnabled ? (
              <AnalogClockCard
                timezone={timezone}
                overdueCount={counts.overdue}
                dueTodayCount={counts.due_today}
                urgentCount={counts.urgent}
                onFilterOverdue={() => {
                  setFocusMode(true)
                  updateFilters({ selectedDate: null, urgentOnly: false })
                }}
                onFilterToday={() => {
                  setFocusMode(false)
                  updateFilters({ selectedDate: formatIsoInTz(new Date(), timezone) })
                }}
                onFilterUrgent={() => {
                  setFocusMode(false)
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
                  setFocusMode(true)
                  updateFilters({ selectedDate: null, urgentOnly: false })
                }}
                onFilterToday={() => {
                  setFocusMode(false)
                  updateFilters({ selectedDate: formatIsoInTz(new Date(), timezone) })
                }}
                onFilterUrgent={() => {
                  setFocusMode(false)
                  updateFilters({ urgentOnly: !filters.urgentOnly })
                }}
              />
            )}

            {/* Mini Calendar (collapsible on phones, always visible on >=640px tablets & desktop) */}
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

        {/* Main Content */}
        <main className="flex min-w-0 flex-1 flex-col rounded-[24px] glass-panel p-3.5 sm:p-5 app-main-pane">
          {/* Top Navigation Bar */}
          <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center justify-between gap-2.5">
            <nav className="mobile-tabs-scroll flex sm:flex-wrap items-center gap-1.5" aria-label="Sections">
              {SECTION_TABS.map((t) => {
                const Icon = t.icon
                const active = section === t.key
                const countVal = counts[t.key] ?? 0
                return (
                  <button
                    key={t.key}
                    type="button"
                    onClick={() => setSection(t.key)}
                    className={`shrink-0 inline-flex min-h-[36px] items-center gap-1.5 rounded-xl px-3 py-1.5 text-[12.5px] font-semibold transition cursor-pointer ${
                      active
                        ? 'bg-[var(--theme-accent)] text-white shadow-sm'
                        : 'border border-[var(--theme-border)] bg-white/90 text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)]'
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    <span>{t.label}</span>
                    <span
                      className={`rounded-md px-1.5 py-0.5 font-mono text-[11px] ${
                        active ? 'bg-white/20 text-white' : 'bg-[var(--theme-surface-tint)] text-[var(--theme-ink-muted)]'
                      }`}
                    >
                      <CountUp value={countVal} />
                    </span>
                  </button>
                )
              })}
            </nav>

            <div className="flex flex-wrap items-center justify-between sm:justify-end gap-1.5">
              {counts.new_since_last_visit > 0 && (
                <button
                  type="button"
                  onClick={handleMarkNewSeen}
                  className="rounded-xl border border-[var(--theme-badge-border)] bg-[var(--theme-badge-bg)] px-2.5 py-1.5 text-[11.5px] font-semibold text-[var(--theme-accent-mid)] hover:bg-[var(--theme-chip-active-bg)] cursor-pointer"
                >
                  {counts.new_since_last_visit} new · Mark read
                </button>
              )}

              <button
                type="button"
                onClick={() => setFocusMode((f) => !f)}
                className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[12px] font-semibold transition cursor-pointer ${
                  focusMode
                    ? 'border-[var(--theme-accent)] bg-[var(--theme-accent)] text-white'
                    : 'border-[var(--theme-border)] bg-white/90 text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)]'
                }`}
              >
                {focusMode ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
                <span>{focusMode ? 'Exit Focus' : 'Today Focus'}</span>
              </button>

              <button
                type="button"
                onClick={() => setPaletteOpen(true)}
                aria-label="Quick search palette"
                className="inline-flex min-h-[36px] items-center gap-1.5 rounded-xl border border-[var(--theme-border)] bg-white/90 px-2.5 py-1.5 text-[12px] font-medium text-[var(--theme-ink-muted)] hover:bg-[var(--theme-surface-tint)] hover:text-[var(--theme-ink)] cursor-pointer"
              >
                <Search className="h-3.5 w-3.5" />
                <kbd className="hidden sm:inline font-mono text-[10.5px]">⌘K</kbd>
              </button>
            </div>
          </div>

          {/* Setup Guide Banner (non-blocking) */}
          {setupIncomplete && (
            <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--theme-border)] bg-white/85 px-3.5 sm:px-4 py-3">
              <div className="text-[12.5px] text-[var(--theme-ink-body)]">
                <span className="font-semibold text-[var(--theme-ink)]">Quick setup:</span> connect your
                Telegram account, Gemini key, and groups to pull updates automatically — all stored
                right in your browser.
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setConnectionsModal({ open: true, tab: 'telegram' })}
                  className={`rounded-lg px-2.5 py-1.5 sm:py-1 text-[11.5px] font-semibold cursor-pointer ${
                    statusInfo.telegram_configured
                      ? 'bg-[var(--theme-badge-bg)] text-[var(--theme-accent-mid)] border border-[var(--theme-badge-border)]'
                      : 'bg-[var(--theme-accent)] text-white'
                  }`}
                >
                  {statusInfo.telegram_configured ? '✓ Telegram' : '1. Telegram'}
                </button>
                <button
                  type="button"
                  onClick={() => setConnectionsModal({ open: true, tab: 'gemini' })}
                  className={`rounded-lg px-2.5 py-1.5 sm:py-1 text-[11.5px] font-semibold cursor-pointer ${
                    statusInfo.gemini_configured
                      ? 'bg-[var(--theme-badge-bg)] text-[var(--theme-accent-mid)] border border-[var(--theme-badge-border)]'
                      : 'bg-white border border-[var(--theme-border-strong)] text-[var(--theme-ink)] hover:bg-[var(--theme-surface-soft)]'
                  }`}
                >
                  {statusInfo.gemini_configured ? '✓ Gemini Key' : '2. Gemini Key'}
                </button>
                <button
                  type="button"
                  onClick={() => setConnectionsModal({ open: true, tab: 'groups' })}
                  className={`rounded-lg px-2.5 py-1.5 sm:py-1 text-[11.5px] font-semibold cursor-pointer ${
                    statusInfo.monitored_groups_count > 0
                      ? 'bg-[var(--theme-badge-bg)] text-[var(--theme-accent-mid)] border border-[var(--theme-badge-border)]'
                      : 'bg-white border border-[var(--theme-border-strong)] text-[var(--theme-ink)] hover:bg-[var(--theme-surface-soft)]'
                  }`}
                >
                  {statusInfo.monitored_groups_count > 0
                    ? `✓ ${statusInfo.monitored_groups_count} Group(s)`
                    : '3. Groups'}
                </button>
              </div>
            </div>
          )}

          {/* Quick-Add + FilterBar */}
          <div className="mt-3 space-y-2.5">
            <QuickAddInput timezone={timezone} onAddPersonalTodo={handleAddPersonalTodo} />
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

          {/* Toast */}
          <AnimatePresence>
            {toast && (
              <motion.div
                initial={reducedMotion ? { opacity: 1 } : { opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                exit={reducedMotion ? { opacity: 0 } : { opacity: 0, y: 12 }}
                className="fixed left-3 right-3 sm:left-auto sm:right-5 bottom-[max(1rem,env(safe-area-inset-bottom))] z-40"
              >
                <div className="flex items-center justify-between sm:justify-start gap-3 rounded-xl bg-[var(--theme-accent)] px-4 py-2.5 text-[12.5px] font-medium text-white shadow-xl">
                  <span className="truncate">{toast.message}</span>
                  <div className="flex items-center gap-2 shrink-0">
                    {toast.undoUpdate && (
                      <button
                        type="button"
                        onClick={() => handleUndoDismiss(toast.undoUpdate!)}
                        className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1 text-[12px] font-semibold text-[var(--theme-ink)] hover:bg-[var(--theme-chip-active-bg)] cursor-pointer"
                      >
                        <RotateCcw className="w-3 h-3" />
                        Undo
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label="Close notification"
                      onClick={() => setToast(null)}
                      className="text-[var(--theme-badge-border)] hover:text-white px-1 cursor-pointer"
                    >
                      ×
                    </button>
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Time-based Groups */}
          <div className="mt-4 space-y-5 flex-1 app-feed-scroll">
            {grouped.length === 0 ? (
              <div className="rounded-[20px] glass-card p-6 sm:p-8 text-center space-y-2.5">
                <p className="text-[15px] font-semibold text-[var(--theme-ink)]">
                  {hasAnyActiveFilter
                    ? 'No updates match these filters'
                    : focusMode
                      ? 'Nothing overdue or due today'
                      : filters.scope === 'focused'
                        ? "That's everything for the next 7 days."
                        : 'No updates here yet — add a task above or sync a Telegram group.'}
                </p>
                <div className="pt-1 flex flex-wrap justify-center gap-2">
                  {hasAnyActiveFilter && (
                    <button
                      type="button"
                      onClick={clearAllFilters}
                      className="min-h-[38px] rounded-xl border border-[var(--theme-border-strong)] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Clear filters
                    </button>
                  )}
                  {!focusMode && filters.scope === 'focused' && counts.undated > 0 && (
                    <button
                      type="button"
                      onClick={() => updateFilters({ scope: 'all' })}
                      className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl border border-[var(--theme-border-strong)] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      <span>{counts.undated} undated items</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  )}
                  {focusMode && (
                    <button
                      type="button"
                      onClick={() => setFocusMode(false)}
                      className="min-h-[38px] rounded-xl border border-[var(--theme-border-strong)] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Exit focus mode
                    </button>
                  )}
                </div>
              </div>
            ) : (
              grouped.map((group) => {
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

                const showAllInGroup = Boolean(expandedCaps[group.key]) || group.items.length <= GROUP_CAP
                const visibleSlice = showAllInGroup ? group.items : group.items.slice(0, GROUP_CAP)
                const remainingCount = group.items.length - visibleSlice.length
                const canReorder = group.key !== 'past'

                return (
                  <section key={group.key} aria-label={group.label}>
                    <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                      <button
                        type="button"
                        aria-expanded={isOpen}
                        onClick={() => toggleGroupOpen(group.key, isOpen)}
                        className={`flex items-center gap-2 text-[13.5px] font-semibold cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 rounded-lg px-1 py-0.5 ${
                          group.isAmber ? 'text-[#B45309]' : 'text-[var(--theme-ink-strong)]'
                        }`}
                      >
                        {group.key !== 'overdue' && (
                          <ChevronDown
                            className={`w-4 h-4 transition-transform duration-150 ${
                              isOpen ? '' : '-rotate-90'
                            }`}
                            aria-hidden="true"
                          />
                        )}
                        {group.isAmber && <AlertTriangle className="w-4 h-4" aria-hidden="true" />}
                        <span>{group.label}</span>
                        <span
                          className={`rounded-md px-2 py-0.5 font-mono text-[12px] ${
                            group.isAmber
                              ? 'bg-[#FFFBEB] border border-[#F59E0B]/50 text-[#B45309]'
                              : 'bg-white/90 border border-[var(--theme-border)] text-[var(--theme-ink-body)]'
                          }`}
                        >
                          {group.items.length}
                        </span>
                      </button>

                      {group.key === 'overdue' && counts.old_overdue_count > 0 && (
                        <button
                          type="button"
                          onClick={handleDismissOldOverdue}
                          className="min-h-[32px] inline-flex items-center gap-1 rounded-lg border border-[var(--theme-border-strong)] bg-white/90 px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-muted)] hover:text-[#991B1B] hover:border-[#FECACA] hover:bg-[#FEF2F2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          Dismiss old overdue (14d+)
                        </button>
                      )}

                      {group.key === 'past' && isOpen && (
                        <button
                          type="button"
                          onClick={handleClearPast}
                          className="min-h-[32px] inline-flex items-center gap-1 rounded-lg border border-[var(--theme-border-strong)] bg-white/90 px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-muted)] hover:text-[#991B1B] hover:border-[#FECACA] hover:bg-[#FEF2F2] cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          Clear past
                        </button>
                      )}
                    </div>

                    {isOpen && (
                      <div className="space-y-2">
                        {visibleSlice.map((item, idx) => (
                          <AnimatedRow
                            key={item.id}
                            index={idx}
                            animateOnMount={animateInitial}
                          >
                            <UpdateRow
                              item={item}
                              timezone={timezone}
                              availableSubjects={counts.subjects}
                              showGroupBadge={showGroupBadges}
                              isFocused={
                                focusedIndex >= 0 && flatVisibleItems[focusedIndex]?.id === item.id
                              }
                              isDragging={draggingId === item.id}
                              draggableEnabled={canReorder}
                              forceEditTrigger={editTrigger}
                              onStatusChange={handleStatusChange}
                              onAcknowledge={handleAcknowledge}
                              onKeepPinned={handleKeepPinned}
                              onDismiss={handleDismiss}
                              onEditSave={handleEditSave}
                              onAcceptSuggestion={handleAcceptSuggestion}
                              onIgnoreSuggestion={handleIgnoreSuggestion}
                              onDragStartItem={(id) => setDraggingId(id)}
                              onDropOnItem={(targetId) => {
                                if (draggingId !== null) {
                                  handleReorderBucket(group.items, draggingId, targetId)
                                }
                                setDraggingId(null)
                              }}
                              onMoveStep={(id, dir) => {
                                const curIdx = group.items.findIndex((x) => x.id === id)
                                const swapIdx = dir === 'up' ? curIdx - 1 : curIdx + 1
                                if (curIdx !== -1 && swapIdx >= 0 && swapIdx < group.items.length) {
                                  handleReorderBucket(group.items, id, group.items[swapIdx].id)
                                }
                              }}
                            />
                          </AnimatedRow>
                        ))}

                        {remainingCount > 0 && (
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedCaps((c) => ({ ...c, [group.key]: true }))
                            }
                            className="w-full min-h-[38px] rounded-xl border border-dashed border-[var(--theme-border-strong)] bg-white/75 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-white hover:text-[var(--theme-ink)] cursor-pointer"
                          >
                            Show {remainingCount} more
                          </button>
                        )}
                      </div>
                    )}
                  </section>
                )
              })
            )}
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
        analogClockEnabled={analogClockEnabled}
        onToggleAnalogClock={handleToggleAnalogClock}
        onChangeTimezone={(tz) => updateWorkspace((prev) => ({ ...prev, timezone: tz }))}
        onClearWorkspace={() => {
          const fresh = saveWorkspace(createEmptyWorkspace())
          setWorkspace(fresh)
          showToast('Cleared local browser workspace.')
        }}
        onOpenConnections={(tab) => setConnectionsModal({ open: true, tab })}
        onClose={() => setSettingsOpen(false)}
      />

      <CommandPalette
        open={paletteOpen}
        updates={visibleItems}
        onClose={() => setPaletteOpen(false)}
        onSelectSection={(sec) => {
          setSection(sec)
          setPaletteOpen(false)
        }}
        onSelectItem={(item) => {
          updateFilters({ q: item.title, scope: 'all' })
          setPaletteOpen(false)
        }}
        onSyncNow={() => {
          setPaletteOpen(false)
          void handleSyncNow()
        }}
        onToggleFocusMode={() => {
          setFocusMode((f) => !f)
          setPaletteOpen(false)
        }}
        onOpenSettings={() => {
          setPaletteOpen(false)
          setSettingsOpen(true)
        }}
      />
    </div>
  )
}
