import { useEffect, useState } from 'react'

interface AnalogClockCardProps {
  urgentCount: number
  onShowUrgent: () => void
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

export function AnalogClockCard({ urgentCount, onShowUrgent }: AnalogClockCardProps) {
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  const seconds = now.getSeconds()
  const minutes = now.getMinutes()
  const hours = now.getHours() % 12

  const secDeg = seconds * 6
  const minDeg = minutes * 6 + seconds * 0.1
  const hourDeg = hours * 30 + minutes * 0.5

  const timeLabel = now
    .toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit', hour12: true })
    .toLowerCase()
    .replace(' ', '')
  const weekday = now.toLocaleDateString('en-US', { weekday: 'short' })
  const month = now.toLocaleDateString('en-US', { month: 'short' })
  const dayOrdinal = formatOrdinalDay(now.getDate())

  const ticks = Array.from({ length: 24 }, (_, i) => i * 15)

  return (
    <div className="rounded-2xl bg-white border border-[#E1E8F0] px-4 py-3.5 shadow-[0_6px_24px_-12px_rgba(15,23,42,0.08)] flex items-center gap-4">
      {/* Minimalist SVG Clock Face matching Pinterest reference */}
      <div className="relative shrink-0 w-[92px] h-[92px]">
        <svg viewBox="0 0 100 100" className="w-full h-full">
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
                stroke={isQuarter ? '#475569' : '#CBD5E1'}
                strokeWidth={isQuarter ? '1.6' : '1.1'}
                strokeLinecap="round"
              />
            )
          })}

          {/* Hour hand */}
          <line
            x1="50"
            y1="50"
            x2="50"
            y2="27"
            stroke="#111827"
            strokeWidth="2.4"
            strokeLinecap="round"
            transform={`rotate(${hourDeg} 50 50)`}
          />
          {/* Minute hand */}
          <line
            x1="50"
            y1="50"
            x2="50"
            y2="18"
            stroke="#111827"
            strokeWidth="1.8"
            strokeLinecap="round"
            transform={`rotate(${minDeg} 50 50)`}
          />
          {/* Second hand */}
          <line
            x1="50"
            y1="56"
            x2="50"
            y2="15"
            stroke="#94A3B8"
            strokeWidth="1"
            strokeLinecap="round"
            transform={`rotate(${secDeg} 50 50)`}
          />
          <circle cx="50" cy="50" r="3" fill="#111827" />
        </svg>
      </div>

      <div className="min-w-0 flex-1">
        <div className="text-[20px] font-semibold tracking-tight text-[#111827] leading-tight">
          {timeLabel}
        </div>
        <div className="text-[12.5px] text-[#475569] mt-0.5">
          {weekday}, {dayOrdinal} {month}
        </div>

        {urgentCount > 0 && (
          <button
            type="button"
            onClick={onShowUrgent}
            className="mt-2.5 inline-flex items-center gap-1.5 rounded-md bg-[#FFFBEB] border border-[#F59E0B]/50 px-2 py-1 text-[12px] font-semibold text-[#B45309] hover:bg-[#FEF3C7] active:scale-[0.97] transition-[background-color,transform] duration-150 cursor-pointer"
          >
            <span className="w-1.5 h-1.5 rounded-full bg-[#D97706]" />
            {urgentCount} urgent active
          </button>
        )}
      </div>
    </div>
  )
}
