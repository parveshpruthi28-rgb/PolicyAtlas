import { fields, type Field } from './types'

export const familyDueColumns: Field[] = ['policy_holder', 'date_of_birth', 'mobile', 'policy_number', 'agent_code', 'commencement_date', 'plan', 'term', 'sum_assured', 'mode', 'fup_date', 'total_premium']
export const familyDueFields = [...familyDueColumns, ...fields.map(([key]) => key).filter(key => !familyDueColumns.includes(key))].map(key => fields.find(([field]) => field === key)!)
