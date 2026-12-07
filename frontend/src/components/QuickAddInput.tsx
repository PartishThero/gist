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
  const [focused, setFocused] = useState(false)
  const [submitting, setSubmitting] = useState(false)

  const hasText = value.trim().length > 0
  const preview = hasText ? parseQuickTodoInput(value, timezone) : null
  const showEnterHint = focused || hasText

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
      <div className="ui-input-shell flex items-center gap-2.5 min-h-[44px] rounded-xl px-3.5 py-2">
        <Plus className="w-4 h-4 text-[var(--theme-ink-muted)] shrink-0" aria-hidden="true" />
        <input
          type="text"
          aria-label="Add a personal todo"
          value={value}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          onChange={(e) => setValue(e.target.value)}
          disabled={submitting}
          placeholder="Add a personal todo… (e.g. Print jury boards tomorrow 5pm)"
          className="w-full flex-1 min-w-0 bg-transparent text-[14px] sm:text-[13.5px] text-[var(--theme-ink)] placeholder:text-[var(--theme-ink-subtle)]"
        />

        {preview?.due_date && (
          <span className="hidden sm:inline-flex shrink-0 rounded-md bg-[var(--theme-today-bg)] px-2 py-0.5 font-mono text-[12px] tabular-nums text-[var(--theme-today-ink)]">
            {preview.due_date}
            {preview.due_time ? ` ${preview.due_time}` : ''}
          </span>
        )}

        {showEnterHint && (
          <button
            type="submit"
            aria-label="Add personal todo"
            disabled={!hasText || submitting}
            className="shrink-0 inline-flex items-center gap-1 rounded-lg bg-[var(--theme-surface-tint)] hover:bg-[var(--theme-chip-active-bg)] px-2.5 py-1 font-mono text-[11.5px] font-medium text-[var(--theme-ink-body)] hover:text-[var(--theme-ink)] active:scale-[0.98] disabled:opacity-45 disabled:pointer-events-none transition-[background-color,color,opacity,transform] duration-150 cursor-pointer"
          >
            <CornerDownLeft className="w-3 h-3" aria-hidden="true" />
            <span className="hidden sm:inline">Enter</span>
          </button>
        )}
      </div>
    </form>
  )
}
