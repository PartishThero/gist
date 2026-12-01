export interface ParsedQuickTodo {
  title: string
  due_date: string | null
  due_time: string | null
}

const WEEKDAY_MAP: Record<string, number> = {
  sun: 0,
  sunday: 0,
  mon: 1,
  monday: 1,
  tue: 2,
  tues: 2,
  tuesday: 2,
  wed: 3,
  wednesday: 3,
  thu: 4,
  thur: 4,
  thurs: 4,
  thursday: 4,
  fri: 5,
  friday: 5,
  sat: 6,
  saturday: 6,
}

function addDaysIso(baseIso: string, days: number): string {
  const d = new Date(`${baseIso}T12:00:00Z`)
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

/**
 * Parse simple local date/time phrases ("tomorrow 5pm", "fri", "today 14:30") without any API call.
 */
export function parseQuickTodoInput(
  rawInput: string,
  timezone = 'Asia/Kolkata',
  now = new Date()
): ParsedQuickTodo {
  let working = rawInput.trim()
  if (!working) return { title: '', due_date: null, due_time: null }

  const todayIso = new Intl.DateTimeFormat('en-CA', {
    timeZone: timezone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(now)
  const todayDow = new Date(`${todayIso}T12:00:00Z`).getUTCDay()

  let dueDate: string | null = null
  let dueTime: string | null = null

  // Extract time like "5pm", "5:30 pm", "14:30"
  const timeMatch = working.match(/\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\b([01]?\d|2[0-3]):([0-5]\d)\b/i)
  if (timeMatch) {
    if (timeMatch[3]) {
      let hh = Number(timeMatch[1])
      const mm = Number(timeMatch[2] || '0')
      const meridiem = timeMatch[3].toLowerCase()
      if (meridiem === 'pm' && hh < 12) hh += 12
      if (meridiem === 'am' && hh === 12) hh = 0
      if (hh >= 0 && hh <= 23 && mm >= 0 && mm <= 59) {
        dueTime = `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
      }
    } else if (timeMatch[4] !== undefined && timeMatch[5] !== undefined) {
      dueTime = `${String(Number(timeMatch[4])).padStart(2, '0')}:${timeMatch[5]}`
    }
    working = working.replace(timeMatch[0], ' ').replace(/\s+/g, ' ').trim()
  }

  // Extract relative day words
  const todayMatch = working.match(/\b(today|aaj|tonight)\b/i)
  const tmrwMatch = working.match(/\b(tomorrow|tmrw|tom|kal)\b/i)
  const dayAfterMatch = working.match(/\b(parso)\b/i)
  const weekdayMatch = working.match(
    /\b(?:next\s+)?(sunday|sun|monday|mon|tuesday|tues|tue|wednesday|wed|thursday|thurs|thur|thu|friday|fri|saturday|sat)\b/i
  )

  if (todayMatch) {
    dueDate = todayIso
    working = working.replace(todayMatch[0], ' ').replace(/\s+/g, ' ').trim()
  } else if (tmrwMatch) {
    dueDate = addDaysIso(todayIso, 1)
    working = working.replace(tmrwMatch[0], ' ').replace(/\s+/g, ' ').trim()
  } else if (dayAfterMatch) {
    dueDate = addDaysIso(todayIso, 2)
    working = working.replace(dayAfterMatch[0], ' ').replace(/\s+/g, ' ').trim()
  } else if (weekdayMatch) {
    const targetDow = WEEKDAY_MAP[weekdayMatch[1].toLowerCase()]
    if (targetDow !== undefined) {
      let diff = (targetDow - todayDow + 7) % 7
      if (diff === 0) diff = 7
      dueDate = addDaysIso(todayIso, diff)
      working = working.replace(weekdayMatch[0], ' ').replace(/\s+/g, ' ').trim()
    }
  } else if (dueTime) {
    // If user typed just a time ("call prof 4pm"), assume today
    dueDate = todayIso
  }

  const cleanedTitle = working.replace(/\b(at|on|by)\s*$/i, '').trim() || rawInput.trim()
  return { title: cleanedTitle, due_date: dueDate, due_time: dueTime }
}
