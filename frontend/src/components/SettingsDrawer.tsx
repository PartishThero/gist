import { Clock, FlaskConical, Link2, Loader2, LogOut, Send, Trash2, X } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useState } from 'react'
import type { StatusInfo } from '../types'

interface SettingsDrawerProps {
  open: boolean
  statusInfo: StatusInfo | null
  developerMode: boolean
  showAnalogClock: boolean
  onToggleDeveloperMode: (next: boolean) => void
  onToggleAnalogClock: (next: boolean) => void
  onOpenConnections: () => void
  onLogout: () => void
  onClearSample: () => void
  onClose: () => void
  onParsedSuccess: () => void
}

const SAMPLE_CHAT = `Ananya [CR] | attachment: Final_Jury_Guidelines_v3.pdf: guys this is all of the jury ka pdf, just check it out before thursday
Aarav: ok thanks
Prof. R. Mehta [Prof]: If you think you can skip lab sign-off today, don't bother coming tomorrow. 4 PM sharp in Lab 2.
Riya: bhai canteen ke bahar black umbrella reh gaya kisi ka?
Tanya: Robotics club audition aaj sham 5 baje Audi 1 me hai`;

export function SettingsDrawer({
  open,
  statusInfo,
  developerMode,
  showAnalogClock,
  onToggleDeveloperMode,
  onToggleAnalogClock,
  onOpenConnections,
  onLogout,
  onClearSample,
  onClose,
  onParsedSuccess,
}: SettingsDrawerProps) {
  const reduced = useReducedMotion()
  const [rawText, setRawText] = useState(SAMPLE_CHAT)
  const [loading, setLoading] = useState(false)
  const [resultMsg, setResultMsg] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  async function handleRunTest() {
    setLoading(true)
    setErrorMsg(null)
    setResultMsg(null)
    try {
      const lines = rawText
        .split('\n')
        .map((l) => l.trim())
        .filter(Boolean)

      const messages = lines.map((line) => {
        const colonIdx = line.indexOf(':')
        if (colonIdx === -1) {
          return { sender_name: 'Student', sender_role: '', text: line }
        }
        const meta = line.slice(0, colonIdx)
        const text = line.slice(colonIdx + 1).trim()
        const roleMatch = meta.match(/\[(.*?)\]/)
        const attMatch = meta.match(/attachment:\s*([^\s|]+)/i)
        const senderName = meta.split('|')[0].replace(/\[.*?\]/, '').trim() || 'Student'
        return {
          sender_name: senderName,
          sender_role: roleMatch ? roleMatch[1] : '',
          attachment_name: attMatch ? attMatch[1] : undefined,
          text,
        }
      })

      const res = await fetch('/api/test-batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages, save_to_db: true }),
      })
      const rawBody = await res.text()
      let data: { detail?: string; model_used?: string; dropped_noise?: number; extracted?: unknown[] } = {}
      try {
        data = rawBody ? JSON.parse(rawBody) : {}
      } catch {
        throw new Error(rawBody || `Server error (${res.status})`)
      }
      if (!res.ok) {
        throw new Error(data.detail || `Server error (${res.status})`)
      }
      setResultMsg(
        `1 Gemini call (${data.model_used}): dropped ${data.dropped_noise} noise msgs, extracted ${data.extracted?.length ?? 0} updates.`
      )
      onParsedSuccess()
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Request failed')
    } finally {
      setLoading(false)
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="Settings">
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.2 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#0F172A]/20 backdrop-blur-[2px]"
          />

          <motion.aside
            initial={reduced ? { opacity: 0 } : { x: '100%' }}
            animate={{ x: 0, opacity: 1 }}
            exit={reduced ? { opacity: 0 } : { x: '100%' }}
            transition={{
              duration: reduced ? 0.01 : 0.28,
              ease: [0.32, 0.72, 0, 1],
            }}
            className="relative z-10 w-full max-w-md bg-white border-l border-[#DCE5EE] shadow-2xl p-5 flex flex-col h-full overflow-y-auto"
          >
            <div className="flex items-center justify-between pb-3 border-b border-[#E8EFF6]">
              <div>
                <h2 className="text-[16px] font-semibold text-[#111827]">Settings</h2>
                <p className="text-[12.5px] text-[#475569]">Display preferences &amp; developer diagnostics</p>
              </div>
              <button
                type="button"
                aria-label="Close settings"
                onClick={onClose}
                className="w-10 h-10 rounded-lg flex items-center justify-center text-[#475569] hover:text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* Account & BYOK Connections */}
            <div className="mt-4 rounded-xl border border-[#DCE5EE] bg-[#FAFBFD] p-3.5 space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="text-[13px] font-semibold text-[#111827] truncate">
                    {statusInfo?.user?.display_name || 'Your Workspace'}
                  </div>
                  <div className="text-[11.5px] font-mono text-[#475569] truncate">
                    {statusInfo?.user?.identifier || ''}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    onClose()
                    onLogout()
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-[#CBD5E1] bg-white px-2.5 py-1 text-[12px] font-medium text-[#334155] hover:bg-[#F1F5F9] cursor-pointer shrink-0"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  Sign out
                </button>
              </div>

              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenConnections()
                }}
                className="w-full min-h-[38px] inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#111827] px-3 py-2 text-[12.5px] font-medium text-white hover:bg-[#1E293B] cursor-pointer"
              >
                <Link2 className="w-3.5 h-3.5" />
                Manage Telegram, Gemini Key &amp; Groups ({statusInfo?.monitored_groups_count ?? 0})
              </button>
            </div>

            {/* General Display Toggles */}
            <div className="mt-3 space-y-2.5">
              <label className="flex items-center justify-between rounded-xl border border-[#DCE5EE] bg-[#FAFBFD] px-3.5 py-3 cursor-pointer">
                <span className="flex items-center gap-2.5">
                  <Clock className="w-4 h-4 text-[#475569]" />
                  <span>
                    <span className="block text-[13.5px] font-medium text-[#111827]">
                      Show analog clock
                    </span>
                    <span className="block text-[12px] text-[#475569]">
                      Replace compact Today summary with analog face
                    </span>
                  </span>
                </span>
                <input
                  type="checkbox"
                  checked={showAnalogClock}
                  onChange={(e) => onToggleAnalogClock(e.target.checked)}
                  className="w-4 h-4"
                />
              </label>

              <label className="flex items-center justify-between rounded-xl border border-[#DCE5EE] bg-[#FAFBFD] px-3.5 py-3 cursor-pointer">
                <span className="flex items-center gap-2.5">
                  <FlaskConical className="w-4 h-4 text-[#475569]" />
                  <span>
                    <span className="block text-[13.5px] font-medium text-[#111827]">
                      Developer mode
                    </span>
                    <span className="block text-[12px] text-[#475569]">
                      Show Test Parser, sample controls &amp; quota diagnostics
                    </span>
                  </span>
                </span>
                <input
                  type="checkbox"
                  checked={developerMode}
                  onChange={(e) => onToggleDeveloperMode(e.target.checked)}
                  className="w-4 h-4"
                />
              </label>
            </div>

            {/* Keyboard shortcuts cheat sheet */}
            <div className="mt-4 rounded-xl bg-[#F8FAFC] border border-[#E2E8F0] p-3.5 text-[12.5px] text-[#334155] space-y-1.5">
              <div className="font-semibold text-[#111827]">Keyboard shortcuts</div>
              <div className="flex justify-between">
                <span>Focus search</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">/</kbd>
              </div>
              <div className="flex justify-between">
                <span>Move between rows</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">j / k</kbd>
              </div>
              <div className="flex justify-between">
                <span>Expand / collapse row</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">Enter</kbd>
              </div>
              <div className="flex justify-between">
                <span>Complete / Got it</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">x</kbd>
              </div>
              <div className="flex justify-between">
                <span>Edit focused row</span>
                <kbd className="font-mono bg-white border border-[#CBD5E1] rounded px-1.5 py-0.5 text-[12px]">e</kbd>
              </div>
            </div>

            {developerMode && (
              <div className="mt-5 pt-4 border-t border-[#E2E8F0] space-y-4">
                {statusInfo && (
                  <div className="rounded-xl bg-[#F5F8FB] border border-[#E2E9F1] p-3.5 space-y-2 text-[12.5px]">
                    <div className="flex justify-between">
                      <span className="text-[#475569]">Timezone</span>
                      <span className="font-mono text-[#111827]">{statusInfo.timezone}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#475569]">Telegram Listener</span>
                      <span className="font-medium text-[#111827]">
                        {statusInfo.telegram_configured ? 'Configured' : 'Not configured (.env)'}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#475569]">Gemini Model</span>
                      <span className="font-mono text-[#111827]">{statusInfo.gemini_model}</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-[#475569]">Free-Tier Usage Today</span>
                      <span className="font-mono text-[#111827]">
                        {statusInfo.requests_today}/{statusInfo.gemini_daily_limit} req ({statusInfo.gemini_quota_pct}%) · {statusInfo.messages_today} msgs
                      </span>
                    </div>
                  </div>
                )}

                <button
                  type="button"
                  onClick={onClearSample}
                  className="w-full min-h-[40px] inline-flex items-center justify-center gap-1.5 rounded-xl bg-white border border-[#CBD5E1] px-3 py-2 text-[12.5px] font-medium text-[#334155] hover:bg-[#F1F5F9] cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  Clear sample items
                </button>

                <div className="flex flex-col">
                  <label className="text-[12.5px] font-medium text-[#334155] mb-1.5">
                    Test parser (simulate messy messages, 1 per line):
                  </label>
                  <textarea
                    value={rawText}
                    onChange={(e) => setRawText(e.target.value)}
                    rows={8}
                    className="w-full rounded-xl border border-[#CBD5E1] bg-[#FAFBFD] p-3 font-mono text-[12px] text-[#111827] focus:outline-none focus:border-[#111827] leading-relaxed"
                  />

                  {errorMsg && (
                    <div className="mt-3 rounded-lg bg-[#FEF2F2] border border-[#FECACA] px-3 py-2 text-[12.5px] text-[#991B1B]">
                      {errorMsg}
                    </div>
                  )}

                  {resultMsg && (
                    <div className="mt-3 rounded-lg bg-[#F0FDF4] border border-[#BBF7D0] px-3 py-2 text-[12.5px] text-[#166534]">
                      {resultMsg}
                    </div>
                  )}

                  <button
                    type="button"
                    disabled={loading}
                    onClick={handleRunTest}
                    className="mt-3 min-h-[40px] inline-flex items-center justify-center gap-2 rounded-xl bg-[#111827] px-4 py-2.5 text-[13px] font-medium text-white hover:bg-[#1E293B] active:scale-[0.98] disabled:opacity-60 cursor-pointer"
                  >
                    {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                    {loading ? 'Calling Gemini Flash...' : 'Run 1-Batch Gemini Extraction'}
                  </button>
                </div>
              </div>
            )}
          </motion.aside>
        </div>
      )}
    </AnimatePresence>
  )
}
