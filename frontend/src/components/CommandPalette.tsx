import { BookOpen, CalendarDays, Layers, Maximize2, PackageSearch, RefreshCw, Search, Settings, X } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { PulseUpdate, SectionKey } from '../types'

interface CommandPaletteProps {
  open: boolean
  updates: PulseUpdate[]
  onClose: () => void
  onSelectSection: (section: SectionKey) => void
  onSelectItem: (item: PulseUpdate) => void
  onSyncNow: () => void
  onToggleFocusMode: () => void
  onOpenSettings: () => void
}

function fuzzyScore(text: string, query: string): number {
  const t = text.toLowerCase()
  const q = query.toLowerCase().trim()
  if (!q) return 1
  if (t.includes(q)) return 100 - t.indexOf(q)
  let ti = 0
  let qi = 0
  let score = 0
  while (ti < t.length && qi < q.length) {
    if (t[ti] === q[qi]) {
      score += 5
      qi++
    }
    ti++
  }
  return qi === q.length ? score : 0
}

export function CommandPalette({
  open,
  updates,
  onClose,
  onSelectSection,
  onSelectItem,
  onSyncNow,
  onToggleFocusMode,
  onOpenSettings,
}: CommandPaletteProps) {
  const reduced = useReducedMotion()
  const inputRef = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')

  useEffect(() => {
    if (open) {
      setQuery('')
      window.setTimeout(() => inputRef.current?.focus(), 30)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  const actions = useMemo(
    () => [
      { id: 'sec-acad', label: 'Go to Academic & Important', icon: BookOpen, run: () => onSelectSection('academic') },
      { id: 'sec-events', label: 'Go to Events & Clubs', icon: CalendarDays, run: () => onSelectSection('events') },
      { id: 'sec-lost', label: 'Go to Lost & Found', icon: PackageSearch, run: () => onSelectSection('lost_found') },
      { id: 'sec-all', label: 'Go to All Updates', icon: Layers, run: () => onSelectSection('all') },
      { id: 'act-focus', label: 'Toggle Focus mode (Overdue + Today)', icon: Maximize2, run: onToggleFocusMode },
      { id: 'act-sync', label: 'Sync Telegram group now', icon: RefreshCw, run: onSyncNow },
      { id: 'act-settings', label: 'Open Settings', icon: Settings, run: onOpenSettings },
    ],
    [onSelectSection, onToggleFocusMode, onSyncNow, onOpenSettings]
  )

  const matchedActions = useMemo(() => {
    if (!query.trim()) return actions.slice(0, 5)
    return actions
      .map((a) => ({ ...a, score: fuzzyScore(a.label, query) }))
      .filter((a) => a.score > 0)
      .sort((a, b) => b.score - a.score)
  }, [actions, query])

  const matchedItems = useMemo(() => {
    if (!query.trim()) return updates.slice(0, 6)
    return updates
      .map((it) => ({
        item: it,
        score: Math.max(
          fuzzyScore(it.title, query),
          fuzzyScore(`${it.subject || ''} ${it.sender_name} ${it.summary}`, query)
        ),
      }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 8)
      .map((x) => x.item)
  }, [updates, query])

  return (
    <AnimatePresence>
      {open && (
        <div
          className="fixed inset-0 z-50 flex items-start justify-center pt-[6vh] sm:pt-[10vh] px-3 sm:px-4"
          role="dialog"
          aria-modal="true"
          aria-label="Quick search and command palette"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.15 }}
            onClick={onClose}
            className="fixed inset-0 bg-[var(--theme-backdrop-scrim)] backdrop-blur-[3px]"
          />

          <motion.div
            initial={reduced ? { opacity: 1 } : { opacity: 0, scale: 0.98, y: -6 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.98, y: -6 }}
            transition={{ duration: reduced ? 0.01 : 0.16, ease: [0.23, 1, 0.32, 1] }}
            className="relative z-10 w-full max-w-xl rounded-[20px] glass-card overflow-hidden"
          >
            <div className="flex items-center gap-2.5 px-4 py-3 border-b border-[var(--theme-border)]">
              <Search className="w-4 h-4 text-[var(--theme-ink-muted)] shrink-0" aria-hidden="true" />
              <input
                ref={inputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search items, subjects, senders, or jump to an action…"
                className="flex-1 bg-transparent text-[14px] text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] focus:outline-none"
              />
              <button
                type="button"
                aria-label="Close search palette"
                onClick={onClose}
                className="w-8 h-8 rounded-lg flex items-center justify-center text-[var(--theme-ink-muted)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

                <div className="max-h-[70dvh] sm:max-h-[60vh] overflow-y-auto p-2.5 space-y-3">
              {matchedItems.length > 0 && (
                <div>
                  <div className="px-2 py-1 text-[12px] font-semibold text-[var(--theme-ink-muted)] tabular-nums">
                    Updates ({matchedItems.length})
                  </div>
                  <div className="space-y-0.5">
                    {matchedItems.map((it) => (
                      <button
                        key={it.id}
                        type="button"
                        onClick={() => {
                          onSelectItem(it)
                          onClose()
                        }}
                        className="w-full min-h-[40px] rounded-xl px-3 py-2 text-left flex items-center justify-between gap-2 hover:bg-[var(--theme-surface-tint)] transition-colors cursor-pointer"
                      >
                        <span className="text-[14px] font-medium text-[var(--theme-ink)] truncate">
                          {it.title}
                        </span>
                        <span className="shrink-0 text-[12px] font-medium text-[var(--theme-ink-muted)]">
                          {it.subject || it.section}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {matchedActions.length > 0 && (
                <div>
                  <div className="px-2 py-1 text-[12px] font-semibold text-[var(--theme-ink-muted)]">
                    Actions
                  </div>
                  <div className="space-y-0.5">
                    {matchedActions.map((act) => {
                      const Icon = act.icon
                      return (
                        <button
                          key={act.id}
                          type="button"
                          onClick={() => {
                            act.run()
                            onClose()
                          }}
                          className="w-full min-h-[40px] rounded-xl px-3 py-2 text-left flex items-center gap-2.5 hover:bg-[var(--theme-surface-tint)] text-[13.5px] font-medium text-[var(--theme-ink-strong)] transition-colors cursor-pointer"
                        >
                          <Icon className="w-4 h-4 text-[var(--theme-ink-muted)]" aria-hidden="true" />
                          <span>{act.label}</span>
                        </button>
                      )
                    })}
                  </div>
                </div>
              )}

              {matchedItems.length === 0 && matchedActions.length === 0 && (
                <div className="py-8 text-center text-[13px] text-[var(--theme-ink-muted)]">
                  No matching items or actions
                </div>
              )}
            </div>
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
