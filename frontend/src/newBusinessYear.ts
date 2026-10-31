export function currentBusinessYear(now = new Date()) {
  return Number(new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', year: 'numeric' }).format(now))
}

export function yearError(value: string) {
  if (!/^[0-9]{1,4}$/.test(value) || Number(value) < 1 || Number(value) > 9999) return 'Enter a whole year between 1 and 9999.'
  return ''
}
