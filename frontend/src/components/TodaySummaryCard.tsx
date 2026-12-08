import { AlertTriangle, CalendarCheck, CheckCircle2, Flame } from 'lucide-react'
import { useEffect, useState } from 'react'

interface TodaySummaryCardProps {
  timezone: string
  overdueCount: number
  dueTodayCount: number
  urgentCount: number
  onFilterOverdue: () => void
  onFilterToday: () => void
  onFilterUrgent: () => void
}

function greetingFor(hour: number): string {
  if (hour < 5) return 'Up late'
  if (hour < 12) return 'Good morning'
  if (hour < 17) return 'Good afternoon'
  if (hour < 22) return 'Good evening'
  return 'Good night'
}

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
      className={`flex min-h-[58px] flex-col justify-between rounded-2xl px-3 py-2 text-left transition-[background-color,transform] duration-150 active:scale-[0.97] cursor-pointer ${
        isWarning
          ? 'bg-[var(--theme-warning-bg)] text-[var(--theme-warning-ink)] hover:bg-[var(--theme-warning-bg-hover)]'
          : 'ui-btn-tonal text-[var(--theme-ink-strong)]'
      }`}
    >
      <span className="flex items-center justify-between">
        <span className="text-[20px] font-semibold leading-none tabular-nums tracking-tight">{value}</span>
        {icon}
      </span>
      <span className={`text-[12px] font-medium ${isWarning ? '' : 'text-[var(--theme-ink-muted)]'}`}>
        {label}
      </span>
    </button>
  )
}

export function TodaySummaryCard({
  timezone,
  overdueCount,
  dueTodayCount,
  urgentCount,
  onFilterOverdue,
  onFilterToday,
  onFilterUrgent,
}: TodaySummaryCardProps) {
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 30000)
    return () => clearInterval(id)
  }, [])

  const hour = Number(
    new Intl.DateTimeFormat('en-US', { timeZone: timezone, hour: 'numeric', hour12: false }).format(now)
  ) % 24

  const dateLabel = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  }).format(now)

  const attention = overdueCount + dueTodayCount
  const allClear = attention === 0 && urgentCount === 0
  const overduePct = attention > 0 ? (overdueCount / attention) * 100 : 0

  const headline = allClear
    ? 'All clear today'
    : attention === 0
      ? `${urgentCount} urgent ${urgentCount === 1 ? 'item' : 'items'}`
      : `${attention} ${attention === 1 ? 'thing needs' : 'things need'} attention`

  return (
    <div className="flex h-full flex-col justify-between gap-4 rounded-[22px] glass-card p-4 sm:p-[18px]">
      <div>
        <p className="text-[13px] font-medium text-[var(--theme-ink-muted)]">{greetingFor(hour)}</p>
        <div className="mt-1 flex items-center gap-2">
          {allClear && (
            <CheckCircle2 className="h-5 w-5 shrink-0 text-[var(--theme-accent-mid)]" aria-hidden="true" />
          )}
          <h2 className="text-[20px] font-semibold leading-tight tracking-tight text-[var(--theme-ink)]">
            {headline}
          </h2>
        </div>
        <p className="mt-1 text-[12.5px] text-[var(--theme-ink-subtle)] tabular-nums">{dateLabel}</p>

        {attention > 0 && (
          <div
            className="mt-3 flex h-2 w-full gap-1 overflow-hidden rounded-full"
            role="img"
            aria-label={`${overdueCount} overdue, ${dueTodayCount} due today`}
          >
            {overdueCount > 0 && (
              <span
                className="h-full rounded-full bg-[var(--theme-warning-accent)] transition-[width] duration-300"
                style={{ width: `${overduePct}%` }}
              />
            )}
            {dueTodayCount > 0 && (
              <span
                className="h-full flex-1 rounded-full bg-[var(--theme-accent-bright)] transition-[width] duration-300"
              />
            )}
          </div>
        )}
      </div>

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
          icon={<CalendarCheck className="h-4 w-4 shrink-0 text-[var(--theme-accent-mid)]" aria-hidden="true" />}
        />
        <Stat
          tone="neutral"
          value={urgentCount}
          label="Urgent"
          onClick={onFilterUrgent}
          icon={<Flame className="h-4 w-4 shrink-0 text-[var(--theme-warning-accent)]" aria-hidden="true" />}
        />
      </div>
    </div>
  )
}