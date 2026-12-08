import { useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  Check,
  CheckCircle2,
  ExternalLink,
  Key,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import {
  type LocalWorkspace,
  maskPhone,
  maskSecret,
} from '../lib/localStore'
import type { MonitoredGroup, StatusInfo, TelegramDialogItem } from '../types'

interface ConnectionsModalProps {
  open: boolean
  initialTab?: 'telegram' | 'gemini' | 'groups'
  workspace: LocalWorkspace
  statusInfo: StatusInfo | null
  onClose: () => void
  onUpdateWorkspace: (updater: (prev: LocalWorkspace) => LocalWorkspace) => LocalWorkspace
  onSyncNow: (overrideWorkspace?: LocalWorkspace) => Promise<void>
}

type TabId = 'telegram' | 'gemini' | 'groups'

/* ------------------------------------------------------------------ */
/* Shared styling + tiny presentational helpers (same theme tokens)    */
/* ------------------------------------------------------------------ */

const inputCls =
  'min-h-[42px] w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3.5 py-2 text-sm text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none transition focus:border-[var(--theme-accent)] focus:ring-2 focus:ring-[var(--theme-accent)]/20'

const dangerBtnCls =
  'inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--theme-danger-ink)] transition hover:bg-[var(--theme-danger-bg)] cursor-pointer'

function Field({
  label,
  hint,
  children,
}: {
  label: string
  hint?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <label className="block">
      <span className="mb-1.5 block text-xs font-medium text-[var(--theme-ink-body)]">{label}</span>
      {children}
      {hint && <span className="mt-1.5 block text-xs text-[var(--theme-ink-subtle)]">{hint}</span>}
    </label>
  )
}

function HelpLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="inline-flex items-center gap-1 text-xs font-medium text-[var(--theme-accent-mid)] underline-offset-2 hover:underline"
    >
      {children}
      <ExternalLink className="h-3 w-3" aria-hidden="true" />
    </a>
  )
}

function Banner({ kind, children }: { kind: 'error' | 'success'; children: React.ReactNode }) {
  const isError = kind === 'error'
  const Icon = isError ? AlertCircle : CheckCircle2
  return (
    <div
      role={isError ? 'alert' : 'status'}
      className={`flex items-start gap-2.5 rounded-xl px-3.5 py-2.5 text-xs leading-relaxed ${
        isError
          ? 'bg-[var(--theme-danger-bg)] text-[var(--theme-danger-ink)]'
          : 'bg-[var(--theme-badge-bg)] text-[var(--theme-accent-mid)]'
      }`}
    >
      <Icon className="mt-px h-4 w-4 shrink-0" aria-hidden="true" />
      <span className="min-w-0 break-words">{children}</span>
    </div>
  )
}

function StatusCard({
  icon,
  connected,
  title,
  subtitle,
  action,
}: {
  icon: React.ReactNode
  connected: boolean
  title: string
  subtitle?: string
  action?: React.ReactNode
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-2xl border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] p-3.5">
      <div
        className={`relative flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ${
          connected
            ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
            : 'bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-subtle)] border border-[var(--theme-border)]'
        }`}
      >
        {icon}
        {connected && (
          <span className="absolute -right-1 -top-1 flex h-4 w-4 items-center justify-center rounded-full border-2 border-[var(--theme-surface-soft)] bg-[var(--theme-accent-light)] text-[var(--theme-accent-ink)]">
            <Check className="h-2.5 w-2.5" strokeWidth={3} />
          </span>
        )}
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-semibold text-[var(--theme-ink)]">{title}</p>
        {subtitle && <p className="truncate text-xs text-[var(--theme-ink-subtle)]">{subtitle}</p>}
      </div>
      {action}
    </div>
  )
}

