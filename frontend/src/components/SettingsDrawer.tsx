import { useEffect, useState } from 'react'
import { ChevronDown, Download, Keyboard, Trash2, X } from 'lucide-react'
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

  useEffect(() => {
    if (!open) {
      setConfirmClear(false)
      return
    }
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleEsc)
    return () => window.removeEventListener('keydown', handleEsc)
  }, [open, onClose])

  if (!open) return null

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
    <div
      className="fixed inset-0 z-50 flex justify-end bg-[var(--theme-backdrop-scrim)] backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Settings"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="flex h-full w-full sm:max-w-md flex-col border-l border-[var(--theme-border)] bg-[var(--theme-surface-overlay)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--theme-border)] px-5 sm:px-6 py-4">
          <div>
            <h2 className="text-base font-semibold text-[var(--theme-ink)]">Settings</h2>
            <p className="text-xs text-[var(--theme-ink-subtle)]">Browser-only workspace preferences</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="rounded-lg p-1.5 text-[var(--theme-ink-muted)] transition hover:bg-[var(--theme-surface-tint)] hover:text-[var(--theme-ink)] cursor-pointer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-5 sm:px-6 py-5 pb-[max(1.25rem,env(safe-area-inset-bottom))]">
          {/* Connections quick jump */}
          <section className="space-y-2">
            <h3 className="text-xs font-semibold tracking-wide text-[var(--theme-ink-subtle)] uppercase">
              Sources &amp; API Keys
            </h3>
            <div className="rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] p-3.5 text-xs text-[var(--theme-ink-body)]">
              <p>
                Telegram:{' '}
                <strong className="text-[var(--theme-ink)]">
                  {workspace.telegram.sessionString
                    ? workspace.telegram.displayName || 'Connected'
                    : 'Not connected'}
                </strong>
              </p>
              <p className="mt-1">
                Gemini Key:{' '}
                <strong className="text-[var(--theme-ink)]">
                  {workspace.geminiApiKey ? 'Configured in browser' : 'Not set'}
                </strong>
              </p>
              <p className="mt-1">
                Monitored groups:{' '}
                <strong className="text-[var(--theme-ink)] tabular-nums">
                  {workspace.groups.filter((g) => g.enabled).length}
                </strong>
              </p>
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenConnections('telegram')
                }}
                className="mt-3 min-h-[36px] rounded-xl bg-[var(--theme-accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--theme-accent-ink)] transition hover:bg-[var(--theme-accent-hover)] cursor-pointer"
              >
                Manage Connections
              </button>
            </div>
          </section>

          {/* Preferences */}
          <section className="space-y-3">
            <h3 className="text-xs font-semibold tracking-wide text-[var(--theme-ink-subtle)] uppercase">
              Display &amp; Timezone
            </h3>

            <div>
              <label
                htmlFor="settings-timezone-select"
                className="mb-1 block text-xs font-medium text-[var(--theme-ink-body)]"
              >
                Planner Timezone
              </label>
              <div className="relative">
                <select
                  id="settings-timezone-select"
                  value={workspace.timezone}
                  onChange={(e) => onChangeTimezone(e.target.value)}
                  className="w-full h-[38px] appearance-none rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] pl-3 pr-8 text-xs text-[var(--theme-ink)] outline-none focus:border-[var(--theme-accent-mid)] cursor-pointer"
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

            <label className="flex cursor-pointer items-center justify-between rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3.5 py-2.5">
              <div>
                <p className="text-xs font-medium text-[var(--theme-ink)]">Analog Clock Widget</p>
                <p className="text-xs text-[var(--theme-ink-subtle)]">Show live clock in sidebar</p>
              </div>
              <input
                type="checkbox"
                checked={analogClockEnabled}
                onChange={onToggleAnalogClock}
                className="h-4 w-4 accent-[var(--theme-accent)]"
              />
            </label>
          </section>

          {/* Keyboard shortcuts */}
          <section className="space-y-2">
            <h3 className="inline-flex items-center gap-1.5 text-xs font-semibold tracking-wide text-[var(--theme-ink-subtle)] uppercase">
              <Keyboard className="h-3.5 w-3.5" />
              Shortcuts
            </h3>
            <div className="grid grid-cols-2 gap-1.5 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] p-3 text-xs text-[var(--theme-ink-body)]">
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
          <section className="space-y-2 border-t border-[var(--theme-border)] pt-4">
            <h3 className="text-xs font-semibold tracking-wide text-[var(--theme-ink-subtle)] uppercase">
              Local Data
            </h3>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleExportWorkspace}
                className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-xs font-semibold text-[var(--theme-ink-body)] transition hover:bg-[var(--theme-surface-tint)] cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" />
                Export JSON Backup
              </button>

              {!confirmClear ? (
                <button
                  type="button"
                  onClick={() => setConfirmClear(true)}
                  className="min-h-[38px] inline-flex items-center gap-1.5 rounded-xl border border-[var(--theme-danger-border)] bg-[var(--theme-surface-elevated)] px-3 py-2 text-xs font-semibold text-[var(--theme-danger-ink)] transition hover:bg-[var(--theme-danger-bg)] cursor-pointer"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Clear Local Data
                </button>
              ) : (
                <div className="flex items-center gap-2 rounded-xl border border-[var(--theme-danger-border)] bg-[var(--theme-danger-bg)] px-3 py-2">
                  <span className="text-xs font-medium text-[var(--theme-danger-ink)]">Erase browser data?</span>
                  <button
                    type="button"
                    onClick={() => {
                      onClearWorkspace()
                      setConfirmClear(false)
                      onClose()
                    }}
                    className="rounded-lg bg-[var(--theme-danger-solid)] px-2.5 py-1 text-xs font-semibold text-[var(--theme-accent-ink)] hover:bg-[var(--theme-danger-solid-hover)] cursor-pointer"
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmClear(false)}
                    className="rounded-lg border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] px-2 py-1 text-xs font-medium text-[var(--theme-ink-body)] cursor-pointer"
                  >
                    Cancel
                  </button>
                </div>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  )
}
