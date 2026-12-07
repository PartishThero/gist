import {
  AlertTriangle,
  ChevronDown,
  Clock,
  ExternalLink,
  FileText,
  GripVertical,
  History,
  Paperclip,
  Pencil,
  Pin,
  Quote,
  Sparkles,
  Trash2,
  User,
} from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useState } from 'react'
import type { PulseUpdate, UpdateKind, UpdateStatus } from '../types'
import {
  formatDueChip,
  formatRelativeAge,
  getSubjectDotColor,
  truncateAtWordBoundary,
} from '../utils/grouping'

export interface EditFieldsPayload {
  title: string
  due_date: string | null
  due_time: string | null
  section: 'academic' | 'events' | 'lost_found'
  kind: UpdateKind
  subject: string | null
}

interface UpdateRowProps {
  item: PulseUpdate
  timezone: string
  availableSubjects?: string[]
  showGroupBadge?: boolean
  isFocused?: boolean
  isDragging?: boolean
  draggableEnabled?: boolean
  forceEditTrigger?: number
  onStatusChange: (id: string, nextStatus: UpdateStatus) => void
  onAcknowledge: (id: string) => void
  onKeepPinned: (id: string) => void
  onDismiss: (item: PulseUpdate) => void
  onEditSave: (id: string, fields: EditFieldsPayload) => Promise<void>
  onAcceptSuggestion: (id: string) => void
  onIgnoreSuggestion: (id: string) => void
  onDragStartItem?: (id: string) => void
  onDropOnItem?: (targetId: string) => void
  onMoveStep?: (id: string, direction: 'up' | 'down') => void
}

const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]
const ADD_NEW_SUBJECT = '__add_new__'

