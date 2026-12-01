import { CalendarX, ChevronLeft, ChevronRight } from 'lucide-react'
import { useState } from 'react'
import type { DateMetaEntry } from '../types'

interface MiniCalendarCardProps {
  timezone: string
  selectedDate: string | null
  dateMeta: Record<string, DateMetaEntry>
  undatedCount: number
  onSelectDate: (isoDate: string | null) => void
}

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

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
  const todayIso = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date())

  const [todayYear, todayMonth] = todayIso.split('-').map(Number)
  const [viewDate, setViewDate] = useState(() => new Date(todayYear, todayMonth - 1, 1))

  const year = viewDate.getFullYear()
  const month = viewDate.getMonth()
  const monthName = viewDate.toLocaleDateString('en-US', { month: 'long', year: 'numeric' })

  const firstDayJs = new Date(year, month, 1).getDay()
  const offsetMonStart = (firstDayJs + 6) % 7
  const daysInMonth = new Date(year, month + 1, 0).getDate()
  const daysInPrevMonth = new Date(year, month, 0).getDate()

  const cells: { day: number; iso: string; currentMonth: boolean }[] = []

  for (let i = offsetMonStart - 1; i >= 0; i--) {
    const d = daysInPrevMonth - i
    const prevDate = new Date(year, month - 1, d)
    cells.push({
      day: d,
      iso: toIsoDate(prevDate.getFullYear(), prevDate.getMonth(), d),
      currentMonth: false,
    })
  }

  for (let d = 1; d <= daysInMonth; d++) {
    cells.push({
      day: d,
      iso: toIsoDate(year, month, d),
      currentMonth: true,
    })
  }

  while (cells.length < 35) {
    const d = cells.length - (offsetMonStart + daysInMonth) + 1
    const nextDate = new Date(year, month + 1, d)
    cells.push({
      day: d,
      iso: toIsoDate(nextDate.getFullYear(), nextDate.getMonth(), d),
      currentMonth: false,
    })
  }

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between px-0.5">
        <span className="text-[13px] font-semibold text-[#1E293B]">{monthName}</span>
        <div className="flex items-center gap-1">
          {selectedDate && (
            <button
              type="button"
              onClick={() => onSelectDate(null)}
              className="mr-1 min-h-[28px] text-[12px] font-medium text-[#334155] hover:text-[#111827] px-2 py-0.5 rounded-md bg-[#E2E8F0] transition-colors cursor-pointer"
            >
              Clear
            </button>
          )}
          <button
            type="button"
            aria-label="Previous month"
            onClick={() => setViewDate(new Date(year, month - 1, 1))}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-[#475569] hover:text-[#111827] hover:bg-[#E2E8F0] active:scale-95 transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-[#111827] cursor-pointer"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button
            type="button"
            aria-label="Next month"
            onClick={() => setViewDate(new Date(year, month + 1, 1))}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-[#475569] hover:text-[#111827] hover:bg-[#E2E8F0] active:scale-95 transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-[#111827] cursor-pointer"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="rounded-[20px] glass-card p-3">
        <div className="grid grid-cols-7 gap-y-1 text-center mb-1">
          {WEEKDAYS.map((w) => (
            <div key={w} className="text-[12px] font-medium text-[#475569] py-1">
              {w}
            </div>
          ))}
        </div>

        <div className="grid grid-cols-7 gap-1 text-center">
          {cells.slice(0, 35).map((cell) => {
            const isSelected = selectedDate === cell.iso
            const isToday = todayIso === cell.iso
            const meta = dateMeta?.[cell.iso]
            const hasEvents = Boolean(meta && meta.count > 0)

            let cellClasses =
              'relative h-8 w-full rounded-lg text-[12.5px] font-medium flex items-center justify-center transition-[background-color,color,border-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#111827]/45 focus-visible:ring-offset-2 cursor-pointer active:scale-95 '

            if (isSelected || (isToday && !selectedDate)) {
              // Reference style: dark rounded-square for active/today day
              cellClasses += 'bg-[#111827] text-white font-semibold shadow-xs'
            } else if (isToday && selectedDate) {
              // Secondary highlighted day (Today while another date is selected)
              cellClasses += 'bg-[#E2E8F0] text-[#111827] font-semibold hover:bg-[#CBD5E1]'
            } else if (!cell.currentMonth) {
              cellClasses += 'text-[#94A3B8] hover:bg-[#F8FAFC]'
            } else if (hasEvents) {
              cellClasses += 'bg-[#EEF2F6] text-[#111827] font-semibold hover:bg-[#E2E8F0]'
            } else {
              cellClasses += 'text-[#334155] hover:bg-[#F1F5F9]'
            }

            const dotTooltip = hasEvents
              ? `${meta.count} ${meta.count === 1 ? 'item' : 'items'} due${
                  meta.has_urgent ? ' (includes urgent/overdue)' : ''
                }${!cell.currentMonth ? ' · adjacent month' : ''}`
              : undefined

            return (
              <button
                key={cell.iso}
                type="button"
                aria-label={`${cell.iso}${hasEvents ? `, ${meta.count} due` : ''}`}
                aria-pressed={isSelected}
                onClick={() => onSelectDate(isSelected ? null : cell.iso)}
                className={cellClasses}
                title={dotTooltip}
              >
                {cell.day}
                {hasEvents && (
                  <span
                    title={dotTooltip}
                    className={`absolute bottom-0.5 left-1/2 -translate-x-1/2 w-1.5 h-1.5 rounded-full ${
                      meta.has_urgent ? 'bg-[#D97706]' : 'bg-[#475569]'
                    }`}
                  />
                )}
              </button>
            )
          })}
        </div>

        <button
          type="button"
          onClick={() => onSelectDate(selectedDate === 'undated' ? null : 'undated')}
          className={`mt-2.5 w-full min-h-[36px] rounded-xl border px-2.5 py-1.5 text-[12.5px] font-medium flex items-center justify-between transition-colors cursor-pointer ${
            selectedDate === 'undated'
              ? 'bg-[#DCE6F2] border-[#111827] text-[#111827]'
              : 'bg-[#F8FAFC] border-[#E2E8F0] text-[#334155] hover:bg-[#EEF2F6]'
          }`}
        >
          <span className="inline-flex items-center gap-1.5">
            <CalendarX className="w-3.5 h-3.5 text-[#475569]" />
            No date / FYI
          </span>
          <span className="font-mono text-[12px] text-[#475569]">{undatedCount}</span>
        </button>
      </div>
    </div>
  )
}
