import {
  ChevronDown,
  ChevronRight,
  Download,
  Key,
  MessageSquare,
  Trash2,
  Upload,
  Users,
  X,
} from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useRef, useState } from 'react'
import type { LocalWorkspace } from '../lib/localStore'

export type ThemeId =
  | 'default'
  | 'moss-light'
  | 'moss-night'
  | 'teal-parchment'
  | 'teal-night'
  | 'olive-vanilla'
  | 'vanilla-dusk'
  | 'cloudy-oxide'
  | 'oxide-night'
  | 'indigo-dawn'
  | 'midnight-indigo'
  | 'botanical-light'
  | 'botanical-plum'
  | 'sandstone'
  | 'sandstone-night'
  | 'rose-quartz'
  | 'rosewood-night'
  | 'lavender-mist'
  | 'lavender-night'
  | 'sea-glass'
  | 'sea-glass-night'
  | 'graphite'

// Order: default first, then each theme followed by its dark version.
const THEME_OPTIONS: { id: ThemeId; name: string; swatches: [string, string, string] }[] = [
  { id: 'default', name: 'System Default (Auto)', swatches: ['#354C2B', '#A4B17B', '#E6EAD0'] },

  { id: 'moss-light', name: 'Moss Light', swatches: ['#354C2B', '#A4B17B', '#E6EAD0'] },
  { id: 'moss-night', name: 'Moss Night', swatches: ['#4E653D', '#283921', '#111A0E'] },

  { id: 'teal-parchment', name: 'Stormy Teal & Parchment', swatches: ['#16697A', '#489FB5', '#EDE7E3'] },
  { id: 'teal-night', name: 'Teal Night', swatches: ['#15697D', '#25434E', '#0D1B20'] },

  { id: 'olive-vanilla', name: 'Olive Drab & Vanilla', swatches: ['#505143', '#878568', '#D5CCAB'] },
  { id: 'vanilla-dusk', name: 'Vanilla Dusk', swatches: ['#5F5B49', '#D5CCAB', '#1E1D17'] },

  { id: 'cloudy-oxide', name: 'Cloudy Valley & Red Oxide', swatches: ['#5E1C23', '#849AAD', '#B1C7D4'] },
  { id: 'oxide-night', name: 'Oxide Night', swatches: ['#8E2F3A', '#3D2327', '#181112'] },

  { id: 'indigo-dawn', name: 'Indigo Dawn', swatches: ['#35369C', '#7C679E', '#EFEFF7'] },
  { id: 'midnight-indigo', name: 'Midnight Indigo & Gold', swatches: ['#35369C', '#3F2548', '#C8C793'] },

  { id: 'botanical-light', name: 'Botanical Light', swatches: ['#543A55', '#B6C648', '#F4F1F5'] },
  { id: 'botanical-plum', name: 'Botanical Plum & Lime', swatches: ['#B6C648', '#543A55', '#260729'] },

  { id: 'sandstone', name: 'Sandstone', swatches: ['#9A4A2B', '#D99B72', '#F5ECE4'] },
  { id: 'sandstone-night', name: 'Sandstone Night', swatches: ['#A8512F', '#3F2921', '#1A1310'] },

  { id: 'rose-quartz', name: 'Rose Quartz', swatches: ['#8E3B5A', '#C989A1', '#F7EDF1'] },
  { id: 'rosewood-night', name: 'Rosewood Night', swatches: ['#A04466', '#3D222D', '#191014'] },

  { id: 'lavender-mist', name: 'Lavender Mist', swatches: ['#5B3FA0', '#9E8AD4', '#F1EEF8'] },
  { id: 'lavender-night', name: 'Lavender Night', swatches: ['#6B4FC0', '#2E2646', '#13101C'] },

  { id: 'sea-glass', name: 'Sea Glass', swatches: ['#1F6B54', '#66B098', '#E9F4F0'] },
  { id: 'sea-glass-night', name: 'Sea Glass Night', swatches: ['#1A6F59', '#1F3B34', '#0D1A17'] },

  { id: 'graphite', name: 'Graphite', swatches: ['#46638A', '#2B323C', '#14171C'] },
]

interface SettingsDrawerProps {
  open: boolean
  workspace: LocalWorkspace
  theme: ThemeId
  onChangeTheme: (theme: ThemeId) => void
  analogClockEnabled: boolean
  onToggleAnalogClock: () => void
  onChangeTimezone: (tz: string) => void
  onImportBackup: (rawJson: string) => void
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

const SHORTCUTS: { label: string; keys: string[] }[] = [
  { label: 'Search', keys: ['/'] },
  { label: 'Sync', keys: ['S'] },
  { label: 'Move through items', keys: ['J', 'K'] },
  { label: 'Edit selected item', keys: ['E'] },
]

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <h3 className="px-1 text-[13px] font-semibold text-[var(--theme-ink-body)]">{children}</h3>
  )
}

