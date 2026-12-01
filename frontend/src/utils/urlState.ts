import type { FilterState } from '../components/FilterBar'
import type { SectionKey, UpdateKind } from '../types'

export interface UrlAppState {
  section: SectionKey
  filters: FilterState
}

const VALID_SECTIONS = new Set<SectionKey>(['academic', 'events', 'lost_found', 'all'])
const VALID_KINDS = new Set<UpdateKind | 'all'>(['all', 'deadline', 'event', 'info'])

export function parseUrlState(searchStr: string): UrlAppState {
  const params = new URLSearchParams(searchStr)
  const rawSection = (params.get('section') || 'academic') as SectionKey
  const rawKind = (params.get('kind') || 'all') as UpdateKind | 'all'
  const rawScope = params.get('scope') === 'all' ? 'all' : 'focused'
  const subjects = params.getAll('subject').filter(Boolean)
  const rawGroup = params.get('group')
  const groupId = rawGroup && /^\d+$/.test(rawGroup) ? Number(rawGroup) : null

  return {
    section: VALID_SECTIONS.has(rawSection) ? rawSection : 'academic',
    filters: {
      q: params.get('q') || '',
      kind: VALID_KINDS.has(rawKind) ? rawKind : 'all',
      subjects,
      urgentOnly: params.get('urgent') === '1',
      hasAttachment: params.get('att') === '1',
      sender: params.get('sender') || '',
      selectedDate: params.get('date') || null,
      groupId,
      scope: rawScope,
    },
  }
}

export function serializeUrlState(state: UrlAppState): string {
  const params = new URLSearchParams()
  if (state.section !== 'academic') params.set('section', state.section)
  if (state.filters.kind !== 'all') params.set('kind', state.filters.kind)
  for (const s of state.filters.subjects) params.append('subject', s)
  if (state.filters.urgentOnly) params.set('urgent', '1')
  if (state.filters.hasAttachment) params.set('att', '1')
  if (state.filters.sender) params.set('sender', state.filters.sender)
  if (state.filters.selectedDate) params.set('date', state.filters.selectedDate)
  if (state.filters.groupId !== null && state.filters.groupId !== undefined) {
    params.set('group', String(state.filters.groupId))
  }
  if (state.filters.q.trim()) params.set('q', state.filters.q.trim())
  if (state.filters.scope === 'all') params.set('scope', 'all')

  const qs = params.toString()
  return qs ? `?${qs}` : ''
}
