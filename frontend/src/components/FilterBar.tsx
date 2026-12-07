import { Check, ChevronDown, Paperclip, Search, SlidersHorizontal, X, Zap } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { MonitoredGroup, UpdateKind } from '../types'

export interface FilterState {
  q: string
  kind: UpdateKind | 'all'
  subjects: string[]
  urgentOnly: boolean
  hasAttachment: boolean
  sender: string
  selectedDate: string | null
  groupId?: string | null
  scope: 'focused' | 'all'
}

interface FilterBarProps {
  filters: FilterState
  availableSubjects: string[]
  availableSenders: string[]
  availableGroups?: MonitoredGroup[]
  searchRef: React.RefObject<HTMLInputElement | null>
  onChange: (next: Partial<FilterState>) => void
  onClearAll: () => void
}

const KIND_CHIPS: { key: UpdateKind | 'all'; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'deadline', label: 'Deadlines' },
  { key: 'event', label: 'Events' },
  { key: 'info', label: 'FYI' },
]

const SCOPE_OPTIONS: { key: FilterState['scope']; label: string }[] = [
  { key: 'focused', label: 'Next 7 days' },
  { key: 'all', label: 'Everything' },
]

function formatChipDate(iso: string): string {
  if (iso === 'undated') return 'No date'
  const d = new Date(`${iso}T12:00:00Z`)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString('en-US', { day: 'numeric', month: 'short', timeZone: 'UTC' })
}

const segBtn = (active: boolean) =>
  `h-full shrink-0 rounded-[9px] px-3 text-[12.5px] font-medium transition-[background-color,color,box-shadow] duration-150 cursor-pointer ${
    active
      ? 'bg-[var(--theme-surface-elevated)] text-[var(--theme-ink)] font-semibold shadow-xs'
      : 'text-[var(--theme-ink-muted)] hover:text-[var(--theme-ink)]'
  }`

const selectCls =
  'ui-control ui-btn-tonal w-full appearance-none truncate pl-3 pr-8 text-left'

function Chip({
  children,
  onRemove,
  tone = 'soft',
}: {
  children: React.ReactNode
  onRemove: () => void
  tone?: 'soft' | 'active' | 'warning'
}) {
  const toneCls =
    tone === 'warning'
      ? 'bg-[var(--theme-warning-bg)] text-[var(--theme-warning-ink)] hover:bg-[var(--theme-warning-bg-hover)]'
      : tone === 'active'
        ? 'bg-[var(--theme-chip-active-bg)] text-[var(--theme-ink)] hover:opacity-90'
        : 'bg-[var(--theme-surface-soft)] text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-tint)]'
  return (
    <button
      type="button"
      onClick={onRemove}
      className={`inline-flex max-w-[220px] items-center gap-1 rounded-full py-1 pl-3 pr-2 text-[12px] font-medium transition active:scale-[0.98] cursor-pointer ${toneCls}`}
    >
      <span className="truncate">{children}</span>
      <X className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
    </button>
  )
}

function ToggleRow({
  icon,
  label,
  checked,
  onToggle,
}: {
  icon: React.ReactNode
  label: string
  checked: boolean
  onToggle: () => void
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={onToggle}
      className="flex w-full items-center justify-between gap-3 rounded-xl px-2.5 py-2 text-[13px] font-medium text-[var(--theme-ink)] transition hover:bg-[var(--theme-surface-tint)] cursor-pointer"
    >
      <span className="flex items-center gap-2">
        <span className="text-[var(--theme-ink-muted)]">{icon}</span>
        {label}
      </span>
      <span
        aria-hidden="true"
        className={`relative h-5 w-9 shrink-0 rounded-full transition-colors ${
          checked ? 'bg-[var(--theme-accent)]' : 'bg-[var(--theme-border-strong)]'
        }`}
      >
        <span
          className={`absolute top-0.5 h-4 w-4 rounded-full bg-[var(--theme-surface-elevated)] shadow-xs transition-all ${
            checked ? 'left-[18px]' : 'left-0.5'
          }`}
        />
      </span>
    </button>
  )
}

