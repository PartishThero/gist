import { AlertTriangle, CalendarCheck, Flame } from 'lucide-react'
import { useEffect, useState } from 'react'

interface AnalogClockCardProps {
  timezone: string
  overdueCount: number
  dueTodayCount: number
  urgentCount: number
  onFilterOverdue: () => void
  onFilterToday: () => void
  onFilterUrgent: () => void
}

function formatOrdinalDay(day: number): string {
  if (day > 3 && day < 21) return `${day}th`
  switch (day % 10) {
    case 1:
      return `${day}st`
    case 2:
      return `${day}nd`
    case 3:
      return `${day}rd`
    default:
      return `${day}th`
  }
}

export function AnalogClockCard({
  timezone,
  overdueCount,
  dueTodayCount,
  urgentCount,
  onFilterOverdue,
  onFilterToday,
  onFilterUrgent,
}: AnalogClockCardProps) {
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 250)
    return () => clearInterval(id)
  }, [])

  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  })
    .formatToParts(now)
    .reduce<Record<string, string>>((acc, p) => {
      if (p.type !== 'literal') acc[p.type] = p.value
      return acc
    }, {})

  const hour24 = Number(parts.hour || 0) % 24
  const minutes = Number(parts.minute || 0)
  const seconds = Number(parts.second || 0)
  const millis = now.getMilliseconds()
  const hours = hour24 % 12

  const smoothSec = seconds + millis / 1000
  const secDeg = smoothSec * 6
  const minDeg = minutes * 6 + smoothSec * 0.1
  const hourDeg = hours * 30 + minutes * 0.5

  const timeLabel = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  })
    .format(now)
    .toLowerCase()
    .replace(' ', '')

  const dayOrdinal = formatOrdinalDay(Number(parts.day || 1))
  const ticks = Array.from({ length: 60 }, (_, i) => i * 6)

  return (
    <div className="rounded-[20px] glass-card p-3.5 sm:p-4 space-y-3.5">
      <div className="flex items-center gap-4">
        {/* Hero Analog Clock Dial */}
        <div className="relative shrink-0 w-[92px] h-[92px] rounded-full bg-[var(--theme-surface-soft)] border border-[var(--theme-border)] shadow-[inset_0_2px_6px_var(--theme-shadow-soft)]">
          <svg viewBox="0 0 100 100" className="w-full h-full" aria-hidden="true">
            {ticks.map((deg) => {
              const isHour = deg % 30 === 0
              const isQuarter = deg % 90 === 0
              const rad = ((deg - 90) * Math.PI) / 180
              const rOuter = 44
              const rInner = isQuarter ? 38 : isHour ? 40 : 42.2
              const x1 = 50 + rInner * Math.cos(rad)
              const y1 = 50 + rInner * Math.sin(rad)
              const x2 = 50 + rOuter * Math.cos(rad)
              const y2 = 50 + rOuter * Math.sin(rad)
              return (
                <line
                  key={deg}
                  x1={x1}
                  y1={y1}
                  x2={x2}
                  y2={y2}
                  stroke={
                    isQuarter
                      ? 'var(--theme-ink-muted)'
                      : isHour
                        ? 'var(--theme-border-strong)'
                        : 'var(--theme-ink-faint)'
                  }
                  strokeWidth={isQuarter ? '1.35' : isHour ? '1' : '0.6'}
                  strokeLinecap="round"
                  opacity={isHour ? 1 : 0.6}
                />
              )
            })}

            <line
              x1="50"
              y1="50"
              x2="50"
              y2="28"
              stroke="var(--theme-ink)"
              strokeWidth="2"
              strokeLinecap="round"
              transform={`rotate(${hourDeg} 50 50)`}
            />
            <line
              x1="50"
              y1="50"
              x2="50"
              y2="18"
              stroke="var(--theme-ink-strong)"
              strokeWidth="1.4"
              strokeLinecap="round"
              transform={`rotate(${minDeg} 50 50)`}
            />
            <line
              x1="50"
              y1="57"
              x2="50"
              y2="15"
              stroke="var(--theme-accent-mid)"
              strokeWidth="0.9"
              strokeLinecap="round"
              transform={`rotate(${secDeg} 50 50)`}
            />
            <circle cx="50" cy="50" r="2.6" fill="var(--theme-ink)" />
            <circle cx="50" cy="50" r="1.1" fill="var(--theme-accent-light)" />
          </svg>
        </div>

        <div className="min-w-0 flex-1">
          <div className="text-[24px] font-semibold tracking-tight text-[var(--theme-ink)] leading-tight tabular-nums">
            {timeLabel}
          </div>
          <div className="text-[13px] font-medium text-[var(--theme-ink-muted)] mt-0.5 tabular-nums">
            {parts.weekday}, {dayOrdinal} {parts.month}
          </div>
          <div className="mt-1 text-[12px] text-[var(--theme-ink-subtle)] truncate">
            {timezone.replace('_', ' ')}
          </div>
        </div>
      </div>

      {/* Three balanced icon stat chips */}
      <div className="grid grid-cols-3 gap-1.5 pt-2.5 border-t border-[var(--theme-border-subtle)]">
        <button
          type="button"
          onClick={onFilterOverdue}
          className={`min-h-[44px] rounded-xl border px-2 py-1.5 text-left transition-[background-color,border-color,transform] duration-150 active:scale-[0.97] cursor-pointer ${
            overdueCount > 0
              ? 'bg-[var(--theme-warning-bg)] border-[var(--theme-warning-border)] text-[var(--theme-warning-ink)] hover:bg-[var(--theme-warning-bg-hover)]'
              : 'bg-[var(--theme-surface-soft)] border-[var(--theme-border)] text-[var(--theme-ink-muted)] hover:bg-[var(--theme-surface-tint)]'
          }`}
        >
          <div className="flex items-center gap-1 text-[15px] font-semibold leading-none tabular-nums">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>{overdueCount}</span>
          </div>
          <div className="text-[12px] font-medium mt-1">Overdue</div>
        </button>

        <button
          type="button"
          onClick={onFilterToday}
          className="min-h-[44px] rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-2 py-1.5 text-left text-[var(--theme-ink-strong)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 cursor-pointer"
        >
          <div className="flex items-center gap-1 text-[15px] font-semibold leading-none tabular-nums">
            <CalendarCheck className="w-3.5 h-3.5 shrink-0 text-[var(--theme-accent-mid)]" aria-hidden="true" />
            <span>{dueTodayCount}</span>
          </div>
          <div className="text-[12px] font-medium text-[var(--theme-ink-muted)] mt-1">Today</div>
        </button>

        <button
          type="button"
          onClick={onFilterUrgent}
          className="min-h-[44px] rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-2 py-1.5 text-left text-[var(--theme-ink-strong)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 cursor-pointer"
        >
          <div className="flex items-center gap-1 text-[15px] font-semibold leading-none tabular-nums">
            <Flame className="w-3.5 h-3.5 shrink-0 text-[var(--theme-warning-accent)]" aria-hidden="true" />
            <span>{urgentCount}</span>
          </div>
          <div className="text-[12px] font-medium text-[var(--theme-ink-muted)] mt-1">Urgent</div>
        </button>
      </div>
    </div>
  )
}
