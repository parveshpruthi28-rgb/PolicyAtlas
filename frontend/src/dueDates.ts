export interface DueRange { from: string; to: string }

function utcDate(year: number, month: number, day: number) {
  const value = new Date(0)
  value.setUTCFullYear(year, month, day)
  return value
}

function dateKey(value: Date) {
  return `${String(value.getUTCFullYear()).padStart(4, '0')}-${String(value.getUTCMonth() + 1).padStart(2, '0')}-${String(value.getUTCDate()).padStart(2, '0')}`
}

function parseDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null
  const [year, month, day] = value.split('-').map(Number)
  if (!year) return null
  const parsed = utcDate(year, month - 1, day)
  return dateKey(parsed) === value ? parsed : null
}

export function monthRange(offset = 0, now = new Date()): DueRange {
  const parts = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit' }).formatToParts(now)
  const year = Number(parts.find(part => part.type === 'year')!.value)
  const month = Number(parts.find(part => part.type === 'month')!.value) - 1 + offset
  return { from: dateKey(utcDate(year, month, 1)), to: dateKey(utcDate(year, month + 1, 0)) }
}

export function maximumEndDate(from: string) {
  const start = parseDate(from)
  if (!start) return ''
  const first = utcDate(start.getUTCFullYear(), start.getUTCMonth() + 3, 1)
  if (first.getUTCFullYear() > 9999) return '9999-12-31'
  const lastDay = utcDate(first.getUTCFullYear(), first.getUTCMonth() + 1, 0).getUTCDate()
  const end = utcDate(first.getUTCFullYear(), first.getUTCMonth(), Math.min(start.getUTCDate(), lastDay))
  end.setUTCDate(end.getUTCDate() - 1)
  return dateKey(end)
}

export function rangeError(range: DueRange) {
  if (!parseDate(range.from) || !parseDate(range.to)) return 'Choose a valid start date and end date.'
  if (range.to < range.from) return 'End date must be on or after start date.'
  if (range.to > maximumEndDate(range.from)) return 'Date range cannot exceed three calendar months.'
  return ''
}

export function periodLabel(range: DueRange) {
  const formatter = new Intl.DateTimeFormat('en-IN', { timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric' })
  return `${formatter.format(parseDate(range.from)!)} – ${formatter.format(parseDate(range.to)!)}`
}
