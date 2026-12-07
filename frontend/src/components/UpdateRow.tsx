import {
  AlertTriangle,
  Check,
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
  getSubjectChipClass,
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
  const isUrgent = Boolean(item.is_urgent) && !isPastOrDone
  // No double urgency labels in Overdue or Today groups (3px amber rule + due chip carries it)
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

  return (
    <div
      data-update-id={item.id}
      draggable={draggableEnabled}
      onDragStart={() => onDragStartItem?.(item.id)}
      onDragOver={(e) => {
        if (draggableEnabled) e.preventDefault()
      }}
      onDrop={() => onDropOnItem?.(item.id)}
      className={`group w-full min-w-0 rounded-xl border transition-[border-color,background-color,box-shadow] duration-150 shadow-[inset_0_1px_0_rgba(255,255,255,0.85),0_1px_2px_var(--theme-shadow-soft)] ${
        isFocused ? 'ring-2 ring-[var(--theme-accent-ring)] ring-offset-2 ring-offset-[var(--theme-surface-soft)]' : ''
      } ${
        useHatch
          ? 'hatch-surface border-[var(--theme-border-strong)]'
          : isPastOrDone
            ? 'bg-white/65 border-[var(--theme-border)] opacity-85'
            : 'bg-white/92 border-[var(--theme-border)] hover:border-[var(--theme-border-strong)]'
      } ${isUrgent ? 'border-l-[3px] border-l-[#D97706]' : ''}`}
    >
      {/* Collapsed Row: strictly 3 zones, uniform height */}
      <div className="flex items-center gap-1.5 px-2 sm:px-3 py-1 min-h-[44px] min-w-0">
        {/* Subtle drag handle (visible on hover/focus) for intra-bucket reordering */}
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
            className="hidden sm:flex shrink-0 w-5 h-8 items-center justify-center rounded text-[var(--theme-ink-subtle)] opacity-0 group-hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] cursor-grab active:cursor-grabbing transition-opacity"
          >
            <GripVertical className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        )}

        {/* Zone 1: Checked checkbox (Done/Past with tooltip "Undo"), compact "Got it" (active info), or checkbox */}
        {item.kind === 'info' && !isPastOrDone ? (
          <button
            type="button"
            onClick={() => onAcknowledge(item.id)}
            aria-label={`Got it: ${item.title}`}
            className="shrink-0 min-h-[40px] px-1.5 -ml-1 rounded-md text-[12px] font-medium inline-flex items-center text-[var(--theme-ink-body)] hover:text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)] transition-colors duration-150 active:scale-95 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 cursor-pointer"
          >
            <span>Got it</span>
          </button>
        ) : (
          <button
            type="button"
            title={isPastOrDone ? 'Undo' : 'Mark done'}
            aria-label={isPastOrDone ? `Undo: ${item.title}` : `Mark ${item.title} done`}
            onClick={() => onStatusChange(item.id, isPastOrDone ? 'active' : 'done')}
            className="shrink-0 w-10 h-10 -ml-1 rounded-lg flex items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 active:scale-90 transition-transform duration-150 cursor-pointer"
          >
            <span
              className={`w-[20px] h-[20px] rounded-md border flex items-center justify-center transition-colors duration-150 ${
                isPastOrDone
                  ? 'bg-[var(--theme-accent)] border-[var(--theme-accent)] text-white'
                  : 'bg-white border-[var(--theme-ink-faint)] text-transparent hover:border-[var(--theme-accent-mid)]'
              }`}
            >
              <Check className="w-3.5 h-3.5 stroke-[2.5]" />
            </span>
          </button>
        )}

        {/* Zone 2 & 3 Trigger */}
        <button
          type="button"
          aria-expanded={expanded}
          onClick={() => setExpanded((prev) => !prev)}
          className="flex-1 min-w-0 overflow-hidden min-h-[40px] flex flex-wrap sm:flex-nowrap items-center justify-between gap-x-2 gap-y-1 text-left rounded-lg px-1 py-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 cursor-pointer"
        >
          {/* Zone 2: Subject chip (body font, shown on Done rows too) + Title + optional Paperclip / Pin / New */}
          <div className="min-w-0 flex items-center gap-2 flex-1 overflow-hidden">
            {item.subject && (
              <span
                className={`shrink-0 rounded-md border px-2 py-0.5 font-sans text-[12px] font-medium leading-tight ${getSubjectChipClass(
                  item.subject
                )}`}
              >
                {item.subject}
              </span>
            )}

            <span
              className={`text-[14px] font-medium truncate ${
                isPastOrDone ? 'line-through text-[var(--theme-ink-muted)]' : 'text-[var(--theme-ink)]'
              }`}
            >
              {item.title}
            </span>

            {showGroupBadge && item.group_title && (
              <span
                title={`From group: ${item.group_title}`}
                className="hidden md:inline-block shrink-0 max-w-[135px] truncate rounded-md bg-[var(--theme-surface-tint)] border border-[var(--theme-border)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--theme-ink-muted)]"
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
              <span className="shrink-0 rounded bg-[var(--theme-chip-active-bg)] border border-[var(--theme-badge-border)] px-1.5 py-0.5 font-mono text-[12px] font-medium text-[var(--theme-accent-hover)]">
                New
              </span>
            )}
          </div>

          {/* Zone 3: Archive prompt + Optional Urgent label + Single Due Chip */}
          <div className="flex items-center gap-2 shrink-0">
            {item.archive_prompt && (
              <span className="rounded-md bg-[#FFFBEB] border border-[#F59E0B]/50 px-2 py-0.5 text-[12px] font-medium text-[#B45309]">
                Archive?
              </span>
            )}

            {showUrgentBadge && (
              <span className="inline-flex items-center gap-1 rounded-md bg-[#FFFBEB] border border-[#F59E0B]/50 px-2 py-0.5 text-[12px] font-semibold text-[#B45309]">
                <AlertTriangle className="w-3 h-3" aria-hidden="true" />
                Urgent
              </span>
            )}

            {dueChip && (
              <span
                className={`rounded-md border px-2 py-0.5 font-mono text-[12px] font-medium ${
                  isOverdue && isUrgent
                    ? 'bg-[#FFFBEB] border-[#F59E0B]/60 text-[#B45309]'
                    : 'bg-[var(--theme-surface-tint)] border-[var(--theme-border-strong)] text-[var(--theme-ink-strong)]'
                }`}
              >
                {dueChip}
              </span>
            )}

            <ChevronDown
              className={`w-4 h-4 text-[var(--theme-ink-muted)] transition-transform duration-200 ${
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
            <div className="px-3 sm:px-4 pb-4 pt-3 border-t border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] rounded-b-xl space-y-3">
              {item.archive_prompt && (
                <div className="rounded-lg bg-[#FFFBEB] border border-[#FCD34D] p-3 text-[13px] text-[#92400E] flex flex-wrap items-center justify-between gap-2">
                  <span>This pinned FYI note is over 30 days old. Archive to Done &amp; Past?</span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onAcknowledge(item.id)}
                      className="min-h-[36px] rounded-lg bg-[var(--theme-accent)] px-3 py-1 text-[12.5px] font-medium text-white hover:bg-[var(--theme-accent-hover)] cursor-pointer"
                    >
                      Archive
                    </button>
                    <button
                      type="button"
                      onClick={() => onKeepPinned(item.id)}
                      className="min-h-[36px] rounded-lg bg-white border border-[var(--theme-border)] px-3 py-1 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-soft)] cursor-pointer"
                    >
                      Keep 30d
                    </button>
                  </div>
                </div>
              )}

              {latestHistory && (
                <div className="flex items-center gap-2 rounded-lg bg-[var(--theme-badge-bg)] border border-[var(--theme-badge-border)] px-3 py-1.5 text-[12.5px] text-[var(--theme-accent-hover)]">
                  <History className="w-3.5 h-3.5 shrink-0" />
                  <span>Updated: {latestHistory.note}</span>
                </div>
              )}

              {item.suggested_change && (
                <div className="rounded-lg bg-[#FFFBEB] border border-[#FCD34D] p-3 text-[13px] text-[#92400E] space-y-2">
                  <div className="flex items-center gap-1.5 font-semibold text-[#B45309]">
                    <Sparkles className="w-4 h-4" />
                    <span>Suggested update from newer message</span>
                  </div>
                  <p className="text-[#78350F]">
                    {item.suggested_change.note} ({item.suggested_change.due_date || 'no date'}{' '}
                    {item.suggested_change.due_time || ''})
                  </p>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => onAcceptSuggestion(item.id)}
                      className="min-h-[36px] rounded-lg bg-[var(--theme-accent)] px-3 py-1.5 text-[12.5px] font-medium text-white hover:bg-[var(--theme-accent-hover)] cursor-pointer"
                    >
                      Accept update
                    </button>
                    <button
                      type="button"
                      onClick={() => onIgnoreSuggestion(item.id)}
                      className="min-h-[36px] rounded-lg bg-white border border-[var(--theme-border)] px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-soft)] cursor-pointer"
                    >
                      Ignore
                    </button>
                  </div>
                </div>
              )}

              {item.confidence < 0.7 && (
                <div className="inline-flex items-center gap-1.5 rounded-md bg-[#FFFBEB] border border-[#FDE68A] px-2.5 py-1 text-[12px] font-medium text-[#B45309]">
                  <AlertTriangle className="w-3.5 h-3.5" />
                  Auto-extracted, please verify
                </div>
              )}

              {editing ? (
                <form onSubmit={handleSave} className="space-y-2.5 rounded-xl bg-white border border-[var(--theme-border)] p-3">
                  <div>
                    <label className="block text-[12px] font-medium text-[var(--theme-ink-body)] mb-1">
                      Title
                    </label>
                    <input
                      type="text"
                      value={draftTitle}
                      onChange={(e) => setDraftTitle(e.target.value)}
                      className="w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13.5px] text-[var(--theme-ink)] focus:outline-none focus:ring-2 focus:ring-[var(--theme-accent-ring)] focus:ring-offset-1"
                      required
                    />
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <div>
                      <label className="block text-[12px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Due date
                      </label>
                      <input
                        type="date"
                        value={draftDate}
                        onChange={(e) => setDraftDate(e.target.value)}
                        className="w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13px] font-mono text-[var(--theme-ink)]"
                      />
                    </div>
                    <div>
                      <label className="block text-[12px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Due time
                      </label>
                      <input
                        type="time"
                        value={draftTime}
                        onChange={(e) => setDraftTime(e.target.value)}
                        className="w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13px] font-mono text-[var(--theme-ink)]"
                      />
                    </div>
                    <div>
                      <label className="block text-[12px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Subject
                      </label>
                      <select
                        aria-label="Subject"
                        value={subjectChoice}
                        onChange={(e) => setSubjectChoice(e.target.value)}
                        className="w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13px] text-[var(--theme-ink)] bg-white"
                      >
                        <option value="">None</option>
                        {subjectOptions.map((s) => (
                          <option key={s} value={s}>
                            {s}
                          </option>
                        ))}
                        <option value={ADD_NEW_SUBJECT}>+ Add new…</option>
                      </select>
                      {subjectChoice === ADD_NEW_SUBJECT && (
                        <input
                          type="text"
                          value={customSubject}
                          onChange={(e) => setCustomSubject(e.target.value)}
                          placeholder="New subject name"
                          className="mt-1.5 w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13px] text-[var(--theme-ink)]"
                          autoFocus
                        />
                      )}
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <div>
                      <label className="block text-[12px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Section
                      </label>
                      <select
                        value={draftSection}
                        onChange={(e) => setDraftSection(e.target.value as 'academic' | 'events' | 'lost_found')}
                        className="w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13px] text-[var(--theme-ink)] bg-white"
                      >
                        <option value="academic">Academic &amp; Important</option>
                        <option value="events">Events &amp; Clubs</option>
                        <option value="lost_found">Lost &amp; Found</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[12px] font-medium text-[var(--theme-ink-body)] mb-1">
                        Kind
                      </label>
                      <select
                        value={draftKind}
                        onChange={(e) => setDraftKind(e.target.value as UpdateKind)}
                        className="w-full rounded-lg border border-[var(--theme-border-strong)] px-2.5 py-1.5 text-[13px] text-[var(--theme-ink)] bg-white"
                      >
                        <option value="deadline">Deadline (task)</option>
                        <option value="event">Event (attend)</option>
                        <option value="info">FYI / Info</option>
                      </select>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="submit"
                      disabled={savingEdit}
                      className="min-h-[40px] rounded-lg bg-[var(--theme-accent)] px-3.5 py-1.5 text-[13px] font-medium text-white hover:bg-[var(--theme-accent-hover)] cursor-pointer"
                    >
                      {savingEdit ? 'Saving...' : 'Save changes'}
                    </button>
                    <button
                      type="button"
                      onClick={() => setEditing(false)}
                      className="min-h-[40px] rounded-lg border border-[var(--theme-border-strong)] bg-white px-3.5 py-1.5 text-[13px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-soft)] cursor-pointer"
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
                <div className="inline-flex items-center gap-2 rounded-lg bg-[var(--theme-surface-tint)] border border-[var(--theme-border)] px-2.5 py-1.5 text-[12px] font-mono text-[var(--theme-ink-strong)] max-w-full overflow-hidden">
                  <FileText className="w-3.5 h-3.5 shrink-0 text-[var(--theme-ink-muted)]" />
                  <span className="truncate">{item.attachment_name}</span>
                </div>
              )}

              {item.original_excerpt && (
                <div className="flex items-start gap-2 rounded-lg bg-white border border-[var(--theme-border)] px-3 py-2 text-[12.5px] text-[var(--theme-ink-body)]">
                  <Quote className="w-3.5 h-3.5 mt-0.5 shrink-0 text-[var(--theme-ink-subtle)]" />
                  <div className="space-y-1 min-w-0">
                    <span className="italic leading-snug block break-words">
                      {showFullQuote ? item.original_excerpt : quoteInfo.text}
                    </span>
                    {quoteInfo.isTruncated && (
                      <button
                        type="button"
                        onClick={() => setShowFullQuote((v) => !v)}
                        className="text-[12px] font-medium text-[var(--theme-accent-mid)] hover:underline cursor-pointer"
                      >
                        {showFullQuote ? 'Show less' : 'Show full message'}
                      </button>
                    )}
                  </div>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-3 text-[12.5px] text-[var(--theme-ink-muted)]">
                <span className="inline-flex items-center gap-1.5 font-medium text-[var(--theme-ink-strong)]">
                  <User className="w-3.5 h-3.5 text-[var(--theme-ink-subtle)]" />
                  {item.sender_name}
                  {item.sender_role && (
                    <span className="rounded bg-[var(--theme-surface-tint-hover)] px-1.5 py-0.5 text-[12px] font-medium text-[var(--theme-ink-strong)]">
                      {item.sender_role}
                    </span>
                  )}
                </span>
                <span className="inline-flex items-center gap-1 font-mono text-[12px] text-[var(--theme-ink-muted)]">
                  <Clock className="w-3.5 h-3.5" />
                  Posted {formatRelativeAge(item.msg_timestamp)}
                </span>
                {item.edited_by_user && (
                  <span className="font-mono text-[12px] text-[var(--theme-ink-muted)]">· Edited by you</span>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-[var(--theme-border-subtle)]">
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setEditing((v) => !v)}
                    className="min-h-[40px] inline-flex items-center gap-1.5 rounded-lg border border-[var(--theme-border-strong)] bg-white px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 cursor-pointer"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                    Edit
                  </button>

                  <button
                    type="button"
                    onClick={() =>
                      onStatusChange(item.id, item.status === 'pinned' ? 'active' : 'pinned')
                    }
                    className={`min-h-[40px] inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 cursor-pointer ${
                      item.status === 'pinned'
                        ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)]'
                        : 'bg-white border-[var(--theme-border-strong)] text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)]'
                    }`}
                  >
                    <Pin className="w-3.5 h-3.5" />
                    {item.status === 'pinned' ? 'Pinned' : 'Pin'}
                  </button>

                  <button
                    type="button"
                    onClick={() => onDismiss(item)}
                    className="min-h-[40px] inline-flex items-center gap-1.5 rounded-lg border border-[var(--theme-border-strong)] bg-white px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-ink-muted)] hover:text-[#991B1B] hover:border-[#FECACA] hover:bg-[#FEF2F2] active:scale-[0.97] transition-[background-color,color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2 cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    Dismiss
                  </button>

                  {item.primary_msg_id != null && item.primary_msg_id > 0 && (
                    <span className="font-mono text-[12px] text-[var(--theme-ink-muted)] px-1">
                      #{item.primary_msg_id}
                    </span>
                  )}
                </div>

                {item.telegram_link ? (
                  <a
                    href={item.telegram_link}
                    target="_blank"
                    rel="noreferrer"
                    className="min-h-[40px] inline-flex items-center gap-1.5 rounded-lg border border-[var(--theme-accent)] bg-white px-3 py-1.5 text-[12.5px] font-medium text-[var(--theme-accent)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--theme-accent-ring)] focus-visible:ring-offset-2"
                  >
                    Open in Telegram
                    <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                ) : (
                  <span className="text-[12px] text-[var(--theme-ink-muted)]">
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
