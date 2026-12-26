export const fields = [
  ['policy_number', 'Policy number'], ['policy_holder', 'Policyholder'],
  ['f_code', 'Imported F Code'], ['date_of_birth', 'Date of birth'],
  ['commencement_date', 'Commencement date'], ['fup_date', 'FUP date'],
  ['plan', 'Plan'], ['term', 'Term'], ['ppt', 'Premium paying term'],
  ['sum_assured', 'Sum assured'], ['base_premium', 'Base premium'],
  ['total_premium', 'Total premium'], ['mode', 'Payment mode'],
  ['nominee', 'Nominee'], ['neft', 'NEFT'], ['maturity_date', 'Maturity date'],
  ['agent_code', 'Agent code'], ['address', 'Address'], ['email', 'Email'],
  ['mobile', 'Mobile'], ['source_page', 'Source page'],
] as const
export type Field = typeof fields[number][0]
export type Values = Record<Field, string>
export type DocumentType = 'nb_statement' | 'commission_bill' | 'policy_list' | 'fpr' | 'xlsx'
export const documentLabel = (value?: DocumentType) => value === 'xlsx' ? 'Excel policy list' : value === 'fpr' ? 'First Premium Receipt' : value === 'policy_list' ? 'Policy list · addresses' : value === 'commission_bill' ? 'Commission bill' : 'NB statement'
export const emptyValues = (): Values => Object.fromEntries(fields.map(([key]) => [key, ''])) as Values
export type DisplayField = Field | 'fc_code'
export const displayFields = [['fc_code', 'FC Code'] as const, ...fields]
export const policyFieldValue = (policy: Policy, key: DisplayField) => key === 'fc_code' ? policy.fc_code ?? '' : policy.values[key]
export const fieldLabel = (key: string) => key === 'fc_code' ? 'FC Code' : fields.find(([field]) => field === key)?.[1] ?? key
export interface Policy {
  fc_code?: string
  late_fee_today?: { amount: string; as_of_date: string; valid_until_date: string | null } | null
  status?: PolicyStatus
  status_label?: string
  status_reason?: string
  status_as_of?: string
  family_head?: FamilyHead | null
  family_role?: 'head' | 'member' | null
  values: Values
  metadata: { version: number; created_at: string; updated_at: string; deleted_at: string | null; last_import_id: string | null; created_from_commission_bill?: 'yes' | 'no'; updated_from_commission_bill?: 'yes' | 'no'; manual_status?: ManualStatus }
}
export type ManualStatus = 'surrender' | 'death_claim' | null
export const policyStatusLabels = { active: 'Active', fully_paid_up: 'Fully paid up', maturity: 'Maturity', lapsed: 'Lapsed', surrender: 'Surrender', death_claim: 'Death claim' } as const
export type PolicyStatus = keyof typeof policyStatusLabels
const lateFeeExcludedStatuses: ReadonlySet<PolicyStatus> = new Set(['maturity', 'surrender', 'death_claim'])
export const lateFeeExclusionReason = (status?: PolicyStatus | null) => status && lateFeeExcludedStatuses.has(status)
  ? `Late fees are not calculated for policies with ${policyStatusLabels[status]} status.`
  : null
