import { ChevronDown, Paperclip, Search, X } from 'lucide-react'
import { useState } from 'react'
import type { MonitoredGroup, UpdateKind } from '../types'

export interface FilterState {
  q: string
  kind: UpdateKind | 'all'
  subjects: string[]
  urgentOnly: boolean
  hasAttachment: boolean
  sender: string
  selectedDate: string | null
  groupId?: number | null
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

  const enabledGroups = availableGroups.filter((g) => g.enabled)
  const selectedGroupObj = enabledGroups.find((g) => g.id === filters.groupId) || null

  const hasActiveFilters =
    Boolean(filters.q.trim()) ||
    filters.kind !== 'all' ||
    filters.subjects.length > 0 ||
    filters.urgentOnly ||
    filters.hasAttachment ||
    Boolean(filters.sender) ||
    Boolean(filters.selectedDate) ||
    Boolean(filters.groupId)

  function toggleSubject(subj: string) {
    const exists = filters.subjects.includes(subj)
    onChange({
      subjects: exists
        ? filters.subjects.filter((s) => s !== subj)
        : [...filters.subjects, subj],
    })
  }

  return (
    <div className="space-y-2.5">
      {/* Row 1: Search + Scope toggle */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
        <div className="relative flex-1">
          <Search
            className="w-4 h-4 text-[#475569] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
            aria-hidden="true"
          />
          <input
            ref={searchRef}
            type="search"
            aria-label="Search updates"
            value={filters.q}
            onChange={(e) => onChange({ q: e.target.value })}
            placeholder="Search jury, subject, sender, PDF… (press /)"
            className="w-full min-h-[40px] rounded-xl bg-white border border-[#CBD5E1] pl-9 pr-3 py-2 text-[13.5px] text-[#111827] placeholder:text-[#64748B] focus:outline-none focus:border-[#111827]"
          />
        </div>

        <div
          role="group"
          aria-label="Date horizon"
          className="inline-flex items-center rounded-xl bg-white border border-[#CBD5E1] p-1 shrink-0"
        >
          <button
            type="button"
            onClick={() => onChange({ scope: 'focused' })}
            className={`min-h-[32px] rounded-lg px-2.5 py-1 text-[12.5px] font-medium transition-colors cursor-pointer ${
              filters.scope === 'focused'
                ? 'bg-[#EEF2F6] text-[#111827] font-semibold'
                : 'text-[#475569] hover:text-[#111827]'
            }`}
          >
            Today &amp; next 7 days
          </button>
          <button
            type="button"
            onClick={() => onChange({ scope: 'all' })}
            className={`min-h-[32px] rounded-lg px-2.5 py-1 text-[12.5px] font-medium transition-colors cursor-pointer ${
              filters.scope === 'all'
                ? 'bg-[#EEF2F6] text-[#111827] font-semibold'
                : 'text-[#475569] hover:text-[#111827]'
            }`}
          >
            Show all
          </button>
        </div>
      </div>

      {/* Row 2: Kind chips + Subject multi-select + Urgent + Attachment + Sender */}
      <div className="flex flex-wrap items-center gap-1.5">
        <div
          role="group"
          aria-label="Filter by kind"
          className="inline-flex flex-wrap items-center gap-1 max-w-full rounded-xl bg-white border border-[#DCE5EE] p-1"
        >
          {KIND_CHIPS.map((c) => {
            const active = filters.kind === c.key
            return (
              <button
                key={c.key}
                type="button"
                aria-pressed={active}
                onClick={() => onChange({ kind: c.key })}
                className={`min-h-[32px] rounded-lg px-2.5 py-1 text-[12.5px] font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-[#DCE6F2] text-[#111827] font-semibold'
                    : 'text-[#475569] hover:text-[#111827] hover:bg-[#F8FAFC]'
                }`}
              >
                {c.label}
              </button>
            )
          })}
        </div>

        {/* Subject multi-select */}
        {availableSubjects.length > 0 && (
          <div className="relative">
            <button
              type="button"
              aria-expanded={subjectMenuOpen}
              onClick={() => setSubjectMenuOpen((v) => !v)}
              className={`min-h-[40px] inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
                filters.subjects.length > 0
                  ? 'bg-[#DCE6F2] border-[#64748B] text-[#111827]'
                  : 'bg-white border-[#DCE5EE] text-[#334155] hover:bg-[#F8FAFC]'
              }`}
            >
              <span>
                {filters.subjects.length > 0
                  ? `Subjects (${filters.subjects.length})`
                  : 'Subjects'}
              </span>
              <ChevronDown className="w-3.5 h-3.5" />
            </button>

            {subjectMenuOpen && (
              <div className="absolute left-0 mt-1.5 z-30 w-52 rounded-xl bg-white border border-[#CBD5E1] shadow-lg p-2 space-y-1 max-h-60 overflow-y-auto">
                {availableSubjects.map((subj) => {
                  const checked = filters.subjects.includes(subj)
                  return (
                    <label
                      key={subj}
                      className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[13px] text-[#111827] hover:bg-[#F1F5F9] cursor-pointer"
                    >
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleSubject(subj)}
                        className="rounded border-[#94A3B8]"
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
          className={`min-h-[40px] rounded-xl border px-3 py-1.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
            filters.urgentOnly
              ? 'bg-[#FFFBEB] border-[#F59E0B] text-[#B45309] font-semibold'
              : 'bg-white border-[#DCE5EE] text-[#334155] hover:bg-[#F8FAFC]'
          }`}
        >
          Urgent only
        </button>

        <button
          type="button"
          aria-pressed={filters.hasAttachment}
          onClick={() => onChange({ hasAttachment: !filters.hasAttachment })}
          className={`min-h-[40px] inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-[12.5px] font-medium transition-colors cursor-pointer ${
            filters.hasAttachment
              ? 'bg-[#DCE6F2] border-[#64748B] text-[#111827] font-semibold'
              : 'bg-white border-[#DCE5EE] text-[#334155] hover:bg-[#F8FAFC]'
          }`}
        >
          <Paperclip className="w-3.5 h-3.5" />
          Has attachment
        </button>

        {enabledGroups.length > 1 && (
          <select
            aria-label="Filter by Telegram group"
            value={filters.groupId ? String(filters.groupId) : ''}
            onChange={(e) =>
              onChange({ groupId: e.target.value ? Number(e.target.value) : null })
            }
            className={`min-h-[40px] max-w-[200px] truncate rounded-xl border px-2.5 py-1.5 text-[12.5px] font-medium focus:outline-none focus:border-[#111827] ${
              filters.groupId
                ? 'bg-[#DCE6F2] border-[#64748B] text-[#111827] font-semibold'
                : 'bg-white border-[#DCE5EE] text-[#334155]'
            }`}
          >
            <option value="">All groups ({enabledGroups.length})</option>
            {enabledGroups.map((g) => (
              <option key={g.id} value={g.id}>
                {g.title}
              </option>
            ))}
          </select>
        )}

        {availableSenders.length > 0 && (
          <select
            aria-label="Filter by sender"
            value={filters.sender}
            onChange={(e) => onChange({ sender: e.target.value })}
            className="min-h-[40px] rounded-xl border border-[#DCE5EE] bg-white px-2.5 py-1.5 text-[12.5px] font-medium text-[#334155] focus:outline-none focus:border-[#111827]"
          >
            <option value="">All senders</option>
            {availableSenders.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        )}
      </div>

      {/* Row 3: Visible removable active filter chips (including selected calendar date) */}
      {hasActiveFilters && (
        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
          {filters.selectedDate && (
            <button
              type="button"
              onClick={() => onChange({ selectedDate: null })}
              className="inline-flex items-center gap-1 rounded-lg bg-[#DCE6F2] border border-[#64748B] px-2.5 py-1 text-[12px] font-medium text-[#111827] cursor-pointer"
            >
              Showing {formatChipDate(filters.selectedDate)}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.kind !== 'all' && (
            <button
              type="button"
              onClick={() => onChange({ kind: 'all' })}
              className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1 text-[12px] font-medium text-[#334155] cursor-pointer"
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
              className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1 text-[12px] font-medium text-[#334155] cursor-pointer"
            >
              {subj}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          ))}
          {filters.urgentOnly && (
            <button
              type="button"
              onClick={() => onChange({ urgentOnly: false })}
              className="inline-flex items-center gap-1 rounded-lg bg-[#FFFBEB] border border-[#F59E0B]/60 px-2.5 py-1 text-[12px] font-medium text-[#B45309] cursor-pointer"
            >
              Urgent
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.hasAttachment && (
            <button
              type="button"
              onClick={() => onChange({ hasAttachment: false })}
              className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1 text-[12px] font-medium text-[#334155] cursor-pointer"
            >
              Has attachment
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {selectedGroupObj && (
            <button
              type="button"
              onClick={() => onChange({ groupId: null })}
              className="inline-flex items-center gap-1 rounded-lg bg-[#DCE6F2] border border-[#64748B] px-2.5 py-1 text-[12px] font-medium text-[#111827] cursor-pointer"
            >
              Group: {selectedGroupObj.title}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.sender && (
            <button
              type="button"
              onClick={() => onChange({ sender: '' })}
              className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1 text-[12px] font-medium text-[#334155] cursor-pointer"
            >
              Sender: {filters.sender}
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          {filters.q.trim() && (
            <button
              type="button"
              onClick={() => onChange({ q: '' })}
              className="inline-flex items-center gap-1 rounded-lg bg-white border border-[#CBD5E1] px-2.5 py-1 text-[12px] font-medium text-[#334155] cursor-pointer"
            >
              “{filters.q.trim()}”
              <X className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          )}
          <button
            type="button"
            onClick={onClearAll}
            className="text-[12.5px] font-medium text-[#334155] underline hover:text-[#111827] px-1.5 py-1 cursor-pointer"
          >
            Clear all
          </button>
        </div>
      )}
    </div>
  )
}
