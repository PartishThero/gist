import { AlertTriangle, CalendarCheck, Flame } from 'lucide-react'

interface TodaySummaryCardProps {
  timezone: string
  overdueCount: number
  dueTodayCount: number
  urgentCount: number
  onFilterOverdue: () => void
  onFilterToday: () => void
  onFilterUrgent: () => void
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
  const now = new Date()
  const dateHeading = new Intl.DateTimeFormat('en-US', {
    timeZone: timezone,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  }).format(now)

  return (
    <div className="rounded-[20px] glass-card p-3.5 space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="text-[12px] font-mono font-medium text-[var(--theme-ink-muted)]">Today</span>
        <span className="text-[13px] font-semibold text-[var(--theme-ink)]">{dateHeading}</span>
      </div>

      <div className="grid grid-cols-3 gap-1.5">
        <button
          type="button"
          onClick={onFilterOverdue}
          className={`min-h-[44px] rounded-xl border px-2 py-1.5 text-left transition-[background-color,border-color,transform] duration-150 active:scale-[0.97] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--theme-accent)] cursor-pointer ${
            overdueCount > 0
              ? 'bg-[#FFFBEB] border-[#F59E0B]/50 text-[#B45309] hover:bg-[#FEF3C7]'
              : 'bg-[var(--theme-surface-soft)] border-[var(--theme-border)] text-[var(--theme-ink-muted)] hover:bg-[var(--theme-surface-tint)]'
          }`}
        >
          <div className="flex items-center gap-1 text-[16px] font-semibold leading-none">
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>{overdueCount}</span>
          </div>
          <div className="text-[12px] font-medium mt-1">Overdue</div>
        </button>

        <button
          type="button"
          onClick={onFilterToday}
          className="min-h-[44px] rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-2 py-1.5 text-left text-[var(--theme-ink-strong)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--theme-accent)] cursor-pointer"
        >
          <div className="flex items-center gap-1 text-[16px] font-semibold leading-none">
            <CalendarCheck className="w-3.5 h-3.5 shrink-0 text-[var(--theme-accent-mid)]" aria-hidden="true" />
            <span>{dueTodayCount}</span>
          </div>
          <div className="text-[12px] font-medium text-[var(--theme-ink-muted)] mt-1">Due today</div>
        </button>

        <button
          type="button"
          onClick={onFilterUrgent}
          className="min-h-[44px] rounded-xl border border-[var(--theme-border)] bg-[var(--theme-surface-soft)] px-2 py-1.5 text-left text-[var(--theme-ink-strong)] hover:bg-[var(--theme-surface-tint)] active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--theme-accent)] cursor-pointer"
        >
          <div className="flex items-center gap-1 text-[16px] font-semibold leading-none">
            <Flame className="w-3.5 h-3.5 shrink-0 text-[#B45309]" aria-hidden="true" />
            <span>{urgentCount}</span>
          </div>
          <div className="text-[12px] font-medium text-[var(--theme-ink-muted)] mt-1">Urgent</div>
        </button>
      </div>
    </div>
  )
}
