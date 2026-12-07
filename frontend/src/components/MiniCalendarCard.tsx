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
        <span className="text-[13px] font-semibold text-[#0F2E22]">{monthName}</span>
        <div className="flex items-center gap-1">
          {selectedDate && (
            <button
              type="button"
              onClick={() => onSelectDate(null)}
              className="mr-1 min-h-[28px] text-[12px] font-medium text-[#1F4736] hover:text-[#062E22] px-2 py-0.5 rounded-md bg-[#DDF0E4] transition-colors cursor-pointer"
            >
              Clear
            </button>
          )}
          <button
            type="button"
            aria-label="Previous month"
            onClick={() => setViewDate(new Date(year, month - 1, 1))}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-[#466D5B] hover:text-[#062E22] hover:bg-[#DDF0E4] active:scale-95 transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-[#064E3B] cursor-pointer"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <button
            type="button"
            aria-label="Next month"
            onClick={() => setViewDate(new Date(year, month + 1, 1))}
            className="w-8 h-8 rounded-lg flex items-center justify-center text-[#466D5B] hover:text-[#062E22] hover:bg-[#DDF0E4] active:scale-95 transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-[#064E3B] cursor-pointer"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>
      </div>

      <div className="rounded-[20px] glass-card p-3">
        <div className="grid grid-cols-7 gap-y-1 text-center mb-1">
          {WEEKDAYS.map((w) => (
            <div key={w} className="text-[12px] font-medium text-[#466D5B] py-1">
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
              'relative h-9 sm:h-8 w-full rounded-lg text-[12.5px] font-medium flex items-center justify-center transition-[background-color,color,border-color,transform] duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#064E3B]/45 focus-visible:ring-offset-2 cursor-pointer active:scale-95 '

            if (isSelected || (isToday && !selectedDate)) {
              cellClasses += 'bg-[#064E3B] text-white font-semibold shadow-xs'
            } else if (isToday && selectedDate) {
              cellClasses += 'bg-[#DDF0E4] text-[#062E22] font-semibold hover:bg-[#C6E6D2]'
            } else if (!cell.currentMonth) {
              cellClasses += 'text-[#7DA390] hover:bg-[#F5FBF6]'
            } else if (hasEvents) {
              cellClasses += 'bg-[#EAF5EE] text-[#062E22] font-semibold hover:bg-[#DDF0E4]'
            } else {
              cellClasses += 'text-[#1F4736] hover:bg-[#EDF7F0]'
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
                      meta.has_urgent ? 'bg-[#D97706]' : 'bg-[#059669]'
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
          className={`mt-2.5 w-full min-h-[38px] sm:min-h-[36px] rounded-xl border px-2.5 py-1.5 text-[12.5px] font-medium flex items-center justify-between transition-colors cursor-pointer ${
            selectedDate === 'undated'
              ? 'bg-[#D1FAE5] border-[#064E3B] text-[#062E22]'
              : 'bg-[#F5FBF6] border-[#CFE3D5] text-[#1F4736] hover:bg-[#EDF7F0]'
          }`}
        >
          <span className="inline-flex items-center gap-1.5">
            <CalendarX className="w-3.5 h-3.5 text-[#466D5B]" />
            No date / FYI
          </span>
          <span className="font-mono text-[12px] text-[#466D5B]">{undatedCount}</span>
        </button>
      </div>
    </div>
  )
}
