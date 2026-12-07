import {
  AlertTriangle,
  ChevronDown,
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
} from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useState } from 'react'
import type { PulseUpdate, UpdateKind, UpdateStatus } from '../types'
import { formatDueChip, formatRelativeAge, getSubjectDotColor } from '../utils/grouping'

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
  isDropTarget?: boolean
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
  onDragEnterItem?: (id: string) => void
  onDragEndItem?: () => void
  onDropOnItem?: (targetId: string) => void
  onMoveStep?: (id: string, direction: 'up' | 'down') => void
}

const EASE_OUT_EXPO: [number, number, number, number] = [0.23, 1, 0.32, 1]
const ADD_NEW_SUBJECT = '__add_new__'

const fieldCls =
  'w-full h-[40px] rounded-xl border border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-3 text-[13px] text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] outline-none transition focus:border-[var(--theme-accent)]'
const selectCls = `${fieldCls} appearance-none pr-8`
const labelCls = 'mb-1 block text-[12px] font-medium text-[var(--theme-ink-body)]'
const ghostActionCls =
  'inline-flex min-h-[34px] items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-body)] transition-colors duration-150 hover:bg-[var(--theme-surface-tint)] hover:text-[var(--theme-ink)] active:scale-[0.98] cursor-pointer'

function SelectField({
  label,
  children,
  ...props
}: { label: string } & React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div>
      <label className={labelCls}>{label}</label>
      <div className="relative">
        <select {...props} className={selectCls}>
          {children}
        </select>
        <ChevronDown
          className="pointer-events-none absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--theme-ink-muted)]"
          aria-hidden="true"
        />
      </div>
    </div>
  )
}

