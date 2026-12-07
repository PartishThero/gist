import { ChevronDown, Download, Keyboard, Trash2, X } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useRef, useState } from 'react'
import type { LocalWorkspace } from '../lib/localStore'

interface SettingsDrawerProps {
  open: boolean
  workspace: LocalWorkspace
  analogClockEnabled: boolean
  onToggleAnalogClock: () => void
  onChangeTimezone: (tz: string) => void
  onClearWorkspace: () => void
  onOpenConnections: (tab: 'telegram' | 'gemini' | 'groups') => void
  onClose: () => void
}

const EASE_DRAWER: [number, number, number, number] = [0.32, 0.72, 0, 1]
const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]

const TIMEZONE_OPTIONS = [
  'Asia/Kolkata',
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Dubai',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Australia/Sydney',
]

export function SettingsDrawer({
  open,
  workspace,
  analogClockEnabled,
  onToggleAnalogClock,
  onChangeTimezone,
  onClearWorkspace,
  onOpenConnections,
  onClose,
}: SettingsDrawerProps) {
  const [confirmClear, setConfirmClear] = useState(false)
  const reduced = useReducedMotion()
  const closeBtnRef = useRef<HTMLButtonElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) {
      setConfirmClear(false)
      if (previousFocusRef.current) {
        previousFocusRef.current.focus()
        previousFocusRef.current = null
      }
      return
    }
    previousFocusRef.current = document.activeElement as HTMLElement | null
    const focusTimer = window.setTimeout(() => closeBtnRef.current?.focus(), 60)

    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleEsc)
    return () => {
      window.clearTimeout(focusTimer)
      window.removeEventListener('keydown', handleEsc)
    }
  }, [open, onClose])

  const browserTz = (() => {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || ''
    } catch {
      return ''
    }
  })()

  const tzChoices = Array.from(
    new Set([workspace.timezone || 'Asia/Kolkata', browserTz, ...TIMEZONE_OPTIONS].filter(Boolean))
  )

  function handleExportWorkspace() {
    const exportPayload = {
      exported_at: new Date().toISOString(),
      timezone: workspace.timezone,
      groups: workspace.groups,
      updates: workspace.updates,
      lastSyncedAt: workspace.lastSyncedAt,
    }
    const blob = new Blob([JSON.stringify(exportPayload, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `gist-backup-${new Date().toISOString().slice(0, 10)}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-50 flex justify-end"
          role="dialog"
          aria-modal="true"
          aria-label="Settings"
        >
          {/* Blurred backdrop overlay */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.2, ease: EASE_OUT_EXPO }}
            onClick={onClose}
            className="fixed inset-0 bg-[var(--theme-backdrop-scrim)] backdrop-blur-[6px]"
            aria-hidden="true"
          />

          {/* Sliding drawer surface */}
          <motion.div
            initial={reduced ? { opacity: 0 } : { x: '100%' }}
            animate={reduced ? { opacity: 1 } : { x: 0 }}
            exit={reduced ? { opacity: 0 } : { x: '100%' }}
            transition={{
              duration: reduced ? 0.01 : 0.28,
              ease: EASE_DRAWER,
            }}
            className="relative z-10 flex h-full w-full sm:max-w-[400px] sm:rounded-l-[24px] overflow-hidden flex-col drawer-surface"
          >
            <div className="flex items-center justify-between border-b border-[var(--theme-border-subtle)] px-5 sm:px-6 py-4">
              <div>
                <h2 className="text-[16px] font-semibold text-[var(--theme-ink)]">Settings</h2>
                <p className="text-[12px] text-[var(--theme-ink-subtle)]">
                  Browser-only workspace preferences
                </p>
              </div>
              <button
                ref={closeBtnRef}
                type="button"
                onClick={onClose}
                aria-label="Close settings"
                className="rounded-xl p-1.5 ui-btn-ghost"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 space-y-6 overflow-y-auto px-5 sm:px-6 py-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]">
              {/* Connections quick jump */}
              <section className="space-y-2.5">
                <h3 className="text-[11.5px] font-semibold tracking-wider text-[var(--theme-ink-subtle)] uppercase">
                  Sources &amp; API Keys
                </h3>
                <div className="rounded-2xl bg-[var(--theme-surface-soft)] p-4 text-[12.5px] text-[var(--theme-ink-body)] space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span>Telegram</span>
                    <strong className="font-semibold text-[var(--theme-ink)]">
                      {workspace.telegram.sessionString
                        ? workspace.telegram.displayName || 'Connected'
                        : 'Not connected'}
                    </strong>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Gemini Key</span>
                    <strong className="font-semibold text-[var(--theme-ink)]">
                      {workspace.geminiApiKey ? 'Configured in browser' : 'Not set'}
                    </strong>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span>Monitored groups</span>
                    <strong className="font-mono font-semibold text-[var(--theme-ink)] tabular-nums">
                      {workspace.groups.filter((g) => g.enabled).length}
                    </strong>
                  </div>
                  <div className="pt-2">
                    <button
                      type="button"
                      onClick={() => {
                        onClose()
                        onOpenConnections('telegram')
                      }}
                      className="w-full min-h-[38px] rounded-xl px-3.5 py-1.5 text-[12.5px] ui-btn-primary"
                    >
                      Manage Connections
                    </button>
                  </div>
                </div>
              </section>

              {/* Preferences */}
              <section className="space-y-3 border-t border-[var(--theme-border-subtle)] pt-5">
                <h3 className="text-[11.5px] font-semibold tracking-wider text-[var(--theme-ink-subtle)] uppercase">
                  Display &amp; Timezone
                </h3>

                <div>
                  <label
                    htmlFor="settings-timezone-select"
                    className="mb-1.5 block text-[12.5px] font-medium text-[var(--theme-ink-body)]"
                  >
                    Planner Timezone
                  </label>
                  <div className="relative">
                    <select
                      id="settings-timezone-select"
                      value={workspace.timezone}
                      onChange={(e) => onChangeTimezone(e.target.value)}
                      className="ui-control ui-btn-tonal w-full appearance-none pl-3 pr-8 text-[12.5px] text-[var(--theme-ink)]"
                    >
                      {tzChoices.map((tz) => (
                        <option key={tz} value={tz}>
                          {tz}
                        </option>
                      ))}
                    </select>
                    <ChevronDown
                      className="w-3.5 h-3.5 text-[var(--theme-ink-muted)] pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
                      aria-hidden="true"
                    />
                  </div>
                </div>

                <div className="flex items-center justify-between rounded-2xl bg-[var(--theme-surface-soft)] px-4 py-3">
                  <div>
                    <p className="text-[13px] font-medium text-[var(--theme-ink)]">Analog Clock Widget</p>
                    <p className="text-[12px] text-[var(--theme-ink-subtle)]">Show live clock in sidebar</p>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={analogClockEnabled}
                    aria-label="Toggle analog clock widget"
                    onClick={onToggleAnalogClock}
                    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full p-0.5 transition-colors duration-200 cursor-pointer ${
                      analogClockEnabled
                        ? 'bg-[var(--theme-accent)]'
                        : 'bg-[var(--theme-chip-active-bg)]'
                    }`}
                  >
                    <span
                      className={`inline-block h-5 w-5 rounded-full bg-[var(--theme-surface-elevated)] shadow-xs transition-transform duration-200 ${
                        analogClockEnabled ? 'translate-x-5' : 'translate-x-0'
                      }`}
                    />
                  </button>
                </div>
              </section>

              {/* Keyboard shortcuts */}
              <section className="space-y-2.5 border-t border-[var(--theme-border-subtle)] pt-5">
                <h3 className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold tracking-wider text-[var(--theme-ink-subtle)] uppercase">
                  <Keyboard className="h-3.5 w-3.5" />
                  Shortcuts
                </h3>
                <div className="grid grid-cols-2 gap-y-2 gap-x-3 rounded-2xl bg-[var(--theme-surface-soft)] p-3.5 text-[12.5px] text-[var(--theme-ink-body)]">
                  <span>Command palette</span>
                  <span className="text-right font-mono font-medium text-[var(--theme-ink)]">⌘K / Ctrl+K</span>
                  <span>Search items</span>
                  <span className="text-right font-mono font-medium text-[var(--theme-ink)]">/</span>
                  <span>Quick add task</span>
                  <span className="text-right font-mono font-medium text-[var(--theme-ink)]">N</span>
                  <span>Sync Telegram</span>
                  <span className="text-right font-mono font-medium text-[var(--theme-ink)]">S</span>
                </div>
              </section>

              {/* Local Backup & Reset */}
              <section className="space-y-2.5 border-t border-[var(--theme-border-subtle)] pt-5">
                <h3 className="text-[11.5px] font-semibold tracking-wider text-[var(--theme-ink-subtle)] uppercase">
                  Local Data
                </h3>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={handleExportWorkspace}
                    className="ui-control ui-btn-tonal inline-flex items-center gap-1.5 px-3.5"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Export JSON Backup
                  </button>

                  {!confirmClear ? (
                    <button
                      type="button"
                      onClick={() => setConfirmClear(true)}
                      className="ui-control inline-flex items-center gap-1.5 bg-[var(--theme-surface-soft)] px-3.5 text-[var(--theme-danger-ink)] hover:bg-[var(--theme-danger-bg)]"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Clear Local Data
                    </button>
                  ) : (
                    <div className="flex w-full items-center justify-between gap-2 rounded-xl bg-[var(--theme-danger-bg)] px-3.5 py-2.5">
                      <span className="text-[12.5px] font-medium text-[var(--theme-danger-ink)]">
                        Erase browser data?
                      </span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            onClearWorkspace()
                            setConfirmClear(false)
                            onClose()
                          }}
                          className="min-h-[32px] rounded-lg bg-[var(--theme-danger-solid)] px-2.5 py-1 text-[12px] font-semibold text-[var(--theme-accent-ink)] hover:bg-[var(--theme-danger-solid-hover)] active:scale-[0.98] transition cursor-pointer"
                        >
                          Confirm
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmClear(false)}
                          className="min-h-[32px] rounded-lg px-2.5 py-1 text-[12px] font-medium bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)] transition cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </section>
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
