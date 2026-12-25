export function rupees(value: string) {
  const negative = value.startsWith('-')
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.')
  return `${negative ? '−' : ''}₹${BigInt(whole || '0').toLocaleString('en-IN')}.${fraction.padEnd(2, '0')}`
}
