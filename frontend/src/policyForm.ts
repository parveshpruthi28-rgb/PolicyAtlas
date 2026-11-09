export const policyDateFields = new Set(['date_of_birth', 'commencement_date', 'fup_date', 'maturity_date'])
export const commonPaymentModes = ['M', 'Q', 'H', 'Y', 'MLY', 'QLY', 'HLY', 'YLY', 'SINGLE']
export const paymentModeNames: Record<string, string> = { M: 'Monthly', MLY: 'Monthly', Q: 'Quarterly', QLY: 'Quarterly', H: 'Half-yearly', HLY: 'Half-yearly', Y: 'Yearly', YLY: 'Yearly', SINGLE: 'Single premium' }
export const memberAutofillFields = ['policy_holder', 'date_of_birth', 'mobile', 'address', 'email'] as const

export function calendarDate(value: string) {
  let iso = value.trim()
  const match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(value.trim())
  if (match) iso = `${match[3]}-${match[2].padStart(2, '0')}-${match[1].padStart(2, '0')}`
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return ''
  const [year, month, day] = iso.split('-').map(Number)
  const date = new Date(0)
  date.setUTCFullYear(year, month - 1, day)
  return year >= 1 && date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day ? iso : ''
}

export function policyDate(iso: string) {
  return calendarDate(iso) ? iso.split('-').reverse().join('/') : ''
}
