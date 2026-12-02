import {
  AlertTriangle,
  ArrowRight,
  BookOpen,
  Calendar,
  CalendarDays,
  CalendarRange,
  ChevronDown,
  ChevronRight,
  Layers,
  Link2,
  Maximize2,
  Minimize2,
  PackageSearch,
  RefreshCw,
  RotateCcw,
  Search,
  Settings,
  Trash2,
} from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { AnalogClockCard } from './components/AnalogClockCard'
import { AnimatedRow, CountUp } from './components/AnimatedPrimitives'
import { AuthScreen, type AuthScreenMode } from './components/AuthScreen'
import { CommandPalette } from './components/CommandPalette'
import { ConnectionsModal } from './components/ConnectionsModal'
import { FilterBar, type FilterState } from './components/FilterBar'
import { MiniCalendarCard } from './components/MiniCalendarCard'
import { QuickAddInput } from './components/QuickAddInput'
import { SettingsDrawer } from './components/SettingsDrawer'
import { TodaySummaryCard } from './components/TodaySummaryCard'
import { UpdateRow, type EditFieldsPayload } from './components/UpdateRow'
import type {
  AuthMeResponse,
  BootstrapResponse,
  LifecycleBucket,
  PulseUpdate,
  SectionCounts,
  SectionKey,
  StatusInfo,
  UpdateStatus,
} from './types'
import { apiFetch, setOnSessionExpired } from './lib/apiClient'
import { getSupabaseClient } from './lib/supabase'
import { formatRelativeAge, groupUpdatesByLifecycle } from './utils/grouping'
import { parseUrlState, serializeUrlState } from './utils/urlState'

const SECTION_META: {
  key: SectionKey
  label: string
  shortLabel: string
  subtitle: string
  icon: typeof BookOpen
}[] = [
  {
    key: 'academic',
    label: 'Academic & Important',
    shortLabel: 'Academic',
    subtitle: 'Deadlines, juries, class notices & course resources',
    icon: BookOpen,
  },
  {
    key: 'events',
    label: 'Events & Clubs',
    shortLabel: 'Events',
    subtitle: 'Hackathons, workshops, auditions & campus events',
    icon: CalendarDays,
  },
  {
    key: 'lost_found',
    label: 'Lost & Found',
    shortLabel: 'Lost/Found',
    subtitle: 'Misplaced items & campus finds',
    icon: PackageSearch,
  },
  {
    key: 'all',
    label: 'All Updates',
    shortLabel: 'All',
    subtitle: 'Combined chronological planner',
    icon: Layers,
  },
]

const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]
const COLLAPSE_STORAGE_KEY = 'gist_group_collapse_v1'
const CLOCK_PREF_KEY = 'gist_show_clock_v1'
const GROUP_CAP = 5

interface UndoToastState {
  message: string
  onUndo?: () => Promise<void> | void
}

function loadJsonStorage<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : fallback
  } catch {
    return fallback
  }
}

function msUntilNextMidnight(timezone: string): number {
  const now = new Date()
  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: timezone,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  })
    .formatToParts(now)
    .reduce<Record<string, number>>((acc, p) => {
      if (p.type !== 'literal') acc[p.type] = Number(p.value)
      return acc
    }, {})
  const secsPassed = (parts.hour || 0) * 3600 + (parts.minute || 0) * 60 + (parts.second || 0)
  return Math.max(5000, (86400 - secsPassed + 2) * 1000)
}