export function FilterBar({
  filters,
  availableSubjects,
  availableSenders,
  availableGroups = [],
  searchRef,
  onChange,
  onClearAll,
}: FilterBarProps) {
  const [popoverOpen, setPopoverOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)

  const enabledGroups = availableGroups.filter((g) => g.enabled)
  const selectedGroupObj = enabledGroups.find((g) => g.id === filters.groupId) || null

  const secondaryFilterCount =
    filters.subjects.length +
    (filters.urgentOnly ? 1 : 0) +
    (filters.hasAttachment ? 1 : 0) +
    (filters.sender ? 1 : 0) +
    (filters.groupId ? 1 : 0)

  // Search and kind are already visible in their own controls, so chips cover the rest.
  const hasChips = secondaryFilterCount > 0 || Boolean(filters.selectedDate)
  const hasAnyFilter = hasChips || filters.kind !== 'all' || Boolean(filters.q.trim())

  useEffect(() => {
    if (!popoverOpen) return
    const handlePointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setPopoverOpen(false)
      }
    }
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPopoverOpen(false)
    }
    document.addEventListener('mousedown', handlePointerDown)
    window.addEventListener('keydown', handleEsc)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      window.removeEventListener('keydown', handleEsc)
    }
  }, [popoverOpen])

  function toggleSubject(subj: string) {
    const exists = filters.subjects.includes(subj)
    onChange({
      subjects: exists ? filters.subjects.filter((s) => s !== subj) : [...filters.subjects, subj],
    })
  }

  return (
    <div ref={containerRef} className="space-y-2.5">
      {/* Row 1: search + horizon */}
      <div className="flex flex-col items-stretch gap-2 sm:flex-row sm:items-center">
        <div className="ui-input-shell relative flex h-[40px] min-w-0 flex-1 items-center rounded-xl">
          <Search
            className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--theme-ink-muted)]"
            aria-hidden="true"
          />
          <input
            ref={searchRef}
            type="search"
            aria-label="Search updates"
            value={filters.q}
            onChange={(e) => onChange({ q: e.target.value })}
            placeholder="Search updates"
            className="h-full w-full bg-transparent pl-10 pr-10 text-[13.5px] text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)]"
          />
          {!filters.q && (
            <kbd
              aria-hidden="true"
              className="pointer-events-none absolute right-3 hidden rounded-md border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--theme-ink-subtle)] sm:block"
            >
              /
            </kbd>
          )}
        </div>

        <div
          role="group"
          aria-label="Date range"
          className="ui-rail grid h-[40px] shrink-0 grid-cols-2 items-center sm:inline-flex"
        >
          {SCOPE_OPTIONS.map((o) => (
            <button
              key={o.key}
              type="button"
              aria-pressed={filters.scope === o.key}
              onClick={() => onChange({ scope: o.key })}
              className={segBtn(filters.scope === o.key)}
            >
              {o.label}
            </button>
          ))}
        </div>
      </div>

      {/* Row 2: kind rail + one Filters button */}
      <div className="relative flex items-center justify-between gap-2">
        <div
          role="group"
          aria-label="Filter by type"
          className="ui-rail inline-flex h-[38px] max-w-full items-center gap-0.5 overflow-x-auto"
        >
          {KIND_CHIPS.map((c) => (
            <button
              key={c.key}
              type="button"
              aria-pressed={filters.kind === c.key}
              onClick={() => onChange({ kind: c.key })}
              className={segBtn(filters.kind === c.key)}
            >
              {c.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          data-active={secondaryFilterCount > 0 || popoverOpen}
          aria-expanded={popoverOpen}
          aria-haspopup="dialog"
          onClick={() => setPopoverOpen((v) => !v)}
          className="ui-control ui-btn-tonal inline-flex shrink-0 items-center gap-2 px-3.5"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Filters</span>
          {secondaryFilterCount > 0 && (
            <span className="rounded-md bg-[var(--theme-accent)] px-1.5 py-0.5 font-mono text-[11px] tabular-nums text-[var(--theme-accent-ink)]">
              {secondaryFilterCount}
            </span>
          )}
        </button>

        {popoverOpen && (
          <div
            role="dialog"
            aria-label="More filters"
            data-filters-popover
            className="absolute right-0 top-full z-30 mt-2 w-full space-y-4 rounded-2xl border border-[var(--theme-border-strong)] bg-[var(--theme-surface-overlay)] p-3.5 shadow-xl sm:w-[360px]"
          >
            <div className="space-y-0.5">
              <ToggleRow
                icon={<Zap className="h-4 w-4" />}
                label="Urgent only"
                checked={filters.urgentOnly}
                onToggle={() => onChange({ urgentOnly: !filters.urgentOnly })}
              />
              <ToggleRow
                icon={<Paperclip className="h-4 w-4" />}
                label="Has attachment"
                checked={filters.hasAttachment}
                onToggle={() => onChange({ hasAttachment: !filters.hasAttachment })}
              />
            </div>

            {availableSubjects.length > 0 && (
              <div>
                <p className="mb-2 px-1 text-[12px] font-semibold text-[var(--theme-ink-body)]">
                  Subjects
                </p>
                <div className="flex max-h-32 flex-wrap gap-1.5 overflow-y-auto">
                  {availableSubjects.map((subj) => {
                    const checked = filters.subjects.includes(subj)
                    return (
                      <button
                        key={subj}
                        type="button"
                        aria-pressed={checked}
                        onClick={() => toggleSubject(subj)}
                        className={`inline-flex items-center gap-1 rounded-full border px-3 py-1 text-[12.5px] font-medium transition cursor-pointer ${
                          checked
                            ? 'border-[var(--theme-accent)] bg-[var(--theme-accent)] text-[var(--theme-accent-ink)]'
                            : 'border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] text-[var(--theme-ink-body)] hover:border-[var(--theme-border-strong)]'
                        }`}
                      >
                        {checked && <Check className="h-3 w-3" strokeWidth={3} aria-hidden="true" />}
                        {subj}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            {(enabledGroups.length > 1 || availableSenders.length > 0) && (
              <div className="grid gap-2 sm:grid-cols-2">
                {enabledGroups.length > 1 && (
                  <div className="relative">
                    <select
                      aria-label="Filter by Telegram group"
                      data-active={Boolean(filters.groupId)}
                      value={filters.groupId ? String(filters.groupId) : ''}
                      onChange={(e) => onChange({ groupId: e.target.value ? e.target.value : null })}
                      className={selectCls}
                    >
                      <option value="">All groups</option>
                      {enabledGroups.map((g) => (
                        <option key={g.id} value={g.id}>
                          {g.title}
                        </option>
                      ))}
                    </select>
                    <ChevronDown
                      className="pointer-events-none absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--theme-ink-muted)]"
                      aria-hidden="true"
                    />
                  </div>
                )}
                {availableSenders.length > 0 && (
                  <div className="relative">
                    <select
                      aria-label="Filter by sender"
                      data-active={Boolean(filters.sender)}
                      value={filters.sender}
                      onChange={(e) => onChange({ sender: e.target.value })}
                      className={selectCls}
                    >
                      <option value="">All senders</option>
                      {availableSenders.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                    <ChevronDown
                      className="pointer-events-none absolute right-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--theme-ink-muted)]"
                      aria-hidden="true"
                    />
                  </div>
                )}
              </div>
            )}

            {secondaryFilterCount > 0 && (
              <button
                type="button"
                onClick={() =>
                  onChange({
                    subjects: [],
                    urgentOnly: false,
                    hasAttachment: false,
                    sender: '',
                    groupId: null,
                  })
                }
                className="rounded-lg px-2 py-1 text-[12.5px] font-medium ui-btn-ghost"
              >
                Reset these filters
              </button>
            )}
          </div>
        )}
      </div>

      {/* Active filter chips (only what isn't already visible above) */}
      {hasChips && (
        <div className="flex flex-wrap items-center gap-1.5">
          {filters.selectedDate && (
            <Chip tone="active" onRemove={() => onChange({ selectedDate: null })}>
              {formatChipDate(filters.selectedDate)}
            </Chip>
          )}
          {filters.subjects.map((subj) => (
            <Chip key={subj} onRemove={() => toggleSubject(subj)}>
              {subj}
            </Chip>
          ))}
          {filters.urgentOnly && (
            <Chip tone="warning" onRemove={() => onChange({ urgentOnly: false })}>
              Urgent
            </Chip>
          )}
          {filters.hasAttachment && (
            <Chip onRemove={() => onChange({ hasAttachment: false })}>Has attachment</Chip>
          )}
          {selectedGroupObj && (
            <Chip tone="active" onRemove={() => onChange({ groupId: null })}>
              {selectedGroupObj.title}
            </Chip>
          )}
          {filters.sender && <Chip onRemove={() => onChange({ sender: '' })}>{filters.sender}</Chip>}
        </div>
      )}

      {hasAnyFilter && !hasChips && (filters.kind !== 'all' || filters.q.trim()) && (
        <button
          type="button"
          onClick={onClearAll}
          className="rounded-lg px-2 py-1 text-[12.5px] font-medium ui-btn-ghost"
        >
          Clear all
        </button>
      )}
      {hasChips && (
        <button
          type="button"
          onClick={onClearAll}
          className="-mt-1 rounded-lg px-2 py-1 text-[12.5px] font-medium ui-btn-ghost"
        >
          Clear all
        </button>
      )}
    </div>
  )
}