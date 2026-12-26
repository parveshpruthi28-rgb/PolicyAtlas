import { Fragment, useEffect, useMemo, useState, type ComponentProps, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { flexRender, getCoreRowModel, useReactTable, type ColumnDef, type VisibilityState } from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronRight, Columns3, Download, FileSearch, FolderUp, ListPlus, Search, SlidersHorizontal, X } from 'lucide-react'
import { useAuth } from '../auth'
import { request } from '../lib'
import { rupees } from '../money'
import { familyRoleLabel, displayFields, fields, lateFeeExclusionReason, type DueFamily, type Field, type Page, type Policy } from '../types'
import { Empty, ErrorNotice, Loading, Pagination, UpdatingResults } from './ui'
import PolicyStatus from './PolicyStatus'
import PolicyModal from './PolicyModal'
import CommissionFlags from './CommissionFlags'
import { agencyParams } from '../agency'
import type { DueRange } from '../dueDates'
import { lapseRangeLabel, type LapsationSelection } from '../lapsationPeriod'
import { familyDueColumns, familyDueFields, policyDueColumns, policyDueFields } from '../dueViews'
import DueFamilyTable from './DueFamilyTable'
import CreateRenewalListModal from './CreateRenewalListModal'

const initialColumns = new Set(['policy_number', 'policy_holder', 'plan', 'fup_date', 'total_premium', 'mode', 'mobile'])
const registerOrder = ['policy_number', 'policy_holder', 'date_of_birth', 'commencement_date', 'term_ppt', 'fup_date', 'sum_assured', 'mode', 'total_premium'] as const
const registerColumns = new Set<string>([...registerOrder, 'address', 'mobile'])
const registerFields: (readonly [Field | 'term_ppt', string])[] = [
  ...registerOrder.map((key): [Field | 'term_ppt', string] => [key, key === 'term_ppt' ? 'PT/PPT' : key === 'total_premium' ? 'Premium' : fields.find(([field]) => field === key)![1]]),
  ...fields.filter(([key]) => !registerColumns.has(key) && key !== 'term' && key !== 'ppt'),
  ['address', 'Address'], ['mobile', 'Mobile'],
]
const lateFeeField = ['late_fee_today', 'Late fees (today)'] as const
const displayDate = (value: string) => value.split('-').reverse().join('/')
type Sort = 'policy_number' | 'policy_holder' | 'fup_date' | 'commencement_date'
function PolicyList({ agency, canWrite, creating, onCreatingChange, onUpload, notify, dueRange, businessYear, lapsation, periodControls, unavailableFup, initialMode, initialArchived, onReviewFup }: {
  agency: string
  canWrite?: boolean
  unavailableFup?: boolean; initialMode?: string; initialArchived?: boolean
  onReviewFup?: (mode: string, archived: boolean) => void
  creating: boolean; onCreatingChange: (value: boolean) => void; onUpload: () => void; notify: (value: string) => void
  dueRange?: DueRange; businessYear?: number; lapsation?: LapsationSelection; periodControls?: ReactNode
}) {
  const { token } = useAuth()
  const business = businessYear !== undefined
  const dateView = !!dueRange || business || !!lapsation
  const dateField = business ? 'commencement_date' : dueRange || lapsation ? 'fup_date' : undefined
  const [dueView, setDueView] = useState<'policy' | 'family'>('policy')
  const familyView = !!dueRange && dueView === 'family'
  const [familyVisibility, setFamilyVisibility] = useState<VisibilityState>(() => Object.fromEntries(displayFields.map(([key]) => [key, familyDueColumns.includes(key)])))
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState(initialMode ?? '')
  const [date, setDate] = useState('')
  const [commissionSource, setCommissionSource] = useState('')
  const [archived, setArchived] = useState(initialArchived ?? false)
  const [offset, setOffset] = useState(0)
  const [limit, setLimit] = useState(25)
  const [sort, setSort] = useState<Sort>(dateField || 'policy_number')
  const [descending, setDescending] = useState(false)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [columnsOpen, setColumnsOpen] = useState(false)
  const [selected, setSelected] = useState<Policy | null>(null)
  const [downloading, setDownloading] = useState(false)
  const [downloadError, setDownloadError] = useState<unknown>(null)
  const [createRenewalList, setCreateRenewalList] = useState(false)
  const [visibility, setVisibility] = useState<VisibilityState>(() => ({ ...Object.fromEntries(fields.map(([key]) => [key,
    !dateView ? registerColumns.has(key) : business ? key === 'commencement_date' || initialColumns.has(key) && key !== 'fup_date' : dueRange ? policyDueColumns.includes(key) : initialColumns.has(key),
  ])), term_ppt: !dateView, family_role: false, late_fee_today: false }))
  useEffect(() => { const timer = setTimeout(() => { setQuery(search); setOffset(0) }, 300); return () => clearTimeout(timer) }, [search])
  useEffect(() => { setOffset(0); setSelected(null) }, [agency, dueRange?.from, dueRange?.to, businessYear, lapsation?.monthsAgo, lapsation?.includeEarlier, dueView])
  const params = new URLSearchParams({ search: query, offset: String(offset), limit: String(limit), sort_by: sort, descending: String(descending), include_archived: String(archived) })
  agencyParams(agency).forEach((value, key) => params.set(key, value))
  if (unavailableFup) params.set('unavailable_fup', 'true')
  if (mode) params.set('mode', mode)
  if (date) params.set('fup_date', date)
  if (commissionSource) params.set('commission_source', commissionSource)
  if (dueRange) { params.set('date_from', dueRange.from); params.set('date_to', dueRange.to) }
  if (business) params.set('year', String(businessYear))
  if (lapsation) { params.set('months_ago', String(lapsation.monthsAgo)); params.set('include_earlier', String(lapsation.includeEarlier)) }
  if (!dateView && visibility.late_fee_today) params.set('include_late_fees', 'true')
  const source = lapsation ? 'policy-lapsation' : business ? 'new-business' : dueRange ? 'due-list' : 'policies'
  const policies = useQuery({ queryKey: [source, agency, params.toString()], enabled: !familyView, queryFn: ({ signal }) => request<Page<Policy> & { unavailable_fup_count?: number; unavailable_commencement_count?: number; target_month_from?: string; target_month_to?: string; include_earlier?: boolean }>(`/api/v1/${source}?${params}`, token, { signal }), placeholderData: (previous, previousQuery) => previousQuery?.queryKey[0] === source && previousQuery?.queryKey[1] === agency ? previous : undefined })
  const modeParams = agencyParams(agency)
  modeParams.set('include_archived', String(archived))
  const hasPaymentModes = !!lapsation || !!dueRange
  const paymentModeSource = lapsation ? 'policy-lapsation' : 'due-list'
  const paymentModes = useQuery({ queryKey: [paymentModeSource + '-payment-modes', agency, archived], enabled: hasPaymentModes, queryFn: ({ signal }) => request<{ items: string[] }>(`/api/v1/${paymentModeSource}/payment-modes?${modeParams}`, token, { signal }) })
  const families = useQuery({ queryKey: ['due-families', agency, params.toString()], enabled: familyView, queryFn: ({ signal }) => request<Page<DueFamily> & { policy_total: number; unavailable_fup_count: number }>(`/api/v1/due-list/families?${params}`, token, { signal }), placeholderData: (previous, previousQuery) => previousQuery?.queryKey[1] === agency ? previous : undefined })
  const active = familyView ? families : policies
  const activeVisibility = familyView ? familyVisibility : visibility
  const activeFields = familyView ? familyDueFields : dueRange ? policyDueFields : dateView ? displayFields : [['fc_code', 'FC Code'] as const, ...registerFields, lateFeeField]
  // Reset an out-of-range page when the last record on it is archived.
  useEffect(() => { if (active.data && !active.isPlaceholderData && offset > 0 && offset >= active.data.total) setOffset(Math.max(0, Math.ceil(active.data.total / limit - 1) * limit)) }, [active.data, active.isPlaceholderData, offset, limit])
  function changeSort(key: Sort) { setDescending(sort === key ? !descending : false); setSort(key); setOffset(0) }
  const columns = useMemo<ColumnDef<Policy>[]>(() => [
    { id: 'fc_code', header: 'FC Code', accessorFn: (row: Policy) => row.fc_code || '—' },
    ...(dueRange ? policyDueFields.filter(([key]) => !['fc_code', 'address', 'mobile'].includes(key)) : dateView ? fields : registerFields.filter(([key]) => key !== 'address' && key !== 'mobile')).map(([key, label]): ColumnDef<Policy> => ({
      id: key, accessorFn: row => key === 'fc_code' ? row.fc_code : key === 'term_ppt' ? `${row.values.term || '—'} / ${row.values.ppt || '—'}` : row.values[key],
      header: () => key === 'policy_number' || key === 'policy_holder' || key === dateField ? <button className="sort-button" onClick={() => changeSort(key as Sort)}>{label}{sort === key ? descending ? <ArrowDown size={13} /> : <ArrowUp size={13} /> : <ArrowUpDown size={13} />}</button> : label,
      cell: ({ row, getValue }) => key === 'policy_holder' ? <button className="holder-cell" onClick={() => setSelected(row.original)}><span className="holder-avatar">{(row.original.values.policy_holder || '?').split(/\s+/).map(s => s[0]).slice(0, 2).join('')}</span><span><strong>{String(getValue() || 'Unnamed policyholder')}</strong><small>{row.original.values.email || `Policy ${row.original.values.policy_number}`}</small><CommissionFlags metadata={row.original.metadata} /></span></button>
        : key === 'policy_number' ? <button className="policy-number" onClick={() => setSelected(row.original)}>{String(getValue())}</button>
        : <span className={key.includes('premium') || key === 'sum_assured' ? 'numeric-text' : ''}>{String(getValue() || '—')}</span>,
    })),
    ...(!dateView ? [{ id: 'family_role', header: 'Family role', cell: ({ row }: { row: { original: Policy } }) => <span className={row.original.family_role === 'head' ? 'family-head-label' : ''}>{familyRoleLabel(row.original)}</span> }] : []),
    ...(!dateView ? [{ id: 'late_fee_today', header: 'Late fees', accessorFn: (row: Policy) => row.late_fee_today?.amount ?? '', cell: ({ row }: { row: { original: Policy } }) => {
      const estimate = row.original.late_fee_today
      const validUntil = estimate?.valid_until_date ? displayDate(estimate.valid_until_date) : 'no further fee increase at 0%'
      const excluded = lateFeeExclusionReason(row.original.status)
      return <span className="numeric-text" title={excluded ?? (estimate ? `As of ${displayDate(estimate.as_of_date)} at 9.5% p.a. · valid through ${validUntil}` : 'Unavailable: check premium, recurring payment mode and FUP date.')}>{estimate ? rupees(estimate.amount) : excluded ? 'Not applicable' : '—'}</span>
    } }] : []),
    ...(!dueRange ? [{ id: 'status', header: 'Status', cell: ({ row }: { row: { original: Policy } }) => <PolicyStatus policy={row.original} /> }] : []),
    { id: 'actions', header: '', cell: ({ row }) => <button className="icon-button" aria-label={`View policy ${row.original.values.policy_number}`} onClick={() => setSelected(row.original)}><ChevronRight size={18} /></button> },
  ], [sort, descending, dateField, dateView, dueRange])
  const table = useReactTable({ data: policies.data?.items ?? [], columns, getCoreRowModel: getCoreRowModel(), state: { columnVisibility: visibility }, onColumnVisibilityChange: setVisibility, manualPagination: true })
  const filtered = !!(query || mode || date || commissionSource)
  function clearFilters() { setSearch(''); setQuery(''); setMode(''); setDate(''); setCommissionSource(''); setOffset(0) }
  async function downloadPdf() {
    if (!dueRange || downloading) return
    setDownloading(true); setDownloadError(null)
    try {
      const exportParams = new URLSearchParams(params)
      exportParams.delete('offset'); exportParams.delete('limit')
      const selectedColumns = activeFields.filter(([key]) => activeVisibility[key] !== false).map(([key]) => key as string)
      exportParams.set('view', dueView)
      exportParams.set('columns', selectedColumns.join(','))
      const blob = await request<Blob>(`/api/v1/due-list/download?${exportParams}`, token)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url; link.download = `PolicyAtlas-Due-List-${dueRange.from}-to-${dueRange.to}.pdf`
      document.body.appendChild(link)
      try { link.click() } finally {
        link.remove()
        const revoke = URL.revokeObjectURL.bind(URL)
        setTimeout(() => revoke(url), 1000)
      }
      notify('PDF report downloaded for all matching policies.')
    } catch (error) { setDownloadError(error) } finally { setDownloading(false) }
  }
  return <section className={`panel policy-panel ${dueRange || lapsation ? 'due-list-panel' : ''}`}>
    <div className="panel-heading"><div><h2>{lapsation ? 'Policy lapsation' : business ? 'New business' : familyView ? 'Due list by family' : dueRange ? 'Due list' : 'Policy register'} <span className="count-pill">{active.data?.total ?? '—'}</span></h2>{(lapsation || business || familyView || dueRange) && <p>{lapsation ? 'Only policies with Lapsed status whose FUP dates fall in the selected historical period.' : business ? 'Policies with commencement dates in your selected financial year.' : familyView ? `${families.data?.policy_total ?? '—'} matching Active or Lapsed policies, grouped by FC Code.` : dueRange ? 'Active and Lapsed policies with FUP dates in your selected period.' : ''}</p>}</div><label className="archive-toggle"><input type="checkbox" checked={archived} onChange={e => { setArchived(e.target.checked); setOffset(0) }} />Include archived</label></div>
    {unavailableFup && <p className="due-unavailable">Showing policies with blank or unrecognized FUP dates. Select a policy to review and correct its date.</p>}
    {periodControls && <div className={`policy-period-banner ${lapsation ? 'lapsation-banner' : ''}`} aria-label="Period and view filters">{periodControls}<div className="policy-period-filters">
    {hasPaymentModes && <div className="lapsation-filters"><label className="field">Payment mode<select aria-label="Payment mode filter" value={mode} disabled={paymentModes.isPending} onChange={event => { setMode(event.target.value); setOffset(0) }}><option value="">All payment modes</option>{paymentModes.data?.items.map(value => <option key={value} value={value}>{value}</option>)}{mode && !paymentModes.data?.items.includes(mode) && <option value={mode}>{mode} (no records)</option>}</select></label>{lapsation && <p className="due-period-summary" aria-live="polite">FUP dates: <strong>{policies.data?.target_month_from && policies.data.target_month_to ? lapseRangeLabel(policies.data.target_month_from, policies.data.target_month_to, !!policies.data.include_earlier) : 'Loading…'}</strong></p>}</div>}

    {dueRange && <div className="due-view-controls" role="group" aria-label="Due list view"><button className={`button button-small ${!familyView ? 'is-active' : ''}`} aria-pressed={!familyView} disabled={downloading} onClick={() => setDueView('policy')}>Policy view</button><button className={`button button-small ${familyView ? 'is-active' : ''}`} aria-pressed={familyView} disabled={downloading} onClick={() => setDueView('family')}>Family view</button></div>}
    </div></div>}
    {hasPaymentModes && paymentModes.error && <ErrorNotice error={paymentModes.error} retry={() => void paymentModes.refetch()} />}
    <div className="table-toolbar"><div className="search-input"><Search size={18} /><input aria-label="Search policies" maxLength={200} placeholder={dateView ? "Search name, policy number, mobile, or FC Code…" : "Name, number, mobile, FC Code, imported F Code, or status…"} value={search} onChange={e => setSearch(e.target.value)} />{search && <button className="icon-button" aria-label="Clear search" onClick={() => setSearch('')}><X size={15} /></button>}</div>
      <div className="toolbar-actions">{dueRange && canWrite && <button className="button button-small" title="Save every policy matching the current Due List filters" disabled={active.isFetching || !!active.error || !(familyView ? families.data?.policy_total : policies.data?.total) || search !== query} onClick={() => setCreateRenewalList(true)}><ListPlus size={15} />Create renewal list</button>}{dueRange && <button className="button button-small" title="Download all matching policies using the visible columns" disabled={downloading || active.isFetching || !!active.error || !active.data?.total || search !== query} onClick={() => void downloadPdf()}><Download size={15} />{downloading ? 'Preparing PDF…' : 'Download PDF (.pdf)'}</button>}<button className={`button button-small ${filtersOpen || mode || date || commissionSource ? 'is-active' : ''}`} aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}><SlidersHorizontal size={15} />Filters{(mode || date || commissionSource) && <span className="filter-dot" />}</button>
        <div className="columns-container"><button className="button button-small" aria-expanded={columnsOpen} onClick={() => setColumnsOpen(!columnsOpen)}><Columns3 size={15} />Columns</button>{columnsOpen && <div className="columns-menu"><div><strong>Visible columns</strong><button className="icon-button" aria-label="Close column options" onClick={() => setColumnsOpen(false)}><X size={15} /></button></div>{!dateView && <label><input type="checkbox" checked={visibility.family_role !== false} onChange={e => table.getColumn('family_role')?.toggleVisibility(e.target.checked)} />Family role</label>}{activeFields.map(([key, label]) => <label key={key}><input type="checkbox" checked={activeVisibility[key] !== false} disabled={key === 'policy_number'} onChange={e => familyView ? setFamilyVisibility(previous => ({ ...previous, [key]: e.target.checked })) : setVisibility(previous => ({ ...previous, [key]: e.target.checked }))} />{label}</label>)}</div>}</div></div>
    </div>
    {filtersOpen && <div className="filter-bar">{!hasPaymentModes && <label className="field">Payment mode · exact text<input aria-label="Payment mode filter" list="payment-modes" placeholder="All payment modes" value={mode} onChange={e => { setMode(e.target.value); setOffset(0) }} /><datalist id="payment-modes">{['M', 'Q', 'H', 'Y', 'SINGLE'].map(value => <option key={value} value={value} />)}</datalist></label>}{!dateView && <label className="field">FUP date · exact text<input aria-label="FUP date filter" placeholder="e.g. 28/10/2026" value={date} onChange={e => { setDate(e.target.value); setOffset(0) }} /></label>}<label className="field">Commission source<select aria-label="Commission source filter" value={commissionSource} onChange={e => { setCommissionSource(e.target.value); setOffset(0) }}><option value="">All policies</option><option value="any">Created or updated by commission</option><option value="created">Created by commission</option><option value="updated">Updated by commission</option></select></label><button className="text-button" onClick={clearFilters}>Clear filters</button><span className="filter-hint">Use the original text from your PDF.</span></div>}
    {(dueRange || lapsation) && !!active.data?.unavailable_fup_count && <p className="due-unavailable" role="status">{active.data.unavailable_fup_count} policies with blank or unrecognized FUP dates are excluded. <button className="text-button" onClick={() => onReviewFup?.(mode, archived)}>Review their dates in the policy register.</button></p>}
    {business && !!policies.data?.unavailable_commencement_count && <p className="due-unavailable" role="status">{policies.data.unavailable_commencement_count} policies with blank or unrecognized commencement dates are excluded. Review their dates in the policy register.</p>}
    {active.isFetching && active.data && !active.error && <UpdatingResults previous={active.isPlaceholderData} />}
    {active.error && <ErrorNotice error={active.error} retry={() => void active.refetch()} />}
    {!!downloadError && <ErrorNotice error={downloadError} />}
    {active.isPending ? <Loading label="Loading policies…" /> : !active.error && !active.data?.items.length ? <Empty icon={<FileSearch size={27} />} title={lapsation ? 'No policies match this lapse period' : business ? 'No policies commenced in this financial year' : dueRange ? 'No policies due in this period' : filtered ? 'No matching policies' : 'A fresh start for your policies'} description={lapsation ? 'Choose another lapse period, matching option, or payment mode.' : business ? 'Choose another financial year or adjust the search and filters.' : dueRange ? 'Choose another period or adjust the search and filters.' : filtered ? 'Try a different name, number, or filter.' : 'Upload a PDF statement or add your first policy to get started.'} action={filtered ? <button className="button" onClick={clearFilters}>Clear search & filters</button> : dateView ? undefined : <button className="button button-primary" onClick={onUpload}><FolderUp size={17} />Upload your first PDF</button>} /> : familyView ? <div className={families.isPlaceholderData ? 'is-refreshing' : undefined} aria-busy={active.isFetching}><DueFamilyTable families={families.data?.items ?? []} columns={familyDueFields.filter(([key]) => familyVisibility[key] !== false).map(([key]) => key)} onSelect={setSelected} sort={sort} descending={descending} onSort={changeSort} /></div> : <div className={`table-scroll ${policies.isPlaceholderData ? 'is-refreshing' : ''}`} aria-busy={active.isFetching}>
      <table className="data-table"><thead>{table.getHeaderGroups().map(group => <tr key={group.id}>{group.headers.map(header => <th key={header.id} aria-sort={header.id === sort ? descending ? 'descending' : 'ascending' : undefined}>{flexRender(header.column.columnDef.header, header.getContext())}</th>)}</tr>)}</thead><tbody>{table.getRowModel().rows.map(row => {
        const showContact = (!dateView || !!dueRange) && (visibility.address !== false || visibility.mobile !== false)
        return <Fragment key={row.original.values.policy_number}>
          <tr className={showContact ? 'register-policy-row' : undefined}>{row.getVisibleCells().map(cell => <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>)}</tr>
          {showContact && <tr className="register-contact-row" aria-label={`Contact details for policy ${row.original.values.policy_number}`}>{!dueRange && <td colSpan={2} />}<td colSpan={row.getVisibleCells().length - (dueRange ? 0 : 2)}><div className="register-contact-details">
            {visibility.address !== false && <div className="register-address"><span>Address</span><span>{row.original.values.address || '—'}</span></div>}
            {visibility.mobile !== false && <div className="register-mobile"><span>Mobile</span><span>{row.original.values.mobile || '—'}</span></div>}
          </div></td></tr>}
        </Fragment>
      })}</tbody></table>
    </div>}
    <div className="table-bottom"><label className="page-size">{familyView ? 'Families per page' : 'Rows per page'}<select aria-label={familyView ? 'Families per page' : 'Rows per page'} value={limit} onChange={e => { setLimit(Number(e.target.value)); setOffset(0) }}>{[10, 25, 50, 100].map(n => <option key={n} value={n}>{n}</option>)}</select></label><Pagination offset={offset} limit={limit} total={active.data?.total ?? 0} onChange={setOffset} /></div>
    {(selected || creating) && <PolicyModal policy={creating ? null : selected} initialAgentCode={agency.startsWith('code:') ? agency.slice(5) : ''} onClose={() => { setSelected(null); onCreatingChange(false) }} notify={notify} />}
    {createRenewalList && dueRange && <CreateRenewalListModal dateFrom={dueRange.from} dateTo={dueRange.to} filters={params} policyCount={familyView ? families.data?.policy_total ?? 0 : policies.data?.total ?? 0} onClose={() => setCreateRenewalList(false)} notify={notify} />}
  </section>
}


export default function Policies(props: ComponentProps<typeof PolicyList>) {
  const [review, setReview] = useState<{ mode: string; archived: boolean } | null>(null)
  if (review) return <>
    <button className="button button-small" onClick={() => setReview(null)}>Back to {props.lapsation ? 'policy lapsation' : 'due list'}</button>
    <PolicyList key="fup-review" agency={props.agency} canWrite={props.canWrite} creating={false} onCreatingChange={props.onCreatingChange}
      onUpload={props.onUpload} notify={props.notify} unavailableFup initialMode={review.mode} initialArchived={review.archived} />
  </>
  return <PolicyList {...props} onReviewFup={(mode, archived) => setReview({ mode, archived })} />
}
