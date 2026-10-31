export function currentBusinessYear(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', year: 'numeric', month: 'numeric' }).formatToParts(now)
  const year = Number(parts.find(part => part.type === 'year')!.value)
  const month = Number(parts.find(part => part.type === 'month')!.value)
  return month >= 4 ? year : year - 1
}

export function financialYearLabel(startYear: number) {
  return `FY ${String(startYear).padStart(4, '0')}–${String(startYear + 1).slice(-2).padStart(2, '0')}`
}

export function yearError(value: string) {
  if (!/^[0-9]{1,4}$/.test(value) || Number(value) < 1 || Number(value) > 9998) return 'Enter a financial year starting year between 1 and 9998.'
  return ''
}
