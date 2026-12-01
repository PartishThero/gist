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
    <div className="rounded-2xl bg-white border border-[#DCE5EE] p-3.5 shadow-[0_4px_16px_-10px_rgba(15,23,42,0.08)] space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="text-[12px] font-mono font-medium text-[#475569]">Today</span>
        <span className="text-[13px] font-semibold text-[#111827]">{dateHeading}</span>
      </div>

      <div className="grid grid-cols-3 gap-1.5">
        <button
          type="button"
          onClick={onFilterOverdue}
          className={`min-h-[44px] rounded-xl border px-2 py-1.5 text-left transition-[background-color,border-color,transform] duration-150 active:scale-[0.97] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827] cursor-pointer ${
            overdueCount > 0
              ? 'bg-[#FFFBEB] border-[#F59E0B]/50 text-[#B45309] hover:bg-[#FEF3C7]'
              : 'bg-[#F8FAFC] border-[#E2E8F0] text-[#475569] hover:bg-[#F1F5F9]'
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
          className="min-h-[44px] rounded-xl border border-[#DCE5EE] bg-[#F8FAFC] px-2 py-1.5 text-left text-[#1E293B] hover:bg-[#EEF2F6] active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827] cursor-pointer"
        >
          <div className="flex items-center gap-1 text-[16px] font-semibold leading-none">
            <CalendarCheck className="w-3.5 h-3.5 shrink-0 text-[#475569]" aria-hidden="true" />
            <span>{dueTodayCount}</span>
          </div>
          <div className="text-[12px] font-medium text-[#475569] mt-1">Due today</div>
        </button>

        <button
          type="button"
          onClick={onFilterUrgent}
          className="min-h-[44px] rounded-xl border border-[#DCE5EE] bg-[#F8FAFC] px-2 py-1.5 text-left text-[#1E293B] hover:bg-[#EEF2F6] active:scale-[0.97] transition-[background-color,transform] duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#111827] cursor-pointer"
        >
          <div className="flex items-center gap-1 text-[16px] font-semibold leading-none">
            <Flame className="w-3.5 h-3.5 shrink-0 text-[#B45309]" aria-hidden="true" />
            <span>{urgentCount}</span>
          </div>
          <div className="text-[12px] font-medium text-[#475569] mt-1">Urgent</div>
        </button>
      </div>
    </div>
  )
}
