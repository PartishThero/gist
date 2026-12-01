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
      <div className="flex items-center gap-2.5 rounded-xl bg-white/85 border border-[#DCE5EE] shadow-[inset_0_1px_0_rgba(255,255,255,0.9),0_1px_2px_rgba(17,24,39,0.03)] px-3.5 py-2 focus-within:border-[#64748B] focus-within:ring-2 focus-within:ring-[#111827]/20 transition-[border-color,box-shadow] duration-150">
        <Plus className="w-4 h-4 text-[#475569] shrink-0" aria-hidden="true" />
        <input
          type="text"
          aria-label="Add a personal todo"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          disabled={submitting}
          placeholder="Add a personal todo, press ↵ to save"
          className="w-full flex-1 min-w-0 bg-transparent text-[13.5px] text-[#111827] placeholder:text-[#64748B] focus:outline-none"
        />

        {preview?.due_date && (
          <span className="hidden sm:inline-flex shrink-0 rounded-md bg-[#EEF2F6] border border-[#CBD5E1] px-2 py-0.5 font-mono text-[12px] text-[#334155]">
            {preview.due_date}
            {preview.due_time ? ` ${preview.due_time}` : ''}
          </span>
        )}

        <button
          type="submit"
          aria-label="Add personal todo"
          disabled={!value.trim() || submitting}
          className="shrink-0 inline-flex items-center gap-1 rounded-lg bg-[#EEF2F6] border border-[#CBD5E1] px-2 py-1 font-mono text-[12px] font-medium text-[#334155] hover:bg-[#E2E8F0] hover:text-[#111827] disabled:opacity-45 transition-colors cursor-pointer"
        >
          <CornerDownLeft className="w-3 h-3" aria-hidden="true" />
          <span className="hidden sm:inline">ENTER</span>
        </button>
      </div>
    </form>
  )
}
