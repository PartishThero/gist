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
    const id = setInterval(() => setNow(new Date()), 1000)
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
  const hours = hour24 % 12

  const secDeg = seconds * 6
  const minDeg = minutes * 6 + seconds * 0.1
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
  const ticks = Array.from({ length: 24 }, (_, i) => i * 15)

  return (
    <div className="rounded-[20px] glass-card p-3.5 space-y-3">
      <div className="flex items-center gap-4">
        {/* Minimalist SVG Clock Face matching Pinterest reference */}
        <div className="relative shrink-0 w-[86px] h-[86px]">
          <svg viewBox="0 0 100 100" className="w-full h-full" aria-hidden="true">
            {ticks.map((deg) => {
              const isQuarter = deg % 90 === 0
              const rad = ((deg - 90) * Math.PI) / 180
              const rOuter = 44
              const rInner = isQuarter ? 38.5 : 41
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
                  stroke={isQuarter ? '#2D5A47' : '#B7D4C0'}
                  strokeWidth={isQuarter ? '1.6' : '1.1'}
                  strokeLinecap="round"
                />
              )
            })}

            <line
              x1="50"
              y1="50"
              x2="50"
              y2="27"
              stroke="#064E3B"
              strokeWidth="2.4"
              strokeLinecap="round"
              transform={`rotate(${hourDeg} 50 50)`}
            />
            <line
              x1="50"
              y1="50"
              x2="50"
              y2="18"
              stroke="#064E3B"
              strokeWidth="1.8"
              strokeLinecap="round"
              transform={`rotate(${minDeg} 50 50)`}
            />
            <line
              x1="50"
              y1="56"
              x2="50"
              y2="15"
              stroke="#10B981"
              strokeWidth="1"
              strokeLinecap="round"
              transform={`rotate(${secDeg} 50 50)`}
            />
            <circle cx="50" cy="50" r="3" fill="#064E3B" />
          </svg>
        </div>

        <div className="min-w-0 flex-1">
          <div className="text-[22px] font-semibold tracking-tight text-[#062E22] leading-tight">
            {timeLabel}
          </div>
          <div className="text-[13px] text-[#466D5B] mt-0.5">
            {parts.weekday}, {dayOrdinal} {parts.month}
          </div>
        </div>
      </div>

      {/* Clickable stats bar underneath (no separate urgent pill) */}
      <div className="pt-2 border-t border-[#D7EBDD] flex flex-wrap items-center gap-1.5 text-[12px]">
        <button
          type="button"
          onClick={onFilterOverdue}
          className={`rounded-md px-1.5 py-1 font-medium transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#064E3B]/45 ${
            overdueCount > 0
              ? 'text-[#B45309] bg-[#FFFBEB] hover:bg-[#FEF3C7]'
              : 'text-[#466D5B] hover:bg-[#EDF7F0]'
          }`}
        >
          {overdueCount} overdue
        </button>
        <span className="text-[#7DA390]" aria-hidden="true">·</span>
        <button
          type="button"
          onClick={onFilterToday}
          className="rounded-md px-1.5 py-1 font-medium text-[#1F4736] hover:bg-[#EDF7F0] transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#064E3B]/45"
        >
          {dueTodayCount} due today
        </button>
        <span className="text-[#7DA390]" aria-hidden="true">·</span>
        <button
          type="button"
          onClick={onFilterUrgent}
          className="rounded-md px-1.5 py-1 font-medium text-[#1F4736] hover:bg-[#EDF7F0] transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#064E3B]/45"
        >
          {urgentCount} urgent
        </button>
      </div>
    </div>
  )
}
