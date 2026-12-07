import { CalendarX, ChevronLeft, ChevronRight, X } from 'lucide-react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useState } from 'react'
import type { DateMetaEntry } from '../types'

interface MiniCalendarCardProps {
  timezone: string
  selectedDate: string | null
  dateMeta: Record<string, DateMetaEntry>
  undatedCount: number
  onSelectDate: (isoDate: string | null) => void
}

const WEEKDAYS = ['M', 'T', 'W', 'T', 'F', 'S', 'S']
const WEEKDAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const EASE = [0.23, 1, 0.32, 1] as const

function toIsoDate(year: number, monthIndex: number, day: number): string {
  const m = String(monthIndex + 1).padStart(2, '0')
  const d = String(day).padStart(2, '0')
  return `${year}-${m}-${d}`
}

export function MiniCalendarCard({
  timezone,
  selectedDate,
  dateMeta,
  undatedCount,
  onSelectDate,
}: MiniCalendarCardProps) {
  const reduced = useReducedMotion()

  const todayIso = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())

  const [todayYear, todayMonth] = todayIso.split('-').map(Number)
  const [viewDate, setViewDate] = useState(() => new Date(todayYear, todayMonth - 1, 1))
  const [direction, setDirection] = useState<1 | -1>(1)

  const year = viewDate.getFullYear()
  const month = viewDate.getMonth()
  const monthLabel = viewDate.toLocaleDateString('en-US', { month: 'long' })
  const monthKey = `${year}-${month}`
  const isCurrentMonth = year === todayYear && month === todayMonth - 1

  // Always 6 rows so the card never changes height (and 6-week months are never cut off)
  const firstDayJs = new Date(year, month, 1).getDay()
  const offsetMonStart = (firstDayJs + 6) % 7
  const cells: { day: number; iso: string; currentMonth: boolean }[] = []
  for (let i = 0; i < 42; i++) {
    const d = new Date(year, month, 1 - offsetMonStart + i)
    cells.push({
      day: d.getDate(),
      iso: toIsoDate(d.getFullYear(), d.getMonth(), d.getDate()),
      currentMonth: d.getMonth() === month,
    })
  }

  function go(delta: -1 | 1) {
    setDirection(delta)
    setViewDate(new Date(year, month + delta, 1))
  }

  function goToday() {
    const target = new Date(todayYear, todayMonth - 1, 1)
    setDirection(target.getTime() > viewDate.getTime() ? 1 : -1)
    setViewDate(target)
  }

  const slide = reduced ? 0 : 28

  return (
    <div className="flex h-full flex-col gap-2.5">
      {/* Header */}
      <div className="flex items-center justify-between px-0.5">
        <button
          type="button"
          onClick={goToday}
          disabled={isCurrentMonth}
          title={isCurrentMonth ? undefined : 'Back to today'}
          className="flex items-baseline gap-1.5 rounded-lg px-1 py-0.5 text-left disabled:cursor-default cursor-pointer"
        >
          <span className="text-[15px] font-semibold tracking-tight text-[var(--theme-ink-strong)]">
            {monthLabel}
          </span>
          <span className="text-[13px] font-medium tabular-nums text-[var(--theme-ink-muted)]">{year}</span>
        </button>

        <div className="flex items-center gap-0.5">
          <AnimatePresence initial={false}>
            {selectedDate && (
              <motion.button
                key="clear"
                type="button"
                onClick={() => onSelectDate(null)}
                initial={reduced ? { opacity: 1 } : { opacity: 0, scale: 0.9 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.9 }}
                transition={{ duration: reduced ? 0 : 0.15, ease: EASE }}
                className="mr-1 inline-flex min-h-[28px] items-center gap-1 rounded-full px-2.5 py-0.5 text-[12px] font-medium ui-btn-tonal"
              >
                Clear
                <X className="h-3 w-3" aria-hidden="true" />
              </motion.button>
            )}
          </AnimatePresence>
          <button
            type="button"
            aria-label="Previous month"
            onClick={() => go(-1)}
            className="flex h-8 w-8 items-center justify-center rounded-lg ui-btn-ghost"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <button
            type="button"
            aria-label="Next month"
            onClick={() => go(1)}
            className="flex h-8 w-8 items-center justify-center rounded-lg ui-btn-ghost"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Grid card */}
      <div className="flex flex-1 flex-col rounded-[20px] glass-card p-3">
        <div className="mb-1 grid grid-cols-7 text-center" aria-hidden="true">
          {WEEKDAYS.map((w, i) => (
            <div key={i} className="py-1 text-[11.5px] font-medium text-[var(--theme-ink-muted)]">
              {w}
            </div>
          ))}
        </div>

        <div className="relative overflow-hidden">
          <AnimatePresence initial={false} mode="popLayout" custom={direction}>
            <motion.div
              key={monthKey}
              role="grid"
              aria-label={`${monthLabel} ${year}`}
              custom={direction}
              initial={{ opacity: 0, x: direction * slide }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: -direction * slide }}
              transition={{ duration: reduced ? 0 : 0.22, ease: EASE }}
              className="grid grid-cols-7 gap-y-1"
            >
              {cells.map((cell) => {
                const isSelected = selectedDate === cell.iso
                const isToday = todayIso === cell.iso
                const meta = dateMeta?.[cell.iso]
                const hasEvents = Boolean(meta && meta.count > 0)
                const dayOfWeek = new Date(`${cell.iso}T12:00:00`).getDay()
                const longName = `${WEEKDAY_NAMES[(dayOfWeek + 6) % 7]} ${cell.iso}`

                const stateCls = isToday
                  ? 'bg-[var(--theme-accent)] text-[var(--theme-accent-ink)] font-semibold shadow-xs'
                  : isSelected
                    ? 'bg-[var(--theme-chip-active-bg)] text-[var(--theme-ink)] font-semibold'
                    : cell.currentMonth
                      ? 'text-[var(--theme-ink-body)] hover:bg-[var(--theme-surface-soft)]'
                      : 'text-[var(--theme-ink-faint)] hover:bg-[var(--theme-surface-soft)]'

                const ringCls = isSelected
                  ? isToday
                    ? 'ring-2 ring-[var(--theme-accent-ring)] ring-offset-2 ring-offset-[var(--theme-panel-solid)]'
                    : 'ring-2 ring-[var(--theme-accent)]'
                  : ''

                const tooltip = hasEvents
                  ? `${meta.count} ${meta.count === 1 ? 'item' : 'items'} due${
                      meta.has_urgent ? ' (includes urgent/overdue)' : ''
                    }`
                  : undefined

                return (
                  <div key={cell.iso} role="gridcell" className="flex justify-center">
                    <button
                      type="button"
                      aria-current={isToday ? 'date' : undefined}
                      aria-label={`${longName}${hasEvents ? `, ${meta.count} due` : ''}`}
                      aria-pressed={isSelected}
                      title={tooltip}
                      onClick={() => onSelectDate(isSelected ? null : cell.iso)}
                      className={`relative flex h-9 w-9 items-center justify-center rounded-xl text-[12.5px] font-medium tabular-nums transition-[background-color,color,box-shadow,transform] duration-150 active:scale-90 cursor-pointer ${stateCls} ${ringCls}`}
                    >
                      {cell.day}
                      {hasEvents && (
                        <span
                          aria-hidden="true"
                          className={`absolute bottom-1 left-1/2 h-1 w-1 -translate-x-1/2 rounded-full ${
                            isToday
                              ? 'bg-[var(--theme-accent-ink)]'
                              : meta.has_urgent
                                ? 'bg-[var(--theme-warning-accent)]'
                                : 'bg-[var(--theme-accent-bright)]'
                          }`}
                        />
                      )}
                    </button>
                  </div>
                )
              })}
            </motion.div>
          </AnimatePresence>
        </div>

        <button
          type="button"
          data-active={selectedDate === 'undated'}
          aria-pressed={selectedDate === 'undated'}
          onClick={() => onSelectDate(selectedDate === 'undated' ? null : 'undated')}
          className="mt-3 flex min-h-[38px] w-full items-center justify-between rounded-xl px-3 py-1.5 text-[12.5px] font-medium ui-btn-tonal"
        >
          <span className="inline-flex items-center gap-2">
            <CalendarX className="h-3.5 w-3.5 text-[var(--theme-ink-muted)]" aria-hidden="true" />
            No date
          </span>
          <span className="rounded-md bg-[var(--theme-surface-tint)] px-1.5 py-0.5 font-mono text-[11.5px] tabular-nums text-[var(--theme-ink-body)]">
            {undatedCount}
          </span>
        </button>
      </div>
    </div>
  )
}