function Stepper({ step }: { step: 'idle' | 'awaiting_code' | 'awaiting_password' }) {
  const steps = [
    { id: 'idle', label: 'Credentials' },
    { id: 'awaiting_code', label: 'Login code' },
    { id: 'awaiting_password', label: '2FA' },
  ]
  const current = steps.findIndex((s) => s.id === step)
  return (
    <ol className="flex items-center gap-2" aria-label="Telegram sign-in progress">
      {steps.map((s, i) => {
        const done = i < current
        const active = i === current
        return (
          <li key={s.id} className="flex flex-1 items-center gap-2 last:flex-none">
            <span
              aria-current={active ? 'step' : undefined}
              className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold tabular-nums transition ${
                done || active
                  ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
                  : 'border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-subtle)]'
              }`}
            >
              {done ? <Check className="h-3 w-3" strokeWidth={3} /> : i + 1}
            </span>
            <span
              className={`text-xs ${
                active ? 'font-semibold text-[var(--theme-ink)]' : 'text-[var(--theme-ink-subtle)]'
              }`}
            >
              {s.label}
            </span>
            {i < steps.length - 1 && (
              <span
                className={`h-px flex-1 ${
                  done ? 'bg-[var(--theme-accent)]' : 'bg-[var(--theme-border-subtle)]'
                }`}
                aria-hidden="true"
              />
            )}
          </li>
        )
      })}
    </ol>
  )
}

function Checkbox({ checked }: { checked: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={`flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-md border transition ${
        checked
          ? 'border-[var(--theme-accent)] bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
          : 'border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)]'
      }`}
    >
      {checked && <Check className="h-3 w-3" strokeWidth={3} />}
    </span>
  )
}

/* ------------------------------------------------------------------ */
/* Component                                                           */
/* ------------------------------------------------------------------ */

export function ConnectionsModal({
  open,
  initialTab = 'telegram',
  workspace,
  statusInfo,
  onClose,
  onUpdateWorkspace,
  onSyncNow,
}: ConnectionsModalProps) {
  const [tab, setTab] = useState<TabId>(initialTab)

  // Telegram credentials + OTP state
  const [apiId, setApiId] = useState('')
  const [apiHash, setApiHash] = useState('')
  const [phone, setPhone] = useState('')
  const [tgStep, setTgStep] = useState<'idle' | 'awaiting_code' | 'awaiting_password'>('idle')
  const [phoneCodeHash, setPhoneCodeHash] = useState('')
  const [tempSession, setTempSession] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [showManualSession, setShowManualSession] = useState(false)
  const [manualSessionString, setManualSessionString] = useState('')
  const [manualDisplayName, setManualDisplayName] = useState('')
  const [tgBusy, setTgBusy] = useState(false)
  const [tgMsg, setTgMsg] = useState<string | null>(null)
  const [tgErr, setTgErr] = useState<string | null>(null)

  // Gemini state
  const [geminiKey, setGeminiKey] = useState('')
  const [geminiMsg, setGeminiMsg] = useState<string | null>(null)
  const [geminiErr, setGeminiErr] = useState<string | null>(null)

  // Groups state
  const [dialogs, setDialogs] = useState<TelegramDialogItem[]>([])
  const [dialogsLoading, setDialogsLoading] = useState(false)
  const [selectedChats, setSelectedChats] = useState<Map<string, string>>(new Map())
  const [manualChatId, setManualChatId] = useState('')
  const [manualTitle, setManualTitle] = useState('')
  const [groupsSaving, setGroupsSaving] = useState(false)
  const [groupsMsg, setGroupsMsg] = useState<string | null>(null)
  const [groupsErr, setGroupsErr] = useState<string | null>(null)
  const [groupFilter, setGroupFilter] = useState('')

  const telegramConnected = Boolean(
    workspace.telegram.apiId && workspace.telegram.apiHash && workspace.telegram.sessionString
  )
  const geminiConfigured = Boolean(workspace.geminiApiKey.trim())

  useEffect(() => {
    if (!open) return
    setTab(initialTab)
    setTgMsg(null)
    setTgErr(null)
    setGeminiMsg(null)
    setGeminiErr(null)
    setGroupsMsg(null)
    setGroupsErr(null)

    if (workspace.telegram.apiId) {
      setApiId(String(workspace.telegram.apiId))
    }
    if (workspace.telegram.apiHash) {
      setApiHash(workspace.telegram.apiHash)
    }

    const nextSelected = new Map<string, string>()
    for (const g of workspace.groups) {
      if (g.enabled) {
        nextSelected.set(g.chat_id, g.title)
      }
    }
    setSelectedChats(nextSelected)
  }, [open, initialTab, workspace.groups, workspace.telegram.apiId, workspace.telegram.apiHash])

  useEffect(() => {
    if (!open) return
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleEsc)
    return () => window.removeEventListener('keydown', handleEsc)
  }, [open, onClose])

  const savedByChatId = useMemo(
    () => new Map(workspace.groups.map((g) => [g.chat_id, g])),
    [workspace.groups]
  )
  const dialogChatIds = useMemo(() => new Set(dialogs.map((d) => d.chat_id)), [dialogs])
  const extraSelected = useMemo(
    () => Array.from(selectedChats.entries()).filter(([chatId]) => !dialogChatIds.has(chatId)),
    [selectedChats, dialogChatIds]
  )
  const filteredDialogs = useMemo(() => {
    const q = groupFilter.trim().toLowerCase()
    if (!q) return dialogs
    return dialogs.filter(
      (d) =>
        d.title.toLowerCase().includes(q) ||
        (d.username || '').toLowerCase().includes(q) ||
        d.chat_id.toLowerCase().includes(q)
    )
  }, [dialogs, groupFilter])

  if (!open) return null

  /* ---------------------------- handlers --------------------------- */

  async function handleStartTelegramLogin(e: React.FormEvent) {
    e.preventDefault()
    const parsedApiId = Number(apiId.trim())
    if (!Number.isInteger(parsedApiId) || parsedApiId <= 0 || !apiHash.trim() || !phone.trim()) {
      setTgErr('Enter your Telegram API ID, API Hash, and phone number (with country code).')
      return
    }

    setTgBusy(true)
    setTgErr(null)
    setTgMsg(null)
    try {
      const res = await fetch('/api/telegram/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_id: parsedApiId,
          api_hash: apiHash.trim(),
          phone: phone.trim(),
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || data.message || 'Could not send Telegram verification code')
      }
      setPhoneCodeHash(data.phone_code_hash || '')
      setTempSession(data.temp_session || '')
      setTgStep('awaiting_code')
      setCode('')
      setPassword('')
      setTgMsg('Code sent to your Telegram app.')
    } catch (err) {
      setTgErr(err instanceof Error ? err.message : 'Failed to start Telegram login')
    } finally {
      setTgBusy(false)
    }
  }

  async function handleVerifyTelegramLogin(e: React.FormEvent) {
    e.preventDefault()
    const parsedApiId = Number(apiId.trim())
    if (tgStep === 'awaiting_code' && !code.trim()) {
      setTgErr('Enter the code from Telegram.')
      return
    }
    if (tgStep === 'awaiting_password' && !password) {
      setTgErr('Enter your 2FA Telegram password.')
      return
    }

    setTgBusy(true)
    setTgErr(null)
    setTgMsg(null)
    try {
      const res = await fetch('/api/telegram/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_id: parsedApiId,
          api_hash: apiHash.trim(),
          phone: phone.trim(),
          phone_code_hash: phoneCodeHash,
          temp_session: tempSession,
          code: code.trim(),
          password,
          step: tgStep,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || data.message || 'Telegram verification failed')
      }

      if (data.status === 'password_required') {
        if (data.temp_session) setTempSession(data.temp_session)
        setTgStep('awaiting_password')
        setTgMsg('Two-step verification is on.')
        return
      }

      const displayName = (data.display_name || 'Telegram Account').trim()
      const sessionString = String(data.session_string || '').trim()
      if (!sessionString) {
        throw new Error('Telegram login succeeded but returned no session string.')
      }

      onUpdateWorkspace((prev) => ({
        ...prev,
        telegram: {
          apiId: parsedApiId,
          apiHash: apiHash.trim(),
          sessionString,
          phoneHint: maskPhone(phone.trim()),
          displayName,
        },
        lastError: '',
      }))

      setTgStep('idle')
      setPhoneCodeHash('')
      setTempSession('')
      setCode('')
      setPassword('')
      setTgMsg(`Connected as ${displayName}.`)
    } catch (err) {
      setTgErr(err instanceof Error ? err.message : 'Verification failed')
    } finally {
      setTgBusy(false)
    }
  }

  function handleSaveManualSession(e: React.FormEvent) {
    e.preventDefault()
    const parsedApiId = Number(apiId.trim())
    if (
      !Number.isInteger(parsedApiId) ||
      parsedApiId <= 0 ||
      !apiHash.trim() ||
      !manualSessionString.trim()
    ) {
      setTgErr('Enter API ID, API Hash, and a Telethon StringSession.')
      return
    }
    setTgErr(null)
    const label = manualDisplayName.trim() || 'Telegram Session'
    onUpdateWorkspace((prev) => ({
      ...prev,
      telegram: {
        apiId: parsedApiId,
        apiHash: apiHash.trim(),
        sessionString: manualSessionString.trim(),
        phoneHint: phone.trim() ? maskPhone(phone.trim()) : prev.telegram.phoneHint,
        displayName: label,
      },
      lastError: '',
    }))
    setManualSessionString('')
    setShowManualSession(false)
    setTgMsg(`Saved ${label}.`)
  }

  function handleDisconnectTelegram() {
    onUpdateWorkspace((prev) => ({
      ...prev,
      telegram: {
        ...prev.telegram,
        sessionString: '',
        phoneHint: '',
        displayName: '',
      },
    }))
    setDialogs([])
    setTgStep('idle')
    setPhoneCodeHash('')
    setTempSession('')
    setTgMsg('Disconnected.')
    setTgErr(null)
  }

  function handleSaveGeminiKey(e: React.FormEvent) {
    e.preventDefault()
    const cleaned = geminiKey.trim()
    if (!cleaned) {
      setGeminiErr('Paste your Gemini API key first.')
      return
    }
    setGeminiErr(null)
    onUpdateWorkspace((prev) => ({
      ...prev,
      geminiApiKey: cleaned,
      lastError: '',
    }))
    setGeminiKey('')
    setGeminiMsg('Key saved.')
  }

  function handleClearGeminiKey() {
    onUpdateWorkspace((prev) => ({
      ...prev,
      geminiApiKey: '',
      lastError: '',
      lastSyncStatus: 'Gemini key cleared',
    }))
    setGeminiKey('')
    setGeminiErr(null)
    setGeminiMsg('Key cleared.')
  }

  async function handleLoadDialogs() {
    if (!telegramConnected) {
      setGroupsErr('Connect Telegram first to load your chats automatically, or add a group manually below.')
      return
    }
    setDialogsLoading(true)
    setGroupsErr(null)
    setGroupsMsg(null)
    try {
      const res = await fetch('/api/telegram/dialogs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_id: workspace.telegram.apiId,
          api_hash: workspace.telegram.apiHash,
          session_string: workspace.telegram.sessionString,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        throw new Error(data.detail || data.message || 'Failed to load your Telegram groups')
      }
      const items: TelegramDialogItem[] = data.dialogs || []
      setDialogs(items)
      if (items.length === 0) {
        setGroupsMsg('No group or channel dialogs were returned by Telegram.')
      }
    } catch (err) {
      setGroupsErr(err instanceof Error ? err.message : 'Could not fetch Telegram dialogs')
    } finally {
      setDialogsLoading(false)
    }
  }

  function toggleChat(chatId: string, title: string) {
    setSelectedChats((prev) => {
      const next = new Map(prev)
      if (next.has(chatId)) {
        next.delete(chatId)
      } else {
        next.set(chatId, title)
      }
      return next
    })
  }

  function buildUpdatedGroups(): MonitoredGroup[] {
    const existingByChatId = new Map<string, MonitoredGroup>()
    for (const g of workspace.groups) {
      existingByChatId.set(g.chat_id, g)
    }

    const updated: MonitoredGroup[] = []
    const seen = new Set<string>()

    for (const [chatId, title] of selectedChats.entries()) {
      seen.add(chatId)
      const prev = existingByChatId.get(chatId)
      updated.push(
        prev
          ? { ...prev, title: title || prev.title, enabled: true }
          : {
              id: chatId,
              chat_id: chatId,
              title: title || chatId,
              last_msg_id: 0,
              backfill_done: false,
              backfill_min_id: 0,
              enabled: true,
              last_synced_at: null,
              last_batch_tail: [],
              item_count: 0,
            }
      )
    }

    // Preserve disabled groups that already hold cursor history so re-enabling does not re-fetch old messages
    for (const prev of workspace.groups) {
      if (!seen.has(prev.chat_id) && prev.last_msg_id > 0) {
        updated.push({ ...prev, enabled: false })
      }
    }

    return updated
  }

  async function handleSaveGroups(andSync = false) {
    setGroupsSaving(true)
    setGroupsErr(null)
    setGroupsMsg(null)
    try {
      const nextGroups = buildUpdatedGroups()
      const nextWs = onUpdateWorkspace((prev) => ({
        ...prev,
        groups: nextGroups,
      }))
      const enabledCount = nextGroups.filter((g) => g.enabled).length
      setGroupsMsg(`Monitoring ${enabledCount} group(s).`)
      if (andSync) {
        onClose()
        await onSyncNow(nextWs)
      }
    } finally {
      setGroupsSaving(false)
    }
  }

  function handleAddManualGroup(e: React.FormEvent) {
    e.preventDefault()
    const cleanId = manualChatId.trim()
    if (!cleanId) return
    const cleanTitle = manualTitle.trim() || cleanId

    setSelectedChats((prev) => new Map(prev).set(cleanId, cleanTitle))
    setManualChatId('')
    setManualTitle('')
    setGroupsErr(null)
    setGroupsMsg(`Added “${cleanTitle}”.`)
  }

  function handleRemoveSavedGroup(chatId: string) {
    setSelectedChats((prev) => {
      const next = new Map(prev)
      next.delete(chatId)
      return next
    })
    onUpdateWorkspace((prev) => ({
      ...prev,
      groups: prev.groups.filter((g) => g.chat_id !== chatId),
    }))
  }

  /* ----------------------------- render ---------------------------- */

  const tabs: { id: TabId; label: string; icon: React.ReactNode; badge?: React.ReactNode }[] = [
    {
      id: 'telegram',
      label: 'Telegram',
      icon: <MessageSquare className="h-4 w-4" />,
      badge: telegramConnected ? (
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--theme-accent-light)]" aria-label="Connected" />
      ) : null,
    },
    {
      id: 'gemini',
      label: 'Gemini API',
      icon: <Key className="h-4 w-4" />,
      badge: geminiConfigured ? (
        <span className="h-1.5 w-1.5 rounded-full bg-[var(--theme-accent-light)]" aria-label="Configured" />
      ) : null,
    },
    {
      id: 'groups',
      label: 'Groups',
      icon: <Users className="h-4 w-4" />,
      badge: (
        <span className="rounded-full bg-[var(--theme-surface-tint)] px-1.5 py-px text-[11px] font-semibold tabular-nums text-[var(--theme-ink-body)]">
          {selectedChats.size}
        </span>
      ),
    },
  ]

  return (
    <div
      className="fixed inset-0 z-50 flex items-end sm:items-center justify-center bg-[var(--theme-backdrop-scrim)] p-0 sm:px-4 sm:py-6 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-label="Connections and Sources"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="flex h-[92dvh] sm:h-[640px] max-h-[92dvh] sm:max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-t-3xl sm:rounded-3xl border border-[var(--theme-panel-border)] bg-[var(--theme-surface-overlay)] shadow-2xl pb-[env(safe-area-inset-bottom)] sm:pb-0">
        {/* Header */}
        <div className="flex items-start justify-between gap-4 px-5 pb-3 pt-5 sm:px-7 sm:pt-6">
          <div className="min-w-0">
            <h2 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-[var(--theme-ink)]">
              Connections &amp; Sources
              <span
                title="Keys and sessions are stored only in this browser"
                aria-label="Keys and sessions are stored only in this browser"
                className="text-[var(--theme-ink-subtle)]"
              >
                <ShieldCheck className="h-4 w-4" />
              </span>
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close connections"
            className="-mr-1.5 -mt-1 rounded-xl p-2 ui-btn-ghost"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Tabs (underline style) */}
        <div
          role="tablist"
          className="mobile-tabs-scroll flex gap-1 border-b border-[var(--theme-border-subtle)] px-3 sm:px-5"
        >
          {tabs.map((t) => {
            const active = tab === t.id
            return (
              <button
                key={t.id}
                role="tab"
                aria-selected={active}
                type="button"
                onClick={() => setTab(t.id)}
                className={`relative shrink-0 inline-flex items-center gap-2 px-3 py-3 text-sm font-medium transition cursor-pointer ${
                  active
                    ? 'text-[var(--theme-ink)]'
                    : 'text-[var(--theme-ink-subtle)] hover:text-[var(--theme-ink)]'
                }`}
              >
                {t.icon}
                {t.label}
                {t.badge}
                {active && (
                  <span
                    className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-[var(--theme-accent)]"
                    aria-hidden="true"
                  />
                )}
              </button>
            )
          })}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-5 py-5 sm:px-7 sm:py-6">
          {/* ------------------------- TELEGRAM ------------------------- */}
          {tab === 'telegram' && (
            <div className="space-y-4">
              <StatusCard
                connected={telegramConnected}
                icon={<MessageSquare className="h-5 w-5" />}
                title={
                  telegramConnected
                    ? `Connected as ${workspace.telegram.displayName || 'Telegram User'}`
                    : 'Connect Telegram'
                }
                subtitle={
                  telegramConnected
                    ? workspace.telegram.phoneHint || 'Session saved'
                    : undefined
                }
                action={
                  telegramConnected && (
                    <button type="button" onClick={handleDisconnectTelegram} className={dangerBtnCls}>
                      Disconnect
                    </button>
                  )
                }
              />

              {tgErr && <Banner kind="error">{tgErr}</Banner>}
              {tgMsg && <Banner kind="success">{tgMsg}</Banner>}

              {!telegramConnected && <Stepper step={tgStep} />}

              {tgStep === 'idle' ? (
                <form onSubmit={handleStartTelegramLogin} className="space-y-3.5">
                  <div className="grid gap-3.5 sm:grid-cols-2">
                    <Field label="Telegram API ID">
                      <input
                        type="text"
                        inputMode="numeric"
                        value={apiId}
                        onChange={(e) => setApiId(e.target.value)}
                        placeholder="e.g. 12345678"
                        className={inputCls}
                      />
                    </Field>
                    <Field label="Telegram API Hash">
                      <input
                        type="password"
                        value={apiHash}
                        onChange={(e) => setApiHash(e.target.value)}
                        placeholder="32-char hex string"
                        className={inputCls}
                      />
                    </Field>
                  </div>
                  <Field label="Phone number (with country code)">
                    <input
                      type="tel"
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      placeholder="+91 98765 43210"
                      className={inputCls}
                    />
                  </Field>
                  <HelpLink href="https://my.telegram.org/apps">Where do I find my API ID &amp; Hash?</HelpLink>
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={tgBusy}
                      className="inline-flex min-h-[40px] items-center gap-2 rounded-xl px-5 py-2 text-xs ui-btn-primary"
                    >
                      {tgBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      Send Telegram code
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowManualSession((prev) => !prev)}
                      aria-expanded={showManualSession}
                      className="min-h-[40px] rounded-xl px-3.5 py-2 text-xs font-medium ui-btn-tonal"
                    >
                      {showManualSession ? 'Hide session string' : 'Use a session string'}
                    </button>
                  </div>
                </form>
              ) : (
                <form onSubmit={handleVerifyTelegramLogin} className="space-y-3.5">
                  {tgStep === 'awaiting_code' ? (
                    <Field label="Telegram login code">
                      <input
                        type="text"
                        inputMode="numeric"
                        autoComplete="one-time-code"
                        value={code}
                        onChange={(e) => setCode(e.target.value)}
                        placeholder="12345"
                        autoFocus
                        className={`${inputCls} text-center font-mono text-lg tracking-[0.35em]`}
                      />
                    </Field>
                  ) : (
                    <Field label="Telegram 2FA cloud password">
                      <input
                        type="password"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="Enter 2FA password"
                        autoFocus
                        className={inputCls}
                      />
                    </Field>
                  )}
                  <div className="flex items-center gap-2">
                    <button
                      type="submit"
                      disabled={tgBusy}
                      className="inline-flex min-h-[40px] items-center gap-2 rounded-xl bg-[var(--theme-accent)] px-5 py-2 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)] disabled:opacity-50"
                    >
                      {tgBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      {tgStep === 'awaiting_password' ? 'Verify 2FA password' : 'Verify code'}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setTgStep('idle')
                        setTgErr(null)
                      }}
                      className="min-h-[40px] rounded-xl border border-[var(--theme-border)] px-4 py-2 text-xs font-medium text-[var(--theme-ink-body)] transition hover:bg-[var(--theme-surface-tint)]"
                    >
                      Back
                    </button>
                  </div>
                </form>
              )}

              {showManualSession && tgStep === 'idle' && (
                <form
                  onSubmit={handleSaveManualSession}
                  className="space-y-3 rounded-2xl border border-dashed border-[var(--theme-border-strong)] bg-[var(--theme-surface-soft)] p-4"
                >
                  <p className="text-sm font-semibold text-[var(--theme-ink)]">Telethon session string</p>
                  <input
                    type="text"
                    value={manualDisplayName}
                    onChange={(e) => setManualDisplayName(e.target.value)}
                    placeholder="Display name (optional)"
                    className={inputCls}
                  />
                  <textarea
                    rows={3}
                    value={manualSessionString}
                    onChange={(e) => setManualSessionString(e.target.value)}
                    placeholder="Paste session string"
                    className={`${inputCls} resize-none font-mono text-xs`}
                  />
                  <button
                    type="submit"
                    className="min-h-[38px] rounded-xl bg-[var(--theme-accent)] px-4 py-1.5 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)]"
                  >
                    Save session
                  </button>
                </form>
              )}
            </div>
          )}

          {/* --------------------------- GEMINI -------------------------- */}
          {tab === 'gemini' && (
            <div className="space-y-4">
              <StatusCard
                connected={geminiConfigured}
                icon={<Key className="h-5 w-5" />}
                title={geminiConfigured ? 'Gemini key saved' : 'Add your Gemini key'}
                subtitle={
                  geminiConfigured
                    ? statusInfo?.gemini_key_hint || maskSecret(workspace.geminiApiKey)
                    : undefined
                }
                action={
                  geminiConfigured && (
                    <button type="button" onClick={handleClearGeminiKey} className={dangerBtnCls}>
                      <Trash2 className="h-3.5 w-3.5" />
                      Clear key
                    </button>
                  )
                }
              />

              {geminiErr && <Banner kind="error">{geminiErr}</Banner>}
              {geminiMsg && <Banner kind="success">{geminiMsg}</Banner>}

              <form onSubmit={handleSaveGeminiKey} className="space-y-3.5">
                <Field label={geminiConfigured ? 'Replace key' : 'Gemini API key'}>
                  <input
                    type="password"
                    value={geminiKey}
                    onChange={(e) => setGeminiKey(e.target.value)}
                    placeholder="AIzaSy..."
                    className={inputCls}
                  />
                </Field>
                <HelpLink href="https://aistudio.google.com/app/apikey">Get a free key</HelpLink>
                <button
                  type="submit"
                  className="block min-h-[40px] rounded-xl bg-[var(--theme-accent)] px-5 py-2 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)]"
                >
                  Save Gemini key
                </button>
              </form>
            </div>
          )}

          {/* --------------------------- GROUPS -------------------------- */}
          {tab === 'groups' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm font-semibold text-[var(--theme-ink)]">Groups to track</p>
                <button
                  type="button"
                  onClick={handleLoadDialogs}
                  disabled={dialogsLoading}
                  className="ui-control ui-btn-tonal inline-flex items-center gap-1.5 px-3.5"
                >
                  {dialogsLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  {dialogs.length ? 'Reload' : 'Load my groups'}
                </button>
              </div>

              {groupsErr && <Banner kind="error">{groupsErr}</Banner>}
              {groupsMsg && <Banner kind="success">{groupsMsg}</Banner>}

              {dialogs.length > 6 && (
                <div className="relative">
                  <Search
                    className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--theme-ink-subtle)]"
                    aria-hidden="true"
                  />
                  <input
                    type="search"
                    value={groupFilter}
                    onChange={(e) => setGroupFilter(e.target.value)}
                    placeholder="Filter groups"
                    aria-label="Filter groups"
                    className={`${inputCls} pl-10`}
                  />
                </div>
              )}

              {/* List */}
              <div className="max-h-64 space-y-1.5 overflow-y-auto rounded-2xl border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] p-2">
                {dialogs.length === 0 && extraSelected.length === 0 ? (
                  <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
                    <span className="flex h-10 w-10 items-center justify-center rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-subtle)]">
                      <Users className="h-5 w-5" />
                    </span>
                    <p className="text-sm font-medium text-[var(--theme-ink)]">No groups yet</p>
                  </div>
                ) : (
                  <>
                    {extraSelected.map(([chatId, title]) => {
                      const saved = savedByChatId.get(chatId)
                      return (
                        <div
                          key={chatId}
                          className="flex items-center justify-between gap-2 rounded-xl border border-[var(--theme-accent)] bg-[var(--theme-surface-elevated)] px-3 py-2.5"
                        >
                          <button
                            type="button"
                            onClick={() => toggleChat(chatId, title)}
                            aria-pressed
                            className="flex min-w-0 flex-1 items-center gap-3 text-left cursor-pointer"
                          >
                            <Checkbox checked />
                            <div className="min-w-0">
                              <p className="truncate text-sm font-semibold text-[var(--theme-ink)]">
                                {title}
                              </p>
                              <p className="truncate font-mono text-[11px] text-[var(--theme-ink-subtle)]">
                                {chatId}
                                {saved ? ` · ${saved.item_count} item(s)` : ''}
                              </p>
                            </div>
                          </button>
                          <button
                            type="button"
                            onClick={() => handleRemoveSavedGroup(chatId)}
                            title="Remove group"
                            aria-label={`Remove group ${title}`}
                            className="rounded-lg p-1.5 text-[var(--theme-ink-muted)] transition hover:bg-[var(--theme-danger-bg)] hover:text-[var(--theme-danger-ink)] cursor-pointer"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      )
                    })}

                    {filteredDialogs.map((d) => {
                      const checked = selectedChats.has(d.chat_id)
                      return (
                        <button
                          key={d.chat_id}
                          type="button"
                          aria-pressed={checked}
                          onClick={() => toggleChat(d.chat_id, d.title)}
                          className={`flex w-full items-center justify-between gap-2 rounded-xl border px-3 py-2.5 text-left transition cursor-pointer ${
                            checked
                              ? 'border-[var(--theme-accent)] bg-[var(--theme-surface-elevated)] shadow-xs'
                              : 'border-transparent bg-transparent hover:border-[var(--theme-border)] hover:bg-[var(--theme-surface-elevated)]'
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-3">
                            <Checkbox checked={checked} />
                            <div className="min-w-0">
                              <p className="truncate text-sm font-semibold text-[var(--theme-ink)]">
                                {d.title}
                              </p>
                              <p className="truncate text-[11px] text-[var(--theme-ink-subtle)]">
                                {d.username
                                  ? d.username.startsWith('@')
                                    ? d.username
                                    : `@${d.username}`
                                  : d.chat_id}{' '}
                                · {d.kind}
                              </p>
                            </div>
                          </div>
                          {d.unread_count > 0 && (
                            <span className="shrink-0 tabular-nums rounded-full bg-[var(--theme-surface-tint)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-ink-body)]">
                              {d.unread_count} unread
                            </span>
                          )}
                        </button>
                      )
                    })}

                    {dialogs.length > 0 && filteredDialogs.length === 0 && (
                      <p className="px-2 py-6 text-center text-xs text-[var(--theme-ink-subtle)]">
                        No groups match “{groupFilter}”.
                      </p>
                    )}
                  </>
                )}
              </div>

              {/* Manual add */}
              <form onSubmit={handleAddManualGroup}>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <input
                    type="text"
                    value={manualChatId}
                    onChange={(e) => setManualChatId(e.target.value)}
                    placeholder="@group_username or -1001234567890"
                    aria-label="Group ID or username"
                    className={`${inputCls} flex-1`}
                  />
                  <input
                    type="text"
                    value={manualTitle}
                    onChange={(e) => setManualTitle(e.target.value)}
                    placeholder="Label (optional)"
                    aria-label="Group label"
                    className={`${inputCls} sm:w-40`}
                  />
                  <button
                    type="submit"
                    className="inline-flex min-h-[42px] items-center justify-center gap-1.5 rounded-xl border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-4 py-2 text-xs font-semibold text-[var(--theme-ink)] transition hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Add
                  </button>
                </div>
              </form>
            </div>
          )}
        </div>

        {/* Sticky footer for Groups actions */}
        {tab === 'groups' && (
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] px-5 py-3.5 sm:px-7">
            <p className="text-xs text-[var(--theme-ink-subtle)]">
              <span className="font-semibold tabular-nums text-[var(--theme-ink)]">
                {selectedChats.size}
              </span>{' '}
              selected
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={groupsSaving}
                onClick={() => void handleSaveGroups(false)}
                className="ui-control ui-btn-tonal px-4"
              >
                Save groups
              </button>
              <button
                type="button"
                disabled={groupsSaving}
                onClick={() => void handleSaveGroups(true)}
                className="min-h-[38px] rounded-xl px-4 py-2 text-xs ui-btn-primary"
              >
                Save &amp; sync now
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}