function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="inline-flex min-w-[24px] items-center justify-center rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-1.5 py-0.5 font-mono text-[11.5px] font-medium text-[var(--theme-ink)] shadow-xs">
      {children}
    </kbd>
  )
}

function ConnectionRow({
  icon,
  label,
  value,
  ok,
  onClick,
}: {
  icon: React.ReactNode
  label: string
  value: string
  ok: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="group flex w-full items-center gap-3 px-3.5 py-3 text-left transition-colors hover:bg-[var(--theme-surface-tint)] cursor-pointer"
    >
      <span
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${
          ok
            ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
            : 'border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-subtle)]'
        }`}
      >
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[13px] font-medium text-[var(--theme-ink)]">{label}</span>
        <span className="block truncate text-[12px] text-[var(--theme-ink-subtle)]">{value}</span>
      </span>
      <ChevronRight
        className="h-4 w-4 shrink-0 text-[var(--theme-ink-subtle)] transition-transform group-hover:translate-x-0.5"
        aria-hidden="true"
      />
    </button>
  )
}

export function SettingsDrawer({
  open,
  workspace,
  theme,
  onChangeTheme,
  analogClockEnabled,
  onToggleAnalogClock,
  onChangeTimezone,
  onImportBackup,
  onClearWorkspace,
  onOpenConnections,
  onClose,
}: SettingsDrawerProps) {
  const [confirmClear, setConfirmClear] = useState(false)
  const [importErr, setImportErr] = useState<string | null>(null)
  const reduced = useReducedMotion()
  const closeBtnRef = useRef<HTMLButtonElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const previousFocusRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    if (!open) {
      setConfirmClear(false)
      setImportErr(null)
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

  const telegramOk = Boolean(workspace.telegram.sessionString)
  const geminiOk = Boolean(workspace.geminiApiKey)
  const groupCount = workspace.groups.filter((g) => g.enabled).length

  function jump(tab: 'telegram' | 'gemini' | 'groups') {
    onClose()
    onOpenConnections(tab)
  }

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

  async function handleImportFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setImportErr(null)
    try {
      const text = await file.text()
      onImportBackup(text)
      onClose()
    } catch (err) {
      setImportErr(err instanceof Error ? err.message : 'Failed to import backup file.')
    }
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
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.2, ease: EASE_OUT_EXPO }}
            onClick={onClose}
            className="fixed inset-0 bg-[var(--theme-backdrop-scrim)] backdrop-blur-[6px]"
            aria-hidden="true"
          />

          <motion.div
            initial={reduced ? { opacity: 0 } : { x: '100%' }}
            animate={reduced ? { opacity: 1 } : { x: 0 }}
            exit={reduced ? { opacity: 0 } : { x: '100%' }}
            transition={{ duration: reduced ? 0.01 : 0.28, ease: EASE_DRAWER }}
            className="relative z-10 flex h-full w-full flex-col overflow-hidden drawer-surface sm:max-w-[400px] sm:rounded-l-[24px]"
          >
            <div className="flex items-center justify-between px-5 pb-3 pt-5 sm:px-6">
              <h2 className="text-lg font-semibold tracking-tight text-[var(--theme-ink)]">Settings</h2>
              <button
                ref={closeBtnRef}
                type="button"
                onClick={onClose}
                aria-label="Close settings"
                className="-mr-1.5 rounded-xl p-2 ui-btn-ghost"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 space-y-6 overflow-y-auto px-5 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-2 sm:px-6">
              {/* Connections */}
              <section className="space-y-2">
                <SectionTitle>Connections</SectionTitle>
                <div className="divide-y divide-[var(--theme-border-subtle)] overflow-hidden rounded-2xl border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)]">
                  <ConnectionRow
                    icon={<MessageSquare className="h-4 w-4" />}
                    label="Telegram"
                    ok={telegramOk}
                    value={telegramOk ? workspace.telegram.displayName || 'Connected' : 'Not connected'}
                    onClick={() => jump('telegram')}
                  />
                  <ConnectionRow
                    icon={<Key className="h-4 w-4" />}
                    label="Gemini key"
                    ok={geminiOk}
                    value={geminiOk ? 'Saved' : 'Not set'}
                    onClick={() => jump('gemini')}
                  />
                  <ConnectionRow
                    icon={<Users className="h-4 w-4" />}
                    label="Groups"
                    ok={groupCount > 0}
                    value={groupCount > 0 ? `${groupCount} monitored` : 'None selected'}
                    onClick={() => jump('groups')}
                  />
                </div>
              </section>

              {/* Display */}
              <section className="space-y-2">
                <SectionTitle>Display</SectionTitle>
                <div className="space-y-3 rounded-2xl border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] p-3.5">
                  <div>
                    <label className="mb-1.5 block text-[12.5px] font-medium text-[var(--theme-ink-body)]">
                      Color Theme
                    </label>
                    <div className="grid max-h-56 grid-cols-1 gap-1.5 overflow-y-auto pr-1">
                      {THEME_OPTIONS.map((t) => {
                        const active = theme === t.id
                        return (
                          <button
                            key={t.id}
                            type="button"
                            onClick={() => onChangeTheme(t.id)}
                            data-active={active}
                            className="flex items-center justify-between rounded-xl px-3 py-2 text-left text-[12.5px] font-medium ui-btn-tonal"
                          >
                            <span>{t.name}</span>
                            <span className="flex items-center gap-1 shrink-0" aria-hidden="true">
                              {t.swatches.map((hex) => (
                                <span
                                  key={hex}
                                  className="h-3.5 w-3.5 rounded-full border border-black/15"
                                  style={{ backgroundColor: hex }}
                                />
                              ))}
                            </span>
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  <div>
                    <label
                      htmlFor="settings-timezone-select"
                      className="mb-1.5 block text-[12.5px] font-medium text-[var(--theme-ink-body)]"
                    >
                      Timezone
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
                        className="pointer-events-none absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--theme-ink-muted)]"
                        aria-hidden="true"
                      />
                    </div>
                  </div>

                  <div className="flex items-center justify-between gap-3 border-t border-[var(--theme-border-subtle)] pt-3">
                    <span className="text-[13px] font-medium text-[var(--theme-ink)]">Analog clock</span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={analogClockEnabled}
                      aria-label="Analog clock"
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
                </div>
              </section>

              {/* Shortcuts */}
              <section className="space-y-2">
                <SectionTitle>Shortcuts</SectionTitle>
                <ul className="divide-y divide-[var(--theme-border-subtle)] overflow-hidden rounded-2xl border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)]">
                  {SHORTCUTS.map((s) => (
                    <li
                      key={s.label}
                      className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-[12.5px] text-[var(--theme-ink-body)]"
                    >
                      <span>{s.label}</span>
                      <span className="flex items-center gap-1">
                        {s.keys.map((k) => (
                          <Kbd key={k}>{k}</Kbd>
                        ))}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>

              {/* Data */}
              <section className="space-y-2">
                <SectionTitle>Your data</SectionTitle>
                <div className="space-y-2">
                  <button
                    type="button"
                    onClick={handleExportWorkspace}
                    className="ui-control ui-btn-tonal flex w-full items-center justify-center gap-2 px-3.5"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Export backup
                  </button>

                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="application/json,.json"
                    onChange={handleImportFileChange}
                    className="hidden"
                  />
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    className="ui-control ui-btn-tonal flex w-full items-center justify-center gap-2 px-3.5"
                  >
                    <Upload className="h-3.5 w-3.5" />
                    Import backup
                  </button>

                  {importErr && (
                    <p className="rounded-lg bg-[var(--theme-danger-bg)] px-3 py-2 text-[12px] font-medium text-[var(--theme-danger-ink)]">
                      {importErr}
                    </p>
                  )}

                  {!confirmClear ? (
                    <button
                      type="button"
                      onClick={() => setConfirmClear(true)}
                      className="ui-control flex w-full items-center justify-center gap-2 bg-[var(--theme-surface-soft)] px-3.5 text-[var(--theme-danger-ink)] hover:bg-[var(--theme-danger-bg)]"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Clear local data
                    </button>
                  ) : (
                    <div
                      role="alert"
                      className="flex items-center justify-between gap-2 rounded-xl bg-[var(--theme-danger-bg)] px-3.5 py-2.5"
                    >
                      <span className="text-[12.5px] font-medium text-[var(--theme-danger-ink)]">
                        Erase everything?
                      </span>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            onClearWorkspace()
                            setConfirmClear(false)
                            onClose()
                          }}
                          className="min-h-[32px] rounded-lg bg-[var(--theme-danger-solid)] px-3 py-1 text-[12px] font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-danger-solid-hover)] active:scale-[0.98] cursor-pointer"
                        >
                          Erase
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmClear(false)}
                          className="min-h-[32px] rounded-lg bg-[var(--theme-surface-elevated)] px-3 py-1 text-[12px] font-medium text-[var(--theme-ink-body)] transition hover:bg-[var(--theme-surface-tint)] cursor-pointer"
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