export function UpdateRow({
  item,
  timezone,
  availableSubjects = [],
  showGroupBadge = false,
  isFocused = false,
  isDragging = false,
  draggableEnabled = false,
  forceEditTrigger = 0,
  onStatusChange,
  onAcknowledge,
  onKeepPinned,
  onDismiss,
  onEditSave,
  onAcceptSuggestion,
  onIgnoreSuggestion,
  onDragStartItem,
  onDropOnItem,
  onMoveStep,
}: UpdateRowProps) {
  const [expanded, setExpanded] = useState(false)
  const [showFullQuote, setShowFullQuote] = useState(false)
  const [editing, setEditing] = useState(false)
  const [savingEdit, setSavingEdit] = useState(false)
  const reduced = useReducedMotion()

  const [draftTitle, setDraftTitle] = useState(item.title)
  const [draftDate, setDraftDate] = useState(item.due_date || '')
  const [draftTime, setDraftTime] = useState(item.due_time || '')
  const [draftSection, setDraftSection] = useState(item.section)
  const [draftKind, setDraftKind] = useState<UpdateKind>(item.kind)

  const subjectOptions = Array.from(
    new Set([...availableSubjects, ...(item.subject ? [item.subject] : [])])
  ).sort()

  const [subjectChoice, setSubjectChoice] = useState<string>(item.subject || '')
  const [customSubject, setCustomSubject] = useState('')

  useEffect(() => {
    setDraftTitle(item.title)
    setDraftDate(item.due_date || '')
    setDraftTime(item.due_time || '')
    setDraftSection(item.section)
    setDraftKind(item.kind)
    setSubjectChoice(item.subject || '')
    setCustomSubject('')
  }, [item])

  useEffect(() => {
    if (forceEditTrigger > 0 && isFocused) {
      setExpanded(true)
      setEditing(true)
    }
  }, [forceEditTrigger, isFocused])

  const isPastOrDone = item.lifecycle === 'past' || item.status === 'done' || Boolean(item.acknowledged_at)
  const isOverdue = item.lifecycle === 'overdue'
  const isToday = item.lifecycle === 'today'
  const isUrgent = Boolean(item.is_urgent) && !isPastOrDone
  const showUrgentBadge = isUrgent && item.lifecycle !== 'overdue' && item.lifecycle !== 'today'
  const dueChip = formatDueChip(item, timezone)
  const latestHistory = item.history && item.history.length > 0 ? item.history[item.history.length - 1] : null
  const quoteInfo = truncateAtWordBoundary(item.original_excerpt || '', 140)

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    if (!draftTitle.trim()) return
    const finalSubject =
      subjectChoice === ADD_NEW_SUBJECT ? customSubject.trim() || null : subjectChoice.trim() || null
    setSavingEdit(true)
    try {
      await onEditSave(item.id, {
        title: draftTitle.trim(),
        due_date: draftDate.trim() || null,
        due_time: draftTime.trim() || null,
        section: draftSection,
        kind: draftKind,
        subject: finalSubject,
      })
      setEditing(false)
    } finally {
      setSavingEdit(false)
    }
  }

  const isPinned = item.status === 'pinned'
  const useHatch = isPinned || isDragging || isFocused

  const duePillClass = isOverdue
    ? 'bg-[var(--theme-warning-bg)] border-[var(--theme-warning-border)] text-[var(--theme-warning-ink)]'
    : isToday && !isPastOrDone
      ? 'bg-[var(--theme-today-bg)] border-[var(--theme-today-border)] text-[var(--theme-today-ink)]'
      : 'bg-[var(--theme-surface-tint)] border-[var(--theme-border)] text-[var(--theme-ink-body)]'

  return (
    <div
      data-update-id={item.id}
      draggable={draggableEnabled}
      onDragStart={() => onDragStartItem?.(item.id)}
      onDragOver={(e) => {
        if (draggableEnabled) e.preventDefault()
      }}
      onDrop={() => onDropOnItem?.(item.id)}
      className={`group row-card w-full min-w-0 rounded-2xl border ${
        isFocused ? 'ring-2 ring-[var(--theme-accent-ring)] ring-offset-2 ring-offset-[var(--theme-panel-solid)]' : ''
      } ${
        useHatch
          ? 'hatch-surface border-[var(--theme-border-strong)]'
          : isPastOrDone
            ? 'bg-[var(--theme-done-surface)] border-[var(--theme-done-border)] opacity-75'
            : isOverdue
              ? 'bg-[var(--theme-surface-elevated)] border-[var(--theme-warning-border)]/70'
              : 'bg-[var(--theme-surface-elevated)] border-[var(--theme-border)] hover:border-[var(--theme-border-strong)]'
      } ${isUrgent ? 'row-urgent-accent' : ''}`}
    >
      {/* Collapsed Row: uniform 56-64px height, inset accent keeps checkboxes pixel-aligned */}
      <div className="flex items-center gap-2 px-3 sm:px-4 py-2 min-h-[58px] min-w-0">
        {draggableEnabled && (
          <button
            type="button"
            title="Drag to reorder (or Alt+Up/Down)"
            aria-label={`Reorder ${item.title}`}
            onKeyDown={(e) => {
              if (e.altKey && e.key === 'ArrowUp') {
                e.preventDefault()
                onMoveStep?.(item.id, 'up')
              } else if (e.altKey && e.key === 'ArrowDown') {
                e.preventDefault()
                onMoveStep?.(item.id, 'down')
              }
            }}
            className="hidden sm:flex shrink-0 w-5 h-8 -ml-1.5 items-center justify-center rounded text-[var(--theme-ink-muted)] opacity-0 group-hover:opacity-100 focus-visible:opacity-100 cursor-grab active:cursor-grabbing transition-opacity"
          >
            <GripVertical className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        )}

        {/* Zone 1: "Got it" (active info) or Animated SVG Checkbox */}
        {item.kind === 'info' && !isPastOrDone ? (
          <button
            type="button"
            onClick={() => onAcknowledge(item.id)}
            aria-label={`Got it: ${item.title}`}
            className="shrink-0 min-h-[40px] px-2 -ml-1 rounded-lg text-[12.5px] font-medium inline-flex items-center text-[var(--theme-ink-body)] hover:text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)] transition-colors duration-150 active:scale-95 cursor-pointer"
          >
            <span>Got it</span>
          </button>
        ) : (
          <button
            type="button"
            title={isPastOrDone ? 'Undo' : 'Mark done'}
            aria-label={isPastOrDone ? `Undo: ${item.title}` : `Mark ${item.title} done`}
            onClick={() => onStatusChange(item.id, isPastOrDone ? 'active' : 'done')}
            className="shrink-0 w-10 h-10 -ml-1.5 rounded-lg flex items-center justify-center active:scale-90 transition-transform duration-150 cursor-pointer"
          >
            <span
              className={`w-[20px] h-[20px] rounded-md border flex items-center justify-center transition-colors duration-150 ${
                isPastOrDone
                  ? 'bg-[var(--theme-accent)] border-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
                  : 'bg-[var(--theme-surface-elevated)] border-[var(--theme-border-strong)] text-transparent hover:border-[var(--theme-accent-mid)]'
              }`}
            >
              {isPastOrDone && (
                <svg viewBox="0 0 20 20" className="w-3.5 h-3.5" fill="none" aria-hidden="true">
                  <motion.path
                    d="M4.5 10.5L8.2 14.2L15.5 6.2"
                    stroke="currentColor"
                    strokeWidth="2.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    initial={reduced ? { pathLength: 1 } : { pathLength: 0 }}
                    animate={{ pathLength: 1 }}
                    transition={{ duration: reduced ? 0 : 0.2, ease: EASE_OUT_EXPO }}
                  />
                </svg>
              )}
            </span>
          </button>
        )}

        {/* Zone 2 & 3 Trigger */}
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="flex-1 min-w-0 min-h-[42px] flex flex-wrap sm:flex-nowrap items-center justify-between gap-x-3 gap-y-1.5 text-left rounded-lg px-1 py-1 cursor-pointer"
        >
          {/* Zone 2: Category dot + label, 15px Title, quiet group chip, indicators */}
          <div className="min-w-0 flex items-center gap-2.5 flex-1 overflow-hidden">
            {item.subject && (
              <span className="inline-flex shrink-0 items-center gap-1.5 text-[12.5px] font-medium text-[var(--theme-ink-muted)]">
                <span
                  className="h-2 w-2 rounded-full shrink-0"
                  style={{ backgroundColor: getSubjectDotColor(item.subject) }}
                  aria-hidden="true"
                />
                <span>{item.subject}</span>
              </span>
            )}

            <span
              className={`text-[15px] font-medium truncate transition-[color,opacity] duration-150 ${
                isPastOrDone
                  ? 'line-through decoration-[var(--theme-ink-muted)] text-[var(--theme-ink-muted)]'
                  : 'text-[var(--theme-ink)]'
              }`}
            >
              {item.title}
            </span>

            {showGroupBadge && item.group_title && (
              <span
                title={`From group: ${item.group_title}`}
                className="hidden md:inline-block shrink-0 max-w-[140px] truncate rounded-md bg-[var(--theme-surface-soft)] px-2 py-0.5 text-[12px] font-medium text-[var(--theme-ink-muted)]"
              >
                {item.group_title}
              </span>
            )}

            {item.has_attachment && (
              <Paperclip
                className="w-3.5 h-3.5 shrink-0 text-[var(--theme-ink-muted)]"
                aria-label="Has attachment"
              />
            )}

            {item.status === 'pinned' && (
              <Pin className="w-3.5 h-3.5 shrink-0 text-[var(--theme-accent-mid)]" aria-label="Pinned" />
            )}

            {item.is_new && !isPastOrDone && (
              <span className="shrink-0 rounded-md bg-[var(--theme-badge-bg)] border border-[var(--theme-badge-border)] px-1.5 py-0.5 text-[12px] font-semibold text-[var(--theme-accent-mid)]">
                New
              </span>
            )}
          </div>

          {/* Zone 3: Consistent right-aligned metadata column */}
          <div className="flex items-center justify-end gap-2 shrink-0 sm:ml-auto sm:min-w-[148px]">
            {item.archive_prompt && (
              <span className="rounded-md bg-[var(--theme-warning-bg)] border border-[var(--theme-warning-border)] px-2 py-0.5 text-[12px] font-medium text-[var(--theme-warning-ink)]">
                Archive?
              </span>
            )}

            {showUrgentBadge && (
              <span className="inline-flex items-center gap-1 rounded-md bg-[var(--theme-warning-bg)] border border-[var(--theme-warning-border)] px-2 py-0.5 text-[12px] font-semibold text-[var(--theme-warning-ink)]">
                <AlertTriangle className="w-3 h-3" aria-hidden="true" />
                Urgent
              </span>
            )}

            {dueChip && (
              <span
                className={`rounded-lg border px-2.5 py-0.5 font-mono text-[12px] font-medium tabular-nums whitespace-nowrap ${duePillClass}`}
              >
                {dueChip}
              </span>
            )}

            <ChevronDown
              className={`w-4 h-4 shrink-0 text-[var(--theme-ink-muted)] transition-transform duration-200 ${
                expanded ? 'rotate-180 text-[var(--theme-ink)]' : ''
              }`}
              aria-hidden="true"
            />
          </div>
        </button>
      </div>

      {/* Expanded Details */}
      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            initial={reduced ? { opacity: 1 } : { height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={reduced ? { opacity: 0 } : { height: 0, opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.2, ease: EASE_OUT_EXPO }}
            style={{ overflow: 'hidden', transformOrigin: 'top' }}
          >
            <div className="px-3.5 sm:px-4 pb-4 pt-3 border-t border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] rounded-b-2xl space-y-3">
              {item.archive_prompt && (
                <div className="rounded-xl bg-[var(--theme-warning-bg)] border border-[var(--theme-warning-border)] p-3 text-[13px] text-[var(--theme-warning-ink)] flex flex-wrap items-center justify-between gap-2">
                  <span>This pinned FYI note is over 30 days old. Archive to Done &amp; Past?</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onAcknowledge(item.id)}
                      className="min-h-[36px] rounded-lg bg-[var(--theme-accent)] px-3 py-1 text-[12.5px] font-medium text-[var(--theme-accent-ink)] hover:bg-[var(--theme-accent-hover)] cursor-pointer"
                    >
                      Archive
                    </button>
                    <button
                      type="button"
                      onClick={() => onKeepPinned(item.id)}
                      className="min-h-[36px] rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] px-3 py-1 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Keep 30d
                    </button>
                  </div>
                </div>
              )}

              {latestHistory && (
                <div className="flex items-center gap-2 rounded-xl bg-[var(--theme-badge-bg)] border border-[var(--theme-badge-border)] px-3 py-1.5 text-[12.5px] text-[var(--theme-accent-hover)]">
                  <History className="w-3.5 h-3.5 shrink-0" />
                  <span>Updated: {latestHistory.note}</span>
                </div>
              )}

              {item.suggested_change && (
                <div className="rounded-xl bg-[var(--theme-warning-bg)] border border-[var(--theme-warning-border)] p-3 text-[13px] text-[var(--theme-warning-ink)] space-y-2">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <Sparkles className="w-4 h-4" />
                    <span>Suggested update from newer message</span>
                  </div>
                  <p>
                    {item.suggested_change.note} ({item.suggested_change.due_date || 'no date'}{' '}
                    {item.suggested_change.due_time || ''})
                  </p>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onAcceptSuggestion(item.id)}
                      className="min-h-[36px] rounded-lg bg-[var(--theme-accent)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-accent-ink)] hover:bg-[var(--theme-accent-hover)] cursor-pointer"
                    >
                      Accept update
                    </button>
                    <button
                      type="button"
                      onClick={() => onIgnoreSuggestion(item.id)}
                      className="min-h-[36px] rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Ignore
                    </button>
                  </div>
                </div>
              )}

              {item.confidence < 0.7 && (
                <div className="inline-flex items-center gap-1.5 rounded-md bg-[var(--theme-warning-bg)] border border-[var(--theme-warning-border)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-warning-ink)]">
                  <AlertTriangle className="w-3.5 h-3.5" />
                  Auto-extracted, please verify
                </div>
              )}

              {editing ? (
                <form
                  onSubmit={handleSave}
                  className="space-y-2.5 rounded-xl bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] p-3"
                >
                  <div>
                    <label className="block text-[12.5px] font-medium text-[var(--theme-ink-body)] mb-1">
                      Title
                    </label>
                    <input
                      type="text"
                      value={draftTitle}
                      onChange={(e) => setDraftTitle(e.target.value)}
                      className="w-full h-[38px] rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-2.5 text-[13.5px] text-[var(--theme-ink)]"
                      required
                    />
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Due date
                      </label>
                      <input
                        type="date"
                        value={draftDate}
                        onChange={(e) => setDraftDate(e.target.value)}
                        className="w-full h-[38px] rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-2.5 text-[13px] font-mono tabular-nums text-[var(--theme-ink)]"
                      />
                    </div>
                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Due time
                      </label>
                      <input
                        type="time"
                        value={draftTime}
                        onChange={(e) => setDraftTime(e.target.value)}
                        className="w-full h-[38px] rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-2.5 text-[13px] font-mono tabular-nums text-[var(--theme-ink)]"
                      />
                    </div>
                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Subject
                      </label>
                      <div className="relative">
                        <select
                          aria-label="Subject"
                          value={subjectChoice}
                          onChange={(e) => setSubjectChoice(e.target.value)}
                          className="w-full h-[38px] appearance-none rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] pl-2.5 pr-8 text-[13px] text-[var(--theme-ink)]"
                        >
                          <option value="">None</option>
                          {subjectOptions.map((s) => (
                            <option key={s} value={s}>
                              {s}
                            </option>
                          ))}
                          <option value={ADD_NEW_SUBJECT}>+ Add new…</option>
                        </select>
                        <ChevronDown
                          className="w-3.5 h-3.5 text-[var(--theme-ink-muted)] pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
                          aria-hidden="true"
                        />
                      </div>
                      {subjectChoice === ADD_NEW_SUBJECT && (
                        <input
                          type="text"
                          value={customSubject}
                          onChange={(e) => setCustomSubject(e.target.value)}
                          placeholder="New subject name"
                          className="mt-1.5 w-full h-[38px] rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-2.5 text-[13px] text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)]"
                          autoFocus
                        />
                      )}
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Section
                      </label>
                      <div className="relative">
                        <select
                          value={draftSection}
                          onChange={(e) => setDraftSection(e.target.value as 'academic' | 'events' | 'lost_found')}
                          className="w-full h-[38px] appearance-none rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] pl-2.5 pr-8 text-[13px] text-[var(--theme-ink)]"
                        >
                          <option value="academic">Academic &amp; Important</option>
                          <option value="events">Events &amp; Clubs</option>
                          <option value="lost_found">Lost &amp; Found</option>
                        </select>
                        <ChevronDown
                          className="w-3.5 h-3.5 text-[var(--theme-ink-muted)] pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
                          aria-hidden="true"
                        />
                      </div>
                    </div>
                    <div>
                      <label className="block text-[12.5px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Kind
                      </label>
                      <div className="relative">
                        <select
                          value={draftKind}
                          onChange={(e) => setDraftKind(e.target.value as UpdateKind)}
                          className="w-full h-[38px] appearance-none rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] pl-2.5 pr-8 text-[13px] text-[var(--theme-ink)]"
                        >
                          <option value="deadline">Deadline (task)</option>
                          <option value="event">Event (attend)</option>
                          <option value="info">FYI / Info</option>
                        </select>
                        <ChevronDown
                          className="w-3.5 h-3.5 text-[var(--theme-ink-muted)] pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
                          aria-hidden="true"
                        />
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={savingEdit}
                      className="min-h-[38px] rounded-lg bg-[var(--theme-accent)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--theme-accent-ink)] hover:bg-[var(--theme-accent-hover)] cursor-pointer"
                    >
                      {savingEdit ? 'Saving...' : 'Save changes'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditing(false)}
                      className="min-h-[38px] rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              ) : (
                item.summary && (
                  <p className="text-[14px] leading-relaxed text-[var(--theme-ink-body)]">{item.summary}</p>
                )
              )}

              {item.attachment_name && (
                <div className="inline-flex items-center gap-2 rounded-lg bg-[var(--theme-surface-tint)] border border-[var(--theme-border)] px-2.5 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-strong)] max-w-full overflow-hidden">
                  <FileText className="w-3.5 h-3.5 shrink-0 text-[var(--theme-ink-muted)]" />
                  <span className="truncate">{item.attachment_name}</span>
                </div>
              )}

              {item.original_excerpt && (
                <div className="flex items-start gap-2 rounded-xl bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] px-3 py-2 text-[12.5px] text-[var(--theme-ink-body)]">
                  <Quote className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--theme-ink-muted)]" />
                  <div className="space-y-1 min-w-0">
                    <span className="italic leading-snug block break-words">
                      {showFullQuote ? item.original_excerpt : quoteInfo.text}
                    </span>
                    {quoteInfo.isTruncated && (
                      <button
                        type="button"
                        onClick={() => setShowFullQuote((v) => !v)}
                        className="text-[12.5px] font-medium text-[var(--theme-accent-mid)] hover:underline cursor-pointer"
                      >
                        {showFullQuote ? 'Show less' : 'Show full message'}
                      </button>
                    )}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-3 text-[12.5px] text-[var(--theme-ink-muted)]">
                <span className="inline-flex items-center gap-1.5 font-medium text-[var(--theme-ink-strong)]">
                  <User className="w-3.5 h-3.5 text-[var(--theme-ink-muted)]" />
                  {item.sender_name}
                  {item.sender_role && (
                    <span className="rounded bg-[var(--theme-surface-tint-hover)] px-1.5 py-0.5 text-[12px] font-medium text-[var(--theme-ink-strong)]">
                      {item.sender_role}
                    </span>
                  )}
                </span>
                <span className="inline-flex items-center gap-1 text-[12.5px] text-[var(--theme-ink-muted)] tabular-nums">
                  <Clock className="w-3.5 h-3.5" />
                  Posted {formatRelativeAge(item.msg_timestamp)}
                </span>
                {item.edited_by_user && (
                  <span className="text-[12.5px] text-[var(--theme-ink-muted)]">· Edited by you</span>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--theme-border-subtle)]">
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setEditing((v) => !v)}
                    className="min-h-[38px] inline-flex items-center gap-1.5 rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 cursor-pointer"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Edit
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      onStatusChange(item.id, item.status === 'pinned' ? 'active' : 'pinned')
                    }
                    className={`min-h-[38px] inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium active:scale-[0.97] transition-[background-color,transform] duration-150 cursor-pointer ${
                      item.status === 'pinned'
                        ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)]'
                        : 'bg-[var(--theme-surface-elevated)] border-[var(--theme-border-strong)] text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)]'
                    }`}
                  >
                    <Pin className="w-3.5 h-3.5" />
                    {item.status === 'pinned' ? 'Pinned' : 'Pin'}
                  </button>

                  <button
                    type="button"
                    onClick={() => onDismiss(item)}
                    className="min-h-[38px] inline-flex items-center gap-1.5 rounded-lg border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-muted)] hover:text-[var(--theme-danger-ink)] hover:border-[var(--theme-danger-border)] hover:bg-[var(--theme-danger-bg)] active:scale-[0.97] transition-[background-color,color,transform] duration-150 cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Dismiss
                  </button>

                  {item.primary_msg_id != null && item.primary_msg_id > 0 && (
                    <span className="font-mono text-[12px] tabular-nums text-[var(--theme-ink-muted)] px-1">
                      #{item.primary_msg_id}
                    </span>
                  )}
                </div>

                {item.telegram_link ? (
                  <a
                    href={item.telegram_link}
                    target="_blank"
                    rel="noreferrer"
                    className="min-h-[38px] inline-flex items-center gap-1.5 rounded-lg border border-[var(--theme-accent)] bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-accent-mid)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150"
                  >
                    Open in Telegram
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                ) : (
                  <span className="text-[12.5px] text-[var(--theme-ink-muted)]">
                    {item.is_personal ? 'Personal todo' : 'Deep-link unavailable'}
                  </span>
                )}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
