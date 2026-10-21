import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, CheckCheck, Eye, Save, TriangleAlert } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import { documentLabel, fields, fieldLabel, type CommitResult, type Decision, type ImportPreview, type ImportRow } from '../types'
import { Badge, ErrorNotice, Loading, Modal, Pagination } from './ui'

function decisionFor(row: ImportRow, choices: Record<string, 'apply' | 'skip'>): 'apply' | 'skip' {
  if (['invalid', 'archived'].includes(row.proposed_action)) return 'skip'
  return choices[row.row_id] ?? 'apply'
}
export function buildDecisions(rows: ImportRow[], choices: Record<string, 'apply' | 'skip'>): Decision[] {
  return rows.filter(row => row.requires_decision || choices[row.row_id]).map(row => {
    const action = decisionFor(row, choices)
    return { row_id: row.row_id, action, ...(action === 'apply' && row.current_version !== null ? { expected_version: row.current_version } : {}) }
  })
}
export default function ReviewModal({ id, onClose, notify }: { id: string; onClose: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const cache = useQueryClient()
  const [choices, setChoices] = useState<Record<string, 'apply' | 'skip'>>({})
  const [offset, setOffset] = useState(0)
  const [detail, setDetail] = useState<ImportRow | null>(null)
  const [confirm, setConfirm] = useState(false)
  const preview = useQuery({ queryKey: ['import-preview', id], refetchOnWindowFocus: false, queryFn: async ({ signal }) => {
    const first = await request<ImportPreview>(`/api/v1/imports/${id}?limit=500`, token, { signal })
    const rows = [...first.rows]
    for (let start = 500; start < first.total_rows; start += 500) {
      const page = await request<ImportPreview>(`/api/v1/imports/${id}?limit=500&offset=${start}`, token, { signal }); rows.push(...page.rows)
    }
    return { ...first, rows }
  } })
  const rows = preview.data?.rows ?? []
  const skipped = rows.filter(row => decisionFor(row, choices) === 'skip').length
  const commit = useMutation({ mutationFn: () => request<CommitResult>(`/api/v1/imports/${id}/commit`, token, { method: 'POST', body: json({ decisions: buildDecisions(rows, choices) }) }), onSuccess: result => { void cache.invalidateQueries(); notify(`Import saved: ${result.inserted} added, ${result.updated} updated, ${result.unchanged} unchanged, ${result.skipped} skipped.`); setConfirm(false) }, onError: () => setConfirm(false) })
  const committed = preview.data?.status === 'committed' || !!commit.data
  const result = commit.data ?? preview.data?.commit_result
  const summary = useMemo(() => Object.entries(preview.data?.counts ?? {}).filter(([, count]) => count > 0), [preview.data?.counts])
  async function refresh() { setChoices({}); commit.reset(); setConfirm(false); await preview.refetch() }
  return <Modal title={committed ? 'Import saved' : 'Review your extracted policies'} description={preview.data ? `${documentLabel(preview.data.document_type)} · ${preview.data.uploaded_file.original_filename} · ${preview.data.total_rows} policies` : 'Loading your statement…'} onClose={() => { if (!commit.isPending) onClose() }} wide>
    {preview.isPending ? <Loading label="Preparing the full import preview…" /> : preview.error ? <div className="modal-body"><ErrorNotice error={preview.error} retry={() => void preview.refetch()} /></div> : <>
      {preview.data?.document_type === 'commission_bill' && <div className="commission-import-note"><strong>Commission bill · {preview.data.source_totals?.source_rows ?? preview.data.total_rows} detail rows → {preview.data.total_rows} policies</strong><p>Latest DueDt per policy. Premium is copied to both premium fields without summing. Unmapped policy fields are preserved.</p></div>}<div className="review-summary">{summary.map(([action, count]) => <div key={action}><strong>{count}</strong><Badge value={action} /></div>)}</div>
      {committed && result ? <div className="commit-success" role="status"><CheckCheck size={24} /><div><strong>Everything is accounted for.</strong><p>{result.inserted} added · {result.updated} updated · {result.unchanged} unchanged · {result.skipped} skipped</p></div></div> : <div className="review-guidance"><TriangleAlert size={18} /><div><strong>Review before saving</strong><p>Apply is selected by default: new policies will be added and changed PDF values will update existing policies. Select Skip for any row you don’t want to import. Identical policies stay unchanged. Archived and invalid rows are skipped.</p></div></div>}
      <div className="table-scroll review-table"><table className="data-table"><thead><tr><th>Row</th><th>Policy number</th><th>Policyholder</th><th>Result</th><th>Review</th>{!committed && <th>Decision</th>}</tr></thead><tbody>{rows.slice(offset, offset + 25).map(row => <tr key={row.row_id}><td>{row.row_number}</td><td className="numeric-text">{row.values.policy_number || 'Missing'}</td><td><strong>{row.values.policy_holder || '—'}</strong></td><td><Badge value={row.proposed_action} />{row.warnings.length > 0 && <span className="warning-count" title={row.warnings.join('\n')}>{row.warnings.length} note(s)</span>}</td><td><button className="text-button" onClick={() => setDetail(row)}><Eye size={15} />{Object.keys(row.changes).length ? `${Object.keys(row.changes).length} changes` : 'View details'}</button></td>{!committed && <td><select aria-label={`Decision for row ${row.row_number}`} value={decisionFor(row, choices)} onChange={e => setChoices(current => ({ ...current, [row.row_id]: e.target.value as 'apply' | 'skip' }))}>{!['invalid', 'archived'].includes(row.proposed_action) && <option value="apply">Apply</option>}<option value="skip">Skip</option></select></td>}</tr>)}</tbody></table></div>
      <Pagination offset={offset} limit={25} total={rows.length} onChange={setOffset} />
      <div className="modal-footer-stack">{commit.error && <><ErrorNotice error={commit.error} /><div className="conflict-recovery"><p>Refresh to check the import’s status before retrying. A lost connection can hide a successful save. If records changed, review the latest values again. Refresh resets eligible rows to Apply and archived or invalid rows to Skip.</p><button className="button" onClick={() => void refresh()}>Refresh preview</button></div></>}<div className="modal-footer"><span className="subtle">{committed ? 'Your policy register is up to date.' : `${rows.length - skipped} rows included · ${skipped} skipped`}</span><div><button className="button" onClick={onClose} disabled={commit.isPending}>{committed ? 'Close' : 'Review later'}</button>{!committed && <button className="button button-primary" disabled={preview.isFetching} onClick={() => setConfirm(true)}><Save size={16} />Confirm import</button>}</div></div></div>
    </>}
    {detail && <Modal title={`Row ${detail.row_number} · ${detail.values.policy_number || 'Missing policy number'}`} description="Review the extracted text and any differences from the saved policy." onClose={() => setDetail(null)} wide><div className="modal-body">{detail.warnings.length > 0 && <div className="warning-box">{detail.warnings.map((value, i) => <p key={i}>{value}</p>)}</div>}{detail.errors.length > 0 && <div className="error-notice" role="alert">{detail.errors.map((value, i) => <p key={i}>{fieldLabel(value.field)}: {value.message}</p>)}</div>}{detail.conflicting_import_ids.length > 0 && <p className="warning-box">Another pending import contains a different version of this policy. Choose deliberately which record to keep.</p>}
      {Object.keys(detail.changes).length > 0 && <table className="data-table diff-table"><thead><tr><th>Field</th><th>Currently saved</th><th>From PDF</th></tr></thead><tbody>{Object.entries(detail.changes).map(([key, change]) => <tr key={key}><td>{fieldLabel(key)}</td><td>{change.current || '(empty)'}</td><td>{change.incoming || '(empty)'}</td></tr>)}</tbody></table>}
      {detail.source_details?.source_rows?.length ? <><h3 className="section-label">Source installments · selected row {detail.source_details.selected_serial}, page {detail.source_details.selected_page}</h3><div className="table-scroll"><table className="data-table source-installments"><thead><tr><th>Source row</th><th>Page</th><th>Policyholder</th><th>Plan / Term</th><th>DueDt</th><th>Risk date</th><th>Premium</th><th>Selection</th></tr></thead><tbody>{detail.source_details.source_rows.map(source => <tr key={source.serial}><td>{source.serial}</td><td>{source.page}</td><td>{source.values.policy_holder}</td><td>{source.values.plan} / {source.values.term}</td><td>{source.values.fup_date}</td><td>{source.values.commencement_date}</td><td>{source.values.base_premium}</td><td>{source.serial === detail.source_details?.selected_serial ? 'Latest due date · selected' : 'Earlier installment'}</td></tr>)}</tbody></table></div></> : null}<h3 className="section-label">All extracted values</h3><dl className="field-grid">{fields.map(([key, label]) => <div key={key} className={key === 'address' ? 'field-full' : ''}><dt>{label}</dt><dd className="detail-value">{detail.values[key] || '—'}</dd></div>)}</dl></div><div className="modal-footer"><span /><button className="button button-primary" onClick={() => setDetail(null)}>Back to review<ArrowRight size={16} /></button></div></Modal>}
    {confirm && <Modal title="Save this import?" description="Rows set to Apply will be saved together. Review your selections before continuing." onClose={() => { if (!commit.isPending) setConfirm(false) }}><div className="modal-body"><p><strong>{rows.length - skipped}</strong> rows included · <strong>{skipped}</strong> skipped.</p><p className="subtle">Identical policy records will stay unchanged.</p>{commit.error && <ErrorNotice error={commit.error} />}</div><div className="modal-footer"><button className="button" disabled={commit.isPending} onClick={() => setConfirm(false)}>Back to review</button><button className="button button-primary" disabled={commit.isPending} onClick={() => commit.mutate()}>{commit.isPending ? 'Saving import…' : 'Save to policy register'}</button></div></Modal>}
  </Modal>
}
