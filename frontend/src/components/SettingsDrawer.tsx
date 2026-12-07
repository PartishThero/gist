import { useEffect, useState } from 'react'
import { Download, Keyboard, Trash2, X } from 'lucide-react'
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
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/35 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Settings"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      <div className="flex h-full w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Settings</h2>
            <p className="text-xs text-slate-500">Browser-only workspace preferences</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close settings"
            className="rounded-lg p-1.5 text-slate-500 transition hover:bg-slate-100 hover:text-slate-900"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {/* Connections quick jump */}
          <section className="space-y-2">
            <h3 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
              Sources &amp; API Keys
            </h3>
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 text-xs text-slate-600">
              <p>
                Telegram:{' '}
                <strong className="text-slate-900">
                  {workspace.telegram.sessionString
                    ? workspace.telegram.displayName || 'Connected'
                    : 'Not connected'}
                </strong>
              </p>
              <p className="mt-1">
                Gemini Key:{' '}
                <strong className="text-slate-900">
                  {workspace.geminiApiKey ? 'Configured in browser' : 'Not set'}
                </strong>
              </p>
              <p className="mt-1">
                Monitored groups:{' '}
                <strong className="text-slate-900">
                  {workspace.groups.filter((g) => g.enabled).length}
                </strong>
              </p>
              <button
                type="button"
                onClick={() => {
                  onClose()
                  onOpenConnections('telegram')
                }}
                className="mt-3 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-slate-800"
              >
                Manage Connections
              </button>
            </div>
          </section>

          {/* Preferences */}
          <section className="space-y-3">
            <h3 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
              Display &amp; Timezone
            </h3>

            <div>
              <label
                htmlFor="settings-timezone-select"
                className="mb-1 block text-xs font-medium text-slate-700"
              >
                Planner Timezone
              </label>
              <select
                id="settings-timezone-select"
                value={workspace.timezone}
                onChange={(e) => onChangeTimezone(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 outline-none focus:border-slate-900"
              >
                {tzChoices.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </div>

            <label className="flex cursor-pointer items-center justify-between rounded-xl border border-slate-200 px-3.5 py-2.5">
              <div>
                <p className="text-xs font-medium text-slate-900">Analog Clock Widget</p>
                <p className="text-[11px] text-slate-500">Show desktop live clock in sidebar</p>
              </div>
              <input
                type="checkbox"
                checked={analogClockEnabled}
                onChange={onToggleAnalogClock}
                className="h-4 w-4 accent-slate-900"
              />
            </label>
          </section>

          {/* Keyboard shortcuts */}
          <section className="space-y-2">
            <h3 className="inline-flex items-center gap-1.5 text-xs font-semibold tracking-wide text-slate-500 uppercase">
              <Keyboard className="h-3.5 w-3.5" />
              Shortcuts
            </h3>
            <div className="grid grid-cols-2 gap-1.5 rounded-xl border border-slate-200 bg-slate-50/60 p-3 text-[11px] text-slate-600">
              <span>Command palette</span>
              <span className="text-right font-mono font-medium text-slate-900">⌘K / Ctrl+K</span>
              <span>Search items</span>
              <span className="text-right font-mono font-medium text-slate-900">/</span>
              <span>Quick add task</span>
              <span className="text-right font-mono font-medium text-slate-900">N</span>
              <span>Sync Telegram</span>
              <span className="text-right font-mono font-medium text-slate-900">S</span>
            </div>
          </section>

          {/* Local Backup & Reset */}
          <section className="space-y-2 border-t border-slate-200 pt-4">
            <h3 className="text-xs font-semibold tracking-wide text-slate-500 uppercase">
              Local Data
            </h3>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleExportWorkspace}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-800 transition hover:bg-slate-50"
              >
                <Download className="h-3.5 w-3.5" />
                Export JSON Backup
              </button>

              {!confirmClear ? (
                <button
                  type="button"
                  onClick={() => setConfirmClear(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-white px-3 py-2 text-xs font-semibold text-rose-600 transition hover:bg-rose-50"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Clear Local Data
                </button>
              ) : (
                <div className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2">
                  <span className="text-xs font-medium text-rose-700">Erase browser data?</span>
                  <button
                    type="button"
                    onClick={() => {
                      onClearWorkspace()
                      setConfirmClear(false)
                      onClose()
                    }}
                    className="rounded-lg bg-rose-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-rose-700"
                  >
                    Confirm
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmClear(false)}
                    className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs font-medium text-slate-700"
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
