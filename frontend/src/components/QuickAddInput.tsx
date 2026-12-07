import { CornerDownLeft, Plus } from 'lucide-react'
import { useState } from 'react'
import { parseQuickTodoInput } from '../utils/quickAddParser'

interface QuickAddInputProps {
  timezone: string
  onAddPersonalTodo: (payload: {
    title: string
    due_date: string | null
    due_time: string | null
  }) => Promise<void>
}

export function QuickAddInput({ timezone, onAddPersonalTodo }: QuickAddInputProps) {
  const [value, setValue] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const preview = value.trim() ? parseQuickTodoInput(value, timezone) : null

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!value.trim() || submitting) return
    const parsed = parseQuickTodoInput(value, timezone)
    if (!parsed.title) return

    setSubmitting(true)
    try {
      await onAddPersonalTodo(parsed)
      setValue('')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={handleSubmit} className="relative">
      <div className="flex items-center gap-2.5 rounded-xl bg-white/90 border border-[#CFE3D5] shadow-[inset_0_1px_0_rgba(255,255,255,0.9),0_1px_2px_rgba(6,78,59,0.04)] px-3.5 py-2 focus-within:border-[#047857] focus-within:ring-2 focus-within:ring-[#065F46]/20 transition-[border-color,box-shadow] duration-150">
        <Plus className="w-4 h-4 text-[#466D5B] shrink-0" aria-hidden="true" />
        <input
          type="text"
          aria-label="Add a personal todo"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          disabled={submitting}
          placeholder="Add a personal todo, press ↵ to save"
          className="w-full flex-1 min-w-0 bg-transparent text-[14px] sm:text-[13.5px] text-[#062E22] placeholder:text-[#5A8170] focus:outline-none"
        />

        {preview?.due_date && (
          <span className="hidden sm:inline-flex shrink-0 rounded-md bg-[#EDF7F0] border border-[#A9CCB5] px-2 py-0.5 font-mono text-[12px] text-[#1F4736]">
            {preview.due_date}
            {preview.due_time ? ` ${preview.due_time}` : ''}
          </span>
        )}

        <button
          type="submit"
          aria-label="Add personal todo"
          disabled={!value.trim() || submitting}
          className="shrink-0 inline-flex items-center gap-1 rounded-lg bg-[#EDF7F0] border border-[#A9CCB5] px-2.5 py-1.5 sm:px-2 sm:py-1 font-mono text-[12px] font-medium text-[#1F4736] hover:bg-[#D1FAE5] hover:text-[#062E22] disabled:opacity-45 transition-colors cursor-pointer"
        >
          <CornerDownLeft className="w-3.5 h-3.5 sm:w-3 sm:h-3" aria-hidden="true" />
          <span className="hidden sm:inline">ENTER</span>
        </button>
      </div>
    </form>
  )
}
