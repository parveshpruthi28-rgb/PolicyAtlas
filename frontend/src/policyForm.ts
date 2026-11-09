export const policyDateFields = new Set(['date_of_birth', 'commencement_date', 'fup_date', 'maturity_date'])
export const commonPaymentModes = ['M', 'Q', 'H', 'Y', 'MLY', 'QLY', 'HLY', 'YLY', 'SINGLE']
export const paymentModeNames: Record<string, string> = { M: 'Monthly', MLY: 'Monthly', Q: 'Quarterly', QLY: 'Quarterly', H: 'Half-yearly', HLY: 'Half-yearly', Y: 'Yearly', YLY: 'Yearly', SINGLE: 'Single premium' }
export const memberContactFields = ['policy_holder', 'mobile', 'address', 'email'] as const

export function calendarDate(value: string) {
  let iso = value
  if (/^\d{2}\/\d{2}\/\d{4}$/.test(value)) iso = value.split('/').reverse().join('-')
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return ''
  const [year, month, day] = iso.split('-').map(Number)
  const date = new Date(0)
  date.setUTCFullYear(year, month - 1, day)
  return year >= 1 && date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day ? iso : ''
}

export function policyDate(iso: string) {
  return calendarDate(iso) ? iso.split('-').reverse().join('/') : ''
}
