import { displayFields, type DisplayField } from './types'

export const familyDueColumns: DisplayField[] = ['policy_holder', 'date_of_birth', 'mobile', 'policy_number', 'agent_code', 'commencement_date', 'plan', 'term', 'sum_assured', 'mode', 'fup_date', 'total_premium']
export const familyDueFields = [...familyDueColumns, ...displayFields.map(([key]) => key).filter(key => !familyDueColumns.includes(key))].map(key => displayFields.find(([field]) => field === key)!)