export default function App() {
  const reduced = useReducedMotion()
  const searchRef = useRef<HTMLInputElement>(null)
  const initialUrl = useMemo(() => parseUrlState(window.location.search), [])

  const [authLoading, setAuthLoading] = useState(true)
  const [authInfo, setAuthInfo] = useState<AuthMeResponse>({ authenticated: false })
  const [authMode, setAuthMode] = useState<AuthScreenMode>(() =>
    window.location.pathname === '/reset-password' ? 'reset' : 'signin'
  )
  const [recoveryPending, setRecoveryPending] = useState(false)
  const [authError, setAuthError] = useState<string | null>(null)
  const [authNotice, setAuthNotice] = useState<string | null>(null)

  const [section, setSection] = useState<SectionKey>(initialUrl.section)
  const [filters, setFilters] = useState<FilterState>(initialUrl.filters)

  const [updates, setUpdates] = useState<PulseUpdate[]>([])
  const [counts, setCounts] = useState<SectionCounts>({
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
  })
  const [statusInfo, setStatusInfo] = useState<StatusInfo | null>(null)
  const [loading, setLoading] = useState(true)
  const [fetchError, setFetchError] = useState<string | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [toast, setToast] = useState<UndoToastState | null>(null)
  const toastTimerRef = useRef<number | null>(null)

  const [settingsOpen, setSettingsOpen] = useState(false)
  const [connectionsOpen, setConnectionsOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [focusMode, setFocusMode] = useState(false)
  const [mobilePlannerOpen, setMobilePlannerOpen] = useState(false)
  // Analog clock default ON matching reference
  const [showAnalogClock, setShowAnalogClock] = useState<boolean>(() => loadJsonStorage(CLOCK_PREF_KEY, true))

  const [collapsePrefs, setCollapsePrefs] = useState<Partial<Record<LifecycleBucket, boolean>>>(() =>
    loadJsonStorage(COLLAPSE_STORAGE_KEY, {})
  )
  const [expandedCaps, setExpandedCaps] = useState<Partial<Record<LifecycleBucket, boolean>>>({})

  const [focusedIndex, setFocusedIndex] = useState<number>(-1)
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [editTrigger, setEditTrigger] = useState(0)

  const initialMountAnimDoneRef = useRef(false)
  const [animateInitial, setAnimateInitial] = useState(true)
  const recoveryPendingRef = useRef(false)

  const showToast = useCallback((message: string, onUndo?: () => Promise<void> | void) => {
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current)
    setToast({ message, onUndo })
    toastTimerRef.current = window.setTimeout(() => {
      setToast(null)
    }, 6000)
  }, [])

  useEffect(() => {
    if (!authInfo.authenticated || authLoading || recoveryPending) return
    const qs = serializeUrlState({ section, filters })
    const basePath = window.location.pathname.startsWith('/auth/') || window.location.pathname === '/reset-password'
      ? '/'
      : window.location.pathname
    const nextUrl = `${basePath}${qs}`
    if (`${window.location.pathname}${window.location.search}` !== nextUrl) {
      window.history.replaceState(null, '', nextUrl)
    }
  }, [authInfo.authenticated, authLoading, recoveryPending, section, filters])

  useEffect(() => {
    setOnSessionExpired((message) => {
      recoveryPendingRef.current = false
      setRecoveryPending(false)
      setAuthError(message)
      setAuthNotice(null)
      setAuthMode('signin')
      setUpdates([])
      setStatusInfo(null)
      setAuthInfo({ authenticated: false })
    })
    return () => setOnSessionExpired(null)
  }, [])

  useEffect(() => {
    const searchParams = new URLSearchParams(window.location.search)
    const hashParams = new URLSearchParams(window.location.hash.replace(/^#/, ''))
    const urlError =
      searchParams.get('error_description') ||
      searchParams.get('error') ||
      hashParams.get('error_description') ||
      hashParams.get('error')
    if (urlError) {
      setAuthError(urlError)
      window.history.replaceState(null, '', '/')
    }

    const isRecoveryUrl =
      window.location.pathname === '/reset-password' ||
      searchParams.get('type') === 'recovery' ||
      hashParams.get('type') === 'recovery'
    if (isRecoveryUrl) {
      recoveryPendingRef.current = true
      setRecoveryPending(true)
      setAuthMode('reset')
    }

    const client = getSupabaseClient()
    if (!client) {
      setAuthLoading(false)
      setAuthInfo({ authenticated: false })
      return
    }

    let mounted = true
    const wasConfirmCallback = window.location.pathname === '/auth/confirm'

    const {
      data: { subscription },
    } = client.auth.onAuthStateChange((event, session) => {
      if (!mounted) return
      if (event === 'PASSWORD_RECOVERY') {
        recoveryPendingRef.current = true
        setRecoveryPending(true)
        setAuthMode('reset')
        setAuthInfo({ authenticated: false })
        setAuthLoading(false)
        return
      }
      if (event === 'SIGNED_OUT' || !session?.access_token) {
        recoveryPendingRef.current = false
        setRecoveryPending(false)
        setUpdates([])
        setStatusInfo(null)
        setAuthInfo({ authenticated: false })
        setAuthLoading(false)
        return
      }
      if (!recoveryPendingRef.current) {
        if (event === 'SIGNED_IN' && wasConfirmCallback) {
          setAuthNotice(null)
          showToast('Email verified — welcome to Gist!')
        }
        setAuthError(null)
        setAuthInfo({ authenticated: true })
        setAuthLoading(false)
      }
    })

    client.auth
      .getSession()
      .then(({ data }) => {
        if (!mounted) return
        if (data.session?.access_token && !recoveryPendingRef.current) {
          setAuthInfo({ authenticated: true })
        } else {
          setAuthInfo({ authenticated: false })
        }
      })
      .catch(() => {
        if (mounted) setAuthInfo({ authenticated: false })
      })
      .finally(() => {
        if (mounted) setAuthLoading(false)
      })

    return () => {
      mounted = false
      subscription.unsubscribe()
    }
  }, [showToast])

  const fetchData = useCallback(async () => {
    if (!authInfo.authenticated || recoveryPending) return
    setFetchError(null)
    try {
      const params = new URLSearchParams()
      if (section !== 'all') params.set('section', section)
      if (filters.kind !== 'all') params.set('kind', filters.kind)
      for (const s of filters.subjects) params.append('subject', s)
      if (filters.selectedDate) params.set('date', filters.selectedDate)
      if (filters.q.trim()) params.set('q', filters.q.trim())
      if (filters.urgentOnly) params.set('urgency_min', '4')
      if (filters.hasAttachment) params.set('has_attachment', 'true')
      if (filters.sender) params.set('sender', filters.sender)
      if (filters.groupId) params.set('group_id', String(filters.groupId))
      params.set('include_past', 'true')

      const res = await apiFetch(`/api/bootstrap?${params.toString()}`)
      if (res.status === 401) {
        setAuthInfo({ authenticated: false })
        return
      }
      if (!res.ok) {
        throw new Error('Could not reach Gist backend')
      }
      const data: BootstrapResponse = await res.json()
      setUpdates(data.items || [])
      if (data.counts) setCounts(data.counts)
      if (data.status) setStatusInfo(data.status)
    } catch (err) {
      setFetchError(err instanceof Error ? err.message : 'Failed to load updates')
    } finally {
      setLoading(false)
      if (!initialMountAnimDoneRef.current) {
        initialMountAnimDoneRef.current = true
        window.setTimeout(() => setAnimateInitial(false), 450)
      }
    }
  }, [authInfo.authenticated, recoveryPending, section, filters])

  useEffect(() => {
    if (authInfo.authenticated && !recoveryPending) {
      fetchData()
    }
  }, [authInfo.authenticated, recoveryPending, fetchData])

  useEffect(() => {
    if (!authInfo.authenticated || recoveryPending) return
    const t = window.setTimeout(() => {
      apiFetch('/api/seen', { method: 'POST' }).catch(() => {})
    }, 3000)
    return () => window.clearTimeout(t)
  }, [authInfo.authenticated, recoveryPending])

  useEffect(() => {
    const onFocus = () => fetchData()
    window.addEventListener('focus', onFocus)

    const tz = statusInfo?.timezone || 'Asia/Kolkata'
    const midnightTimer = window.setTimeout(() => {
      fetchData()
    }, msUntilNextMidnight(tz))

    return () => {
      window.removeEventListener('focus', onFocus)
      window.clearTimeout(midnightTimer)
    }
  }, [fetchData, statusInfo?.timezone])

  function updateFilters(patch: Partial<FilterState>) {
    setFilters((prev) => ({ ...prev, ...patch }))
  }

  function clearAllFilters() {
    setFilters({
      q: '',
      kind: 'all',
      subjects: [],
      urgentOnly: false,
      hasAttachment: false,
      sender: '',
      selectedDate: null,
      groupId: null,
      scope: 'focused',
    })
  }

  function toggleGroupOpen(key: LifecycleBucket, currentOpen: boolean) {
    if (key === 'overdue') return
    const next = { ...collapsePrefs, [key]: !currentOpen }
    setCollapsePrefs(next)
    localStorage.setItem(COLLAPSE_STORAGE_KEY, JSON.stringify(next))
  }

  const hasAnyActiveFilter =
    Boolean(filters.q.trim()) ||
    filters.kind !== 'all' ||
    filters.subjects.length > 0 ||
    filters.urgentOnly ||
    filters.hasAttachment ||
    Boolean(filters.sender) ||
    Boolean(filters.selectedDate) ||
    Boolean(filters.groupId)

  const grouped = useMemo(() => {
    const base = groupUpdatesByLifecycle(updates, {
      focusedOnly: filters.scope === 'focused' && !hasAnyActiveFilter,
    })
    if (focusMode) {
      return base.filter((g) => g.key === 'overdue' || g.key === 'today')
    }
    return base
  }, [updates, filters.scope, hasAnyActiveFilter, focusMode])

  const flatVisibleItems = useMemo(() => {
    const list: PulseUpdate[] = []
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
      const sliced = showAllInGroup ? g.items : g.items.slice(0, GROUP_CAP)
      list.push(...sliced)
    }
    return list
  }, [grouped, collapsePrefs, expandedCaps])

  const handleStatusChange = useCallback(
    async (id: string, nextStatus: UpdateStatus) => {
      setUpdates((prev) =>
        prev.map((u) =>
          u.id === id
            ? {
                ...u,
                status: nextStatus,
                acknowledged_at: nextStatus === 'active' ? null : u.acknowledged_at,
                lifecycle: nextStatus === 'done' ? 'past' : u.lifecycle,
              }
            : u
        )
      )
      try {
        const res = await apiFetch(`/api/updates/${id}`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: nextStatus }),
        })
        if (!res.ok) throw new Error('Update failed')
        fetchData()
      } catch {
        fetchData()
        showToast('Could not save status change')
      }
    },
    [fetchData, showToast]
  )

  const handleAcknowledge = useCallback(
    async (id: string) => {
      setUpdates((prev) =>
        prev.map((u) => (u.id === id ? { ...u, acknowledged_at: new Date().toISOString(), lifecycle: 'past' } : u))
      )
      try {
        const res = await apiFetch(`/api/updates/${id}/acknowledge`, { method: 'POST' })
        if (!res.ok) throw new Error('Acknowledge failed')
        fetchData()
      } catch {
        fetchData()
        showToast('Could not acknowledge item')
      }
    },
    [fetchData, showToast]
  )

  const handleDismiss = useCallback(
    async (item: PulseUpdate) => {
      setUpdates((prev) => prev.filter((u) => u.id !== item.id))
      try {
        const res = await apiFetch(`/api/updates/${item.id}`, { method: 'DELETE' })
        if (!res.ok) throw new Error('Dismiss failed')
        fetchData()
        showToast(`Dismissed "${item.title}"`, async () => {
          await apiFetch(`/api/updates/${item.id}/restore`, { method: 'POST' })
          fetchData()
        })
      } catch {
        fetchData()
        showToast('Could not dismiss item')
      }
    },
    [fetchData, showToast]
  )

  async function handleEditSave(id: string, fields: EditFieldsPayload) {
    const res = await apiFetch(`/api/updates/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(fields),
    })
    if (!res.ok) {
      showToast('Could not save edits')
      return
    }
    showToast('Changes saved (protected from re-sync)')
    await fetchData()
  }

  async function handleAcceptSuggestion(id: string) {
    const res = await apiFetch(`/api/updates/${id}/accept-suggestion`, { method: 'POST' })
    if (res.ok) {
      showToast('Accepted update')
      fetchData()
    }
  }

  async function handleIgnoreSuggestion(id: string) {
    const res = await apiFetch(`/api/updates/${id}/ignore-suggestion`, { method: 'POST' })
    if (res.ok) fetchData()
  }

  async function handleKeepPinned(id: string) {
    const res = await apiFetch(`/api/updates/${id}/keep-pinned`, { method: 'POST' })
    if (res.ok) {
      showToast('Kept pinned for another 30 days')
      fetchData()
    }
  }

  async function handleAddPersonalTodo(payload: {
    title: string
    due_date: string | null
    due_time: string | null
  }) {
    const targetSec = section === 'all' ? 'academic' : section
    const res = await apiFetch('/api/updates/personal', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...payload,
        section: targetSec,
        subject: 'Personal',
      }),
    })
    if (!res.ok) {
      showToast('Could not add todo')
      return
    }
    showToast('Personal todo added')
    await fetchData()
  }

  async function handleReorderBucket(bucketItems: PulseUpdate[], fromId: string, toId: string) {
    if (fromId === toId) return
    const fromIdx = bucketItems.findIndex((i) => i.id === fromId)
    const toIdx = bucketItems.findIndex((i) => i.id === toId)
    if (fromIdx === -1 || toIdx === -1) return

    const reordered = [...bucketItems]
    const [moved] = reordered.splice(fromIdx, 1)
    reordered.splice(toIdx, 0, moved)

    const orderedIds = reordered.map((i) => i.id)
    setUpdates((prev) => {
      const orderMap = new Map(orderedIds.map((id, idx) => [id, idx]))
      return prev.map((u) => (orderMap.has(u.id) ? { ...u, manual_order: orderMap.get(u.id)! } : u))
    })

    await apiFetch('/api/updates/reorder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ordered_ids: orderedIds }),
    })
    fetchData()
  }

  async function handleClearPast() {
    const q = new URLSearchParams()
    if (section !== 'all') q.set('section', section)
    if (filters.groupId) q.set('group_id', String(filters.groupId))
    const qs = q.toString()
    const res = await apiFetch(`/api/updates/clear-past${qs ? `?${qs}` : ''}`, { method: 'POST' })
    if (!res.ok) return
    const data = await res.json()
    await fetchData()
    if (data.count > 0 && Array.isArray(data.cleared_ids)) {
      showToast(`Cleared ${data.count} past items`, async () => {
        await apiFetch('/api/updates/restore-many', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids: data.cleared_ids }),
        })
        fetchData()
      })
    }
  }

  async function handleDismissOldOverdue() {
    const q = new URLSearchParams({ days: '14' })
    if (section !== 'all') q.set('section', section)
    if (filters.groupId) q.set('group_id', String(filters.groupId))
    const res = await apiFetch(`/api/updates/dismiss-old-overdue?${q.toString()}`, { method: 'POST' })
    if (!res.ok) return
    const data = await res.json()
    await fetchData()
    if (data.count > 0 && Array.isArray(data.cleared_ids)) {
      showToast(`Dismissed ${data.count} old overdue items (14d+)`, async () => {
        await apiFetch('/api/updates/restore-many', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids: data.cleared_ids }),
        })
        fetchData()
      })
    }
  }

  const activeSyncJobStatus = statusInfo?.sync_job?.status
  const isSyncBusy = syncing || activeSyncJobStatus === 'queued' || activeSyncJobStatus === 'running'

  useEffect(() => {
    if (!authInfo.authenticated || recoveryPending) return
    if (activeSyncJobStatus !== 'queued' && activeSyncJobStatus !== 'running') return
    const interval = window.setInterval(() => {
      fetchData()
    }, 2500)
    const cap = window.setTimeout(() => {
      window.clearInterval(interval)
    }, 120000)
    return () => {
      window.clearInterval(interval)
      window.clearTimeout(cap)
    }
  }, [authInfo.authenticated, recoveryPending, activeSyncJobStatus, fetchData])

  const handleSyncNow = useCallback(async () => {
    setSyncing(true)
    try {
      const res = await apiFetch('/api/sync', { method: 'POST' })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        showToast(data.message || data.detail || 'Sync failed')
        await fetchData()
        return
      }
      const st = data.status || data.job?.status || 'queued'
      showToast(
        st === 'running'
          ? 'Sync is already running in the background…'
          : 'Sync queued — updating in the background…'
      )
      await fetchData()
    } catch {
      showToast('Backend unreachable')
    } finally {
      setSyncing(false)
    }
  }, [fetchData, showToast])

  async function handleLogout() {
    const client = getSupabaseClient()
    if (client) {
      await client.auth.signOut().catch(() => {})
    }
    recoveryPendingRef.current = false
    setRecoveryPending(false)
    setAuthError(null)
    setAuthNotice(null)
    setUpdates([])
    setStatusInfo(null)
    setAuthInfo({ authenticated: false })
  }

  // Keyboard shortcuts: Cmd/Ctrl+K palette, / search, j/k navigate, Enter/Space expand, x done/ack, e edit
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((v) => !v)
        return
      }

      const tag = (document.activeElement as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
        if (e.key === 'Escape') (document.activeElement as HTMLElement).blur()
        return
      }

      if (e.key === '/') {
        e.preventDefault()
        searchRef.current?.focus()
        return
      }
      if (flatVisibleItems.length === 0) return

      if (e.key === 'j') {
        e.preventDefault()
        setFocusedIndex((prev) => Math.min(flatVisibleItems.length - 1, prev + 1))
      } else if (e.key === 'k') {
        e.preventDefault()
        setFocusedIndex((prev) => Math.max(0, prev - 1))
      } else if (focusedIndex >= 0 && focusedIndex < flatVisibleItems.length) {
        const target = flatVisibleItems[focusedIndex]
        if (e.key === 'Enter' || e.key === ' ') {
          const rowEl = document.querySelector(`[data-update-id="${target.id}"] button[aria-expanded]`) as HTMLButtonElement | null
          if (rowEl) {
            e.preventDefault()
            rowEl.click()
          }
        } else if (e.key === 'x') {
          e.preventDefault()
          if (target.kind === 'info') {
            handleAcknowledge(target.id)
          } else {
            handleStatusChange(target.id, target.status === 'done' ? 'active' : 'done')
          }
        } else if (e.key === 'e') {
          e.preventDefault()
          setEditTrigger((n) => n + 1)
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [flatVisibleItems, focusedIndex, handleAcknowledge, handleStatusChange])

  const currentMeta = SECTION_META.find((s) => s.key === section) || SECTION_META[0]
  const timezone = statusInfo?.timezone || 'Asia/Kolkata'
  const enabledGroupsCount = (statusInfo?.monitored_groups || []).filter((g) => g.enabled).length
  const showGroupBadges = enabledGroupsCount > 1
  const needsSetup =
    statusInfo !== null &&
    (!statusInfo.telegram_configured || !statusInfo.gemini_configured || enabledGroupsCount === 0)

  if (authLoading) {
    return (
      <div className="min-h-screen w-full flex items-center justify-center p-6">
        <div className="rounded-2xl glass-panel px-5 py-3 text-[13.5px] font-medium text-[#334155]">
          Loading Gist…
        </div>
      </div>
    )
  }

  if (!authInfo.authenticated || recoveryPending) {
    return (
      <AuthScreen
        initialMode={authMode}
        initialNotice={authNotice}
        initialError={authError}
        onPasswordResetComplete={() => {
          recoveryPendingRef.current = false
          setRecoveryPending(false)
          setAuthMode('signin')
          setAuthError(null)
          setAuthNotice(null)
          window.history.replaceState(null, '', '/')
          showToast('Password updated')
        }}
        onAuthenticated={() => {
          setLoading(true)
          setAuthError(null)
          setAuthInfo({ authenticated: true })
        }}
      />
    )
  }

  const plannerPanel = (
    <div className="space-y-4">
      <div className="flex items-center justify-between text-[13px] text-[#475569]">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="font-semibold text-[#111827]">Gist</span>
          <span>·</span>
          <span className="font-medium text-[#475569] truncate">
            {statusInfo?.group_title || 'Workspace'}
          </span>
        </div>
      </div>

      {/* Single Section Nav inside Planner Column */}
      <div>
        <h2 className="text-[20px] font-semibold tracking-tight text-[#111827] mb-2.5">
          Planner
        </h2>
        <nav aria-label="Dashboard sections" className="space-y-1">
          {SECTION_META.map((item) => {
            const Icon = item.icon
            const active = section === item.key
            const totalVal = counts[item.key]
            const visibleInView = updates.filter((u) => u.lifecycle !== 'past').length
            const badgeText =
              active && (hasAnyActiveFilter || filters.scope === 'focused') && visibleInView !== totalVal
                ? `${visibleInView} of ${totalVal}`
                : null
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setSection(item.key)}
                aria-current={active ? 'page' : undefined}
                className={`w-full min-h-[42px] flex items-center justify-between px-3 py-2 rounded-xl text-[13.5px] font-medium transition-[background-color,border-color,color,box-shadow] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer ${
                  active
                    ? 'glass-card text-[#111827]'
                    : 'border border-transparent text-[#334155] hover:bg-white/60 hover:text-[#111827]'
                }`}
              >
                <span className="flex items-center gap-2.5 truncate">
                  <Icon className="w-4 h-4 shrink-0 text-[#475569]" aria-hidden="true" />
                  <span className="truncate">{item.label}</span>
                </span>

                <span className="flex items-center gap-1.5 shrink-0">
                  <span
                    className={`min-w-[24px] h-[22px] px-1.5 rounded-md font-mono text-[12px] flex items-center justify-center ${
                      active ? 'bg-[#E5EDF5] text-[#111827] font-semibold' : 'bg-[#E9EFF6] text-[#475569]'
                    }`}
                  >
                    {badgeText ?? <CountUp value={totalVal} />}
                  </span>
                  {active && <ChevronRight className="w-3.5 h-3.5 text-[#475569]" aria-hidden="true" />}
                </span>
              </button>
            )
          })}
        </nav>
      </div>

      {/* Today Analog Clock Card (default) or Compact Summary */}
      {showAnalogClock ? (
        <AnalogClockCard
          timezone={timezone}
          overdueCount={counts.overdue}
          dueTodayCount={counts.due_today}
          urgentCount={counts.urgent}
          onFilterOverdue={() => {
            setSection('academic')
            updateFilters({ scope: 'focused', selectedDate: null, urgentOnly: false })
          }}
          onFilterToday={() => {
            const todayIso = new Intl.DateTimeFormat('en-CA', {
              timeZone: timezone,
              year: 'numeric',
              month: '2-digit',
              day: '2-digit',
            }).format(new Date())
            updateFilters({ selectedDate: todayIso })
          }}
          onFilterUrgent={() => {
            updateFilters({ urgentOnly: true })
          }}
        />
      ) : (
        <TodaySummaryCard
          timezone={timezone}
          overdueCount={counts.overdue}
          dueTodayCount={counts.due_today}
          urgentCount={counts.urgent}
          onFilterOverdue={() => {
            setSection('academic')
            updateFilters({ scope: 'focused', selectedDate: null, urgentOnly: false })
          }}
          onFilterToday={() => {
            const todayIso = new Intl.DateTimeFormat('en-CA', {
              timeZone: timezone,
              year: 'numeric',
              month: '2-digit',
              day: '2-digit',
            }).format(new Date())
            updateFilters({ selectedDate: todayIso })
          }}
          onFilterUrgent={() => {
            updateFilters({ urgentOnly: true })
          }}
        />
      )}

      {/* Interactive Mini Calendar */}
      <MiniCalendarCard
        timezone={timezone}
        selectedDate={filters.selectedDate}
        dateMeta={counts.date_meta}
        undatedCount={counts.undated}
        onSelectDate={(iso) => updateFilters({ selectedDate: iso })}
      />
    </div>
  )

  return (
    <div className="min-h-screen w-full overflow-x-hidden p-2 pb-20 min-[900px]:h-dvh min-[900px]:overflow-hidden min-[900px]:p-3 min-[900px]:flex min-[900px]:items-stretch">
      {/* Main Glass Shell */}
      <div className="w-full min-w-0 min-[900px]:h-full overflow-hidden rounded-[24px] glass-shell p-2.5 sm:p-3.5 flex flex-col min-[900px]:flex-row gap-3.5">
        {/* Slim 62px Utility Icon Rail (>=900px) — no duplicate section nav */}
        <aside
          aria-label="Workspace utilities"
          className="hidden min-[900px]:flex flex-col items-center justify-between w-[62px] shrink-0 rounded-[20px] glass-card py-3 h-full"
        >
          <div className="flex flex-col items-center gap-2.5">
            <button
              type="button"
              title="Planner view"
              aria-label="Planner view"
              onClick={() => setFocusMode(false)}
              className={`w-10 h-10 rounded-xl flex items-center justify-center transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer ${
                !focusMode
                  ? 'bg-[#111827] text-white shadow-xs'
                  : 'text-[#475569] hover:bg-[#EEF2F6] hover:text-[#111827]'
              }`}
            >
              <CalendarRange className="w-[18px] h-[18px]" />
            </button>

            <button
              type="button"
              title="Sync Telegram group now"
              aria-label="Sync Telegram group now"
              onClick={handleSyncNow}
              className="w-10 h-10 rounded-xl flex items-center justify-center text-[#475569] hover:bg-[#EEF2F6] hover:text-[#111827] transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
            >
              <RefreshCw className={`w-[18px] h-[18px] ${isSyncBusy ? 'animate-spin' : ''}`} />
            </button>

            <button
              type="button"
              title="Quick search (⌘K)"
              aria-label="Open quick search"
              onClick={() => setPaletteOpen(true)}
              className="w-10 h-10 rounded-xl flex items-center justify-center text-[#475569] hover:bg-[#EEF2F6] hover:text-[#111827] transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
            >
              <Search className="w-[18px] h-[18px]" />
            </button>

            <button
              type="button"
              title="Connections & Group chats"
              aria-label="Manage Telegram & Gemini connections"
              onClick={() => setConnectionsOpen(true)}
              className={`relative w-10 h-10 rounded-xl flex items-center justify-center transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer ${
                needsSetup
                  ? 'bg-[#FEF3C7] text-[#B45309]'
                  : 'text-[#475569] hover:bg-[#EEF2F6] hover:text-[#111827]'
              }`}
            >
              <Link2 className="w-[18px] h-[18px]" />
              {needsSetup && (
                <span className="absolute top-2 right-2 w-2 h-2 rounded-full bg-[#D97706]" />
              )}
            </button>
          </div>

          <button
            type="button"
            title="Settings"
            aria-label="Open settings"
            onClick={() => setSettingsOpen(true)}
            className="w-10 h-10 rounded-xl flex items-center justify-center text-[#475569] hover:bg-[#EEF2F6] hover:text-[#111827] transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
          >
            <Settings className="w-[18px] h-[18px]" />
          </button>
        </aside>

        {/* Desktop Planner Sidebar (>=900px, hidden in Focus mode) */}
        {!focusMode && (
          <aside className="hidden min-[900px]:flex w-[300px] shrink-0 flex-col px-1 py-0.5 h-full overflow-y-auto">
            {plannerPanel}
          </aside>
        )}

        {/* Mobile (<900px) Collapsible Top Sheet */}
        {!focusMode && (
          <div className="min-[900px]:hidden">
            <button
              type="button"
              aria-expanded={mobilePlannerOpen}
              onClick={() => setMobilePlannerOpen((v) => !v)}
              className="w-full min-h-[44px] rounded-xl glass-card px-3.5 py-2 flex items-center justify-between text-[13.5px] font-medium text-[#111827] cursor-pointer"
            >
              <span className="inline-flex items-center gap-2">
                <Calendar className="w-4 h-4 text-[#475569]" />
                <span>
                  {statusInfo?.group_title || "Batch '26"} · {counts.overdue} overdue · {counts.due_today} today
                </span>
              </span>
              <ChevronDown
                className={`w-4 h-4 text-[#475569] transition-transform ${
                  mobilePlannerOpen ? 'rotate-180' : ''
                }`}
              />
            </button>

            {mobilePlannerOpen && (
              <div className="mt-2 rounded-[20px] glass-panel p-3">
                {plannerPanel}
              </div>
            )}
          </div>
        )}

        {/* Main Frosted Workspace */}
        <main className="flex-1 w-full min-w-0 min-[900px]:h-full min-[900px]:min-h-0 overflow-hidden rounded-[24px] glass-panel p-3.5 sm:p-5 lg:p-6 flex flex-col">
          {/* Header Row */}
          <header className="shrink-0 flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4 border-b border-[#E2E8F0]">
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-[20px] font-semibold tracking-tight text-[#111827]">
                  {focusMode ? 'Focus Mode · Overdue & Today' : currentMeta.label}
                </h1>
              </div>
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[12.5px] text-[#475569] mt-0.5">
                <span>
                  {focusMode
                    ? 'Distraction-free view showing only Overdue and Today'
                    : currentMeta.subtitle}
                </span>
                {statusInfo && (
                  <span className="font-mono text-[12px] text-[#334155]">
                    ·{' '}
                    {statusInfo.last_synced_at
                      ? `Synced ${formatRelativeAge(statusInfo.last_synced_at)}`
                      : statusInfo.last_sync_status}
                    {statusInfo.new_since_last_visit > 0 && ` · ${statusInfo.new_since_last_visit} new`}
                  </span>
                )}
              </div>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setConnectionsOpen(true)}
                className={`min-h-[40px] inline-flex items-center gap-1.5 rounded-xl border px-3 py-2 text-[12.5px] font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer ${
                  needsSetup
                    ? 'bg-[#FFFBEB] border-[#F59E0B]/70 text-[#B45309] hover:bg-[#FEF3C7]'
                    : 'bg-white/90 border-[#CBD5E1] text-[#334155] hover:text-[#111827] hover:bg-white'
                }`}
              >
                <Link2 className="w-3.5 h-3.5" aria-hidden="true" />
                <span>
                  {needsSetup
                    ? 'Connect setup'
                    : enabledGroupsCount === 1
                      ? '1 group'
                      : `${enabledGroupsCount} groups`}
                </span>
              </button>

              <button
                type="button"
                disabled={isSyncBusy}
                onClick={handleSyncNow}
                className="min-h-[40px] inline-flex items-center gap-1.5 rounded-xl bg-[#111827] px-3.5 py-2 text-[13px] font-medium text-white hover:bg-[#1E293B] active:scale-[0.97] disabled:opacity-60 transition-[background-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isSyncBusy ? 'animate-spin' : ''}`} aria-hidden="true" />
                {activeSyncJobStatus === 'queued'
                  ? 'Queued…'
                  : isSyncBusy
                    ? 'Syncing…'
                    : 'Sync now'}
              </button>

              <button
                type="button"
                aria-label="Open settings"
                onClick={() => setSettingsOpen(true)}
                className="w-10 h-10 rounded-xl bg-white/90 border border-[#CBD5E1] text-[#334155] hover:text-[#111827] hover:bg-white active:scale-95 flex items-center justify-center transition-[background-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
              >
                <Settings className="w-4 h-4" />
              </button>
            </div>
          </header>

          {(activeSyncJobStatus === 'queued' || activeSyncJobStatus === 'running') && (
            <div
              role="status"
              className="mt-3 rounded-xl bg-[#EFF6FF] border border-[#BFDBFE] px-3.5 py-2 text-[12.5px] font-medium text-[#1D4ED8] flex items-center gap-2"
            >
              <RefreshCw className="w-3.5 h-3.5 animate-spin shrink-0" aria-hidden="true" />
              <span>
                {activeSyncJobStatus === 'queued'
                  ? 'Sync queued — waiting for worker…'
                  : 'Sync running in background — fetching latest group messages…'}
              </span>
            </div>
          )}

          {(statusInfo?.telegram_status === 'needs_reauth' || activeSyncJobStatus === 'needs_reauth') && (
            <div
              role="alert"
              className="mt-3 rounded-xl bg-[#FEF2F2] border border-[#FECACA] px-3.5 py-2.5 text-[13px] text-[#991B1B] flex items-center justify-between gap-2"
            >
              <span>
                Telegram session expired or was revoked. Reconnect Telegram in Connections to resume sync.
              </span>
              <button
                type="button"
                onClick={() => setConnectionsOpen(true)}
                className="shrink-0 rounded-lg bg-white border border-[#FCA5A5] px-2.5 py-1 text-[12px] font-medium text-[#991B1B] hover:bg-[#FEE2E2] cursor-pointer"
              >
                Reconnect Telegram
              </button>
            </div>
          )}

          {(activeSyncJobStatus === 'quota_reached' || (statusInfo && statusInfo.gemini_quota_pct >= 100)) && (
            <div
              role="status"
              className="mt-3 rounded-xl bg-[#FFFBEB] border border-[#F59E0B]/70 px-3.5 py-2.5 text-[12.5px] font-medium text-[#B45309] flex items-center gap-2"
            >
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                Daily Gemini quota reached ({statusInfo?.gemini_quota_pct ?? 100}% used). Sync paused until tomorrow.
              </span>
            </div>
          )}

          {statusInfo?.last_error &&
            statusInfo?.telegram_status !== 'needs_reauth' &&
            activeSyncJobStatus !== 'needs_reauth' &&
            activeSyncJobStatus !== 'quota_reached' && (
              <div
                role="alert"
                className="mt-3 rounded-xl bg-[#FEF2F2] border border-[#FECACA] px-3.5 py-2.5 text-[13px] text-[#991B1B] flex items-center justify-between gap-2"
              >
                <span>Last sync failed: {statusInfo.last_error}</span>
                <button
                  type="button"
                  onClick={handleSyncNow}
                  className="shrink-0 rounded-lg bg-white border border-[#FCA5A5] px-2.5 py-1 text-[12px] font-medium text-[#991B1B] hover:bg-[#FEE2E2] cursor-pointer"
                >
                  Retry
                </button>
              </div>
            )}

          {statusInfo && statusInfo.gemini_quota_pct >= 80 && statusInfo.gemini_quota_pct < 100 && activeSyncJobStatus !== 'quota_reached' && (
            <div
              role="status"
              className="mt-3 rounded-xl bg-[#FFFBEB] border border-[#F59E0B]/60 px-3.5 py-2 text-[12.5px] font-medium text-[#B45309] flex items-center gap-2"
            >
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                Gemini free tier: {statusInfo.gemini_quota_pct}% used today ({statusInfo.requests_today}/
                {statusInfo.gemini_daily_limit} requests)
              </span>
            </div>
          )}

          {fetchError && (
            <div
              role="alert"
              className="mt-3 rounded-xl bg-[#FEF2F2] border border-[#FECACA] px-3.5 py-2.5 text-[13px] text-[#991B1B] flex items-center justify-between"
            >
              <span>{fetchError}</span>
              <button
                type="button"
                onClick={fetchData}
                className="rounded-lg bg-white border border-[#FCA5A5] px-2.5 py-1 text-[12px] font-medium cursor-pointer"
              >
                Retry
              </button>
            </div>
          )}

          {needsSetup && !focusMode && (
            <div className="shrink-0 mt-3 rounded-xl bg-[#F0F7FF] border border-[#BFDBFE] px-3.5 py-2.5 text-[12.5px] text-[#1E3A8A] flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong>Finish setup:</strong> add your Gemini API key, connect your Telegram account,
                and pick group chats to sync live updates.
              </span>
              <button
                type="button"
                onClick={() => setConnectionsOpen(true)}
                className="shrink-0 rounded-lg bg-[#111827] px-3 py-1.5 text-[12px] font-medium text-white hover:bg-[#1E293B] cursor-pointer"
              >
                Open Connections
              </button>
            </div>
          )}

          {/* Filters & Quick Add */}
          {!focusMode && (
            <div className="shrink-0 mt-4 space-y-3">
              <FilterBar
                filters={filters}
                availableSubjects={counts.subjects}
                availableSenders={counts.senders}
                availableGroups={statusInfo?.monitored_groups || []}
                searchRef={searchRef}
                onChange={updateFilters}
                onClearAll={clearAllFilters}
              />
              <QuickAddInput timezone={timezone} onAddPersonalTodo={handleAddPersonalTodo} />
            </div>
          )}

          {/* Undo / Status Toast */}
          <AnimatePresence>
            {toast && (
              <motion.div
                role="status"
                initial={reduced ? { opacity: 1 } : { opacity: 0, y: -6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={reduced ? { opacity: 0 } : { opacity: 0, y: -6 }}
                transition={{ duration: 0.16, ease: EASE_OUT_EXPO }}
                className="mt-3 rounded-xl bg-[#1E293B] text-white px-3.5 py-2.5 text-[13px] flex items-center justify-between gap-3"
              >
                <span>{toast.message}</span>
                <div className="flex items-center gap-2 shrink-0">
                  {toast.onUndo && (
                    <button
                      type="button"
                      onClick={async () => {
                        const fn = toast.onUndo
                        setToast(null)
                        if (fn) await fn()
                      }}
                      className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1 text-[12px] font-semibold text-[#111827] hover:bg-[#E2E8F0] cursor-pointer"
                    >
                      <RotateCcw className="w-3 h-3" />
                      Undo
                    </button>
                  )}
                  <button
                    type="button"
                    aria-label="Close notification"
                    onClick={() => setToast(null)}
                    className="text-[#CBD5E1] hover:text-white px-1 cursor-pointer"
                  >
                    ×
                  </button>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          {/* Time-based Groups */}
          <div className="mt-4 space-y-5 flex-1 min-[900px]:min-h-0 min-[900px]:overflow-y-auto min-[900px]:pr-1.5 min-[900px]:pb-14">
            {loading ? (
              <div className="space-y-2.5" aria-busy="true" aria-label="Loading updates">
                {[1, 2, 3, 4].map((n) => (
                  <div
                    key={n}
                    className="h-12 rounded-xl bg-white/80 border border-[#E2E8F0] animate-pulse"
                  />
                ))}
              </div>
            ) : grouped.length === 0 ? (
              <div className="rounded-[20px] glass-card p-8 text-center space-y-2.5">
                <p className="text-[15px] font-semibold text-[#111827]">
                  {hasAnyActiveFilter
                    ? 'No updates match these filters'
                    : focusMode
                      ? 'Nothing overdue or due today'
                      : filters.scope === 'focused'
                        ? "That's everything for the next 7 days."
                        : 'No updates here yet'}
                </p>
                <div className="pt-1 flex flex-wrap justify-center gap-2">
                  {hasAnyActiveFilter && (
                    <button
                      type="button"
                      onClick={clearAllFilters}
                      className="min-h-[38px] rounded-xl border border-[#CBD5E1] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
                    >
                      Clear filters
                    </button>
                  )}
                  {!focusMode && filters.scope === 'focused' && counts.undated > 0 && (
                    <button
                      type="button"
                      onClick={() => updateFilters({ scope: 'all' })}
                      className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl border border-[#CBD5E1] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
                    >
                      <span>{counts.undated} undated items</span>
                      <ArrowRight className="w-3.5 h-3.5" />
                    </button>
                  )}
                  {focusMode && (
                    <button
                      type="button"
                      onClick={() => setFocusMode(false)}
                      className="min-h-[38px] rounded-xl border border-[#CBD5E1] bg-white px-3.5 py-1.5 text-[12.5px] font-medium text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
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
                        className={`flex items-center gap-2 text-[13.5px] font-semibold cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 rounded-lg px-1 py-0.5 ${
                          group.isAmber ? 'text-[#B45309]' : 'text-[#1E293B]'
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
                              : 'bg-white/90 border border-[#DCE5EE] text-[#334155]'
                          }`}
                        >
                          {group.items.length}
                        </span>
                      </button>

                      {group.key === 'overdue' && counts.old_overdue_count > 0 && (
                        <button
                          type="button"
                          onClick={handleDismissOldOverdue}
                          className="min-h-[32px] inline-flex items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white/90 px-2.5 py-1 text-[12px] font-medium text-[#475569] hover:text-[#991B1B] hover:border-[#FECACA] hover:bg-[#FEF2F2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          Dismiss old overdue (14d+)
                        </button>
                      )}

                      {group.key === 'past' && isOpen && (
                        <button
                          type="button"
                          onClick={handleClearPast}
                          className="min-h-[32px] inline-flex items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white/90 px-2.5 py-1 text-[12px] font-medium text-[#475569] hover:text-[#991B1B] hover:border-[#FECACA] hover:bg-[#FEF2F2] cursor-pointer"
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
                            className="w-full min-h-[38px] rounded-xl border border-dashed border-[#CBD5E1] bg-white/70 text-[12.5px] font-medium text-[#334155] hover:bg-white hover:text-[#111827] cursor-pointer"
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

      {/* Floating Bottom-Right Stacked Utility Buttons (Focus Mode + Command Palette) */}
      <div className="fixed bottom-18 min-[900px]:bottom-7 right-4 sm:right-6 min-[900px]:right-7 z-30 flex flex-col gap-2">
        <button
          type="button"
          title={focusMode ? 'Exit focus mode' : 'Focus mode (Overdue + Today only)'}
          aria-label={focusMode ? 'Exit focus mode' : 'Toggle focus mode'}
          aria-pressed={focusMode}
          onClick={() => setFocusMode((v) => !v)}
          className={`w-11 h-11 rounded-2xl glass-card flex items-center justify-center transition-transform duration-150 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer ${
            focusMode ? 'bg-[#111827] text-white' : 'text-[#334155] hover:text-[#111827]'
          }`}
        >
          {focusMode ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}
        </button>

        <button
          type="button"
          title="Quick search & commands (⌘K)"
          aria-label="Open command palette"
          onClick={() => setPaletteOpen(true)}
          className="w-11 h-11 rounded-2xl glass-card flex items-center justify-center text-[#334155] hover:text-[#111827] transition-transform duration-150 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer"
        >
          <Search className="w-4 h-4" />
        </button>
      </div>

      {/* Mobile (<900px) Bottom Utility Bar (mirrors slim rail) */}
      <nav
        aria-label="Mobile utility bar"
        className="min-[900px]:hidden fixed bottom-0 inset-x-0 z-40 glass-card border-t border-[#DCE5EE] px-2 py-1.5 flex items-center justify-around"
      >
        <button
          type="button"
          onClick={() => {
            setFocusMode(false)
            setMobilePlannerOpen((v) => !v)
          }}
          className={`min-h-[44px] px-3 py-1 rounded-xl flex flex-col items-center justify-center gap-0.5 text-[12px] font-medium cursor-pointer ${
            !focusMode ? 'bg-[#EEF2F6] text-[#111827] font-semibold' : 'text-[#475569]'
          }`}
        >
          <CalendarRange className="w-4 h-4" aria-hidden="true" />
          <span>Planner</span>
        </button>
        <button
          type="button"
          onClick={handleSyncNow}
          className="min-h-[44px] px-3 py-1 rounded-xl flex flex-col items-center justify-center gap-0.5 text-[12px] font-medium text-[#475569] cursor-pointer"
        >
          <RefreshCw className={`w-4 h-4 ${isSyncBusy ? 'animate-spin' : ''}`} aria-hidden="true" />
          <span>Sync</span>
        </button>
        <button
          type="button"
          onClick={() => setPaletteOpen(true)}
          className="min-h-[44px] px-3 py-1 rounded-xl flex flex-col items-center justify-center gap-0.5 text-[12px] font-medium text-[#475569] cursor-pointer"
        >
          <Search className="w-4 h-4" aria-hidden="true" />
          <span>Search</span>
        </button>
        <button
          type="button"
          onClick={() => setConnectionsOpen(true)}
          className={`min-h-[44px] px-3 py-1 rounded-xl flex flex-col items-center justify-center gap-0.5 text-[12px] font-medium cursor-pointer ${
            needsSetup ? 'text-[#B45309]' : 'text-[#475569]'
          }`}
        >
          <Link2 className="w-4 h-4" aria-hidden="true" />
          <span>Connect</span>
        </button>
        <button
          type="button"
          onClick={() => setSettingsOpen(true)}
          className="min-h-[44px] px-3 py-1 rounded-xl flex flex-col items-center justify-center gap-0.5 text-[12px] font-medium text-[#475569] cursor-pointer"
        >
          <Settings className="w-4 h-4" aria-hidden="true" />
          <span>Settings</span>
        </button>
      </nav>

      <ConnectionsModal
        open={connectionsOpen}
        statusInfo={statusInfo}
        onClose={() => setConnectionsOpen(false)}
        onUpdated={fetchData}
        onSyncNow={handleSyncNow}
      />

      <CommandPalette
        open={paletteOpen}
        updates={updates}
        onClose={() => setPaletteOpen(false)}
        onSelectSection={(sec) => {
          setFocusMode(false)
          setSection(sec)
        }}
        onSelectItem={(it) => {
          setFocusMode(false)
          setSection(it.section)
          updateFilters({ q: it.title, scope: 'all' })
        }}
        onSyncNow={handleSyncNow}
        onToggleFocusMode={() => setFocusMode((v) => !v)}
        onOpenSettings={() => setSettingsOpen(true)}
      />

      <SettingsDrawer
        open={settingsOpen}
        statusInfo={statusInfo}
        showAnalogClock={showAnalogClock}
        onToggleAnalogClock={(next) => {
          setShowAnalogClock(next)
          localStorage.setItem(CLOCK_PREF_KEY, JSON.stringify(next))
        }}
        onOpenConnections={() => setConnectionsOpen(true)}
        onLogout={handleLogout}
        onAccountDeleted={handleLogout}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  )
}
