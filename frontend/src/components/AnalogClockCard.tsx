import { AlertTriangle, CalendarCheck, Flame } from 'lucide-react'
import { useReducedMotion } from 'motion/react'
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

const TICKS = Array.from({ length: 60 }, (_, i) => i * 6)

function Stat({
  icon,
  value,
  label,
  tone,
  onClick,
}: {
  icon: React.ReactNode
  value: number
  label: string
  tone: 'warning' | 'neutral'
  onClick: () => void
}) {
  const isWarning = tone === 'warning'
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`${value} ${label}`}
      className={`group flex min-h-[58px] flex-col justify-between rounded-2xl px-3 py-2 text-left transition-[background-color,transform] duration-150 active:scale-[0.97] cursor-pointer ${
        isWarning
          ? 'bg-[var(--theme-warning-bg)] text-[var(--theme-warning-ink)] hover:bg-[var(--theme-warning-bg-hover)]'
          : 'ui-btn-tonal text-[var(--theme-ink-strong)]'
      }`}
    >
      <span className="flex items-center justify-between">
        <span className="text-[20px] font-semibold leading-none tabular-nums tracking-tight">{value}</span>
        {icon}
      </span>
      <span
        className={`text-[12px] font-medium ${
          isWarning ? '' : 'text-[var(--theme-ink-muted)]'
        }`}
      >
        {label}
      </span>
    </button>
  )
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
  const reduced = useReducedMotion()
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 250)
    return () => clearInterval(id)
  }, [])

  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    hour: 'numeric',
    minute: '2-digit',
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

  const clock12 = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  })
    .formatToParts(now)
    .reduce<Record<string, string>>((acc, p) => {
      if (p.type !== 'literal') acc[p.type] = p.value
      return acc
    }, {})

  const hour24 = Number(parts.hour || 0) % 24
  const minutes = Number(parts.minute || 0)
  const hours = hour24 % 12

  // Seconds hand uses a monotonic angle so it sweeps smoothly and never spins backwards at 60.
  // Whole-minute timezone offsets keep this aligned with the real second.
  const epochSeconds = now.getTime() / 1000
  const secDeg = epochSeconds * 6
  const secondsInMinute = epochSeconds % 60
  const minDeg = minutes * 6 + secondsInMinute * 0.1
  const hourDeg = hours * 30 + minutes * 0.5

  const dayOrdinal = formatOrdinalDay(Number(parts.day || 1))
  const tzLabel = timezone.replace(/_/g, ' ')

  const handStyle = (deg: number, smooth = false): React.CSSProperties => ({
    transform: `rotate(${deg}deg)`,
    transformOrigin: '50px 50px',
    transition: smooth && !reduced ? 'transform 0.25s linear' : undefined,
  })

  return (
    <div className="flex h-full flex-col justify-between gap-4 rounded-[22px] glass-card p-4 sm:p-[18px]">
      <div className="flex items-center gap-4">
        {/* Dial */}
        <div
          role="img"
          aria-label={`Clock showing ${clock12.hour}:${clock12.minute} ${clock12.dayPeriod}`}
          className="relative h-[96px] w-[96px] shrink-0 rounded-full border border-[var(--theme-border-subtle)] bg-[var(--theme-surface-soft)] shadow-[inset_0_2px_8px_var(--theme-shadow-soft)]"
        >
          <svg viewBox="0 0 100 100" className="h-full w-full" aria-hidden="true">
            {TICKS.map((deg) => {
              const isHour = deg % 30 === 0
              const isQuarter = deg % 90 === 0
              const rad = ((deg - 90) * Math.PI) / 180
              const rOuter = 45
              const rInner = isQuarter ? 38.5 : isHour ? 40.5 : 43
              return (
                <line
                  key={deg}
                  x1={50 + rInner * Math.cos(rad)}
                  y1={50 + rInner * Math.sin(rad)}
                  x2={50 + rOuter * Math.cos(rad)}
                  y2={50 + rOuter * Math.sin(rad)}
                  stroke={
                    isQuarter
                      ? 'var(--theme-ink-muted)'
                      : isHour
                        ? 'var(--theme-border-strong)'
                        : 'var(--theme-ink-faint)'
                  }
                  strokeWidth={isQuarter ? 1.5 : isHour ? 1.1 : 0.5}
                  strokeLinecap="round"
                  opacity={isHour ? 1 : 0.45}
                />
              )
            })}

            {/* Hour hand */}
            <line
              x1="50"
              y1="54"
              x2="50"
              y2="29"
              stroke="var(--theme-ink)"
              strokeWidth="2.6"
              strokeLinecap="round"
              style={handStyle(hourDeg)}
            />
            {/* Minute hand */}
            <line
              x1="50"
              y1="55"
              x2="50"
              y2="18"
              stroke="var(--theme-ink-strong)"
              strokeWidth="1.8"
              strokeLinecap="round"
              style={handStyle(minDeg)}
            />
            {/* Second hand with short tail */}
            <line
              x1="50"
              y1="59"
              x2="50"
              y2="14"
              stroke="var(--theme-accent-light)"
              strokeWidth="0.9"
              strokeLinecap="round"
              style={handStyle(secDeg, true)}
            />
            <circle cx="50" cy="50" r="3" fill="var(--theme-ink)" />
            <circle cx="50" cy="50" r="1.2" fill="var(--theme-accent-light)" />
          </svg>
        </div>

        {/* Digital readout */}
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-1 text-[var(--theme-ink)]">
            <span className="text-[30px] font-semibold leading-none tracking-tight tabular-nums">
              {clock12.hour}:{clock12.minute}
            </span>
            <span className="text-[14px] font-medium lowercase text-[var(--theme-ink-muted)]">
              {clock12.dayPeriod}
            </span>
          </div>
          <div className="mt-1.5 text-[13px] font-medium text-[var(--theme-ink-body)] tabular-nums">
            {parts.weekday}, {dayOrdinal} {parts.month}
          </div>
          <div className="mt-0.5 truncate text-[12px] text-[var(--theme-ink-subtle)]">{tzLabel}</div>
        </div>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-3 gap-2">
        <Stat
          tone={overdueCount > 0 ? 'warning' : 'neutral'}
          value={overdueCount}
          label="Overdue"
          onClick={onFilterOverdue}
          icon={<AlertTriangle className="h-4 w-4 shrink-0 opacity-80" aria-hidden="true" />}
        />
        <Stat
          tone="neutral"
          value={dueTodayCount}
          label="Today"
          onClick={onFilterToday}
          icon={
            <CalendarCheck
              className="h-4 w-4 shrink-0 text-[var(--theme-accent-mid)]"
              aria-hidden="true"
            />
          }
        />
        <Stat
          tone="neutral"
          value={urgentCount}
          label="Urgent"
          onClick={onFilterUrgent}
          icon={
            <Flame
              className="h-4 w-4 shrink-0 text-[var(--theme-warning-accent)]"
              aria-hidden="true"
            />
          }
        />
      </div>
    </div>
  )
}