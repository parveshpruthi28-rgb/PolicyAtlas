import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { flexRender, getCoreRowModel, useReactTable, type ColumnDef, type VisibilityState } from '@tanstack/react-table'
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronRight, Columns3, Download, FileSearch, FolderUp, Search, SlidersHorizontal, X } from 'lucide-react'
import { useAuth } from '../auth'
import { request } from '../lib'
import { fields, type Field, type Page, type Policy } from '../types'
import { Badge, Empty, ErrorNotice, Loading, Pagination } from './ui'
import PolicyModal from './PolicyModal'
import CommissionFlags from './CommissionFlags'
import { agencyParams } from '../agency'
import type { DueRange } from '../dueDates'

const initialColumns = new Set(['policy_number', 'policy_holder', 'plan', 'fup_date', 'total_premium', 'mode', 'mobile'])
type Sort = 'policy_number' | 'policy_holder' | 'fup_date' | 'commencement_date'
export default function Policies({ agency, creating, onCreatingChange, onUpload, notify, dueRange, businessYear, periodControls }: {
  agency: string
  creating: boolean; onCreatingChange: (value: boolean) => void; onUpload: () => void; notify: (value: string) => void
  dueRange?: DueRange; businessYear?: number; periodControls?: ReactNode
}) {
  const { token } = useAuth()
  const business = businessYear !== undefined
  const dateView = !!dueRange || business
  const dateField = business ? 'commencement_date' : dueRange ? 'fup_date' : undefined
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [mode, setMode] = useState('')
  const [date, setDate] = useState('')
  const [commissionSource, setCommissionSource] = useState('')
  const [archived, setArchived] = useState(false)
  const [offset, setOffset] = useState(0)
  const [limit, setLimit] = useState(25)
  const [sort, setSort] = useState<Sort>(dateField || 'policy_number')
  const [descending, setDescending] = useState(false)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [columnsOpen, setColumnsOpen] = useState(false)
  const [selected, setSelected] = useState<Policy | null>(null)
  const [downloading, setDownloading] = useState(false)
  const [downloadError, setDownloadError] = useState<unknown>(null)
  const [visibility, setVisibility] = useState<VisibilityState>(() => Object.fromEntries(fields.map(([key]) => [key,
    business ? key === 'commencement_date' || initialColumns.has(key) && key !== 'fup_date' : initialColumns.has(key),
  ])))
  useEffect(() => { const timer = setTimeout(() => { setQuery(search); setOffset(0) }, 300); return () => clearTimeout(timer) }, [search])
  useEffect(() => { setOffset(0); setSelected(null) }, [agency, dueRange?.from, dueRange?.to, businessYear])
  const params = new URLSearchParams({ search: query, offset: String(offset), limit: String(limit), sort_by: sort, descending: String(descending), include_archived: String(archived) })
  agencyParams(agency).forEach((value, key) => params.set(key, value))
  if (mode) params.set('mode', mode)
  if (date) params.set('fup_date', date)
  if (commissionSource) params.set('commission_source', commissionSource)
  if (dueRange) { params.set('date_from', dueRange.from); params.set('date_to', dueRange.to) }
  if (business) params.set('year', String(businessYear))
  const source = business ? 'new-business' : dueRange ? 'due-list' : 'policies'
  const policies = useQuery({ queryKey: [source, agency, params.toString()], queryFn: ({ signal }) => request<Page<Policy> & { unavailable_fup_count?: number; unavailable_commencement_count?: number }>(`/api/v1/${source}?${params}`, token, { signal }), placeholderData: (previous, previousQuery) => !dateView && previousQuery?.queryKey[1] === agency ? previous : undefined })
  // Reset an out-of-range page when the last record on it is archived.
  useEffect(() => { if (policies.data && !policies.isPlaceholderData && offset > 0 && offset >= policies.data.total) setOffset(Math.max(0, Math.ceil(policies.data.total / limit - 1) * limit)) }, [policies.data, policies.isPlaceholderData, offset, limit])
  function changeSort(key: Sort) { setDescending(sort === key ? !descending : false); setSort(key); setOffset(0) }
  const columns = useMemo<ColumnDef<Policy>[]>(() => [
    ...fields.map(([key, label]): ColumnDef<Policy> => ({
      id: key, accessorFn: row => row.values[key],
      header: () => key === 'policy_number' || key === 'policy_holder' || key === dateField ? <button className="sort-button" onClick={() => changeSort(key as Sort)}>{label}{sort === key ? descending ? <ArrowDown size={13} /> : <ArrowUp size={13} /> : <ArrowUpDown size={13} />}</button> : label,
      cell: ({ row, getValue }) => key === 'policy_holder' ? <button className="holder-cell" onClick={() => setSelected(row.original)}><span className="holder-avatar">{(row.original.values.policy_holder || '?').split(/\s+/).map(s => s[0]).slice(0, 2).join('')}</span><span><strong>{String(getValue() || 'Unnamed policyholder')}</strong><small>{row.original.values.email || `Policy ${row.original.values.policy_number}`}</small><CommissionFlags metadata={row.original.metadata} /></span></button>
        : key === 'policy_number' ? <button className="policy-number" onClick={() => setSelected(row.original)}>{String(getValue())}</button>
        : <span className={key.includes('premium') || key === 'sum_assured' ? 'numeric-text' : ''}>{String(getValue() || '—')}</span>,
    })),
    { id: 'status', header: 'Record', cell: ({ row }) => <Badge value={row.original.metadata.deleted_at ? 'archived' : 'active'} /> },
    { id: 'actions', header: '', cell: ({ row }) => <button className="icon-button" aria-label={`View policy ${row.original.values.policy_number}`} onClick={() => setSelected(row.original)}><ChevronRight size={18} /></button> },
  ], [sort, descending, dateField])
  const table = useReactTable({ data: policies.data?.items ?? [], columns, getCoreRowModel: getCoreRowModel(), state: { columnVisibility: visibility }, onColumnVisibilityChange: setVisibility, manualPagination: true })
  const filtered = !!(query || mode || date || commissionSource)
  function clearFilters() { setSearch(''); setQuery(''); setMode(''); setDate(''); setCommissionSource(''); setOffset(0) }
  async function downloadWord() {
    if (!dueRange || downloading) return
    setDownloading(true); setDownloadError(null)
    try {
      const exportParams = new URLSearchParams(params)
      exportParams.delete('offset'); exportParams.delete('limit')
      const selectedColumns = fields.filter(([key]) => visibility[key] !== false).map(([key]) => key as string)
      selectedColumns.push('status')
      exportParams.set('columns', selectedColumns.join(','))
      const blob = await request<Blob>(`/api/v1/due-list/download?${exportParams}`, token)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url; link.download = `PolicyAtlas-Due-List-${dueRange.from}-to-${dueRange.to}.docx`
      document.body.appendChild(link)
      try { link.click() } finally {
        link.remove()
        const revoke = URL.revokeObjectURL.bind(URL)
        setTimeout(() => revoke(url), 1000)
      }
      notify('Word report downloaded for all matching policies.')
    } catch (error) { setDownloadError(error) } finally { setDownloading(false) }
  }
  return <section className={`panel policy-panel ${dueRange ? 'due-list-panel' : ''}`}>
    <div className="panel-heading"><div><h2>{business ? 'New business' : dueRange ? 'Due list' : 'Policy register'} <span className="count-pill">{policies.data?.total ?? '—'}</span></h2><p>{business ? 'Policies with commencement dates in your selected financial year.' : dueRange ? 'Policies with FUP dates in your selected period.' : 'Your policy details, without the paperwork.'}</p></div><label className="archive-toggle"><input type="checkbox" checked={archived} onChange={e => { setArchived(e.target.checked); setOffset(0) }} />Include archived</label></div>
    {periodControls}
    <div className="table-toolbar"><div className="search-input"><Search size={18} /><input aria-label="Search policies" maxLength={200} placeholder="Search name, policy number, or mobile…" value={search} onChange={e => setSearch(e.target.value)} />{search && <button className="icon-button" aria-label="Clear search" onClick={() => setSearch('')}><X size={15} /></button>}</div>
      <div className="toolbar-actions">{dueRange && <button className="button button-small" title="Download all matching policies using the visible columns" disabled={downloading || policies.isFetching || !!policies.error || !policies.data?.total || search !== query} onClick={() => void downloadWord()}><Download size={15} />{downloading ? 'Preparing Word…' : 'Download Word (.docx)'}</button>}<button className={`button button-small ${filtersOpen || mode || date || commissionSource ? 'is-active' : ''}`} aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}><SlidersHorizontal size={15} />Filters{(mode || date || commissionSource) && <span className="filter-dot" />}</button>
        <div className="columns-container"><button className="button button-small" aria-expanded={columnsOpen} onClick={() => setColumnsOpen(!columnsOpen)}><Columns3 size={15} />Columns</button>{columnsOpen && <div className="columns-menu"><div><strong>Visible columns</strong><button className="icon-button" aria-label="Close column options" onClick={() => setColumnsOpen(false)}><X size={15} /></button></div>{fields.map(([key, label]) => <label key={key}><input type="checkbox" checked={visibility[key] !== false} disabled={key === 'policy_number'} onChange={e => table.getColumn(key)?.toggleVisibility(e.target.checked)} />{label}</label>)}</div>}</div></div>
    </div>
    {filtersOpen && <div className="filter-bar"><label className="field">Payment mode · exact text<input aria-label="Payment mode filter" list="payment-modes" placeholder="All payment modes" value={mode} onChange={e => { setMode(e.target.value); setOffset(0) }} /><datalist id="payment-modes">{['Y', 'H', 'Q', 'M', 'YLY', 'HLY', 'QLY', 'MLY', 'SINGLE'].map(value => <option key={value} value={value} />)}</datalist></label>{!dateView && <label className="field">FUP date · exact text<input aria-label="FUP date filter" placeholder="e.g. 28/10/2026" value={date} onChange={e => { setDate(e.target.value); setOffset(0) }} /></label>}<label className="field">Commission source<select aria-label="Commission source filter" value={commissionSource} onChange={e => { setCommissionSource(e.target.value); setOffset(0) }}><option value="">All policies</option><option value="any">Created or updated by commission</option><option value="created">Created by commission</option><option value="updated">Updated by commission</option></select></label><button className="text-button" onClick={clearFilters}>Clear filters</button><span className="filter-hint">Use the original text from your PDF.</span></div>}
    {dueRange && !!policies.data?.unavailable_fup_count && <p className="due-unavailable" role="status">{policies.data.unavailable_fup_count} policies with blank or unrecognized FUP dates are excluded. Review their dates in the policy register.</p>}
    {business && !!policies.data?.unavailable_commencement_count && <p className="due-unavailable" role="status">{policies.data.unavailable_commencement_count} policies with blank or unrecognized commencement dates are excluded. Review their dates in the policy register.</p>}
    {policies.error && <ErrorNotice error={policies.error} retry={() => void policies.refetch()} />}
    {!!downloadError && <ErrorNotice error={downloadError} />}
    {policies.isPending ? <Loading label="Loading policies…" /> : !policies.error && !policies.data?.items.length ? <Empty icon={<FileSearch size={27} />} title={business ? 'No policies commenced in this financial year' : dueRange ? 'No policies due in this period' : filtered ? 'No matching policies' : 'A fresh start for your policies'} description={business ? 'Choose another financial year or adjust the search and filters.' : dueRange ? 'Choose another period or adjust the search and filters.' : filtered ? 'Try a different name, number, or filter.' : 'Upload a PDF statement or add your first policy to get started.'} action={filtered ? <button className="button" onClick={clearFilters}>Clear search & filters</button> : dateView ? undefined : <button className="button button-primary" onClick={onUpload}><FolderUp size={17} />Upload your first PDF</button>} /> : <div className={`table-scroll ${policies.isPlaceholderData ? 'is-refreshing' : ''}`} aria-busy={policies.isFetching}>
      <table className="data-table"><thead>{table.getHeaderGroups().map(group => <tr key={group.id}>{group.headers.map(header => <th key={header.id} aria-sort={header.id === sort ? descending ? 'descending' : 'ascending' : undefined}>{flexRender(header.column.columnDef.header, header.getContext())}</th>)}</tr>)}</thead><tbody>{table.getRowModel().rows.map(row => <tr key={row.original.values.policy_number}>{row.getVisibleCells().map(cell => <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>)}</tr>)}</tbody></table>
    </div>}
    <div className="table-bottom"><label className="page-size">Rows per page<select aria-label="Rows per page" value={limit} onChange={e => { setLimit(Number(e.target.value)); setOffset(0) }}>{[10, 25, 50, 100].map(n => <option key={n} value={n}>{n}</option>)}</select></label><Pagination offset={offset} limit={limit} total={policies.data?.total ?? 0} onChange={setOffset} /></div>
    {(selected || creating) && <PolicyModal policy={creating ? null : selected} initialAgentCode={agency.startsWith('code:') ? agency.slice(5) : ''} onClose={() => { setSelected(null); onCreatingChange(false) }} notify={notify} />}
  </section>
}