export function UpdateRow({
  item,
  timezone,
  availableSubjects = [],
  showGroupBadge = false,
  isFocused = false,
  isDragging = false,
  isDropTarget = false,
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
  onDragEnterItem,
  onDragEndItem,
  onDropOnItem,
  onMoveStep,
}: UpdateRowProps) {
  const [expanded, setExpanded] = useState(false)
  const [showQuote, setShowQuote] = useState(false)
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
    ? 'bg-[var(--theme-warning-bg)] text-[var(--theme-warning-ink)]'
    : isToday && !isPastOrDone
      ? 'bg-[var(--theme-today-bg)] text-[var(--theme-today-ink)]'
      : 'bg-[var(--theme-surface-tint)] text-[var(--theme-ink-body)]'

  const hasSubline = Boolean(item.subject) || (showGroupBadge && Boolean(item.group_title))
  const hasTelegramLink = Boolean(item.telegram_link)

  return (
    <div
      data-update-id={item.id}
      draggable={draggableEnabled}
      onDragStart={() => onDragStartItem?.(item.id)}
      onDragEnter={() => {
        if (draggableEnabled) onDragEnterItem?.(item.id)
      }}
      onDragOver={(e) => {
        if (draggableEnabled) e.preventDefault()
      }}
      onDrop={() => onDropOnItem?.(item.id)}
      onDragEnd={() => onDragEndItem?.()}
      className={`group row-card w-full min-w-0 rounded-2xl border ${
        isFocused ? 'ring-2 ring-[var(--theme-accent-ring)] ring-offset-2 ring-offset-[var(--theme-panel-solid)]' : ''
      } ${isDropTarget ? 'row-drop-target' : ''} ${isDragging ? 'opacity-65' : ''} ${
        useHatch
          ? 'hatch-surface border-[var(--theme-border-strong)]'
          : isPastOrDone
            ? 'bg-[var(--theme-done-surface)] border-transparent opacity-75'
            : isOverdue
              ? 'bg-[var(--theme-surface-elevated)] border-[var(--theme-warning-border)]/50'
              : 'bg-[var(--theme-surface-elevated)] border-[var(--theme-border)]/75 hover:border-[var(--theme-border-strong)]'
      } ${isUrgent ? 'row-urgent-accent' : ''}`}
    >
      {/* Collapsed row: checkbox · (title / subline) · (due + chevron) */}
      <div className="flex min-h-[60px] min-w-0 items-center gap-2 px-3 py-2 sm:px-4">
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

        {item.kind === 'info' && !isPastOrDone ? (
          <button
            type="button"
            onClick={() => onAcknowledge(item.id)}
            aria-label={`Got it: ${item.title}`}
            className="shrink-0 min-h-[36px] px-2.5 -ml-1 rounded-lg text-[12.5px] font-medium inline-flex items-center ui-btn-ghost text-[var(--theme-ink-body)]"
          >
            Got it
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

        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="flex min-h-[42px] min-w-0 flex-1 items-center gap-3 rounded-lg px-1 py-1 text-left cursor-pointer"
        >
          {/* Title + subline */}
          <div className="min-w-0 flex-1">
            <div className="flex min-w-0 items-center gap-2">
              <span
                className={`truncate text-[15px] font-medium transition-[color,opacity] duration-150 ${
                  isPastOrDone
                    ? 'line-through decoration-[var(--theme-ink-muted)] text-[var(--theme-ink-muted)]'
                    : 'text-[var(--theme-ink)]'
                }`}
              >
                {item.title}
              </span>
              {item.is_new && !isPastOrDone && (
                <span className="shrink-0 rounded-md bg-[var(--theme-badge-bg)] px-1.5 py-0.5 text-[11.5px] font-semibold text-[var(--theme-accent-mid)]">
                  New
                </span>
              )}
              {isPinned && (
                <Pin className="h-3.5 w-3.5 shrink-0 text-[var(--theme-accent-mid)]" aria-label="Pinned" />
              )}
              {item.has_attachment && (
                <Paperclip
                  className="h-3.5 w-3.5 shrink-0 text-[var(--theme-ink-muted)]"
                  aria-label="Has attachment"
                />
              )}
            </div>

            {hasSubline && (
              <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[12.5px] text-[var(--theme-ink-muted)]">
                {item.subject && (
                  <span className="inline-flex shrink-0 items-center gap-1.5 font-medium">
                    <span
                      className="h-2 w-2 shrink-0 rounded-full"
                      style={{ backgroundColor: getSubjectDotColor(item.subject) }}
                      aria-hidden="true"
                    />
                    {item.subject}
                  </span>
                )}
                {item.subject && showGroupBadge && item.group_title && (
                  <span aria-hidden="true">·</span>
                )}
                {showGroupBadge && item.group_title && (
                  <span className="truncate" title={`From group: ${item.group_title}`}>
                    {item.group_title}
                  </span>
                )}
              </div>
            )}
          </div>

          {/* Right: status + due + chevron */}
          <div className="flex shrink-0 items-center justify-end gap-2">
            {item.archive_prompt && (
              <span className="rounded-md bg-[var(--theme-warning-bg)] px-2 py-0.5 text-[12px] font-medium text-[var(--theme-warning-ink)]">
                Archive?
              </span>
            )}
            {showUrgentBadge && (
              <span className="inline-flex items-center gap-1 rounded-md bg-[var(--theme-warning-bg)] px-2 py-0.5 text-[12px] font-semibold text-[var(--theme-warning-ink)]">
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                Urgent
              </span>
            )}
            {dueChip && (
              <span
                className={`whitespace-nowrap rounded-lg px-2.5 py-0.5 font-mono text-[12px] font-medium tabular-nums ${duePillClass}`}
              >
                {dueChip}
              </span>
            )}
            <ChevronDown
              className={`h-4 w-4 shrink-0 text-[var(--theme-ink-muted)] transition-transform duration-200 ${
                expanded ? 'rotate-180 text-[var(--theme-ink)]' : ''
              }`}
              aria-hidden="true"
            />
          </div>
        </button>
      </div>

      {/* Expanded details */}
      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            initial={reduced ? { opacity: 1 } : { height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={reduced ? { opacity: 0 } : { height: 0, opacity: 0 }}
            transition={{ duration: reduced ? 0.01 : 0.2, ease: EASE_OUT_EXPO }}
            style={{ overflow: 'hidden', transformOrigin: 'top' }}
          >
            <div className="space-y-3 rounded-b-2xl border-t border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] px-4 pb-3 pt-3.5 sm:px-5">
              {/* Notices */}
              {item.archive_prompt && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-[var(--theme-warning-bg)] p-3 text-[13px] text-[var(--theme-warning-ink)]">
                  <span>Pinned for over 30 days. Archive it?</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onAcknowledge(item.id)}
                      className="min-h-[34px] rounded-lg px-3 py-1 text-[12.5px] ui-btn-primary"
                    >
                      Archive
                    </button>
                    <button
                      type="button"
                      onClick={() => onKeepPinned(item.id)}
                      className="min-h-[34px] rounded-lg bg-[var(--theme-surface-elevated)] px-3 py-1 text-[12.5px] font-medium text-[var(--theme-ink-body)] transition-colors hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Keep 30d
                    </button>
                  </div>
                </div>
              )}

              {item.suggested_change && (
                <div className="space-y-2 rounded-xl bg-[var(--theme-warning-bg)] p-3 text-[13px] text-[var(--theme-warning-ink)]">
                  <div className="flex items-center gap-1.5 font-semibold">
                    <Sparkles className="h-4 w-4" aria-hidden="true" />
                    Newer message suggests a change
                  </div>
                  <p>
                    {item.suggested_change.note} ({item.suggested_change.due_date || 'no date'}{' '}
                    {item.suggested_change.due_time || ''})
                  </p>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onAcceptSuggestion(item.id)}
                      className="min-h-[34px] rounded-lg px-3 py-1.5 text-[12.5px] ui-btn-primary"
                    >
                      Accept
                    </button>
                    <button
                      type="button"
                      onClick={() => onIgnoreSuggestion(item.id)}
                      className="min-h-[34px] rounded-lg bg-[var(--theme-surface-elevated)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-body)] transition-colors hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                    >
                      Ignore
                    </button>
                  </div>
                </div>
              )}

              {(latestHistory || item.confidence < 0.7) && (
                <div className="flex flex-wrap items-center gap-2">
                  {latestHistory && (
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--theme-badge-bg)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-accent-mid)]">
                      <History className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      Updated: {latestHistory.note}
                    </span>
                  )}
                  {item.confidence < 0.7 && (
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--theme-warning-bg)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-warning-ink)]">
                      <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                      Please verify
                    </span>
                  )}
                </div>
              )}

              {/* Summary or edit form */}
              {editing ? (
                <form
                  onSubmit={handleSave}
                  className="space-y-3 rounded-xl bg-[var(--theme-surface-elevated)] p-3.5 shadow-xs"
                >
                  <div>
                    <label className={labelCls}>Title</label>
                    <input
                      type="text"
                      value={draftTitle}
                      onChange={(e) => setDraftTitle(e.target.value)}
                      className={fieldCls}
                      required
                      autoFocus
                    />
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <div>
                      <label className={labelCls}>Due date</label>
                      <input
                        type="date"
                        value={draftDate}
                        onChange={(e) => setDraftDate(e.target.value)}
                        className={`${fieldCls} font-mono tabular-nums`}
                      />
                    </div>
                    <div>
                      <label className={labelCls}>Due time</label>
                      <input
                        type="time"
                        value={draftTime}
                        onChange={(e) => setDraftTime(e.target.value)}
                        className={`${fieldCls} font-mono tabular-nums`}
                      />
                    </div>
                    <div>
                      <SelectField
                        label="Subject"
                        aria-label="Subject"
                        value={subjectChoice}
                        onChange={(e) => setSubjectChoice(e.target.value)}
                      >
                        <option value="">None</option>
                        {subjectOptions.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                        <option value={ADD_NEW_SUBJECT}>+ Add new…</option>
                      </SelectField>
                      {subjectChoice === ADD_NEW_SUBJECT && (
                        <input
                          type="text"
                          value={customSubject}
                          onChange={(e) => setCustomSubject(e.target.value)}
                          placeholder="New subject name"
                          className={`${fieldCls} mt-1.5`}
                          autoFocus
                        />
                      )}
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <SelectField
                      label="Section"
                      value={draftSection}
                      onChange={(e) =>
                        setDraftSection(e.target.value as 'academic' | 'events' | 'lost_found')
                      }
                    >
                      <option value="academic">Academic &amp; Important</option>
                      <option value="events">Events &amp; Clubs</option>
                      <option value="lost_found">Lost &amp; Found</option>
                    </SelectField>
                    <SelectField
                      label="Kind"
                      value={draftKind}
                      onChange={(e) => setDraftKind(e.target.value as UpdateKind)}
                    >
                      <option value="deadline">Deadline</option>
                      <option value="event">Event</option>
                      <option value="info">FYI</option>
                    </SelectField>
                  </div>
                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={savingEdit}
                      className="min-h-[38px] rounded-xl px-4 py-1.5 text-[13px] ui-btn-primary"
                    >
                      {savingEdit ? 'Saving…' : 'Save'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditing(false)}
                      className="min-h-[38px] rounded-xl px-4 py-1.5 text-[13px] font-medium ui-btn-tonal"
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              ) : (
                item.summary && (
                  <p className="max-w-[72ch] text-[14px] leading-relaxed text-[var(--theme-ink)]">
                    {item.summary}
                  </p>
                )
              )}

              {/* One quiet meta line */}
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-[var(--theme-ink-muted)] tabular-nums">
                <span className="font-medium text-[var(--theme-ink-body)]">{item.sender_name}</span>
                {item.sender_role && (
                  <span className="rounded bg-[var(--theme-surface-tint-hover)] px-1.5 py-0.5 text-[11.5px] font-medium text-[var(--theme-ink-strong)]">
                    {item.sender_role}
                  </span>
                )}
                <span aria-hidden="true">·</span>
                <span>{formatRelativeAge(item.msg_timestamp)}</span>
                {item.edited_by_user && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>Edited</span>
                  </>
                )}
                {item.attachment_name && (
                  <span className="inline-flex max-w-full items-center gap-1.5 rounded-md bg-[var(--theme-surface-tint)] px-2 py-0.5 font-medium text-[var(--theme-ink-strong)]">
                    <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="truncate">{item.attachment_name}</span>
                  </span>
                )}
              </div>

              {/* Original message: hidden until asked for */}
              {item.original_excerpt && (
                <div>
                  <button
                    type="button"
                    aria-expanded={showQuote}
                    onClick={() => setShowQuote((v) => !v)}
                    className="-ml-1.5 inline-flex min-h-[30px] items-center gap-1.5 rounded-md px-1.5 text-[12.5px] font-medium text-[var(--theme-accent-mid)] ui-btn-ghost"
                  >
                    <Quote className="h-3.5 w-3.5" aria-hidden="true" />
                    {showQuote ? 'Hide original message' : 'Original message'}
                    <ChevronDown
                      className={`h-3.5 w-3.5 transition-transform duration-200 ${
                        showQuote ? 'rotate-180' : ''
                      }`}
                      aria-hidden="true"
                    />
                  </button>
                  {showQuote && (
                    <p className="mt-1.5 max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded-xl border-l-2 border-[var(--theme-border-strong)] bg-[var(--theme-surface-elevated)] px-3.5 py-2.5 text-[12.5px] italic leading-relaxed text-[var(--theme-ink-body)]">
                      {item.original_excerpt}
                    </p>
                  )}
                </div>
              )}

              {/* Actions */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--theme-border-subtle)] pt-2.5">
                <div className="-ml-2 flex items-center gap-0.5">
                  <button type="button" onClick={() => setEditing((v) => !v)} className={ghostActionCls}>
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                    Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => onStatusChange(item.id, isPinned ? 'active' : 'pinned')}
                    aria-pressed={isPinned}
                    className={`${ghostActionCls} ${
                      isPinned ? 'bg-[var(--theme-chip-active-bg)] !text-[var(--theme-ink)] font-semibold' : ''
                    }`}
                  >
                    <Pin className="h-3.5 w-3.5" aria-hidden="true" />
                    {isPinned ? 'Pinned' : 'Pin'}
                  </button>
                  <button
                    type="button"
                    onClick={() => onDismiss(item)}
                    title="Dismiss"
                    aria-label={`Dismiss ${item.title}`}
                    className="inline-flex h-[34px] w-[34px] items-center justify-center rounded-lg text-[var(--theme-ink-muted)] transition-colors duration-150 hover:bg-[var(--theme-danger-bg)] hover:text-[var(--theme-danger-ink)] active:scale-[0.98] cursor-pointer"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>

                {hasTelegramLink ? (
                  <a
                    href={item.telegram_link!}
                    target="_blank"
                    rel="noreferrer"
                    title={
                      item.primary_msg_id != null && item.primary_msg_id > 0
                        ? `Message #${item.primary_msg_id}`
                        : undefined
                    }
                    className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-[12.5px] font-semibold text-[var(--theme-accent-mid)] transition-colors hover:bg-[var(--theme-badge-bg)]"
                  >
                    Open in Telegram
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                  </a>
                ) : (
                  item.is_personal && (
                    <span className="text-[12.5px] text-[var(--theme-ink-muted)]">Personal todo</span>
                  )
                )}
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}