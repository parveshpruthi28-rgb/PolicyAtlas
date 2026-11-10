import { periodLabel } from './dueDates'

export interface LapsationSelection { monthsAgo: number; includeEarlier: boolean }
export type LapseUnit = 'months' | 'years'

export function lapsePeriodError(value: string, unit: LapseUnit) {
  const maximum = unit === 'years' ? 100 : 1200
  const minimum = unit === 'years' ? 1 : 6
  if (!/^[0-9]{1,4}$/.test(value) || Number(value) < minimum || Number(value) > maximum) return `Enter a whole number between ${minimum} and ${maximum} ${unit}.`
  return ''
}

export function lapseRangeLabel(from: string, to: string, includeEarlier: boolean) {
  return includeEarlier ? `On or before ${periodLabel({ from: to, to }).split(' – ')[0]}` : periodLabel({ from, to })
}
