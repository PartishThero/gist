import {
  Check,
  ExternalLink,
  KeyRound,
  Loader2,
  MessageSquarePlus,
  RefreshCw,
  Search,
  Send,
  Shield,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useMemo, useState } from 'react'
import { apiFetch } from '../lib/apiClient'
import type { MonitoredGroup, StatusInfo, TelegramDialogItem } from '../types'

interface ConnectionsModalProps {
  open: boolean
  statusInfo: StatusInfo | null
  onClose: () => void
  onUpdated: () => Promise<void> | void
  onSyncNow: () => Promise<void> | void
}

export function ConnectionsModal({
  open,
  statusInfo,
  onClose,
  onUpdated,
  onSyncNow,
}: ConnectionsModalProps) {
  const reduced = useReducedMotion()

  // Gemini state
  const [geminiInput, setGeminiInput] = useState('')
  const [geminiBusy, setGeminiBusy] = useState(false)
  const [geminiMsg, setGeminiMsg] = useState<string | null>(null)
  const [geminiErr, setGeminiErr] = useState<string | null>(null)

  // Telegram connect state
  const [apiIdInput, setApiIdInput] = useState('')
  const [apiHashInput, setApiHashInput] = useState('')
  const [phoneInput, setPhoneInput] = useState('')
  const [flowId, setFlowId] = useState<string | null>(null)
  const [tgStep, setTgStep] = useState<'credentials' | 'code' | 'password'>('credentials')
  const [otpInput, setOtpInput] = useState('')
  const [twoFactorInput, setTwoFactorInput] = useState('')
  const [tgBusy, setTgBusy] = useState(false)
  const [tgErr, setTgErr] = useState<string | null>(null)
  const [tgMsg, setTgMsg] = useState<string | null>(null)

  // Multi-group picker state
  const [dialogs, setDialogs] = useState<TelegramDialogItem[]>([])
  const [selectedChats, setSelectedChats] = useState<Map<string, string>>(new Map())
  const [dialogSearch, setDialogSearch] = useState('')
  const [dialogsLoading, setDialogsLoading] = useState(false)
  const [groupsSaving, setGroupsSaving] = useState(false)
  const [groupsErr, setGroupsErr] = useState<string | null>(null)
  const [groupsMsg, setGroupsMsg] = useState<string | null>(null)

  // Manual group fallback
  const [showManual, setShowManual] = useState(false)
  const [manualChatId, setManualChatId] = useState('')
  const [manualTitle, setManualTitle] = useState('')

  useEffect(() => {
    if (!open || !statusInfo) return
    const nextMap = new Map<string, string>()
    for (const g of statusInfo.monitored_groups || []) {
      if (g.enabled) nextMap.set(g.chat_id, g.title)
    }
    setSelectedChats(nextMap)
    setGeminiErr(null)
    setGeminiMsg(null)
    setTgErr(null)
    setGroupsErr(null)
    setGroupsMsg(null)
  }, [open, statusInfo])

  const filteredDialogs = useMemo(() => {
    const q = dialogSearch.trim().toLowerCase()
    if (!q) return dialogs
    return dialogs.filter(
      (d) =>
        d.title.toLowerCase().includes(q) ||
        d.username.toLowerCase().includes(q) ||
        d.chat_id.includes(q)
    )
  }, [dialogs, dialogSearch])

  async function handleSaveGemini(e: React.FormEvent) {
    e.preventDefault()
    if (!geminiInput.trim()) return
    setGeminiBusy(true)
    setGeminiErr(null)
    setGeminiMsg(null)
    try {
      const res = await apiFetch('/api/connections/gemini', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key: geminiInput.trim() }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.message || data.detail || 'Could not save Gemini key')
      setGeminiInput('')
      setGeminiMsg(`Saved key (${data.gemini_key_hint || 'encrypted'})`)
      await onUpdated()
    } catch (err) {
      setGeminiErr(err instanceof Error ? err.message : 'Failed to save key')
    } finally {
      setGeminiBusy(false)
    }
  }

  async function handleDeleteGemini() {
    setGeminiBusy(true)
    setGeminiErr(null)
    try {
      await apiFetch('/api/connections/gemini', { method: 'DELETE' })
      setGeminiMsg('Removed Gemini API key')
      await onUpdated()
    } finally {
      setGeminiBusy(false)
    }
  }

  async function handleStartTelegram(e: React.FormEvent) {
    e.preventDefault()
    setTgBusy(true)
    setTgErr(null)
    setTgMsg(null)
    try {
      const apiIdNum = Number(apiIdInput.trim())
      if (!Number.isInteger(apiIdNum) || apiIdNum <= 0) {
        throw new Error('Telegram API ID must be a valid positive number')
      }
      const res = await apiFetch('/api/connections/telegram/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          api_id: apiIdNum,
          api_hash: apiHashInput.trim(),
          phone: phoneInput.trim(),
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.message || data.detail || 'Could not send Telegram verification code')
      setFlowId(data.flow_id)
      setTgStep('code')
      setTgMsg('Verification code sent to your Telegram app.')
    } catch (err) {
      setTgErr(err instanceof Error ? err.message : 'Could not start Telegram login')
    } finally {
      setTgBusy(false)
    }
  }

  async function handleVerifyTelegram(e: React.FormEvent) {
    e.preventDefault()
    if (!flowId) return
    setTgBusy(true)
    setTgErr(null)
    try {
      const res = await apiFetch('/api/connections/telegram/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          flow_id: flowId,
          code: otpInput.trim(),
          password: twoFactorInput,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.message || data.detail || 'Verification failed')

      if (data.status === 'password_required') {
        setTgStep('password')
        setTgMsg('Two-step verification enabled. Enter your Telegram cloud password.')
        return
      }

      setFlowId(null)
      setTgStep('credentials')
      setOtpInput('')
      setTwoFactorInput('')
      setTgMsg(`Connected as ${data.telegram_display_name || 'Telegram user'}`)
      await onUpdated()
    } catch (err) {
      setTgErr(err instanceof Error ? err.message : 'Verification failed')
    } finally {
      setTgBusy(false)
    }
  }

  async function handleDisconnectTelegram() {
    setTgBusy(true)
    setTgErr(null)
    try {
      await apiFetch('/api/connections/telegram/disconnect', { method: 'POST' })
      setDialogs([])
      setTgMsg('Telegram disconnected')
      await onUpdated()
    } finally {
      setTgBusy(false)
    }
  }

  async function handleLoadDialogs() {
    setDialogsLoading(true)
    setGroupsErr(null)
    try {
      const res = await apiFetch('/api/connections/telegram/dialogs')
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.message || data.detail || 'Failed to load your Telegram groups')
      const items: TelegramDialogItem[] = data.dialogs || []
      setDialogs(items)
      setSelectedChats((prev) => {
        const next = new Map(prev)
        for (const d of items) {
          if (d.is_monitored && !next.has(d.chat_id)) {
            next.set(d.chat_id, d.title)
          }
        }
        return next
      })
    } catch (err) {
      setGroupsErr(err instanceof Error ? err.message : 'Could not fetch Telegram dialogs')
    } finally {
      setDialogsLoading(false)
    }
  }

  function toggleDialog(d: TelegramDialogItem) {
    setSelectedChats((prev) => {
      const next = new Map(prev)
      if (next.has(d.chat_id)) {
        next.delete(d.chat_id)
      } else {
        next.set(d.chat_id, d.title)
      }
      return next
    })
  }

  function toggleExistingGroup(g: MonitoredGroup) {
    setSelectedChats((prev) => {
      const next = new Map(prev)
      if (next.has(g.chat_id)) {
        next.delete(g.chat_id)
      } else {
        next.set(g.chat_id, g.title)
      }
      return next
    })
  }

  async function handleSaveGroups(andSync = false) {
    setGroupsSaving(true)
    setGroupsErr(null)
    setGroupsMsg(null)
    try {
      const groupsPayload = Array.from(selectedChats.entries()).map(([chat_id, title]) => ({
        chat_id,
        title,
        enabled: true,
      }))
      const res = await apiFetch('/api/groups', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ groups: groupsPayload }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.message || data.detail || 'Could not save monitored groups')
      setGroupsMsg(`Monitoring ${groupsPayload.length} group(s).`)
      await onUpdated()
      if (andSync) {
        onClose()
        await onSyncNow()
      }
    } catch (err) {
      setGroupsErr(err instanceof Error ? err.message : 'Could not save groups')
    } finally {
      setGroupsSaving(false)
    }
  }

  async function handleAddManualGroup(e: React.FormEvent) {
    e.preventDefault()
    if (!manualChatId.trim()) return
    setGroupsSaving(true)
    setGroupsErr(null)
    try {
      const res = await apiFetch('/api/groups/manual', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          chat_id: manualChatId.trim(),
          title: manualTitle.trim() || manualChatId.trim(),
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(data.message || data.detail || 'Failed to add group')
      if (data.group) {
        setSelectedChats((prev) => new Map(prev).set(data.group.chat_id, data.group.title))
      }
      setManualChatId('')
      setManualTitle('')
      setShowManual(false)
      setGroupsMsg('Added group cleanly.')
      await onUpdated()
    } catch (err) {
      setGroupsErr(err instanceof Error ? err.message : 'Failed to add group')
    } finally {
      setGroupsSaving(false)
    }
  }

  const tgConnected = Boolean(statusInfo?.telegram_configured)
  const geminiReady = Boolean(statusInfo?.gemini_configured)
  const existingGroups = statusInfo?.monitored_groups || []

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-5"
          role="dialog"
          aria-modal="true"
          aria-label="Connections and groups"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.16 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#0F172A]/25 backdrop-blur-[3px]"
          />

          <motion.div
            initial={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.98, y: 8 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.98, y: 8 }}
            transition={{ duration: reduced ? 0.01 : 0.18, ease: [0.23, 1, 0.32, 1] }}
            className="relative z-10 w-full max-w-2xl max-h-[90dvh] rounded-[24px] bg-white border border-[#DCE5EE] shadow-2xl flex flex-col overflow-hidden"
          >
            {/* Header */}
            <div className="shrink-0 px-5 py-4 border-b border-[#E2E8F0] flex items-center justify-between">
              <div>
                <h2 className="text-[17px] font-semibold text-[#111827]">
                  Your Connections &amp; Group Chats
                </h2>
                <p className="text-[12.5px] text-[#475569]">
                  Strict BYOK setup — connect your own Gemini key, Telegram login, and groups
                </p>
              </div>
              <button
                type="button"
                aria-label="Close connections"
                onClick={onClose}
                className="w-9 h-9 rounded-xl flex items-center justify-center text-[#475569] hover:text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Body */}
            <div className="flex-1 overflow-y-auto p-5 space-y-5">
              {/* Step 1: Gemini API Key */}
              <section className="rounded-2xl border border-[#DCE5EE] bg-[#FAFBFD] p-4 space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <div className="w-8 h-8 rounded-xl bg-[#EEF2F6] text-[#111827] flex items-center justify-center shrink-0">
                      <KeyRound className="w-4 h-4" />
                    </div>
                    <div>
                      <h3 className="text-[14px] font-semibold text-[#111827]">
                        1. Google Gemini API Key
                      </h3>
                      <p className="text-[12px] text-[#475569]">
                        Used only for your messages. Get a free key from Google AI Studio.
                      </p>
                    </div>
                  </div>
                  <a
                    href="https://aistudio.google.com/apikey"
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[12px] font-medium text-[#1D4ED8] hover:underline shrink-0"
                  >
                    Get free key
                    <ExternalLink className="w-3 h-3" />
                  </a>
                </div>

                {geminiReady && (
                  <div className="flex items-center justify-between gap-2 rounded-xl bg-white border border-[#BBF7D0] px-3 py-2 text-[12.5px]">
                    <span className="inline-flex items-center gap-1.5 text-[#166534] font-medium">
                      <Check className="w-3.5 h-3.5" />
                      Saved: <code className="font-mono">{statusInfo?.gemini_key_hint || '••••'}</code>
                    </span>
                    <button
                      type="button"
                      disabled={geminiBusy}
                      onClick={handleDeleteGemini}
                      className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12px] text-[#B91C1C] hover:bg-[#FEF2F2] cursor-pointer"
                    >
                      <Trash2 className="w-3 h-3" />
                      Remove
                    </button>
                  </div>
                )}

                <form onSubmit={handleSaveGemini} className="flex flex-col sm:flex-row gap-2">
                  <input
                    type="password"
                    value={geminiInput}
                    onChange={(e) => setGeminiInput(e.target.value)}
                    placeholder={geminiReady ? 'Paste new key to replace…' : 'AIzaSy...'}
                    aria-label="Gemini API Key"
                    className="flex-1 min-h-[38px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 font-mono text-[12.5px] text-[#111827] placeholder:text-[#94A3B8] focus:outline-none focus:border-[#111827]"
                  />
                  <button
                    type="submit"
                    disabled={geminiBusy || !geminiInput.trim()}
                    className="min-h-[38px] rounded-xl bg-[#111827] px-3.5 py-1.5 text-[12.5px] font-medium text-white hover:bg-[#1E293B] disabled:opacity-50 cursor-pointer shrink-0"
                  >
                    {geminiBusy ? 'Saving…' : geminiReady ? 'Replace key' : 'Save key'}
                  </button>
                </form>

                {geminiErr && (
                  <p className="text-[12px] text-[#991B1B]" role="alert">
                    {geminiErr}
                  </p>
                )}
                {geminiMsg && <p className="text-[12px] text-[#166534]">{geminiMsg}</p>}
              </section>

              {/* Step 2: Telegram Account (Strict BYOK) */}
              <section className="rounded-2xl border border-[#DCE5EE] bg-[#FAFBFD] p-4 space-y-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <div className="w-8 h-8 rounded-xl bg-[#EEF2F6] text-[#111827] flex items-center justify-center shrink-0">
                      <Shield className="w-4 h-4" />
                    </div>
                    <div>
                      <h3 className="text-[14px] font-semibold text-[#111827]">
                        2. Telegram Account
                      </h3>
                      <p className="text-[12px] text-[#475569]">
                        Read-only access using your own{' '}
                        <code className="font-mono">my.telegram.org</code> API ID &amp; Hash.
                      </p>
                    </div>
                  </div>
                  <a
                    href="https://my.telegram.org"
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[12px] font-medium text-[#1D4ED8] hover:underline shrink-0"
                  >
                    my.telegram.org
                    <ExternalLink className="w-3 h-3" />
                  </a>
                </div>

                {tgConnected ? (
                  <div className="flex items-center justify-between gap-2 rounded-xl bg-white border border-[#BBF7D0] px-3 py-2.5 text-[12.5px]">
                    <div className="text-[#166534] font-medium flex items-center gap-1.5">
                      <Check className="w-4 h-4" />
                      <span>
                        Connected: {statusInfo?.telegram_display_name || 'Telegram'}{' '}
                        {statusInfo?.telegram_phone_hint ? `(${statusInfo.telegram_phone_hint})` : ''}
                      </span>
                    </div>
                    <button
                      type="button"
                      disabled={tgBusy}
                      onClick={handleDisconnectTelegram}
                      className="rounded-lg border border-[#FCA5A5] bg-white px-2.5 py-1 text-[12px] font-medium text-[#991B1B] hover:bg-[#FEF2F2] cursor-pointer"
                    >
                      Disconnect
                    </button>
                  </div>
                ) : tgStep === 'credentials' ? (
                  <form onSubmit={handleStartTelegram} className="space-y-2.5">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <div>
                        <label className="block text-[11.5px] font-medium text-[#475569] mb-1">
                          API ID
                        </label>
                        <input
                          type="text"
                          required
                          value={apiIdInput}
                          onChange={(e) => setApiIdInput(e.target.value)}
                          placeholder="12345678"
                          className="w-full min-h-[38px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 font-mono text-[12.5px] text-[#111827] focus:outline-none focus:border-[#111827]"
                        />
                      </div>
                      <div>
                        <label className="block text-[11.5px] font-medium text-[#475569] mb-1">
                          API Hash
                        </label>
                        <input
                          type="password"
                          required
                          value={apiHashInput}
                          onChange={(e) => setApiHashInput(e.target.value)}
                          placeholder="32-char hex string"
                          className="w-full min-h-[38px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 font-mono text-[12.5px] text-[#111827] focus:outline-none focus:border-[#111827]"
                        />
                      </div>
                    </div>
                    <div className="flex flex-col sm:flex-row gap-2">
                      <input
                        type="tel"
                        required
                        value={phoneInput}
                        onChange={(e) => setPhoneInput(e.target.value)}
                        placeholder="+919876543210 (include country code)"
                        aria-label="Telegram phone number"
                        className="flex-1 min-h-[38px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 text-[13px] text-[#111827] focus:outline-none focus:border-[#111827]"
                      />
                      <button
                        type="submit"
                        disabled={tgBusy}
                        className="min-h-[38px] inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#111827] px-3.5 py-1.5 text-[12.5px] font-medium text-white hover:bg-[#1E293B] disabled:opacity-50 cursor-pointer shrink-0"
                      >
                        {tgBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                        Send OTP code
                      </button>
                    </div>
                  </form>
                ) : (
                  <form onSubmit={handleVerifyTelegram} className="space-y-2.5">
                    {tgStep === 'code' ? (
                      <div>
                        <label className="block text-[11.5px] font-medium text-[#475569] mb-1">
                          Enter the login code sent to your Telegram app
                        </label>
                        <input
                          type="text"
                          required
                          autoFocus
                          value={otpInput}
                          onChange={(e) => setOtpInput(e.target.value)}
                          placeholder="12345"
                          className="w-full min-h-[40px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 font-mono text-[14px] tracking-widest text-[#111827] focus:outline-none focus:border-[#111827]"
                        />
                      </div>
                    ) : (
                      <div>
                        <label className="block text-[11.5px] font-medium text-[#475569] mb-1">
                          Two-step verification cloud password
                        </label>
                        <input
                          type="password"
                          required
                          autoFocus
                          value={twoFactorInput}
                          onChange={(e) => setTwoFactorInput(e.target.value)}
                          placeholder="Your Telegram 2FA password"
                          className="w-full min-h-[40px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 text-[13px] text-[#111827] focus:outline-none focus:border-[#111827]"
                        />
                      </div>
                    )}
                    <div className="flex items-center gap-2">
                      <button
                        type="submit"
                        disabled={tgBusy}
                        className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl bg-[#111827] px-3.5 py-1.5 text-[12.5px] font-medium text-white hover:bg-[#1E293B] disabled:opacity-50 cursor-pointer"
                      >
                        {tgBusy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                        {tgStep === 'password' ? 'Verify 2FA & Connect' : 'Verify code'}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setTgStep('credentials')
                          setFlowId(null)
                          setTgErr(null)
                        }}
                        className="min-h-[38px] rounded-xl border border-[#CBD5E1] bg-white px-3 py-1.5 text-[12.5px] text-[#334155] hover:bg-[#F1F5F9] cursor-pointer"
                      >
                        Back
                      </button>
                    </div>
                  </form>
                )}

                {tgErr && (
                  <p className="text-[12px] text-[#991B1B]" role="alert">
                    {tgErr}
                  </p>
                )}
                {tgMsg && <p className="text-[12px] text-[#166534]">{tgMsg}</p>}
              </section>

              {/* Step 3: Multi-Group Selector */}
              <section className="rounded-2xl border border-[#DCE5EE] bg-[#FAFBFD] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <div className="w-8 h-8 rounded-xl bg-[#EEF2F6] text-[#111827] flex items-center justify-center shrink-0">
                      <Users className="w-4 h-4" />
                    </div>
                    <div>
                      <h3 className="text-[14px] font-semibold text-[#111827]">
                        3. Monitored Group Chats ({selectedChats.size} selected)
                      </h3>
                      <p className="text-[12px] text-[#475569]">
                        Pick multiple class, club, or announcement groups to merge into your planner.
                      </p>
                    </div>
                  </div>

                  {tgConnected && (
                    <button
                      type="button"
                      disabled={dialogsLoading}
                      onClick={handleLoadDialogs}
                      className="min-h-[36px] inline-flex items-center gap-1.5 rounded-xl bg-white border border-[#CBD5E1] px-3 py-1.5 text-[12.5px] font-medium text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
                    >
                      {dialogsLoading ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="w-3.5 h-3.5" />
                      )}
                      {dialogs.length > 0 ? 'Refresh list' : 'Load my Telegram groups'}
                    </button>
                  )}
                </div>

                {/* Currently configured groups before/without loading live dialogs */}
                {existingGroups.length > 0 && dialogs.length === 0 && (
                  <div className="space-y-1.5">
                    {existingGroups.map((g) => {
                      const checked = selectedChats.has(g.chat_id)
                      return (
                        <label
                          key={g.id}
                          className="flex items-center justify-between rounded-xl bg-white border border-[#DCE5EE] px-3 py-2 text-[13px] cursor-pointer hover:border-[#94A3B8]"
                        >
                          <span className="flex items-center gap-2.5 min-w-0">
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleExistingGroup(g)}
                              className="w-4 h-4"
                            />
                            <span className="font-medium text-[#111827] truncate">{g.title}</span>
                          </span>
                          <span className="text-[11.5px] font-mono text-[#64748B] shrink-0">
                            {g.item_count} items
                          </span>
                        </label>
                      )
                    })}
                  </div>
                )}

                {/* Searchable Telegram Dialogs Checklist */}
                {dialogs.length > 0 && (
                  <div className="space-y-2">
                    <div className="relative">
                      <Search className="w-3.5 h-3.5 text-[#64748B] absolute left-3 top-1/2 -translate-y-1/2" />
                      <input
                        type="search"
                        value={dialogSearch}
                        onChange={(e) => setDialogSearch(e.target.value)}
                        placeholder="Search your Telegram groups..."
                        className="w-full min-h-[36px] rounded-xl bg-white border border-[#CBD5E1] pl-8 pr-3 py-1 text-[12.5px] text-[#111827] focus:outline-none focus:border-[#111827]"
                      />
                    </div>
                    <div className="max-h-56 overflow-y-auto space-y-1.5 pr-1">
                      {filteredDialogs.map((d) => {
                        const checked = selectedChats.has(d.chat_id)
                        return (
                          <label
                            key={d.chat_id}
                            className={`flex items-center justify-between gap-2 rounded-xl border px-3 py-2 text-[13px] cursor-pointer transition-colors ${
                              checked
                                ? 'bg-[#F0F7FF] border-[#93C5FD]'
                                : 'bg-white border-[#DCE5EE] hover:border-[#94A3B8]'
                            }`}
                          >
                            <span className="flex items-center gap-2.5 min-w-0">
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleDialog(d)}
                                className="w-4 h-4 shrink-0"
                              />
                              <span className="min-w-0">
                                <span className="block font-medium text-[#111827] truncate">
                                  {d.title}
                                </span>
                                {d.username && (
                                  <span className="block text-[11px] font-mono text-[#64748B]">
                                    @{d.username}
                                  </span>
                                )}
                              </span>
                            </span>
                            <span className="rounded-md bg-[#F1F5F9] px-2 py-0.5 text-[11px] font-medium text-[#475569] shrink-0">
                              {d.kind}
                            </span>
                          </label>
                        )
                      })}
                    </div>
                  </div>
                )}

                {/* Manual fallback */}
                <div className="pt-1 flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => setShowManual((v) => !v)}
                    className="inline-flex items-center gap-1 text-[12px] font-medium text-[#475569] hover:text-[#111827] cursor-pointer"
                  >
                    <MessageSquarePlus className="w-3.5 h-3.5" />
                    {showManual ? 'Hide manual add' : 'Add group by ID or @username'}
                  </button>

                  {tgConnected && (
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={groupsSaving}
                        onClick={() => handleSaveGroups(false)}
                        className="min-h-[36px] rounded-xl border border-[#CBD5E1] bg-white px-3 py-1.5 text-[12.5px] font-medium text-[#111827] hover:bg-[#F1F5F9] disabled:opacity-50 cursor-pointer"
                      >
                        Save selection
                      </button>
                      <button
                        type="button"
                        disabled={groupsSaving || !geminiReady || selectedChats.size === 0}
                        onClick={() => handleSaveGroups(true)}
                        className="min-h-[36px] inline-flex items-center gap-1.5 rounded-xl bg-[#111827] px-3.5 py-1.5 text-[12.5px] font-medium text-white hover:bg-[#1E293B] disabled:opacity-50 cursor-pointer"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Save &amp; Sync now
                      </button>
                    </div>
                  )}
                </div>

                {showManual && (
                  <form onSubmit={handleAddManualGroup} className="grid grid-cols-1 sm:grid-cols-3 gap-2 pt-1">
                    <input
                      type="text"
                      required
                      value={manualChatId}
                      onChange={(e) => setManualChatId(e.target.value)}
                      placeholder="-100123456 or @group"
                      className="min-h-[36px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1 font-mono text-[12px] text-[#111827]"
                    />
                    <input
                      type="text"
                      value={manualTitle}
                      onChange={(e) => setManualTitle(e.target.value)}
                      placeholder="Display label (optional)"
                      className="min-h-[36px] rounded-xl bg-white border border-[#CBD5E1] px-3 py-1 text-[12.5px] text-[#111827]"
                    />
                    <button
                      type="submit"
                      disabled={groupsSaving}
                      className="min-h-[36px] rounded-xl bg-[#111827] px-3 py-1 text-[12.5px] font-medium text-white cursor-pointer"
                    >
                      Add group
                    </button>
                  </form>
                )}

                {groupsErr && (
                  <p className="text-[12px] text-[#991B1B]" role="alert">
                    {groupsErr}
                  </p>
                )}
                {groupsMsg && <p className="text-[12px] text-[#166534]">{groupsMsg}</p>}
              </section>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
