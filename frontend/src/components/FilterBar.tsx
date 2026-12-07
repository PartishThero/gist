import { ChevronDown, Paperclip, Search, SlidersHorizontal, X } from 'lucide-react'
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
  { key: 'all', label: 'All types' },
  { key: 'deadline', label: 'Deadlines' },
  { key: 'event', label: 'Events' },
  { key: 'info', label: 'FYI' },
]

function formatChipDate(iso: string): string {
  if (iso === 'undated') return 'No date'
  const d = new Date(`${iso}T12:00:00Z`)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleDateString('en-US', { day: 'numeric', month: 'short', timeZone: 'UTC' })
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
  const [subjectMenuOpen, setSubjectMenuOpen] = useState(false)
  const [filtersPopoverOpen, setFiltersPopoverOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)

  const enabledGroups = availableGroups.filter((g) => g.enabled)
  const selectedGroupObj = enabledGroups.find((g) => g.id === filters.groupId) || null

  const secondaryFilterCount =
    filters.subjects.length +
    (filters.urgentOnly ? 1 : 0) +
    (filters.hasAttachment ? 1 : 0) +
    (filters.sender ? 1 : 0) +
    (filters.groupId ? 1 : 0)

  const hasActiveFilters =
    Boolean(filters.q.trim()) ||
    filters.kind !== 'all' ||
    secondaryFilterCount > 0 ||
    Boolean(filters.selectedDate)

  useEffect(() => {
    if (!subjectMenuOpen && !filtersPopoverOpen) return
    const handlePointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setSubjectMenuOpen(false)
        setFiltersPopoverOpen(false)
      }
    }
    const handleEsc = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSubjectMenuOpen(false)
        setFiltersPopoverOpen(false)
      }
    }
    document.addEventListener('mousedown', handlePointerDown)
    window.addEventListener('keydown', handleEsc)
    return () => {
      document.removeEventListener('mousedown', handlePointerDown)
      window.removeEventListener('keydown', handleEsc)
    }
  }, [subjectMenuOpen, filtersPopoverOpen])

  function toggleSubject(subj: string) {
    const exists = filters.subjects.includes(subj)
    onChange({
      subjects: exists
        ? filters.subjects.filter((s) => s !== subj)
        : [...filters.subjects, subj],
    })
  }

  const controlBase =
    'h-[38px] rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-elevated)] text-[12.5px] font-medium text-[var(--theme-ink-body)] transition-[border-color,background-color] duration-150 focus:outline-none focus:border-[var(--theme-accent-mid)] cursor-pointer'

  const renderSecondaryControls = () => (
    <>
      {/* Subject multi-select */}
      {availableSubjects.length > 0 && (
        <div className="relative">
          <button
            type="button"
            aria-expanded={subjectMenuOpen}
            onClick={() => setSubjectMenuOpen((v) => !v)}
            className={`${controlBase} inline-flex items-center justify-between gap-2 px-3 w-full md:w-auto ${
              filters.subjects.length > 0
                ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)] font-semibold'
                : 'hover:bg-[var(--theme-surface-soft)]'
            }`}
          >
            <span>
              {filters.subjects.length > 0 ? `Subjects (${filters.subjects.length})` : 'Subjects'}
            </span>
            <ChevronDown
              className={`w-3.5 h-3.5 text-[var(--theme-ink-muted)] transition-transform duration-150 ${
                subjectMenuOpen ? 'rotate-180' : ''
              }`}
              aria-hidden="true"
            />
          </button>

          {subjectMenuOpen && (
            <div className="absolute left-0 mt-1.5 z-30 w-56 max-w-[calc(100vw-2rem)] rounded-xl bg-[var(--theme-surface-overlay)] border border-[var(--theme-border-strong)] shadow-xl p-2 space-y-1 max-h-60 overflow-y-auto">
              {availableSubjects.map((subj) => {
                const checked = filters.subjects.includes(subj)
                return (
                  <label
                    key={subj}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[13px] text-[var(--theme-ink)] hover:bg-[var(--theme-surface-tint)] cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleSubject(subj)}
                      className="rounded border-[var(--theme-border-strong)] accent-[var(--theme-accent)]"
                    />
                    <span className="truncate">{subj}</span>
                  </label>
                )
              })}
            </div>
          )}
        </div>
      )}

      <button
        type="button"
        aria-pressed={filters.urgentOnly}
        onClick={() => onChange({ urgentOnly: !filters.urgentOnly })}
        className={`${controlBase} w-full md:w-auto px-3 ${
          filters.urgentOnly
            ? 'bg-[var(--theme-warning-bg)] border-[var(--theme-warning-border)] text-[var(--theme-warning-ink)] font-semibold'
            : 'hover:bg-[var(--theme-surface-soft)]'
        }`}
      >
        Urgent only
      </button>

      <button
        type="button"
        aria-pressed={filters.hasAttachment}
        onClick={() => onChange({ hasAttachment: !filters.hasAttachment })}
        className={`${controlBase} w-full md:w-auto inline-flex items-center justify-center md:justify-start gap-1.5 px-3 ${
          filters.hasAttachment
            ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)] font-semibold'
            : 'hover:bg-[var(--theme-surface-soft)]'
        }`}
      >
        <Paperclip className="w-3.5 h-3.5" />
        <span>Has attachment</span>
      </button>

      {enabledGroups.length > 1 && (
        <div className="relative">
          <select
            aria-label="Filter by Telegram group"
            value={filters.groupId ? String(filters.groupId) : ''}
            onChange={(e) => onChange({ groupId: e.target.value ? e.target.value : null })}
            className={`${controlBase} appearance-none pl-3 pr-8 max-w-full md:max-w-[190px] w-full truncate ${
              filters.groupId
                ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)] font-semibold'
                : 'hover:bg-[var(--theme-surface-soft)]'
            }`}
          >
            <option value="">All groups ({enabledGroups.length})</option>
            {enabledGroups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.title}
              </option>
            ))}
          </select>
          <ChevronDown
            className="w-3.5 h-3.5 text-[var(--theme-ink-muted)] pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
            aria-hidden="true"
          />
        </div>
      )}

      {availableSenders.length > 0 && (
        <div className="relative">
          <select
            aria-label="Filter by sender"
            value={filters.sender}
            onChange={(e) => onChange({ sender: e.target.value })}
            className={`${controlBase} appearance-none pl-3 pr-8 max-w-full md:max-w-[170px] w-full truncate ${
              filters.sender
                ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)] font-semibold'
                : 'hover:bg-[var(--theme-surface-soft)]'
            }`}
          >
            <option value="">All senders</option>
            {availableSenders.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          <ChevronDown
            className="w-3.5 h-3.5 text-[var(--theme-ink-muted)] pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
            aria-hidden="true"
          />
        </div>
      )}
    </>
  )

  return (
    <div ref={containerRef} className="space-y-2.5">
      {/* Row 1: Search + Horizon toggle */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
        <div className="relative flex-1 min-w-0">
          <Search
            className="w-4 h-4 text-[var(--theme-ink-muted)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
            aria-hidden="true"
          />
          <input
            ref={searchRef}
            type="search"
            aria-label="Search updates"
            value={filters.q}
            onChange={(e) => onChange({ q: e.target.value })}
            placeholder="Search jury, subject, sender, PDF… (press /)"
            className="w-full h-[38px] rounded-xl bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] pl-9 pr-3 text-[13.5px] text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)] focus:outline-none focus:border-[var(--theme-accent-mid)] focus:ring-2 focus:ring-[var(--theme-accent-glow)]"
          />
        </div>

        <div
          role="group"
          aria-label="Date horizon"
          className="grid grid-cols-2 sm:inline-flex items-center h-[38px] rounded-xl bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] p-0.5 shrink-0"
        >
          <button
            type="button"
            onClick={() => onChange({ scope: 'focused' })}
            className={`h-full rounded-[10px] px-2.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
              filters.scope === 'focused'
                ? 'bg-[var(--theme-chip-active-bg)] text-[var(--theme-ink)] font-semibold'
                : 'text-[var(--theme-ink-muted)] hover:text-[var(--theme-ink)]'
            }`}
          >
            Today &amp; next 7d
          </button>
          <button
            type="button"
            onClick={() => onChange({ scope: 'all' })}
            className={`h-full rounded-[10px] px-2.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
              filters.scope === 'all'
                ? 'bg-[var(--theme-chip-active-bg)] text-[var(--theme-ink)] font-semibold'
                : 'text-[var(--theme-ink-muted)] hover:text-[var(--theme-ink)]'
            }`}
          >
            Show all
          </button>
        </div>
      </div>

      {/* Row 2: Type segmented control separated cleanly from secondary filters */}
      <div className="relative flex flex-wrap items-center justify-between md:justify-start gap-2">
        <div
          role="group"
          aria-label="Filter by kind"
          className="inline-flex items-center h-[38px] gap-0.5 max-w-full overflow-x-auto rounded-xl bg-[var(--theme-surface-elevated)] border border-[var(--theme-border)] p-0.5"
        >
          {KIND_CHIPS.map((c) => {
            const active = filters.kind === c.key
            return (
              <button
                key={c.key}
                type="button"
                aria-pressed={active}
                onClick={() => onChange({ kind: c.key })}
                className={`h-full shrink-0 rounded-[10px] px-2.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-[var(--theme-chip-active-bg)] text-[var(--theme-ink)] font-semibold'
                    : 'text-[var(--theme-ink-muted)] hover:text-[var(--theme-ink)] hover:bg-[var(--theme-surface-soft)]'
                }`}
              >
                {c.label}
              </button>
            )
          })}
        </div>

        <span
          className="hidden md:block h-5 w-px bg-[var(--theme-border-subtle)]"
          aria-hidden="true"
        />

        {/* Desktop inline secondary filters */}
        <div className="hidden md:flex flex-wrap items-center gap-1.5">
          {renderSecondaryControls()}
        </div>

        {/* Narrow viewport collapsed "Filters" popover */}
        <div className="md:hidden">
          <button
            type="button"
            aria-expanded={filtersPopoverOpen}
            onClick={() => setFiltersPopoverOpen((v) => !v)}
            className={`${controlBase} inline-flex items-center gap-1.5 px-3 ${
              secondaryFilterCount > 0 || filtersPopoverOpen
                ? 'bg-[var(--theme-chip-active-bg)] border-[var(--theme-accent-mid)] text-[var(--theme-ink)] font-semibold'
                : 'hover:bg-[var(--theme-surface-soft)]'
            }`}
          >
            <SlidersHorizontal className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Filters</span>
            {secondaryFilterCount > 0 && (
              <span className="rounded-md bg-[var(--theme-accent)] px-1.5 py-0.5 font-mono text-[11px] tabular-nums text-[var(--theme-accent-ink)]">
                {secondaryFilterCount}
              </span>
            )}
            <ChevronDown
              className={`w-3.5 h-3.5 text-[var(--theme-ink-muted)] transition-transform duration-150 ${
                filtersPopoverOpen ? 'rotate-180' : ''
              }`}
              aria-hidden="true"
            />
          </button>

          {filtersPopoverOpen && (
            <div
              data-filters-popover
              className="absolute left-0 right-0 sm:left-auto sm:right-0 top-full mt-1.5 z-30 sm:w-72 rounded-2xl bg-[var(--theme-surface-overlay)] border border-[var(--theme-border-strong)] shadow-xl p-3 flex flex-col gap-2"
            >
              {renderSecondaryControls()}
            </div>
          )}
        </div>
      </div>

      {/* Row 3: Visible removable active filter chips */}
      {hasActiveFilters && (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          {filters.selectedDate && (
            <button
              type="button"
              onClick={() => onChange({ selectedDate: null })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-chip-active-bg)] border border-[var(--theme-accent-mid)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink)] cursor-pointer"
            >
              Showing {formatChipDate(filters.selectedDate)}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.kind !== 'all' && (
            <button
              type="button"
              onClick={() => onChange({ kind: 'all' })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border-strong)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-body)] cursor-pointer"
            >
              Type: {filters.kind}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.subjects.map((subj) => (
            <button
              key={subj}
              type="button"
              onClick={() => toggleSubject(subj)}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border-strong)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-body)] cursor-pointer"
            >
              {subj}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          ))}
          {filters.urgentOnly && (
            <button
              type="button"
              onClick={() => onChange({ urgentOnly: false })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-warning-bg)] border border-[var(--theme-warning-border)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-warning-ink)] cursor-pointer"
            >
              Urgent
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.hasAttachment && (
            <button
              type="button"
              onClick={() => onChange({ hasAttachment: false })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border-strong)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-body)] cursor-pointer"
            >
              Has attachment
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {selectedGroupObj && (
            <button
              type="button"
              onClick={() => onChange({ groupId: null })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-chip-active-bg)] border border-[var(--theme-accent-mid)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink)] cursor-pointer"
            >
              Group: {selectedGroupObj.title}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.sender && (
            <button
              type="button"
              onClick={() => onChange({ sender: '' })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border-strong)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-body)] cursor-pointer"
            >
              Sender: {filters.sender}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.q.trim() && (
            <button
              type="button"
              onClick={() => onChange({ q: '' })}
              className="inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-elevated)] border border-[var(--theme-border-strong)] px-2.5 py-1 text-[12px] font-medium text-[var(--theme-ink-body)] cursor-pointer"
            >
              “{filters.q.trim()}”
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          <button
            type="button"
            onClick={onClearAll}
            className="text-[12.5px] font-medium text-[var(--theme-ink-body)] underline hover:text-[var(--theme-ink)] px-1.5 py-1 cursor-pointer"
          >
            Clear all
          </button>
        </div>
      )}
    </div>
  )
}