export interface FamilyHead { policy_number: string; name: string; revision: string | null; address?: string; mobile?: string; automatic?: boolean }
export interface FamilyMember {
  policy_number: string; policy_holder: string; date_of_birth: string
  mobile: string; address: string; email: string; policy_count: number
}
export const familyRoleLabel = (policy: Policy) => policy.family_role === 'head' ? 'Head' : policy.family_role === 'member' ? 'Member' : policy.fc_code?.trim() ? 'Not chosen' : 'No FC Code'
export interface PolicyDepositPreview {
  policy: Policy; review_id: string; current_fup_date: string; next_fup_date: string | null
  installments: number
  months: number | null; interval_label: string | null; can_mark_paid: boolean; reason: string | null
}
export interface PolicyDepositRequest {
  review_id: string; expected_version: number; expected_fup_date: string
  expected_mode: string; expected_next_fup_date: string
  installments: number
}
export interface PolicyDepositResult {
  change_id: string; policy_number: string; previous_fup_date: string; fup_date: string
  payment_mode: string; version: number
}
export interface Page<T> { total: number; items: T[]; offset?: number; limit?: number }
export interface TransferSelection { policy_number: string; expected_version: number; expected_fc_code: string }
export interface FCCodeTransferResult { destination_fc_code: string; updated: number; unchanged: number; policies: { policy_number: string; from_fc_code: string; to_fc_code: string; version: number }[] }
export interface FamilyPolicy extends Policy { matches_search: boolean; matched_fields: DisplayField[] }
export interface Family {
  family_head?: FamilyHead | null
  id: string; fc_code: string | null; policy_count: number; matching_policy_count: number
  total_premium: string; premium_unavailable_count: number
  policies: FamilyPolicy[]
}
export interface DueFamily {
  family_head?: FamilyHead | null
  id: string; fc_code: string | null; name: string; policy_count: number
  policies: Policy[]; phones: string[]; addresses: string[]
  total_premium: string; premium_unavailable_count: number
}
export interface UploadedFile {
  id: string; original_filename: string; uploaded_at: string; byte_size: number
  status: string; error_message: string | null; duplicate_of_id: string | null
  import_id: string | null; has_original: boolean; uploaded_by: string
  import_status?: string | null
  document_type?: DocumentType
}
export interface ImportRow {
  row_id: string; row_number: number; values: Values; warnings: string[]
  errors: { field: string; message: string }[]
  proposed_action: 'new' | 'update' | 'unchanged' | 'archived' | 'conflict' | 'invalid' | 'skipped'
  current_version: number | null; changes: Record<string, { current: string; incoming: string }>
  requires_decision: boolean; conflicting_import_ids: string[]
  current_address?: string | null
  preserved_commission_fields?: Partial<Record<Field, { current: string; incoming: string }>>
  source_details?: {
    xlsx?: { sheet: string; row: number; source_values: Partial<Values> }
    fpr?: { next_premium_due: string; mode_of_premium: string }
    address_sources?: { serial: number; page: number; policy_number: string; address: string }[]
    selected_serial: number; selected_page: number; selected_adjustment_date?: string
    conflicting_fields: string[]
    source_rows: { serial: number; page: number; adjustment_date?: string; values: Partial<Values> }[]
    fup_calculation?: { source_due_date: string; adjustment_date: string | null; payment_mode: string; effective_fup_date: string; reason: string }
  }
}
export interface ImportPreview {
  id: string; status: string; uploaded_file: UploadedFile; total_rows: number
  counts: Record<string, number>; rows: ImportRow[]; commit_result: CommitResult | null
  document_type?: DocumentType; source_totals?: { source_rows?: number }
  discard_result?: DiscardResult | null
}
export interface Decision { row_id: string; action: 'apply' | 'skip'; expected_version?: number }
export interface CommitResult { inserted: number; updated: number; unchanged: number; skipped: number }
export interface ImportSaveJob {
  id: string; import_id: string; status: 'queued' | 'running' | 'succeeded' | 'failed'
  phase: string; percent: number; processed_rows: number; total_rows: number
  elapsed_seconds: number; eta_seconds: number | null
  result: CommitResult | null; error: { status: number; detail: string | { message: string } } | null
}
export interface DiscardResult { id: string; status: 'discarded'; skipped: number; discarded_at: string }
export interface Change { id: string; action: string; changed_at: string; changed_by: string; before: (Values & { family_head_policy_number?: string | null; manual_status?: ManualStatus; fc_code?: string }) | null; after: (Values & { family_head_policy_number?: string | null; manual_status?: ManualStatus; fc_code?: string }) | null; source_filename?: string | null; source_document_type?: DocumentType | null }

export type WorkspaceOverview = { records: number; all: number; active: number; due: number; files: number }

export interface LateFeeResult {
  premium: string; mode: 'M' | 'Q' | 'H' | 'Y'; annual_rate: string
  fup_date: string; calculation_date: string; grace_end: string; installment_count: number
  premium_total: string; late_fee: string; unrounded_total: string; total_payable: string
  rounding_adjustment: string; valid_until_date: string | null; model: string
  installments: { installment: number; due_date: string; included_from: string; interest_starts: string; interest_months: number; premium: string; late_fee: string; amount: string }[]
}
