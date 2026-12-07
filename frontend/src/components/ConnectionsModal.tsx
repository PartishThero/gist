import { useEffect, useState } from 'react'
import {
  Check,
  Key,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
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

export function ConnectionsModal({
  open,
  initialTab = 'telegram',
  workspace,
  statusInfo,
  onClose,
  onUpdateWorkspace,
  onSyncNow,
}: ConnectionsModalProps) {
  const [tab, setTab] = useState<'telegram' | 'gemini' | 'groups'>(initialTab)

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

  if (!open) return null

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
      setTgMsg('Verification code sent in your Telegram app. Enter it below.')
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
        setTgMsg('Two-factor authentication is enabled. Enter your cloud password.')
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
      setTgMsg(`Connected as ${displayName} (stored in your browser).`)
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
    setTgMsg(`Saved session for ${label} locally in your browser.`)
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
    setTgMsg('Disconnected Telegram from this browser.')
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
    setGeminiMsg('Gemini API key saved locally in your browser.')
  }

  function handleClearGeminiKey() {
    onUpdateWorkspace((prev) => ({
      ...prev,
      geminiApiKey: '',
    }))
    setGeminiKey('')
    setGeminiErr(null)
    setGeminiMsg('Cleared Gemini API key from this browser.')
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
    setGroupsMsg(`Added "${cleanTitle}". Click Save Groups to confirm.`)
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

  const savedByChatId = new Map(workspace.groups.map((g) => [g.chat_id, g]))
  const dialogChatIds = new Set(dialogs.map((d) => d.chat_id))
  const extraSelected = Array.from(selectedChats.entries()).filter(
    ([chatId]) => !dialogChatIds.has(chatId)
  )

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
      <div className="flex max-h-[92dvh] sm:max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-t-2xl sm:rounded-2xl border border-[var(--theme-border)] bg-[var(--theme-surface-overlay)] shadow-2xl pb-[env(safe-area-inset-bottom)] sm:pb-0">
        {/* Modal header */}
        <div className="flex items-start justify-between border-b border-[var(--theme-border)] px-5 sm:px-6 py-4">
          <div>
            <h2 className="text-lg font-semibold text-[var(--theme-ink)]">Connections &amp; Sources</h2>
            <p className="mt-0.5 text-xs text-[var(--theme-ink-subtle)]">
              Saved directly in your browser. Your keys and Telegram session stay on this device.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close connections"
            className="rounded-lg p-1.5 text-[var(--theme-ink-muted)] transition hover:bg-[var(--theme-surface-tint)] hover:text-[var(--theme-ink)]"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Tabs */}
        <div className="mobile-tabs-scroll flex gap-1 border-b border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-4 sm:px-6 py-2">
          <button
            type="button"
            onClick={() => setTab('telegram')}
            className={`shrink-0 inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'telegram'
                ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)] shadow-sm'
                : 'text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint-hover)] hover:text-[var(--theme-ink)]'
            }`}
          >
            <MessageSquare className="h-3.5 w-3.5" />
            Telegram
            {telegramConnected && (
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--theme-accent-light)]" aria-hidden="true" />
            )}
          </button>
          <button
            type="button"
            onClick={() => setTab('gemini')}
            className={`shrink-0 inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'gemini'
                ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)] shadow-sm'
                : 'text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint-hover)] hover:text-[var(--theme-ink)]'
            }`}
          >
            <Key className="h-3.5 w-3.5" />
            Gemini API
            {geminiConfigured && (
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--theme-accent-light)]" aria-hidden="true" />
            )}
          </button>
          <button
            type="button"
            onClick={() => setTab('groups')}
            className={`shrink-0 inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              tab === 'groups'
                ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)] shadow-sm'
                : 'text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint-hover)] hover:text-[var(--theme-ink)]'
            }`}
          >
            <Users className="h-3.5 w-3.5" />
            Groups ({selectedChats.size})
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-5 sm:px-6 py-5">
          {tab === 'telegram' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-4 py-3">
                <div>
                  <p className="text-sm font-medium text-[var(--theme-ink)]">
                    {telegramConnected
                      ? `Connected as ${workspace.telegram.displayName || 'Telegram User'}`
                      : 'Telegram not connected'}
                  </p>
                  <p className="text-xs text-[var(--theme-ink-subtle)]">
                    {telegramConnected
                      ? `Phone: ${workspace.telegram.phoneHint || 'Session saved in browser'}`
                      : 'Sign in with your my.telegram.org API ID & API Hash to read your groups.'}
                  </p>
                </div>
                {telegramConnected && (
                  <button
                    type="button"
                    onClick={handleDisconnectTelegram}
                    className="rounded-lg border border-[var(--theme-danger-border)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--theme-danger-ink)] transition hover:bg-[var(--theme-danger-bg)]"
                  >
                    Disconnect Telegram
                  </button>
                )}
              </div>

              {tgErr && (
                <div className="rounded-xl border border-[var(--theme-danger-border)] bg-[var(--theme-danger-bg)] px-3.5 py-2.5 text-xs text-[var(--theme-danger-ink)]">
                  {tgErr}
                </div>
              )}
              {tgMsg && (
                <div className="rounded-xl border border-[var(--theme-badge-border)] bg-[var(--theme-badge-bg)] px-3.5 py-2.5 text-xs text-[var(--theme-accent-mid)]">
                  {tgMsg}
                </div>
              )}

              {tgStep === 'idle' ? (
                <form onSubmit={handleStartTelegramLogin} className="space-y-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]">
                        Telegram API ID
                      </label>
                      <input
                        type="text"
                        inputMode="numeric"
                        value={apiId}
                        onChange={(e) => setApiId(e.target.value)}
                        placeholder="e.g. 12345678"
                        className="min-h-[38px] w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-sm text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]">
                        Telegram API Hash
                      </label>
                      <input
                        type="password"
                        value={apiHash}
                        onChange={(e) => setApiHash(e.target.value)}
                        placeholder="32-char hex string"
                        className="min-h-[38px] w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-sm text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]">
                      Phone Number (with country code)
                    </label>
                    <input
                      type="tel"
                      value={phone}
                      onChange={(e) => setPhone(e.target.value)}
                      placeholder="+91 98765 43210"
                      className="w-full rounded-xl border border-[var(--theme-border)] px-3 py-2 text-sm text-[var(--theme-ink)] outline-none focus:border-[var(--theme-accent)]"
                    />
                    <p className="mt-1 text-xs text-[var(--theme-ink-subtle)]">
                      Get API ID &amp; Hash free at my.telegram.org &rarr; API development tools.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={tgBusy}
                      className="inline-flex min-h-[38px] items-center gap-2 rounded-xl bg-[var(--theme-accent)] px-4 py-2 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)] disabled:opacity-50"
                    >
                      {tgBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      Send Telegram Code
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowManualSession((prev) => !prev)}
                      className="rounded-xl border border-[var(--theme-border)] px-3 py-2 text-xs font-medium text-[var(--theme-ink-body)] transition hover:bg-[var(--theme-surface-tint)] hover:text-[var(--theme-ink)]"
                    >
                      {showManualSession ? 'Hide StringSession paste' : 'Paste StringSession manually'}
                    </button>
                  </div>
                </form>
              ) : (
                <form onSubmit={handleVerifyTelegramLogin} className="space-y-3">
                  {tgStep === 'awaiting_code' ? (
                    <div>
                      <label className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]">
                        Telegram Login Code
                      </label>
                      <input
                        type="text"
                        value={code}
                        onChange={(e) => setCode(e.target.value)}
                        placeholder="12345"
                        autoFocus
                        className="min-h-[38px] w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-sm text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                      />
                    </div>
                  ) : (
                    <div>
                      <label className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]">
                        Telegram 2FA Cloud Password
                      </label>
                      <input
                        type="password"
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="Enter 2FA password"
                        autoFocus
                        className="min-h-[38px] w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-sm text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                      />
                    </div>
                  )}
                  <div className="flex items-center gap-2">
                    <button
                      type="submit"
                      disabled={tgBusy}
                      className="inline-flex min-h-[38px] items-center gap-2 rounded-xl bg-[var(--theme-accent)] px-4 py-2 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)] disabled:opacity-50"
                    >
                      {tgBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                      {tgStep === 'awaiting_password' ? 'Verify 2FA Password' : 'Verify Code'}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setTgStep('idle')
                        setTgErr(null)
                      }}
                      className="rounded-xl border border-[var(--theme-border)] px-3 py-2 text-xs font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)]"
                    >
                      Back
                    </button>
                  </div>
                </form>
              )}

              {showManualSession && tgStep === 'idle' && (
                <form
                  onSubmit={handleSaveManualSession}
                  className="space-y-2.5 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] p-4"
                >
                  <p className="text-xs font-semibold text-[var(--theme-ink)]">
                    Paste Existing Telethon StringSession
                  </p>
                  <input
                    type="text"
                    value={manualDisplayName}
                    onChange={(e) => setManualDisplayName(e.target.value)}
                    placeholder="Display name (optional)"
                    className="min-h-[38px] w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-xs text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                  />
                  <textarea
                    rows={3}
                    value={manualSessionString}
                    onChange={(e) => setManualSessionString(e.target.value)}
                    placeholder="Paste your Telethon StringSession..."
                    className="w-full rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 font-mono text-xs text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                  />
                  <button
                    type="submit"
                    className="min-h-[36px] rounded-xl bg-[var(--theme-accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--theme-accent-ink)] hover:bg-[var(--theme-accent-hover)]"
                  >
                    Save Session
                  </button>
                </form>
              )}
            </div>
          )}

          {tab === 'gemini' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-4 py-3">
                <div>
                  <p className="text-sm font-medium text-[var(--theme-ink)]">
                    {geminiConfigured ? 'Gemini API Key Configured' : 'Gemini API Key Missing'}
                  </p>
                  <p className="text-xs text-[var(--theme-ink-subtle)]">
                    {geminiConfigured
                      ? `Stored in browser: ${statusInfo?.gemini_key_hint || maskSecret(workspace.geminiApiKey)}`
                      : 'Used only when extracting deadlines and events from your chats.'}
                  </p>
                </div>
                {geminiConfigured && (
                  <button
                    type="button"
                    onClick={handleClearGeminiKey}
                    className="rounded-lg border border-[var(--theme-danger-border)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--theme-danger-ink)] transition hover:bg-[var(--theme-danger-bg)]"
                  >
                    Clear Key
                  </button>
                )}
              </div>

              {geminiErr && (
                <div className="rounded-xl border border-[var(--theme-danger-border)] bg-[var(--theme-danger-bg)] px-3.5 py-2.5 text-xs text-[var(--theme-danger-ink)]">
                  {geminiErr}
                </div>
              )}
              {geminiMsg && (
                <div className="rounded-xl border border-[var(--theme-badge-border)] bg-[var(--theme-badge-bg)] px-3.5 py-2.5 text-xs text-[var(--theme-accent-mid)]">
                  {geminiMsg}
                </div>
              )}

              <form onSubmit={handleSaveGeminiKey} className="space-y-3">
                <div>
                  <label className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]">
                    Gemini API Key
                  </label>
                  <input
                    type="password"
                    value={geminiKey}
                    onChange={(e) => setGeminiKey(e.target.value)}
                    placeholder="AIzaSy..."
                    className="w-full rounded-xl border border-[var(--theme-border)] px-3 py-2 text-sm text-[var(--theme-ink)] outline-none focus:border-[var(--theme-accent)]"
                  />
                  <p className="mt-1 text-xs text-[var(--theme-ink-subtle)]">
                    Create a free key in Google AI Studio (aistudio.google.com/app/apikey).
                  </p>
                </div>
                <button
                  type="submit"
                  className="min-h-[38px] rounded-xl bg-[var(--theme-accent)] px-4 py-2 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)]"
                >
                  Save Gemini Key
                </button>
              </form>
            </div>
          )}

          {tab === 'groups' && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-sm font-medium text-[var(--theme-ink)]">
                    Select Telegram Groups to Track
                  </p>
                  <p className="text-xs text-[var(--theme-ink-subtle)]">
                    Fetch your group list from Telegram or add a group ID / @username manually.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleLoadDialogs}
                  disabled={dialogsLoading}
                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-xs font-semibold text-[var(--theme-ink)] transition hover:bg-[var(--theme-surface-tint)] disabled:opacity-50"
                >
                  {dialogsLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  Load My Groups
                </button>
              </div>

              {groupsErr && (
                <div className="rounded-xl border border-[var(--theme-danger-border)] bg-[var(--theme-danger-bg)] px-3.5 py-2.5 text-xs text-[var(--theme-danger-ink)]">
                  {groupsErr}
                </div>
              )}
              {groupsMsg && (
                <div className="rounded-xl border border-[var(--theme-badge-border)] bg-[var(--theme-badge-bg)] px-3.5 py-2.5 text-xs text-[var(--theme-accent-mid)]">
                  {groupsMsg}
                </div>
              )}

              {/* Loaded Telegram dialogs + selected manual groups */}
              <div className="max-h-60 space-y-1.5 overflow-y-auto rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] p-2.5">
                {dialogs.length === 0 && extraSelected.length === 0 ? (
                  <p className="px-2 py-4 text-center text-xs text-[var(--theme-ink-subtle)]">
                    Click &ldquo;Load My Groups&rdquo; after connecting Telegram, or add a group below.
                  </p>
                ) : (
                  <>
                    {extraSelected.map(([chatId, title]) => {
                      const saved = savedByChatId.get(chatId)
                      return (
                        <div
                          key={chatId}
                          className="flex items-center justify-between gap-2 rounded-lg border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2"
                        >
                          <button
                            type="button"
                            onClick={() => toggleChat(chatId, title)}
                            className="flex flex-1 items-center gap-2.5 text-left"
                          >
                            <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded border border-[var(--theme-accent)] bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]">
                              <Check className="h-3 w-3" />
                            </span>
                            <div className="min-w-0">
                              <p className="truncate text-xs font-semibold text-[var(--theme-ink)]">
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
                            className="rounded p-1 text-[var(--theme-ink-muted)] hover:bg-[var(--theme-danger-bg)] hover:text-[var(--theme-danger-ink)]"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      )
                    })}

                    {dialogs.map((d) => {
                      const checked = selectedChats.has(d.chat_id)
                      return (
                        <button
                          key={d.chat_id}
                          type="button"
                          onClick={() => toggleChat(d.chat_id, d.title)}
                          className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left transition ${
                            checked
                              ? 'border-[var(--theme-accent)] bg-[var(--theme-surface-elevated)] shadow-xs'
                              : 'border-[var(--theme-border)] bg-[var(--theme-surface-elevated-muted)] hover:bg-[var(--theme-surface-elevated)]'
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-2.5">
                            <span
                              className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                                checked
                                  ? 'border-[var(--theme-accent)] bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
                                  : 'border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)]'
                              }`}
                            >
                              {checked && <Check className="h-3 w-3" />}
                            </span>
                            <div className="min-w-0">
                              <p className="truncate text-xs font-semibold text-[var(--theme-ink)]">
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
                  </>
                )}
              </div>

              {/* Manual group entry */}
              <form
                onSubmit={handleAddManualGroup}
                className="flex flex-col gap-2 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] p-3 sm:flex-row"
              >
                <input
                  type="text"
                  value={manualChatId}
                  onChange={(e) => setManualChatId(e.target.value)}
                  placeholder="@group_username or -1001234567890"
                  className="min-h-[38px] flex-1 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-xs text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                />
                <input
                  type="text"
                  value={manualTitle}
                  onChange={(e) => setManualTitle(e.target.value)}
                  placeholder="Label (optional)"
                  className="min-h-[38px] sm:w-40 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-xs text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none focus:border-[var(--theme-accent)]"
                />
                <button
                  type="submit"
                  className="inline-flex min-h-[38px] items-center justify-center gap-1 rounded-xl border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-xs font-semibold text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)]"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add
                </button>
              </form>

              <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  disabled={groupsSaving}
                  onClick={() => void handleSaveGroups(false)}
                  className="min-h-[38px] rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-4 py-2 text-xs font-semibold text-[var(--theme-ink-body)] transition hover:bg-[var(--theme-surface-tint)] disabled:opacity-50"
                >
                  Save Groups
                </button>
                <button
                  type="button"
                  disabled={groupsSaving}
                  onClick={() => void handleSaveGroups(true)}
                  className="min-h-[38px] rounded-xl bg-[var(--theme-accent)] px-4 py-2 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)] disabled:opacity-50"
                >
                  Save &amp; Sync Now
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
